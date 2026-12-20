#!/usr/bin/env python3
"""titia: the command-line tool for TiTia AI Agent.

It talks to the TiTia server that is already running on this machine (over http://127.0.0.1), so a chat started here
and a chat started in the web app share the same memory, skills and settings. Python standard library only.

    titia chat          talk to TiTia in the terminal
    titia ask "..."     one question, answer on stdout (pipe text in with:  cat notes.txt | titia ask "summarise")
    titia setup         pick a model, add your API key, optionally connect Telegram
    titia status        is it running, which model, which channels
    titia doctor        health check with plain-word fixes
    run  titia help     for the rest
"""
import getpass
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent                       # the folder that holds backend/, web/ and VERSION
ENV_FILE = pathlib.Path(os.environ.get("TITIA_ENV_FILE") or "/etc/titia/titia.env")
SERVICE = os.environ.get("TITIA_SERVICE", "titia")


# ------------------------------------------------------------------ where is the server, and what is the key
def _env_file():
    out = {}
    try:
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def _setting(*names, default=""):
    ef = _env_file()
    for n in names:
        if os.environ.get(n):
            return os.environ[n]
    for n in names:
        if ef.get(n):
            return ef[n]
    return default


def version():
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "unknown"


def base_url():
    u = _setting("TITIA_URL")
    if u:
        return u.rstrip("/")
    return f"http://127.0.0.1:{_setting('TITIA_PORT', 'PORT', default='8765')}"


def data_dir():
    return pathlib.Path(_setting("DATA_DIR", default=str(ROOT / "data")))


def api_key():
    k = _setting("TITIA_API_KEY", "AGENT_API_KEY")
    if k:
        return k
    f = data_dir() / ".api_key"
    try:
        return f.read_text(encoding="utf-8").strip()
    except PermissionError:
        raise CliError(f"Can't read the key file {f} (permission denied). Run this with sudo, or set TITIA_API_KEY.") from None
    except OSError:
        raise CliError(f"No key found at {f}. Is TiTia installed and started once? Or set TITIA_API_KEY.") from None


class CliError(Exception):
    pass


class ApiError(CliError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ------------------------------------------------------------------ output
def _tty(stream):
    try:
        return stream.isatty() and not os.environ.get("NO_COLOR")
    except (AttributeError, ValueError):
        return False


def paint(text, code, stream=None):
    return f"\033[{code}m{text}\033[0m" if _tty(stream or sys.stdout) else text


def dim(t, stream=None):
    return paint(t, "2", stream)


def say(*a):
    print(*a, flush=True)


def note(*a):
    print(*a, file=sys.stderr, flush=True)


# ------------------------------------------------------------------ talking to the server
def _request(method, path, body=None, timeout=30, stream=False):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base_url() + path, data=data, method=method,
                                 headers={"Authorization": "Bearer " + api_key(), "Content-Type": "application/json", "Accept": "application/json"})
    try:
        r = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(raw).get("error") or raw
        except ValueError:
            msg = raw
        if e.code == 401:
            msg = "The key was refused. Check TITIA_API_KEY or the key in " + str(data_dir() / ".api_key")
        elif e.code == 403:
            msg = "That key is not allowed to do this (it needs the owner key)."
        elif e.code == 429:
            msg = "Too many wrong keys from this address. Wait a few minutes."
        raise ApiError(e.code, str(msg)) from None
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        reason = getattr(e, "reason", e)
        raise CliError(f"Can't reach TiTia at {base_url()} ({reason}).\n  Start it with:  titia start    (or: sudo systemctl start {SERVICE})") from None
    if stream:
        return r
    with r:
        raw = r.read().decode("utf-8", "replace")
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {"text": raw}


def get(path, **kw):
    return _request("GET", path, **kw)


def post(path, body=None, **kw):
    return _request("POST", path, {} if body is None else body, **kw)


def put(path, body, **kw):
    return _request("PUT", path, body, **kw)


def delete(path, **kw):
    return _request("DELETE", path, **kw)


def sse_events(resp):
    """Yields (event, data) from a text/event-stream response."""
    ev, buf = "message", []
    for raw in resp:
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        if line == "":
            if buf:
                text = "\n".join(buf)
                try:
                    data = json.loads(text)
                except ValueError:
                    data = {"text": text}
                yield ev, data
            ev, buf = "message", []
        elif line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:"):
            buf.append(line[5:].lstrip())


# ------------------------------------------------------------------ small input helpers (tests replace these)
def _input(prompt=""):
    return input(prompt)


def _secret(prompt=""):
    return getpass.getpass(prompt)


def _interactive():
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _confirm(question, default=False):
    if not _interactive():
        return default
    a = _input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    return default if not a else a.startswith("y")


# ------------------------------------------------------------------ chat
def _short(args):
    for v in (args or {}).values():
        if isinstance(v, str) and v:
            v = " ".join(v.split())
            return v if len(v) <= 70 else v[:67] + "..."
    return ""


class Turn:
    """Prints one streamed answer and handles approval questions."""

    def __init__(self, interactive, quiet=False):
        self.sid, self.interactive, self.quiet, self.text, self.denied = None, interactive, quiet, [], 0
        self.at_line_start = True

    def handle(self, ev, d):
        if ev == "session":
            self.sid = d.get("id")
        elif ev == "token":
            t = d.get("text", "")
            self.text.append(t)
            sys.stdout.write(t)
            sys.stdout.flush()
            self.at_line_start = t.endswith("\n")
        elif ev == "tool" and not self.quiet:
            self._line(dim(f"  · {d.get('name')} {_short(d.get('args'))}".rstrip(), sys.stderr))
        elif ev == "tool_result" and not self.quiet and d.get("ok") is False:
            self._line(paint(f"  ✗ {d.get('name')}: {d.get('summary', '')}", "33", sys.stderr))
        elif ev == "approval":
            self._approval(d)
        elif ev == "goal" and not self.quiet:
            self._line(dim(f"  [goal] {d.get('message') or d.get('status') or ''}".rstrip(), sys.stderr))
        elif ev in ("budget", "revised") and d.get("message"):
            self._line(paint("  ! " + d["message"], "33", sys.stderr))
        elif ev == "route" and not self.quiet:
            self._line(dim(f"  (answered by the quick model {d.get('model', '')})".replace(" )", ")"), sys.stderr))

    def _line(self, s):
        if not self.at_line_start:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self.at_line_start = True
        note(s)

    def _approval(self, d):
        self._line(paint(f"TiTia wants to: {d.get('detail', '')}", "1;33", sys.stderr))
        if d.get("reason"):
            note("  why it asks: " + d["reason"])
        if not self.interactive:
            self.denied += 1
            note("  not allowed: nobody here to approve (use  titia chat  to answer these questions).")
            post(f"/v1/approvals/{d['id']}", {"approve": False})
            return
        a = _input("  Allow this? [y]es / [n]o / [a]lways for this kind: ").strip().lower()
        post(f"/v1/approvals/{d['id']}", {"approve": a[:1] in ("y", "a"), "remember": a[:1] == "a"})
        self.at_line_start = True


def run_turn(text, sid=None, interactive=True, quiet=False):
    """Sends one message and prints the streamed reply. Returns the Turn."""
    turn = Turn(interactive, quiet)
    body = {"message": text}
    if sid:
        body["session_id"] = sid
    resp = _request("POST", "/v1/chat", body, timeout=900, stream=True)
    try:
        for ev, d in sse_events(resp):
            turn.handle(ev, d)
            if ev == "done":
                break
    except KeyboardInterrupt:
        if turn.sid:
            try:
                post("/v1/chat/stop", {"session_id": turn.sid}, timeout=5)
            except CliError:
                pass
        raise
    finally:
        resp.close()
    if not turn.at_line_start:
        sys.stdout.write("\n")
        sys.stdout.flush()
    return turn


def cmd_ask(args):
    sid, quiet, words = None, False, []
    it = iter(args)
    for a in it:
        if a in ("-s", "--session"):
            sid = next(it, None)
        elif a in ("-q", "--quiet"):
            quiet = True
        else:
            words.append(a)
    text = " ".join(words).strip()
    if not _interactive():
        piped = sys.stdin.read()
        if piped.strip():
            text = (text + "\n\n" + piped).strip() if text else piped.strip()
    if not text:
        raise CliError('Say what to ask:  titia ask "what is on my list today?"')
    if len(text) > 20000:
        raise CliError(f"That is {len(text):,} characters; the limit for one message is 20,000. Cut it down or add the file under Knowledge.")
    turn = run_turn(text, sid, interactive=_interactive(), quiet=quiet)
    return 1 if (turn.denied and not "".join(turn.text).strip()) else 0


def cmd_chat(args):
    sid, cont = None, False
    it = iter(args)
    for a in it:
        if a in ("-s", "--session"):
            sid = next(it, None)
        elif a in ("-c", "--continue"):
            cont = True
    st = get("/v1/status")
    if cont and not sid:
        mine = [s for s in get("/v1/sessions").get("sessions", []) if s.get("platform") in ("web", "cli")]
        sid = mine[0]["id"] if mine else None
    try:
        import readline  # noqa: F401  (gives arrow keys and history)
    except ImportError:
        pass
    model = st.get("model") or "demo mode"
    say(paint(f"{st.get('agent', 'TiTia')} {st.get('version', '')}", "1") + dim(f"  ·  {model}  ·  /help for commands, Ctrl-D to leave"))
    if st.get("demo"):
        note(paint("No model is set up yet, so answers are a built-in demo. Run:  titia setup", "33", sys.stderr))
    while True:
        try:
            line = _input(paint("you> ", "36"))
            while line.endswith("\\"):
                line = line[:-1] + "\n" + _input("...> ")
        except EOFError:
            say()
            return 0
        except KeyboardInterrupt:
            say("\n(Ctrl-D leaves)")
            continue
        line = line.strip()
        if not line:
            continue
        if line in ("/exit", "/quit", "exit", "quit"):
            return 0
        try:
            turn = run_turn(line, sid, interactive=True)
            sid = turn.sid or sid
        except KeyboardInterrupt:
            say(dim("\n(stopped)"))
        except ApiError as e:
            note(paint(f"error: {e}", "31", sys.stderr))


# ------------------------------------------------------------------ information
def cmd_status(args):
    st = get("/v1/status")
    ch = get("/api/channels")
    model = st.get("model") or ("none" if not st.get("ready") else "")
    say(f"{st.get('agent', 'TiTia')} {st.get('version')}   {paint('running', '32')}   {base_url()}")
    say(f"  model       {model}" + ("   (demo: no real model yet, run  titia setup)" if st.get("demo") else "") + (f"   problem: {st['problem']}" if st.get("problem") else ""))
    tg, wa = ch.get("telegram", {}), ch.get("whatsapp", {})
    say("  channels    " + ", ".join(f"{n} {'on' if c.get('running') else 'off'}" for n, c in (("telegram", tg), ("whatsapp", wa))))
    say(f"  chats {st.get('sessions')}   skills {st.get('skills')}   scheduled jobs {st.get('jobs')}   approvals {st.get('approvals')}")
    try:
        gov = get("/api/governance")
        b = gov.get("budget") or {}
        if b.get("cap"):
            say(f"  budget      {b['used']:,} of {b['cap']:,} tokens this month ({b['pct']}%)")
    except CliError:
        pass
    if st.get("pending_approvals"):
        say(paint(f"  {st['pending_approvals']} command(s) waiting for approval: open the web app or use  titia chat", "33"))
    svc = _service_state()
    if svc:
        say(f"  service     {svc}")
    return 0


def cmd_doctor(args):
    d = get("/api/doctor", timeout=60)
    mark = {"ok": paint("ok  ", "32"), "warn": paint("warn", "33"), "fail": paint("FAIL", "31")}
    for c in d["checks"]:
        say(f"  {mark.get(c['status'], c['status'])}  {c['title']}" + (f"  {dim(c['detail'])}" if c.get("detail") else ""))
        if c["status"] != "ok" and c.get("fix"):
            say(f"        fix: {c['fix']}")
    n = d["counts"]
    say(f"\n{n['ok']} ok, {n['warn']} to look at, {n['fail']} failing")
    return 1 if n["fail"] else 0


def cmd_key(args):
    if args and args[0] == "new":
        rest = args[1:]
        scope = "admin" if "--admin" in rest else "chat"
        name = " ".join(a for a in rest if not a.startswith("--")) or "cli-key"
        r = post("/api/keys", {"name": name, "scope": scope})
        say(r["key"])
        note(f"(a {scope} key named “{name}”; copy it now, it is not shown again)")
        return 0
    say(api_key())
    return 0


def cmd_password(args):
    """titia password [reset] [--user NAME]   a new random password, printed once
       titia password set [--user NAME]       type your own"""
    args = list(args)
    user = None
    if "--user" in args:
        i = args.index("--user")
        user = args[i + 1] if i + 1 < len(args) else None
        if not user:
            raise CliError("--user needs a name, for example:  titia password --user alice")
        del args[i:i + 2]
    mode = args[0] if args else "reset"
    body = {"username": user} if user else {}
    if mode == "init":                                   # used by the installer: only make one if there is none yet
        if get("/api/account").get("has_password"):
            say("EXISTS")
            return 0
        mode = "reset"
    if mode == "set":
        if not _interactive():
            raise CliError("`titia password set` asks you to type the password; run it in a terminal.")
        a = _secret("New password (10 characters or more; not shown): ")
        if a != _secret("Type it again: "):
            raise CliError("The two passwords differ. Nothing was changed.")
        r = post("/api/account/reset", {**body, "password": a})
        say(f"Password changed. User name: {r['username']}")
    elif mode == "reset":
        r = post("/api/account/reset", body)
        say(f"User name: {r['username']}")
        say(f"Password : {r['password']}")
        note("(shown once; every browser was signed out. Sign in at the address from:  titia url)")
    else:
        raise CliError("Use:  titia password   or   titia password set   (add --user NAME to change the user name)")
    return 0


def cmd_url(args):
    port = base_url().rsplit(":", 1)[-1]
    pub = _setting("TITIA_PUBLIC_URL")
    try:
        user = get("/api/account").get("username") or ""
    except (ApiError, CliError):
        user = ""
    say(pub or base_url())
    if user:
        say(f"User name: {user}")
        note("Password : the one shown when TiTia was installed. Lost it?  sudo titia password")
    if pub.startswith("http://"):
        note("\nThis address is plain http: your password is not encrypted on the way. Fix it with:  sudo titia https your.domain.com")
    elif not pub:
        note(f"\nFrom your own computer, reach it safely with:\n  ssh -L {port}:127.0.0.1:{port} YOU@THIS-SERVER\nthen open http://127.0.0.1:{port}\n"
             "For a public HTTPS address on your own domain:  sudo titia https your.domain.com")
    return 0


def cmd_sessions(args):
    n = int(args[0]) if args and args[0].isdigit() else 15
    rows = get("/v1/sessions").get("sessions", [])[:n]
    if not rows:
        say("No chats yet.")
    for s in rows:
        when = time.strftime("%b %d %H:%M", time.localtime(s["updated"]))
        say(f"  {s['id']}  {when}  {s['platform']:<9} {s['title'][:60]}")
    if rows:
        say(dim("\nContinue one with:  titia chat -s ID     or the latest with:  titia chat -c"))
    return 0


def cmd_models(args):
    if args and args[0] == "use":
        if len(args) < 3:
            raise CliError("Usage: titia models use CONNECTION_ID MODEL")
        put("/api/config", {"model": {"connection": args[1], "model": args[2]}})
        say(f"Main model is now {args[2]}.")
        return 0
    cfg = get("/api/config")["settings"]
    conns = {c["id"]: c for c in get("/api/connections")["connections"]}
    chain = [cfg.get("model") or {}] + list(cfg.get("fallbacks") or [])
    if not conns:
        say("No model connections yet. Run:  titia setup")
        return 0
    say("Models in use (first = main, others are backups):")
    for i, m in enumerate(chain):
        if m.get("model"):
            c = conns.get(m.get("connection"), {})
            say(f"  {i + 1}. {m['model']}   via {c.get('label') or c.get('provider') or m.get('connection')}   ({m.get('connection')})")
    say("\nConnections:")
    for c in conns.values():
        keys = c.get("keys") or []
        say(f"  {c['id']}  {c.get('label') or c.get('provider')}  {len(keys)} key(s)")
    return 0


# ------------------------------------------------------------------ setup wizard
def _pick(question, options, default=None):
    """options: list of (value, label). Returns the chosen value."""
    for i, (_, label) in enumerate(options, 1):
        say(f"  {i:>2}. {label}")
    while True:
        a = _input(f"{question}" + (f" [{default}]" if default else "") + ": ").strip()
        if not a and default:
            a = str(default)
        if a.isdigit() and 1 <= int(a) <= len(options):
            return options[int(a) - 1][0]
        say("  Type one of the numbers above.")


def add_model(provider, api_key_value, model="", label="", base_url_value=""):
    """Creates the connection, tests the model, sets it as the main model. Returns (connection id, model)."""
    body = {"provider": provider, "api_key": api_key_value, "label": label}
    if base_url_value:
        body["base_url"] = base_url_value
    cid = post("/api/connections", body)["id"]
    if not model:
        info = get(f"/api/connections/{cid}/models", timeout=60)
        models = info.get("models") or []
        if info.get("error") or not models:
            raise CliError("Could not list models: " + (info.get("error") or "the provider returned none") + "\n  Add one yourself:  titia models use " + cid + " MODEL_ID")
        free = [m for m in models if m.get("free")]
        shown = (free or models)[:12]
        say(f"\n{len(models)} models available" + (f", {len(free)} free." if free else ".") + "  Pick one" + (" (free ones first)" if free else "") + ", or type a model id:")
        for i, m in enumerate(shown, 1):
            say(f"  {i:>2}. {m['id']}" + ("   free" if m.get("free") else ""))
        a = _input("Model number or id: ").strip()
        model = shown[int(a) - 1]["id"] if a.isdigit() and 1 <= int(a) <= len(shown) else a
    if not model:
        raise CliError("No model chosen.")
    say(f"Testing {model} ...")
    t = post(f"/api/connections/{cid}/test", {"model": model}, timeout=90)
    if not t.get("ok"):
        raise CliError(f"The test failed: {t.get('error') or t}\n  The connection is saved. Try another model:  titia models use {cid} MODEL_ID")
    put("/api/config", {"model": {"connection": cid, "model": model}})
    say(paint(f"Works ({t.get('ms', '?')} ms). {model} is now the main model.", "32"))
    return cid, model


def setup_telegram(token, allowed_ids):
    put("/api/secrets", {"name": "TELEGRAM_BOT_TOKEN", "value": token})
    put("/api/config", {"channels": {"telegram": {"enabled": True, "allowed": [str(i) for i in allowed_ids]}}})
    for _ in range(20):
        time.sleep(0.5)
        if get("/api/channels")["telegram"].get("running"):
            return True
    return False


def cmd_setup(args):
    if not _interactive():
        raise CliError("setup asks questions, so run it in a terminal. To script it: titia models use CONNECTION MODEL")
    say(paint("TiTia setup", "1") + "  (Ctrl-C to stop; nothing is changed until you give a key)\n")
    st = get("/v1/status")
    if st.get("ready") and not st.get("demo"):
        say(f"A model is already set: {st.get('model')}.")
        if not _confirm("Add or change it anyway?"):
            return _setup_channels()
    provs = [p for p in get("/api/providers")["providers"] if p.get("id")]
    opts = [(p["id"], p["name"] + ("   (has free models)" if p.get("free") else "")) for p in provs]
    say("Which service gives TiTia its brain?")
    pid = _pick("Number", opts, default="1")
    prov = next(p for p in provs if p["id"] == pid)
    if prov.get("note"):
        say(dim("  " + prov["note"]))
    base = ""
    if pid == "custom" or not prov.get("base_url"):
        base = _input("Base URL (for example http://localhost:11434/v1): ").strip()
    key = ""
    if prov.get("needs_key", True):
        key = _secret("Paste the API key (it is not shown): ").strip()
        if not key:
            raise CliError("No key given.")
    elif pid == "custom":
        key = _secret("API key for that endpoint (not shown; press Enter if it needs none): ").strip()
    add_model(pid, key, base_url_value=base)
    return _setup_channels()


def _setup_channels():
    say()
    if _confirm("Connect a Telegram bot so you can talk to TiTia from your phone?"):
        say("Create a bot in Telegram with @BotFather and copy its token. Then find your own numeric user id with @userinfobot.")
        tok = _secret("Bot token (not shown): ").strip()
        ids = [x for x in _input("Your Telegram user id (several: separate with spaces): ").replace(",", " ").split() if x]
        if not tok:
            note("No token given, skipping Telegram.")
        elif not ids:
            note("Without your user id nobody could use the bot, so Telegram was not turned on.")
        else:
            ok = setup_telegram(tok, ids)
            say(paint("Telegram is running. Send your bot a message.", "32") if ok else
                paint("Saved, but the bot is not running yet. Check the token (titia doctor) and that this server can reach api.telegram.org.", "33"))
    say("\nDone. Try:  titia chat      or      titia ask \"hello\"")
    say(dim(f"Web app: {base_url()}  (see  titia url  for how to open it safely)"))
    return 0


def cmd_telegram(args):
    if len(args) < 2:
        raise CliError("Usage: titia telegram BOT_TOKEN YOUR_USER_ID [MORE_IDS...]")
    ok = setup_telegram(args[0], args[1:])
    say("Telegram is running." if ok else "Saved, but the bot is not running yet. Run  titia doctor.")
    return 0 if ok else 1


# ------------------------------------------------------------------ backups and batch
def cmd_backup(args):
    sub = args[0] if args else "create"
    if sub == "create":
        label = " ".join(args[1:]) if len(args) > 1 else "from the command line"
        r = post("/api/backups", {"label": label}, timeout=300)["backup"]
        say(f"Backup saved: {r['name']}  ({r.get('size', 0) / 1048576:.1f} MB)  in {data_dir() / 'backups'}")
        say(dim("Secrets are left out. Copy the whole data folder if you also want keys and the vault."))
        return 0
    if sub == "list":
        rows = get("/api/backups")["backups"]
        for b in rows:
            say(f"  {b['name']}  {b.get('size', 0) / 1048576:.1f} MB  " + time.strftime("%b %d %H:%M", time.localtime(b.get("created") or 0)))
        if not rows:
            say("No backups yet.  titia backup")
        return 0
    if sub == "restore":
        if len(args) < 2:
            raise CliError("Usage: titia backup restore NAME   (see  titia backup list)")
        name = args[1]
        post(f"/api/backups/{name}/verify", {}, timeout=120)
        if "--yes" not in args and not _confirm(f"Replace your current chats, memory and settings with {name}? A safety backup is made first."):
            say("Nothing changed.")
            return 1
        r = post(f"/api/backups/{name}/restore", {}, timeout=300)
        say("Restored. " + (f"Safety backup of the old state: {r['safety']}" if r.get("safety") else ""))
        return 0
    raise CliError("Usage: titia backup [create [label] | list | restore NAME]")


def cmd_batch(args):
    files = [a for a in args if not a.startswith("--")]
    if not files:
        raise CliError("Usage: titia batch FILE.txt [--out results.csv]   (one prompt per line)")
    out = None
    if "--out" in args:
        out = args[args.index("--out") + 1]
        files = [f for f in files if f != out]
    prompts = [ln.strip() for ln in pathlib.Path(files[0]).read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.startswith("#")]
    r = post("/api/batch", {"prompts": prompts, "name": pathlib.Path(files[0]).name})
    bid = r["id"]
    say(f"Running {r['total']} prompts...")
    while True:
        b = get(f"/api/batch/{bid}")
        done = sum(1 for i in b["items"] if i["status"] in ("done", "error", "skipped"))
        if b["status"] != "running":
            break
        sys.stderr.write(f"\r  {done}/{len(b['items'])}")
        sys.stderr.flush()
        time.sleep(1)
    sys.stderr.write("\r")
    errs = sum(1 for i in b["items"] if i["status"] == "error")
    say(f"Finished: {len(b['items']) - errs} answered, {errs} failed.")
    if out:
        resp = _request("GET", f"/api/batch/{bid}/download?format=csv", stream=True)
        with resp:
            pathlib.Path(out).write_bytes(resp.read())
        say(f"Results saved to {out}")
    else:
        for i in b["items"]:
            say(f"\n{i['n']}. {i['prompt'][:100]}\n{i['reply'] if i['status'] == 'done' else '[' + (i['error'] or i['status']) + ']'}")
    return 1 if errs else 0


# ------------------------------------------------------------------ the service on this machine
def _sudo():
    return [] if os.geteuid() == 0 or not shutil.which("sudo") else ["sudo"]


def _service_state():
    if not shutil.which("systemctl"):
        return ""
    try:
        r = subprocess.run(["systemctl", "is-active", SERVICE], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _run(cmd):
    try:
        return subprocess.call(cmd)
    except FileNotFoundError:
        raise CliError(f"{cmd[-1] if cmd[0] != 'sudo' else cmd[1]} is not available on this machine.") from None


def cmd_service(action, args):
    if not shutil.which("systemctl"):
        raise CliError("There is no systemd here. Start the server by hand:  python3 " + str(HERE / "run.py"))
    rc = _run(_sudo() + ["systemctl", action, SERVICE])
    if rc == 0 and action in ("start", "restart"):
        for _ in range(30):
            try:
                _request("GET", "/health/detailed", timeout=2)
                say(paint("TiTia is running.", "32"))
                return 0
            except CliError:
                time.sleep(0.5)
        note("The service started but is not answering yet. See:  titia logs")
        return 1
    if rc == 0:
        say(f"{action}: done")
    return rc


def cmd_logs(args):
    if not shutil.which("journalctl"):
        raise CliError("journalctl is not available here.")
    cmd = ["journalctl", "-u", SERVICE, "--no-pager", "-n", "100"] + (["-f"] if ("-f" in args or "--follow" in args) else [])
    return _run(_sudo() + cmd)


def _installer():
    p = ROOT / "install.sh"
    if not p.exists():
        raise CliError(f"install.sh was not found in {ROOT}. This copy was not made by the installer.")
    return p


def cmd_installer(action, args):
    return _run(_sudo() + ["bash", str(_installer()), action] + list(args))


def cmd_version(args):
    say(f"TiTia AI Agent {version()}")
    try:
        st = get("/v1/status", timeout=3)
        if st.get("version") and st["version"] != version():
            note(f"(the running server reports {st['version']}: restart it with  titia restart)")
    except CliError:
        pass
    return 0


HELP = f"""TiTia AI Agent {version()}

Talk to it
  titia chat [-c] [-s ID]      chat in the terminal (-c continue the last chat, -s a chat id)
  titia ask "question"         one answer on stdout. Pipe text in:  cat file.txt | titia ask "summarise"
  titia sessions               recent chats

Set up
  titia setup                  choose a model, add your key, optionally connect Telegram
  titia models                 show models;  titia models use CONNECTION MODEL
  titia telegram TOKEN ID      connect a Telegram bot for the user id ID
  titia password               new random password for the web app (printed once);  titia password set  to type your own
  titia key                    print the API key (also signs in to the web app);  titia key new NAME [--admin]
  titia url                    the web app address and user name

Look after it
  titia status                 is it running, which model, channels, budget
  titia doctor                 health check with fixes
  titia backup [list|restore]  make or restore a backup
  titia batch FILE [--out F]   run one prompt per line and collect the answers

The service
  titia start | stop | restart     (uses systemctl)
  titia logs [-f]                  see what the server is saying
  titia update                     download the newest version and restart
  titia public on|off              open the web app on this server's port 8765 (on), or only on this server (off)
  titia https your.domain.com      put it behind HTTPS with Caddy (also closes the plain port)
  titia uninstall                  remove it (your data is kept unless you say otherwise)
  titia version

Running without install? Set TITIA_URL and TITIA_API_KEY to reach a server elsewhere."""

COMMANDS = {"password": cmd_password, "ask": cmd_ask, "chat": cmd_chat, "status": cmd_status, "doctor": cmd_doctor, "key": cmd_key, "url": cmd_url,
            "sessions": cmd_sessions, "models": cmd_models, "setup": cmd_setup, "telegram": cmd_telegram, "backup": cmd_backup,
            "batch": cmd_batch, "logs": cmd_logs, "version": cmd_version}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("help", "-h", "--help"):
        say(HELP)
        return 0
    cmd, args = argv[0], argv[1:]
    try:
        if cmd in ("--version", "-V"):
            return cmd_version(args)
        if cmd in ("start", "stop", "restart"):
            return cmd_service(cmd, args)
        if cmd in ("update", "uninstall", "https", "public"):
            return cmd_installer(cmd, args)
        fn = COMMANDS.get(cmd)
        if not fn:
            raise CliError(f"Unknown command “{cmd}”. Run  titia help")
        return fn(args) or 0
    except CliError as e:
        note(paint(f"titia: {e}", "31", sys.stderr))
        return 1
    except KeyboardInterrupt:
        note("\n(stopped)")
        return 130
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
