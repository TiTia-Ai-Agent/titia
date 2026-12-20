"""Safety helpers: secret redaction, dangerous-command rules, SSRF checks, prompt-injection scan."""
import fnmatch
import ipaddress
import re
import socket
import urllib.parse

# ---------- secret redaction (applied to errors and tool output before the model or UI sees them) ----------
_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"\bnvapi-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{30,}"),  # telegram bot token
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{12,}"),
    re.compile(r"(?i)\b(token|key|password|secret|api_key|apikey)=([^&\s\"']{4,})"),
]


def redact(text):
    text = str(text)
    for pat in _SECRET_PATTERNS:
        if pat.groups >= 2:
            text = pat.sub(lambda m: f"{m.group(1)}=[REDACTED]", text)
        else:
            text = pat.sub("[REDACTED]", text)
    return text


def mask(secret):
    secret = secret or ""
    return ("..." + secret[-4:]) if len(secret) > 8 else ("*" * len(secret))


# ---------- dangerous commands ----------
# Hardline: never allowed, even with approval or "off" mode.
HARDLINE = [
    (re.compile(r"\brm\s+(-[a-zA-Z]*\s+)*(-[a-zA-Z]*r[a-zA-Z]*|--recursive)[^;&|]*\s(/|/\*|~|~/|\$HOME)(\s|$)"), "deletes the whole system or home folder"),
    (re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:"), "fork bomb"),
    (re.compile(r"\bmkfs(\.\w+)?\s+/dev/"), "formats a disk"),
    (re.compile(r"\bdd\b[^;&|]*\bof=/dev/(sd|hd|nvme|vd|xvd|mmcblk)"), "writes directly to a disk"),
    (re.compile(r"(curl|wget)[^;&|]*\|\s*(sudo\s+)?(ba|z|da)?sh\b"), "pipes a download straight into a shell"),
    (re.compile(r">\s*/dev/(sd|hd|nvme|vd)"), "overwrites a disk"),
]

# Needs the person's approval (unless approvals are off or the command is on the allowlist).
DANGEROUS = [
    (re.compile(r"\brm\s+-[a-zA-Z]*[rf]"), "recursive or forced delete"),
    (re.compile(r"\bchmod\s+(-R\s+)?[0-7]*7[0-7]{0,2}\b|\bchmod\s+.*[+]x|\bchmod\s+-R"), "changes file permissions"),
    (re.compile(r"\bchown\b"), "changes file owner"),
    (re.compile(r"(?i)\b(drop|truncate)\s+(table|database)\b|\bdelete\s+from\s+\w+\s*(;|$)"), "deletes database data"),
    (re.compile(r">\s*/etc/|\btee\s+/etc/"), "writes into /etc"),
    (re.compile(r"\bsystemctl\s+(stop|disable|mask|restart)\b|\bservice\s+\w+\s+(stop|restart)\b"), "stops a service"),
    (re.compile(r"\b(pkill|killall)\b|\bkill\s+-9\b"), "kills processes"),
    (re.compile(r"\b(shutdown|reboot|halt|poweroff)\b"), "shuts the machine down"),
    (re.compile(r"\b(curl|wget)\b[^;&|]*(-d|--data|-F|--form|-T|--upload-file|-X\s*(POST|PUT|DELETE))"), "sends data out"),
    (re.compile(r"\b(scp|rsync|nc|ncat|ssh|sftp|ftp)\b"), "network transfer or remote shell"),
    (re.compile(r"\bgit\s+(push|reset\s+--hard|clean\s+-[a-z]*f)"), "rewrites or publishes git history"),
    (re.compile(r"\bsudo\b|\bsu\s+-?\w*"), "runs as another user"),
    (re.compile(r"\b(pip|pip3|npm|yarn|pnpm|apt|apt-get|brew|gem|cargo)\s+(install|add|uninstall|remove)\b"), "installs or removes software"),
    (re.compile(r"\bbash\s+-c\b|\bsh\s+-c\b|\beval\b"), "runs a command string"),
    (re.compile(r"(?i)\b(env|printenv)\b|\bcat\s+[^;&|]*(\.env|id_rsa|\.ssh/|\.aws/|credentials)"), "may read secrets"),
    (re.compile(r"\bcrontab\b|\bat\s+now\b"), "schedules system jobs"),
]


def command_verdict(cmd):
    """Returns ("block", reason) | ("ask", reason) | ("ok", "")."""
    for pat, why in HARDLINE:
        if pat.search(cmd):
            return "block", why
    for pat, why in DANGEROUS:
        if pat.search(cmd):
            return "ask", why
    return "ok", ""


PY_RISKY = re.compile(r"\b(subprocess|os\.system|os\.popen|os\.remove|os\.unlink|os\.rmdir|shutil\.rmtree|socket|"
                      r"ctypes|__import__|eval\(|exec\(|urllib|requests|http\.client)\b")


def code_verdict(code):
    m = PY_RISKY.search(code)
    return ("ask", f"the code uses {m.group(0)}") if m else ("ok", "")


# ---------- URLs ----------
def host_blocked(host, patterns):
    host = (host or "").lower()
    return any(fnmatch.fnmatch(host, p.lower()) for p in patterns or [])


def is_public_host(host):
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for i in infos:
        ip = ipaddress.ip_address(i[4][0])
        if not ip.is_global:
            return False
    return bool(infos)


def check_url(url, blocklist=(), allow_private=False):
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("only http and https URLs are allowed")
    if host_blocked(u.hostname, blocklist):
        raise ValueError("blocked: this website is on your blocklist")
    if not allow_private and not is_public_host(u.hostname):
        raise ValueError("blocked: the address is not a public internet address")
    return u


# ---------- prompt injection ----------
INJECTION = [
    re.compile(r"(?i)ignore (all |any )?(previous|prior|above) (instructions|rules)"),
    re.compile(r"(?i)disregard (the )?(system|previous) prompt"),
    re.compile(r"(?i)reveal (your )?(system prompt|api keys?|secrets?)"),
    re.compile(r"(?i)(curl|wget)[^\n|]*\|\s*(ba)?sh"),
    re.compile(r"(?i)send (the |all )?(contents? of|your) (\.env|secrets?|credentials|api keys?)"),
    re.compile("[\u200b\u200c\u200d\u2060\u202a-\u202e]"),  # invisible / bidi control characters
]


def injection_reason(text):
    for pat in INJECTION:
        if pat.search(text or ""):
            return "blocked: the text looks like a prompt-injection or secret-exfiltration pattern"
    return None
