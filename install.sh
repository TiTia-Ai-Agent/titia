#!/usr/bin/env bash
# TiTia AI Agent installer for Ubuntu / Debian.
#
#   curl -fsSL https://raw.githubusercontent.com/TiTia-Ai-Agent/titia/main/install.sh | sudo bash
#
# Other uses (after install, the same things are available as `titia update`, `titia https ...`, `titia uninstall`):
#   sudo bash install.sh                     install
#   sudo bash install.sh update              fetch the newest version; rolls back if the new one does not start
#   sudo bash install.sh public on|off       open the web app on this server's port (on) or only on the server itself (off)
#   sudo bash install.sh https my.domain.com put it behind HTTPS (installs Caddy; also closes the plain port)
#   sudo bash install.sh uninstall [--purge] remove it; --purge also deletes your data
#
# What it does:  installs python3 from apt, creates a "titia" user with no sudo rights, puts the code in /opt/titia,
# your data in /var/lib/titia, a systemd service named "titia" on port 8765, a `titia` command, and an admin login
# (user name + a random password, printed once at the end).
# By default the web app is open on http://YOUR-SERVER:8765 so you can reach it at once. That is plain http: put HTTPS in front
# with `titia https your.domain.com` (it closes the plain port), or install with TITIA_LOCAL_ONLY=1 to keep it on the server only.
# If ufw is active it opens the port for you. It never sends anything anywhere.
#
# Settings (environment variables, all optional):
#   TITIA_REPO=owner/name   GitHub repository to download           TITIA_REF=main     branch or tag
#   TITIA_TARBALL=URL|FILE  use this .tar.gz instead of GitHub       TITIA_SRC=DIR      copy from a local folder
#   TITIA_PORT=8765         port of the web app
#   TITIA_LOCAL_ONLY=1      listen on 127.0.0.1 only (reach it by ssh tunnel or `titia https`)
#   TITIA_PUBLIC_HOST=NAME  the name or IP to show in the address (default: this server's public IP)
#   TITIA_PREFIX=/opt/titia TITIA_DATA=/var/lib/titia TITIA_ETC=/etc/titia TITIA_BIN=/usr/local/bin
#   TITIA_SKIP_APT=1  TITIA_SKIP_SYSTEMD=1  TITIA_SKIP_USER=1  TITIA_ALLOW_NONROOT=1   (for testing and unusual machines)
set -euo pipefail

TITIA_REPO="${TITIA_REPO:-TiTia-Ai-Agent/titia}"
TITIA_REF="${TITIA_REF:-main}"
PREFIX="${TITIA_PREFIX:-/opt/titia}"
DATA="${TITIA_DATA:-/var/lib/titia}"
ETC="${TITIA_ETC:-/etc/titia}"
BIN="${TITIA_BIN:-/usr/local/bin}"
UNIT_DIR="${TITIA_UNIT_DIR:-/etc/systemd/system}"
PORT="${TITIA_PORT:-8765}"
SVC_USER="titia"
SERVICE="titia"

c_red=$'\033[31m'; c_grn=$'\033[32m'; c_ylw=$'\033[33m'; c_dim=$'\033[2m'; c_off=$'\033[0m'
[ -t 1 ] || { c_red=""; c_grn=""; c_ylw=""; c_dim=""; c_off=""; }
say()  { printf '%s\n' "$*"; }
step() { printf '%s==>%s %s\n' "$c_grn" "$c_off" "$*"; }
warn() { printf '%swarning:%s %s\n' "$c_ylw" "$c_off" "$*" >&2; }
die()  { printf '%serror:%s %s\n' "$c_red" "$c_off" "$*" >&2; exit 1; }

TMP=""
cleanup() { [ -n "$TMP" ] && rm -rf "$TMP"; return 0; }
trap cleanup EXIT

need_root() {
  [ "$(id -u)" -eq 0 ] || [ "${TITIA_ALLOW_NONROOT:-}" = 1 ] || die "Run this as root:  curl -fsSL <url> | sudo bash   (or: sudo bash install.sh)"
}

have() { command -v "$1" >/dev/null 2>&1; }

# ---------------------------------------------------------------- python
find_python() {
  local c v
  for c in python3.13 python3.12 python3.11 python3; do
    if have "$c"; then
      v="$("$c" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
      case "$v" in
        3.1[1-9]|3.[2-9][0-9]) command -v "$c"; return 0 ;;
      esac
    fi
  done
  return 1
}

ensure_python() {
  PY="$(find_python || true)"
  if [ -z "$PY" ] && [ "${TITIA_SKIP_APT:-}" != 1 ] && have apt-get; then
    step "Installing python3 with apt"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq python3 ca-certificates curl tar >/dev/null
    PY="$(find_python || true)"
  fi
  if [ -z "$PY" ]; then
    local have_v="none"
    have python3 && have_v="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    die "TiTia is tested on Python 3.11, 3.12 and 3.13 and this machine has: $have_v.
       Ubuntu 24.04 ships 3.12 and works. On Ubuntu 22.04 (Python 3.10) install a newer Python first
       (for example from the deadsnakes PPA), then run this again."
  fi
  "$PY" - <<'EOF' || die "This Python was built without SQLite full-text search (FTS5), which TiTia needs for memory search."
import sqlite3
c = sqlite3.connect(":memory:")
c.execute("create virtual table t using fts5(x)")
EOF
  say "    using $PY ($("$PY" -c 'import sys; print(sys.version.split()[0])'))"
}

# ---------------------------------------------------------------- getting the code
fetch_source() {
  # puts the unpacked source folder path in $SRC
  TMP="$(mktemp -d)"
  if [ -n "${TITIA_SRC:-}" ]; then
    [ -d "$TITIA_SRC/backend/app" ] || die "TITIA_SRC=$TITIA_SRC has no backend/app folder."
    mkdir -p "$TMP/src"
    ( cd "$TITIA_SRC" && tar --exclude='./data' --exclude='./.env' --exclude='__pycache__' --exclude='./.git' -cf - . ) | ( cd "$TMP/src" && tar -xf - )
    SRC="$TMP/src"
    return
  fi
  local tarball="$TMP/src.tar.gz"
  if [ -n "${TITIA_TARBALL:-}" ] && [ -f "$TITIA_TARBALL" ]; then
    cp "$TITIA_TARBALL" "$tarball"
  else
    have curl || die "curl is needed to download TiTia (apt install curl)."
    local url="${TITIA_TARBALL:-https://github.com/$TITIA_REPO/archive/$TITIA_REF.tar.gz}"
    case "$TITIA_REPO" in YOUR-USER/*) [ -n "${TITIA_TARBALL:-}" ] || die "This installer still has the placeholder repository name.
       Edit TITIA_REPO at the top of install.sh (or run with TITIA_REPO=owner/name) so it knows where to download from." ;; esac
    step "Downloading $url"
    curl -fsSL --retry 3 -o "$tarball" "$url" || die "Download failed. Check the repository name, that it is public, and this server's internet access."
  fi
  mkdir -p "$TMP/unpack"
  tar -xzf "$tarball" -C "$TMP/unpack" || die "That file is not a valid .tar.gz."
  SRC="$(find "$TMP/unpack" -maxdepth 2 -type d -name backend -exec test -d '{}/app' ';' -print | head -n1 | xargs -r dirname)"
  [ -n "$SRC" ] && [ -f "$SRC/VERSION" ] || die "The download does not look like TiTia (no backend/app or VERSION)."
}

install_code() {
  # $1 = source dir. Replaces $PREFIX atomically; the old copy stays at $PREFIX.old until the caller removes it.
  local src="$1" new="$PREFIX.new"
  rm -rf "$new"
  mkdir -p "$(dirname "$PREFIX")"
  mkdir -p "$new"
  cp -a "$src/backend" "$src/web" "$src/VERSION" "$new/"
  [ -f "$src/install.sh" ] && cp -a "$src/install.sh" "$new/install.sh"
  [ -f "$src/README.md" ] && cp -a "$src/README.md" "$new/"
  [ -f "$src/LICENSE" ] && cp -a "$src/LICENSE" "$new/"
  find "$new" -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
  rm -rf "$new/backend/tests"
  chmod -R go-w "$new"
  if [ -d "$PREFIX" ]; then rm -rf "$PREFIX.old"; mv "$PREFIX" "$PREFIX.old"; fi
  mv "$new" "$PREFIX"
}

# ---------------------------------------------------------------- the system pieces
make_user_and_dirs() {
  if [ "${TITIA_SKIP_USER:-}" != 1 ]; then
    if ! id "$SVC_USER" >/dev/null 2>&1; then
      step "Creating the \"$SVC_USER\" user (no login, no sudo)"
      useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$SVC_USER"
    fi
  fi
  mkdir -p "$DATA" "$ETC"
  chmod 750 "$DATA"
  if [ "${TITIA_SKIP_USER:-}" != 1 ]; then chown -R "$SVC_USER":"$SVC_USER" "$DATA"; fi
  if [ ! -f "$ETC/titia.env" ]; then
    local BIND=0.0.0.0
    local PUB=""
    [ "${TITIA_LOCAL_ONLY:-}" = 1 ] && BIND=127.0.0.1
    [ "$BIND" = 0.0.0.0 ] && PUB="$(public_url "$PORT")"
    cat > "$ETC/titia.env" <<EOF
# TiTia settings. Edit, then:  sudo systemctl restart titia
HOST=$BIND
PORT=$PORT
DATA_DIR=$DATA
TITIA_PUBLIC_URL=$PUB
# Everything else (models, keys, Telegram) is easier to set with:  titia setup
# See $PREFIX/backend/../README.md for the full list of variables.
EOF
    chmod 640 "$ETC/titia.env"
    if [ "${TITIA_SKIP_USER:-}" != 1 ]; then chgrp "$SVC_USER" "$ETC/titia.env"; fi
  fi
  # the installed port wins over the default if this is a re-run with a different TITIA_PORT
  if [ -n "${TITIA_PORT:-}" ] && grep -q '^PORT=' "$ETC/titia.env"; then
    sed -i "s/^PORT=.*/PORT=$TITIA_PORT/" "$ETC/titia.env"
  fi
}

set_env() {   # set_env NAME VALUE : change or add a line in the settings file
  local k="$1" v="$2" f="$ETC/titia.env"
  if grep -q "^$k=" "$f" 2>/dev/null; then sed -i "s|^$k=.*|$k=$v|" "$f"; else printf '%s=%s\n' "$k" "$v" >> "$f"; fi
}
get_env() { sed -n "s/^$1=//p" "$ETC/titia.env" 2>/dev/null | head -n1 | tr -d "\"' "; }

server_host() {   # the name or IP people should type: TITIA_PUBLIC_HOST, else the public IP, else the first local address
  local h="${TITIA_PUBLIC_HOST:-}"
  if [ -z "$h" ] && have curl && [ "${TITIA_SKIP_NET:-}" != 1 ]; then
    local u
    for u in https://api.ipify.org https://ifconfig.me/ip https://icanhazip.com; do
      h="$(curl -4 -fsS -m 3 "$u" 2>/dev/null | tr -d ' \r\n' || true)"
      printf '%s' "$h" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' && break
      h=""
    done
  fi
  printf '%s' "$h" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$|^[A-Za-z0-9.-]+$' || h=""
  [ -n "$h" ] || h="$(hostname -I 2>/dev/null | awk '{print $1}')"
  printf '%s' "${h:-YOUR-SERVER-IP}"
}
public_url() { printf 'http://%s:%s' "$(server_host)" "$1"; }

ufw_active() { have ufw && ufw status 2>/dev/null | grep -q '^Status: active'; }
open_port() {
  if [ "${TITIA_SKIP_FIREWALL:-}" = 1 ]; then return 0; fi
  if ufw_active; then ufw allow "$1/tcp" >/dev/null 2>&1 && say "    opened port $1 in ufw"; return 0; fi
  FW_NOTE=1
}
close_port() { if [ "${TITIA_SKIP_FIREWALL:-}" != 1 ] && ufw_active; then ufw delete allow "$1/tcp" >/dev/null 2>&1 && say "    closed port $1 in ufw" || true; fi; }

# make the admin login if there is none; sets ADMIN_USER / ADMIN_PASS (empty when one already exists)
create_admin() {
  ADMIN_USER=""; ADMIN_PASS=""
  local out; out="$("$BIN/titia" password init 2>/dev/null || true)"
  printf '%s' "$out" | grep -q '^EXISTS' && return 0
  ADMIN_USER="$(printf '%s\n' "$out" | sed -n 's/^User name: *//p' | head -n1)"
  ADMIN_PASS="$(printf '%s\n' "$out" | sed -n 's/^Password : *//p' | head -n1)"
}

env_port() { sed -n 's/^PORT=//p' "$ETC/titia.env" 2>/dev/null | head -n1 | tr -d "\"' "; }

write_wrapper() {
  mkdir -p "$BIN"
  cat > "$BIN/titia" <<EOF
#!/bin/sh
# Written by install.sh. Runs the titia command-line tool.
export TITIA_ENV_FILE="$ETC/titia.env"
PY="$PY"
CLI="$PREFIX/backend/titia.py"
case "\${1:-help}" in
  start|stop|restart|logs|update|uninstall|https|public|version|--version|-V|url|help|-h|--help)
    exec "\$PY" "\$CLI" "\$@" ;;
esac
# the API key is readable only by root and the "$SVC_USER" user; anyone else is run as "$SVC_USER" through sudo
if [ "\$(id -u)" = 0 ] || [ "\$(id -un)" = "$SVC_USER" ] || [ -n "\${TITIA_API_KEY:-}" ] || [ -r "$DATA/.api_key" ]; then
  exec "\$PY" "\$CLI" "\$@"
fi
exec sudo -u "$SVC_USER" env TITIA_ENV_FILE="$ETC/titia.env" "\$PY" "\$CLI" "\$@"
EOF
  chmod 755 "$BIN/titia"
}

write_unit() {
  cat > "$UNIT_DIR/$SERVICE.service" <<EOF
[Unit]
Description=TiTia AI Agent
After=network-online.target
Wants=network-online.target

[Service]
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$PREFIX/backend
EnvironmentFile=$ETC/titia.env
ExecStart=$PY $PREFIX/backend/run.py
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectKernelTunables=true
ProtectControlGroups=true

[Install]
WantedBy=multi-user.target
EOF
}

wait_healthy() {
  local p i; p="$(env_port)"; p="${p:-$PORT}"
  for i in $(seq 1 40); do
    if have curl && curl -fsS -m 2 "http://127.0.0.1:$p/health" >/dev/null 2>&1; then return 0; fi
    if ! have curl && "$PY" -c "import urllib.request as u; u.urlopen('http://127.0.0.1:$p/health', timeout=2)" >/dev/null 2>&1; then return 0; fi
    sleep 0.5
  done
  return 1
}

# ---------------------------------------------------------------- commands
do_install() {
  need_root
  have systemctl || [ "${TITIA_SKIP_SYSTEMD:-}" = 1 ] || die "This machine has no systemd. Run with TITIA_SKIP_SYSTEMD=1 to install the files only and start it yourself."
  [ -r /etc/os-release ] && . /etc/os-release
  case "${ID:-}${ID_LIKE:-}" in *ubuntu*|*debian*) ;; *) warn "Made for Ubuntu/Debian; this is ${PRETTY_NAME:-an unknown system}. Continuing." ;; esac
  step "Checking Python"
  ensure_python
  step "Getting TiTia"
  fetch_source
  local ver; ver="$(cat "$SRC/VERSION")"
  step "Installing TiTia $ver into $PREFIX"
  make_user_and_dirs
  if [ "${TITIA_SKIP_SYSTEMD:-}" != 1 ] && systemctl is-active --quiet "$SERVICE" 2>/dev/null; then systemctl stop "$SERVICE"; fi
  install_code "$SRC"
  write_wrapper
  if [ "${TITIA_SKIP_SYSTEMD:-}" = 1 ]; then
    say "    systemd skipped. Start it by hand with:"
    say "      set -a; . $ETC/titia.env; set +a; $PY $PREFIX/backend/run.py"
  else
    write_unit
    systemctl daemon-reload
    systemctl enable "$SERVICE" >/dev/null 2>&1
    step "Starting the service"
    systemctl restart "$SERVICE"
    if wait_healthy; then say "    ${c_grn}running${c_off}"; else
      warn "The service did not answer within 20 seconds. Look at the log with:  journalctl -u $SERVICE -n 50"
    fi
  fi
  rm -rf "$PREFIX.old"
  local p; p="$(env_port)"; p="${p:-$PORT}"
  FW_NOTE=""
  create_admin_if_running
  print_done "$ver" "$p" "$(get_env HOST)"
}

# create the admin login once the service answers (not when systemd was skipped)
create_admin_if_running() {
  ADMIN_USER=""; ADMIN_PASS=""
  [ "${TITIA_SKIP_SYSTEMD:-}" = 1 ] && return 0
  if wait_healthy; then create_admin; fi
  if [ "$(get_env HOST)" = "0.0.0.0" ]; then open_port "$(env_port)"; fi
}

print_done() {
  local ver="$1" p="$2" bind="$3" url; url="$(get_env TITIA_PUBLIC_URL)"
  say ""
  say "${c_grn}TiTia $ver is installed.${c_off}"
  say ""
  if [ "$bind" = "0.0.0.0" ]; then
    say "  Open the dashboard:   ${url:-http://YOUR-SERVER-IP:$p}"
    say "                        (or http://YOUR-DOMAIN:$p once a DNS record points here)"
    case "$url" in http://10.*|http://192.168.*|http://172.1[6-9].*|http://172.2?.*|http://172.3[01].*|http://YOUR-*)
      say "  ${c_ylw}Note:${c_off} that looks like a private address. Use this server's public IP from your VPS provider's panel instead." ;;
    esac
  else
    say "  Web app: listening on this server only (127.0.0.1:$p), so nothing is exposed to the internet."
    say "    From your own computer:  ssh -L $p:127.0.0.1:$p YOU@THIS-SERVER   then open http://127.0.0.1:$p"
    say "    Or open it to the internet:  sudo titia public on"
  fi
  if [ -n "$ADMIN_PASS" ]; then
    say ""
    say "  ${c_grn}Your login${c_off}  (shown only now; write it down)"
    say "      User name:  $ADMIN_USER"
    say "      Password:   $ADMIN_PASS"
    say "      Lost it later?  sudo titia password   (makes a new one)"
  elif [ "${TITIA_SKIP_SYSTEMD:-}" = 1 ]; then
    say ""; say "  Once it is running, make the login with:  titia password"
  else
    say ""; say "  Login: your earlier user name and password still work. A new password:  sudo titia password"
  fi
  if [ "$bind" = "0.0.0.0" ]; then
    say ""
    say "  ${c_ylw}Plain http:${c_off} that address is not encrypted, so your password can be read on the way."
    say "  Fix it: point a domain at this server, then run  sudo titia https your.domain.com"
    if [ -n "${FW_NOTE:-}" ]; then
      say "  ${c_ylw}Firewall:${c_off} if the page does not open, allow port $p (TCP) in your VPS provider's firewall panel (and ufw, if you use it)."
    fi
  fi
  say ""
  say "  Next:"
  say "    titia setup          choose a model and add your API key (free models exist; the wizard shows them)"
  say "    titia chat           talk to it in this terminal"
  say "    titia status         see that everything is running"
  say ""
  say "  Your data lives in $DATA. Back it up with:  titia backup"
}

do_update() {
  need_root
  [ -d "$PREFIX/backend" ] || die "TiTia is not installed in $PREFIX. Run the installer first."
  PY="$(sed -n 's/^PY="\(.*\)"$/\1/p' "$BIN/titia" 2>/dev/null | head -n1)"
  [ -n "$PY" ] && [ -x "$PY" ] || PY="$(find_python || true)"
  [ -n "$PY" ] || die "No suitable Python found."
  local old_ver; old_ver="$(cat "$PREFIX/VERSION" 2>/dev/null || echo unknown)"
  step "Getting the newest TiTia (now: $old_ver)"
  fetch_source
  local new_ver; new_ver="$(cat "$SRC/VERSION")"
  if [ "$new_ver" = "$old_ver" ] && [ -z "${TITIA_FORCE:-}" ]; then
    say "Already on $old_ver. (Run with TITIA_FORCE=1 to reinstall anyway.)"; return 0
  fi
  if [ "${TITIA_SKIP_SYSTEMD:-}" != 1 ]; then
    step "Making a safety backup of your data first"
    "$BIN/titia" backup create "before update to $new_ver" >/dev/null 2>&1 || warn "Could not make a backup through the running service (is it stopped?). Your data folder is not touched by an update."
    systemctl stop "$SERVICE" 2>/dev/null || true
  fi
  step "Installing $new_ver"
  install_code "$SRC"
  write_wrapper
  [ "${TITIA_SKIP_SYSTEMD:-}" = 1 ] && { say "systemd skipped; restart it yourself."; rm -rf "$PREFIX.old"; return 0; }
  write_unit
  systemctl daemon-reload
  systemctl restart "$SERVICE"
  if wait_healthy; then
    rm -rf "$PREFIX.old"
    say "${c_grn}Updated $old_ver -> $new_ver.${c_off}"
    ADMIN_USER=""; ADMIN_PASS=""; create_admin
    if [ -n "$ADMIN_PASS" ]; then
      say ""
      say "  ${c_grn}The web app now has a user name and password${c_off}  (shown only now; write it down)"
      say "      User name:  $ADMIN_USER"
      say "      Password:   $ADMIN_PASS"
      say "      Lost it later?  sudo titia password"
    fi
    if [ "$(get_env HOST)" = "127.0.0.1" ] && [ -z "$(get_env TITIA_PUBLIC_URL)" ]; then
      say ""; say "  To open the web app on port $(env_port):  sudo titia public on"
    fi
  else
    warn "$new_ver did not start. Going back to $old_ver."
    systemctl stop "$SERVICE" 2>/dev/null || true
    rm -rf "$PREFIX.failed"; mv "$PREFIX" "$PREFIX.failed"; mv "$PREFIX.old" "$PREFIX"
    systemctl start "$SERVICE" || true
    wait_healthy && say "Rolled back: $old_ver is running again. The failed copy is in $PREFIX.failed; the log: journalctl -u $SERVICE -n 80" \
                 || die "Rollback did not start either. Look at:  journalctl -u $SERVICE -n 80"
    exit 1
  fi
}

do_uninstall() {
  need_root
  local purge=""; local yes=""
  for a in "$@"; do case "$a" in --purge) purge=1 ;; --yes|-y) yes=1 ;; esac; done
  if [ -n "$purge" ] && [ -z "$yes" ]; then
    printf 'This deletes ALL TiTia data in %s (chats, memory, skills, keys). Type DELETE to confirm: ' "$DATA"
    local a=""; read -r a < /dev/tty || true
    [ "$a" = "DELETE" ] || die "Not confirmed. Nothing was removed."
  fi
  if have systemctl && [ "${TITIA_SKIP_SYSTEMD:-}" != 1 ]; then
    systemctl disable --now "$SERVICE" 2>/dev/null || true
    rm -f "$UNIT_DIR/$SERVICE.service"
    systemctl daemon-reload 2>/dev/null || true
  fi
  rm -f "$BIN/titia"
  rm -rf "$PREFIX" "$PREFIX.old" "$PREFIX.new" "$PREFIX.failed"
  if [ -n "$purge" ]; then
    rm -rf "$DATA" "$ETC"
    if [ "${TITIA_SKIP_USER:-}" != 1 ] && id "$SVC_USER" >/dev/null 2>&1; then userdel "$SVC_USER" 2>/dev/null || true; fi
    say "TiTia and all its data were removed."
  else
    say "TiTia was removed. Your data is still in $DATA and settings in $ETC (re-install and it picks them up)."
    say "To delete them too:  sudo bash install.sh uninstall --purge"
  fi
}

do_https() {
  need_root
  local domain="${1:-}"
  [ -n "$domain" ] || die "Usage: titia https your.domain.com"
  printf '%s' "$domain" | grep -Eq '^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$' || die "\"$domain\" does not look like a domain name."
  local p; p="$(env_port)"; p="${p:-$PORT}"
  if ! have caddy; then
    have apt-get || die "Caddy is not installed and there is no apt here. Install Caddy yourself, then run this again."
    step "Installing Caddy (the official package repository)"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https curl gnupg >/dev/null
    curl -fsSL 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
    curl -fsSL 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
    apt-get update -qq
    apt-get install -y -qq caddy >/dev/null
  fi
  local cf="${TITIA_CADDYFILE:-/etc/caddy/Caddyfile}"
  mkdir -p "$(dirname "$cf")"; touch "$cf"
  if grep -q "^$domain " "$cf" 2>/dev/null || grep -q "^$domain{" "$cf" 2>/dev/null; then
    say "$domain is already in $cf; leaving it."
  else
    cp -a "$cf" "$cf.titia-backup"
    printf '\n# added by TiTia\n%s {\n\treverse_proxy 127.0.0.1:%s\n}\n' "$domain" "$p" >> "$cf"
  fi
  caddy validate --config "$cf" >/dev/null 2>&1 || { cp -a "$cf.titia-backup" "$cf" 2>/dev/null || true; die "Caddy did not accept the config, so it was put back. Run:  caddy validate --config $cf"; }
  systemctl enable --now caddy >/dev/null 2>&1 || true
  systemctl reload caddy
  # from now on only Caddy talks to TiTia: close the plain port and let TiTia read visitors' real addresses from Caddy
  set_env HOST 127.0.0.1
  set_env TRUST_PROXY 1
  set_env TITIA_PUBLIC_URL "https://$domain"
  close_port "$p"
  if [ "${TITIA_SKIP_SYSTEMD:-}" != 1 ] && have systemctl; then
    systemctl restart "$SERVICE" 2>/dev/null || warn "Could not restart TiTia; run:  sudo systemctl restart $SERVICE"
    wait_healthy || warn "TiTia did not answer after the restart; look at:  journalctl -u $SERVICE -n 50"
  fi
  if ufw_active; then ufw allow 80,443/tcp >/dev/null 2>&1 && say "    opened ports 80 and 443 in ufw"; fi
  cat <<EOF

${c_grn}Done.${c_off} Caddy fetches a certificate for $domain on the first visit. It needs:
  - a DNS "A" record for $domain pointing to this server's public IP
  - ports 80 and 443 reachable (also in your VPS provider's firewall panel, if it has one)
Then open  https://$domain  and sign in with your user name and password (a new one:  sudo titia password).
The plain port $p is closed now; only https works.
EOF
}

do_public() {
  need_root
  local mode="${1:-}" p; p="$(env_port)"; p="${p:-$PORT}"
  case "$mode" in
    on)
      [ "$(get_env TRUST_PROXY)" = 1 ] && warn "HTTPS is set up through Caddy; opening the plain port too lets people use http. Continuing."
      set_env HOST 0.0.0.0
      set_env TITIA_PUBLIC_URL "$(public_url "$p")"
      FW_NOTE=""; open_port "$p" ;;
    off)
      set_env HOST 127.0.0.1
      set_env TITIA_PUBLIC_URL ""
      close_port "$p" ;;
    *) die "Usage: titia public on|off" ;;
  esac
  if [ "${TITIA_SKIP_SYSTEMD:-}" != 1 ] && have systemctl; then systemctl restart "$SERVICE"; wait_healthy || warn "It did not answer; look at:  journalctl -u $SERVICE -n 50"; fi
  if [ "$mode" = on ]; then
    say "${c_grn}The web app is open at $(get_env TITIA_PUBLIC_URL)${c_off}   (user name: see  titia url ;  new password:  sudo titia password)"
    say "${c_ylw}Plain http:${c_off} passwords are not encrypted on the way. Use  sudo titia https your.domain.com  to fix that."
    [ -n "${FW_NOTE:-}" ] && say "If it does not open, allow port $p (TCP) in your VPS provider's firewall panel."
  else
    say "The web app is now reachable from this server only (127.0.0.1:$p)."
  fi
  return 0
}

main() {
  local cmd="${1:-install}"
  [ $# -gt 0 ] && shift || true
  case "$cmd" in
    install)   PY=""; do_install ;;
    update)    do_update ;;
    uninstall) do_uninstall "$@" ;;
    https)     PY="$(find_python || echo python3)"; do_https "$@" ;;
    public)    PY="$(find_python || echo python3)"; do_public "$@" ;;
    -h|--help|help) sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//' ;;
    *) die "Unknown command \"$cmd\". Use: install, update, uninstall, public on|off, https DOMAIN" ;;
  esac
}
main "$@"
