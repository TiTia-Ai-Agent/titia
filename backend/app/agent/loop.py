"""The agent loop. Every door (web, mobile, Telegram, scripts) calls run_conversation()."""
import json
import threading

from .. import config, governance, hooks, profiles, projects, store, tools
from ..memory import sessions
from . import context, goals, llm, personas, prompt, smart

_locks = {}
_locks_guard = threading.Lock()


def session_lock(sid):
    with _locks_guard:
        return _locks.setdefault(sid, threading.Lock())


def new_session(uid, platform):
    """Create a session and freeze its system prompt (memory + skill index) right now."""
    sid = sessions.create(uid, platform, prompt.build(uid, platform))
    default = store.get("agent.personality")
    if default and default in personas.all_presets():
        sessions.meta_set(uid, sid, "personality", default)
    hooks.emit("session:start", uid, sid, platform=platform)
    return sid


def _chunks(text):
    words = text.split(" ")
    for i in range(0, len(words), 3):
        yield " ".join(words[i:i + 3]) + (" " if i + 3 < len(words) else "")


def run_conversation(uid, sid, text, platform, emit=lambda ev, data: None, abort=None, cron=False,
                     toolsets=None, depth=0, deny=(), max_steps=None, extra=None):
    """One user turn: model -> tools -> model ... until a final answer. Returns the final text.

    emit(event, data) gets: tool, tool_result, token, approval, todo, subagent, compressed, goal.
    abort is a threading.Event; setting it stops the turn at the next safe point.
    If the chat has an active /goal, the loop keeps going after the first answer until the goal is done.
    """
    abort = abort or threading.Event()
    top = depth == 0 and not cron
    if top:
        goals.on_user_message(uid, sid)
    final = _turn(uid, sid, text, platform, emit, abort, cron, toolsets, depth, deny, max_steps, extra)
    if top and not abort.is_set():
        def again(prompt_text):
            return _turn(uid, sid, prompt_text, platform, emit, abort, cron, toolsets, depth, deny, max_steps, extra,
                         meta={"goal": True})
        final = goals.drive(uid, sid, final, again, emit, abort)
    return final


def _turn(uid, sid, text, platform, emit, abort, cron, toolsets, depth, deny, max_steps, extra, meta=None):
    with session_lock(sid):
        sess = sessions.get(uid, sid)
        if not sess:
            raise ValueError("unknown session")
        system = sess["system_prompt"] + personas.overlay(uid, sid) + projects.overlay(uid, sid)
        sessions.add_message(uid, sid, "user", text, meta=meta)
        hooks.emit("agent:start", uid, sid, platform=platform, goal=bool(meta))
        if toolsets is None and profiles.is_profile_uid(uid):
            toolsets = profiles.toolsets_for(uid[2:])      # a profile only gets the tools it was given
        ctx = tools.Ctx(uid, sid, platform, emit=emit, abort=abort, depth=depth, cron=cron, toolsets=toolsets, deny=deny,
                        extra=extra)
        final, provider = "", None
        guard, used_tools, first_step = smart.RepeatGuard(), False, True
        max_steps = max_steps or int(store.get("agent.max_steps") or config.MAX_STEPS)
        try:
            provider = profiles.provider_override(uid) or llm.get_provider()
            live = provider.name != "demo"
            for _ in range(max_steps):
                if abort.is_set():
                    raise llm.Aborted()
                messages = sessions.neutral_messages(uid, sid)
                if live and context.too_big(messages, system, provider):
                    try:
                        if context.compress(uid, sid, provider, system):
                            emit("compressed", {"message": "Older messages were summarised to save space."})
                            messages = sessions.neutral_messages(uid, sid)
                    except llm.ProviderError:
                        pass  # keep going with the full history; the real call below will report real problems
                reply = None
                cheap = smart.cheap_provider(text, goal_active=bool(meta)) if (first_step and live and depth == 0 and not cron
                                                                              and not profiles.is_profile_uid(uid)) else None
                first_step = False
                if cheap:   # simple message: try the cheap model; if it wants tools, the main model takes over
                    try:
                        r = cheap.chat(system, messages, tools.schemas(ctx=ctx), on_token=None, abort=abort,
                                       meta={"session_id": sid, "uid": uid})
                        if not r["tool_calls"] and r["text"]:
                            reply = r
                            for piece in _chunks(r["text"]):
                                emit("token", {"text": piece})
                            emit("route", {"model": r.get("model", ""), "why": "simple message"})
                    except llm.Aborted:
                        raise
                    except llm.ProviderError:
                        reply = None
                if reply is None:
                    reply = provider.chat(system, messages, tools.schemas(ctx=ctx),
                                          on_token=(lambda t: emit("token", {"text": t})) if live else None,
                                          abort=abort, meta={"session_id": sid, "uid": uid})
                calls = reply["tool_calls"]
                if not live and reply["text"] and not calls:
                    for piece in _chunks(reply["text"]):
                        emit("token", {"text": piece})
                sessions.add_message(uid, sid, "assistant", reply["text"], meta={"tool_calls": calls} if calls else None)
                if not calls:
                    final = reply["text"]
                    if live and used_tools and depth == 0 and not cron and store.get("agent.self_check"):
                        fixed = smart.self_check(provider, system, sessions.neutral_messages(uid, sid), abort, {"session_id": sid, "uid": uid})
                        if fixed:
                            note = "Correction after checking my work:\n" + fixed
                            sessions.add_message(uid, sid, "assistant", note)
                            emit("token", {"text": "\n\n" + note})
                            emit("revised", {"message": "The answer was corrected after a self-check."})
                            final = fixed
                    break
                asked = None
                for c in calls:
                    emit("tool", {"name": c["name"], "args": c["args"]})
                    used_tools = True
                    stop = guard.blocked(c["name"], c["args"])
                    result = json.dumps({"error": stop}) if stop else tools.run(ctx, c["name"], c["args"])
                    if not stop:
                        guard.record(c["name"], c["args"], result)
                    sessions.add_message(uid, sid, "tool", result, meta={"tool_call_id": c["id"], "name": c["name"]})
                    try:
                        data = json.loads(result)
                        ok, summary = "error" not in data, data.get("error") or data.get("message") or "done"
                        if c["name"] == "clarify" and data.get("clarify"):
                            asked = data
                    except Exception:
                        ok, summary = True, "done"
                    emit("tool_result", {"name": c["name"], "ok": ok, "summary": str(summary)[:200]})
                if asked:  # the model needs an answer: end the turn with the question
                    q = asked["clarify"] + ("\n\n" + "\n".join(f"- {c}" for c in asked["choices"]) if asked["choices"] else "")
                    sessions.add_message(uid, sid, "assistant", q)
                    emit("token", {"text": q})
                    final = q
                    break
            else:
                final = "I stopped because I reached the step limit for one turn. Say \"continue\" and I will pick it up."
                sessions.add_message(uid, sid, "assistant", final)
                emit("token", {"text": final})
        except llm.Aborted:
            final = "Stopped."
            sessions.add_message(uid, sid, "assistant", final)
        except llm.ProviderError as e:
            final = f"The model could not answer: {e}"
            sessions.add_message(uid, sid, "assistant", final)
            emit("token", {"text": final})
        turns = sessions.bump_turn(uid, sid)
        note = governance.warning() if depth == 0 and not cron else None
        if note:
            emit("budget", {"message": note})
            hooks.emit("budget:warning", uid, sid, message=note)
        hooks.emit("agent:end", uid, sid, platform=platform, reply=final[:300])
    nudge = int(store.get("agent.nudge_every") or config.NUDGE_EVERY)
    if provider and provider.name != "demo" and not cron and depth == 0 and nudge and turns % nudge == 0:
        threading.Thread(target=_nudge, args=(uid, sid, platform, provider), daemon=True).start()
    return final


NUDGE_PROMPT = (
    "Internal review (the person will not see this). Look at the conversation so far. "
    "If there is a durable fact about the person or their world, save it with the memory tool. "
    "If a repeatable workflow was completed, save or improve a skill with skill_manage. "
    "If nothing is worth saving, reply with the words: nothing to save."
)


def _nudge(uid, sid, platform, provider):
    """Every N turns the agent reviews the chat and decides what to keep (the learning loop)."""
    try:
        sess = sessions.get(uid, sid)
        messages = sessions.neutral_messages(uid, sid) + [{"role": "user", "content": NUDGE_PROMPT}]
        ctx = tools.Ctx(uid, sid, platform)
        only = {"memory", "skill_manage", "skill_view"}
        for _ in range(4):
            reply = provider.chat(sess["system_prompt"], messages, tools.schemas(only), meta={"session_id": sid, "uid": uid, "purpose": "nudge"})
            messages.append({"role": "assistant", "content": reply["text"], "tool_calls": reply["tool_calls"]})
            if not reply["tool_calls"]:
                return
            for c in reply["tool_calls"]:
                if c["name"] not in only:
                    continue
                messages.append({"role": "tool", "content": tools.run(ctx, c["name"], c["args"]),
                                 "tool_call_id": c["id"], "name": c["name"]})
    except Exception:  # noqa: BLE001 - a failed review must never hurt the chat
        pass
