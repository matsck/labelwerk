#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 the Stickerbox authors
# Run the test suites against a simulated printer (supvan-cups' mock mode).
#
#   SUPVAN_BIN=/opt/supvan-cups/target/release/supvan-printer-app \
#   SUPVAN_CLONE=/opt/supvan-cups \
#   tests/run_tests.sh [all|installer|queue|ui|attack] ...
#
# installer  install.sh in simulated machines (needs SUPVAN_CLONE: a supvan-cups
#            clone that contains the base commit; changes nothing outside /tmp)
# unit       queue cases that need exact timing; the admin tool and planted links (no servers)
# queue      queue scenarios: printer server restarts, cancels within a run, ...
# multi      several printers: per-printer and shared queue, roll sizes, removing one
# ui         browser tests (needs: pip install playwright && playwright install chromium)
# attack     malformed and hostile input against both services, and the
#            Home Assistant bridge settings (their own services on spare ports)
#
# Needs the app's packages (python3-flask, -pil, -waitress, -markdown,
# poppler-utils) and a supvan-printer-app built from the patched source.
# Safe on the label server itself: everything runs on its own ports (18080,
# 18631, 18632), with its own data in a temporary folder, and the simulated
# printer listens on this machine only, so it is never announced on the
# network. Exit status: 0 = everything passed.
set -uo pipefail
TESTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG="$(dirname "$TESTS")"
SUPVAN_BIN="${SUPVAN_BIN:-$(command -v supvan-printer-app || true)}"
WORK="$(mktemp -d /tmp/sb-tests.XXXXXX)"
SUITES=("$@"); [[ ${#SUITES[@]} -eq 0 || ${SUITES[0]} == all ]] && SUITES=(installer unit queue multi ui attack)

# The simulated printer and the Stickerbox under test, on their own ports.
export SUPVAN_INFO_PORT=18632 SUPVAN_HOST=127.0.0.1
export XDG_STATE_HOME="$WORK/xdg-state"   # the simulated printers' list, not in your home folder
export STICKERBOX_SUPVAN_INFO_URL=http://127.0.0.1:18632/status.json
export SB_URL=http://localhost:18080 SB_IPP=ipp://localhost:18631/ipp/print/supvan_mock
export SB_SHOTS="$WORK/screenshots" SB_FIXTURES="$WORK/fixtures"
SUP_PID=""; SB_PID=""
failed=(); passed=(); skipped=()

stop() {
  [[ -n $SB_PID ]] && kill "$SB_PID" 2>/dev/null; [[ -n $SUP_PID ]] && kill "$SUP_PID" 2>/dev/null
  wait "$SB_PID" "$SUP_PID" 2>/dev/null; SB_PID=""; SUP_PID=""
  return 0
}
trap 'stop; echo "Screenshots and logs: $WORK"' EXIT

need_supvan() {
  [[ -x ${SUPVAN_BIN:-} ]] && return 0
  echo "SUPVAN_BIN must point to a built supvan-printer-app (with the patches)." >&2
  return 1
}

# start STATE LOGIN(on|off) [VAR=VALUE...]: simulated printer(s) + Stickerbox
# with fresh data; login off gets a key in STATE/test.key, login on the
# password "test-password-1". VAR=VALUE go to the simulated printers.
start() {
  local state=$1 login=$2; shift 2
  stop
  rm -rf "$state" "$WORK/supvan" "$XDG_STATE_HOME"; mkdir -p "$state" "$WORK/supvan"
  (cd "$WORK/supvan" && exec env "$@" SUPVAN_MOCK=1 SUPVAN_PORT=18631 IPP_PRINTER_APP_RETRY_MS=300 \
     IPP_PRINTER_APP_POLL_SECS=2 RUST_LOG=info "$SUPVAN_BIN") >"$WORK/supvan.log" 2>&1 &
  SUP_PID=$!
  if [[ $login == off ]]; then
    python3 "$PKG/tools/stickerbox-admin" --state "$state" setup --login off >/dev/null
    python3 "$PKG/tools/stickerbox-admin" --state "$state" key create tests | tail -1 >"$state/test.key"
  else
    echo "test-password-1" | python3 "$PKG/tools/stickerbox-admin" --state "$state" setup --password-stdin --login on >/dev/null
  fi
  (cd "$PKG/app" && exec env STICKERBOX_STATE="$state" STICKERBOX_PORT=18080 \
     STICKERBOX_SUPVAN_URL=http://localhost:18631 python3 stickerbox.py) >"$WORK/stickerbox.log" 2>&1 &
  SB_PID=$!
  for _ in $(seq 1 50); do
    curl -fs -o /dev/null -H "Host: localhost" "$SB_URL/api/auth/status" && return 0
    sleep 0.2
  done
  echo "Stickerbox didn't start - see $WORK/stickerbox.log" >&2
  return 1
}

# verdict NAME OUTPUT-FILE EXIT-CODE: passed only if the suite exited 0, ran
# at least one check, and shows no BAD/FAIL line, traceback or browser error.
verdict() {
  local name=$1 out=$2 rc=$3 why=""
  if (( rc == 124 )); then why="timed out"
  elif (( rc != 0 )); then why="exit code $rc"
  elif grep -qE '^ *(BAD|FAIL)|Traceback|errors: \[[^]]' "$out"; then why="failed checks"
  elif ! grep -qE '^ *ok ' "$out"; then why="no checks ran"; fi
  if [[ -n $why ]]; then
    failed+=("$name"); printf '  FAIL  %s (%s)\n' "$name" "$why"
    grep -E '^ *(BAD|FAIL)|Error|errors: \[[^]]|Killed' "$out" | head -8 | sed 's/^/        /'
  else
    passed+=("$name"); printf '  ok    %s\n' "$name"
  fi
}

skip() { skipped+=("$1"); printf '  skip  %s (%s)\n' "$1" "$2"; }

for suite in "${SUITES[@]}"; do
  case $suite in
    installer)
      echo "== installer (simulated machines)"
      if [[ -z ${SUPVAN_CLONE:-} ]]; then skip installer "set SUPVAN_CLONE"; continue; fi
      bash "$TESTS/installer_scenarios.sh" >"$WORK/installer.log" 2>&1; rc=$?
      tail -1 "$WORK/installer.log" | sed 's/^/  /'
      verdict installer "$WORK/installer.log" $rc ;;
    unit)
      echo "== unit tests (queue, access, admin, app)"
      (cd "$TESTS" && timeout 300 python3 queue_unit.py && timeout 300 python3 auth_unit.py && timeout 300 python3 admin_unit.py && timeout 300 python3 app_unit.py) >"$WORK/unit.log" 2>&1; rc=$?
      tail -1 "$WORK/unit.log" | sed 's/^/  /'
      verdict unit "$WORK/unit.log" $rc ;;
    queue)
      echo "== queue scenarios"
      need_supvan || { failed+=(queue); continue; }
      stop
      (cd "$TESTS" && SUPVAN_BIN="$SUPVAN_BIN" timeout 900 python3 queue_scenarios.py) >"$WORK/queue.log" 2>&1; rc=$?
      tail -1 "$WORK/queue.log" | sed 's/^/  /'
      verdict queue "$WORK/queue.log" $rc ;;
    multi)
      echo "== several printers"
      need_supvan || { failed+=(multi); continue; }
      stop
      (cd "$TESTS" && SUPVAN_BIN="$SUPVAN_BIN" timeout 900 python3 multi_scenarios.py) >"$WORK/multi.log" 2>&1; rc=$?
      tail -1 "$WORK/multi.log" | sed 's/^/  /'
      verdict multi "$WORK/multi.log" $rc ;;
    ui)
      echo "== browser tests"
      need_supvan || { failed+=(ui); continue; }
      python3 -c "import playwright" 2>/dev/null || { skip ui "pip install playwright && playwright install chromium"; continue; }
      start "$WORK/state" off || { failed+=(ui); continue; }
      export SB_KEY_FILE="$WORK/state/test.key"
      for t in flow final multi devices dark overflow details logview preview doclinks templates ingress; do
        (cd "$TESTS/ui" && timeout 400 python3 "$t.py") >"$WORK/ui-$t.log" 2>&1; rc=$?
        verdict "ui/$t" "$WORK/ui-$t.log" $rc
      done
      # The queue tab needs prints that take a while (to see them waiting and cancel one).
      start "$WORK/state-qtab" off SUPVAN_MOCK_DELAY_MS=5000 || { failed+=(ui/qtab); continue; }
      (cd "$TESTS/ui" && SB_KEY_FILE="$WORK/state-qtab/test.key" timeout 400 python3 qtab.py) >"$WORK/ui-qtab.log" 2>&1; rc=$?
      verdict ui/qtab "$WORK/ui-qtab.log" $rc
      start "$WORK/state-printers" off SUPVAN_MOCK_PRINTERS=3 SUPVAN_MOCK_ROLLS=40x30,50x80,none \
        SUPVAN_MOCK_DELAY_MS=3000 || { failed+=(ui/printers); continue; }
      (cd "$TESTS/ui" && SB_KEY_FILE="$WORK/state-printers/test.key" timeout 400 python3 printers.py) >"$WORK/ui-printers.log" 2>&1; rc=$?
      verdict ui/printers "$WORK/ui-printers.log" $rc
      start "$WORK/state-login" on || { failed+=(ui/login); continue; }
      (cd "$TESTS/ui" && SB_STATE="$WORK/state-login" timeout 400 python3 login.py) >"$WORK/ui-login.log" 2>&1; rc=$?
      verdict ui/login "$WORK/ui-login.log" $rc ;;
    attack)
      echo "== attack tests"
      need_supvan || { failed+=(attack); continue; }
      start "$WORK/state" off || { failed+=(attack); continue; }
      (cd "$TESTS" && STICKERBOX_STATE="$WORK/state" timeout 900 python3 fuzz_app.py) >"$WORK/attack-stickerbox.log" 2>&1; rc=$?
      grep -E "checks ok" "$WORK/attack-stickerbox.log" | tail -1 | sed 's/^/  /'
      verdict attack/stickerbox "$WORK/attack-stickerbox.log" $rc
      (cd "$TESTS" && timeout 900 python3 fuzz_supvan.py "$SUP_PID") >"$WORK/attack-supvan.log" 2>&1; rc=$?
      grep -E "cases ok" "$WORK/attack-supvan.log" | tail -1 | sed 's/^/  /'
      verdict attack/supvan "$WORK/attack-supvan.log" $rc
      stop
      (cd "$TESTS" && PKG="$PKG" timeout 300 python3 bridge_settings.py) >"$WORK/attack-bridge.log" 2>&1; rc=$?
      grep -E "bridge checks ok|FAIL" "$WORK/attack-bridge.log" | tail -1 | sed 's/^/  /'
      verdict attack/bridge "$WORK/attack-bridge.log" $rc ;;
    *) echo "Unknown suite: $suite (all, installer, unit, queue, multi, ui, attack)" >&2; exit 2 ;;
  esac
done

echo
echo "${#passed[@]} passed, ${#failed[@]} failed${failed:+: ${failed[*]}}, ${#skipped[@]} skipped${skipped:+: ${skipped[*]}}"
# SB_STRICT=1 (CI): a skipped suite counts as a failure.
(( ${#failed[@]} == 0 )) && { [[ ${SB_STRICT:-0} != 1 ]] || (( ${#skipped[@]} == 0 )); }
