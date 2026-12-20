"""Built-in tools: time, memory, skills, history search."""
import datetime

from ..memory import files, sessions
from ..skills import curator, loader
from .registry import tool


@tool("get_time", "Get the current date and time (UTC).", {})
def get_time(ctx, a):
    now = datetime.datetime.now(datetime.timezone.utc)
    return {"ok": True, "message": now.strftime("It is %A %d %B %Y, %H:%M UTC"), "iso": now.isoformat()}


@tool(
    "memory",
    "Save or read durable notes. target=memory is for facts about the world and projects; "
    "target=user is for facts about the person (name, preferences). Notes are short bullet lines. "
    "Actions: add, replace, remove, read.",
    {
        "action": {"type": "string", "enum": ["add", "replace", "remove", "read"]},
        "target": {"type": "string", "enum": ["memory", "user"]},
        "text": {"type": "string", "description": "the note"},
        "old_text": {"type": "string", "description": "part of the note to replace or remove"},
    },
    ["action"],
    toolset="memory",
)
def memory(ctx, a):
    action = a.get("action")
    if action == "read":
        mem, usr = files.read(ctx.uid, "MEMORY.md"), files.read(ctx.uid, "USER.md")
        return {"ok": True, "message": "Read memory", "memory": mem, "user": usr}
    return files.edit_notes(ctx.uid, a.get("target", "memory"), action, a.get("text", ""), a.get("old_text", ""))


@tool(
    "skill_view",
    "List skills (leave name empty) or load one skill's full instructions by name.",
    {"name": {"type": "string"}},
    toolset="skills",
)
def skill_view(ctx, a):
    name = (a.get("name") or "").strip()
    if not name:
        sk = loader.list_skills(ctx.uid)
        return {"ok": True, "message": f"{len(sk)} skills", "skills": sk}
    content = loader.read(ctx.uid, name)
    curator.record(ctx.uid, name, "view")
    return {"ok": True, "message": f"Loaded skill {name}", "name": name, "content": content}


@tool(
    "skill_manage",
    "Create or improve a reusable skill. Use create after a task with 5+ tool calls, a tricky workaround or a "
    "repeatable workflow. content must be a full SKILL.md with frontmatter (name, description) and Markdown steps. "
    "Prefer patch (old_text -> new_text) for small fixes. delete works only on skills you created.",
    {
        "action": {"type": "string", "enum": ["create", "patch", "edit", "delete"]},
        "name": {"type": "string"},
        "content": {"type": "string", "description": "full SKILL.md (create, edit)"},
        "old_text": {"type": "string"},
        "new_text": {"type": "string"},
    },
    ["action", "name"],
    toolset="skills",
)
def skill_manage(ctx, a):
    act, name = a.get("action"), a.get("name", "")
    if act == "create":
        return loader.create(ctx.uid, name, a.get("content", ""))
    if act == "edit":
        out = loader.edit(ctx.uid, name, a.get("content", ""))
        curator.record(ctx.uid, name, "patch")
        return out
    if act == "patch":
        out = loader.patch(ctx.uid, name, a.get("old_text", ""), a.get("new_text", ""))
        curator.record(ctx.uid, name, "patch")
        return out
    if act == "delete":
        return loader.delete(ctx.uid, name, agent_only=True)
    raise ValueError("action must be create, patch, edit or delete")


@tool(
    "session_search",
    "Search past conversations (full text). Use for questions like 'what did we decide about X?'.",
    {"query": {"type": "string"}, "limit": {"type": "integer"}},
    ["query"],
    toolset="history",
)
def session_search(ctx, a):
    hits = sessions.search(ctx.uid, a.get("query", ""), min(int(a.get("limit") or 5), 10), exclude=ctx.session_id)
    return {"ok": True, "message": f"{len(hits)} matches", "matches": hits}
