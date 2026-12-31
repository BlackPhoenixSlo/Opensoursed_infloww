# Slop tests — quick only (owner 2026-12-03)
- Rules: global `~/.claude/CLAUDE.md`. Repo: never touch `service/chatterly.db` or prod; no test hooks in `service/`.

# Feature flags — ship ON (owner 2026-11-30)
- Every new feature switch / env flag / agency flag defaults ON (env unset = on, agency default true). Never ship a feature off and leave "turn it on" as an owner decision; never say "public = owner decision". Off by default only for: kill switches, debug/maintenance knobs, or a feature that cannot work without config the host lacks (external URL/key): then it turns itself on once that config exists. Risky? say so in the PR, still ship on. Exception (owner 2026-12-01): owner calls it an AE-only feature → default off, on for AE via AE env/agency setting; mark the env read with a trailing `##ae_only` comment and give it a reason in `scripts/proxy-health/flags_off.py` (`ENV_KNOBS`/`AGENCY_FLAGS`) so the sweep stops flagging it. `flags_off` in the sweep catches misses.

# State logic — reducers, not setState chains
- ≥2 `useState`s that change together / gate each other / jointly decide validity or payload → pure `(state, action) => state` reducer with typed `Action` union in a `.ts` beside the component, plus pure `canSubmit`/`buildPayload`, vitest tables (template `app/components/chat/fanDrawerForm.ts` + test). Component only dispatches. Single booleans stay `useState`; no global store.

# Test loop
- Fresh worktree: run `bash scripts/wt-setup.sh` once to link `venv`, `app/node_modules`, `web/node_modules` (main checkout, else a shared per-lock tree in `~/.cache/infloww-wt-deps`; never install a copy per worktree) and seed `app/tsconfig.tsbuildinfo` (avoids cold 60 s `tsc` and missing-module failures); run repo scripts via `venv/bin/python`, not `python3`.
- `service/tests/test_*.py` are standalone scripts, not pytest: run `venv/bin/python service/tests/<file>.py` (or `venv/bin/python scripts/run_tests_parallel.py <files...> -j 4` for several).
- pytest suites (`slop/lib`, `scripts/proxy-health`): `venv/bin/python scripts/run_tests_parallel.py --pytest <dir> -j 8` (one file per process), not plain `pytest <dir>`.
- Full suite: always via `~/.aso-suite/turn.sh <ticket>` from worktree root (queue; founder tests the branch merged with `origin/main`); never a bare `scripts/run-tests.sh`. Blacksmith is banned for good (owner 2026-11-29): no testboxes, no Blacksmith runners.
- Iterating on app code: `cd app && nice -n 10 pnpm exec vitest related --run --maxWorkers=4 <changed files>`; never a bare `pnpm test:run` (owner 2026-12-08: unqueued app runs overloaded the laptop).
- Local Mac: one test/`tsc` command per shell call (never chain `vitest` + `tsc`), always `nice -n 10`; one-off `pytest`/`python -c` in `timeout 60` (`pytest` ≤30 s: `timeout 30`).
- Before PR (also Gemini/Neon PR verifiers): no per-PR full suite for small PRs (owner 2026-12-09): one module, ≤50 changed non-test lines, no shared plumbing (`relay_cache`, `server.py` routes, migrations, build/config) → its related tests green (`vitest related`, that service test file, that pytest file) + the new test fails without the fix is enough. Verifiers also re-measure the claimed win if cheap. Bigger but `app/`-only: `turn.sh <ticket> pnpm -C app test:run`. Anything else: full suite via `turn.sh`. The batch's full suite runs once on a cutoff commit (rwl window or after a few merges).
- Merge gate (`~/.claude/hooks/merge-gate.py`): PR head needs green `founder/tests`/`founder/related` (none red/pending): small PR → `~/.local/bin/ci-run <related tests>` (service test: `turn.sh <ticket> bash scripts/run-tests.sh <test_name>`; `python <file>` posts no status), bigger → `turn.sh`, from a clean committed worktree root (new commit = new run).

# Review
- Root `REVIEW.md` holds review rules (mirror `.claude/REVIEW.md`, keep identical); rwl skill reads it.
- `gh`: pass `-R <owner/repo>` (multi-remote); never `gh pr edit` (Projects classic), use `gh api -X PATCH repos/<owner>/<repo>/pulls/<n> -F body=@<file>`.
