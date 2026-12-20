"""The curator keeps the skill library tidy, so it stays useful as it grows.

- It counts how often each skill is viewed, used and patched (skills/.usage.json).
- A skill the agent made and nobody has used for 30 days becomes "stale"; after 90 days it is archived
  (moved to skills/.archive, not deleted). Using a stale skill makes it active again.
- It never touches skills you wrote yourself, and never touches pinned skills.
- Before every change it saves a backup of the whole skills folder, so a run can be undone.
- Optional: ask the model to merge near-duplicate skills into one broader skill ("consolidate").
"""
import json
import os
import re
import shutil
import threading
import time
import zipfile

from .. import config, store
from ..memory import sessions
from . import loader

_lock = threading.RLock()
DAY = 86400
KEEP_BACKUPS = 10


def _dir(uid):
    return loader._root(uid)


def _usage_file(uid):
    return _dir(uid) / ".usage.json"


def _meta_file(uid):
    return _dir(uid) / ".curator.json"


def _read(f, default):
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(f, data):
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def _cfg():
    c = store.get("curator") or {}
    return {"enabled": bool(c.get("enabled", True)), "interval_hours": float(c.get("interval_hours") or 168),
            "min_idle_hours": float(c.get("min_idle_hours") or 0), "stale_after_days": float(c.get("stale_after_days") or 30),
            "archive_after_days": float(c.get("archive_after_days") or 90), "consolidate": bool(c.get("consolidate"))}


# ------------------------------------------------------------------ counting
def record(uid, name, kind):
    """kind: view | use | patch. Never raises: counting must not break a chat."""
    try:
        with _lock:
            data = _read(_usage_file(uid), {})
            e = data.setdefault(name, {"views": 0, "uses": 0, "patches": 0, "created": time.time()})
            e[{"view": "views", "use": "uses", "patch": "patches"}[kind]] += 1
            e["last_used"] = time.time()
            e["state"] = "active"   # touching a stale skill wakes it up
            _write(_usage_file(uid), data)
    except Exception:  # noqa: BLE001
        pass


def _entry(data, name, d):
    e = data.get(name)
    if e:
        return e
    try:
        created = (d / "SKILL.md").stat().st_mtime
    except OSError:
        created = time.time()
    return {"views": 0, "uses": 0, "patches": 0, "created": created, "state": "active"}


def status(uid):
    data = _read(_usage_file(uid), {})
    cfg, now, rows = _cfg(), time.time(), []
    for s in loader.list_skills(uid):
        d = _dir(uid) / s["name"]
        e = _entry(data, s["name"], d)
        last = e.get("last_used") or e.get("created") or now
        idle = max(0.0, (now - last) / DAY)
        rows.append({**s, "views": e["views"], "uses": e["uses"], "patches": e["patches"], "state": e.get("state", "active"),
                     "pinned": bool(e.get("pinned")), "idle_days": round(idle, 1),
                     "manageable": s["agent_created"] and not e.get("pinned"),
                     "due": ("archive" if idle >= cfg["archive_after_days"] else "stale" if idle >= cfg["stale_after_days"] else "")
                     if s["agent_created"] and not e.get("pinned") else ""})
    meta = _read(_meta_file(uid), {})
    return {"skills": rows, "archived": list_archived(uid), "last_run": meta.get("last_run"), "last_report": meta.get("report"),
            "config": cfg, "backups": list_backups(uid)}


# ------------------------------------------------------------------ pin / archive
def _need(uid, name):
    if not loader.NAME_RE.match(name or "") or not (_dir(uid) / name / "SKILL.md").exists():
        raise ValueError(f"no skill named {name}")


def _set(uid, name, **kv):
    with _lock:
        data = _read(_usage_file(uid), {})
        e = _entry(data, name, _dir(uid) / name)
        e.update(kv)
        data[name] = e
        _write(_usage_file(uid), data)


def pin(uid, name, on=True):
    _need(uid, name)
    _set(uid, name, pinned=bool(on))
    return {"ok": True, "message": f"{'Pinned' if on else 'Unpinned'} {name}"}


def archive(uid, name):
    _need(uid, name)
    dest_root = _dir(uid) / ".archive"
    dest_root.mkdir(exist_ok=True)
    dest = dest_root / name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.move(str(_dir(uid) / name), str(dest))
    _set_archived(uid, name)
    return {"ok": True, "message": f"Archived {name}"}


def _set_archived(uid, name):
    with _lock:
        data = _read(_usage_file(uid), {})
        e = data.setdefault(name, {"views": 0, "uses": 0, "patches": 0, "created": time.time()})
        e.update(state="archived", archived_at=time.time())
        _write(_usage_file(uid), data)


def list_archived(uid):
    root = _dir(uid) / ".archive"
    data = _read(_usage_file(uid), {})
    out = []
    for d in sorted(root.iterdir()) if root.exists() else []:
        if (d / "SKILL.md").exists():
            try:
                meta, _ = loader.parse((d / "SKILL.md").read_text(encoding="utf-8"))
            except ValueError:
                meta = {}
            out.append({"name": d.name, "description": meta.get("description", ""),
                        "archived_at": data.get(d.name, {}).get("archived_at")})
    return out


def restore(uid, name):
    src = _dir(uid) / ".archive" / name
    if not loader.NAME_RE.match(name or "") or not (src / "SKILL.md").exists():
        raise ValueError(f"no archived skill named {name}")
    if (_dir(uid) / name).exists():
        raise ValueError(f"a skill named {name} already exists")
    shutil.move(str(src), str(_dir(uid) / name))
    _set(uid, name, state="active", last_used=time.time())
    return {"ok": True, "message": f"Restored {name}"}


def prune(uid, older_than_days=180):
    """Permanently delete archived skills archived more than N days ago. Only called on request."""
    data = _read(_usage_file(uid), {})
    cutoff, gone = time.time() - float(older_than_days) * DAY, []
    for a in list_archived(uid):
        if (a["archived_at"] or 0) < cutoff:
            shutil.rmtree(_dir(uid) / ".archive" / a["name"], ignore_errors=True)
            data.pop(a["name"], None)
            gone.append(a["name"])
    _write(_usage_file(uid), data)
    return {"ok": True, "deleted": gone, "message": f"Deleted {len(gone)} archived skill(s) for good"}


# ------------------------------------------------------------------ backups
def _bdir(uid):
    d = _dir(uid).parent / "skills-backups"
    d.mkdir(exist_ok=True)
    return d


def backup(uid, reason="manual"):
    name = time.strftime("%Y%m%d-%H%M%S") + "-" + re.sub(r"[^a-z0-9]+", "-", reason.lower())[:20] + ".zip"
    root = _dir(uid)
    with zipfile.ZipFile(_bdir(uid) / name, "w", zipfile.ZIP_DEFLATED) as z:
        for f in root.rglob("*"):
            if f.is_file() and ".history" not in f.parts:
                z.write(f, f.relative_to(root))
    for old in sorted(_bdir(uid).glob("*.zip"))[:-KEEP_BACKUPS]:
        old.unlink()
    return name


def list_backups(uid):
    return [{"name": f.name, "size": f.stat().st_size} for f in sorted(_bdir(uid).glob("*.zip"), reverse=True)]


def rollback(uid, name):
    f = _bdir(uid) / os.path.basename(name or "")
    if not f.is_file():
        raise ValueError("no such backup")
    backup(uid, "before-rollback")
    root = _dir(uid)
    for child in list(root.iterdir()):
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    with zipfile.ZipFile(f) as z:
        for m in z.namelist():
            target = (root / m).resolve()
            if root.resolve() not in target.parents:
                raise ValueError("unsafe backup")
        z.extractall(root)
    return {"ok": True, "message": f"Skills put back from {f.name}"}


# ------------------------------------------------------------------ the run
def run(uid, dry_run=False, consolidate=None):
    cfg = _cfg()
    rows = [r for r in status(uid)["skills"] if r["manageable"]]
    to_stale = [r["name"] for r in rows if r["due"] == "stale" and r["state"] != "stale"]
    to_archive = [r["name"] for r in rows if r["due"] == "archive"]
    report = {"dry_run": dry_run, "stale": to_stale, "archived": to_archive, "merged": [],
              "checked": len(rows), "when": time.time()}
    if consolidate is None:
        consolidate = cfg["consolidate"]
    if not dry_run:
        changed = bool(to_stale or to_archive)
        if changed or consolidate:
            report["backup"] = backup(uid, "curator")
        for n in to_stale:
            _set(uid, n, state="stale")
        for n in to_archive:
            archive(uid, n)
        if consolidate:
            report["merged"] = _consolidate(uid)
        _write(_meta_file(uid), {"last_run": time.time(), "report": report})
    elif consolidate:
        report["note"] = "A dry run does not ask the model to merge skills."
    return report


MERGE_SYSTEM = (
    "You tidy a library of agent skills. Find groups of 2 to 4 skills that are narrow variants of the same job and "
    "should become ONE broader skill. Only merge when it clearly helps. Reply with JSON only: "
    '{"merges":[{"into":"new-or-existing-name","from":["name1","name2"],"content":"full SKILL.md with frontmatter name and description"}]}. '
    'Use {"merges":[]} when nothing should be merged. Keep every useful step from the originals.')


def _consolidate(uid, max_merges=3):
    from ..agent import llm
    p = llm.get_provider()
    if p.name == "demo":
        return []
    rows = [r for r in status(uid)["skills"] if r["manageable"]]
    if len(rows) < 2:
        return []
    listing = "\n\n".join(f"### {r['name']}\n{loader.read(uid, r['name'])[:1200]}" for r in rows[:40])
    try:
        out = p.chat(MERGE_SYSTEM, [{"role": "user", "content": listing}], [], meta={"purpose": "curator"})
        m = re.search(r"\{.*\}", out.get("text") or "", re.S)
        plan = json.loads(m.group(0)).get("merges", []) if m else []
    except Exception:  # noqa: BLE001 - a failed merge pass changes nothing
        return []
    names, done = {r["name"] for r in rows}, []
    for mg in plan[:max_merges]:
        try:
            into, srcs, content = mg["into"], list(mg["from"]), mg["content"]
            if not srcs or not set(srcs) <= names or len(srcs) > 4:
                continue
            loader.validate(into, content)
            if into in names:
                loader.edit(uid, into, content)
            else:
                loader.create(uid, into, content, agent_created=True, check_similar=False)
            for s in srcs:
                if s != into:
                    archive(uid, s)
            done.append({"into": into, "from": [s for s in srcs if s != into]})
        except (KeyError, TypeError, ValueError):
            continue
    return done


def maybe_run(uid=None):
    """Called every scheduler tick. Runs the curator when it is due and nobody is chatting."""
    uid = uid or config.OWNER
    cfg = _cfg()
    if not cfg["enabled"]:
        return None
    meta = _read(_meta_file(uid), {})
    now = time.time()
    if now - (meta.get("last_run") or 0) < cfg["interval_hours"] * 3600:
        return None
    recent = sessions.list_sessions(uid, 1)
    if recent and now - (recent[0]["updated"] or 0) < cfg["min_idle_hours"] * 3600:
        return None
    return run(uid)
