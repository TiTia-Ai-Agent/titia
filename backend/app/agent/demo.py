"""Offline DEMO provider. It is NOT an AI model: a few rules decide which tools to call, so you can try
memory, skills and history search with no API key. Set AGENT_PROVIDER=anthropic or openai for the real thing."""
import json
import re

name = "demo"
model = "rule-based"


def _skills_from_prompt(system):
    out = {}
    block = system.split("## Skills", 1)[-1].split("\n## ", 1)[0]
    for line in block.splitlines():
        m = re.match(r"- ([a-z0-9-]+): (.*)", line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _plan(system, text):
    t, low = text.strip(), text.strip().lower()
    cid = iter(range(1, 20))
    calls = []

    def call(n, args):
        calls.append({"id": f"demo-{next(cid)}", "name": n, "args": args})

    if re.search(r"what (do|did|can) you (remember|know)|do you remember", low):
        call("memory", {"action": "read"})
        return calls
    m = re.match(r"\s*(?:teach|save|learn)\s+(?:a\s+)?skill\s+([a-z0-9][a-z0-9-]*)\s*[:\-]\s*(.+)", t, re.I | re.S)
    if m:
        skill, steps = m.group(1).lower(), [s.strip() for s in re.split(r";|\n", m.group(2)) if s.strip()]
        words = skill.replace("-", " ")
        body = "\n".join(f"{i}. {s[0].upper()}{s[1:]}" for i, s in enumerate(steps, 1))
        content = (f"---\nname: {skill}\ndescription: Steps for the {words}. Use when the user asks for the {words}.\n---\n\n"
                   f"# {words.title()}\n\n{body}\n")
        call("skill_manage", {"action": "create", "name": skill, "content": content})
        return calls
    m = re.search(r"\bmy name is ([A-Za-z][\w'-]*)", t, re.I)
    if m:
        call("memory", {"action": "add", "target": "user", "text": f"Name is {m.group(1)}"})
    m = re.search(r"\bi (prefer|like|want) (.{3,80}?)(?:[.!?]|$)", t, re.I)
    if m:
        verb = {"prefer": "Prefers", "like": "Likes", "want": "Wants"}[m.group(1).lower()]
        call("memory", {"action": "add", "target": "user", "text": f"{verb} {m.group(2).strip()}"})
    m = re.match(r"\s*(?:please\s+)?remember\s+(?:that\s+)?(.{3,200})", t, re.I)
    if m:
        call("memory", {"action": "add", "target": "memory", "text": m.group(1).strip().rstrip(".")})
    m = re.search(r"what did (?:we|i) (?:say|talk|discuss|chat)(?: about)? (.+)|^\s*search (?:history |our chats? )?(?:for )?(.+)", t, re.I)
    if m:
        call("session_search", {"query": (m.group(1) or m.group(2)).strip(" ?.")})
    if re.search(r"what(?:'s| is) the (?:time|date)|what time", low):
        call("get_time", {})
    if re.search(r"\b(list|show|what)\b.*\bskills\b", low):
        call("skill_view", {"name": ""})
    if not calls:
        for sk in _skills_from_prompt(system):
            if sk in low or sk.replace("-", " ") in low:
                call("skill_view", {"name": sk})
                break
    return calls


def _summarize(results):
    parts = []
    for r in results:
        try:
            d = json.loads(r["content"])
        except Exception:
            d = {"error": r["content"]}
        n = r.get("name")
        if d.get("error"):
            parts.append(f"I could not do that: {d['error']}")
        elif n == "memory" and "memory" in d:
            mem, usr = d["memory"].strip(), d["user"].strip()
            parts.append("Here is what I remember.\n\n**About you**\n" + (usr or "- nothing yet")
                         + "\n\n**Other notes**\n" + (mem or "- nothing yet"))
        elif n == "memory":
            parts.append(d["message"] + ".")
        elif n == "skill_manage":
            parts.append(f"{d['message']}. Next time you ask for it, I will load it and follow the steps.")
        elif n == "skill_view" and "content" in d:
            steps = [ln for ln in d["content"].splitlines() if re.match(r"\d+\.", ln.strip())]
            parts.append(f"I loaded the skill `{d['name']}`. Its steps:\n\n" + "\n".join(steps)
                         + "\n\n(Demo mode cannot run these steps itself. A real model with tools would.)")
        elif n == "skill_view":
            sk = d.get("skills", [])
            parts.append("My skills:\n" + "\n".join(f"- `{s['name']}`: {s['description']}" for s in sk) if sk
                         else "I have no skills yet. Teach me one: `teach skill my-task: step one; step two`.")
        elif n == "session_search":
            ms = d.get("matches", [])
            parts.append("From earlier chats:\n" + "\n".join(f"- ({m['role']}) {m['snip']}" for m in ms) if ms
                         else "I found nothing about that in earlier chats.")
        elif n == "get_time":
            parts.append(d["message"] + ".")
        else:
            parts.append(d.get("message", "Done."))
    return "\n\n".join(parts)


def _fallback():
    return ("I am running in **demo mode** (no LLM key is set), so I only understand a few phrases:\n\n"
            "- `My name is Sam and I prefer short answers`\n"
            "- `Remember that the office wifi is called Nest`\n"
            "- `Teach skill weekly-report: pull the CSV; summarize by region; email the team`\n"
            "- `Do the weekly report`  (loads the skill)\n"
            "- `What do you remember about me?`\n"
            "- `Search for wifi`\n\n"
            "To talk to a real model, add one: run `titia setup` in the server terminal, or open Models in the web app.")


def chat(system, messages, tools, on_token=None, abort=None, meta=None):
    last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
    results = [m for m in messages[last_user + 1:] if m["role"] == "tool"]
    if results:
        return {"text": _summarize(results), "tool_calls": []}
    calls = _plan(system, messages[last_user]["content"])
    return {"text": "", "tool_calls": calls} if calls else {"text": _fallback(), "tool_calls": []}
