"""Checkpoints: before the agent changes files, the whole workspace is saved so you can go back (/rollback).

How it works (no git needed): every file is stored once by its SHA-256 in an object folder, and a checkpoint is a small
list "path -> hash". Taking a checkpoint of an unchanged workspace costs nothing. At most one checkpoint is taken per
turn. Restoring first takes a "before rollback" checkpoint, so a rollback can itself be undone.
Your real project folders are never touched, only the agent's own workspace.
"""
import hashlib
import json
import pathlib
import shutil
import time

from . import config, store

SKIP_DIRS = {".git", ".checkpoints", "node_modules", "__pycache__", ".venv", "venv", ".cache", ".mypy_cache"}
MAX_FILES = 4000
MAX_FILE = 5_000_000
MAX_TOTAL = 150_000_000
KEEP = 50


def _root(uid):
    d = config.DATA_DIR / "users" / uid / "checkpoints"
    (d / "objects").mkdir(parents=True, exist_ok=True)
    (d / "snaps").mkdir(exist_ok=True)
    return d


def enabled():
    return bool(store.get("checkpoints.enabled", True))


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _scan(ws):
    """Returns ({rel: (path, size)}, note). Skips big files, symlinks and junk folders."""
    ws = pathlib.Path(ws).resolve()
    out, total, note = {}, 0, ""
    stack = [ws]
    while stack:
        d = stack.pop()
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for p in entries:
            if p.is_symlink():
                continue
            if p.is_dir():
                if p.name not in SKIP_DIRS:
                    stack.append(p)
            elif p.is_file():
                try:
                    size = p.stat().st_size
                except OSError:
                    continue
                if size > MAX_FILE:
                    note = "some files over 5 MB were not saved"
                    continue
                total += size
                if len(out) >= MAX_FILES or total > MAX_TOTAL:
                    return out, "workspace too large: only part of it was saved"
                out[str(p.relative_to(ws))] = (p, size)
    return out, note


def _snaps(uid):
    d = _root(uid) / "snaps"
    rows = []
    for f in sorted(d.glob("*.json"), reverse=True):  # newest first (ids are timestamps)
        try:
            rows.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return rows


def _manifest(items):
    return {rel: {"sha": _sha(p), "size": size} for rel, (p, size) in items.items()}


def take(uid, ws, label, session_id=None, force=False):
    """Save the workspace. Returns the checkpoint dict, or None if nothing changed since the last one."""
    root = _root(uid)
    items, note = _scan(ws)
    files = _manifest(items)
    last = (_snaps(uid) or [None])[0]
    if last and last["files"] == files and not force:
        return None
    for rel, (p, _) in items.items():
        dest = root / "objects" / files[rel]["sha"][:2] / files[rel]["sha"]
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, dest)
    stamp = int(time.time() * 1000)
    if last:
        stamp = max(stamp, int(last["id"]) + 1)   # ids must be unique and increasing, even within one millisecond
    cid = f"{stamp:013d}"
    snap = {"id": cid, "ts": time.time(), "label": (label or "checkpoint")[:120], "session": session_id,
            "files": files, "note": note}
    (root / "snaps" / f"{cid}.json").write_text(json.dumps(snap), encoding="utf-8")
    prune(uid)
    return snap


def maybe(ctx, label):
    """Called by the file and terminal tools. At most one checkpoint per turn."""
    if not enabled() or getattr(ctx, "cp_done", False):
        return None
    ctx.cp_done = True
    try:
        return take(ctx.uid, ctx.workspace, label, ctx.session_id)
    except Exception:  # noqa: BLE001 - a failed checkpoint must never stop the work
        return None


def list_all(uid):
    out = []
    for n, s in enumerate(_snaps(uid), 1):
        out.append({"n": n, "id": s["id"], "ts": s["ts"], "label": s["label"], "files": len(s["files"]),
                    "session": s.get("session"), "note": s.get("note", "")})
    return out


def resolve(uid, ref):
    """ref is 1,2,3 (1 = newest) or a full id."""
    snaps = _snaps(uid)
    ref = str(ref).strip()
    if ref.isdigit() and 1 <= int(ref) <= len(snaps) and len(ref) < 6:
        return snaps[int(ref) - 1]
    for s in snaps:
        if s["id"] == ref:
            return s
    raise ValueError("no such checkpoint. Send /rollback to see the list.")


def diff(uid, ws, ref):
    snap = resolve(uid, ref)
    items, _ = _scan(ws)
    now = _manifest(items)
    then = snap["files"]
    return {"id": snap["id"], "label": snap["label"],
            "added": sorted(set(now) - set(then)),       # exist now, did not then (a restore would delete them)
            "removed": sorted(set(then) - set(now)),     # existed then, gone now (a restore brings them back)
            "changed": sorted(r for r in set(now) & set(then) if now[r]["sha"] != then[r]["sha"])}


def _inside(ws, rel):
    base = pathlib.Path(ws).resolve()
    p = (base / rel).resolve()
    if p != base and base not in p.parents:
        raise ValueError("unsafe path in checkpoint")
    return p


def _put(uid, ws, rel, meta):
    src = _root(uid) / "objects" / meta["sha"][:2] / meta["sha"]
    if not src.exists():
        raise ValueError(f"the saved copy of {rel} is missing")
    dest = _inside(ws, rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dest)


def restore(uid, ws, ref, path=None, session_id=None):
    snap = resolve(uid, ref)
    take(uid, ws, f"before rollback to {snap['label'][:60]}", session_id)  # so this rollback can be undone
    if path:
        rel = str(pathlib.PurePosixPath(path))
        if rel in snap["files"]:
            _put(uid, ws, rel, snap["files"][rel])
            return {"restored": [rel], "deleted": [], "label": snap["label"]}
        p = _inside(ws, rel)
        if p.is_file():
            p.unlink()
            return {"restored": [], "deleted": [rel], "label": snap["label"]}
        raise ValueError("that file is not in this checkpoint and does not exist now")
    d = diff(uid, ws, snap["id"])
    for rel in d["removed"] + d["changed"]:
        _put(uid, ws, rel, snap["files"][rel])
    for rel in d["added"]:
        p = _inside(ws, rel)
        if p.is_file():
            p.unlink()
    return {"restored": d["removed"] + d["changed"], "deleted": d["added"], "label": snap["label"]}


def latest_with_different(uid, ws, rel):
    """Newest checkpoint whose copy of rel differs from the file now (used by rollback(path=...))."""
    p = _inside(ws, rel)
    now = _sha(p) if p.is_file() else None
    for s in _snaps(uid):
        meta = s["files"].get(rel)
        if (meta["sha"] if meta else None) != now and meta:
            return s
    return None


def prune(uid, keep=None):
    keep = int(keep or store.get("checkpoints.keep") or KEEP)
    root = _root(uid)
    snaps = _snaps(uid)
    for s in snaps[keep:]:
        try:
            (root / "snaps" / f"{s['id']}.json").unlink()
        except OSError:
            pass
    live = {m["sha"] for s in snaps[:keep] for m in s["files"].values()}
    freed = 0
    for sub in (root / "objects").iterdir():
        for obj in sub.iterdir():
            if obj.name not in live:
                freed += obj.stat().st_size
                obj.unlink()
    return {"kept": min(len(snaps), keep), "freed_bytes": freed}


def size(uid):
    return sum(f.stat().st_size for f in (_root(uid) / "objects").rglob("*") if f.is_file())
