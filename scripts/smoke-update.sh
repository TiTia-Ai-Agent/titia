#!/usr/bin/env bash
# Tests install.sh's service logic (install -> start -> update -> failed update rolls back) with a FAKE systemctl that
# starts and stops the real server from the unit file. It proves the script's logic; it is not real systemd.
#   bash scripts/smoke-update.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
T="$(mktemp -d)"
PORT="$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')"
cleanup() { [ -f "$T/state/pid" ] && kill "$(cat "$T/state/pid")" 2>/dev/null || true; rm -rf "$T"; }
trap cleanup EXIT
ok()   { printf '  ok    %s\n' "$*"; }
fail() { printf '  FAIL  %s\n' "$*"; exit 1; }
expect() { local what="$1" want="$2"; shift 2; local out rc=0; out="$("$@" 2>&1 </dev/null)" || rc=$?; case "$out" in *"$want"*) ok "$what" ;; *) printf '%s\n' "$out" | tail -15; fail "$what (wanted: $want)" ;; esac; return 0; }
running_version() { curl -fsS -m 2 -H "Authorization: Bearer $(cat "$T/data/.api_key")" "http://127.0.0.1:$PORT/v1/status" | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])'; }

mkdir -p "$T/fakebin" "$T/state" "$T/units"
cat > "$T/fakebin/systemctl" <<'FAKE'
#!/usr/bin/env bash
UNIT="$FAKE_UNIT_DIR/titia.service"; PIDF="$FAKE_STATE/pid"
stop() { if [ -f "$PIDF" ]; then kill "$(cat "$PIDF")" 2>/dev/null || true; for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$(cat "$PIDF")" 2>/dev/null || break; sleep 0.3; done; rm -f "$PIDF"; fi; }
start() {
  stop
  local wd env exec; wd="$(sed -n 's/^WorkingDirectory=//p' "$UNIT")"; env="$(sed -n 's/^EnvironmentFile=//p' "$UNIT")"; exec="$(sed -n 's/^ExecStart=//p' "$UNIT")"
  ( cd "$wd"; set -a; . "$env"; set +a; exec $exec ) >>"$FAKE_STATE/server.log" 2>&1 &
  echo $! > "$PIDF"
}
cmd="$1"; shift || true
case "$cmd" in
  daemon-reload|enable|reload) exit 0 ;;
  disable) stop; exit 0 ;;
  is-active) [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null ;;
  stop) stop ;;
  start|restart) start ;;
  *) exit 0 ;;
esac
FAKE
chmod +x "$T/fakebin/systemctl"

export PATH="$T/fakebin:$PATH" FAKE_UNIT_DIR="$T/units" FAKE_STATE="$T/state" NO_COLOR=1
export TITIA_ALLOW_NONROOT=1 TITIA_SKIP_APT=1 TITIA_SKIP_USER=1
export TITIA_SRC="$HERE" TITIA_PREFIX="$T/opt" TITIA_DATA="$T/data" TITIA_ETC="$T/etc" TITIA_BIN="$T/bin" TITIA_UNIT_DIR="$T/units" TITIA_PORT="$PORT"

echo "install with a service"
expect "install reports the service running" "is installed" bash "$HERE/install.sh"
[ -f "$T/units/titia.service" ] && ok "unit file written" || fail "no unit file"
grep -q "ExecStart=.*run.py" "$T/units/titia.service" && grep -q "NoNewPrivileges=true" "$T/units/titia.service" && ok "unit has the hardening lines" || fail "unit content"
OLD="$(cat "$HERE/VERSION")"; [ "$(running_version)" = "$OLD" ] && ok "version $OLD is serving" || fail "wrong version running"
expect "titia status sees it" "running" "$T/bin/titia" status

echo "a good update"
cp -a "$HERE" "$T/good"; rm -rf "$T/good/data" "$T/good/.git"; echo "9.9.9" > "$T/good/VERSION"
TITIA_SRC="$T/good" expect "update reports success" "Updated $OLD -> 9.9.9" bash "$T/opt/install.sh" update
[ "$(running_version)" = "9.9.9" ] && ok "9.9.9 is now serving" || fail "new version not serving"
[ ! -e "$T/opt.old" ] && ok "old copy cleaned up" || fail "opt.old left behind"
ls "$T/data/backups" 2>/dev/null | grep -q backup && ok "a backup was taken before the update" || fail "no pre-update backup"

echo "a broken update rolls back"
cp -a "$T/good" "$T/bad"; echo "10.0.0" > "$T/bad/VERSION"; echo "this is not python (" > "$T/bad/backend/run.py"
rc=0; out="$(TITIA_SRC="$T/bad" bash "$T/opt/install.sh" update 2>&1)" || rc=$?
[ "$rc" -ne 0 ] && ok "update exits non-zero when the new version will not start" || fail "update claimed success"
case "$out" in *"Going back to 9.9.9"*"Rolled back"*) ok "rollback announced" ;; *) printf '%s\n' "$out" | tail; fail "no rollback message" ;; esac
[ "$(running_version)" = "9.9.9" ] && ok "the old version is serving again" || fail "old version not restored"
[ -d "$T/opt.failed" ] && ok "failed copy kept for inspection" || fail "failed copy missing"
[ -f "$T/data/.api_key" ] && ok "data untouched" || fail "data lost"

echo "uninstall stops the service"
expect "uninstall keeps data" "still in" bash "$T/opt/install.sh" uninstall
[ ! -f "$T/state/pid" ] && [ ! -f "$T/units/titia.service" ] && ok "service stopped and unit removed" || fail "service still there"
echo "all service checks passed"
