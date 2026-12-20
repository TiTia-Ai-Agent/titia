"""Slash commands. The same list works in the web app, Telegram, WhatsApp and the API.

A command returns a Result:
  reply   text shown to the person
  new_sid a session id the caller must switch to (for /new)
  run     text to send to the agent as if the person had typed it (for /retry and /<skill-name>)
Other modules can add commands with @command(...), for example the curator and the kanban board.
"""
import time

from .. import checkpoints, config, hooks, store, tools
from ..agent import context, goals, llm, loop, personas
from ..memory import files, sessions
from ..models import router, usage
from ..skills import curator, loader


class Result:
    def __init__(self, reply="", new_sid=None, run=None):
        self.reply, self.new_sid, self.run = reply, new_sid, run


REG = {}      # name -> {fn, help, args, group}
ALIAS = {}


def command(name, help, args="", group="Chat", aliases=()):
    def deco(fn):
        REG[name] = {"fn": fn, "help": help, "args": args, "group": group}
        for a in aliases:
            ALIAS[a] = name
        return fn
    return deco


def catalog():
    """For the web app's slash menu and /help."""
    return [{"name": "/" + n, "args": c["args"], "help": c["help"], "group": c["group"]} for n, c in sorted(REG.items())]


def handle(uid, text, platform, sid=None):
    """Returns a Result, or None if the text is not a command."""
    text = (text or "").strip()
    if not text.startswith("/") or len(text) < 2 or text[1] == " ":
        return None
    head, _, rest = text.partition(" ")
    name = head[1:].lower().split("@")[0]
    name = ALIAS.get(name, name)
    ctx = {"uid": uid, "platform": platform, "sid": sid, "args": rest.strip()}
    if name in REG:
        hooks.emit("command", uid, sid or "", name=name)
        try:
            out = REG[name]["fn"](ctx)
        except ValueError as e:
            return Result(str(e))
        return out if isinstance(out, Result) else Result(str(out))
    try:
        loader.read(uid, name)   # /<skill-name> task...  runs the skill
    except ValueError:
        return Result("Unknown command. Send /help to see the list.")
    task = rest.strip() or "Do what this skill is for."
    curator.record(uid, name, "use")
    return Result(run=f'Use the skill "{name}": load it with skill_view and follow it for this task.\n\n{task}')


def _session(c):
    """Commands that act on the current chat create one when there is none yet."""
    if c["sid"] and sessions.get(c["uid"], c["sid"]):
        return c["sid"], None
    sid = loop.new_session(c["uid"], c["platform"])
    return sid, sid


# ---------------------------------------------------------------- chat
@command("new", "Start a fresh conversation (memory and skills are kept)", aliases=("reset",))
def _new(c):
    return Result("Started a new conversation. Your memory and skills are kept.", new_sid=loop.new_session(c["uid"], c["platform"]))


@command("help", "Show this list", aliases=("start",))
def _help(c):
    groups = {}
    for n, v in sorted(REG.items()):
        groups.setdefault(v["group"], []).append(f"/{n}{' ' + v['args'] if v['args'] else ''} - {v['help']}")
    out = []
    for g, lines in groups.items():
        out.append(g + ":\n" + "\n".join(lines))
    sk = loader.list_skills(c["uid"])
    if sk:
        out.append("Skills: send /<skill-name> and a task to run one (" + ", ".join(s["name"] for s in sk[:12]) + (" ..." if len(sk) > 12 else "") + ")")
    return "\n\n".join(out) + "\n\nAnything else is sent to the agent."


@command("stop", "Stop what I am doing right now")
def _stop(c):
    from ..api import state
    return "Stopping." if c["sid"] and state.stop_chat(c["sid"]) else "Nothing is running."


@command("retry", "Run your last message again")
def _retry(c):
    sid, _ = _session(c)
    text = sessions.pop_last_exchange(c["uid"], sid)
    while text and text.startswith("[goal] "):
        text = sessions.pop_last_exchange(c["uid"], sid)
    if not text:
        return "There is nothing to retry."
    return Result(run=text)


@command("undo", "Remove the last message and my answer")
def _undo(c):
    sid, _ = _session(c)
    text = sessions.pop_last_exchange(c["uid"], sid)
    while text and text.startswith("[goal] "):
        text = sessions.pop_last_exchange(c["uid"], sid)
    if not text:
        return "There is nothing to undo."
    return f"Removed your last message and my answer: \"{text[:80]}\". Files I changed are not undone; use /rollback for that."


@command("compress", "Summarise older messages now to free up space")
def _compress(c):
    sid, _ = _session(c)
    p = llm.get_provider()
    if p.name == "demo":
        return "Compression needs a real model. Set one up under Models."
    sess = sessions.get(c["uid"], sid)
    done = context.compress(c["uid"], sid, p, sess["system_prompt"] + personas.overlay(c["uid"], sid))
    return "Older messages were summarised." if done else "This chat is still short; nothing to compress."


@command("status", "Model, counts and what is switched on")
def _status(c):
    try:
        p = llm.get_provider()
        who = f"{p.name} / {getattr(p, 'model', '')}"
    except llm.ProviderError as e:
        who = f"not ready ({e})"
    g = goals.get(c["uid"], c["sid"]) if c["sid"] else None
    lines = [f"Provider: {who}", f"Skills: {len(loader.list_skills(c['uid']))}",
             f"Conversations: {len(sessions.list_sessions(c['uid']))}", f"Step limit per turn: {config.MAX_STEPS}"]
    if c["sid"]:
        pers = personas.get_active(c["uid"], c["sid"])
        lines.append("Personality: " + (pers or "default"))
    if g:
        lines.append(f"Goal: {g['status']} ({g['turns']}/{g['max']})")
    return "\n".join(lines)


@command("platforms", "Which chat apps are connected")
def _platforms(c):
    from . import manager
    s = manager.status()
    rows = []
    for k in ("telegram", "whatsapp"):
        v = s[k]
        rows.append(f"{k}: " + ("running" if v["running"] else ("on, not running" if v["enabled"] else "off")))
    return "\n".join(rows) + "\nWeb app and API: always on"


# ---------------------------------------------------------------- model, style, goal
@command("model", "Show the models, or make number N the main one", "[N]", group="Model")
def _model(c):
    ents = router.entries()
    if not ents:
        return "No model is set up yet (demo mode). Add one under Models in the dashboard."
    arg = c["args"]
    if arg.isdigit() and 1 <= int(arg) <= len(ents):
        n = int(arg) - 1
        if n:
            new = [ents[n]] + ents[:n] + ents[n + 1:]
            store.update({"model": {k: new[0][k] for k in ("connection", "model", "context_length", "max_tokens")}})
            store.update({"fallbacks": new[1:]})
            ents = new
        return f"Main model is now {ents[0]['model']}."
    return "Models (first is the main one):\n" + "\n".join(f"{i}. {e['model']}" for i, e in enumerate(ents, 1)) + \
        ("\nSend /model N to make number N the main one." if len(ents) > 1 else "")


@command("personality", "Change my speaking style for this chat", "[name|none]", group="Model", aliases=("persona",))
def _personality(c):
    sid, new = _session(c)
    arg = c["args"].lower()
    allp = personas.all_presets()
    if not arg or arg == "list":
        cur = personas.get_active(c["uid"], sid) or "default"
        return Result(f"Current: {cur}\nAvailable: " + ", ".join(sorted(allp)) + "\nSend /personality <name>, or /personality none.", new_sid=new)
    name = personas.set_active(c["uid"], sid, arg)
    return Result(f"Style set to {name}. It applies from my next message." if name else "Back to my normal style.", new_sid=new)


@command("project", "Work inside a project (its notes and documents)", "[name|off|list]", group="Model")
def _project(c):
    from .. import projects
    sid, new = _session(c)
    arg = c["args"].strip().lower()
    names = [p["name"] for p in projects.list_all(c["uid"])]
    if not arg or arg == "list":
        cur = projects.active(c["uid"], sid) or "none"
        return Result(f"Current project: {cur}\nProjects: " + (", ".join(names) or "(none yet, add one on the Knowledge page)") +
                      "\nSend /project <name> to work in one, or /project off.", new_sid=new)
    if arg in ("off", "none"):
        projects.set_active(c["uid"], sid, "")
        return Result("No project for this chat now.", new_sid=new)
    try:
        projects.set_active(c["uid"], sid, arg)
    except ValueError as e:
        return Result(f"{e}. Projects: " + (", ".join(names) or "none yet"), new_sid=new)
    return Result(f"Working in project {arg}. Its notes and documents apply from my next message.", new_sid=new)


@command("goal", "Give me a goal and I keep going until it is done", "<goal> | status | pause | resume | clear", group="Model")
def _goal(c):
    sid, new = _session(c)
    uid, arg = c["uid"], c["args"]
    low = arg.lower()
    if not arg or low == "status":
        return Result(goals.describe(goals.get(uid, sid)), new_sid=new)
    if low == "pause":
        goals.pause(uid, sid)
        return Result("Goal paused.", new_sid=new)
    if low == "resume":
        g = goals.resume(uid, sid)
        return Result(run=f"[goal] Continue working toward this goal:\n{g['text']}", new_sid=new)
    if low == "clear":
        return Result("Goal cleared." if goals.clear(uid, sid) else "There was no goal.", new_sid=new)
    g = goals.set_goal(uid, sid, arg)
    return Result(run=f"Goal: {g['text']}\n\nStart working on it now. Work step by step; I will keep asking you to continue until it is done "
                      f"(at most {g['max']} extra turns).", new_sid=new)


# ---------------------------------------------------------------- files
@command("rollback", "List or restore workspace checkpoints", "[N] | diff N | N <file>", group="Files")
def _rollback(c):
    sid, new = _session(c)
    uid = c["uid"]
    ws = tools.Ctx(uid, sid, c["platform"]).workspace
    parts = c["args"].split()
    if not parts or parts[0] == "list":
        rows = checkpoints.list_all(uid)
        if not rows:
            return Result("No checkpoints yet. One is saved before I change files.", new_sid=new)
        return Result("Checkpoints (1 is the newest):\n" + "\n".join(
            f"{r['n']}. {time.strftime('%d %b %H:%M', time.localtime(r['ts']))} - {r['label']} ({r['files']} files)" for r in rows[:15])
            + "\nSend /rollback N to restore, /rollback diff N to preview.", new_sid=new)
    if parts[0] == "diff":
        if len(parts) < 2:
            raise ValueError("Which one? Send /rollback diff 1")
        d = checkpoints.diff(uid, ws, parts[1])
        lines = [f"Compared with \"{d['label']}\":"]
        for key, word in (("changed", "changed"), ("removed", "would come back"), ("added", "would be removed")):
            if d[key]:
                lines.append(f"{word}: " + ", ".join(d[key][:12]) + (" ..." if len(d[key]) > 12 else ""))
        if len(lines) == 1:
            lines.append("no differences")
        return Result("\n".join(lines), new_sid=new)
    res = checkpoints.restore(uid, ws, parts[0], parts[1] if len(parts) > 1 else None, sid)
    return Result(f"Restored \"{res['label']}\": {len(res['restored'])} file(s) back, {len(res['deleted'])} removed. "
                  f"Before that I saved the current state, so /rollback 1 undoes this.", new_sid=new)


# ---------------------------------------------------------------- knowledge about me
@command("skills", "List my skills", group="Memory")
def _skills(c):
    sk = loader.list_skills(c["uid"])
    return ("Skills:\n" + "\n".join(f"- {s['name']}: {s['description']}" for s in sk) if sk else "No skills yet.")


@command("memory", "Show what I remember", group="Memory")
def _memory(c):
    return (f"About you:\n{files.read(c['uid'], 'USER.md').strip() or '(nothing yet)'}\n\n"
            f"Notes:\n{files.read(c['uid'], 'MEMORY.md').strip() or '(nothing yet)'}")


@command("usage", "Tokens used today and this month", group="Memory")
def _usage(c):
    t, m = usage.summary(1)["totals"], usage.summary(30)["totals"]
    return (f"Today: {t['requests']} requests, {t['prompt_tokens']:,} in / {t['completion_tokens']:,} out\n"
            f"Last 30 days: {m['requests']} requests, {m['prompt_tokens']:,} in / {m['completion_tokens']:,} out, {m['failed']} failed")


@command("insights", "A short report of the last N days", "[days]", group="Memory")
def _insights(c):
    days = int(c["args"]) if c["args"].isdigit() and 0 < int(c["args"]) <= 365 else 7
    s = usage.summary(days)
    t = s["totals"]
    lines = [f"Last {days} days: {t['requests']} model calls, {t['prompt_tokens'] + t['completion_tokens']:,} tokens, "
             f"{t['failed']} failed, average {t['avg_ms']} ms"]
    for r in s["per_model"][:3]:
        lines.append(f"- {r['model']}: {r['n']} calls")
    lines.append(f"Conversations: {len(sessions.list_sessions(c['uid']))}, skills: {len(loader.list_skills(c['uid']))}")
    return "\n".join(lines)


@command("curator", "Tidy the skill library: status | run | pin NAME | unpin NAME | restore NAME", "[status|run|pin|unpin|restore]", group="Memory")
def _curator(c):
    uid, parts = c["uid"], c["args"].split()
    sub = parts[0].lower() if parts else "status"
    if sub == "status":
        st = curator.status(uid)
        counts = {}
        for r in st["skills"]:
            counts[r["state"]] = counts.get(r["state"], 0) + 1
        due = [r["name"] for r in st["skills"] if r["due"]]
        last = time.strftime("%d %b %H:%M", time.localtime(st["last_run"])) if st["last_run"] else "never"
        return (f"Skills: {len(st['skills'])} ({', '.join(f'{v} {k}' for k, v in counts.items()) or 'none'}), "
                f"archived: {len(st['archived'])}\nLast run: {last}" + (f"\nWaiting to be tidied: {', '.join(due)}" if due else ""))
    if sub == "run":
        r = curator.run(uid, dry_run="--dry-run" in parts, consolidate=True if "--consolidate" in parts else None)
        return ("Dry run: " if r["dry_run"] else "Done: ") + f"{len(r['stale'])} marked stale, {len(r['archived'])} archived, {len(r['merged'])} merged."
    if sub in ("pin", "unpin", "restore") and len(parts) > 1:
        fn = {"pin": lambda n: curator.pin(uid, n, True), "unpin": lambda n: curator.pin(uid, n, False),
              "restore": lambda n: curator.restore(uid, n)}[sub]
        return fn(parts[1])["message"]
    raise ValueError("Use /curator, /curator run [--dry-run] [--consolidate], /curator pin NAME, /curator unpin NAME or /curator restore NAME")
