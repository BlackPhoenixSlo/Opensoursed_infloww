# Slop tests — quick only (owner 2026-12-03)
- Big slop runs banned for good: no `all`, `nightly` (paused), `--changed`, `--map`, medium/huge, >20 users, no load measuring. Quick bug-finding runs OK: one named scenario, small scale, ≤15 min. Never ask the owner for a big run. Never `service/chatterly.db` or prod; no test hooks in `service/`.

# Feature flags — ship ON (owner 2026-11-30)
- Every new feature switch / env flag / agency flag defaults ON (env unset = on, agency default true). Never ship a feature off and leave "turn it on" as an owner decision; never say "public = owner decision". Off by default only for: kill switches, debug/maintenance knobs, or a feature that cannot work without config the host lacks (external URL/key): then it turns itself on once that config exists. Risky? say so in the PR, still ship on. Exception (owner 2026-12-01): owner calls it an AE-only feature → default off, on for AE via AE env/agency setting; mark the env read with a trailing `##ae_only` comment and give it a reason in `scripts/proxy-health/flags_off.py` (`ENV_KNOBS`/`AGENCY_FLAGS`) so the sweep stops flagging it. `flags_off` in the sweep catches misses.

# State logic — reducers, not setState chains
- ≥2 `useState`s that change together / gate each other / jointly decide validity or payload → pure `(state, action) => state` reducer with typed `Action` union in a `.ts` beside the component, plus pure `canSubmit`/`buildPayload`, vitest tables (template `app/components/chat/fanDrawerForm.ts` + test). Component only dispatches. Single booleans stay `useState`; no global store.

# Test loop
- pytest suites (`slop/lib`, `scripts/proxy-health`): `venv/bin/python scripts/run_tests_parallel.py --pytest <dir> -j 8` (one file per process: slop/lib 56–60→23 s, proxy-health 14→10 s, same pass counts, measured 11-20), not plain `pytest <dir>`.
- Full suite: always via `~/.aso-suite/turn.sh <ticket>` from worktree root (queue; 2 slots on founder testing the branch merged with origin/main, plus a 3rd slot on the Mac only while its 5-min load <8); never a bare `scripts/run-tests.sh`. Blacksmith is banned for good (owner 2026-11-29): no testboxes, no Blacksmith runners.
- Iterating on app code: `cd app && pnpm exec vitest related --run <changed files>` (only tests importing them: 12–26 s vs ~70 s full, measured 11-17). Before PR: full suite via `turn.sh <ticket>` (app-only: `turn.sh <ticket> pnpm -C app test:run`; never a bare `pnpm test:run`, owner 2026-12-08: unqueued app runs overloaded the laptop).
- Small PRs skip the full suite (owner 2026-12-09: 7 queued suites, founder load 114): one module, ≤50 changed non-test lines, no shared plumbing (relay_cache, server.py routes, migrations, build/config) → its related tests green (`vitest related`, that service test file, that pytest file) + the new test fails without the fix is enough. The batch's full suite runs once per rwl window on its cutoff. Bigger but `app/`-only: app part only, `turn.sh <ticket> pnpm -C app test:run`. Anything else: full suite via `turn.sh` as above.
- PR verifiers (Gemini/Neon PRs, owner 2026-12-10): never a per-PR full suite. Small PR → related tests + review + re-measure the claimed win if cheap; bigger → app-only `turn.sh <t> pnpm -C app test:run`, else its touched test dirs. One batched full suite via `turn.sh` on a cutoff commit after a few merges or at the rwl window. Review + related tests <5 min may run on the Mac (nice 10, ≤2 workers); all else founder.

# Review
- Root `REVIEW.md` holds review rules (mirror `.claude/REVIEW.md`, keep identical); rwl skill reads it.
