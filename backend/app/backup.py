"""Backups: one zip with everything that makes this agent yours (memory, skills, chats, settings, team, board, knowledge).

 - Databases are copied with SQLite's own backup call, so a backup taken while TiTia is working is still whole.
 - Secrets (model keys, API keys, vault, webhook secrets, chat-app pairings) are left OUT unless you ask to include them.
   A backup without secrets is safe to keep in cloud storage; after restoring it you enter the keys again.
 - The audit log is saved in the zip for safekeeping, but a restore never rolls it back.
 - The zip lists every file with a SHA-256 checksum. Restore checks them, refuses odd paths (no ../, no absolute paths, no links),
   and first takes a safety backup of what is there now, so a restore can be undone.
"""
import hashlib
import io
import json
import re
import sqlite3
import stat
import tempfile
import time
import zipfile

from . import config, governance

VERSION = config.VERSION
SECRET_FILES = {"connections.json", "apikeys.json", "secrets.json", "hooks-secrets.json", "vault.json", "pairing.json"}
TOP_FILES = {"config.json", "personalities.json", "profiles.json", "jobs.json", "kanban.db", "analytics.db"} | SECRET_FILES
SKIP_DIRS = {"backups", "profiles-trash", "checkpoints", "cron_output", ".checkpoints", "skills-backups", "__pycache__", "node_modules", ".git"}
MAX_FILE = 200 * 1024 * 1024
MAX_TOTAL = 2 * 1024 ** 3
KEEP = 10
ALLOWED = re.compile(r"^(manifest\.json|[A-Za-z0-9._-]+\.(json|db|log)|users/[A-Za-z0-9._-]+/.+)$")
NAME_RE = re.compile(r"^(?:titia|mira)-backup-\d{8}-\d{6}(-\d+)?\.zip$")   # mira-backup-* were made before the rename


def dir_():
    d = config.DATA_DIR / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _is_db(p):
    return p.suffix == ".db"


def _wanted(rel, include_secrets, include_workspace):
    parts = rel.split("/")
    if any(p in SKIP_DIRS for p in parts[:-1]) and not (parts[0] == "users" and parts[2:3] == ["workspace"]):
        return False
    if parts[0] == "users":
        if len(parts) < 3:
            return False
        if parts[2] == "workspace" and not include_workspace:
            return False
        return not any(p in SKIP_DIRS - {"workspace"} for p in parts[2:-1]) and not parts[-1].endswith(("-wal", "-shm", ".tmp"))
    if "/" in rel:
        return False
    if rel in SECRET_FILES:
        return include_secrets
    return rel in TOP_FILES or re.fullmatch(r"audit(-[A-Za-z0-9._-]+)?\.log", rel) is not None


def _snapshot_db(path):
    """A consistent copy of a live SQLite file."""
    src = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    out = sqlite3.connect(":memory:")
    try:
        src.backup(out)
        raw = out.serialize()
    finally:
        out.close()
        src.close()
    return bytes(raw)


def create(include_secrets=False, include_workspace=True, label=""):
    root = config.DATA_DIR
    stamp = time.strftime("%Y%m%d-%H%M%S")
    name = f"titia-backup-{stamp}.zip"
    n = 1
    while (dir_() / name).exists():
        name, n = f"titia-backup-{stamp}-{n}.zip", n + 1
    entries, total = [], 0
    tmp = dir_() / (name + ".part")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(root.rglob("*")):
            if p.is_symlink() or not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if not _wanted(rel, include_secrets, include_workspace):
                continue
            try:
                if _is_db(p):
                    data = _snapshot_db(p)
                else:
                    if p.stat().st_size > MAX_FILE:
                        continue
                    data = p.read_bytes()
            except (OSError, sqlite3.Error):
                continue
            total += len(data)
            if total > MAX_TOTAL:
                tmp.unlink(missing_ok=True)
                raise ValueError("the backup would be larger than 2 GB. Leave out the workspace files, or clean up first")
            z.writestr(rel, data)
            entries.append({"path": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
        manifest = {"app": "titia", "version": VERSION, "created": time.time(), "label": str(label)[:80],
                    "secrets_included": bool(include_secrets), "workspace_included": bool(include_workspace), "files": entries}
        z.writestr("manifest.json", json.dumps(manifest, indent=1))
    tmp.rename(dir_() / name)
    _prune()
    governance.log("backup", actor="owner", action="create", name=name, files=len(entries), secrets=bool(include_secrets))
    return info(name)


def info(name):
    p = _path(name)
    out = {"name": name, "size": p.stat().st_size, "modified": p.stat().st_mtime}
    try:
        with zipfile.ZipFile(p) as z:
            m = json.loads(z.read("manifest.json"))
        out.update({"created": m.get("created"), "files": len(m.get("files", [])), "secrets_included": m.get("secrets_included"),
                    "workspace_included": m.get("workspace_included"), "label": m.get("label", ""), "version": m.get("version")})
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        out["broken"] = True
    return out


def _path(name):
    if not NAME_RE.match(name or ""):
        raise ValueError("bad backup name")
    p = dir_() / name
    if not p.is_file():
        raise ValueError("no such backup")
    return p


def _order(p):
    m = re.fullmatch(r"(?:titia|mira)-backup-(\d{8}-\d{6})(?:-(\d+))?\.zip", p.name)
    return (m[1], int(m[2] or 0)) if m else ("", 0)


def list_all():
    return [info(p.name) for p in sorted(dir_().glob("*-backup-*.zip"), key=_order, reverse=True) if NAME_RE.match(p.name)]


def read_bytes(name):
    return _path(name).read_bytes()


def remove(name):
    _path(name).unlink()
    governance.log("backup", actor="owner", action="delete", name=name)


def _prune():
    zips = sorted((p for p in dir_().glob("*-backup-*.zip") if NAME_RE.match(p.name)), key=_order)
    for old in zips[:-KEEP]:
        old.unlink(missing_ok=True)


def verify(name):
    """Check a backup without touching anything. Returns the manifest; raises ValueError with the reason."""
    p = _path(name)
    try:
        z = zipfile.ZipFile(p)
    except zipfile.BadZipFile:
        raise ValueError("this is not a valid zip file") from None
    with z:
        try:
            m = json.loads(z.read("manifest.json"))
        except (KeyError, ValueError):
            raise ValueError("manifest.json is missing: this is not a TiTia backup") from None
        if m.get("app") not in ("titia", "mira"):
            raise ValueError("this is not a TiTia backup")
        want = {e["path"]: e for e in m.get("files", [])}
        total = 0
        for zi in z.infolist():
            if zi.filename == "manifest.json":
                continue
            if zi.is_dir():
                continue
            if stat.S_ISLNK(zi.external_attr >> 16):
                raise ValueError(f"refused: {zi.filename} is a link")
            fn = zi.filename
            if fn.startswith("/") or "\\" in fn or ".." in fn.split("/") or not ALLOWED.match(fn):
                raise ValueError(f"refused: unexpected path {fn!r}")
            if fn not in want:
                raise ValueError(f"refused: {fn} is not listed in the manifest")
            total += zi.file_size
            if zi.file_size > MAX_FILE or total > MAX_TOTAL:
                raise ValueError("refused: the backup is larger than the allowed size")
            data = z.read(zi)
            if hashlib.sha256(data).hexdigest() != want[fn]["sha256"]:
                raise ValueError(f"damaged: {fn} does not match its checksum")
        missing = set(want) - {zi.filename for zi in z.infolist()}
        if missing:
            raise ValueError("damaged: files are missing: " + ", ".join(sorted(missing)[:3]))
    return m


def restore(name, only=None):
    """Put the files of a backup back. Takes a safety backup first. only: optional list of top-level names (e.g. ['users'])."""
    m = verify(name)
    safety = create(include_secrets=True, include_workspace=True, label=f"before restoring {name}")
    root = config.DATA_DIR
    n = 0
    with zipfile.ZipFile(_path(name)) as z:
        for zi in z.infolist():
            fn = zi.filename
            if fn == "manifest.json" or zi.is_dir():
                continue
            if only and fn.split("/")[0] not in only:
                continue
            if re.fullmatch(r"audit(-[A-Za-z0-9._-]+)?\.log", fn):
                continue          # the audit log is evidence: a restore must never roll it back
            dest = root / fn
            if root.resolve() not in dest.resolve().parents:
                raise ValueError(f"refused: {fn}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(dest.name + ".restoring")
            tmp.write_bytes(z.read(zi))
            for sfx in ("-wal", "-shm"):
                dest.with_name(dest.name + sfx).unlink(missing_ok=True)
            tmp.replace(dest)
            n += 1
    from .memory import sessions
    sessions._ready.clear()
    from . import store
    store._load()
    governance.reset_head()
    governance.log("backup", actor="owner", action="restore", name=name, files=n)
    return {"ok": True, "restored": n, "safety_backup": safety["name"], "secrets_in_backup": m.get("secrets_included")}
