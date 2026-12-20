"""Tool registry. Tools register themselves when their module is imported.

Every tool belongs to a toolset (web, file, terminal, code, memory, skills, history, todo, clarify,
delegation, cron, messaging, mcp). The person turns toolsets on and off per platform in Settings.
"core" tools (like get_time) are always on.
"""
import json
import pathlib
import threading

from .. import config, store

REG = {}
MAX_RESULT = 8000
ALWAYS = {"core"}


class Ctx:
    """Everything a tool may need to know about the turn it runs in."""

    def __init__(self, uid, session_id, platform, emit=None, abort=None, depth=0, cron=False, toolsets=None, deny=(), extra=None):
        self.uid, self.session_id, self.platform = uid, session_id, platform
        self.emit = emit or (lambda ev, data: None)
        self.abort = abort or threading.Event()
        self.depth, self.cron = depth, cron
        self._toolsets, self.deny = toolsets, set(deny)
        self.extra = dict(extra or {})   # e.g. {"task_id": 7} for a kanban worker
        self.cp_done = False             # one checkpoint per turn

    @property
    def workspace(self):
        p = pathlib.Path(config.DATA_DIR) / "users" / self.uid / "workspace"
        p.mkdir(parents=True, exist_ok=True)
        return p

    def enabled_toolsets(self):
        if self._toolsets is not None:
            return set(self._toolsets)
        t = store.get("toolsets") or {}
        key = "cron" if self.cron else self.platform
        return set(t.get(key) or t.get("default") or [])


def tool(name, description, properties, required=(), toolset="core"):
    def deco(fn):
        REG[name] = {
            "fn": fn, "toolset": toolset,
            "schema": {"name": name, "description": description,
                       "input_schema": {"type": "object", "properties": properties, "required": list(required)}},
        }
        return fn
    return deco


def add_dynamic(name, description, input_schema, fn, toolset="mcp"):
    REG[name] = {"fn": fn, "toolset": toolset,
                 "schema": {"name": name, "description": description, "input_schema": input_schema}}


def drop_prefix(prefix):
    for n in [n for n in REG if n.startswith(prefix)]:
        del REG[n]


def _on(ctx, name):
    t = REG[name]
    return name not in ctx.deny and (t["toolset"] in ALWAYS or t["toolset"] in ctx.enabled_toolsets())


def schemas(only=None, ctx=None):
    out = []
    for n, t in list(REG.items()):
        if only is not None and n not in only:
            continue
        if ctx is not None and not _on(ctx, n):
            continue
        out.append(t["schema"])
    return out


def toolset_map():
    m = {}
    for n, t in REG.items():
        m.setdefault(t["toolset"], []).append(n)
    return m


def run(ctx, name, args):
    """Always returns a JSON string. Errors are data for the model, never a crash."""
    import time

    from .. import governance
    if name not in REG:
        return json.dumps({"error": f"unknown tool: {name}"})
    if not _on(ctx, name):
        return json.dumps({"error": f"the {REG[name]['toolset']} toolset is turned off here"})
    if ctx.abort.is_set():
        return json.dumps({"error": "stopped"})
    args = args if isinstance(args, dict) else {}
    verdict, why = governance.decide(name, args)
    if verdict == "deny":
        governance.tool_call(ctx, name, args, False, 0, "denied: " + why)
        return json.dumps({"error": why})
    if verdict == "ask":
        from .. import approvals
        ok, msg = approvals.ask(ctx, "tool", f"{name} {json.dumps(args, ensure_ascii=False)[:400]}", why)
        if not ok:
            governance.tool_call(ctx, name, args, False, 0, "not approved: " + msg)
            return json.dumps({"error": f"not run: {msg}"})
    from .. import hooks
    blocked = hooks.before_tool(ctx, name, args)
    if blocked:
        governance.tool_call(ctx, name, args, False, 0, "blocked by a hook: " + blocked)
        return json.dumps({"error": f"a hook blocked this: {blocked}"})
    t0 = time.time()
    try:
        out = REG[name]["fn"](ctx, args)
    except Exception as e:  # noqa: BLE001 - the model should see every failure
        out = {"error": str(e)}
    from .. import security
    ok = not (isinstance(out, dict) and "error" in out)
    governance.tool_call(ctx, name, args, ok, (time.time() - t0) * 1000, "" if ok else str(out.get("error"))[:120])
    hooks.emit("tool:after", ctx.uid, ctx.session_id, tool=name, ok=ok)
    text = security.redact(json.dumps(out, ensure_ascii=False))
    return text if len(text) <= MAX_RESULT else text[:MAX_RESULT] + '..."}'
