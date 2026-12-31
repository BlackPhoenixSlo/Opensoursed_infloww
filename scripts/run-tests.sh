#!/usr/bin/env bash
#
#
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$ROOT/venv/bin/python"
CPY="$PY"; [ -x "$CPY" ] || CPY=python3
PATTERN="${1:-}"
NCPU="$(getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 2)"
JOBS="${RUN_TESTS_JOBS:-$(( NCPU / 2 > 0 ? NCPU / 2 : 1 ))}"
if [ "$PATTERN" = "--list-lanes" ]; then shift; exec "$CPY" "$ROOT/scripts/path_lanes.py" --root "$ROOT" "$@"; fi
if [ "$PATTERN" = "--lanes" ]; then shift; exec "$CPY" "$ROOT/scripts/path_lanes.py" --root "$ROOT" -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" --run "$@"; fi
PYTEST_XDIST=()
PYTEST_XDIST_SCOPE=()
if "$CPY" -c "import xdist" 2>/dev/null; then
  PYTEST_XDIST=(-n "$JOBS")
  PYTEST_XDIST_SCOPE=(-n "$JOBS" --dist loadscope)
fi
fail=0

checks() {
  local rc=0
  echo "──────── Comment budget ────────"
  local BUDGET_REL=scripts/comment-budget.json
  local BUDGET_PROBE_REF="${COMMENT_BASE:-origin/main}"
  if [ -f "$ROOT/$BUDGET_REL" ] || git -C "$ROOT" cat-file -e "HEAD:$BUDGET_REL" 2>/dev/null \
      || git -C "$ROOT" cat-file -e "$BUDGET_PROBE_REF:$BUDGET_REL" 2>/dev/null; then
    if [ ! -f "$ROOT/$BUDGET_REL" ]; then
      echo "✗ $BUDGET_REL missing but tracked in HEAD or $BUDGET_PROBE_REF"; rc=1
    else
      "$CPY" "$ROOT/scripts/comment_budget.py" --check --changed || rc=1
      local base_rev
      base_rev="$(git -C "$ROOT" merge-base HEAD "$BUDGET_PROBE_REF" 2>/dev/null || true)"
      if [ "${RUN_TESTS_COMMENT_TOOLS:-0}" = 1 ] || [ -z "$base_rev" ] \
          || [ "$("$CPY" "$ROOT/scripts/comment_budget.py" --scanner-changed "$base_rev" 2>/dev/null)" != 0 ]; then
        "$CPY" -m pytest -q ${PYTEST_XDIST[@]+"${PYTEST_XDIST[@]}"} "$ROOT/scripts/tests/test_comment_gate.py" "$ROOT/scripts/tests/test_comment_budget.py" || rc=1
      else
        echo "comment tools unchanged since $BUDGET_PROBE_REF; skipped scanner unit tests"
      fi
    fi
  else
    echo "no comment budget in this repo; skipped"
  fi

  echo "──────── Index gate ────────"
  "$CPY" "$ROOT/scripts/index_gate.py" --check || rc=1

  echo "──────── Cell scope ────────"
  "$CPY" "$ROOT/scripts/cell_scope_check.py" || rc=1

  echo "──────── Scripts (scripts/tests) ────────"
  local script_tests=(
    "$ROOT/scripts/tests/test_alerting.py"
    "$ROOT/scripts/tests/test_dm_peak_rates.py"
    "$ROOT/scripts/tests/test_index_gate.py"
    "$ROOT/scripts/tests/test_laptop_guards.py"
    "$ROOT/scripts/tests/test_path_lanes.py"
    "$ROOT/scripts/tests/test_run_tests_parallel.py"
    "$ROOT/scripts/verify-app/test_verify_app_fanvue.py"
  )
  [ -f "$ROOT/scripts/tests/test_db_schema.py" ] && script_tests+=("$ROOT/scripts/tests/test_db_schema.py")
  [ -f "$ROOT/scripts/tests/test_wt_setup.py" ] && script_tests+=("$ROOT/scripts/tests/test_wt_setup.py")
  [ -f "$ROOT/scripts/tests/test_wt_share_blocks.py" ] && script_tests+=("$ROOT/scripts/tests/test_wt_share_blocks.py")
  [ -f "$ROOT/scripts/tests/test_worktree_footprint.py" ] && script_tests+=("$ROOT/scripts/tests/test_worktree_footprint.py")
  [ -f "$ROOT/scripts/tests/test_site_alarm.py" ] && script_tests+=("$ROOT/scripts/tests/test_site_alarm.py")
  "$CPY" -m pytest -q ${PYTEST_XDIST_SCOPE[@]+"${PYTEST_XDIST_SCOPE[@]}"} "${script_tests[@]}" || rc=1
  [ -d "$ROOT/scripts/feature-videos" ] && { "$CPY" -m pytest -q "$ROOT/scripts/feature-videos" || rc=1; }
  if [ -f "$ROOT/scripts/tests/test_on_founder.py" ]; then
    "$CPY" -m pytest -q "$ROOT/scripts/tests/test_on_founder.py" || rc=1
  fi

  echo "──────── Deploy (deploy/tests, deploy/ae) ────────"
  local deploy=("$ROOT/deploy/tests"); [ -d "$ROOT/deploy/ae" ] && deploy+=("$ROOT/deploy/ae")
  "$CPY" -m pytest -q ${PYTEST_XDIST_SCOPE[@]+"${PYTEST_XDIST_SCOPE[@]}"} "${deploy[@]}" || rc=1
  if [ -f "$ROOT/.claude/skills/public-sync/test_leak_tree_cache.py" ]; then
    "$CPY" -m pytest -q "$ROOT/.claude/skills/public-sync/test_leak_tree_cache.py" || rc=1
  fi

  [ -n "$PATTERN" ] && return "$rc"
  if [ ! -x "$PY" ]; then
    echo "✗ venv python not found at $PY"; return 1
  fi
  echo "──────── Fansly (fansly/test_*.py) ────────"
  "$PY" "$ROOT/scripts/run_tests_parallel.py" "$ROOT/fansly" \
    -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || rc=1
  echo "──────── Privacy (privacy/test_*.py) ────────"
  "$PY" "$ROOT/scripts/run_tests_parallel.py" "$ROOT/privacy" \
    -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || rc=1
  echo "──────── LoyalFans (loyalfans/test_*.py) ────────"
  "$PY" "$ROOT/scripts/run_tests_parallel.py" --pytest "$ROOT/loyalfans" \
    -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || rc=1
  "$CPY" "$ROOT/scripts/path_lanes.py" --root "$ROOT" -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" --run || rc=1
  return "$rc"
}

backend() {
  echo "──────── Backend (service/tests/*.py) ────────"
  if [ ! -x "$PY" ]; then
    echo "✗ venv python not found at $PY"; return 1
  fi
  local rc=0
  "$PY" "$ROOT/scripts/run_tests_parallel.py" "$ROOT/service/tests" ${PATTERN:+"$PATTERN"} \
    -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || rc=1
  return "$rc"
}

frontend() {
  local rc=0
  echo "──────── Privacy mirror leak guard ────────"
  node "$ROOT/scripts/privacy-mirror.mjs" --check || rc=1
  echo "──────── LoyalFans mirror leak guard ────────"
  node "$ROOT/scripts/loyalfans-mirror.mjs" --check || rc=1
  echo "──────── Frontend (vitest, app/) ────────"
  if [ -f "$ROOT/app/vitest.config.ts" ] && [ -d "$ROOT/app/node_modules/vitest" ]; then
    ( cd "$ROOT/app" && pnpm test:run ${RUN_TESTS_VITEST_WORKERS:+--maxWorkers="$RUN_TESTS_VITEST_WORKERS"} ) || rc=1
  else
    echo "… vitest not installed yet (run T-TESTKIT); skipping frontend"
  fi
  return "$rc"
}

if [ -n "$PATTERN" ]; then
  checks || fail=1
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
    for g in checks backend frontend; do cat "$LOGS/$g.log" 2>/dev/null; done
    echo "❌ ABORTED ($1)"; exit 130
  }
  trap 'rm -rf "$LOGS"' EXIT
  trap 'abort INT' INT; trap 'abort TERM' TERM; trap 'abort HUP' HUP
  t0=$SECONDS
  echo "──────── Checks + backend + frontend in parallel (output printed when each group ends) ────────"
  set -m
  for g in checks backend frontend; do
    ( trap 'exit 130' INT; "$g" >"$LOGS/$g.log" 2>&1; rc=$?; echo "$rc" >"$LOGS/$g.rc"
      echo "… $g done in $((SECONDS - t0)) s (exit $rc)" ) </dev/null &
    PGIDS="$PGIDS $!"
  done
  set +m
  wait
  for g in checks backend frontend; do
    cat "$LOGS/$g.log"
    [ "$(cat "$LOGS/$g.rc" 2>/dev/null)" = 0 ] || { echo "✗ $g group failed"; fail=1; }
  done
fi

echo "─────────────────────────────────────────────"
if [ "$fail" -eq 0 ]; then echo "✅ ALL TESTS PASSED"; else echo "❌ SOME TESTS FAILED"; fi
exit "$fail"
