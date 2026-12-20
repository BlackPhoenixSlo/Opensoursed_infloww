# Neon backlog (from docs/neon-coverage-audit.md)

One ticket at a time, every 4 h. Builder/researcher: Gemini 4 Neon medium (own worktree). Checker: Opus verifier (re-measures on the Mac — founder has no GPU, related tests, REVIEW.md). Opus tick dispatches and merges only CONFIRMED. Tick prompt: `.scratch/neon-backlog/tick.md`.
Order = what chatters feel first. Builder PR flips its row to `done #PR`; tick marks `blocked: <why>` when a ticket can't land after 2 fix rounds.
Rules for every ticket: ≤50 changed non-test lines where it says 1 PR; new test fails without the fix; flags ship ON; no comments; never prod/real OF; benches on the Mac (nice 10, ≤4 workers, mac-load-gate); full suites via `~/.aso-suite/turn.sh`.

| # | Cell | Kind | Ticket | Proof | Status |
|---|---|---|---|---|---|
| 1 | C79 | 1 PR | `/health?all_accounts=1` makes a live OF `/users/me` call per creator on every /creators open: add a TTL / reuse last session check | mock OF call count per open before→after | done #2674 |
| 2 | C72 | 1 PR | Browserbase OF login: implement `login_error` so a bad password fails fast instead of polling 225 s | test: bad-password fixture fails <10 s | done #2679 |
| 3 | C14 | 1 PR | Wall-post sweep calls `poll_purchases(50)` every tick for 14 days after a ppv_post: skip when already stamped | mock call count per hour before→after | done #2681 |
| 4 | C04 | 1 PR | Fansly WS: raise `SessionDead` on dead token, stop reconnect loop | test: dead token → no reconnect after N | done #2685 |
| 5 | C60 | 1 PR (bug) | Data Cells can't delete 410 push tokens, so they're resent every event: route delete to Control / mark dead | test: 410 → token not resent | done #2700 |
| 6 | C54 | 1 PR | Push: honour `urgency` (priority hardcoded); stop `syncPush` PUT on every visibility change | PUT count per 10 app switches before→after | done #2734 (native urgency dropped: spec keeps HIGH/10) |
| 7 | C33 | 1 PR | Assistant draft makes a live OF `get_lists` call every draft: cache per account | mock call count per 5 drafts | done #2750 |
| 8 | C08 | 1 PR | Privacy earnings `window()` re-pages 30 days every 5-min tick: incremental watermark | mock calls per tick | done #2548 |
| 9 | C99 | 1 PR | Tracking redirect: don't await click INSERT+UPDATE before 302; reuse sqlite conn + pooled httpx | p99 redirect ms under write lock | done #2764 |
| 10 | C94 | 1 PR | Bio page assets served `max-age=0`, no gzip/ETag: cache headers + gzip | bytes first + repeat visit | done #2774 |
| 11 | C82 | 1 PR | `top_tippers` with `employee_id` joins messages without fan_id (same bug as #2451) | EXPLAIN + ms on whale seed | done #2699 |
| 15 | C41 | 1 PR | Mirror chat 1 Hz DOM scan keeps running when hidden: gate on visibility | scans/min hidden | done #2803 |
| 16 | C31 | 1 PR | `/admin/agency-notifications` no ETag; dead sessions over-fetch | bytes per poll before→after | done #2808 |
| 17 | C77 | 1 PR | `useGrowth`→`createPromotionForm`→`ofMirrorOffers` pulls mirror writes into growth routes: split import | gz KB on growth + smart-messages | done #2820 |
| 18 | C84 | 1 PR | per-fan-data `limit=2000` unpaginated + lifetime GROUP BY: paginate | ms + bytes on whale fan | done #2827 |
| 19 | C69 | 1 PR | inbound_describe refusals not persisted → same media re-described: persist refusal | describe calls on repeat media | done #2834 |
| 20 | C21 | 1 PR | `cell_notices` reads SQLite every 2 s per Data Cell: event/longer interval | reads/min idle | done #2839 |
| 21 | C58 | 1 PR | `service/tests` ships in deploy image: `.dockerignore` (Next standalone = later) | image MB before→after | done #2856 |
| 22 | C85 | 1 PR | desktop/, mobile/, slop/lib, proxy-health, deploy/fleet tests run by hand only: path-triggered lanes | lane runs on a touched path | done #2869 |
| 23 | C93 | run NFL | Flakes: 0 "red under load, green alone" tests across 3 batch suites | 3 batch suites green | done #2878 |
| 24 | C12 C19 C20 C73 | run NSW | Background OF calls + proxy bytes per creator/hour (`of_call_counter`); count bytes first | −30% calls (g) | done #2879–#2882 |
| 25 | C65 C74 | run NLT | LLM $ + tokens per inbound fan turn, prefix-cache hit rate; eval unchanged | −10..−20% spend (i) | done #2898–#2900 |
| 26 | NCL | run, measure first | Cell event-loop lag p95 / executor spills at 45 creators / 15 chatters; fix only if lag p95 >15 ms | lag p95 | done #2924 |
| 27 | NDP | run, measure first | Chatter-visible grey time per Cell in deploy + carve; fix serial steps inside the pause only | pause s per Cell | done #2928, #2932 |
| 28 | C91 | re-run NTS | App vitest lane: re-measure long pole first | wall s A/B same box | done #2939, #2940, #2948, #2950, #2951 |
| 29 | C36 | re-run NOC | of-manager mirror: vault refresh=1, streaks probe gate, blocked-list 10× loop | calls on repeat open | done #2958, #2959, #2961 |
| 30 | C28 | NH4 scope | Pop-out windows: one EventSource per window, MoneyRail on in pop-outs | per-window cost | open |
| 35 | C91b | run NTS+NDT | App vitest diet: (1) path-trigger mirror tests, (2) merge tiny `.test.tsx` files, (3) `app/` NDT dead/duplicate prune (mutation-checked), (4) eval `jsdom` → `happy-dom` | wall s A/B on founder + mutation-proof table | open |
| 31 | C40 | NMP scope | 25 of 27 mirror proxyImage sites skip `?w=` | decoded px vs rendered | open |
| 32 | NPH | run, gated | Phone touchstart forced layouts + `--vvh/--vvt` writes; only after NRU shows phone long frames | forced layouts per swipe | open |
| 33 | C92 | re-run NDT | `service/tests` automations dead tests, mutation-proof table | low priority | done #2991 |
| 34 | C38 | re-run NOC | fanvue-manager mirror (Fanvue not on AE) | low priority | done #2993, #2995 |
| 36 | C91c | run, audit | Final test-bloat audit across app/service/other lanes: check if any dead, duplicate, or slow test waste remains; open follow-up tickets or close clean | per-lane waste report + wall s | open |
