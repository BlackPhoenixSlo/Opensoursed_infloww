#!/usr/bin/env bash
#
#
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/venv/bin/python"
PATTERN="${1:-}"
NCPU="$(getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)"
JOBS="${RUN_TESTS_JOBS:-$(( NCPU / 2 > 0 ? NCPU / 2 : 1 ))}"
fail=0

echo "──────── Comment budget ────────"
CPY="$PY"; [ -x "$CPY" ] || CPY=python3
BUDGET_REL=scripts/comment-budget.json
BUDGET_PROBE_REF="${COMMENT_BASE:-origin/main}"
if [ -f "$ROOT/$BUDGET_REL" ] || git -C "$ROOT" cat-file -e "HEAD:$BUDGET_REL" 2>/dev/null \
    || git -C "$ROOT" cat-file -e "$BUDGET_PROBE_REF:$BUDGET_REL" 2>/dev/null; then
  if [ ! -f "$ROOT/$BUDGET_REL" ]; then
    echo "✗ $BUDGET_REL missing but tracked in HEAD or $BUDGET_PROBE_REF"; fail=1
  else
    "$CPY" "$ROOT/scripts/comment_budget.py" --check || fail=1
    "$CPY" -m pytest -q "$ROOT/scripts/tests/test_comment_gate.py" "$ROOT/scripts/tests/test_comment_budget.py" || fail=1
  fi
else
  echo "no comment budget in this repo; skipped"
fi

echo "──────── Cell scope ────────"
"$CPY" "$ROOT/scripts/cell_scope_check.py" || fail=1

echo "──────── Scripts (scripts/tests) ────────"
"$CPY" -m pytest -q "$ROOT/scripts/tests/test_alerting.py" "$ROOT/scripts/tests/test_dm_peak_rates.py" "$ROOT/scripts/tests/test_laptop_guards.py" "$ROOT/scripts/tests/test_run_tests_parallel.py" "$ROOT/scripts/verify-app/test_verify_app_fanvue.py" || fail=1

backend() {
  echo "──────── Backend (service/tests/*.py) ────────"
  if [ ! -x "$PY" ]; then
    echo "✗ venv python not found at $PY"; return 1
  fi
  local rc=0
  "$PY" "$ROOT/scripts/run_tests_parallel.py" "$ROOT/service/tests" ${PATTERN:+"$PATTERN"} \
    -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || rc=1
  [ -n "$PATTERN" ] && return "$rc"
  echo "──────── Fansly (fansly/test_*.py) ────────"
  "$PY" "$ROOT/scripts/run_tests_parallel.py" "$ROOT/fansly" \
    -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || rc=1
  echo "──────── Privacy (privacy/test_*.py) ────────"
  "$PY" "$ROOT/scripts/run_tests_parallel.py" "$ROOT/privacy" \
    -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || rc=1
  return "$rc"
}

frontend() {
  local rc=0
  echo "──────── Privacy mirror leak guard ────────"
  node "$ROOT/scripts/privacy-mirror.mjs" --check || rc=1
  echo "──────── Frontend (vitest, app/) ────────"
  if [ -f "$ROOT/app/vitest.config.ts" ] && [ -d "$ROOT/app/node_modules/vitest" ]; then
    ( cd "$ROOT/app" && pnpm test:run ${RUN_TESTS_VITEST_WORKERS:+--maxWorkers="$RUN_TESTS_VITEST_WORKERS"} ) || rc=1
  else
    echo "… vitest not installed yet (run T-TESTKIT); skipping frontend"
  fi
  return "$rc"
}

if [ -n "$PATTERN" ]; then
  backend || fail=1
else
  LOGS="$(mktemp -d "${TMPDIR:-/tmp}/run-tests.XXXXXX")"
  PGIDS=""
  abort() {
    trap - INT TERM HUP
    for p in $PGIDS; do kill -INT -- "-$p" 2>/dev/null; done
    ( sleep 15; for p in $PGIDS; do kill -KILL -- "-$p" 2>/dev/null; done ) & dog=$!
    wait $PGIDS 2>/dev/null
    kill "$dog" 2>/dev/null
    for p in $PGIDS; do kill -KILL -- "-$p" 2>/dev/null; done
    for g in backend frontend; do cat "$LOGS/$g.log" 2>/dev/null; done
    echo "❌ ABORTED ($1)"; exit 130
  }
  trap 'rm -rf "$LOGS"' EXIT
  trap 'abort INT' INT; trap 'abort TERM' TERM; trap 'abort HUP' HUP
  t0=$SECONDS
  echo "──────── Backend + frontend in parallel (output printed when each group ends) ────────"
  set -m
  for g in backend frontend; do
    ( trap 'exit 130' INT; "$g" >"$LOGS/$g.log" 2>&1; rc=$?; echo "$rc" >"$LOGS/$g.rc"
      echo "… $g done in $((SECONDS - t0)) s (exit $rc)" ) </dev/null &
    PGIDS="$PGIDS $!"
  done
  set +m
  wait
  for g in backend frontend; do
    cat "$LOGS/$g.log"
    [ "$(cat "$LOGS/$g.rc" 2>/dev/null)" = 0 ] || { echo "✗ $g group failed"; fail=1; }
  done
fi

echo "─────────────────────────────────────────────"
if [ "$fail" -eq 0 ]; then echo "✅ ALL TESTS PASSED"; else echo "❌ SOME TESTS FAILED"; fi
exit "$fail"
