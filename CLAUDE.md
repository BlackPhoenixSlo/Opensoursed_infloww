# Slop tests — opt-in only (owner 2026-11-12)
- Never run slop by default. Change touches volume/concurrency (mass sends, sweeps, queues, many users)? Ask the owner if a slop run is needed; no answer = no slop. If yes: follow `slop/README.md` (`--scale=small`, no per-task volume; nightly sweep unchanged). Never `service/chatterly.db` or prod; no test hooks in `service/`.

# Feature flags — ship ON (owner 2026-11-30)
- Every new feature switch / env flag / agency flag defaults ON (env unset = on, agency default true). Never ship a feature off and leave "turn it on" as an owner decision; never say "public = owner decision". Off by default only for: kill switches, debug/maintenance knobs, or a feature that cannot work without config the host lacks (external URL/key): then it turns itself on once that config exists. Risky? say so in the PR, still ship on. Exception (owner 2026-12-01): owner calls it an AE-only feature → default off, on for AE via AE env/agency setting; mark the env read with a trailing `##ae_only` comment and give it a reason in `scripts/proxy-health/flags_off.py` (`ENV_KNOBS`/`AGENCY_FLAGS`) so the sweep stops flagging it. `flags_off` in the sweep catches misses.

# State logic — reducers, not setState chains
- ≥2 `useState`s that change together / gate each other / jointly decide validity or payload → pure `(state, action) => state` reducer with typed `Action` union in a `.ts` beside the component, plus pure `canSubmit`/`buildPayload`, vitest tables (template `app/components/chat/fanDrawerForm.ts` + test). Component only dispatches. Single booleans stay `useState`; no global store.

# Test loop
- pytest suites (`slop/lib`, `scripts/proxy-health`): `venv/bin/python scripts/run_tests_parallel.py --pytest <dir> -j 8` (one file per process: slop/lib 56–60→23 s, proxy-health 14→10 s, same pass counts, measured 11-20), not plain `pytest <dir>`.
- Full suite: laptop only, `nice -n 10 scripts/run-tests.sh`. Blacksmith is banned for good (owner 2026-11-29): no testboxes, no Blacksmith runners.
- Iterating on app code: `cd app && pnpm exec vitest related --run <changed files>` (only tests importing them: 12–26 s vs ~70 s full, measured 11-17). Before PR: full `scripts/run-tests.sh` (or `pnpm test:run` for app-only) — related never replaces it.

# Review
- Root `REVIEW.md` holds review rules (mirror `.claude/REVIEW.md`, keep identical); rwl skill reads it.
