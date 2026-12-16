#!/usr/bin/env bash
# Real cross-user permission check for Amphi on Linux.
#
# Run as root in a DISPOSABLE environment (container or CI runner): it creates two
# throwaway unprivileged users, runs every check as one of them via runuser, and
# deletes the users afterwards. Root is only used for setup and cleanup; no check
# runs as root, because root bypasses the permissions under test.
#
#   sudo bash scripts/cross_user_check.sh            # uses python3
#   sudo PYTHON=python3.12 bash scripts/cross_user_check.sh
#
# Exit 0 = every check passed. Any failed check exits non-zero.
set -euo pipefail

if [ "$(id -u)" -ne 0 ]; then
  echo "must run as root (it creates and removes two throwaway users)" >&2
  exit 2
fi
if [ "$(uname -s)" != "Linux" ]; then
  echo "Linux only" >&2
  exit 2
fi

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PY="${PYTHON:-python3}"
OWNER=amphi_xu_owner
OTHER=amphi_xu_other
ROOTDIR=/opt/amphi-xu
FAILURES=0
SLEEP_PID=""
CREATED_USERS=()

cleanup() {
  [ -n "$SLEEP_PID" ] && kill -CONT "$SLEEP_PID" 2>/dev/null; [ -n "$SLEEP_PID" ] && kill "$SLEEP_PID" 2>/dev/null || true
  if [ -x "$ROOTDIR/venv/bin/amphi" ] && id "$OWNER" >/dev/null 2>&1; then
    as "$OWNER" "$ROOTDIR/venv/bin/amphi" stop -c "/home/$OWNER/amphi/amphi.yaml" >/dev/null 2>&1 || true
  fi
  for u in "${CREATED_USERS[@]}"; do userdel -r "$u" >/dev/null 2>&1 || true; done
  rm -rf "$ROOTDIR"
}
trap cleanup EXIT

as() {  # run a command as an unprivileged user with a minimal environment
  local user="$1"; shift
  runuser -u "$user" -- env -i HOME="/home/$user" PATH=/usr/local/bin:/usr/bin:/bin LANG=C.UTF-8 "$@"
}
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; FAILURES=$((FAILURES + 1)); }
expect_ok() { local what="$1"; shift; if "$@" >/tmp/amphi-xu.out 2>&1; then pass "$what"; else fail "$what: $(tail -3 /tmp/amphi-xu.out)"; fi; }
expect_denied() {  # must fail AND mention a permission problem
  local what="$1"; shift
  if "$@" >/tmp/amphi-xu.out 2>&1; then
    fail "$what: unexpectedly succeeded"
  elif grep -qiE "permission denied|operation not permitted|access denied|owned by uid|refusing" /tmp/amphi-xu.out; then
    pass "$what ($(tail -1 /tmp/amphi-xu.out | cut -c1-90))"
  else
    fail "$what: failed for another reason: $(tail -3 /tmp/amphi-xu.out)"
  fi
}

echo "== setup (root)"
for u in "$OWNER" "$OTHER"; do
  if ! id "$u" >/dev/null 2>&1; then useradd -m -s /bin/bash "$u"; CREATED_USERS+=("$u"); fi
done
rm -rf "$ROOTDIR"; mkdir -p "$ROOTDIR/src"
cp -r "$REPO/cli" "$REPO/daemon" "$REPO/pyproject.toml" "$REPO/README.md" "$ROOTDIR/src/"
"$PY" -m venv "$ROOTDIR/venv"
"$ROOTDIR/venv/bin/pip" install -q "$ROOTDIR/src"
chmod -R a+rX "$ROOTDIR"
AMPHI="$ROOTDIR/venv/bin/amphi"

for u in "$OWNER" "$OTHER"; do
  install -d -o "$u" -g "$u" -m 0755 "/home/$u/amphi"
  cat > "/home/$u/amphi/amphi.yaml" <<YAML
monitor:
  interval_seconds: 0.5
daemon:
  state_dir: state
logging:
  file: logs/amphi.jsonl
  audit_file: logs/audit.jsonl
YAML
  chown "$u:$u" "/home/$u/amphi/amphi.yaml"; chmod 0644 "/home/$u/amphi/amphi.yaml"
  # Open the home directory so that ONLY Amphi's own permissions protect its files.
  chmod 0755 "/home/$u"
done
CFG_OWNER="/home/$OWNER/amphi/amphi.yaml"
CFG_OTHER="/home/$OTHER/amphi/amphi.yaml"
S="/home/$OWNER/amphi/state"
L="/home/$OWNER/amphi/logs"
echo "owner uid=$(id -u "$OWNER")  other uid=$(id -u "$OTHER")  python=$("$ROOTDIR/venv/bin/python" --version)"

echo "== owner starts the daemon and a dedicated test process"
expect_ok "owner: amphi start" as "$OWNER" "$AMPHI" start -c "$CFG_OWNER"
SLEEP_PID="$(as "$OWNER" sh -c 'nohup sleep 600 >/dev/null 2>&1 & echo $!')"
sleep 1
# a dry-run creates the owner's audit log
expect_ok "owner: isolate --dry-run" as "$OWNER" "$AMPHI" isolate "$SLEEP_PID" --action kill --dry-run -c "$CFG_OWNER"

echo "== file modes (stat as root, read-only)"
for entry in "$S:700" "$S/daemon.json:600" "$S/amphi.lock:600" "$S/daemon.err.log:600" "$L:700" "$L/amphi.jsonl:600" "$L/audit.jsonl:600"; do
  path="${entry%:*}"; want="${entry##*:}"; got="$(stat -c %a "$path")"
  if [ "$got" = "$want" ]; then pass "mode $path = $got"; else fail "mode $path = $got, want $want"; fi
done

echo "== other user tries to read or modify the owner's state (must be denied by the OS)"
expect_denied "other: list state dir"            as "$OTHER" ls "$S"
expect_denied "other: read daemon.json"          as "$OTHER" cat "$S/daemon.json"
expect_denied "other: read amphi.lock"           as "$OTHER" cat "$S/amphi.lock"
expect_denied "other: append daemon.err.log"     as "$OTHER" sh -c "echo x >> '$S/daemon.err.log'"
expect_denied "other: create stop.request"       as "$OTHER" touch "$S/stop.request"
expect_denied "other: list logs dir"             as "$OTHER" ls "$L"
expect_denied "other: read amphi.jsonl"          as "$OTHER" cat "$L/amphi.jsonl"
expect_denied "other: read audit.jsonl"          as "$OTHER" cat "$L/audit.jsonl"
expect_denied "other: amphi stop (owner config)" as "$OTHER" "$AMPHI" stop -c "$CFG_OWNER"
expect_denied "other: amphi start (owner config)" as "$OTHER" "$AMPHI" start -c "$CFG_OWNER"
expect_denied "other: amphi status (owner config)" as "$OTHER" "$AMPHI" status -c "$CFG_OWNER"

echo "== other user tries to contain the owner's process (real EPERM, no mocks)"
expect_denied "other: kill -STOP (OS sanity check)" as "$OTHER" kill -STOP "$SLEEP_PID"
expect_denied "other: amphi isolate suspend" as "$OTHER" "$AMPHI" isolate "$SLEEP_PID" --action suspend --reason xu -c "$CFG_OTHER"
expect_denied "other: amphi isolate kill --yes" as "$OTHER" "$AMPHI" isolate "$SLEEP_PID" --action kill --yes --reason xu -c "$CFG_OTHER"
state="$(ps -o stat= -p "$SLEEP_PID" | cut -c1)"
if [ "$state" != "T" ] && kill -0 "$SLEEP_PID" 2>/dev/null; then pass "owner's process still running (state $state)"; else fail "owner's process state $state"; fi
if grep -q '"event":"containment_access_denied"' "/home/$OTHER/amphi/logs/audit.jsonl"; then
  pass "other's audit log records containment_access_denied"
else
  fail "no containment_access_denied record in other's audit log"
fi

echo "== the owner can still operate normally"
expect_ok "owner: status running" sh -c "runuser -u $OWNER -- env -i HOME=/home/$OWNER PATH=/usr/bin:/bin $AMPHI status -c $CFG_OWNER | grep -q 'daemon: running'"
expect_ok "owner: isolate suspend" as "$OWNER" "$AMPHI" isolate "$SLEEP_PID" --action suspend --reason xu -c "$CFG_OWNER"
[ "$(ps -o stat= -p "$SLEEP_PID" | cut -c1)" = "T" ] && pass "owner's suspend took effect" || fail "owner's suspend did not take effect"
expect_ok "owner: isolate resume" as "$OWNER" "$AMPHI" isolate "$SLEEP_PID" --action resume -c "$CFG_OWNER"
expect_ok "owner: amphi stop" as "$OWNER" "$AMPHI" stop -c "$CFG_OWNER"
expect_ok "owner: status stopped" sh -c "runuser -u $OWNER -- env -i HOME=/home/$OWNER PATH=/usr/bin:/bin $AMPHI status -c $CFG_OWNER | grep -q 'daemon: stopped'"

echo
if [ "$FAILURES" -eq 0 ]; then echo "ALL CROSS-USER CHECKS PASSED"; else echo "$FAILURES CHECK(S) FAILED"; exit 1; fi
