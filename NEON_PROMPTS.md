# Gemini Neon speed prompts

30 prompts. 1–19 and 21 keep the numbers of the public list (`~/neon-builds-claude-checks/prompts.md`, GitHub `BlackPhoenixSlo/neon-builds-claude-checks`); 1–10 here are worded for this app, 11–19 and 21 are the generic text (fill the `<...>` slots), 20 and 22–30 are ours. Launch with the `neon-run` skill; briefs of past runs: `.scratch/neon-*/`, `.scratch/neon-queue/`.

Every run also fixes real bugs it encounters: reproduce with a failing test, then fix in its own small PR tagged with the run's tag plus `BUG`.

Doc: https://claude.ai/artifact/2QSLEWaPURVtcgFS2kiexW

## Setup

Run every prompt below in T3 Code on **Antigravity → Gemini 4 Neon**, thought level **xhigh** (default; owner 2026-12-29), signed in as the Google account on the Ultra plan.

| Item | Value |
| --- | --- |
| Plan | Google AI Ultra (Neon + Carbon; Pro also has Neon) |
| T3 provider | Settings → Providers → Antigravity → Google account |
| Model for speed work | Gemini 4 Neon (plain, not Orchestrator) |
| Orchestrator (Neon) | Neon plans, Gemini 4 Hydrogen codes; cheaper bulk jobs only |
| Project rules | `AGENTS.md` (link to `CLAUDE.md`) |
| Global rules | `~/.gemini/GEMINI.md` |

Where a prompt says **founder**, heavy runs (full suites, builds, app stacks, browsers) go there at `nice -n 10`, never on the Mac.

## How to run

Neon works best on one long, clean task with a hard number to hit. From Theo's video ([I think I'm addicted to Neon](https://youtu.be/fpjDwg-1ATA)).

- **Measure first.** Repeatable benchmark before any change; every win needs a before/after number.
- **Hard target.** 50% fewer bytes, 5x faster. It keeps going until it hits the number.
- **Clean thread.** Off-topic messages make it stop early. Side questions in a forked thread.
- **Review from outside.** Review in a separate thread, paste findings back in.
- **Tag its PRs.** A word like `NBR` in titles makes them easy to find and close.
- **Small PRs.** One fix per PR; split anything huge before merge.
- **Leave a guard.** Every fix ships with a cheap count test (0 storage calls per key, 1 observer for N rows) so the bug can't quietly return.
- **Counts beat ms, and save the worst frame.** Counts match on any box; p95 hides one 3-second freeze per 100 actions, so record max too and seed one whale-sized record.
- **Its code as proof.** Messy but fast → hand the branch to Claude for the same wins, cleaner (prompt 5).

## Prompts from the video

Described in the video, not shown verbatim; rewritten for our app.

### 1. Cut bytes sent to the browser

Theo's run: 16 PRs, 69% fewer wire bytes, 3 hours.

```text
Measure real bytes over the wire first (relay→app HTTP + WS, desktop + phone sessions, compressed and uncompressed). Spawn workers to map every network path, build a scoreboard sorted by bytes. Target: 50% fewer total wire bytes. Kill payload the UI hides or never reads, duplicate streams, oversized JSON. One small vertical PR per fix, title+body tagged "NBR". Before opening each PR, a verifier re-measures and runs related tests; no PR without a measured before/after. Don't stop until 50% or you've proven the rest is irreducible.
```

### 2. Make chats open faster

Theo's run: Fable 20–30%, Neon 86% after 12 hours.

```text
First build a repeatable benchmark for opening a chat (/messages-pro/{acct}/{fan}) and loading the inbox, desktop + phone, on a seeded local stack. Then find everything taking >20 ms and fight it lower. Target: 5x faster. Be bold: try radical changes, measure each one, keep only what wins. Don't stop until you hit the target or prove a hard floor. Heavy runs on founder only, nice 10.
```

### 3. Delete useless tests

Theo's run removed 424k lines.

```text
Audit the test suites for tests that don't protect behaviour (restate implementation, duplicate others, test mocks). Use swarms. Delete them in themed PRs; full suite on founder must stay green and coverage of real paths must not drop. Use git history and the current diff to see what's already done.
```

### 4. Split one huge PR

```text
Break this PR into small, independently mergeable PRs in dependency order; each green on its own.
```

### 5. Use Neon's code as proof (run in Claude)

```text
Neon's branch X proves this speedup is possible. Reimplement the same wins cleaner and more reliably; match or beat its measured numbers.
```

## Extra prompts

Not from the video; same measure-then-target pattern (6–10, and 20 at the end). Prompt 9 likely matters most: most AE slowness is OnlyFans calls through proxies, not our code.

### 6. Page code size

```text
Measure Next bundle size per route; cut 50% of JS shipped to messages-pro and inbox (code-split, drop dead deps). Before/after per PR.
```

### 7. Slow DB queries

```text
Log every SQLite query >5 ms during a seeded inbox session; fix with indexes or batching until none exceed 5 ms.
```

### 8. Relay startup

```text
Measure relay cold start and the first inbox API call after deploy; target 3x faster.
```

### 9. OnlyFans calls on chat open

```text
Map every OnlyFans call made on chat open; remove, cache or parallelize the ones not needed for the first screen.
```

### 10. CI and test speed

```text
Full suite wall time on founder: target 50% faster without dropping tests that catch real bugs.
```

## Running app & long shifts

Prompts 1–10 measure opening a fresh page once. These catch lag that only shows
up while typing, sitting idle, running for hours, or using multiple windows.

### 11. Write fewer bytes locally
The local twin of #1 (`NBR`). Also catches tiny sync calls and 0-byte lock stalls.
```
Wrap every local store in a counter first: IndexedDB, localStorage, sessionStorage (reads and writes), Service Worker Cache Storage, BroadcastChannel/postMessage, navigator.locks, plus JSON.stringify/structuredClone over 10 KB. Replay a scripted <main user flow> (cache hits, typing, submit, window blur/focus, reload) on seeded prod-sized data. Build a scoreboard per caller: logical bytes written (re-saving a 2 MB blob 10x = 20 MB), call count, and main-thread blocked ms, split by trigger (idle, keystroke, submit, blur, open). Target: 80% fewer local bytes, 0 bytes while idle, and 0 sync storage calls or >5 ms serialize/lock waits on keystrokes, submit, or blur. For each stored item, name who reads it after reload; if nobody (or reload can refetch it from the server), delete it instead of shrinking it. Never drop <NEVER_LOSE list>. One small PR per fix, tagged "NLW", with before/after bytes, calls, and a count test guard. Don't stop until you hit the target or prove the rest is needed.
```

### 12. Do nothing when nothing happens
```
Open <main screen> on a seeded stack, let it settle, then record three 60-second windows: hands-off idle (visible), tab hidden, and a casual pointer sweep over <lists/grids> without clicking. Count every wake-up by caller: timers, rAF, listeners, observers, renders, DOM scans/reflows, storage writes, and started/aborted fetches. Target: 0 renders, 0 storage writes, 0 polling/DOM scans, and <1% CPU while idle; hidden tab runs only <one heartbeat>; 0 aborted fetch storms or full-list re-renders on hover. Replace polling with events; N rows share 1 listener/observer, not N. Verify a real <live update> still arrives on time. One small PR per fix, tagged "NIZ", with before/after counts and a count test guard. Don't stop until you hit the target or prove a hard floor.
```

### 13. Typing & clicks never lag
```
Build a repeatable benchmark on a heavy seeded <main screen> (<N> rows, <M> items, plus one whale-sized item) at 4x CPU slowdown. Replay 200 rapid keystrokes in <main input>, fan-search input (at <N> rows), price input, and schedule input, plus <next 4 hot actions>. Record per action: input-to-paint p95 and worst single frame (max), browser paint regions (separate from React renders), components rendered, forced layouts, elements restyled, and storage/network calls. Target: p95 <16 ms (max <50 ms) on typing, p95 <50 ms on hot clicks, 0 forced layouts, 0 storage/network calls per key, only the input subtree re-renders on composer keystrokes, and only changed rows re-render on fan-search keystrokes. Kill unmemoized subtrees, hot regex/layout reads, and full-tree CSS recalcs (root :has(), optimizeLegibility). Never debounce visible typing echo. One small PR per fix, tagged "NKP", with before/after ms and counts plus a regression guard test. Don't stop until you hit the target or prove a hard floor.
```

### 14. Hour 4 & multiple windows as fast as minute 1
```
Open <2-3> real windows the way users open them (<pop-outs / tabs> sharing one profile and main thread). Script 1 work cycle of <main user flow> (switch <items>, submit, receive live updates, switch focus) and run 20–200 cycles with no reload. Force GC early (warm) and at the end; record JS heap, browser RSS, DOM/detached nodes, live listeners, timers, observers, cache entries, storage keys, unrevoked blob: URLs, and action p95 + max vs a 1-window control. Target: final cycle within 1.2x of warm across every line, 0 leaked blob: URLs, and 3-window typing/idle within 1.2x–1.5x of 1 window. Cap every Map, cache, and storage prefix; stop cross-window blur/storage/lock thrash. One small PR per fix, tagged "NH4", with before/after growth per cycle. Don't stop until every line is flat or proven bounded.
```

### 15. Count DB queries & write locks, not just slow ones
Catches what #7 (`NDB`, >5 ms) misses: thousands of tiny 0.3 ms auth lookups and 0-row write locks.
```
Log every SQL statement (reads too, however fast), every BEGIN/COMMIT, and every write lock during a seeded concurrent session of <main user flow> + static/media hits + 60 s idle. Scoreboard: statements per request by route, statements per idle minute, write-lock wait ms, and write transactions changing 0 rows. Target: 70% fewer statements, <=1 lookup per request for auth/session/role checks, 0 DB hits on static/media routes, and 0 write locks when 0 rows change. Preserve instant permission and revocation freshness. One small PR per fix, tagged "NSQ", with before/after counts. Don't stop until you hit the target or prove the rest is needed.
```

### 16. One copy of each fact
```
List every piece of client state and every place it lives (memory cache, IndexedDB, localStorage, outbox, server). For each copy answer: who reads it, and what does the user lose if it vanishes in a crash? Target: every fact lives in at most 2 places (server + one client copy); delete the extra mirrors and the sync/lock code between them. OK to lose on crash: <OK_TO_LOSE list>. Never lose: <NEVER_LOSE list>. One PR per deleted copy, tagged "NDC", net lines must go down; PR body names the copy, what it protected, and a test that reload still recovers. Don't stop until you hit the target or prove each extra copy is needed.
```

### 17. Live-update bursts
```
Build a repeatable benchmark pushing a burst of <20-50> WS/SSE/push events per sec across active and background <entities>, plus a disconnect/reconnect storm, into an open <main screen> while actively typing in <main input>. Scoreboard per event type: main-thread ms per event, renders per event, subscriber calls, frame drops, event-to-paint latency, typing frame jank, and messages missed during a dropped upstream WS window. Target: <=1 batched UI commit per animation frame, <2 ms main-thread cost per event, 0 renders in the active view or composer from off-screen or inactive <entities>, and reconnect backfill recovers missed fan messages without refetching unchanged data. Coalesce bursts, scope subscriptions to the visible entity, and stop reconnects from refetching unchanged data. Must not drop, reorder, or delay visible updates past 1 frame. One small PR per fix, tagged "NRT", with before/after counts. Don't stop until you hit the target or prove a hard floor.
```

### 18. Decoded images & GPU RAM
Catches what #1 (`NBR`) and JS heap miss: compressed 100 KB images decoding into 48 MB GPU bitmaps, hidden video decoders, and heavy blur layers.
```
Build a browser benchmark opening your heaviest media/list <screens> and measuring renderer + GPU process RSS (MB), decoded image pixel bloat (naturalWidth*naturalHeight vs rendered physical pixels accounting for DPR), active off-screen video/GIF decoders, and compositor layer count. Target: 60% less renderer + GPU process RAM, 0 images decoded >2x their rendered physical pixel size, and 0 off-screen videos or animations decoding while hidden. Serve right-sized thumbnails, pause or unload off-screen media, and cut gratuitous backdrop-filter/will-change layers without degrading retina crispness. One small PR per fix, tagged "NMP", with before/after MB and counts. Don't stop until you hit the target or prove a hard floor.
```

## Closing the loop

### 19. Fix what real users actually hit
If your app does not collect field telemetry yet, add a lightweight reporter
first: long frames >100 ms with script name, session age, open-window count,
RAM, and basic device/network facts.
```
Read an exported, anonymized real-user telemetry dump if provided by the launching thread, or rank culprits from a seeded local heavy session (long frames >100 ms with script names, slow inputs, high-RAM or multi-window sessions, slow routes, reconnect bursts — never read live prod directly and never log fan or creator PII). Build a scoreboard ranked by users hit x worst p95/max delay, split by low-end machines, long sessions, and multi-window users. For each of the top <5-10> culprits, first reproduce it on a seeded local stack with a failing regression guard, then fix it in one small PR tagged "NRU" with measured local before/after and the exact prod metric expected to drop after deploy. Don't stop until the top <N> culprits are fixed or proven to be external/hardware floors.
```

## Ours only

### 20. Automation load

```text
Measure what the automations cost per hour on a seeded local stack (10+ Creators, busy fans, OnlyFans mock, LLM stubbed; never prod, real OnlyFans or paid APIs). Per automation and per timer: CPU seconds, event-loop lag, DB queries and write time, OnlyFans calls, LLM calls and tokens, and wake-ups that end doing nothing. Build a scoreboard sorted by cost. Target: half the CPU and half the OnlyFans calls the automations use per hour, and chat open and send no slower while they run. Cut no-op wake-ups, polling that could react to events, repeated reads of the same data, OnlyFans calls two automations both make, and LLM calls whose output gets thrown away. Must not change what gets sent: same messages to the same fans in the same time windows (diff the send log before/after on the same seed). No double-sends. Background OnlyFans reads stay peek reads (never mark a chat read). Never throttle fan writes. Heavy runs off the laptop. One small PR per fix, tagged "NAL", each with measured before/after and related tests green. Don't stop until you hit the target or prove the rest is needed.
```

## Repo & workspace footprint

### 21. Shrink fresh worktree / workspace copies

```
Build a repeatable measurement script first: create a fresh disposable git worktree of <default branch> (or inspect `git ls-tree -r -l` + real disk blocks + post-checkout setup like `node_modules`, build caches, and venvs) and build a scoreboard sorted by MB and file count. Target: 90% smaller fresh worktree checkout and zero duplicated dependency trees across worktrees. Audit every reference in code, tests, CI, scripts, and docs before untracking or moving scratch/evidence/media dirs; evaluate sparse-checkout defaults, binary compression/dedupe, and shared/symlinked post-checkout installs. Never rewrite git history or delete other worktrees without approval. One small PR per fix, tagged "NWT", with measured before/after MB, file counts, and a cheap CI size/file-count guard so bloat cannot return. Don't stop until you hit 90% or prove the rest is irreducible.
```

## Agent work & cleanup

From Theo's "Claude 2x faster" whiteboard (history audits, slop audit, "close as much as you reasonably can"), rewritten for this repo. His "slop" is junk code; here slop means load tests, so 22 says junk. 23 and 25 give a list first; 25 deletes nothing until the launching thread has checked that list.

### 22. Junk code (NJC)

The 10% is a first guess; reset it from the first scoreboard.

```text
Audit app/ and service/ for junk an LLM left behind. First collect known patterns from the web (try/except that swallows, wrappers that only forward, fallbacks for cases that can't happen, duplicate helpers, unused exports/params/flags, dead branches, re-checking already-typed data, copy-pasted blocks). Use swarms to search the repo per pattern; two skeptics check each hit. First output, no PRs yet: a scoreboard per pattern with hits, files, lines safely deletable, risk, and every real bug spotted alongside. Then delete in themed PRs tagged "NJC": net lines down, behaviour unchanged, related tests green, full suite on founder green per batch (real bugs get their own small PRs tagged "NJC BUG"). Skip tests (prompt 3) and comments (already pruned). Target: 10% fewer non-test lines in app/ + service/, or prove the rest is needed.
```

### 23. Agent time-wasters (NAF)

One pass over the history, three scoreboards. The logs can hold passwords and Neon sends what it reads to Google: to keep them local, let Claude do the reading step and hand Neon only the scoreboards.

```text
Read 30 days of agent history on this machine (Claude transcripts of all 3 accounts + T3 threads), read-only. Script first, no model on raw logs: per session pull every tool call with its duration, tool errors, hook denials, the same command retried, questions to the owner, and waits (test queue, load gate, founder unreachable, quota). Three scoreboards, each sorted by total minutes lost: (1) blocked or slowed for a silly reason, by cause; (2) waiting on compute, by cause, with how to use less and what extra compute would buy; (3) slow tool calls, by command: count x median and worst duration. Each row: 3 real examples, the rule/hook/skill/tool behind it, smallest fix. Never print secrets found in logs. Then fix: top 10 slow commands 10x faster or floor proven; top 15 silly blocks fixed or shown to be a wanted gate. Repo fixes = small PRs tagged "NAF" with before/after seconds. Fixes to global rules/hooks = a patch file for Claude to apply, never applied by you.
```

### 24. Failures → eval (NEV)

Run after 23 (needs its list). Tests Neon medium, the model the automations run on.

```text
Take the top recurring agent failures from the NAF list. For each build a replay case: same repo commit, AGENTS.md/CLAUDE.md, skills, hooks and task prompt, in a throwaway worktree, with a pass/fail check a script can run. First confirm each case still fails the way it did for real (2 of 3 runs). Then change only rules, skills, hooks and tool docs to raise the pass rate; rerun the whole set after every change so one fix can't break another case. Run each case at medium and high thought level and report where medium is enough. Target: 10+ cases, pass rate from baseline to 90%+, none regressed. PRs tagged "NEV" with before/after pass counts.
```

### 25. Close what's dead (NCU)

```text
List everything open and stale: PRs, issues, remote and local branches, worktrees, scheduled tasks. First output, change nothing: a table per kind with count, age, and a verdict per item (merged / superseded / abandoned / still live) with the proof (merge commit, newer PR, last commit date). Stop there until the launching thread OKs the table. Then close only the proven-dead: branches whose commits are in main (squash merges matched by their PR), PRs superseded by a merged one (comment the link), worktrees via wt-safe-remove only (never force). Anything with unmerged work and no newer PR stays, listed for the owner. Target: 0 merged branches left, every open PR under 7 days old or listed with a reason.
```

## Deep runtime, mirror, send & automation correctness (26–30)

### 26. Render blast radius (NRB)

```text
Start from #13's merged work and harness; #13 owns input latency, #26 owns render counts and component splits. Don't redo it. Build a React Profiler scoreboard on /messages-pro/{acct}/{fan} (500 fans, open chat, desktop + phone) measuring components rendered and commit ms per interaction: composer keystroke, fan-search keystroke, row hover, incoming SSE message (active vs other chat), quote-reply, and picker open. Target: each interaction renders only its own subtree — split Composer so the textarea is its own leaf, memoize fan-list rows and message bubbles with stable props/callbacks (kill inline closures in ChatSurface that re-render Composer/MessageList/ChatHeader when ChatSurface updates, e.g. on SSE or quote), and add a cheap render-count guard test per interaction that fails on base where base over-renders (otherwise prove it with a mutation). One small PR per fix, tagged "NRB".
```

### 27. Relay contention & backpressure (NRL)

```text
Measure relay contention on a seeded stack with fake OnlyFans while background scrapes, tx-ingest, storyboards, a concurrent SQLite write lock, and a slow/wedged proxy run alongside user chat opens and /img bursts. Scoreboard: event-loop lag, to_thread queue wait against the thread pool (and AnyIO's worker pool), lane rejections, duplicate upstream /img fetches per cache key per account, and SSE/WS persist-queue depth / displaced / oldest age (add oldest age if untracked). Target: user p95 within 1.2x of idle; single-flight non-Range /img misses (1 upstream fetch per cache key per account, share the cached file never the StreamingResponse, keep Range out, always release the lane slot); expose persist stats counts on health/admin endpoints safely without weakening auth gates; and 0 displaced frames under burst (or prove poll recovery). Do NOT rewrite of_client.py to async here — treat AsyncOFClient as a gated follow-up (via prompt #5 in Claude) only if this scoreboard proves thread-pool wait dominates. One small PR per fix, tagged "NRL".
```

### 28. OF Mirror latency (NSI)

```text
Benchmark the OF Mirror pages (/of-manager/..., app/lib/ofMirror*.ts, app/public/of-mirror/, OfMirrorFrame.tsx) on desktop + phone against a seeded local stack with fake OnlyFans (never prod or real OF): cold open, thread/section switch, typing, idle wake-ups, and live-update bursts (React guards in #13/#26 do not apply to mirror iframe/DOM code). Check seed/hydration integrity first; then cut wholesale DOM rebuilds (full innerHTML repaints), serial boot waits, and unbatched DOM/storage churn. Focus on the hottest mirror pages (messages, home, vault, notifications, stats) unless the scoreboard flags another. One small PR per fix, tagged "NSI", with measured before/after and a cheap count guard test.
```

### 29. End-to-end send latency (NSL)

```text
Benchmark the full human send path on /messages-pro/{acct}/{fan} (plain text, vault media, PPV, and quoted reply) both idle and while background automation sweeps run (against fake OnlyFans). Measure each hop: submit click -> optimistic bubble paint -> relay POST ack -> SSE reconciliation, plus retry and failed-send recovery. Target: optimistic paint <16 ms, zero queueing behind background automations on the user lane, p95 relay overhead <25 ms (excluding fake OF RTT), and strict dedup/idempotency (0 double-sends, 0 lost sends, 0 duplicate bubbles on SSE race). Add a guard test for send-under-automation-load and SSE-before-HTTP-ack reconcile. One small PR per fix, tagged "NSL".
```

### 30. Automation clashes & timers (NAC)

```text
Run 7 virtual days on a seeded stack (2+ creators sharing fan ids, FakeOF, stubbed LLM), driving real webhook_dispatch -> automation_executor (virtualize UTC, monotonic waits, and write pacing). Replay the same seed in both orders, stall before lease and wire, cross midnight/DST, retry and restart mid-job. Collide welcome/followup, wcfi/mass-reply/full_ai instant replies + sweeps + picture retries, old rhythm_resume against a newer pause, human/funnel takeovers, tip/PPV unlock against post-buy/aftercare, and proactive senders (nudge_online, promo_reactivate, autoreply, priority_mass, mass_premade) against 1:1 chats and unsends. Scoreboard per clash: expected vs actual FakeOF sends in order, owner, due->fire delay, scheduled_jobs, fan_lease, rhythm state, cooldowns. Target: 0 double-sends, lost eligible turns or paid deliveries, live lease steals, stale delayed fires, quiet-hour/pause/brake violations, stuck jobs or cross-account leaks. Preserve intentional multi-bubble sends and picture-before-words; never flatten or change delay distributions, randomness, or layer behavior in rhythm.py or pacing.py — fix only coordination/state guards (lease holders, stale job tokens, ownership checks, MAX cooldowns, exclusion stamps). Keep the smallest failing seed per bug as a deterministic, no-sleep guard. One small PR per fix, tagged "NAC".
```
