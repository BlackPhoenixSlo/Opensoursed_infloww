# slop/: mass-data, mass-user tests against the real app

A slop test seeds a large synthetic world, sets many simulated users loose on the
real relay and the real UI, and checks invariants. It answers "does this work in
practice, at volume" rather than "does this unit behave". All of it lives in this
folder. Each task adds to it, so later tasks reuse earlier seeders and actors.

```sh
slop/run --list
slop/run inbox                                   # any substring of a scenario name
slop/run inbox --scale=medium --users=120        # volume check, 120 concurrent users (nightly only, never per task)
slop/run inbox --break                           # break-it-once: green baseline, then the fault
slop/run inbox --break --baseline=slop/evidence/<run-dir>   # reuse a no-fault run (same knobs, same Run identity)
slop/run inbox --rate=20                         # open loop: 20 frames/s per Creator
slop/run all --no-ui                             # every scenario, skip next dev/Playwright
slop/run inbox --set per_fan=20 --seed=7         # scenario params, another deterministic world
slop/run big-model --dms-per-min=50,100,200       # any --knob=value is a scenario param too
slop/run big-model --profile                      # + per-stage stack profile of the relay
slop/run fan-list-chips --net=jp                  # every page actors/ui.py opens on a lib/net.py phone network
slop/run big-model --break --fault=access-log-writer-spin-waits --baseline=slop/evidence/<run-dir>
                                                 # break-it-once with another fault than the scenario's
SLOP_PY=/usr/local/bin/python slop/run ...       # another Python for the relay (with `coverage` for --map)
slop/run all --timeout=600                       # wall clock per scenario run (default 1800 s, 0 = none)
slop/run --changed                               # only the scenarios the diff reaches (slop/map.json), cheapest first
slop/run --changed --dry                         # print and record the pick, run nothing; other knobs as for `all`
slop/run --changed --budget=0                    # no time cap on the shared/layout tail (default 15 min); slop/harness diffs only, never 01:00-08:30Z
slop/run all --map                               # rebuild slop/map.json (clean tree; coverage on, slower)
slop/run inbox --no-wait                         # INFRA at once if no gate slot is free or admission fails
SLOP_MAX_LOAD=6 SLOP_LOCK_WAIT_S=600 slop/run inbox   # the machine gate's load cap (default 12) and overall wait (3600 s)
python3 ~/.slop/gate.py status                   # slot holders, who queues, load, machine threads, would admission pass
python3 ~/.slop/gate.py run -- venv/bin/python -m pytest tests/test_webhook_dispatch.py   # any other heavy work, same gate
slop/run nightly --detach                        # the daily relevant-only sweep in the background (below: Nightly)
```

One machine gate: every `slop/run` from any checkout, worktree or repo takes one of
`SLOP_MAX_RUNS` (6) slots of `~/.slop/gate.py`, then waits for admission (load and threads);
never hand-roll a `lockf` or an `until load < N` loop around it, and gate other heavy work with
`gate.py run --` ("The machine gate" below).

Needs the repo's `venv/` (FastAPI, uvicorn, httpx, Playwright with Chromium) and
`node` with `app/node_modules` for UI scenarios (`web/node_modules` for fleet-200's
landing build, `desktop/node_modules` for notif_click's Electron). In a linked worktree (`git worktree add`), `slop/run` copies `app/node_modules` from the main checkout (APFS clone, with plain copy fallback) and links the other dependencies it lacks. It replaces an old `app/node_modules` symlink by removing the link itself. `slop/run --list` prepares them too, so `venv/bin/python` for service tests works there. Exit code: 0 every scenario passed
(SKIP is not a pass, but not a failure), 1 a check failed, 2 a usage error (bad arguments), 3 infra (the stack did not
come up, the scenario crashed, it ran past `--timeout`, or SIGTERM/SIGHUP stopped the invocation), 75 the machine gate gave up (slot
or admission) or its thread guard killed the run (`thread-guard.txt` in its evidence folder). With `--break`:
0 CAUGHT, 1 NOT CAUGHT, 3 INCONCLUSIVE.

`--timeout` bounds each scenario run from stack start to teardown (a hung browser
close or teardown included). Past it, SIGALRM cancels the scenario, its finally blocks
and the stack's teardown run, the run is INFRA (`scenario finished within --timeout`
FAIL, summary written), and the next scenario starts.
SIGTERM and SIGHUP also unwind the run through its finally blocks, including wire teardown: that run is INFRA,
the remaining scenarios are skipped, exit 3.

## Break-it-once

Each fault in `lib/faults.py` patches one product function and names the checks it
`targets`. `--break` runs a no-fault baseline (or reads `--baseline <run-dir>`, which
must have the same scenario, scale, users, seed, UI and params and the same Run identity: see
"Fast local feedback"), then the fault run.
CAUGHT only if every targeted check went PASS -> FAIL. Any other check that changed is
printed as noise and catches nothing (a p95 miss or a flaky screen is not a catch).
INCONCLUSIVE: either run hit infra, the baseline is not green on a target, a target
was skipped, a target name matches no check, or the source changed between or during the
baseline and the fault run (`raced`). The verdict is appended to the fault
run's `summary.txt` and written to its `break.json`.

A client fault (`Fault(None, targets, browser=((regex, replacement), ...))`) breaks the
app's own code the same way, in flight and never in the repo: `actors/ui.py` routes every
`/_next/static/**.js` the browser loads, applies the rewrites to the unminified module
`next dev` serves, and counts the matches (`browser_fault_hits` in `metrics.json`, and
`browser_fault_files`: the files the rewrites hit, each with its matches summed over every
load of it). A run where a rewrite matched nothing is INFRA (a stale pattern, or `--no-ui`),
so it can never read as NOT CAUGHT; so is one whose matches landed in any number of distinct
files but the fault's `browser_files` (default 1): the pattern must stay unique to the
module it breaks, or a red check could be another module's. That INFRA's reason is one line
naming the fault, the count and each matched file with its matches (`client fault <name>: its
rewrites matched N served JS files, expected M: <file> (k matches), ...`; the same for node
modules), printed as `slop: INFRA <scenario>: <reason>` and in `summary.txt`'s `infra:` and the
verdict's `inconclusive:`; after a crash or timeout it is appended to that reason. Declared: only the fault run
routes the JS through the harness (fetched, rewritten, served), so its page loads are a
little slower; a file the page dropped mid-load is aborted, never served unpatched. A check
that runs the app's own TypeScript in node (`lib/app_ts.py`) gets the same rewrites on the
modules it loads, so a client fault can be caught without a browser too: those matches count
toward `browser_fault_hits`, the modules they hit are `app_ts_fault_files`, and they too must
land in 0 or exactly `browser_files` modules (`ts_files` when set: a module `next dev` bundles into
several page chunks is still one source file in node).

The load must not depend on the fault: actors pick what to do from the seed, not from
what the faulted route answered, else the fault also changes the load and a latency
budget goes red as noise.

## Fast local feedback

The loop while developing, all of it already here (no other selection exists), once the owner opted in to a
slop run for this change (root `CLAUDE.md` "Slop tests — opt-in only": never by default, no answer = no slop):

```sh
slop/run --changed --dry          # what the diff reaches, with estimates; runs nothing, takes no gate slot
slop/run --changed                # run those picks (own/flow always, the shared tail within --budget)
slop/run <pick> --break --baseline=slop/evidence/<its green folder>   # each pick whose FAULT/targets this diff adds or changes
```

`--changed` is for development. `slop/run all` stays the complete sweep (deploys, harness-wide changes);
the daily `slop/run nightly` runs the relevant subset (below: Nightly).

`--baseline` reuses a green folder only at the same Run identity: same knobs, same source (HEAD, the
tracked diff, every untracked non-ignored file, `app/.env*`, `app/node_modules/.slop-lock-sha`, the venv's
python and installed dependencies (its site-packages dist-info names; npm/pnpm install metadata under
`app/` and `web/` `node_modules`; not their file content: a package edited in place without reinstalling
is not seen); a symlinked input counts by its target's content (a directory by every entry under it, up to
5000), and a dangling one, a bigger directory or a link cycle leaves no source_id, so nothing is reused;
`app/tsconfig.json` / `next-env.d.ts` as the checkout holds them once slop is done: a stack's saved originals
where its exit, or the next stack after a killed one, restores them) and
the same caller environment (every env var but shell noise, the gate's bookkeeping and admission-only
waits and `SLOP_NIGHTLY`; `PATH`, `SLOP_GATE` and the guard limits count), and for `--break` the same
`--timeout` (a shorter fault run timing out would read as CAUGHT). Record and reuse from the same kind of shell: a
conda-activated shell differs by `PATH`. Every run folder's `metrics.json` `params` carries `source_id`
(at start), `source_id_end` (after teardown), `env_id` and `env_names` (names only, never values). A
mismatch is INCONCLUSIVE, exit 3, before any fault run, with one `inconclusive:` line naming `source`, the
added/removed env vars, or `env value changed (values are not stored)`; a folder from before Run identity
says `re-run without --baseline`. `raced` (the baseline's own start and end source differ, or the fault
run's differ from the baseline's; also for `--break` without `--baseline`): re-run with nobody editing the
checkout. Source is read at a run's start and end only: an edit made and reverted within one run is not
detected. p95-vs-last-green and `--changed` estimates still match on knobs and world only, across commits.

`slop/run <args> --share` (opt-in; `lib/share.py`): when another session asks for exactly the same run at
the same time (the same args in the same order, checkout, working directory, source and caller env: the Run
identity; reordered flags never share), the later caller waits outside the gate (no slot, no stack) and
gets the live run's output verbatim after one `slop: shared run of pid N (started T)` line, and its exit code (0, 1, 3, gate 75, a signal exit as 128+N). Use it
when parallel agents may ask for the same pick. It never serves a finished run: a request after the live
one ended runs fresh. Repeats and flake hunts must omit it (without `--share` every run is a Fresh run);
nightly never passes it, no env var turns it on, and it is refused (exit 2) with `--map` and `nightly`.
The follower ends INFRA exit 3, with the leader's log so far, when the leader was cancelled or died without
a result, its source changed during the run (re-run; no automatic re-run), it did not publish within 10 s,
or `SLOP_SHARE_WAIT_S` (default 7200 s) ran out. Cancelling a follower stops only that follower (exit 3).
A cancelled leader stops its child as nightly does (SIGINT, its tree after 60 s) and publishes no result.
Files: `slop/evidence/.share/` (per checkout), all kept (one small log per shared run: no age-based cleanup can
know how long another caller's follower waits); delete them by hand only while no `--share` run is live.

The machine gate's limits, as observed (see "The machine gate"): 6 slots, admission at load < 12 and
machine threads < 12000, a 20 s stagger between starts, medium/120 and larger runs exclusive. The
2026-11-09 nightly (5h03m) spent 1129 s (6.2 %) waiting in it. This loop changes none of them: never speed
up by raising slots or limits.

## Which scenarios to run

`slop/run all` is ~37 min with `--no-ui`, ~65+ with UI (small, measured from the runs' `seconds`).
`slop/run --changed` runs only the scenarios the diff can reach, from `slop/map.json`, which runs
built: no list to curate. `all` stays for deploys and harness-wide changes.

- `slop/run <target> --map` runs the scenarios under coverage.py (`COVERAGE_CORE=sysmon`, lines
  only; the relay's Python, `SLOP_PY` if set, needs `coverage` installed too): every relay the stack
  starts (`lib/stack.py` `relay_cmd()`, env `SLOP_COVERAGE`), saved every 5 s (`POST
  /__slop/coverage-save`, lib/procmon.py) and once before teardown, so a SIGKILLed relay keeps its
  data; and the harness process (`slop/` only) from just before the scenario is imported, plus the
  slop modules already loaded in the process (an earlier scenario of the same `all --map` imported
  them: listed with no functions). Its browsers record every main-frame path they navigate to
  (`actors/ui.track`: owner_browser, owner_tabs, chatter_tab, popups, and the contexts dashboard-load
  and fleet-200 open themselves) in `ui-pages.json`; actors' plain HTTP calls to an app or the fleet
  edge (`lib/client.py` `Recorder.urls`) record their paths in `http-pages.json` (a `route.ts` such as
  `/site-auth` reached with no browser). Then the scenario's map entry is replaced: `{"sha", "built",
  "seconds", "scale", "ui", "py": {file: [functions whose body ran]}, "pages": [browser and HTTP
  paths], "http_pages": [HTTP only]}` (functions qualified `Class.method` / `outer.inner`,
  from `ast` over the file at `sha`; a file is listed when any of its lines ran). A `--no-ui` run of
  a UI scenario keeps the old entry's pages and unions its earlier Python reach. An INFRA run keeps the old entry; entries of deleted
  scenarios go. `--map` refuses a dirty tree under service/ slop/ scripts/ app/ deploy/fleet/
  desktop/ (the sha must be the code that ran) and runs with `map: true` in `params`, so a coverage
  run is never another run's p95 or break baseline; its budget reds do not block the map. Not with
  `--break` or `--changed`.
- `slop/run --changed [--dry]` diffs the tree now (branch commits, staged, uncommitted and untracked
  files) against `git merge-base HEAD origin/main` (else `main`; `--since=<ref>` overrides it,
  `--since=map` diffs against each entry's sha: drift since the sweep), so a clean main picks
  nothing (`git diff -U0 --no-renames`: a rename is its old path deleted, every line touched, and
  its new path added) under service/ slop/ scripts/demo-shots/ app/ deploy/fleet/ desktop/. The map
  is matched by function name against the file at the entry's sha; the header prints the base and
  the map's age in commits, with a WARN to `slop/run all --map` past 200. It picks
  (`lib/selection.py`, pure, tables in `lib/test_selection.py`):
  - Python: a changed line inside a function body picks the scenarios that ran that function; one at
    module level, on a decorator or signature (they run when the enclosing body runs: module level
    for a top-level def, the outer function for a nested one), or inside a function the base or the
    map's sha did not have (a new or renamed function, an override) picks every scenario that lists
    the file. Blank lines and module comments pick nothing; an inserted line is judged where it lands.
  - App: a changed file picks the scenarios whose recorded pages match a route (`page`/`route`,
    `(group)` dropped, `[x]` one segment) or layout prefix that imports it (the walk of
    `app/test-import-graph.ts`, side-effect `import "./x.css"` and `.js` specifiers of `.ts` sources
    too); the root layout's, `middleware.ts`'s and `proxy.ts`'s trees, `globals.css`, `app/fonts/`, `public/` and app
    config (`next.config.*`, `package.json`, ...) pick every scenario a browser drove; a deleted app
    file picks every scenario with pages. Tooling (`*.config.*` other than next/postcss, vitest,
    eslint, `next-env.d.ts`) is ignored.
  - Other runtime files: `scripts/demo-shots/fetch-guard.cjs` every scenario a browser drove;
    `deploy/fleet/**` the scenarios listing `lib/box.py` or `lib/edge.py`; `desktop/**` those listing
    `actors/notif_click.py`; `slop/lib/*.mjs` those listing `lib/app_ts.py`; any other non-.py file
    under service/ or slop/ (json, sql, `slop/run`, ...) every scenario, `shared`, with a WARN.
  - A scenario whose own file changed is always picked.

  Each reason has a tier, the scenario's is its best: `own` (its file changed), `flow` (through a
  function, module-level hunk, route or runner at most 15% of the mapped scenarios run / list /
  visit: the flow's own code), `shared` (more of them), `layout` (the root layout / middleware / proxy tree,
  globals.css, fonts, public/, app config, fetch-guard, a deleted app file). A route reason beats a
  layout one. They run tier first, then by estimated seconds: the newest green non-`--map` run at
  this scale and UI in `evidence/`, else the map's (coverage-mode, slower); the summary says which
  (`est: evidence|map`). `own` and `flow` always run, `shared` and `layout` only while the estimate
  (own/flow included) stays within `--budget=MIN` (default 15, 0 = no cap): from the first that would
  pass it the rest print as `SKIP (budget)`, are never counted green and leave the exit code alone.
  With `--no-ui`, a pick whose every reason is a page a browser visited prints as `SKIP (needs
  UI)`, same rules. A scenario declaring `P95_VS_LAST`, `CPU_BUDGET_PCT` or `POOL_GATE` is tagged
  `volume` (in the pick and `--list`): its `--scale=medium --users=120 --no-ui` runs only in the nightly `volume` phase (3 per night, rotating), never per task
  (owner 2026-11-12); `--break --baseline=<its green folder>` is for each scenario whose
  `FAULT` or targets the diff adds or changes, any tier (`--changed --break` refuses: break is per scenario, by name). It prints each pick with its
  estimate, tier, tag and reasons, the base shas and how far behind HEAD, the WARNs (a file absent at a map sha picks every scenario as `shared`; a file no mapped
  scenario reaches is printed as `NOT VERIFIED (no scenario reaches)`; `not executed by any scenario:
  file::func`: a body hunk in a function no scenario ran; `deleted app file`; `non-.py runtime file`;
  never a failure, run that flow yourself) and `WARN unmapped`, writes
  `evidence/<stamp>-changed-<hex>/pick.{json,txt}`, then runs the picks with the other knobs as `all`
  would, and repeats the skips and WARNs after the last run. Docs (`*.md`), `web/`, tests
  (`*.test.*`, `service/tests/`, `test_*.py`) and files outside those roots (`requirements.txt`) are
  ignored. No map: exit 2.
- Staleness: the pick is conservative against an old sha (every change since it counts, committed or
  not), but code added after it is in no entry: a new function or override picks every scenario
  listing its file (module level); a new Python file absent at a map sha picks every scenario. A changed dependency edge on main
  after the map sha can still be missed; nightly map freshness bounds this gap. Refresh with
  `slop/run all --map` (UI on) when `--list` shows shas far behind or many unmapped.
- Not mapped: the Electron app `actors/notif_click` drives (its pages are in no `ui-pages.json`;
  `desktop/**` edits pick its scenarios), app code reached only through `lib/app_ts.py` node scripts
  (`*.mjs` edits pick them; their app imports do not), and subprocesses the relay runs (only the relay
  process itself is under coverage). Harness modules `slop/run` imports before coverage starts
  (`lib/cli.py`, `lib/covmap.py`, `lib/selection.py`, ...) have no module-level coverage: listed by the
  sys.modules pass, but their functions are `not executed` unless a scenario calls them. A fault's
  own code runs only under `--break` (a no-fault relay no longer loads `lib/faults.py`), so a
  `*_faults.py` edit is `NOT VERIFIED`: run that flow's `--break`. `--list` shows each scenario's mapped
  seconds and sha (or `unmapped`).

**Nightly.** `slop/run nightly [--dry] [--phases=volume,map,all] [--smoke] [--detach]`
(`lib/nightly.py`, tables in `lib/test_nightly.py`) is the daily sweep, notifications
and Electron included, phases in the order `volume`, `map`, `all` (`PHASES`; map before all so the 8 h wall cuts `all` rows, which carry over, not the map refresh, which nothing else does; the 8 h wall and its last-start cutoff still bind every phase, so a night whose `volume` runs long can reach `map` with no start left; summary.json and `--phases` follow it): `volume` (3 of the scenarios declaring a volume gate at `--scale=medium --users=120 --no-ui`, a dated rotation over the sorted list so each runs every ceil(n/3) nights, plus the volume rows not OK of the newest finished non-smoke nightly that ran `volume` (a volume-only run included), at the same knobs: owner 2026-11-12 cut volume ~95% after 54 exclusive medium runs could not finish in a night; `VOLUME_PER_NIGHT`), `all` (small, UI on; run order: the `overdue` scenarios and those the 8 h wall cut in that night's `all` (`not run` / `stopped`) first, oldest last attempt first (no started `all` run in the newest 40 finished nightlies that ran `all` (`PREV_LOOKBACK`) counts as never and goes first, then by nightlies since the last started run, INFRA and self-SKIP included; tie: scenario order; known limit: fewer than 3 launches a night for 40+ nights lets attempts age out of the lookback and the front group falls back to scenario order), so the front group rotates and neither a loaded night's wall nor a scenario that keeps going INFRA holds the same slots every night; then the rest in scenario order, fallback nights too; relevant only, owner 2026-11-21 after a night under load 25-30 hit the 8 h wall with its map phase unrun: the union of `changed` = what `--changed` would pick since the previous nightly's sha (newest earlier finished (`done`) non-smoke `*-nightly-*` folder that ran `all` and wrote summary.json; same `covmap.pick_changed`, `own` and `flow` tiers only (`NIGHTLY_TIERS`), no budget: a `shared`/`layout` pick, e.g. a module-level import every scenario loads, would make each night a full sweep, so those scenarios are left out and counted as such), `carry-over` = that night's `all` rows not OK (FAIL, FLAKY, INFRA, SKIP incl. 8 h cuts), `unmapped` (no map entry, or an entry without a sha, e.g. hand-placed placeholders: it runs every night until a `--map` run gives it coverage; smoke's map set and the map digest's `unmapped left` use the same rule), `overdue` = no `all` result (OK, FLAKY, FAIL or RED (coverage); SKIP and INFRA are not results) in the newest 6 finished non-smoke nightlies that ran `all` (`ALL_CADENCE` 7 - 1; fewer than 6 on disk: none), so every scenario has a result in any 7 consecutive finished nightlies while each night has room for its whole front group and its run there does not go INFRA (a scenario whose app-deps preflight failed was not attempted; a night without room rotates the front group, so the bound stretches by the nights it waits; a scenario that never leaves INFRA never has one), and the `canary` set `SMOKE["all"]` (os-ping-push + inbox-unread-fan-burst, which drives the Electron notification click); no map, no previous nightly, a failed pick (a git error in the pick, map sha not in the repo, `--since` not a commit; a git error the map-age read then hits too crashes the night to INFRA) or a changed file the map cannot judge (absent at its sha) = every scenario, the reason in plan.txt, the `unmapped` and `overdue` labels kept; a SIGTERM during the pick is no failed pick: it stops the night as anywhere else (exit 3 in `done`, summary.md `NIGHTLY INFRA <stamp>: stopped ...`), no fallback plan), `map` (`--map` for at most 10 (`MAP_PER_NIGHT`) of the unmapped scenarios and the
entries whose sha is > 200 commits behind HEAD or not an ancestor of HEAD: the ones the last 40 finished nightlies with a map phase (`PREV_LOOKBACK`) did not `--map` first (attempts come from `map_result.json` `tried`, including an interrupted map phase, or legacy summary rows), then the oldest try (a failing entry does not starve the rest; the phase restores slop/map.json, so an entry stays due until `--apply-map`); within each: unmapped, then no / unknown / divergent sha, then most behind; no Sunday full refresh; budget `MAP_BUDGET_S` = 3600 s of map-phase wall time, gate waits included: once spent no map run starts, the rest are `SKIP` `not run: map budget` and keep their queue place (not a try), the budget never stops a started run (the 8 h wall still can), so the phase overruns by at most one run; cost: on a loaded night up to 3600 s plus that one run moves from `all` to wall-cut carry). A night with nothing to run exits 3 (`NIGHTLY SKIPPED ... of 0 (no work ...)`), as an all-SKIP night. plan.txt lists each `all` scenario with its source(s) and how many were left out as unaffected; summary.md the same per source. Both end the `all` line with the cadence: `map night every 3 nights; every scenario within 7 finished non-map nightlies while each night has room for its front group (window since <date>)`, and the date that of the oldest of the 6 earlier nightlies, so nights lost to a crash or a missed start show as a window longer than a week. Heavy rotation (`HEAVY_N` 10, `HEAVY_PER_NIGHT` 3, `HEAVY_MIN_S` 300 s, `HEAVY_K` 7): the heavy set is the at most 10 non-canary scenarios whose median net seconds per attempt (seconds minus gate wait, halved when a re-run ran; INFRA and `not run` / `stopped` rows not counted) over their newest 7 such `all` rows in the newest 40 finished non-smoke nightlies that ran `all` (`PREV_LOOKBACK`) is >= 300 s, re-picked each night from those summaries (no list to edit; no history = no heavy set, the plan as before); only `HEAVY_PER_NIGHT` of them run a night, a rotation over the sorted set as `volume` but counted in normal (non-map) nights (day - day // 3 when both `map` and `all` are enabled, otherwise the day ordinal), so the cadence is a run at least every <= ceil(n/3) normal nights (4 for 10) unless the wall cuts it (a cut run is carried to the front next night) or the app deps preflight fails (the night launches nothing); each run records a row, its verdict possibly SKIP or INFRA, so the cadence promises runs, not a fresh non-SKIP result. A heavy scenario runs anyway when its newest row in the lookback is not OK (`carry-over (heavy, <verdict>)`), its pick is `changed` (own/flow), it is `unmapped`, or it has no result in the newest cadence - 1 finished nightlies (`overdue (heavy: ...)`, run first, as are wall-cut heavies); the rest rest. Rotation applies in relevance selection. On every fallback all heavy scenarios run and the line says `heavy rotation: off (no pick: <reason>)`. plan.txt (under the `all` header) and summary.md (right after `all plan:`) carry the same `heavy rotation:` line: the rule, tonight's names by source, then `resting:` each `<name> OK, N nightlies ago (<folder>)` (a resting heavy is always last OK; summary.json `all_plan.heavy`), and the `all` line ends `; heavy rotation: R resting, A added`. Resting heavies are listed apart, never rows: the headline's `of n` counts run rows only, and they enter no exit code, re-run or newly red / green. Each scenario is its own
`slop/run <name> <knobs>`, its verdict that run's exit code (0 OK, 1 FAIL, 3 INFRA, 2 refused = INFRA
with its printed reason, 1 without invariants.json = INFRA; invariants.json only names the failed checks); a FAIL in `all` or `volume`
re-runs once (green = `FLAKY`, INFRA stays INFRA); a `--map` run red only on budgets is `RED (coverage)` (counted as ok).
8 h limit (owner 2026-11-16, `WALL_S`): nothing (no re-run either) starts in the last 30 min, and at 8 h the running scenario is stopped; those rows are `SKIP` with a `not run` / `stopped` / `no re-run` note, summary.json and map.json are still written (the night's map entries apply), and the next night runs what was left. A wall-cut `all` scenario makes the nightly incomplete (exit 3).

**Map night** (`MAP_NIGHT_EVERY` 3, owner 2026-12-01: 10 a night fell 3,600 commits behind, every
night fell back to all): a non-smoke night whose `--phases` include both `map` and `all` (an
explicit `--phases=map` stays capped and budgeted) and whose day ordinal % 3 == 0 maps every
scenario, the due ones (unmapped + stale, in the order above) first, then the fresh rest in the same
order, no `MAP_BUDGET_S` (the 8 h wall and last-start cutoff still bind). A wall-cut unmapped / stale
entry stays due for the nightly 10 and makes the night incomplete (exit 3 if otherwise green).
Wall-cut fresh entries wait for the next map night. A map night with no uncut map run is also
incomplete, even if nothing was due. A map night skips `all`: the map runs are that
night's sweep (OK / FAIL / RED (coverage) set its exit), summary.json `phase_names` omits `all`, so
the night is no `all` history (previous nightly, overdue window, heavy set) and the next normal
night compares with the last normal one; `volume` runs as usual; plan.txt and summary.md say
`map night (every 3 nights): ...`; `--apply-map` unchanged.

The machine gate owns admission: the nightly parent never holds it (`slop/run` starts it as `venv/bin/python
-m slop.lib.nightly`, untouched by the venv hook; an inherited `SLOP_GATE*` is dropped with `slop: nightly:
ignoring inherited SLOP_GATED`); each child `slop/run` takes its own gate slot (queues when none is free), env without `SLOP_GATE*`, with
`SLOP_LOCK_WAIT_S=7200` and `SLOP_NIGHTLY=1`: the gate's reserved nightly slot (`slots/<SLOP_MAX_RUNS>.lock`: `slots/6.lock`, the 7th slot, with the default 6; only nightly
children take it, an honour-system flag: nothing stops a hand-set `SLOP_NIGHTLY=1`, so never set it outside
lib/nightly.py; admission-only, not Run identity; a nightly small run passes beside another session's exclusive run and vice versa (not once that run raises its socket limit: "The machine gate", Exclusive), a nightly volume run stays exclusive;
owner 2026-11-11 after that night lost 5h27m to the gate); a child's gate exit 75 = INFRA with the gate's `INFRA: <reason>`. plan.txt
records `python3 ~/.slop/gate.py status` at the start, summary.md the children's total gate wait and one `run phases
(T of N attempts timed):` line: the four Run phases summed over every timed attempt (a FAIL's re-run included),
seeding's share of their measured run seconds (the seed-cache trigger is 15 %), then the untimed attempts (no run
phases: died before a folder, gate exit 75, load error) with their wall seconds, and the gate wait, both kept out of
the share. First
`app/node_modules` must be this worktree's own install: a missing dir or a
`pnpm-lock.yaml` sha256 other than `app/node_modules/.slop-lock-sha` runs `gate.py run -- pnpm install
--frozen-lockfile` (in a slot, same env; output in run.log, cap 7200 s slot wait + 1200 s install; failure, timeout or gate exit 75:
the night INFRA). Then one throwaway `caddy:2-alpine` start warms Docker Desktop (never fatal; `docker warm-up:` in run.log; the edge itself retries a timed-out `docker run` once at 120 s). The driver itself runs at nice 10 and spawns nothing heavy outside a gated child. While a child (a scenario or the pnpm preflight) prints a gate admission wait (`gate: waiting Ns for admission`; slot, exclusive-drain and stagger waits do not count), run.log gets one `slop: nightly cpu <HH:MMZ> <phase> <scenario>: 1-min load L on N cores, Ws in admission (<gate reason>); top CPU: <executable> <summed %CPU> ×<processes> · ...; biggest: <%CPU> <checkout from cwd, ? if unreadable> <executable> · ...` line (executable basenames only, never argv), at most once per 300 s (`CPU_EVERY_S`), from one `ps -Ao pcpu=,pid=,comm=` and one `lsof` cwd lookup in a daemon thread under a 10 s deadline (`lib/cpu_top.py`); an lsof that cannot read every cwd (root processes) appends `; cwd lookup: lsof exit N: ...`, a failing probe logs `...: cpu snapshot failed: <error>` and never changes a verdict. Every snapshot also lands in summary.json `cpu_waits` (a list; an older summary without the key reads as `[]`), and summary.md gets one `CPU while the gate waited (<n> snapshots, <first>–<last>): checkouts <checkout> in <a>/<n> · ...; executables <executable> in <b>/<n> (mean <%CPU>) · ...` line after the `gate wait:` line: top 3 of each, counted by the snapshots whose biggest list names it (`?` and `/` checkouts left out). A night without admission waits has neither a cpu line nor the summary line. Runs under `caffeinate -i`. `--smoke` = os-ping-push +
inbox-unread-fan-burst, notifications-feed-volume, the unmapped. `--dry` prints the plan only.
`--detach` prints the folder and returns. Evidence: `evidence/<stamp>-nightly-<hex>/`: `plan.txt`,
`run.log`, `status.json` (pid, phase, scenario, done/total; heartbeat: while a child runs, gate waits included, only `updated` is re-stamped every 600 s (`HEARTBEAT_S`), so the runner's 60-min no-progress rule never kills a healthy sweep; no child alive, or one past its deadline or the 8 h wall, and nothing beats; a failed beat logs `slop: nightly heartbeat write failed: <error>` once per child and beating goes on), `summary.json`, `summary.md`, `map.json`
(the map phase's result; the worktree's `slop/map.json` is restored), `map_result.json` (`{"mapped": [...], "tried": [...]}`,
written when the map phase ends: `mapped` the same list as summary.json `map.mapped`, `tried` the map runs started), `done` (the exit code, written
last, also after SIGTERM or a crash; a night stopped or crashed before its summary writes a one-line INFRA summary.md plus the plan's `heavy rotation:` line when planning got that far). No `done` and `LC_ALL=C ps -o lstart= -p <pid>` not printing status.json's
`pid_lstart` (the pid died, e.g. the Mac rebooted mid-run, or was reused since) = INFRA. Nightly-live rule: the newest `*-nightly-*` folder by name has no `done` and that `ps` prints its status.json `pid_lstart`; the ops holds outside the repo (`~/.aso-suite/turn.sh`, the ASO hourly launch check) read this rule and hold heavy work while it is live and the 1-min load is >= `SLOP_MAX_LOAD` (12). Read `summary.md`:
line 1 `NIGHTLY OK|RED|INFRA|INCOMPLETE|SKIPPED <stamp>: ok/flaky/fail/infra/skip of n`, walls and load, per phase the
non-OK rows (all rows when <= 10) with run folder (a re-run's too), failed checks or INFRA reason, then
changes vs the previous finished (`done`) nightly of the same phases and smoke (an `all` or `volume` scenario not in it, an `all` one also when
there only as a row the wall never let finish (`not run` / `stopped`), compares with the newest older such nightly it ran in, up to `PREV_LOOKBACK`; INFRA rows, app-deps ones included, and every `volume` / `map` row stay the base; a p95 value that is not a finite number is not compared; newly red / green, p95_vs_last_green keys
moved > 20%) and the map status. Exit 0 OK or only FLAKY, 1 a stable FAIL, 3 INFRA, INCOMPLETE, or every row SKIP (`SKIPPED`: nothing ran). A wall-cut `all` row
can make a night INCOMPLETE if its plan reason is carry-over, changed, unmapped, or overdue. A stable FAIL
keeps its RED verdict and exit 1 over INCOMPLETE.
`slop/run nightly --apply-map=<nightly folder>` merges that folder's refreshed entries (its
summary.json `map.mapped`; without a summary.json, e.g. a night stopped during `all`, its `map_result.json`) into `slop/map.json`, the others untouched: run it on a fresh branch from
origin/main to ship the map PR. The schedule lives in the T3 app scheduler (02:00 local daily, a fresh
thread per run) in the detached worktree `~/oi-slop-nightly` (never the main checkout):
update it to origin/main, `slop/run nightly --detach`, poll for `done`, report `summary.md`.

## Layout

| Path | Role |
|---|---|
| `run` | The single entrypoint (bash, then `lib/cli.py`). |
| `lib/clone_modules.py` | Copies `app/node_modules` into a linked worktree before the venv exists; the copy lock and temporary directory live under ignored `app/.next/`. |
| `lib/stack.py` | A throwaway stack for each scenario: the relay on a temp SQLite DB, plus `next dev` if the scenario has UI. Uses free loopback ports and restores `app/tsconfig.json` and `next-env.d.ts` on exit where a file still holds what slop last saw there (`next`'s boot rewrite; a user's edit during the run is kept, one WARN line; a file that did not exist before the run is deleted, not restored; a run without `next dev` touches neither). Points `TYPESAFE_BASE_URL` at the relay's loopback fake (a flow's relay part serves it, and points the DeepSeek provider at its own); `SLOP_LIVE=1` instead passes the caller's `TYPESAFE_API_KEY` / `DEEPSEEK_API_KEY` (the DeepSeek one also as `HELP_ASSISTANT_DEEPSEEK_KEY`, the help bot's company-key fallback) and allows only `api.typesafe.ai` and `api.deepseek.com` off-host. `shards=N` (a fleet): N relays, each with its own temp dir (`sNN/`: DB, sessions, off-host log), port, process group and SESSION_SECRET, logs `relay-sNN.log`; `next dev` only on the scenario's `APPS` shard indexes (`next-sNN.log`), or on its `UI_APPS` when the run has UI. `boxes={name: (shard indexes)}` (a scenario's `BOXES`, with `SHARDS_PER_BOX`) lays the shards out as the boxes do: `<box>/shards/sNN/` with `data/chatterly.db`, `service/` (sessions, secrets, off-host log) and a `.env` with the session secrets, as `oi-backup` reads them. `kill_group(pid)` SIGKILLs any process group it started; `stop_relay(i, grace_s)` stops relay `i` as `docker stop` does (SIGTERM to its group, SIGKILL past the grace) and returns when it exited and how long it took. A scenario's `RELAY_ENV` dict is added to every relay's env (lib/cli.py; `{PORT_ENV}` in a value becomes that sidecar's port). `py_cmd(script)`, `relay_cmd()`, `relay_env_of(i)`, `spawn(cmd, env, log)` and `wait_ready(...)` start another relay (another box's) the stack still reaps and collects off-host logs from. `SLOP_PY` picks the relay's Python. `app_mode="prod"` (a scenario's `APP_MODE`, one shard) serves the app as production does instead: `next build --webpack` into `app/.next/slop-prod` against this run's relay (the rewrites bake `RELAY_URL` in; ~15 s, `next-build.log`), then `next start`; the build's edits to `tsconfig.json` / `next-env.d.ts` are slop's rewrite (noted while it builds, as a boot's) and put back at exit by the same rule. A stack with `next dev` takes an exclusive per-checkout lock (`app/.next/slop.lock`, flock): a second one refuses with INFRA and names the holder, since both would share `app/.next/slop*` and rewrite `app/tsconfig.json` (two `slop/run`s from one checkout can each hold a `~/.slop/gate.py` slot and meet it). A run killed past its teardown is put right by the next Stack (`lib/recovery.py`): each run records its process groups as (pid, start time) in `slop/evidence/.stack-*.json` (its own teardown keeps the record of a group a member of which survived SIGKILL; a failed start tears down what it started), and a group whose owner is gone is killed while it is still the run's: its leader keeps that start time, or the leader is gone, no process holds its pid and members are left (members that outlive their leader are reaped too); the record stays until every group is empty; the `next` lock holder keeps the app files' originals in `app/.next/slop.state.json`, which the next holder restores only where a file still holds what slop last saw (else WARN, kept); no `ps` and no `/proc`: WARN once, nothing recorded. Its child processes, including litestream and Browserbase, inherit the harness nice 10. A scenario may declare `SIDECARS = {"name": ("slop/lib/launcher.py", "PORT_ENV", "/health")}`; Stack allocates its port, starts it under the same `py_cmd` coverage wrapper, checks health, records a separate log and resource file, then stops it with the stack; `stop_sidecar(name, grace_s)` / `start_sidecar(name)` stop it as `docker stop` does and start it again on the same port and env (log appended). |
| `lib/gate.py`, `lib/pw-node` | The machine gate ("The machine gate"): `slop/run` takes one slot and admission per invocation; nested `machine_gate(wait, evidence, max_threads_proc, max_sockets_run, exclusive)` in `lib/cli.py` passes the evidence folder, the scenario's declared limits and the CLI's own exclusivity decision (`goes_alone`; a nested exclusive gate under a non-exclusive holder is INFRA) to the gate; `exclusive(argv)` marks medium/120 and larger runs exclusive for `slop/run`, parsing `--scale`/`--users` with the CLI's own spec (`add_load_args`; a parse error refuses: usage error, exit 2) (missing gate is INFRA; `SLOP_GATE=off` runs ungated); `pw-node`, Playwright's driver node at nice 10. |
| `lib/relay.py` | Runs `scripts/demo-shots/relay_guarded.py` (network guards, redirected secrets and sessions, `CHATTERLY_TEST_MODE`), starts the production persist worker, adds loopback-only `/__slop/*` hooks (below) and answers OnlyFans' side of `OFClient.send_message` (and `get_messages` from `of-truth.jsonl`; OF Statistics' `earnings_chart` / `my_profile_stats` / `subscribers_chart` from `of-statistics.json`, each read 0.3 s, counted as `of_earnings_reads`; `me()` from `of-me.json`). `POST /__slop/of-stats-tick` runs one `of_stats_daily` pass now. A flow's relay part, `lib/<flow>_relay.py` when present, adds to the offline OnlyFans (its `OF` class joins `_OfflineOF`'s bases) and wires its own hooks (`wire(app, loopback, relay)`, at the end of `_wire`). `SLOP_SUPERVISOR=1` starts the real automation supervisor (`CHATTERLY_TEST_MODE` skips it otherwise). Passes `UVICORN_TIMEOUT_GRACEFUL_SHUTDOWN` (5, as the Dockerfile) to uvicorn. Applies `SLOP_FAULT`. `relay_guarded.py` points the proxy registry (`proxies.REGISTRY_PATH`) at the temp dir's `proxies.json`, so a proxy added through `/admin/proxies` never touches the checkout's; `POST /__slop/proxy-pool {text}` runs the startup's own `proxies.sync_pool` (the fake proxies' ports exist only once the relay is up) and evicts the pooled clients; under `OF_WIRE` it points `proxy_probe.TRACE_URL` (the proxy probe's Cloudflare trace) at `lib/of_wire.py`'s `/cdn-cgi/trace`. |
| `lib/automation_relay.py` | The automation lane's relay part (loaded before every flow's part that builds on it): its offline OnlyFans client (`ax._make_client` without `OF_API_ORIGIN`: `me()`, sends, and with `of-mass.json` OF's mass messages, empty roster pages and in-process user lists) and a loopback DeepSeek fake (send_followup's nudge; a flow adds its prompts through `ANSWERS`, its client methods through `WALKER_MIXINS`; module docstring). |
| `lib/typesafe_relay.py` | TypeSafe's System One wire (`/__slop/fake/typesafe/v1/systemone`, where lib/stack.py points `TYPESAFE_BASE_URL`): loopback, 401 without a Bearer key, then each flow's handler (`HANDLERS` claim by body, then one `FALLBACK`); unclaimed = 500 (module docstring). |
| `lib/of_wire.py` | OnlyFans' API at its wire, on loopback (`FakeOF`, a `BoundedHTTPServer` in the harness process with bounded worker threads): what the relay's REAL `OFClient` (curl_cffi, signed headers) reaches when a scenario sets `OF_WIRE = True`. `lib/cli.py` starts it and points the relay's `OF_API_ORIGIN` (the product's loopback-only seam, ADR 0024) at it. Answers the hash CDN, the signing chunk (`/static/prod/f/<rev>/2313.js`, `lib/browserbase.py`'s synthetic one, so a paste-curl `POST /admin/session/bootstrap` derives its rules), `GET /api2/v2/users/me` (with the WS ticket, `wsUrl` + `wsAuthToken`), `GET /api2/v2/chats` (empty, or a scenario's `chats[uid]`, paged by `offset` / `limit`), `GET /api2/v2/chats/{fan}/messages` (a scenario's `messages[uid][fan]`, newest first, paged by `limit` / `id` = older than, `hasMore`; a Creator with no `messages[uid]`: one text from the Fan, id 8_000_000 + fan % 1e6), `GET /api2/v2/vault/media` (a scenario's `vault_media[uid]`, paged by `offset` / `limit`, default 24), `GET /api2/v2/users/notifications/count` (all zero), the Dashboard's per-Creator reads `GET /api2/v2/subscriptions/count/all`, `subscriptions/subscribers/chart`, `payouts/referrals/chart` and `users/notifications` (empty or zero; subscriber counts from the Creator id), `GET /api2/v2/vault/lists` (a scenario's `vault_lists[uid]`, in the last sorted custom order), `POST /api2/v2/vault/lists/sort` (recorded, `customOrder` kept), `GET /api2/v2/campaigns` (`campaigns[creator]` as a scenario set it, paged by `offset` / `limit`, deleted ones only with `with_deleted`), `POST /api2/v2/chats/{fan}/messages` (kept per Creator, in order), `POST /api2/v2/messages/queue` and `POST /api2/v2/posts` (wire bodies kept per Creator, in order: `queue`, `posts`), the mass feed `GET /api2/v2/users/me/stats/messages/group` (a Creator's queued sends newest first, paged by `limit`, each `sentCount` its body's reach over `list_users` when queued, `sent_counts`), the empty fans / following rosters `GET /api2/v2/subscriptions/subscribers` and `subscriptions/subscribes`, `GET /api2/v2/vault/media/{id}` (`vault[creator][id]` as a scenario set it, else OF's 404 "Media Not Found"), OF's custom fan lists (`GET`/`POST /api2/v2/lists`, `GET /api2/v2/lists/{id}` (metadata, `usersCount` its members now), `GET /api2/v2/lists/{id}/users`, `POST`/`DELETE .../users/{user}`: per Creator `lists`, members in `list_users`; a mass send's Auto_Exclude sync), and Cloudflare's `GET /cdn-cgi/trace` (the proxy probe's, through the fake proxy to loopback, never 1.1.1.1); any other path is a counted 404 (`unmodelled`). The module docstring is the route table. Serves OF's chat WebSocket too (`websockets`, its own thread and loop): `{"act":"connect"}` is answered `{"connected":true,"v":"5.4.0"}` as OF does, then nothing is pushed; `ws_connects` records each connect, `drop_ws(ids)` ends those Creators' sockets (the pump reconnects through `/users/me`); `push_ws(id, frame)` pushes a frame (a fan's DM) on that Creator's open sockets. `set_otp(ids)` makes those Creators' every `/api2/` call answer 400 with OF's code-101 `otpState` body; `consent[id] = "NC"|"AL"` makes that Creator's media sends answer 400 "Consent not accepted" and its `/users/me` carry `needConsent` (`consent_signed`: approved, sends pass); `fail` (a set of (Creator, route label)) answers that Creator's calls on that route 500 while armed (OF failing one model of a fan-out). `throttle` (a dict (Creator, route label) -> n) answers that Creator's next n calls on that route 429 with OF's "Too many requests" body (a pacer's 429 retry). `rate_window` (a dict (Creator, route label) -> (n, seconds)) answers that body to a call past n inside any rolling window. `status` (a dict (Creator, route label) -> (401 or 429, Retry-After seconds or None[, body])) answers that Creator's every call on that route with that status while armed: a plain 401 the dead-session classifier does not recognise, or a 429 with no "allow N seconds" text (or `body`, e.g. `TOO_MANY_BODY`, OF's own "Please allow 1 seconds") and the `Retry-After` header when given (the purchases Backoff ladder). Every `/api2/` call waits `latency_s`, plus `extra_s[creator]` for that Creator (a slow proxy, e.g. retries on CONNECT 403), plus `route_s[route]` for that route (a slow read beside fast ones; `route_jitter` j: x uniform(1-j, 1+j) per call, seeded), plus, for the next N calls of a (Creator, route), the seconds queued in `hold[(creator, route)]`. Records every call (`calls`: arrival `t0`, answer `t`, Creator, route, path, query string, status); an `extra_routes` handler answers through the handler's `_record(uid, route, status, body, ctype, headers=())` (extra response headers, e.g. Retry-After) so its calls are recorded the same way. Its media upload is `lib/of_wire_upload.py` (`FakeOF.upload`; `README.upload.md`). |
| `lib/of_call_stats.py` | The OF call counter's file (`of_call_stats.json` beside the DB) read one way: `read(path)`, `counts(raw, caller=)` (one Caller kind's rows), `await settled(fake, path, wire=)` (file and wire read with no OF call between; needs RELAY_ENV `OF_CALL_STATS_FLUSH_S=1`). Used by of-call-counter and slow-connections. |
| `lib/proxy_wire.py` | A Creator's proxy at its wire, on loopback (`ProxyWire`, a SOCKS5 server, a thread per connection): bound through the product's own `POST /admin/proxies` + `/admin/proxies/assign`, it tunnels the relay's REAL `OFClient` to `lib/of_wire.py`. `kill()` ends the open tunnels and answers each later CONNECT, after `refuse_s` (0.33 s, measured from prod's `proxy_error_retry` gaps), with SOCKS5 reply 0x02, which curl_cffi raises as `ProxyError` like prod's CONNECT 403, so the product's retry, proxy_health and 502 run unchanged. `revive()` lets CONNECTs through again. Records every CONNECT (`connects`: t, alive, dest; the probe's trace CONNECTs too, which the relay logs as `proxy_probe`). A pool of them is synced through `POST /__slop/proxy-pool` (`lib/relay.py`). Declared: SOCKS5, not HTTP CONNECT (curl tunnels only an https target through an HTTP proxy, and the fake OF is http). |
| `lib/wan.py` | A phone's way to the app, all on loopback: `WanEdge(stack, rtt_ms)` puts nghttpx (TLS, HTTP/2, as Traefik) in front of the stack's app and a `DelayProxy` (each byte held half the RTT each way, order kept; a new connection one RTT before its first byte) in front of that, so a fresh connection pays connect + TLS 1.3 + request = 3 RTTs, as a live deployment measured. `edge.url` is `https://localhost:<port>`; launch Chromium with `edge.chrome_args` (the per-run self-signed cert's SPKI pinned), not `ignore_https_errors`: Chromium caches nothing from an origin with a certificate error. Bandwidth and CPU are Chromium's throttling (CDP); no loss, no TCP slow start. Edge access log `edge-access.log`. |
| `lib/net.py`, `lib/netloss.py`, `lib/net_faults.py` | Named phone networks (`PROFILES`: si 25 ms; jp 250 ms; jp-mobile 250 ms, 1.6 / 0.75 Mbit/s; jp-bad 400 ms, 1 / 1 Mbit/s) and `emulate(cdp, profile)` (CDP `Network.emulateNetworkConditions`: latency per request, no handshake RTTs or slow start, unlike `lib/wan.py`'s DelayProxy); `Meter(cdp)` (every request a page sends: `mark()`, `window()`, `await settled(page, key)` = key shown + the network `idle_ms` quiet, the /events stream and the perf-log beacon (`/admin/perflog/`, a 10 s timer) aside). `--net=<profile>` (`ctx.net`, recorded in the params so `--baseline` must match) throttles every page `actors/ui.py` opens and blocks its service workers; unset, nothing changes. Caveat: `actors/ui.py`'s `route("**/*")` turns Chromium's HTTP cache off, so a throttled page there refetches every chunk and image a real phone would have cached (slow-connections drives raw Playwright behind `lib/wan.py`'s edge for that reason). `dashboard-load` is exempt: it keeps its own `NETS` over `lib/wan.py`. CDP's `packetLoss` is WebRTC only; loss is the wire profiles' (`jp-lossy`, `jp-lossy-bad`: dummynet, "Wire mode: packet loss" below; slow-connections only, excluded from `DEFAULT_PROFILES`; their budgets are in slow-connections). CDP's throttle is the page's: a service worker's own fetches and events on an open stream ride unthrottled. `net_faults.py`: slow-connections' `net-si-budget-forced` and `net-lossy-si-budget-forced` faults and their budget check names. |
| `lib/browserbase.py` | The outside world of a served Browserbase login, on loopback: `World(tmp, accounts={email: uid}, otp=, password=, chromium=, autosubmit={email})` runs Browserbase's API (`POST /v1/sessions` launches a fresh local Chromium and answers its CDP URL as `connectUrl`; `/debug` answers a live-view stand-in page that shows that Chromium's tab; release stops it) and OnlyFans' site over a self-signed TLS server (login form, "Signing in…" for `SIGNIN_MS`, 2FA prompt with a decoy first form, "Verifying…" with no field for `VERIFY_MS` after a code, `/my/chats/` with a signed request and a stand-in of OF's signing module, `/api2/v2/users/me`). Every page carries a hidden reCAPTCHA frame (served from the fake site). An `autosubmit` account's 2FA field sends its form itself on the last digit. Chromium maps `onlyfans.com` to the fake site and every other host to NOTFOUND. Records `calls`, `logins`, `otp_tries`, `otp_sends` (code and how it was sent: `click`, `enter` or `auto`), `decoys`, `captcha_frames`, `sessions`. `paste_curl(uid, rev)` is the curl the owner copies from DevTools for a Creator (the body of `POST /admin/session/bootstrap`). |
| `lib/app_ts.py` | The app's own TypeScript in node, for a check that rests on client logic (`app/lib/`, `app/hooks/`), also in a `--no-ui` run: `await run(ctx, script, payload)` starts `node lib/app_ts.mjs`, which loads the app's modules through vite's SSR loader (vitest's vite, the app's `@/` alias, no config) and calls `script`'s `run(load, input)` with the JSON `payload`; it returns the script's JSON output. The run's client fault rewrites the modules as they load (above). About 0.5 s per call; its vite cache goes to the run's temp dir. |
| `lib/faults.py` | Break-it-once faults: each patches a real product function inside the throwaway relay (or, `browser=`, the app's served JS in the browser actor) and lists the check names it `targets`. A flow's own faults live in `lib/<flow>_faults.py` (`register(Fault)` returns them by name) and join `FAULTS` when the module is present; a name defined twice stops the run. A fault with `browser_js=` (JS) is instead an init script in every page `actors/ui` opens, for a bug in the app's browser code; with `desktop=` (JS), code the Electron wrapper of `actors/notif_click` runs before `desktop/main.js`, for a bug in the desktop app. |
| `lib/navs.py`, `lib/<flow>_nav.py`, `lib/clicks_first_<leg>_leg.py` | A flow kept in files of its own adds to shared scenarios without touching them: `navs.extras(attr)` joins every `lib/<flow>_nav.py`'s `MY_AUTOMATIONS` / `SWEEP_ROUTES` / `TABS` (ai-chatter-nav's pages, dashboard-load's sweep routes, big-model-dm-flood's tabs; any other name is an error); clicks-first finds every `lib/clicks_first_<leg>_leg.py` by glob (its `LEGS`) and calls each leg's `setup`, `visit` and `check`. |
| `lib/procmon.py` | Relay CPU and RSS every 1 s, each interval tagged with `rec.stage`: the whole process from `ps` (its process group; passes 100% when executor threads run SQLite outside the GIL; read from `/proc` where `ps` is missing, e.g. inside the relay image calibrate.sh uses) and the event-loop thread alone from `GET /__slop/loop-cpu` (`time.thread_time()`; the one-core ceiling). `follow(pgid, relay_http)` switches it to a relay's new process (a shard that moved boxes). Writes `resources.json`, a per-stage table in `summary.txt` (process CPU mean / p95 / max %, 100% = one core; cores; loop CPU mean / p95; RSS max / end) and, when the scenario sets `CPU_BUDGET_PCT`, the budget check `relay process CPU mean <= N% of one core in every stage`. Pool columns: `spills` (the pool's own counter) and the pool-wait p95 / max (time inside the pool's checkout, a histogram from `lib/relay.py` with half-open buckets: bucket 100 is [75,100) ms, and the p95 is that exclusive upper bound); with `POOL_GATE = {"spills": 0, "wait_p95_ms": 100}` the scenario gets the decision-5 pool gate check. Every gate site calls one predicate, `pool_bent(spills, wait_p95_ms, gate)`: bent on a spill or a p95 bucket over 100 (bucket 100 holds "< 100 ms"; no checkout timed passes). Per stage it also counts the `/__slop/loop-cpu` polls: `polls` (attempted), `polls_lost` (raised or non-200: the relay may have reset its histogram, so those waits are gone) and `pool_missing` (answered without the wait histogram or the spill counter); a scenario treats any lost or missing poll as no pool data (chatter-crowd: `nodata`, INFRA). Each `resources.json` interval also carries its span, `t_pre` / `t_post` (epoch s) and `mono_pre` / `mono_post` (monotonic s), taken just before the first sample's reads and just after the last's, and the loop thread's run-queue numbers from the relay's `sched`: `q_run_delay_ms` (time runnable but waiting for a CPU) and `q_slices` (timeslices), schedstat deltas, `null` off Linux, context only (never gated). A fleet run has one monitor per shard (`resources-sNN.json`, one table, the CPU budget over every shard). With `--profile`, tells the relay's sampler the stage and saves `profile-<stage>.txt` (loop thread and other threads: top self functions or SQL statements, self lines, cumulative), `profile-<stage>-{loop,threads}.collapsed` (flamegraph input) and `profile.json`; `summary.txt` gets the top 10 of the peak-CPU stage. |
| `lib/client.py` | Timed HTTP client. Every actor call is recorded (route, status, latency), so the stock invariants need no extra code. Set `ctx.rec.stage` to also keep calls per load stage (`ctx.rec.summary(stage)`); `ctx.rec.timeline` keeps every call with its end time. Idle keep-alive connections are reused only under 2 s (`KEEPALIVE_EXPIRY_S`): httpx's 5 s default equals uvicorn's and gets requests reset after a relay stall. |
| `lib/selection.py`, `lib/covmap.py`, `map.json` | `--changed` / `--map` (above): the pure pick, the git / coverage / import-graph I/O, the map (committed). |
| `lib/nightly.py` | `slop/run nightly` (above): plan, preflight, phases as `slop/run` subprocesses, the digest. |
| `lib/report.py` | Invariants, metrics and the evidence writer. `ctx.check(..., budget=True)` labels a latency budget (a miss is still FAIL); `ctx.check(name, None)` or `ctx.skip(name, reason)` records SKIP (no samples, `--no-ui`), shown and never a pass. `ctx.note(...)` adds lines (e.g. a per-stage table) to `summary.txt`. |
| `lib/hold.py` | A page's save held at the browser's wire: `async with held(page, match, method) as h` records each `method` body (`h.bodies`), holds the first until `h.release` (`h.seen` once it arrived), always released on exit; `release_settled(page, h, refetch=, save=)` lets it through and waits for its response, the refetch GET and the Save button enabled again. `with recorded(page, method, path) as sent` records every such request unaltered (`url`, `body`, `status`: None until answered, `failed: <reason>` if it failed before an answer). |
| `lib/cli.py` | Discovers scenarios, handles the knobs, uses the invocation's machine gate (`lib/gate.py`; harness at nice 10), adds the stock invariants, and runs the break-it-once logic. A scenario that crashes or fails to load leaves `scenario-traceback.txt`; a stack failure, `--timeout` or stop signal leaves `stack-traceback.txt`. `OF_WIRE = True` starts `lib/of_wire.py` for the run (`ctx.of_wire`) and sets the relay's `OF_API_ORIGIN` to it. `EXPECTED_TRACEBACKS = ((marker, text), ...)`: a relay Traceback whose preceding log line holds `marker` and whose exception line holds `text` is the product logging an error the scenario provokes on purpose, not an unexpected one. |
| `lib/breakit.py`, `lib/identity.py` | `--break` ("Break-it-once"; re-exported by `lib/cli.py`) and the Run identity it reuses a `--baseline` at ("Fast local feedback"): `source_id`, `env_id`, `baseline_problem`, `raced`. |
| `seed/` | One seeder per entity: `agency` (real `POST /auth/register`, `n` Agencies), `creators` (optional owner per Creator), `fans` (one size, or a size per Creator), `threads`, `agency_notifications` (one unread owner row per Creator, as `notify` files them, without its SSE push), `chatters` (employees via the real `POST /admin/chatters/invite` + `POST /chatter/register`; `account_ids=` per username is the invite's Employee setup, the Creators that chatter may work), `earnings` (OF Statistics' daily net per Creator and category in `<tmp>/of-statistics.json`, plus the `transactions` rows the ledger caught: a trickle before the Creator was connected, most of it since, some sales today; `accounts.created_at` = the connection day), `of_sessions` (a captured session file per Creator, `session_wire.json` in the bootstrap's shape with `lib/browserbase.py`'s synthetic signing rules, and `latest.json` pointed at it, so the relay builds a REAL `OFClient`; only for an `OF_WIRE` run). Sizes come from `seed.SCALES`. A World's `stream` gives a fleet shard its own RNG streams and `user_prefix` its own usernames. |
| `seed/profiles/` | Named world shapes that only compose seeders: `agency_inbox`, `agency_pool` (`agency_inbox` with at least 7 Creators at every scale: more than the 4 run slots), `multi_agency_big_models` (5 Agencies, 20 Creators, 3 big), `one_agency` (one relay: one Agency with 50 Creators, 9 big, plus a neighbour Agency with 1 Creator and no chatters; `models`/`big`/`dpm`/`grants` knobs), `one_agency_split` (the same Agency over 2 relays, 15 + 15 by default). |
| `actors/` | Simulated people: `fan_dm` (fans DMing: `serial`, the pump's shape, one frame in flight per Creator, optional `rate`; `say`, given lines per fan, serial per Creator; `burst`, many in flight per Creator; or open-loop `Paced` DMs/minute with tips, PPV purchases and typing), `chatter` (head page, thread, mark read, reply; `Crowd`: employee mode, each chatter its own `POST /chatter/login` cookie, own `/events` stream and the request pattern of a real chatter tab (tab open, chat open, send, 60 s polls, perflog), human-paced, only its assigned Creators), `manager` (SSE listener with arrival times, each chat message's (account, fan) and every event's `__account_id`; `states=(types)` also keeps those `state` events as (type, fields, `__account_id`), batch frames unwrapped; ready on the stream's first body line, the subscriber is registered by then; `ended` if the stream died; plus inbox reads), `ui` (signed-in Chromium, screenshots; `owner_browser(..., through=, send=)` lets exact `/api/of/` paths or compiled GET path patterns, and the chat send, through to the relay; `close_popup(opener, pop)` closes a window the page opened, its held `/api/of/` reads aborted first (Chromium lets paused requests through when their page closes); `touch=True` is a phone's context (touch input, mobile viewport) and `swipe(page, x0, y0, x1, y1, cancel=, via=, legs=, mid=, hold_ms=)` one finger as Chromium touch input (CDP, each event stamped with the finger's own time); `touch_log`/`touches` log the touch events the page sees, `sheet_probe(page, sel, pt)`/`sheet_read` record one sheet gesture (release, off screen, unmount, touchstarts, clicks); `chatter_tab` signs in as a chatter and lets its chat send through; `owner_tabs` + `PROBE_JS` for SSE receipt/handler time, long tasks, heap, rows, marker text), `reports` (owners reading the Dashboard's earnings card and Creator reports' Overview with the app's own report reads, human think time), `notif_click` (the owner clicking a fan DM's notification from each place it shows, in headless Chromium and in the real Electron app (temp userData, never the user's profile; SKIP without the binary); each click must leave one Messages Pro window, never reloaded, with a Fan that had no tab now active, stored and its chat open; its bypasses are in the module docstring), `clock` (chatters clocking in and out on their own logins: a clock-in storm, the top bar's day; `README.shifts.md`). `bio_visitor` (anonymous bio-page visitors: page, Profile JSON, ping, Reveal, with the seeder's oracle; abusers; `plan(...)` from the seed; `on_json` replaces the JSON compare; `reopen()` after a bio restart). `fan_dm.serial(..., ids=)` shares one message-id counter across calls; `phase=` staggers each Creator's open-loop start; `stop=` (an Event) ends an open-ended flood and `out=` receives records as they are sent. |
| `lib/<flow>_faults.py`, `lib/*_ts.mjs`, `lib/pump_relay.py`, `seed/mass_broadcast_cache.py`, no flow README | A scenario's own faults (its check names, `register(Fault)`), node scripts (`lib/app_ts.py`), relay part or seeder, named in its entry below: `chats_cache_faults` + `chats_cache_ts.mjs`, `events_wants_faults`, `group_faults`: big-model-dm-flood; `composer_faults`, `nudge_faults`, `mass_unsend_faults`, `add_proxy_faults`, `seed/mass_broadcast_cache.py`, `fanout_ts.mjs`: state-reducers; `egress_faults`: dead-proxy-interactive-reads and session-health-otp; `employees_faults`: employees-management; `mobile_faults`, `msglist_faults`: mobile-gestures; `scope_faults`: scoped-reads-fanout; `screens_faults`: screen-bundles; `w7_faults`: runtime-switches; `pump_relay.py` (`/__slop/pump-crash`): session-health-otp; `fan_list_faults` + `fan_list_ts.mjs`: fan-list-chips; `net_faults`: slow-connections; `relay_admission_faults`: relay-admission; `of_ws_faults`: session-health-otp and ws-pump-evict; `rich_text_faults` (second block), `fansly_relay.py` (Fansly's API at its wire, armed by `POST /__slop/fansly/arm`), `seed/fansly_accounts.py`: rich-text-sends. |
| `scenarios/` | One file per feature or task: `YYYY-MM-DD-<feature-slug>.py`. |
| `README.<flow>.md` | A flow kept in files of its own (its relay part, faults, seeders, actors, scenarios) documents them there, beside this one. |
| `evidence/` | Gitignored. One folder per run, with `latest` pointing at the newest; `<stamp>-changed-<hex>/` per `--changed` pick. |

## How a run works

0. The machine gate (`~/.slop/gate.py` via `slop/run`, "The machine gate" below): the
   run takes a slot, waits for admission (1-min load under `SLOP_MAX_LOAD`, machine threads under
   `SLOP_MAX_THREADS_MACHINE`) and the start stagger, then runs at nice 10 under the thread guard.
1. `lib/stack.py` boots the guarded relay on a fresh temp DB (and `next dev` if `UI = True`).
2. The scenario calls `ctx.build("<profile>")`. The profile composes seeders. The owner
   is registered through the real API, and bulk rows are written into the temp DB
   (50k fans with about 120k messages take about 3 s).
3. Actors hit the real endpoints with `--users` concurrency: `/events` SSE,
   `/admin/chats/recent`, `/admin/messages/...`, and the Next app in Chromium.
4. The scenario calls `ctx.check(name, ok, **detail)` for its invariants. The stock
   invariants are added automatically: no 5xx or transport error on any actor call,
   and no unexpected Traceback in `relay.log`.
5. `evidence/<UTCstamp>-<scenario>[-baseline|-break]-<rand4>/` gets `summary.txt`, `invariants.json`,
   `metrics.json`, `http.json` (per route: n, 4xx, 5xx, p50, p95), `relay.log`,
   `next.log`, `relay-offhost-refused.jsonl`, `resources.json` (relay CPU/RSS per stage),
   `screenshots/*.png` and, with `--profile`, `profile-*`. `params` in
   `metrics.json` records the knobs plus `git_sha` and `git_dirty`. `run_phases` (lib/phases.py) splits the
   run's `seconds` (monotonic, from after the gate) into `startup_s` (stack, fake OF, fleet, readiness),
   `seeding_s` (every `ctx.build`, a raising one too; `seed_calls`/`seed_failed`), `execution_s` (the rest of
   the scenario) and `teardown_s`, plus `waits` (each readiness wait's `name`, `seconds`, `polls` = requests
   sent, so `polls - 1` sleeps; it also lists a scenario's mid-run relay restarts, whose time counts in
   `execution_s`, so `waits` need not fit inside `startup_s`); on every path: a stack that fails to start charges its own cleanup to
   teardown, a timeout or SIGTERM keeps the phases it reached; a phase never reached is null. summary.txt
   shows them on one `run phases:` line with the gate wait (`lock_wait_s`, not a phase).

### The machine gate

Several sessions starting slop runs at once (2-3 stacks, Chromium, 200 users each) took a
16-core host to load 14-17 and starved the owner's apps; on 2026-11-05 six at once
kernel-panicked it three times (`Spinlock timeout`; the panicked tasks were Python processes
with 5-7k threads). So the machine has ONE gate, `~/.slop/gate.py`: up to `SLOP_MAX_RUNS` (6) runs
at once, admission by load < 12, machine threads < 12000 and machine TCP sockets < 8192 (half the
ephemeral ports), 20 s stagger; per-run thread guard 1500/4000 and socket guard 8192 fds; medium/120 and larger
runs go alone (exclusive). One stdlib file every repo
and harness shares, outside this repo (`~/.slop` is its own git repo; never copy it in).
`slop/run` re-execs itself under `gate.py run` (one slot and one admission for the whole invocation,
including every scenario of `all` / `--changed` / `--break` / `--map`), and `lib/cli.py` also enters it
in-process per scenario run (`lib/gate.py`), a nested evidence-folder hint for the guard; a
direct `venv/bin/python slop/lib/cli.py` is wrapped by the venv gate hook; if `~/.slop/gate.py` is missing the run is INFRA and
says how to restore it. Re-entrant: the holder exports `SLOP_GATED=1` and `SLOP_GATE_PID`, and a
gate entered under a live `SLOP_GATE_PID` (a nested `slop/run`, a harness that re-execs itself)
does nothing; a detached child that outlives its holder gates itself again. Older checkouts and
worktrees, whose `slop/run` predates this, are covered by the main venv's hook
(`python3 ~/.slop/gate.py install-venv-hook venv`: `slop_gate.pth` + `slop_gate_hook.py` in its
site-packages; worktrees link that venv): `venv/bin/python .../slop/lib/cli.py` outside a gate
re-execs itself under `gate.py run`.

| Step | What |
|---|---|
| Slot | Each `slop/run` invocation takes one of `SLOP_MAX_RUNS` (default 6) slots, a non-blocking flock: slot 0 is `~/.slop/machine.lock` (the single lock before slots, so gates still running that code compete for slot 0 only), slot i is `~/.slop/slots/<i>.lock`, tried 1..N-1 first. Slot 0 also needs `/tmp/slop-machine.lock` free (the lock before `~/.slop`, so checkouts still on that code queue with us; only the in-process gate holds it, since `gate.py run`'s child may be such a checkout's harness, which takes it itself). Held from before the stack starts until after teardown; a killed run's slot dies with its process (never `/tmp/slop-heavy.lock`: sessions hold that one with `lockf` around `slop/run`, so taking it inside would deadlock). The slot file names the holder: pid, repo, branch, command, start (UTC), and the run's process groups (`pgids`): a slot whose flock is free but whose groups still live is HELD (`gate.py status`: `HELD (gate gone, run alive)`), so a SIGKILLed `gate.py run` leaves its still-running child the slot until that run is gone. No slot free: queue first-come first-served (`~/.slop/queue/<pid>.json`), retry every slot every 2 s, print `gate: waiting Ns for one of N slots (SLOP_MAX_RUNS): slot 0: pid N (alive), repo ..., ...` at once and every 30 s. `SLOP_LOCK_WAIT_S` (default 3600 s) is one overall deadline from entry across slot, queue, exclusive drain, admission and stagger, checked before a run is granted (a run that waited gives up at it even when only a probe ran past it); the INFRA reason names the wait that ran out. |
| Admission | With the slot held it waits, polling every 5 s and printing load and threads, while the 1-min load (`os.getloadavg()`) is at or over `SLOP_MAX_LOAD` (default 12, 16 cores) or the machine's threads (every readable process) are at or over `SLOP_MAX_THREADS_MACHINE` (default 12000), at most `SLOP_LOAD_TIMEOUT` s (default 1800) per admission wait, counted from that wait's first failing poll (an exclusive drain's polls never count), all within the one `SLOP_LOCK_WAIT_S` deadline. Then the stagger: no start within `SLOP_START_STAGGER_S` (default 20) of another slot's start, so runs don't boot `next` / Chromium in the same second. A stagger that slept re-checks admission (`admission: ... (re-checked after the stagger)`); one that waits again clears its start and staggers again. Sockets too: the machine's TCP sockets (`sysctl net.inet.tcp.pcbcount`, TIME_WAIT included) at or over `SLOP_MAX_SOCKETS` (default half the ephemeral range, 8192) wait; 2026-11-09 a medium/200 relay-admission held 16k-31k and every other run (and `gh`) got errno 49. |
| Exclusive | medium/120 and larger runs go alone: `slop/run` with `--scale` medium or larger and `--users` >= 120 (`lib/gate.py` `exclusive()`) passes `gate.py run --exclusive` (`exclusive()` parses as `lib/cli.py` does: no abbreviations, the last value wins; a `--scale`/`--users` it rejects is a usage error, exit 2, any other pre-check failure INFRA, never a silent non-exclusive run). Exclusive requests wait in the first-come first-served queue without a slot; only the oldest exclusive takes a slot (its record says exclusive) and drains: runs queued before it are admitted as usual, runs behind it (other exclusives included) wait slotless, keeping their place, and it starts once no other slot holds a started run (it prints `gate: waiting Ns for the runs before this exclusive one (holding slot i): ...`; a run that must not hold a slot beside an exclusive one prints `...: giving slot i back, waiting in the queue without one (place kept)`). A dev exclusive stays nightly-compatible: a nightly small run may run beside it (owner 2026-11-11). Socket safety exception: when its scenario declares a raised `MAX_SOCKETS_RUN` (through the nested gate, once the run has started), the limit file is written first, so new nightly runs yield to it from then on; then the nested gate waits for nightly runs already beside it to finish, and the scenario starts only after that wait. That wait has a second bounded deadline, `SLOP_LOCK_WAIT_S` from the nested gate's entry (not the run's): at it, INFRA and the limit file removed (also INFRA when the holder's slot record can't be found); a nightly run not yet started yields to it instead of being waited for. Every wait before the run starts counts against the one `SLOP_LOCK_WAIT_S` deadline from entry. Explicit `--users=200` remains available for stress runs. |
| Nice | The harness renices itself to 10 (never lower), so everything it starts inherits it (see Niceness). |
| Thread guard | Every 2 s, from libproc (no `ps` per tick), the thread count of every process in the run's tree (the harness, its descendants, and their process groups). A process over `SLOP_MAX_THREADS_PROC` (default 1500; a scenario may declare its own per `--scale`, `MAX_THREADS_PROC = {"medium": 3000}`, which `lib/cli.py` hands the guard through the nested gate and the gate caps at `SLOP_MAX_THREADS_PROC_CEIL`, 3500) or the tree over `SLOP_MAX_THREADS_TOTAL` (default 4000): SIGKILL the tree, `thread-guard.txt` (top processes by threads, their command lines) in the run's evidence folder, `INFRA: thread guard: ...`, exit 75. The machine over 1.5 x `SLOP_MAX_THREADS_MACHINE`: a warning every 30 s, no kill (those threads may be another run's). |
| Socket guard | Same tick and tree: the run's socket fds over `SLOP_MAX_SOCKETS_RUN` (default 8192; a loopback connection inside the run is 2 fds): SIGKILL the tree, `socket-guard.txt`, `INFRA: socket guard: ...`, exit 75. A scenario may declare its own per `--scale`, `MAX_SOCKETS_RUN = {"medium": 26000}` (relay-admission's flood), honoured only when the run is exclusive and capped at `SLOP_MAX_SOCKETS_RUN_CEIL` (28000); any other run keeps 8192. TIME_WAIT has no fd: admission's machine count covers it. |

Gave up (slot or admission) is INFRA with a one-line reason (`INFRA: ...` from `slop/run`'s gate, exit 75; `machine gate: ...` in the report from `lib/cli.py`'s); `--no-wait` makes
it INFRA at once when no slot is free, an earlier request is queued (first come first served), or admission fails. `metrics.json` `params`
records `lock_wait_s` (seconds in the gate, the whole `slop/run`'s inside `slop/run`) and `load_at_start`; they are facts of the run,
never compared when matching a baseline. `--list`, `--dry`, `--changed --dry` and `--help` take no slot.
The per-checkout `app/.next/slop.lock` (below) stays: two runs from one checkout can now hold two slots, and it refuses the second.
`deploy/fleet/calibrate.sh`'s containers run with `SLOP_GATE=off` (three runs at once on
purpose, on a box measured on purpose).

```sh
python3 ~/.slop/gate.py status            # slots + holders, queue, load 1/5/15, machine threads, would admission pass, top 10
python3 ~/.slop/gate.py run [--no-wait] [--evidence DIR] -- <cmd...>   # any heavy non-slop work (a big pytest,
                                          # a build, codex): same slots, admission, nice 10, thread guard;
                                          # exits with <cmd>'s code, 75 for INFRA
```

Another harness hooks in with `exec python3 ~/.slop/gate.py run -- "$0.real" "$@"` (a wrapper
script), or in-process: load the file with `importlib.util.spec_from_file_location` and run
under `with gate.Gate(cmd=..., no_wait=False, evidence_dir=<run folder>) as g:` (as `lib/gate.py`
does). At most `SLOP_MAX_RUNS` gated runs per machine at a time, across every session, worktree and repo.

Niceness: the harness (and its in-process fakes: fake OF, the wan edge, fake CDNs) runs at
nice 10; every process the stack starts (relays, `next dev` / `next build` / `next start`) inherits nice 10.
Litestream and Browserbase's Chromium inherit nice 10. Playwright's
driver and every Chromium it launches run at nice 10 via `PLAYWRIGHT_NODEJS_PATH=lib/pw-node`.
Docker containers (edge, boxes, MinIO) run in Docker's VM and are not reniced. Latency
budgets, p95-vs-last-green and CPU budgets are not biased by this (inferred): with up to six gate slots, runs can overlap, and nice matters when cores are
contended, i.e. when the owner's foreground apps want them, which is the point.

The relay is ready when `/livez` answers below 500 (`/health` is 503 without an OF
account, which a slop stack never has); `next dev` when `/login` does.

## What is bypassed or faked

- **Bulk seeding is SQL.** Only the owner (`POST /auth/register`) goes through the API;
  Creators, fans, threads and history are inserted straight into the temp DB.
- **The hook replaces the pump.** OnlyFans is never reached, so a fan's DM enters at
  `POST /__slop/of-ws-frame`, which calls `server._broadcast_event(frame)`, the call
  the per-account pump makes (`service/server.py`, `async for event in ws.events():
  await _broadcast_event(event)`). The pump is serial per account, so
  `fan_dm.serial` keeps one frame in flight per Creator. The hook's own POST latency
  is not a product number: budget end to end instead (frame handed to the relay ->
  message on `/events`). Everything after the hook is production code: the
  `event_inbox` persist worker, the transcoder (`messages`, `fans`,
  `chats.unread_count`) and the SSE fan-out.
- **Outbound sends are patched.** `OFClient.send_message` answers like OF (below).
- **One OF read is faked, on request.** When a scenario writes OnlyFans' side of the
  record to `$DEMO_SHOTS_TMP/of-truth.jsonl` (`ctx.stack.tmp`), the chat scrape's
  `get_messages` pages it (below); `automation_executor._make_client` falls back to the
  same offline client. No file: the read fails as before. Likewise OF Statistics'
  earnings / profile / subscriber charts from `of-statistics.json` (latency 0.3 s, a
  guess); `POST /__slop/of-stats-tick` runs one `of_stats_daily.tick(pause_s=0)` pass,
  bypassing the hourly timer, the 300 s boot grace and the pause between reads.
- **`/api/of/*` is held in the browser.** OF-live reads never answer (below).
- **OF's rate limit and paged lists (`lib/sweep_pacing_wire.py`, sweep-pacing).** Harness side, on
  `lib/of_wire.py`'s server without editing it (the server's handler class swapped for a subclass):
  paged promotions, subscribers, payouts transactions (OF's measured `startDate`, `marker`, `nextMarker`,
  100-a-page and offset >= 600 answers) and `/users/list`, and OF's 429 ("Please allow 1 seconds") from a token bucket per Creator across those four routes, 10 deep, refilled 2 a second (a
  GUESS at OF's policy, not measured: a page's own burst fits, a paced walk never drains it, back-to-back
  pages do), plus injected
  429s (once, or k times in a row) and a promotion's claimer pages. `lib/sweep_pacing_relay.py` runs the
  production functions (the prewarm pass, roster crawl, ledger supervisor pass) on request instead of
  their hourly / 30 min / 900 s cadences, and compresses of_pacing's busy knobs and the prewarm spread
  (never the pacer gap or the 429 retry).
- **A Creator's proxy at its wire (`lib/proxy_wire.py`, Layout above).** A SOCKS5 proxy
  on loopback, not OF's HTTP CONNECT; a killed one refuses the way prod's dead proxies do,
  so the product's retry, `proxy_health` and 502 run unchanged. A scenario's `RELAY_ENV`
  (`lib/stack.py`) may set `PROXY_RECHECK_S=2`: the recheck cadence and confirm gap
  compressed 10x, the state machine the same code.
- **Automations run on demand.** `POST /__slop/run-automation {account_id, kind,
  payload}` runs `automations.run_once` under the real run-slot pool (operator=False),
  so a scenario ticks an automation `kind` when it wants instead of the scheduler's cadence;
  it answers `{result, ms, slot}` (`slot`: the run's pool stamps `ask` / `got` / `done` on one
  counter, `wait_ms`, the pool's `n`).
  With `claim: true` (no payload) `run_once` claims the earliest due `scheduled_jobs` row of
  the kind and runs its payload, as the supervisor's run does (`no_job` when none): only the
  cadence is bypassed. Every `get_messages` call reaching the fake OF is counted per chat
  (`of_get_messages` at `GET /__slop/fake/calls`).
- **OnlyFans at its wire (`OF_WIRE = True`).** The relay's real `OFClient` (curl_cffi,
  the product's signing, its own error handling) talks to `lib/of_wire.py` through the
  product's `OF_API_ORIGIN` seam; `seed/of_sessions` writes each Creator's session file.
  No flow's offline automation client is installed then, and curl_cffi refuses every non-loopback host
  (as for the Browserbase hook). Declared: the `Sign` / `Time` / `X-Hash` headers are only
  checked to be present, never verified; the hash CDN always answers; 50 ms per call is a
  guess at OF's latency; the code-101 body's `message` text is a guess (its `otpState` /
  `strong` payload is what OF web's bundle reads). `POST /__slop/automation-tick` runs one
  `automation_executor._drain_due_jobs_once()` pass and waits for every task it spawned
  (and the dead-session probe): it stands in for the supervisor's 30 s cadence; the claim,
  the run slots, `run_once` and the per-account 11 s write spacing are the product's. It
  answers `{spawned, tasks, ms}` (`tasks`: [account, kind] per run THIS pass spawned, never an
  overlapping pass's).
  The WS pumps run as well, against the fake's socket: `_run_ui_safe` no-ops
  `server._start_account_pump`, and an `OF_WIRE` relay points it at the product's own
  `_do_start_account_pump` on the relay loop (declared), so a re-capture's
  `_restart_account_pump` starts a real pump. `POST /__slop/pump-supervise` runs one
  `server._reconcile_pumps()` pass (the pump supervisor's body; its 15 s cadence is the
  bypass) and answers each pump's state; `GET /__slop/pumps` answers the states alone.
  `lib/pump_relay.py` (a relay part): `POST /__slop/pump-crash {account_ids}` makes every pump
  task started for those Creators return at once (exits without parking, no socket, no OF call)
  and stops a pump already running for one (`server._do_stop_account_pump`, as deactivate does),
  so the next pass Starts a crashing one; `[]` ends it. `GET /__slop/pump-crash` answers
  `{account_ids, starts: {account: [epoch s, ...]}}`. Declared: the crashing body and that stop
  are the harness's; the supervisor, `pump_reconcile` and the start / stop / exit bookkeeping
  are the product's.
`GET /__slop/loop-cpu` answers `time.thread_time()` from the event-loop thread (polled
once a second) plus the DB pool counters (`db`: connections opened/closed, checked out
now and peak since the last poll, checkouts, and `nested` = a checkout by a task that
already holds one, with its service/ frames; `wait`: the pool-wait histogram since the last
poll, half-open buckets `ms < b`, so bucket 100 = [75,100) ms; a wait of exactly 100 ms lands in the next bucket) and `sched`: the loop thread's `/proc/thread-self/schedstat` (on-CPU ns, run-queue wait ns, timeslices; cumulative, `null` off Linux). Two harness-side faults act
here, never in service/: `loop-cpu-polls-dropped` answers every 4th poll 503, and
`pool-wait-floor-80ms` records every pool wait as at least 80 ms without sleeping; procmon adds them, the relay's thread
count and the host's 1-min load as `threads dbPeak dbOpen nested hostLd` columns (per second in
`resources.json`, with `req_n` / `req_max_ms` of the actor calls that ended in that second). `--profile` adds `/__slop/profile` and two samplers inside the relay
process (`lib/relay.py` `_Sampler`; not py-spy, which needs root on macOS): a SIGALRM
itimer that samples the loop thread where it stands, and a thread that reads the other
threads' stacks (aiosqlite workers labelled with their SQL; wall time, lock waits
included). They share the GIL, cost the relay some CPU and guess idle from the leaf
frame, so compare CPU numbers only between runs with the same `--profile` setting
(`--baseline` refuses a mismatch).

`GET /__slop/stats`: `received` (hook frames), `processed` (`transcode()` returned;
`manager.quiesce` waits on it), `transcoded` (a canonical writer returned and none
raised: successes only, so a dropped or failed frame shows as `processed - transcoded`),
`persist_drops`, `queue_depth`. `POST /__slop/telemetry-flush`: the product's
`service/db/write_telemetry.py` JSON line now (reason `flush`, as on shutdown), so a scenario reads
every count back from `relay.log`. `POST /__slop/browserbase {api, chunk_url_tpl[, job_window_s]}` points
`remote_login.BROWSERBASE_API` and `session_bootstrap.CHUNK_URL_TPL` at a `lib/browserbase.py`
World, sets dummy `BROWSERBASE_API_KEY` / `BROWSERBASE_PROJECT_ID`, and makes curl_cffi (which
bypasses the socket guard) refuse every non-loopback host. All `/__slop/*` hooks exist only in
`lib/relay.py`, never in `service/`. `job_window_s` shortens `remote_login.JOB_WINDOW_S` for
the jobs started next (time compression; the hook without it restores the default).

In the browser, `/api/of/*` (OF-live reads) is held pending. Screens therefore show
what the relay's own DB serves, such as the Fan List's local seed. Every other
off-host request is aborted and counted. The screen bundles (`/admin/screens/*`, OF and
DB reads in one call) answer 404 there (`actors/ui.py`, a declared bypass): their reads go
out on their own routes as before the bundles. The bundles themselves: `2026-11-05-screen-bundles`
(API) and `2026-11-05-clicks-first` (its own browser).

The same holds outbound: a chatter's reply (`POST /api/of/v2/chats/{fan}/messages`)
reaches OnlyFans through `OFClient.send_message`, which `lib/relay.py` answers with
the new message (id, text, createdAt), as OF would. Every other OF call still fails
as before, except `get_messages` when the scenario wrote `of-truth.jsonl` (lines
`{account_id, fan_id, message}`; paged newest first with `before_id`, `hasMore`, as OF
does). That is the read behind the chat scrape and `POST
/admin/messages/{aid}/{fan}/rescrape-now`. The attribution row, unread clear and
`chat_responded` after it are product code. The `/__slop/*` hooks write no `actions`
audit row (the real pump has no HTTP request around a frame).

`ctx.stack.crash_relay()` SIGKILLs the relay's process group (no shutdown hook runs,
as in an OOM kill) and returns the epoch time; `ctx.stack.start_relay()` (blocking:
`asyncio.to_thread`) starts it again on the same DB, port and env, appending to
`relay.log`. Open `Http` pools die with it: `ctx.owner.share()` afresh after.

Upgrade path: when the fake OnlyFans designed in `.scratch/soak-test/03-system-design.md`
exists, `actors/fan_dm.py` sends through it instead, and the real pump consumes the
frame. Scenarios do not change.

**p95 vs the last green run** (stock): a scenario that sets `P95_VS_LAST = (r, a)` and records
metric `p95_vs_last_green` ({key: ms}) gets `p95 within rx (+ams) of the last green run`, against
the newest earlier run of the same scenario with the same knobs and world (metric `seed`'s profile and
Creator count), no fault, no infra and every check pass/skip (named in `summary.txt`). The first such run is the baseline (SKIP). With
`P95_VS_LAST_MIN_N = n` the scenario also records metric `p95_vs_last_green_n` ({key: samples}): a key
is compared only when both runs have >= n samples (the others are listed as skipped in the check and
`summary.txt`), and an earlier run without that metric is not a candidate.

## How a task adds to this (the compounding rule)

1. **Reuse first.** Read `seed/`, `seed/profiles/` and `actors/`. Compose what
   exists. Add a seeder only for an entity no seeder writes yet, and an actor only for
   a behaviour no actor performs.
2. **New seeder:** `seed/<entity>.py` with `seed(w, ...)`. It takes sizes from
   `w.size[...]` (add the key to all three `SCALES`), draws randomness only from
   `w.rng("<entity>")`, stores its output in `w.data["<entity>"]`, and returns it.
   Never shift another seeder's RNG stream.
3. **New profile** only when no shape fits: `seed/profiles/<shape>.py`, with
   `async def build(w)` composing seeders.
4. **New scenario:** `scenarios/<YYYY-MM-DD>-<feature-slug>.py`, dated the day the
   feature lands so it maps to git history. It defines
   `PROFILE`, `UI`, `FAULT`, its numeric budgets (e.g. `E2E_P95_MS`, `P95_MS`), and
   `async def run(ctx)`. Assert invariants (counts match, nothing dropped, ordering),
   not snapshots; budgets are `budget=True` checks. With no samples, or with
   `--no-ui` for a UI check, `ctx.skip` it rather than passing it. A UI scenario
   takes at least one screenshot with `ui.shot`.
5. **New fault:** add it to `lib/faults.py` (a flow kept in files of its own: its
   `lib/<flow>_faults.py`) with the exact check names it `targets`.
   It patches the product function whose bug class the scenario claims to catch.
   Once the owner opted in (step 6): run `slop/run <slug> --break`; the task is not done until it prints `CAUGHT`.
6. Running anything here needs the owner's opt-in for this change (root `CLAUDE.md` "Slop tests — opt-in
   only": never by default, no answer = no slop). Then: `--scale=small` while iterating and before you call it done; the medium/volume run
   happens only in the nightly sweep. Quote the evidence folder.

`ctx` gives a scenario: `ctx.build(profile)`, `ctx.world` (`.data`, `.rng`, `.sql()`),
`ctx.owner` (signed-in `Http`; `.share(limits=N)` for another pool on the same session),
`ctx.check`, `ctx.skip`, `ctx.metric`, `ctx.param(key, default)` (from `--set`), `ctx.scale`, `ctx.users`,
`ctx.seed`, `ctx.relay`, `ctx.app` (None without UI), `ctx.out` (the evidence dir) and
`ctx.rec` (the HTTP recorder).

## Scales

| `--scale` | Creators | Fans | Big Creator fans | Threads | History per thread |
|---|---|---|---|---|---|
| small | 3 | 150 | 2,000 | ~60% | 4 |
| medium | 10 | 5,000 | 10,000 | ~50% | 6 |
| huge | 10 | 50,000 | 50,000 | ~40% | 6 |

"Big Creator fans" is per big Creator (`multi_agency_big_models`: 3 big + 17 normal
Creators at `fans_per_creator` each).

A flow's single-number sizes live in `seed.FLOW_SIZES` (key: (small, medium, huge)),
merged into `SCALES`: the scenario reads its default from `w.size` and its knob (`--n=`,
`--employees=`, `--set burst=N`) overrides it. Key = the first two words of the scenario
slug after the date, snake_case, + what (`s4s-requests-race`: `s4s_requests_burst`). A flow
kept in files of its own keeps its sizes there (a `SIZES` dict its seeder merges into `SCALES`
on import: `seed.merge_sizes(SIZES)`). In the scenario file instead: lists per scale (e.g. a Creator list per scale), and
durations, rates and latency budgets even when per scale.

## Wire mode: packet loss

CDP throttling is per request: no handshake RTTs, no retransmits, the open /events stream untouched, so it
cannot show head-of-line blocking (100+ requests on one h2 connection over a lossy cell). The wire profiles of
`lib/net.py` (`jp-lossy` 250 ms, 1.6 / 0.75 Mbit/s, 2 % loss each way; `jp-lossy-bad` 400 ms, 1 / 1 Mbit/s, 5 %)
shape real TCP with macOS dummynet instead, and CDP emulation is off for them (nothing counted twice).

- **Where:** lo0, IPv4, only TCP to / from the port the browser dials (slow-connections: `lib/wan.py`'s DelayProxy
  in front of nghttpx; the edge -> app hop, the relay and the harness's own calls are unshaped). Two fixed pipes,
  7401 up (to the port) and 7402 down (from it), each half the RTT, its bandwidth and the loss; rules match `out`
  only (a loopback packet passes pf twice); MSS clamped to 1460 on that port (lo0's 16 KB MTU would make a lost
  packet 11x bigger). Rules sit in the sub-anchor `com.apple/slop-netloss`, which `/etc/pf.conf`'s
  `dummynet-anchor "com.apple/*"` already evaluates: the main ruleset is never reloaded or flushed. pf is enabled
  with `pfctl -E` (a reference; token in `/var/run/slop-netloss.state`), so `off` leaves pf as it found it.
- **When:** switched on per profile after its cold relay, off when the profile ends (finally, while the wire lock is held); a
  SIGKILLed run's state is switched off by the next `slop/run` under the wire lock (`netloss.wire_off_stale`, recorded
  as `net_wire_stale` in the params), unless a live wire run holds the wire lock. The pipes and anchor are
  machine-wide while the machine gate runs several slots at once, so a wire run holds its own flock,
  `/tmp/slop-netloss.lock` (`netloss.wire_lock`, `wire_lock_wait_s` in the params), from before its stack until after
  teardown: one wire run per machine; past `SLOP_WIRE_LOCK_WAIT_S` (default 900 s) it is INFRA (`--no-wait` tries
  once). `slop/run` takes its machine-gate slot before this lock, so a wire run waiting for it holds one slot.
- **One-time install (root, the owner):** `sudo slop/install-netloss`. It writes exactly two files:
  `/usr/local/libexec/slop-netloss` (a copy of `lib/netloss_helper.sh`, root:wheel 0755, every parent dir checked
  root-owned and not group/other writable) and `/etc/sudoers.d/slop-netloss` (`<you> ALL=(root) NOPASSWD:
  /usr/local/libexec/slop-netloss`, 0440, `visudo -cf` before it lands). Never a NOPASSWD on a repo file. The
  helper takes only `on <port[,port]> <rtt_ms> <plr> <down_kbit> <up_kbit>` (ports 1024-65535, at most 4; RTT <=
  2000; plr <= 0.2; 0 or 64-100000 kbit), `off`, `status`; `--dry-run on|off` validates and prints the rules and
  commands, with a `pfctl -nf` syntax check, without root. A changed helper must be re-installed: the harness refuses
  an installed copy that differs from the repo's. `slop/install-netloss --print` shows what it would write.
- **Undo:** `sudo slop/install-netloss --uninstall` switches off shaping before removing both files; if off fails,
  it retains the helper for retry. By hand: `sudo /usr/local/libexec/slop-netloss off`, then delete the two files.
  If the pf enable token was lost or cannot be released, off warns after verifying our rules and pipes are gone;
  `sudo pfctl -d` is only appropriate when nothing else uses pf.
- **Without the helper:** `--net=jp-lossy*` stops at once with one line naming the install command (exit 3).
  Other profiles do not use wire shaping; a stale wire state may still make a run INFRA until cleanup succeeds.
- **Declared:** a fault at the wire boundary, outside `service/` and the app (no bypass inside either): per-packet
  random loss, fixed delay, a drop-tail queue of dummynet's default 50 slots; no jitter, no reordering, no
  radio-state wake-up, no loss bursts; the phone's TCP is macOS's loopback stack, not iOS's.

## Safety

Every run uses a temp DB, a temp `sessions/` and a redirected secret store. The relay
refuses every non-loopback socket and DNS lookup (`relay_guarded.py`), `next dev`
runs under `fetch-guard.cjs`, and Chromium resolves no name except localhost. Nothing
reads or writes `service/chatterly.db`, real sessions, prod or any remote. The
`/__slop/*` hooks are loopback-only and exist only in this wrapper.

## Scenarios

A flow with a `README.<flow>.md` lists its scenarios there (every one: `ls slop/README.*.md`).

- Fleets (`2026-10-24-fleet-200`, `2026-10-24-box-failover`, `2026-10-24-chatter-crowd`; `--shards=N` relays
  behind the real Caddy edge, boxes, Litestream): `README.fleet.md`.
- Sales attribution of tips and PPV (`2026-10-27-sales-attribution-tips-ppv`, Converters' window):
  `README.attribution.md`.
- The owed-customs pane race (`2026-10-30-customs-pane-race`, Messages dashboard > Customs): `README.customs.md`.
- The follow-up drip and the scheduler under it (`2026-10-30-followup-drip`, `2026-10-30-run-slot-pool`,
  `2026-10-30-dispatch-plan`, `lib/followup.py`'s world): `README.followup.md`.
- The house funnel walker (`2026-10-30-house-funnel-walk`, enroll, advance, PPV, `next` jump): `README.funnel.md`.
- Welcome burst after `send_welcome_decide.partition` (`2026-10-30-welcome-burst`, subscribe wave, once per sub):
  `README.welcome.md`.
- Welcome chatter reply loop after `wcfi_decide.decide` (`2026-10-30-welcome-chatter-walk`, W7 wakes, one turn
  per reply): `README.welcome.md`.
- Scheduled send once (`2026-10-31-scheduled-send-once`, stall / refuse / SIGKILL mid-send, never a double DM;
  plus the drip senders' KILL phase): `README.send-once.md`.
- Mass placeholders folding into OF's echo (`2026-10-31-mass-placeholder-echo`, `OF_WIRE`, 6 h bound, plus
  `excluded_users` and a dry-run tail): `README.mass-placeholder.md`.
- Ledger reports at volume (`2026-11-01-ledger-reports-volume`, Fan reports / Tips / paid broadcasts / Sales
  records vs a SQL oracle): `README.ledger-reports.md`.
- Agency notification feed at volume (`2026-11-01-notifications-feed-volume`, paging, prune, read-all), and its
  pinned consent row + banner (`2026-11-08-consent-required-notice`): `README.notifications.md`.
- OS notification push (`2026-11-03-os-ping-push`, Web Push to a loopback push service: scope, types, once across
  re-offer / replay / restart, prune, the service worker shows it): `README.push.md`.
- Priority mass message at its 5,000 cap (`2026-11-01-priority-mass-5k`, freeze, once across SIGKILL, cancel,
  Sensitive words): `README.priority-mass.md`.
- Smart Lists at 50k fans per big Creator (`2026-11-01-smart-lists-50k`, preview / resolve vs a SQL oracle,
  active cap, create race): `README.smart-lists.md`.
- Share for Share requests under racing owners (`2026-11-01-s4s-requests-race`, accept / cancel races, Daily
  limit, 50/day cap): `README.s4s.md`.
- Shift schedule and Clock under a crowd (`2026-11-01-shifts-clock-crowd`, create race, clock-in storm, Timesheet
  over the DST window): `README.shifts.md`.
- Tracking links under a click storm (`2026-11-01-tracking-links-clicks`, `/t/` clicks, OF link earnings,
  claimers single-flight): `README.tracking-links.md`.
- Vault Pro > Add media's pick list (`2026-10-30-vault-import-reducer`, plus a restricted chatter's picker):
  `README.vault.md`.
- Nudge online's day picker, vault-only slot images and Share to models (`2026-11-10-nudge-day-images`, chip
  colours, Vault picker pick, share keeps each model's images, preview by day): `README.vault.md`.
- Vault Pro at 20k (`2026-11-01-vault-pro-20k`, paging, filters, duplicates, hide): `README.vault.md`.
- Vault Refresh (`2026-11-05-vault-refresh`, Refresh shows what was made on OF, the picker reloads broken thumbs,
  concurrent syncs): `README.vault.md`.
- Vault Pro's AI describe sweep (`2026-11-01-vault-describe-sweep`, describe-all, flags-all, cache, escalation,
  cost, target): `README.vault.md`.
- Growth > Scripts' Fill with content (`2026-11-21-script-fill`, one press, read back, send, undo, describe
  offer / blocked / refused): `README.vault.md`.
- Vault Jev v8 flags (`2026-11-11-vault-jev-flags`, default on for every photo, no qwen flags / V2 describe for
  photos, lanes, Jev before describe, cost, re-upload copies): `README.vault.md`.
- The fan-info sweep at volume (`2026-11-02-fan-info-sweep`, Run now on every Creator, pinned language, kept
  profile, facts on their own fan): `README.fan-info.md`.
- Chat media through `/img` (`2026-11-02-img-chat-media`, cold-pane herd, warm hits, re-signed URLs, the
  IMG_FETCH lane): `README.img.md`.
- Media upload on OnlyFans' wire (`2026-11-02-of-upload-wire`, `OF_WIRE`, dedupe, S3 multipart, convert claim,
  vault import): `README.upload.md`.
- Auto_Exclude past OF's 20k paging backstop (`2026-11-03-auto-exclude-25k`, background refresh, composer blasts,
  OF-side drops): `README.auto-exclude.md`.

- `2026-10-23-inbox-unread-fan-burst`: `--users` fans DM their Creators, sent the
  pump's way (one frame in flight per Creator, all Creators at once; `--rate=N` for
  open loop, with scheduled vs achieved rate and lag in `metrics.json` `pump`), while
  the manager watches `/events` and the inbox. The checks: every DM is accepted,
  there are zero persist drops, every DM reaches SSE, every DM is in its thread,
  `unreadMessagesCount` equals seeded plus sent, the burst fans head their Creator's
  inbox, and Messages Pro shows the burst (screenshot). Then `actors/notif_click`: a
  click on a fan DM's notification (toast in the main window and in Messages Pro, top
  bar bell row, /notifications row, OS notification; the same minus the page row in the
  desktop app) opens that Fan as a Fan tab in the one Messages Pro window, taken in
  place, never reloading it (screenshots of each trigger and settled window, `notif-click.json`;
  `--set desktop=0` skips Electron). Then the Messages Pro bell's quick reply: one Fan
  DMs two Creators (same Fan id; the second's chat made by the ingest), Reply on the
  second Creator's row, a line typed and sent; OF got exactly that one send, as that
  Creator to that Fan with the typed text (`lib/relay.py` `of_sends`), the line is in
  that thread only (DB), the field read Sent and the other row still offers Reply
  (screenshots `quick-reply-trigger`, `quick-reply-settled`, `quick-reply.json`; OF's
  notifications feed answered empty at the wire, declared). Budgets: e2e p95 (frame -> `/events`),
  `/admin/chats/recent` and `/admin/messages` p95. Faults: `transcoder-drops-1-in-10`
  (targets the thread and unread checks); `--fault=notif-click-opens-browser-tab` (the
  links' old browser-tab target, an open that misses the Messages Pro window, and the
  desktop app's old window rule; targets all nine click checks);
  `--fault=quick-reply-to-wrong-fan` (client side: the reply's send hook built for the
  next Fan id; targets the quick reply's exact-target check).
- `2026-10-24-big-model-dm-flood`: 5 Agencies, 20 Creators, 3 big (2k/10k/50k fans).
  Fans DM at an open-loop rate per big Creator ramped through stages
  (`--dms-per-min=50,100,200`, each `--stage-s`; normal Creators 5/min; tips,
  PPV purchases, typing), `--users` chatters work the inbox, and the owner's
  browser holds a live tab per page in `TABS` (All Models inbox, 2 popouts, Group). Checks:
  nothing dropped (event_inbox, messages, each Agency's /events, the inbox tab),
  no cross-Agency leak, per-thread order on every stream, no `resync` overflow,
  unread per thread, one ledger row per tip/purchase, one row per reply; budgets
  per stage for relay p95, SSE lag, marker DM -> rendered in its open popout/group
  thread and -> All Models list row, long tasks/min, heap, with a per-stage table
  in `summary.txt`, plus relay process CPU mean <= `CPU_BUDGET_PCT` (80% of one core) per stage.
  A crashed tab is recorded (stage), never a crashed run. Fault:
  `sse-fanout-reorders-within-thread`; `--fault=access-log-writer-spin-waits` proves the CPU check.
  When stages are >= 60 s (medium), stage 2 SIGSTOPs the relay for 2 s (a starved VPS) and
  checks the 30 s after SIGCONT: CPU <= 300% every second and p95 <= 750 ms, i.e. no SQLite
  connection storm. That storm (6/10 medium runs before; 3-11 cores, p95 1-6 s) was the
  unbounded pool overflow opening one connection per waiting session; `service/db/engine.py`
  now holds `pool_size` connections FIFO and spills one only after a 2 s wait. Fault
  `db-pool-unbounded-overflow` puts the old pool back (`--break --fault=db-pool-unbounded-overflow`).
  Production write telemetry (`service/db/write_telemetry.py`, one JSON line a minute in the relay
  log): after a forced flush the scenario reads every line back from `relay.log` and checks they came
  every 60 s (+-5), that frames and per-Creator DMs sum to what was injected, and that every drop
  counter is 0; `summary.txt` gets its per-writer table (txns, wait/hold p95, lock-held seconds).
  `CHATTERLY_WRITE_TELEMETRY_S=0 slop/run big-model ...` turns it off (checks SKIP) for an overhead A/B.
  Fault `write-telemetry-misses-1-in-50-dms` (`--break --fault=write-telemetry-misses-1-in-50-dms`).
  OF-cache writer (`service/db/of_writer.py`, group commit for OF-sourced rows): every op
  committed and no persist / transcode transaction outside its batches; mark-read <= 1.05 and
  reply <= 2.05 write transactions per call (`READ_TXNS_MAX`, `REPLY_TXNS_MAX`); `summary.txt`
  gets batches, coalesced ops, flush / op-age p95. Fault `of-writer-per-op-txns`.
  The app's EventBus (`app/lib/events.ts`, rules in `eventBusReducer.ts`) runs in node
  (`lib/events_ts.mjs` via `lib/app_ts.py`, also `--no-ui`) on Agency 0's real `/events` as the
  load starts: a socket drop with 6 refused connects (backoff to its cap), one with 2, then a 3 s
  pause/resume. Checks, against the Agency's direct listener: nothing dropped (every DM of the
  relay's span from the bus's first DM to its last, once, no resync), same order, and the armed
  retry delays 5,10,20,40,60,60 then 5,10 s. Bypasses, declared: node's EventSource (spec-following,
  over fetch; the refused connects are a non-200 at that socket, never the relay), the bus's retry
  timers run 100x faster (the asked delay is recorded), no animation frames (a hidden tab's 250 ms
  flush). Faults (`lib/events_faults.py`, run with `--no-ui`): `event-bus-resume-without-last-id`,
  `event-bus-flush-reverses-order`, `event-bus-backoff-uncapped`, one check each.
  The relay's side of it, replay rings and load-adaptive batching, is `service/events_decide.py`
  (pure `decide_ring` / `replay` / `decide_stream`, tables in `service/tests/test_events_decide.py`); fault
  `sse-replay-skips-oldest-missed` (`lib/events_py_faults.py`, `--no-ui`) patches `replay` in the
  relay so a Last-Event-ID reconnect loses the oldest event it missed: the bus's nothing-dropped check.
  Fault `sse-wants-ignores-creator-clamp` (`lib/events_wants_faults.py`: `events_decide.wants` / `sees` blind to
  the stream's Creator clamp) targets only the cross-Agency leak check. A hidden Group tab's adds mid-flood (UI;
  SKIP with `--no-ui`) are acked once and truthfully; fault `group-ack-before-apply` (`lib/group_faults.py`,
  client: the add acked before it is applied) targets only that check. A manual send's chat-list bump
  (`app/lib/chatsCache.ts` in node, `lib/chats_cache_ts.mjs`, also `--no-ui`, on the owner's real head pages):
  the sent fan's row heads its Creator's caches, fan id string or number; fault `chats-cache-fanid-mismatch`
  (`lib/chats_cache_faults.py`: the pre-fix `===` fan id compare) targets only that check.
- `2026-10-24-dm-flood-relay-crash`: a fan DM flood (`fan_dm.serial`, `--rate` frames/s per
  Creator, default 5) during which the relay is SIGKILLed, stays down 2 s while fans keep
  writing, and restarts on the same DB. Then every DM sent goes into `of-truth.jsonl` and
  `rescrape-now` runs per thread. Checks: loss is bounded (every DM the relay took more than
  `LOSS_WINDOW_MS` = 1 s before the kill is in its thread), rescrape-now ok, after it every DM
  is in its thread, none twice; metric `crash_loss` measures what was lost and how close to the
  kill. Bypass: the fan pump has its own Recorder, so frames sent into the outage (transport
  errors) are counted in metric `pump`, not the stock no-5xx check. Fault
  `of-writer-holds-batches-3s` (a writer that waits instead of flushing as soon as work exists).
- `2026-10-25-creator-earnings-of-truth`: Dashboard and Creator reports money against
  OnlyFans Statistics. `seed/earnings` writes OF's daily net per Creator for
  `--set history_days=` (130) and the ledger rows the DB caught (a trickle before the
  Creator was connected `--set connected_days=` (9) ago, most since, some today).
  Before the history job: API checks and, with UI, the Dashboard (This month) and
  Creator reports (default Last 30 days) screenshots, capturing current/prior reads before navigation
  and checking the rendered range; Gross uses the Earnings basis select. Then `--users` owners (`actors/reports`)
  read the reports while `POST /__slop/of-stats-tick` runs job passes until the history
  is in, and again after. Checks: reads per pass bounded, 400 days stored per Creator,
  the last pass reads nothing; before the history, unknown days are reported
  (`history_missing_days`) and growth shows "-"; after, totals by kind, every trend day
  and each Creator's net == OF's complete days + today's ledger, the prior window
  (growth) is OF's with no unknown day, a window older than OF's kept history says its
  days are unknown, Employee sales unchanged, net/gross 0.8; UI totals == API; p95 per
  route vs the budget and the last green run. Every money check reads max(OF, ledger)
  per Creator, UTC day and category. Two seeded disagreements: "DB sale not erased by
  OF zero day" (OF charts $0 on a day the ledger holds a pending $14 PPV message, as on
  app.inflowwww.com 2026-10-21; API and, with UI, Creator reports / Creator performance
  on that day, screenshots `creator-*-zero-day-*`) and a sale at 23:30 UTC-7 read with
  the report zone America/Los_Angeles (on its local day once, not again on OF's next
  UTC day). The fake answers as OF measured 2026-10-25: every asked category, zero or
  not, PPV messages under `chat_messages`, a `total`. Bypasses: OF Statistics faked from
  `of-statistics.json` (0.3 s per read, a guess), the job's timer and boot grace via the
  tick hook, owners go straight to the relay. Chargebacks (the tile in Streams' old slot):
  `seed/earnings` `chargebacks=True` reverses two of each Creator's sales today (one
  `chargedback`, one `refunded`); `chargebacks_api` (the `status=reversed` read == the seeded
  rows' net) and, with UI, `chargebacks_tile_negative` (Dashboard This month, Creator reports
  Last 30 days and both at 390px show minus that net on the err token; screenshots
  `dashboard-month-390`, `creator-reports-7d-390`). Faults: `of-zero-erases-db-sale` (the
  scenario's: OF's day replaces the ledger's, as shipped in f96535be0),
  `reports-ignore-of-earnings` (the ledger-only reports) and `chargebacks-lose-sign` (browser:
  the tiles drop the minus) turn only their checks red.
- `2026-10-25-browserbase-otp-login`: Add creator > Browserbase login when OnlyFans asks
  for a 2FA code. One owner, five logins against `lib/browserbase.py`, every OnlyFans page
  carrying a hidden reCAPTCHA frame and the 2FA page a decoy first form. API: the job stops
  in state `otp` with a live view, a wrong code via `POST /admin/login/remote/{id}/otp` is
  "being checked" (a second code meanwhile is 409), then comes back as rejected as soon as
  the prompt is back (inside `OTP_VERIFY_S`, never a fresh ask) with the job still on the
  prompt, the right code signs in; `accounts` + `user_accounts` rows, `GET /admin/accounts`,
  the session files; 409 for a finished job, 400 for a malformed code or body, never
  echoed. AUTO: a 2FA field that sends its form itself on the last digit: a wrong code is
  rejected (never "couldn't type"), the right one signs in. LATE: a job with an 80 s window
  (the hook's `job_window_s`): a code after its deadline is 404, the expired-job answer, and
  never reaches OnlyFans. With UI, the card (screenshots `card-otp-prompt`,
  `card-otp-pasted`, `card-otp-rejected`, `card-otp-linked`): "1234-5678" pasted from the
  clipboard is the 8-digit code (wrong: rejected on the card), then the right code links
  the account (job status, `user_accounts` row). A phone pass (390x844 touch, one more
  login, `phone-*` screenshots) walks Add creator again: every step up to the 2FA prompt fits 390px (no
  element past either edge) with its primary button in view; Fansly shows its desktop-only line and
  no Done; the right code links the account, its linked screen fitting with Done in view. Also: no status ever says `challenge`
  (and the hidden frame did load); OnlyFans' 2FA field got exactly the submitted codes in
  order, each sent with the 2FA form's own VERIFY button (or by the field itself), the
  decoy never; every Browserbase session released; no code (wrong or right, any login) or
  password in any status, `relay.log` or `next.log`. A flow, not a volume one: `--users`
  and `--scale` change nothing. Bypasses: Browserbase is a local Chromium per session
  behind a fake API (no Browserbase proxies, no captcha solving); the live view is a
  stand-in page of CDP screenshots; OnlyFans is a loopback TLS site (self-signed, Chromium
  told to ignore certificate errors) whose signing chunk is synthetic (the relay derives
  and verifies its rules with the real `of_signer`) and whose page-side signing module is a
  stand-in the login extension's interceptor captures; `CHUNK_URL_TPL` redirected to it;
  the LATE job's window is compressed. Fault `otp-code-never-consumed` (the job never reads
  the code) turns only the code checks (API, AUTO, card and phone) red;
  `--fault=challenge-counts-hidden-frames` (the pre-fix challenge check: any captcha frame
  counts, on screen or not) turns only the "no status says challenge" check red.
- `2026-10-25-session-health-otp`: OnlyFans asks a connected login for a 2FA code (HTTP 400,
  code 101, `payload.otpState`). Real `OFClient`s talk to `lib/of_wire.py` (`OF_WIRE`), 5
  Agencies and 20 Creators (each with a healthy `account_health` row from an earlier,
  recovered episode, by SQL), and every Creator's real WS pump runs on the fake's socket
  (`/__slop/pump-supervise` after each tick); `--users` operators each schedule sends (`POST
  /api/of/v2/scheduled-sends`, due at once) for their Agency's Creators, round-robin, and
  `/__slop/automation-tick` drains them. Phase A: every pump connected, every send delivered.
  Then OF asks Creators 3 (Agency 0, the UI owner's), 5 and 9 (Agency 1) and a fourth Agency 1
  Creator with no automations (the reader) for a code, and ends the three's sockets: their
  pumps reconnect through `/users/me` while 12 concurrent inbox reads each (`GET
  /api/of/v2/chats`, half in one burst at the flip, half spread over the pump's 1 s
  reconnect) meet the same 101; Creator 5 sends all 12 at the flip and OF holds its first 8 (its
  client's signed slots; 0.4 s, then 1.4 s), so the rest wait for a slot when the first 400 evicts
  that client and most are refused as retired (3-4 of the 4: one may take a freed slot before the
  eviction; each refused GET re-runs once on the current client), before its
  pump's reconnect; the reader's
  socket stays up, so only its one inbox read can flag it. Phase B schedules a second round
  once all four are flagged, for at least 20 s after the flip. Phase C: OF takes the logins
  again and each owner re-captures each Creator through the real `POST
  /admin/session/bootstrap` (paste-curl: a signed `/users/me` curl under the synthetic signing
  material, whose chunk the fake serves). Checks: `account_health` holds exactly those four,
  reason `otp_required`; one `session_dead` notification per owner per 2FA Creator though
  many callers met the 101 at once, its `href` opening Browserbase login, no other owner
  notified (DB and `GET /admin/agency-notifications`); each affected owner's `/events`
  carried the notification and the pause, no other owner's did; every concurrent read
  answered 502 with OF's 400, and (its own check) at least one of Creator 5's was first refused as
  retired (relay log `type=OFSessionRetired`: the race happened, so the reads check is not green by
  luck); the reader is flagged by its read alone (`via=proxy` in the
  relay log, no automation rows); per 2FA Creator at most five `/users/me` over the window (the
  pump's 1 + 3 retries, the probe's), no reconnect, its pump exited within 2 s of its last `/users/me`
  and stayed parked through the supervisor passes, and (its own check) the retries each at least its
  backoff (2, 4, 8 s, less 0.5) after the last; after detection a 2FA Creator runs nothing (no
  run row, no send, no OF call but `/users/me`, the pump's and the probe's) and its sends stay pending; every
  healthy Creator's send reached OF once, in fire-time order (among sends already
  scheduled when its previous send went out: operators post while ticks drain), with its
  outbound row;
  untouched Agencies deliver everything; `/admin/accounts` shows each owner its 2FA Creators
  paused. Recovery: every bootstrap 200 and every flag cleared; every parked send reached OF
  exactly once in fire-time order with its outbound row; no second notification; each pump
  reconnected and runs. Budgets per phase (the tick's p95 includes the real 11 s per-account
  write spacing). The reads' 502s go to their own recorder (declared: they are the expected
  answer, checked, not the stock no-5xx check's), and so are `RELAY_ENV`
  `ACCOUNT_LANE_TOTAL=12` (default 5: the per-account lane above the client's 8 signed slots, so
  Creator 5's burst queues on the slots, not in the lane) and the fake's `hold` on its first 8
  inbox reads. With UI: the bell's Agency row "<Creator>
  needs a 2FA code" (screenshot `trigger-bell-2fa-row`) closes the bell and opens Creators
  with the Link creator modal's Browserbase login section focused, and the row is read
  (`settled-browserbase-login`); the Creator's row shows "automations paused" naming
  Browserbase login (`settled-creators-badge`); a UI step that cannot complete is that
  check's FAIL with a `failed-ui-step-N` picture. The owner's notification has no external
  channel (no email, Telegram or push exists in `service/`): its wire is `/events` plus the
  feed, both checked. Fault `otp-state-not-session-dead` (the classifier's 101 branch off)
  turns red the health, notification, `/events`, reader, WS pump, pause and `/admin/accounts`
  checks and the three UI checks. Fault `session-dead-claim-not-atomic` (the read-then-write
  flip, under which a Creator's simultaneous callers each notify) turns red the
  notification and `/events` checks. Fault `retired-read-not-rerun` (`_proxy` blind to a client
  evicted under a call: no GET re-run on the current one, and every 101 evicts whichever client
  is pooled) turns red the concurrent-reads check (2FA Creators' retired reads, Creator 5's at least: 502 with upstream 500
  "signed session retired"); the race check stays green under it (the refusal still happens).
  Phase D (the pump supervisor, `service/pump_reconcile.py`): OnlyFans asks one healthy
  Creator for a code and ends its socket; once it is flagged and its pump exited, OnlyFans lets
  it back in with no re-capture, one tick's recovery probe clears the flag, and the supervisor
  pass right after must show its pump running and the fake see the socket reconnect (the probe
  restarts nothing, so only `reconcile`'s Restart can). Faults in `lib/pump_faults.py`:
  `reconcile-never-restarts` (the pass drops every Restart) turns red only the probe-recovery
  check; `reconcile-ignores-parked` (the pass blind to the dead-session flag) only the WS pump
  check. Under `otp-state-not-session-dead` nothing is flagged, so the probe-recovery check goes
  red too, and the race check (nothing is evicted, so nothing is refused): both shown as noise,
  not that fault's targets.
  Phase E: a healthy Creator's `latest.json` is moved aside (declared: no endpoint loses a session
  and leaves the pump up), so the next pass must Stop its running pump and the socket closes; its
  session back, `/__slop/pump-crash` (`lib/pump_relay.py`) makes its pump crash-loop under 1 s
  passes, and each restart must come its backoff (0, then 15 s, +<= 2 s) after the exit, exactly 2
  in 25 s. Faults `reconcile-never-stops` (the pass drops every Stop) and
  `supervisor-ignores-backoff` (`pump_reconcile.restart_backoff` at 0: every Restart at once)
  target the Stop check and the backoff check (`lib/pump_faults.py`).
  The pump's reconnect rules (1 s doubling to 30 s, give up on a dead session) are the pure
  `service/of_ws_decide.decide` since 2026-10-30; this is the only scenario that runs the real
  of_ws pump (the DM-flood and failover scenarios inject frames past it, `/__slop/of-ws-frame`).
  Fault `of-ws-dead-session-keeps-reconnecting` (`lib/of_ws_faults.py`: decide blind to the
  classifier, so a 2FA Creator's pump re-reads /users/me forever) turns red the WS pump check;
  `of-ws-dead-gives-up-first` (the pre-Q2 rule: decide gives up on the first dead answer, no retry)
  only the retries check.
  Alongside from phase A, OnlyFans ends one more healthy Creator's socket 3 times (backoff 1, 2, 4 s), lets it
  stay up 60 s (`RESET_AFTER_S`) and ends it again: it must reconnect within 2 s, its backoff started over. Fault
  `of-ws-backoff-never-resets` (`lib/egress_faults.py`: decide() deaf to `Failed.up_s`, the gap is 8 s) targets
  only that check.
- `2026-10-26-runtime-switches`: Settings > System > Runtime switches, the master flipping
  the relay's env kill switches and caps (`service/runtime_switches.py`). Storm: `--users`
  concurrent `PUT /admin/system/switches/{env}` with the founder admin password (the stack's
  `ADMIN_PASSWORD`), half W7_WEBHOOK_DISPATCH_DISABLED (true / false mixed), half
  SMART_LIST_MAX_ACTIVE (1..50); checks every PUT 200, the relay's cache (GET's override and
  effective value) equal to the stored `runtime_switches` row, one `actions` audit row per
  200, the cap reaching `GET /admin/smart-lists` and refusing the activation past it (cap =
  active + 2: 200, 200, 409), and clear leaving no row. Then W7 from the UI (password typed,
  the row's toggle on, then off again, which clears the override; the same PUTs with `--no-ui`): fans of Creator 0 DM it through the hook,
  no dispatch job while it is on, exactly one per fan once cleared, every DM in its thread.
  Screenshots switches-before, switch-w7-on, switch-w7-cleared. Budget: PUT p95 under the
  storm, p95 vs the last green run. Bypasses: the master role is `users.is_admin` set by SQL
  (operators set it so; no API), Creator 0's webhook config and its enabled
  `welcome_chatter_for_info` rule are SQL rows, and a dispatch is counted as its pending
  `scheduled_jobs` row (no supervisor runs in a slop stack). Fault
  `runtime-switch-env-bypass` (`_global_kill_switch` reads the env directly) turns only the
  "no dispatch while on" check red. Then, W7 cleared, the same-fan burst: fans of Creator 0 each send 2 DMs
  back to back (`fan_dm.say`), plus fans on a short and a far per-fan cooldown (SQL): every burst and
  short-cooldown fan exactly one dispatch job, the short one's due at its cooldown end, a far one none (INFRA
  unless the same-fan gap p50 is under the fault's hold). Faults (`lib/w7_faults.py`): `w7-dispatch-unserialized`
  (the per-fan serial bypassed, its race made deterministic) and `w7-dedup-ignored` (the pending-job read
  ignored), each targeting only the burst check.
- `2026-10-26-fan-list-chips`: Messages Pro's Fan List after ADR-0003's 2026-10-26
  amendment (UI only, `agency_inbox`). Per Creator, fans DM and tip through the hook (serial
  per Creator), then a chatter opens unread chats without replying (`POST .../mark-read`), so
  they are read and owed. The owner, in Chromium at 1470x915 (a 400px pane), checks the chips
  on screen in order (All, Owe reply, Pinned, Unread, With Tips, the pinned lists, Priority)
  with no "+" and no "✎ Lists"; the Unread and Owe reply counts equal those of the chats the
  Fan List loaded, Owe reply's in amber whether or not it is on; Owe reply lists exactly the
  owed chats, and owe dots show only while it is on; an extra sort turns the sort button blue,
  names it and moves the menu's ✓, with unread rows first; the choice is in localStorage
  (`chatterly:chat-sort-mode`) and survives a reload; the pencil ("Edit filter chips") always
  shows and opens the chip editor, where a pin is one write
  that adds the list's chip; the filter row keeps one line at 400px and the sort menu opens
  inside the pane under its button; no console error and no 5xx from the app or relay. It also shoots 2x crops and the 320px phone view. Bypasses: OF's `/chats` is answered
  in the browser from the relay's own view (`/admin/chats/recent` plus each thread's last
  message); OF's chat lists (`GET /chats/folders`) and the pin write (`PATCH
  /lists/{id}/pin-chat`) are faked at the browser's wire; failed loads of URLs the harness
  aborts or answers 404 (the screen bundles, `ui.screen_bundle_404`: `page.slop["offhost_aborted"]`, which includes
  those same-host bundle 404s as well as offhost aborts) are not
  counted as console errors. Fault `fan-list-owe-reply-last-sort-never-active`
  (a browser init script: Owe reply laid out last, where the "+" sat, and the sort button
  never pressed or blue) turns only the chip-order and sort-active checks red. Search: on one
  Creator the owner types a Fan's name 100 ms a key (a guess at a fast typist); the `/chats`
  requests carrying a `query` (counted at the browser's wire, where `/chats` is answered) must
  be exactly one, for the box's text, and the rows its matches (screenshots of the typed box
  and the settled list). Fault `fan-search-every-keystroke` (`browser=`: FanList's debounce
  timer at 0 ms, as before 2026-10-28) turns only the search check red.
  The ranked inbox at volume (also `--no-ui`): per Creator and for the All Models union, the app's own
  `sortFanRows` + `chipCounts` (`fanListSort.ts`, in node through `lib/app_ts.py` + `lib/fan_list_ts.mjs`) over
  the relay's view, on a spend map drawn from `--seed` (declared: the Fan List's OF spend batch is held at the
  browser's wire): `FL_SORT_KEEPS_ALL` (every mode lists each chat once, Newest first untouched),
  `FL_SORT_TIERS` (Amount spent, Spend + unread on top, Spend + recency), `FL_COUNTS` (the chip counts are the
  view's own tally); then `--users` owners arrive open loop (`OWNER_RATE` a second) and read the view
  (`/admin/chats/recent`, then `/admin/messages` of `OWNER_THREADS` chats): no non-2xx, p95 per route within its
  budget and vs the last green run. Faults (`lib/fan_list_faults.py`, client side, node too):
  `fan-list-owed-tier-lost` (a read owed chat drops to the idle tier; targets `FL_SORT_TIERS`),
  `fan-list-owe-count-from-unread` (Owe reply counts the unread chats; `FL_COUNTS` and the UI Owe reply count
  check), `screen-reads-unreserved` (browser only, `lib/relaySchedule.ts`: a failed screen bundle keeps no
  background slot for the screen's own reads, so the two held money-rail feeds take a Creator's both and its
  `/chats` never goes out; the UI Unread and Owe reply count checks).
- `2026-10-26-mobile-gestures`: the owner on a phone (390x844, `owner_browser(touch=True)`,
  swipes as Chromium touch input via `ui.swipe`, CDP `Input.dispatchTouchEvent`). Dashboard:
  a vertical drag, a swipe from the OS edge zone (x < 24px) and a drag that turns vertical
  then ends sideways open nothing, a swipe right
  from mid-screen opens the nav menu (URL unchanged), a swipe left closes it. Messages Pro:
  no menu swipe; opening a chat adds one same-URL history entry (`useChatBackEntry`), back
  returns to the Fan List still on Messages Pro and a second back leaves; Forward onto
  that entry stays on it (unmarked, no bounce) and the next Forward reaches the later page; a cancelled
  sideways swipe leaves the Thread pinned ("Jumping to latest") and a vertical drag releases
  it; the Thread's swipe right returns to the Fan List through that entry; Fan insights'
  swipe right closes only Fan insights; a reload with a chat open lands on the Fan List with
  no chat entry left. The nav menu as an iOS sheet (`useSwipe` follow, an in-page recorder):
  dragged slowly to 60% and held it springs back; to 80% it closes, unmounted within 350ms of
  the release and within 50ms of going off screen; a 60px flick closes it; a drag to 85%
  flicked back stays open; a real tap during a quick throw's slide (menu still mounted) lands on
  the page, and a tap on a text field during it leaves that field focused (the focus trap let go); the copy a backdrop tap leaves (`useExitGhost`) is not taken for an open dialog,
  so the open swipe made while it is there works. Desktop (1600px, touch input): nothing opens or closes, no history
  entry. No 5xx from the relay. No volume: the sheet budgets are the scenario's constants,
  other settle times are metrics. Bypasses:
  no phone OS, so iOS's / Android's own edge-back is not in the loop (`history.back()` stands
  in for it; the edge-zone check proves only that the page ignores such a touch); `/api/of/*`
  held; each touch carries the finger's own time (CDP `timestamp`, as a digitizer stamps
  it), so a slow CDP round trip does not slow the swipe the page measures. Fault `mobile-chat-no-history-entry` (client: no `pushState` when a chat opens) turns
  only the three checks of that entry red (back, Forward, the Thread swipe through it);
  `mobile-chat-forward-bounce` (Forward onto the entry goes back again) only Forward;
  `mobile-swipe-ignores-turn` (a sideways lock ignores a later vertical move and the scroll)
  only the turned drag; `mobile-sheet-dismisses-at-half` only the 60% drag;
  `mobile-sheet-slow-settle` only the 80% drag's budget; `mobile-sheet-ignores-speed` the
  flick, both taps and the Thread's and Fan insights' quick swipes; `mobile-sheet-velocity-unsigned`
  only the flick back; `mobile-sheet-unmounts-late` only the tap-through; `mobile-sheet-holds-body`
  and `mobile-drawer-traps-focus` (the drawer's Radix layer open until unmount) both taps;
  `mobile-ghost-taken-for-dialog` only the backdrop-tap copy (all in `lib/mobile_faults.py`).
  `thread-pin-sideways-swipe-releases` (`lib/msglist_faults.py`, client: `touchReleases` lets any finger move
  release the auto-pin) only the pinned-Thread check.
- `2026-10-28-scoped-reads-fanout`: the shell's per-Creator scoped reads fired all at once now
  that `app/lib/relay.ts` sends them `cache: "no-store"` (the phone-load work). One Agency, 50
  Creators with captured sessions, OnlyFans on `lib/of_wire.py` (`OF_WIRE`, 400 ms a call,
  `--set of_ms=`). `--users` clients, at most 5 (`--set clients=`; `--users` above 5 still
  runs 5), each its own pool on the owner's session, fire at once on a cold relay `users/me`, the Fan List's first `chats` page
  and `notifications/count` for every Creator; then the relay is restarted and one client
  reads the same set Chrome's old way (each URL Creator after Creator). The checks: every
  call answered 200, each `users/me` is the asked Creator's, OnlyFans saw exactly one call per
  Creator per read in the burst (single-flight), `lib/of_wire.py` saw only signed calls it
  models; per-read p95 (recorder stages `burst` / `serial`) and per-client wall in
  `metrics.json`; budget: burst p95 vs the last green run. The cap of 5 hides a measured relay
  cliff between 10 and 20 cold clients: 10 pass
  (`20261028T072716Z-2026-10-28-scoped-reads-fanout-c663`), 20 leave 1725-2045 of 3000 reads
  past the client's 30 s timeout (`…-0f18`, `…-d1a7`, and `…-6729` started on a quiet host),
  in the relay's threads and DB pool, not OnlyFans (single-flight held); `--set clients=20`
  reproduces it. Even at 5 every read waits in the DB pool (p95 1 s of the ~2 s read p95).
  `--scale` does not change this scenario (the reads never touch the seeded fans). Bypasses: the clients are httpx pools with every request in
  flight (HTTP/2's shape, the worst case), not browsers; OF's chat list and bell are empty;
  the 400 ms is a guess at OF behind a residential proxy. Fault
  `relay-cache-no-single-flight` (each relay_cache miss its own lock) turns only the
  single-flight check red. Write scope (`lib/scope_faults.py`): an owner send with no X-Account-Id on this
  multi-Creator Agency is a 400 `account_required` OF never sees; fault `write-scope-falls-back-active` (the
  active-Creator fallback back) targets only that check.
- `2026-10-28-dead-proxy-interactive-reads`: a Creator's proxy (`lib/proxy_wire.py`) dies
  while people read 5 Creators through it: interactive reads 502 within 1500 ms after 2
  tries, background reads keep the 5-try retry, only the latter count toward bad and no
  confirm probe runs inside the blip. Before the death, 5 more Creators' first reads while the harness rewrites
  `proxies.json` in place in a loop: every client built names the proxy, none direct. Checks, bypasses and faults
  (`interactive-reads-full-proxy-retry`, `interactive-failures-counted`,
  `relay-cache-failure-not-shared`, `proxies-torn-read-goes-direct` (`lib/egress_faults.py`: a torn read is an
  empty registry again; only the torn-registry check)): the scenario's docstring.
- `2026-10-28-proxy-failover`: an Inflowwww pool proxy dies under 12 bound Creators
  (docs/adr/0030): surfaced, confirmed, its Creators moved to a healthy pool proxy within
  30 s (`PROXY_RECHECK_S=2`), a login during the outage bound once to a healthy one, no
  send duplicated; revived, it takes the next Creator; all dead, nobody moves and a login
  is still saved and bound. Checks, timeline, bypasses and faults
  (`proxy-failover-never-moves`, `proxy-recheck-never-runs`,
  `pool-assign-drops-unanswered-login`): the scenario's docstring. The pool is two failover tiers
  (`w0,w1,|,w2`, 2026-11-07): new logins bind to tier 0 only; `pool-failover-ignores-tiers` (one tier again) targets the bind and tier checks.
  The rules are `service/proxy_health_decide.decide` since 2026-10-30; fault
  `proxy-decide-recheck-answer-ignored` breaks that function itself (relay side). The watcher claim hand-off
  (`lib/faults.py`): `proxy-watch-claim-released-late` (the claim released after the watcher returns) targets the
  re-watch and pool-wide outage checks, `proxy-recheck-unwatches-at-threshold` (the recheck phase's old not-bad
  exit) only the recheck-gap check. Since 2026-11-06 the confirm and rechecks GET OF's API host (`robots.txt`) with no
  account or cookie (`proxy_probe.probe_of`, seen by `lib/of_wire.py`); `proxy-confirm-probes-trace` (back to the
  Cloudflare trace) targets only that check. The Test button's probes (ok = probe_of, ip = trace) are never counted (a click
  leaves a bad proxy bad): the recheck-gap stage counts its Creator's sends instead.
- `2026-11-05-proxy-refusals`: a flapping proxy (prod 2026-11: alive, the provider refusing ~a third of
  CONNECTs): one of 3 `lib/proxy_wire.py` pool proxies and the owner's custom one (4 Creators) refuse
  `refuse_share` (0.3) of CONNECTs while 200 people read and send; the rate shows on `GET /admin/proxies`
  (the share alone to an Agency's owner, within the share's binomial band over the fake's CONNECTs) and as "refusing N%
  (10 min)" in the Proxies table; at the relay's
  own defaults (flap knob `PROXY_FLAP_BAD_PCT` 20, window 600 s, on since 2026-11-05; no knob env, only
  `PROXY_RECHECK_S=2`) the pool one goes bad, its 2 Creators move, nothing lost, then it is standby and
  nobody moves back (once its window drains: ~15 min, the stay rule has no recency since 2026-11-08); the
  custom one stays bad through 60 s at 16 % (never flips, badge "proxy refusing") and clears once refusals
  stop and its window drains (up to 10 min). The off switch (`PROXY_FLAP_BAD_PCT=0`):
  `case_flap_knob_on_by_default_zero_turns_it_off`. Faults (`lib/proxy_refusals_faults.py`):
  `flap-knob-ignored` (default `--break`), `refusal-window-blind`; checks, budgets, bypasses: the docstring.
- `2026-10-28-dashboard-load`: the owner opens the Dashboard on a phone ~190 ms from the
  host (production build behind `lib/wan.py`, OnlyFans on `lib/of_wire.py`): Total
  earnings paints from the saved snapshot before any answer and never waits on OF, the
  session-less Creator reads no OF (Dashboard, Creator reports) and has no Per-model card
  there (reports hide disconnected models) while live cards read OF); the Dashboard and Messages Pro paint their frame
  (skeleton) from the server's HTML before the app's first relay read; the page sweep opens
  every signed-in page with its relay reads held: placeholder bars, never blank, a spinner,
  "Loading…" or an empty state before the first data. Checks (incl. the saved-Total,
  offline-card, frame and sweep checks), budgets, bypasses and faults
  (`dashboard-total-waits-of-reads`, `dashboard-total-not-saved`,
  `dashboard-offline-creator-reads-of`, `boot-skeleton-not-drawn`,
  `page-placeholders-not-drawn`): the scenario's docstring.
- `2026-10-29-state-reducers`: the six reducers of docs/reducer-scan.md Tier 1 on the real UI
  (one plain owner, 1440x900, `agency_inbox`; a second Agency's owner, made master by SQL, runs /admin/manage): a FREE template after a PAID one empties the mass
  composer's price and lock and keeps a picked GIF (the queue body's `giphy_id`, OF's wire `giphyId`; Giphy's
  trending list answered at the browser's wire), Broadcast's disabled reasons and its queue body through the relay
  to OF's wire (`OF_WIRE`) with a `mass_runs` row, the all-models switch resetting the whole
  audience (Smart List picks included) and fanning out one send per model; the post
  composer's all-models clearing a typed price, each post reaching OF's wire free; a
  vault-duplicates strictness change dropping
  the armed "Yes, remove them" and the next Yes sending exactly the ids ticked at confirm (the
  hide answered at the browser's wire); /group's BroadcastChannel add-acks; a Nudge
  edit typed during a save surviving its refetch, and a save landing after a Creator switch
  (no "Saved" on the other, the saved value back on the first), and on a 390x844 phone its Preview time presets inside
  the dialog; Add new proxy on a 390x844 phone (/creators/proxy: no sideways scroll, every field inside the dialog,
  Cancel adds nothing, fault `add-proxy-row-overflows`); /admin/manage's "(0 of N)" on an empty key
  roster, "filter off" (never "(N of N)") on a failed one, and a failed first /admin/users load
  shown as an error (no skeleton, no "No users"), and a non-master's open by URL drawing one "master account
  required" line with no master-only read fired; Tier 2's Auto-reply form: every field edited, saved, reloaded, and the GET holding it; a
  Human style box toggled during its save kept; the shared audience reducer: Priority mass's 'Post as' switch dropping the old
  Creator's lists and excluding the new one's pre-ticked MASSDMEXCLUDE (POST and run row), the funnel Start panel's MASSDMEXCLUDE pre-tick (Start
  disabled until it lands) and its reset on a Creator switch (queue POST). Vault Pro's folder rail (`vaultFolderOrder.ts`): Customize order drags, Cancel, Done's
  `/admin/vault-ai/of-folders/sort` and the order after a reload, OnlyFans on `lib/of_wire.py`
  (`OF_WIRE`, one Creator with a captured session; the fake keeps the sorted `customOrder`). Auto Post's
  premade composer (`premadeRows.ts`): one post, variants added and removed in the rule popup, Create's
  `/admin/automation-rules` posts[] and the stored rule. Also: /group's full-tab and burst add-acks;
  the post composer's retry after one model's 500 (only that model again); fields typed during the
  Auto-reply / Get to know fans saves (`lib/hold.py`); Nudge's switch to a Creator whose config fails;
  tracking links' and auto-follow details' filters back to page 1 (`pagedFilters.ts`); the vault rail's
  quick reload and sort label; a 2-batch duplicates hide failing on its second batch; the Fan List's
  "Load more", a page in flight across a Creator switch and the warm-up refetch on return.
  Checks, bypasses and faults
  (`free-template-keeps-price`, `template-clears-picked-gifs`, `mass-broadcast-ignores-invalid`, `mass-reset-keeps-smart-pick`,
  `dupes-threshold-keeps-confirm`, `nudge-hydrate-overwrites`, `nudge-save-ok-any-account`,
  `admin-failed-roster-reads-count`, `admin-users-failed-keeps-skeleton`, `admin-manage-ungated`,
  `autoreply-payload-drops-field`, `autoreply-style-save-wipes-edits`,
  `audience-setaccount-keeps-lists`, `funnel-panel-unkeyed`, `funnel-start-before-seed`,
  `move-folder-off-by-one`, `rowToItem-drops-price`,
  `group-full-add-acks-ok`, `post-retry-reposts-all`, `style-saved-ignores-edits`,
  `inflight-edit-shows-saved`, `nudge-switch-keeps-verdict`, `paged-filter-keeps-page`,
  `vault-order-not-saved-for-reload`, `vault-sort-label-not-read`, `dupes-later-batch-fail-throws`,
  `fanlist-load-more-click-no-op`, `fanlist-switch-drops-next-page`, `warmup-refetch-drops-next-page`,
  `warmup-skips-paged-list`, in `lib/reducers_faults.py`): the scenario's docstring. Session (Non-React #5, `app/contexts/userSessionReducer.ts`): a
  focus whose /auth/me fails on the network keeps the signed-in page, a 401 signs out (the
  relay session untouched), a reload whose /auth/me fails shows the retry screen (snapshot kept);
  fault `revalidate-neterror-signs-out`. Clock records (Employee reports > Clocked hours > Edit,
  `app/components/stats/recordEditor.ts`): a clock out before the clock in is refused inline with
  no PATCH and the `clock_events` row unchanged; a valid edit PATCHes only `out_utc` (2xx) and the
  row holds it; fault `clock-out-before-in-allowed`. Smart list editor (Tier 2,
  `app/components/growth/smartListEditorState.ts`): a rule edit drops the previewed count, a
  one-bound or inverted `between` cannot save (no row), a full one saves; faults
  `smartlist-edit-keeps-preview`, `smartlist-between-unchecked`. Fan List (`fanListPaging.ts`, useChatList's placeholder):
  a Creator tab switch while the old Creator's next page is held at the wire never shows an old
  Creator row (every frame sampled), and the settled list is the new Creator's; fault
  `fanlist-placeholder-crosses-creators`. Bell (`notificationBellReducer.ts`): 3 DMs through the
  hook badge 3, opening the bell clears it; SQL-seeded agency rows (`seed/agency_notifications.py`),
  the Agency tab's "Mark all read" POSTs read-all 2xx and sets every row's `read_at`, badge gone;
  fault `bell-open-keeps-badge`. Vault Pro's manager (Tier 2, `vaultBrowseReducer.ts`,
  `vaultItemEditorReducer.ts`): a type switch keeps the ticks, a tag chip drops them, "abc" as a price is no $0 (the PATCH
  carries only the description), a Re-describe (answered at the browser's wire) shows on an untouched
  editor and keeps typed text; the vault picker's hover (`app/hooks/useHoverPreview.ts`): a failed
  storyboard frame 0 drops the shimmer and countdown; faults `vault-view-keeps-ticks`,
  `vault-letters-price-zero`, `redescribe-keeps-old-text`, `redescribe-overwrites-edit`,
  `picker-shimmer-stuck`. The Fan drawer's hover (same hook) SKIPs: its reads are held.
  Scripts (`scriptsPageState.ts`, Growth > Scripts): a page-only tag
  renamed after a refetch under the open prompt gave it a script goes to the relabel route, and a Remove
  from tag unchecks only once answered 200 (a 500 keeps the ticks); faults
  `scripts-rename-stale-prompt`, `scripts-remove-unchecks-on-failure`. Then two Creator switches on the creator
  column, each from a Remove answered 500, settled and in flight (the POST held at the browser's wire): neither
  Creator shows the error, back mid-flight the row is still busy, a 500 landing while away shows nowhere, one POST
  (`SCRIPTS_SWITCH_CLEARS`); faults
  `scripts-switch-keeps-error`, `scripts-stale-run-fail`, `scripts-switch-frees-busy`.
  Refused schedule after a chat switch (`app/components/chat/refusedOffers.ts`):
  a paid, tagged schedule refused (400 at the wire) once the owner is in another Fan's chat shows its
  notice there; Restore in its own chat brings the whole draft back and it schedules through the relay
  (one `scheduled_jobs` row); fault `refused-schedule-lost-on-switch`.
  Mass messages tab bulk unsend (`massUnsendRules.ts` `bulkTargets`; Creators 0 and 1's cached broadcasts by SQL,
  `seed/mass_broadcast_cache.py`, `--unsend_copies=` of each kind, SCALES `state_reducers_unsend_copies`):
  "Unsend free text >4h" with Creator 0's chip on unsends exactly Creator 0's matching rows (browser DELETEs,
  OF's wire, `is_canceled`); fault `bulk-unsend-picks-unselected`
  (`lib/mass_unsend_faults.py`). Chat PPV send (`Composer.tsx` `submit`): vault media, an upload, price, lock and 2
  GIFs reach OF as one send with the first GIF, the trailing GIF only after the upload settles; fault
  `trailing-gif-before-upload` (`lib/composer_faults.py`). Nudge A -> B -> A while A's save is in flight never
  hydrates the pre-save config; fault `nudge-hydrate-stale-cache` (`lib/nudge_faults.py`). Nudge's kept draft
  (`app/lib/pendingDraft.ts`): a tab closed with its Save PUT aborted at the wire reopens with the typed Delay and
  the restored note (`NUDGE_TAB_CLOSED`); one closed after the PUT reached the relay reopens on the stored config,
  the kept draft gone (`NUDGE_ACK_LOST`); faults `nudge-draft-not-stashed` (`NUDGE_TAB_CLOSED`),
  `nudge-draft-kept-after-ack` (both). Each targets only its
  own check. Mass fan-out at volume (`lib/fanout_ts.mjs` via `lib/app_ts.py`, also `--no-ui`): `--users`
  operators' all-models Broadcasts over every Creator, each its own text, one Creator's OF queue refusing 400
  (surely unsent), a mid-round edit and Start over refused, then a twin pair (one 200, one 409); faults (`lib/reducers_faults.py`) `fanout-content-unlocked` (never locks: the Mass partial
  and retry, Post lock and volume checks), `fanout-inflight-unlocked` and `fanout-startover-in-flight` (only the
  volume check), `mass-retry-resends-all` (the Mass retry and volume checks).
- `2026-10-30-session-relay-outage`: the auth session across a real relay outage
  (`app/contexts/userSessionReducer.ts`, 0357a072c; one owner, 1440x900, `agency_inbox`): signs
  in through the sign-in form; relay SIGKILLed (`crash_relay`), a focus + visibilitychange
  keeps the shell (Next's proxy answers /auth/me 500); relay restarted (`start_relay`), a focus
  revalidates 200; relay killed, a reload shows the retry screen `[data-auth-unreachable]`,
  never the sign-in form, and a focus there sends nothing; relay back, Retry signs in; a
  `POST /auth/logout` then a focus puts the sign-in form back. Side effects: the browser's own
  GET /auth/me and the localStorage snapshot. No volume, no budget (timings as `ms_*`
  metrics). Then a 403 from the blocking proxy (the browser's /auth/me answered 403 at the wire): the sign-in form
  with the "Proxy blocked (403)" banner, also at 390x844, the typed username kept across a failed Retry, Retry once
  lifted signs in (`BLOCKED_LOGIN`); and a silent relay (/auth/me and /chatter/me held at the wire): the form with
  the "Relay not answering" banner within `ME_SLOW_MS` + slack, not at the 15 s abort, kept through a late `null`
  and a late user answer while /chatter/me stays held (`HUNG_LOGIN`). The proxy and the silent relay sit on the leg
  to the relay that the Next server's inline-boot reads take too, so both are put on those reads as well
  (`lib/screen_bundle_relay.py` `POST /__slop/server-wire {path, mode: 403|"hold"|null}`). Bypasses and screenshots: the scenario's
  docstring. Faults (`lib/session_faults.py`, client side): `outage-revalidate-signs-out` (the scenario's),
  `outage-boot-signs-out`, `auth-403-as-unreachable` (`BLOCKED_LOGIN`), `auth-me-waits-15s`,
  `gate-waits-chatter-probe` and `late-answer-drops-form` (each `HUNG_LOGIN`).
- `2026-10-30-employees-management`: Manage employees on the real UI (one owner, 1440x900,
  `agency_inbox`; groups and logins through the real routes, a second Agency's login for "Existing
  login", Creator 0's folder list as one SQL `vault_response_cache` row served by the relay): each of
  the five modals opens as exactly one dialog and Edit replaces an open Set role; Add in each sign-in
  mode (create login, existing login, invite link shown) with its wire call; Edit (name, role,
  group); Access limits (limit models, one Creator toggled, a folder limit) saved, "Saved.", and
  edits typed while a save is in flight survive its refetch without a "Saved." beside them; a partial save (folders
  half refused) says which half failed and refetches; Add on a 390x844 phone: the sign-in control inside the
  dialog, every option reachable, Existing login switches the form. Side effects through GET
  /admin/employees, /admin/settings/roles, /admin/chatters/invites and the editor's access GET
  (`employees-api.json`). Checks, bypasses and faults (`employee-access-drops-folders`,
  `employee-access-saved-beside-unsaved-edit`, `employee-access-partial-not-invalidated`): the
  scenario's docstring.
- `2026-11-04-creator-avatars`: Manage creators' OF avatars (AE: the default Creator's picture on every
  row). `agency_inbox`, UI only; the fake OF's `me()` (`of-me.json` `avatars`, `answer_as`) answers half the
  non-default Creators with the default Creator's body. Checks: no row shows another Creator's picture,
  every Creator answered as itself shows its own (all distinct), rows == /admin/accounts. Fault
  `avatar-keeps-other-creators-body` (`lib/creator_avatars_faults.py`, client: the identity guard reverted).
- `2026-11-05-clicks-first`: the owner's iPhone 250 ms from the host (production build behind `lib/wan.py`, LTE
  throttling, OnlyFans on `lib/of_wire.py`, 13 Creators): Dashboard and Messages Pro settled time and request
  counts per visit; no Creator (but the tapped one) with more than 2 background OF reads on the wire (the per-Creator lane in
  `app/lib/relaySchedule.ts`);
  Creator reports extras (the cards' home since #374): a reload paints every Per-model card's fan count
  from the saved snapshot; leaving those extras mid-load drops their queued reads; a tapped Thread paints within budget while the other Creators' chat lists load (relay
  restarted, snapshot stale). Screen bundles (`app/lib/screenBundle.ts`): dash-first / mp-first send 0
  per-Creator OF reads, one bundle each; reports-first does likewise from extras activation. reports-snapshot
  ages Date +31 min and holds fan-count replies on the bundle fallback path; reports-slow (+62 min, Creator 0's OF +3 s > the 2 s deadline)
  keeps every card's saved count, 1 bundle + 1 follow-up, the late read in the relay's cache; reports-snapshot / reports-leave / mp-click-N
  take the per-Creator path on purpose (bundles 404 by page route). Document entry keeps Messages Pro
  bundle ordering and Dashboard Applied settings timing; each Dashboard visit's card bundle (its
  Per-model cards, back since #586) is the page's own, one, after the Applied settings answer (no boot guess).
  Faults (`lib/clicks_first_faults.py`: `relay-scheduler-bypassed`, `badge-keys-unpersisted`, `screen-bundle-unused`:
  its dash-first / mp-first are the per-Creator "before"; `screen-bundle-after-probe`: both held behind /auth/me at the
  page's fetch), budget, bypasses: the scenario's docstring. Legs kept in files of their own
  (`lib/clicks_first_<leg>_leg.py`) are found by glob; each defines its marks, visit and check.
- `2026-11-05-relay-admission` (no UI, `OF_WIRE`, volume): nothing a person taps waits behind background reads.
  `--users` chatters (real logins, 13 of the Agency's 50 Creators each) tap open fan / send / users/me once per
  Creator, first quiet, then while each keeps 4 background chat-list reads in flight per Creator (OF answers
  those in 1.5 s, `route_s`). Tap p95 under the flood <= 2x quiet + 100 ms (a fault: 10-30 s); `threads_waiting_background` 0 in
  every lane-stats sample (background reads wait for their lane on the loop, not in a worker thread);
  `bg_in_flight_peak` <= 2 per Creator; a user read of a key a background read holds in flight (`hold` 3 s)
  answers < 1 s; every read and tap answered, one OF call per background read and per send. Faults
  (`lib/relay_admission_faults.py`): `admission-in-thread` (default `--break`; background reads take their worker
  thread first: targets tap p95 + thread-wait), `coalesce-ignores-priority` (one priority class: targets the probe);
  bypasses: the docstring. Tap limit 2x + 100 ms (was 1.25x + 50): it catches blocking (the faults put tap p95
  at 10-30 s), not shared-host jitter (no-fault flood p95 over runs: all 85-140 ms, send 120-189). The `p95 vs
  last green` budget (1.5x + 100) wants a quiet host: run G with `SLOP_MAX_LOAD=4.5`. Knob `--set
  bg_per_creator=N` (default 4): background reads in flight per (chatter, Creator); 1 = one per Creator in All
  scope, still 26x the lane cap at 200 users. Standard acceptance is medium/120 (6,240 concurrent
  background reads with the default 13 Creators and 4 reads each); explicit medium/200 remains a stress option.
  **Historical medium/200 failure** (`--scale=medium --users=200 --no-ui --set bg_per_creator=1`, evidence
  `20261106T032146Z-2026-11-05-relay-admission-018d`): tap p95 443 -> 2248 ms. Cause: the relay's event loop
  (63% busy before the flood, 74-88% in it) and the SQLite pool (wait p95 75 -> 2000 ms in the ramp, spills),
  from ~4 uncached permission reads per request before lane admission; not lanes (threads_waiting 0, cap held,
  every read answered). At bg_per_creator=4 the pool spills grow the relay past the gate's 1500-thread guard
  (INFRA, `20261106T031827Z-2026-11-05-relay-admission-726b`). The pool bound and early admission
  fixed that resource failure. A later medium/200 run (`20261109T215837Z-2026-11-05-relay-admission-c848`)
  completed all 15,600 taps and wire checks with DB peak eight and zero spills, but flood tap p95 was
  512 ms against 281.4 ms; medium/200 latency remains red and is not the acceptance target.
- `2026-11-05-slow-connections`: the owner's phone far from the host (AE client in Tokyo, 250 ms). 13 Creators
  (`--creators=`), production build behind `lib/wan.py`'s TLS + h2 edge at 0 ms, OF and its CDN faked at the wire;
  per `lib/net.py` profile (all four, or `--net=X`) a cold relay (restarted, /img cache wiped; one untimed warm-up of `/` before the first, so si's dashboard
  does not pay Next's first render) and one fresh phone
  context time dashboard (cold), creators, fan-list,
  thread, vault picker, send and receive (`--users` Fans DM, the opened Fan's frame -> bubble) from trigger to
  settled; `screenshots/<profile>-<flow>-trigger|settled.png`, every request in `net-<profile>.json`. Checks: budgets
  per profile x flow (`BUDGET_MS`, green baseline + max(30 %, 2 RTT, 500 ms load jitter), the run and measured value beside each; names
  carry no number, the ms is in the detail and the table; fan-list judged at ready = rows + the first page's reads,
  its prefetch tail only a column; receive `RECEIVE_MS`, jp / jp-mobile their met `TARGET_MS` (`RECEIVE_LIMIT_MS`); `TARGET_MS` recorded, checked only where a post-fix run met it with that headroom),
  requests per flow (receive's per DM delivered, `REQ_PER_DM`), exactly `--users` Fans per burst (else INFRA), creators by the
  drawer's link, Fan List rows, thread order, vault tiles, /img 200, the send's one OF POST, receive nothing dropped /
  order kept / visible, frame -> /events p95. Only after the original cold flows and Dashboard return,
  Creator reports extras load the cards; after OF cache expiry, a changed count must converge on reopening.
  Card timing starts at extras activation, report document requests remain recorded. `--no-ui`: the relay half of receive. Wire profiles (`--net=jp-lossy`, `--net=jp-lossy-bad`, "Wire mode: packet
  loss"): the same flows and correctness checks over dummynet on the edge's port, budgets from `WIRE_BUDGET_MS` (dashboard-again remains unbudgeted), request p50 / p95 / max per flow recorded (`req_ms`), `net-wire-<profile>.txt` and a `wire RTT
  calibrated` check (TCP connect median vs the profile's RTT). Faults `net-si-budget-forced` and `net-lossy-si-budget-forced`
  (`lib/net_faults.py`: si's budgets on the far CDP profiles or jp-lossy; targets flows measured >= 2x si's; the latter proves the budget check, not loss sensitivity). Service workers are
  blocked (CDP does not throttle sw-images.js's fetches); creators, thread, vault and send start after an untimed 5 s
  network quiet (Next's link prefetch, the Fan List's idle prefetch). `lib/img_relay.py`'s CDN bytes are a decodable 1x1 JPEG padded to size: Chromium
  cancels an image that will not decode after ~1.5 KB, so noise bytes never crossed a capped line in full.
- `2026-11-05-sweep-pacing` (`OF_WIRE`): every Creator's background OF list walks at once (prewarm pass,
  roster crawl, four ledger supervisor passes (backfill, full 7 days, two recent 24 h), a Growth page's claimer
  refresh, a second prewarm pass) against
  a guessed OF 429 limit while `--users` chatters and the Fan List's background name lookups work half the
  Creators. Checks: walk pages spaced >= 1 s per Creator across jobs, a 429 closes the Creator's gate and no OF
  call leaves before its logged cooldown (`of_gate_closed`), a walk page retried once after it (a lookup: a probe
  within 15 s of it), zero 429s
  on a person's reads, the prewarm skips a Creator with a read < 10 s ago and walks it next pass, the Growth
  refresh walks its claimers, the Growth earnings read never waits on a walk, a twice-429'd page fails the
  walk and keeps the mirror, counts match OF, no 5xx and the background lookups' p95 on Creators OF never 429'd,
  `gated_lookups_paced` (lookups on a 429'd Creator: 2xx or the pacer's 503 `upstream_status=timeout`, client waits
  past the 45 s read budget), the person lookups' p95, the ledger's OF calls an hour
  (recent + full walks) within budget, OF's `startDate` honoured and a row 10 h old landed by the recent
  walk; the backfill's marker walk (a 6,000-row cold Creator with a twice-429'd page and its streak at 2, a reactivated one
  with a blank page, resumed by admin `/run`, a reactivated one with a blank FIRST page, a walk with 1,540 rows above its top,
  8 cold Creators on one guessed shared bucket): nothing dropped past OF's offset cap, every row once, lifetime once,
  a stopped walk never complete and stalled, calls bounded incl. disputes, no terminal 429 on the shared bucket, a mid-walk
  row lands, no status-flip burst; then the full walk's persisted watermark (`lib/sweep_pacing_watermark.py`): mixed
  persisted phases, relay SIGKILL + restart on the same DB, only due Creators walk full; a full walk failed on a
  terminal second 429 spends its period, the next period's tick walks full (before them, `lib/sweep_pacing_promo_cap.py`:
  a Creator with 1,300 promotions, no promotion List and a finished mirror past the cap: its Promotions page reads the
  12-page cap once, then fewer pages twice, every row kept, of_promos' memo); last, ledger pages per bound proxy
  (`lib/sweep_pacing_proxy.py`): 6 Creators 2 a fake pool proxy, simultaneous full walks, an ADR-0030 move, again:
  per egress >= 1 s apart, proxies independent, totals unchanged. Faults `sweep-unpaced`,
  `sweep-no-429-retry`, `tx-cadence-300`, `tx-recent-window-ignored`, `tx-recent-startdate-iso`,
  `tx-backfill-offset-walk`, `tx-backfill-complete-on-empty`, `tx-backfill-marker-exclusive`,
  `tx-backfill-lifetime-on-reread`, `tx-backfill-flips-uncapped`, `tx-backfill-uncapped`,
  `tx-backfill-poll-only-complete`, `tx-backfill-poll-every-tick`, `tx-backfill-gap-unread`,
  `tx-backfill-blank-first-page`, `tx-backfill-failure-counted`, `tx-backfill-short-gap-unwalked`, `tx-backfill-crowded`, `tx-backfill-dispute-repolled`,
  `tx-full-watermark-forgotten`, `tx-failed-full-not-stamped`, `tx-full-failure-hidden`, `tx-proxy-pacing-bypassed`,
  `promo-memo-cleared-on-need-ids` (`lib/sweep_pacing_faults.py`).
  Details: the scenario's docstring.
- `2026-11-07-chat-sweep-cadence` (`OF_WIRE`): full chat sweeps (`scrape_chats` `{}`) on
  `service/sweep_cadence.py`'s cadence, not one per relay start. Seeded backlog of duplicate sweeps, 4 relay
  restarts, sweeps run against OF's chat lists. Checks: <= 1 open sweep per Creator, the backlog collapses to
  its oldest, a new one only >= 4 h after the last, none for a deactivated / session-dead Creator; a sweep
  meeting a 429 burst after 3 good chats stops at 5 failed reads, not ok, no `full_sweep` (FAILFAST); a Silent
  mass-only chat costs the sweep one page and no asc page and is left deferred, deep chats with a fan message get
  both ends (DEFER); a deferred chat's first Click read (plain head read or mark-as-read) buys its both-ends
  pages once, a warm (the app's `peek=1` prefetch) buys none, a fan reply frame leaves it unread and buys none
  (nor do warms while unread), every head read still reaches OF (BACKFILL_ON_DEMAND); the Silent chats' history pages,
  sweep plus backfills, stay below the eager cost (DEFER_NET).
  `lib/sweep_cadence_relay.py` (`POST /__slop/sweep-cadence-tick`: one cadence pass in place of its 300 s
  timer). Faults `sweep-enqueued-every-pass`, `failfast-only-before-first-scan`, `history-eager`,
  `no-deferred-trigger` (`lib/sweep_cadence_faults.py`).
  Details: the scenario's docstring.
- `2026-11-07-ingest-health-banner` (`OF_WIRE`, UI): Ingest health's wording of a stopped and a working ledger backfill
  after a real supervisor pass, then settled; screenshots `trigger-stalled-and-working`, `settled`. Fault
  `ingest-banner-raw-status` (`lib/ingest_banner_faults.py`).
- `2026-11-08-consent-required-notice` (`OF_WIRE`, UI, volume): OnlyFans' consent-form demand (NC/AL) as a pinned
  agency notification + shell banner: flagged by a refused media send and by /users/me, undismissable, cleared by
  /users/me approved, an accepted media send and the Creator's removal; `README.notifications.md`.
- `2026-11-08-of-call-counter` (`OF_WIRE`, volume): the OF call counter (`service/of_call_counter.py`): `--users` owners read the Relay's OF-backed
  routes while real ledger walks run (`/__slop/sweep-pacing/run` `tx_cycles`), FakeOF answering a 429 (`throttle`) and 500s (`fail`);
  then SIGTERM with a mass send held at OF and a restart. Checks: `counts_match_wire` (the file beside the DB equals FakeOF's `/api2/`
  calls per method, folded path, Creator, status class), `callers_labelled` (every driven call under its Caller kind:
  `route:`, `walk:`, `auto:`, the WS pumps' `loop:ws-pump`, two composer list mass sends `route:POST /api/of/v2/messages/queue` and no roster page after them; zero `unlabelled`), `survives_restart`, `no_5xx` + p95 vs last green (Creators OF never 429'd), `gated_reads_paced` (the 429'd Creator's reads
  go through the pacer's recovery: 2xx, or its 503 `upstream_status=timeout` refusal, nothing else, at least one 2xx). Fault
  `of-counter-drops-errors` (`lib/faults.py`). Details: the scenario's docstring.
- `2026-11-12-mass-send-no-roster-reads` (`OF_WIRE`, volume): a list-audience mass send reads no OF roster (the
  Audience crawl is deleted; who received a send is assumed from its `audience_filter`): `--users` sends (`fans` +
  `following`, guard ids excluded) through the real automation enqueue (+ the product's claim) and the composer's
  queue route, SPACING_S apart per Creator.
  Checks: `no_roster_reads` (zero subscribers / subscribes calls on the wire from the first send to the end of the
  quiet window), `sends_recorded` (every send a run `ok` with a queue id OF accepted with its text, the guard kept in
  `excluded_users`, one accept per send), `no_5xx_sends`, p95 vs last green, then each leg's
  (`lib/mass_send_no_roster_reads_<leg>_leg.py`). Fault `mass-send-reads-roster` (`no_roster_reads`,
  `lib/faults.py`). Details: the scenario's docstring.
- `2026-11-09-view-lease-purchases-tiers` (`OF_WIRE`, UI, volume): the purchases poll's tiers (phase-01 1a): leased
  and Seller Creators every `PURCHASES_POLL_FAST_S`, Idle ones every `PURCHASES_POLL_SLOW_S` whoever is signed in;
  httpx tabs renew `POST /admin/view-lease` (owner, chatter, All-view), a renewal's Select refresh, sends and
  `scrape_chats` jobs kept; the owner's Creator-tab clicks timed to settled (`--set leg=latency`: that leg alone).
  `lib/view_lease_relay.py` (`POST /__slop/fast-poll` starts the real loop; `GET /__slop/view-lease` reads the
  registry), `of_wire`'s seeded `type=purchases` feed (`FakeOF.purchases`). Its health phase (phase-01 1a, ticket
  21): `of_wire`'s `status` mode answers some Creators' feed 429 (Retry-After, or OF's "allow 1 seconds" body) or
  a plain 401, one Creator's login wants 2FA (Dead session) and is re-captured, an Idle Creator gets 25 purchases
  inside one slow gap (checks `BACKOFF_429`, `UNAUTH_NOT_DEAD`, `DEAD_SILENT`, `DEAD_RESUME`, `FEED_CATCHUP`). Its App-open warm
  leg (ticket 19, first; `--set leg=warm` alone): the owner's browser opens `/settings` with a Creator selected (its
  Select refresh goes first), every other Creator gets one `walk:app_open_warm` purchases read, leased first,
  `APP_OPEN_WARM_GAP_S` apart per proxy (2 `sweep_pacing_proxy` fakes + DIRECT), sends kept meanwhile; a reload onto Messages Pro is `reused` (no read); trigger / settled
  screenshots (checks `WARM_ONCE`, `WARM_STAGGER`). Faults
  `admin-online-all-fast`, `seller-kinds-old`, `all-view-leases-every-creator`, `select-refresh-on-gain-only`,
  `feed-429-ignored`, `dead-still-polled`, `dead-held-in-poll-state`, `feed-no-catchup`, `warm-messages-pro-only`,
  `warm-unstaggered` (`lib/view_lease_faults.py`). A flow's own part in its own files, loaded when present
  (`lib/view_lease_tiers_<leg>_leg.py`, `lib/view_lease_<leg>_faults.py`); shared feed reads
  `lib/view_lease_feed.py`. Details: the scenario's docstring.
- `2026-11-08-auto-mass-one-message` (UI, 390x844 phone): Auto Mass = one message per rule, one popup. New auto mass:
  the message's fields inline (no Compose / Use in rule / second dialog; no list / resend / delay; skip-chatted-with
  chips 1h on; More settings closed) → audience chips + lists → Create: POST body, GET route and row hold the one
  message and its audience; the list row reads it. A seeded audience rule the form holds saves untouched byte for
  byte (AM_ROUNDTRIP); a one-message rule with keys the form can't hold (`excluded_users`, `filters`) opens with the
  Raw JSON notice and saves untouched byte for byte (AM_EDIT_KEEPS); an older 2-message rule opens with the notice.
  FAULT `auto-mass-form-takes-unknown-keys` (`formHoldReason` back to "more than one item": AM_EDIT_KEEPS alone);
  `--fault=auto-mass-online-chip-noop` (AM_AUDIENCE alone), `--fault=auto-mass-skip-chatted-off` (the 1h default
  reverted); all in `lib/auto_mass_faults.py`, client side.
- `2026-11-09-auto-post-one-post` (UI, 390x844 phone): Auto Post = one post per rule, one popup. New auto post: the
  post's fields inline (no Compose / Use in rule / second dialog; no list / delay / repost cycle / More settings;
  preview pool once priced; $12 with no image: Create waits, PPV help) → caption, auto-delete 6h, free → Create: POST
  body, GET route and row hold the one post, no resend / delay key; the list row reads 'Free · caption · deletes
  after 6h'. An older 2-post + repost rule (real POST) opens with the Raw JSON notice. Fault
  `auto-post-legacy-composer` (`lib/auto_post_faults.py`, client: `formHoldReason` always null; AP_LEGACY alone).
- `2026-11-10-ws-pump-evict` (`OF_WIRE`): a proxy edit (`POST /admin/proxies`) evicts every pooled client, OF
  drops every socket: each Creator's real WS pump reconnects on a fresh client (`client_source`) within
  RECONNECT_S, no `signed session retired` in relay.log, a fan DM pushed on the new socket (`push_ws`) lands as
  its messages row. Small 5 / medium 50 Creators. Fault `ws-pump-keeps-evicted-client` (`lib/of_ws_faults.py`).
  Bypasses (sign_rules unreachable in test mode): the scenario's docstring.
- `2026-11-11-bio-pages-public` (volume, UI 390x844 phone): the ported ofl.ink public app on its own port
  (`SIDECARS` declares `bio`: guarded Python script, `BIO_PORT`, health path; Stack allocates the port,
  starts/stops it and records `resources-bio.json`; one shard only). `seed/bio_pages.py` (Profiles, Links with
  `slopdest-` tokens, spare/live/pending domains, 7 days of `bio_daily`); `--users` anonymous fans in an open loop
  (page, Profile JSON, ping, Reveal) plus `abusers`. Checks (`lib/bio_faults.py`): pages/JSON/Reveal == the
  seeder's oracle, no destination in any other answer, bio.log or relay.log, bio_daily counts nothing dropped, the click
  guard refuses only abusers, TLS Ask over real rows, the two ports isolated, concurrent relay redirect clicks and
  fan DMs persist exactly once with no relay database-lock log; UI: the Escape Overlay card (seeded avatar
  backdrop) carries `instagram://extbrowser/` + the page's own URL only for iOS 17+ Instagram with `BIO_ESCAPE_TAP`
  on, no href elsewhere, nothing navigates on load (`bio-escape-card-phone.png`). Faults `bio-click-lost-1-in-20`
  (the scenario's), `bio-reveal-limit-off`, `bio-json-leaks-destination`, `bio-escape-href-off-host`.
- `2026-11-11-bio-pages-editor` (volume, UI): the owner admin API `/admin/bio-pages` on the relay
  with the `bio` sidecar serving its writes (`RELAY_ENV` `BIO_PUBLIC_URL` / `BIO_HEALTH_URL` use `{BIO_PORT}`).
  `seed/bio_pages.py` + 29/30-day `bio_daily` window edges by SQL; a second Agency (real register, pages via its own
  admin session) and a chatter. `editors` owner actors loop create/patch/links/reorder/stock icon/uploads (EXIF JPEG,
  alpha PNG)/deletes; `--users` visitors (`actors/bio_visitor.py`, shared with bio-pages-public); halfway the bio
  process is SIGTERMed (`Stack.stop_sidecar`) and started again. Checks: edits show on the bio port, order == last
  PUT and no visitor JSON drops a link, tenancy 404/403, 30-day stats == SQL, uploads bounded WebP and stale files gone,
  the drain loses no count. UI leg after the load (Growth > Bio pages, the editor): list counts == API,
  create via the dialog, Display name save, two links via the link dialog + move up (cards == preview == API ==
  bio_links == bio port), 390 x 844 phone editor / full-height link dialog / Preview after animations settle, checking
  element right edges and the dialog's scrollable body's scrollWidth against clientWidth, then Open on the bio port with saved name/links (`bio-editor-public.png`); its
  reorder folds into the ORDER check. After the load, BIO_PUBLIC_URLS (PR3-0): every list/P `public_url` is a live
  domain's `https://<d>/` or `BIO_PUBLIC_URL/<username>` (never a pending domain), and it and `<public_url>/<code>`
  serve the page's bootstrap on the bio port with that URL's Host. Faults `bio-admin-reorder-drops-last` (the
  scenario's), `bio-admin-no-owner-filter`, `bio-admin-delete-keeps-files`, `bio-admin-url-ignores-status`.
- `2026-11-05-screen-bundles`: one relay call per screen (`service/screens_api.py`: GET
  /admin/screens/dashboard, /admin/screens/inbox). `one_agency` (50 Creators + neighbour) with
  captured sessions, OF on `lib/of_wire.py` (400 ms a call), each Creator's chat list its seeded Fans
  (at most 30); `--users` clients = up to 10 restricted chatters (real invite, 5 Creators each) + owner
  pools. Stages: dash-cold, dash-warm (3 rounds), scope, inbox-cold, inbox-warm (cursor 0 and 25, 3
  rounds), parity
  (bundle vs the per-Creator routes, 250 bodies), slow (relay restarted, Creator 0's
  OF +10 s, 20 bundles at deadline_ms 4000, then one more once its reads ended), lanes (relay restarted; one inbox
  bundle `focus=` Creator 1 at deadline 300 ms, a user tap on Creator 2 meanwhile, then a second bundle). Checks: every bundle
  complete or `stale` with 504 `bundle_deadline` (cold), complete in warm rounds; at most one OF call
  per Creator per read cold (single-flight); bodies equal the per-Creator routes'; the slow Creator
  never holds the bundle past deadline + 750 ms and its un-cancelled reads warm the cache; a restricted
  chatter naming other Creators, and an owner naming the neighbour's Creator (warm in the relay), get
  404s, no value. All-at-once stages (200 bundles saturate the relay's loop) may answer a Creator
  `stale`; the light stages (10 at once, caches primed by one bundle first: the bell's 30 s TTL has no serve-stale) must be complete. Budget: light-stage bundle
  p95 (`BUDGET_MS`, from the baseline in its docstring) + P95_VS_LAST. Faults (`lib/screens_faults.py`):
  `screen-bundle-waits-slowest` (the scenario's: deadline removed) only the slow-Creator check;
  `screen-bundle-ignores-scope` (`accounts=` trusted, ownership resolver skipped) only the scope check;
  `screen-bundle-user-priority` (inner reads at the caller's priority) only the priority check. Reads queued
  behind BUNDLE_READS at the deadline run on: service/tests/test_screens_api.py (100 inbox reads never queue here).

- `2026-11-05-rich-text-sends`: formatted scripts (OF rich text) saved through the real Scripts route (allow-list
  only in the row, 400 past 6500 plain characters), sent to Fansly fans (`lib/fansly_relay.py`: the relay's real
  `FanslyShimClient` against a loopback Fansly) as the plain text a fan reads, and posted to OnlyFans
  (`lib/of_wire.py`) as their sanitized markup. Fault `fansly-sends-markup` (default `--break`); checks, budgets,
  bypasses: the docstring.
- `2026-11-11-assistant-do-auto-mass` (UI + `OF_WIRE`, desktop 1440x900 and 390x844 phone): the help bot's "Do it
  for me" turns one sentence into an Auto mass. Vault by SQL (`seed/assistant_do_vault.py`: SFW teasers all
  flagged sfw/suggestive, Spicy more sfw but 2 explicit, Unflagged the most photos, none flagged); DeepSeek's
  `help_assistant_do` faked by `lib/assistant_do_relay.py` (the sentence -> a canned intent; the folder, lists, name
  and unsend hours stay the product's). Do it for me card → sentence → plan card → Do it → agent cursor fills
  /growth/auto-mass → Created OFF + the rule's row. Checks: `plan_card_shown`, `folder_is_sfw_teasers`,
  `rule_saved_disabled`, `rule_payload_matches`, `no_send_happened` (OF wire), `no_5xx`. Fault
  `assistant-do-skips-disabled` (`lib/faults.py`, client: doFlows' "Leaving it OFF" step patches nothing;
  `rule_saved_disabled` alone). Bypasses: the docstring.
  Demo video: `slop/run 2026-11-11-assistant-do-auto-mass --set video=1` (desktop pass only, human pace, intro
  title + "What this cost" card; default off = unchanged) -> `video/do-mode-demo.webm`, `do-mode-demo.mp4`
  (ffmpeg H.264), `cost.json` (the exact draft prompt priced off `service/llm_models.py` deepseek-v4-flash, tokens
  tiktoken cl100k or chars/4, estimate) in the run folder; extra check `video_recorded` (mp4 > 100 KB).
  Live (paid, declared): `SLOP_LIVE=1 DEEPSEEK_API_KEY=… slop/run … --set video=1` — no agency key set, so the
  draft takes the company-key fallback; the payload check accepts the model's own 10 captions; `cost.json` /
  the cost card are the real bill (the draft's `grok_calls` usage × llm_models.py, plus the `assistant_turns`
  cost_millicents).
- `2026-11-12-assistant-siri-box` (UI, desktop 1440x900): the help bot's D12 box. Commands with no LLM call ("open
  settings" -> /settings + "Opened Settings.", "light mode" / "dark mode" -> `<html data-theme>`), a question
  ("how do I open settings?") still asked; a `[[data:revenue|today|this]]` marker (DeepSeek's `help_assistant`
  faked by `lib/assistant_qa_relay.py`, a planted "$999" beside it) renders a live card equal to the SQL sum of the
  Creator's ledger rows today (seeded by SQL), the planted figure stripped, the card's figure in no stored turn; a
  chatter on the built-in Chatter role sees "Not available for your role" (403), never $0. Checks:
  `prepass_navigates_no_llm`, `prepass_question_falls_through`, `prepass_theme`, `marker_card_shows_db_total`,
  `figure_stripped`, `marker_not_in_history`, `marker_403_not_zero`, `no_5xx`. Fault `assistant-marker-figure-kept`
  (client: markers.ts' figure strip skipped; `figure_stripped` alone). Shots `prepass-trigger`, `prepass-settled`,
  `card-trigger`, `card-settled`, `chatter-card`.
- `2026-11-11-ai-daily-cap` (UI, desktop 1440x900 and 390x844 phone): the owner raises a Creator's daily AI spend
  limit in dollars on Settings > AI keys mid-day. SQL: every Creator at the $1 default with today's shared chat-budget
  spend (`grok_daily_cost` provider `chat`, the row llm_client reserves Copilot on) at the cap; Copilot suggest (DeepSeek faked by `lib/ai_cap_relay.py`) is 429 for all, then 5.00 saved → 500 cents
  and the same call is admitted for that Creator only; phone saves 7.50 → 750. Checks and the reads budget:
  `lib/ai_cap_faults.py` + the docstring. Fault `ai-cap-ui-sends-dollars-as-cents` (client: the box's dollars sent
  as cents; the DB and admit checks alone). Shots `ai-cap-trigger`, `ai-cap-settled` (+ `-phone`).
- `2026-11-14-ultra-wild` (`OF_WIRE`, API only): hostile and nonsensical owner requests and planner outputs at
  Ultra mode (`/admin/ultra/plans`). Leg A (default, no paid call): `lib/ultra_wild_relay.py` fakes the planner's
  DeepSeek per request (`wild:<case>`): unknown/refused tools, bad args, bad send args (no audience, -5, 20k text,
  $99999 + a foreign media id), missing/forward/circular refs, 12 calls in a reply, 60 steps, a never-ending
  planner (25-turn cap), Agency B's ids (seeded by SQL), a vault-text prompt injection, non-JSON / empty / 500 /
  30 s hang / bad tool JSON / non-object body; plus stale sha, OK races, 20 plans at once, a chatter and a
  signed-out caller, item-12 weird requests, and one OK'd control send. Leg B (`SLOP_LIVE=1`, `DEEPSEEK_API_KEY`,
  `--set live=1`): the real planner on ~25 wild requests, never OK'd, 30 model calls hard cap. Checks:
  `lib/ultra_wild_faults.py` + the docstring (bypasses there). Fault `ultra-ok-ignores-sha` (relay: approve ignores
  the posted sha; `stale_ok_refused` alone). Evidence `ultra-wild.json`, `ultra-wild-calls.jsonl`.

- `2026-11-14-mcp-wild` (`OF_WIRE`, no UI, no LLM, volume): `POST /admin/mcp` under malformed, hostile and
  concurrent calls. ~150 table cases (`lib/mcp_wild_cases.py`: protocol, auth, token scope, args, plans, report
  files, sign-up/login with 2FA) then a weighted mix from (40, 60 s) clients at small; Agency B (real register, SQL
  Creator/bio page/sales row with sentinels) is the cross-Agency target. Checks (`lib/mcp_wild_faults.py` +
  docstring): `no_5xx`, `jsonrpc_errors_wellformed`, `no_send_ever`, `no_cross_agency`, `send_tools_never_listed`,
  `anonymous_only_three_tools`, `revoked_token_dead`, `origin_refused`, `cookie_refused`, `token_scope_403`,
  `employee_no_token`, `errors_are_plain`, `report_file_owner_only`, `no_stuck_plans`, `cases_answer_as_specified`.
  Fault `mcp-anon-sees-token-builtins` (`anonymous_only_three_tools` alone). Evidence `mcp-wild.json` (every case
  redacted: status, rpc code/message, tool outcome, ms; mix p50/p95 + status histogram).
- `2026-12-10-chat-inbox-bench` (`OF_WIRE`, UI, prod build behind `lib/wan.py`'s edge, desktop 1600x1000, `--net jp`
  default, a measurement): idle-warm's bench. Messages Pro: inbox paint, page-side sends to an A Fan until 10
  overlapped a background read of A (reloads retrigger the warm) and 10 after network quiet, 6 chat opens (3 unread, 2
  read, 1 other Creator), Vault paint, page-2 wait; OF calls per flow. Checks (`lib/chat_inbox_bench.py`, forced red in
  its test): no non-peek thread GET for a Fan before its click, zero 429s (OF `rate_window`: ≤5 thread reads per Creator in any rolling 1 s), send
  median overlapped vs quiet within 10 % with none queued, no cold-paint regression vs `--set baseline=a.json,b.json`
  (2 main runs; none = `capture_only`). Numbers in `bench.json`.
- `2026-12-26-chat-open-bench` (`OF_WIRE`, UI, prod build behind `lib/wan.py`'s edge, desktop + phone, `--net si`
  default; 5 checks over every rep: each rep ran, no 5xx, inbox rows painted, live OF message on click/direct (and switch on
  desktop), peek-only background reads): cold inbox, warm reload, chat click, chat of another Creator,
  `/messages-pro/{acct}/{fan}` deep link: first paint, first named row, first saved message, first message only OF
  has, unread warms, requests, OF calls, plus the loopback time of each relay read. `--set reps=3`; medians per
  viewport and flow in `bench.json`.
- `2026-12-30-heavy-session-bench` (`OF_WIRE`, UI, prod build, CPU x4, no budgets, a measurement; checks: every session measured,
  every action worked, every call counter counted, no page error): long frames, press → paint, layout/script cost and exact call counts per action. `--set
  sessions=<parts>:<time|count|profile>+...`, parts `inbox`, `multi` (4 windows), `long` (`laps`), `routes` (`only`), `wake`, `phone`;
  `other=<app dir>` runs a second build interleaved A/B/B/A. Tables in `bench-summary.txt`.
- `2026-12-11-slow-chatter` (`OF_WIRE`, UI, prod build, desktop 1600x1000, `TIMEOUT_S` 900 with stack start): a
  chatter on a slow machine. Slow typing is not reproduced at CPU x6 (keydown → next paint p95 ~56 ms/char at load
  3.5), so its budgets are regression guards only; fix tickets are proven by unit tests + prod rows. Knobs, checked
  by `preflight` before the stack boots (anything else exits 2): `profile` (slow-cpu, slow-net, lossy-net, slow-both,
  lowmem), `docs` (1 or 3), `journey` (default all), `shell` (browser; `installed` makes every document's
  `matchMedia("(display-mode: standalone)")` match: CDP `setEmulatedMedia` ignores display-mode on this Chromium,
  measured). `lowmem` = the baseline chatter laptop with other apps open: CPU x2, the browser launched inside a
  transient `systemd-run --user --scope` (MemoryMax 8G, CPUs 0-7 via `taskset`: cpuset is not delegated to the user
  manager) beside a 4 GB filler (`lib/lowmem.py`), the applied cap read back from the kernel; it holds below 12 GB
  MemAvailable. Preflight holds (exit 75, `held: <loadavg> MemAvailable`) at 1-min load > 16 or MemAvailable < 6 GB;
  1-min load > 16 at the throttle start or at the end → `held: load <throttle> <end>`, exit 75, no verdict.
  Long-shift seed first (`lib/long_shift.py`: 100 read chats x 30 messages + 10 unread inside the 4 loaded pages,
  each read chat opened through the UI at 1x CPU, the RQ snapshot persisted; chats visited, chats held in the live
  query cache, snapshot bytes and queries per uncapped family logged); fewer than 95 held → exit 75 `held: seed`.
  Then the profile's CDP CPU rate and journeys type / send / open / filter / panes / freeze / emoji / inbox against
  budget ids. `freeze`: zero-network clicks (Reply, quick emoji, filter pill, Back) → painted effect, worst =
  `click.local`; 40 chars typed, worst keystroke → echo = `type.max`. `emoji`: picker click → `[data-emoji-popover]`
  painted = `emoji.open`, trigger + settled shots. An unmeasured budget always fails; a measured miss passes as `(known)` only when
  `lib/slow_chatter_known.json` lists it for a label the run can print (or `*`) with a reason, `measured_ms` (a run
  of the current head under the load cap) and `max_ms` (default 1.5x measured, rounded up to 10 ms); a value above
  `max_ms` fails even when listed. Summary: `(known) measured X, budget B, ceiling C`. `send.bubble` = Send `click`
  event → first frame with the bubble and an empty composer; prod's `chat.send` `requested` → `painted` is a
  different span, so the two are not compared. `send.post_start` = Send `click` event → the POST's Resource Timing
  `requestStart`; keystroke = keydown → second animation frame; inbox grey/list errors come from perf rows read back
  after the reload. `docs=3`: two more documents via `window.open()` from document 1, minimised over CDP, native
  `visibilityState` read with no override; label `<profile>+multi-doc` only when both report hidden, else
  `<profile>+3-docs-<n>-hidden`. Evidence `slow-chatter.json`, trigger + settled shots. Scenario hooks used by
  `lib/cli.py`: module `TIMEOUT_S` caps `--timeout`, `USERS` is the user count the params record, `preflight(params)`
  runs first.
- `2026-11-20-all-models-shared-inbox` (`OF_WIRE`, UI, desktop 1440x900, a measurement): Messages Pro under All
  Models shared by three chatters (own logins, every Creator), `all_models_creators` Creators (10 small). OF's chat
  list at its wire (`lib/all_models_wire.py`: `filter=unread` honoured, OF's 10-row cap, mark-as-read modelled,
  `mark_read_out_of_band` for a read on OF's own site). Phases, each OF's calls by route and per Creator plus the
  relay's counter by Caller kind (`of-budget.json`): A opens cold, B while A's App-open warm still runs (B's calls:
  the counter's non-warm, non-refresher rows over its open; `warm: reused` expected), C past the reuse window; 120 s idle with the purchases loop on; 6 plain DMs, a new fan and 2 tips (row lag per tab); A opens an unread
  chat (B's and C's dot and Unread chip: metric, the cross-chatter read event is a sibling PR's check); A replies
  (B's row lag); a chat read on OF (any tab clears? then `unread-parity.json`: All vs the `filter=unread` list);
  then B and C close (120 s, A alone) and A closes (30 s, no tab). The Shared refresher runs (`RELAY_ENV`
  `SHARED_REFRESHER=1`, both Cycles 60 s): `idle_refresher_per_creator_min {n3, n1}`, `refresh_staleness` (from
  `/admin/accounts` `freshness` every 5 s in both idle phases), `refresher_calls_no_tab` (`lib/all_models_refresher.py`).
  Checks (`lib/all_models_faults.py`): `SECOND_OPEN_SHARED`, `IDLE_BUDGET`, `DM_NO_LIST_REREAD`, `DM_ROW_LAG`,
  `REFRESHER_FLAT_IN_N`, `REFRESH_WITHIN_CYCLE`, `REFRESHER_STOPS_WITHOUT_TABS`.
  Fault `warm-ignores-reuse` (`app_open_warm.start` forgets every warm: `SECOND_OPEN_SHARED` alone);
  `refresher-per-subscriber` (one refresher job per tab subscriber per Creator, each its own exit-queue entry:
  `REFRESHER_FLAT_IN_N` alone). Metric
  `bg_lane_wedge` (lane waiters from `/admin/priority-lanes/stats` + tab reads stuck > 30 s). Budgets and their
  product sources: the scenario's docstring.
- Creator badges, the `badge` group (docs/spec/creator-badges/phase-0E-slop-and-fake-of-realism.md; `slop/run badge`
  runs every `*-badge-*` file; owner opt-in for that effort only). All on `lib/badge_wire.py` (opt-in: no other
  scenario installs it): OF's Unread counter frames, DM frames and Creator echoes at the sandbox delays, a first-page
  thread GET without the Peek cursor marks read, `filter=unread` without Muted chats, mute / restrict, and the truth
  (`truth_red`, `truth_unread`, `truth_amber`, through the product's own predicate). Pure metrics in
  `lib/badge_metrics.py`; the headless tab `actors/badge_tab.py` (`/events?lease=1`, refetch on a behind ping; the
  app's `creatorFreshnessReducer`, `badgeBehind` and `redCircle` in node: `lib/badge_tab_ts.mjs` through a
  `lib/app_ts.py` session). Small is the default; the tier knob `--set tier=full` gives the
  plan's sizes. Always `--timeout=900`; none is `volume`-tagged.
  - `2026-11-22-badge-storm` (`OF_WIRE`, UI, Phase B): 5 Creators x 3 tabs each (15 streams), 20 DM/Creator-min,
    60 s baseline (counter frames off) + 120 s storm (full: 50 x 30, 120 + 300 s, run alone). Each Creator carries
    `only_friends` and registry-restricted unread chats (raw = red + 12, above Red's whole range) and a Muted one. Checks `RED_P95_UNDER_2S`, `RED_MAX_UNDER_5S`,
    `FINAL_EQUALS_TRUTH`, `OPERATOR_P95_WITHIN_10PCT` (INFRA under 200 samples a phase or a DM driver below 90 % of
    its rate), `RAW_COUNTER_NEVER_RENDERED`; metric Attribution reads; screenshots `badge-storm-trigger` /
    `badge-storm-settled`. Evidence `badge-storm.json`.
  - `2026-11-22-badge-load-sweep-safety` (`OF_WIRE`, Phase A): 5 Creators x 30 unread chats (`only_friends`,
    restricted, Muted, deep threads), one `{}` scrape sweep each through `/__slop/automation-tick` (full: 50
    Creators). Checks `ZERO_RELAY_MARKS`, `COUNTER_UNCHANGED_BY_SWEEP`. Evidence `sweep-safety.json`.
  - `2026-11-22-badge-edge-shared-hover` (`OF_WIRE`, Phase C, the `badge-edge` group): 10 Creators, 30 Employees
    (own logins, no `/events`, so no Open tab and every page-0 window call is a bust's) each `?bust=` a random Creator
    every 2-5 s for 120 s; window pages 0.5 s late so busts land inside a read (full: same size). Checks
    `HOVER_ONE_READ_PER_30S` (page-0 window calls per Creator >= 29 s apart: 30 s cooldown, 1 s lane jitter),
    `HOVER_ANSWERS_FRESH` (no answer's `as_of` older than the newest read started before its bust); INFRA under 300
    busts, a failed login, > 5 % failed busts or no bust inside a read. Evidence `shared-hover.json`.
  - `2026-11-22-badge-edge-deep-inbox` (`OF_WIRE`, UI, Phases B + C, the `badge-edge` group): Creator X with 35
    unmuted unread (3 registry-restricted: counter 35, red 32) + 15 Muted unread, its Unread list 4 pages, the Relay
    reads 2; Creator Y with 12 unread (complete in 2 pages) + 10 awaiting reply + 8 read (full: 3 X + 4 Y). One headless tab per Creator, one
    owner stream for `chat_read_changed` + DMs, one Chromium tab on X. Legs at once: X `read_elsewhere`; Y a read
    elsewhere + a DM in one instant (a same-value swap). Checks `NINE_PLUS`, `MUTED_NO_DOT`,
    `RAW_COUNTER_NEVER_RENDERED`, `INCOMPLETE_NO_FLIP` (no read flip on X, red follows the counter), `SWAP_SETTLES`
    (Y's per-Fan dots = truth, `badge_metrics.dots`), `NO_PHANTOM_AMBER` (E2's 5-amber leg: every Amber circle held or
    titled at most the last 2 s of amber truth, settled = truth on Y, at most truth on X); screenshots
    `badge-edge-deep-inbox-trigger` / `-settled` (metric `screenshots.amber`: each Creator's amber at the shot).
    Evidence `deep-inbox.json`.
  - `2026-11-23-badge-edge-degraded` (`OF_WIRE`, Phase C, the `badge-edge` group): 6 Creators, one tab each, DMs and
    OF-web reads throughout: 1 on a live custom proxy answering 429 (Retry-After 20 s) 6 s of every 30 s, 2 dead
    (`otp`), 1 on a killed custom proxy (proxy-down; `PROXY_RECHECK_S=2`), 1 socket dropped every 1 s for 45 s (its `/users/me` 500 meanwhile), 5
    flaps (`drop_ws`), one Employee walking Focus; 240 s, then a Relay restart (`stop_relay` / `start_relay`) and 60 s
    with one quiet Creator (full: 50 Creators, 10 at 429, 2 proxy-down, 300 s). Checks `GREY_NOT_ZERO`,
    `NO_READS_DEAD`, `NO_READS_PROXY_DOWN` (OF's `filter=unread` calls and relay.log's `badge_read` lines),
    `READS_HOLD_ON_429`, `SOCKET_DOWN_POLL_15S`, `RECOVERY_UNDER_30S`, `FOCUS_WALK_COMPLETES`, `GREY_AFTER_RESTART`;
    INFRA on a failed proxy setup or login, pumps not up, nothing to drop or no 429 met. Evidence `degraded.json`.
  - `2026-11-23-badge-load-elsewhere` (`OF_WIRE`, Phase C, 2a; `FAULT` `badge-ordering-fence-off`, round 2's
    `--break` target): 3 Creators x 1 tab, 24 chats each (`only_friends`, registry-restricted, Muted, plain); per
    Creator-min 10 silent reads, 10 replies elsewhere (`echo=False`), 5 mark-unreads, 15 refill DMs. Legs full 180 s,
    race ~30 s (Unread list snapshot held, chats GETs 4 s slow, a DM inside the read), then a Relay restart per leg
    with `BADGE_READS` in the stack's relay env: lean 180 s, off 60 s (~11 min; full: 10 Creators, 300/30/300/60 s,
    ~14 min, run alone). Checks `DOT_FLIP_P95_UNDER_8S`, `DOT_FLIP_MAX_UNDER_30S`, `FINAL_EQUALS_TRUTH`,
    `READS_GAP_5S`, `READS_SINGLE_FLIGHT`, `READS_MAX_2_PAGES`, `STALE_READ_NEVER_CLEARS`,
    `LEAN_GAP_15S`, `LEAN_READS_HALVE`, `OFF_ZERO_READS` (pure `judge`, `lib/test_badge_load_elsewhere.py`); metric
    Attribution reads per leg. Evidence `badge-load-elsewhere.json`.
  - `2026-11-23-badge-load-amber` (`OF_WIRE`, Phase F, 2b): 2a's world and Driver with 6 awaiting chats per Creator,
    replies elsewhere with echoes, a chatter reply through the Relay every 12 s and a mass elsewhere to 5 read Fans
    every 60 s (`BadgeWire.queue_elsewhere`: no per-Fan echo, then `chat_queue_finish`); 3 Creators x 1 tab, 180 s
    (~5 min; full: 10 Creators, 300 s, ~8 min). Checks `AMBER_P95_UNDER_8S`, `AMBER_MAX_UNDER_30S`, `NO_FAN_IN_BOTH`,
    `FINAL_EQUALS_TRUTH` (amber); pure `judge`, `lib/test_badge_load_amber.py`. Evidence `badge-load-amber.json`.
  - Each check `ctx.skip`s while its Phase is absent (B's slot, A's Peek cursor, C's Hover cooldown, grey causes and completeness). Phase C's 6 joins
    this group in its own delivery. Phase F checks go through `badge_metrics.amber_gate`: SKIP
    while F's `amber` is absent from the accounts answer, FAIL (absent or unjudged) under `--set require_amber=1`.

## Fake servers: thread budget

The harness's fake HTTP servers (`lib/of_wire.py`, `lib/push_wire.py`, `lib/browserbase.py`) are
`lib/bounded_server.py`'s `BoundedHTTPServer` (drop-in for `ThreadingHTTPServer`): a
request runs on a pooled daemon worker (at most `SLOP_SERVER_WORKERS`, default 512, started on demand), an idle
keep-alive connection waits in one selector thread (an fd, no thread). Past the ceiling requests queue, never refused,
and the first such one logs `all N workers busy`. `lib/proxy_wire.py` tunnels and `lib/wan.py`'s DelayProxy run on one
asyncio loop thread each. Why: the relay keeps a keep-alive connection per (account x worker thread), and a thread per
connection reached 2.7k threads at --scale=small and 5-7k at 200 users, which kernel-panicked the host (2026-11-05).
The fakes inside the relay (`lib/*_relay.py`) keep `ThreadingHTTPServer`: measured, a relay peaked at 273 threads,
almost all its idle executor. New harness fakes: no `ThreadingHTTPServer`, no thread per connection.

## Owner latency contract (2026-11-10)

For relay-admission and vault-pro-20k, required volume acceptance is
`--scale=medium --users=120 --no-ui`: p95 <=700ms for each relay action
(open, send, me) and overall, and for Vault items. Nightly selects these knobs
for those two flows; other scenarios retain their own contracts. Smaller runs
are regression checks, not proof of 120-user capacity.

`--scale=medium --users=200 --no-ui` is an optional stretch run: <=500ms is
reported in `latency_contract.target_met`; a miss does not block release and the
latency check is SKIP, never a claimed PASS. Correctness, no-drop/error, thread,
socket and other endpoint budgets still apply. Medium/120+ runs alone through
the existing gate. Work per user, datasets and upstream delays are unchanged.

A latency PASS does not establish that its cause is reasonable: release review
must retain the measured action breakdown, resource behavior and known causes
or attribution gaps. No automatic waiver for errors, runaway resources or
starvation. Baseline comparisons at acceptance load remain active. Historical
failures keep their original verdicts; 200-user results do not certify 120 users.
