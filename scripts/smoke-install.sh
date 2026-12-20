#!/usr/bin/env bash
# Installs TiTia into a temporary folder with install.sh (no apt, no systemd, no root needed),
# starts the installed server, and drives it through the `titia` command. Cleans up after itself.
#   bash scripts/smoke-install.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
SERVER_PID=""
cleanup() { [ -n "$SERVER_PID" ] && kill "$SERVER_PID" 2>/dev/null || true; rm -rf "$T"; }
trap cleanup EXIT
ok()   { printf '  ok    %s\n' "$*"; }
fail() { printf '  FAIL  %s\n' "$*"; exit 1; }
# expect "description" "text that must appear" command...   (output captured whole, exit code ignored)
expect() { local what="$1" want="$2"; shift 2; local out; out="$("$@" 2>&1 </dev/null || true)"; case "$out" in *"$want"*) ok "$what" ;; *) printf '%s\n' "$out" | head -20; fail "$what (wanted: $want)" ;; esac; }

export TITIA_SKIP_NET=1 TITIA_SKIP_FIREWALL=1 TITIA_ALLOW_NONROOT=1 TITIA_SKIP_APT=1 TITIA_SKIP_SYSTEMD=1 TITIA_SKIP_USER=1
export TITIA_SRC="$HERE" TITIA_PREFIX="$T/opt" TITIA_DATA="$T/data" TITIA_ETC="$T/etc" TITIA_BIN="$T/bin" TITIA_PORT="$PORT"

bash -n "$HERE/install.sh" && ok "install.sh has valid syntax"
OUT="$(bash "$HERE/install.sh" 2>&1)" || { echo "$OUT"; fail "install.sh exited with an error"; }
[ -x "$T/bin/titia" ] && ok "titia command written"
[ -f "$T/opt/backend/run.py" ] && [ -f "$T/opt/web/index.html" ] && ok "code and web app installed"
[ ! -d "$T/opt/backend/tests" ] && ok "tests not shipped to the server"
[ ! -e "$T/opt/data" ] && ok "no data folder inside the code folder"
grep -q "^PORT=$PORT" "$T/etc/titia.env" && ok "env file written with the chosen port"
[ "$(stat -c %a "$T/data")" = 750 ] && ok "data folder is private (750)"

( set -a; . "$T/etc/titia.env"; set +a; cd "$T/opt/backend"; exec python3 run.py >"$T/server.log" 2>&1 ) &
SERVER_PID=$!
for _ in $(seq 1 60); do curl -fsS -m 1 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1 && break; sleep 0.5; done
curl -fsS -m 2 "http://127.0.0.1:$PORT/health" >/dev/null || { cat "$T/server.log"; fail "installed server did not start"; }
ok "installed server answers /health"
[ "$(stat -c %a "$T/data/.api_key")" = 600 ] && ok "API key file is 600"

export NO_COLOR=1
T_CMD="$T/bin/titia"
expect "titia version" "TiTia AI Agent $(cat "$HERE/VERSION")" "$T_CMD" version
expect "titia status" "running" "$T_CMD" status
expect "titia doctor" "to look at" "$T_CMD" doctor
[ -n "$("$T_CMD" key)" ] && ok "titia key prints the key" || fail "titia key"
expect "titia ask gets an answer (demo mode, no model set)" "demo mode" "$T_CMD" ask "hello there"
ANS="$(printf 'piped text' | "$T_CMD" ask "what is this" 2>&1)"; [ -n "$ANS" ] && ok "titia ask accepts piped input" || fail "piped ask"
expect "titia backup" "Backup saved" "$T_CMD" backup
expect "titia backup list" "-backup-" "$T_CMD" backup list
expect "unknown command is explained" "titia help" "$T_CMD" nonsense
TITIA_URL="http://127.0.0.1:9" expect "server-down message" "Can't reach TiTia" "$T_CMD" status

echo "update path (same version, forced)"
TITIA_FORCE=1 expect "update runs from the installed copy" "systemd skipped" bash "$T/opt/install.sh" update
[ -f "$T/opt/backend/run.py" ] && [ ! -d "$T/opt.old" ] && ok "update left a clean install" || fail "update left a mess"
echo "uninstall"
kill "$SERVER_PID" 2>/dev/null; wait "$SERVER_PID" 2>/dev/null || true; SERVER_PID=""
expect "uninstall keeps data" "still in" bash "$T/opt/install.sh" uninstall
[ ! -e "$T/opt" ] && [ ! -e "$T/bin/titia" ] && [ -d "$T/data" ] && ok "code removed, data kept"
expect "uninstall --purge says so" "all its data were removed" bash "$HERE/install.sh" uninstall --purge --yes
[ ! -e "$T/data" ] && ok "purge removed the data folder" || fail "data folder still there"
echo "all install checks passed"
