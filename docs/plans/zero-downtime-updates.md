# Zero downtime for chatters during updates (v4)

Goal (owner 2026-12-10): chatters don't notice an update. Chats they can already see stay readable. A message sent during a restart waits as "Waiting to send", then goes out by itself, exactly once. Creators on other Cells keep working the whole time.

Labels: measured / inferred / guess. v1 was reviewed by Codex and Gemini; both said "redirect". This version takes in their findings (log at the bottom).

## Where we are (code map 2026-12-10)

- **Restarts:** each Cell runs one relay. A deploy recreates it in place (`fleet.py:1587-1651`): SIGTERM, then drain, then boot to `/livez` in about 6 s (measured, p3 drill). Routine gap: see "Measured: gen 57" below.
- **Edge:** Caddy has no retry, so a restarting Cell answers 502 at once (`fleet.py:631-716`). The browser counts a Cell as down after its 3.5 s paint cap (`cellInbox.ts:5`), then greys that Cell's Creators. Other Cells keep working (measured: 66 s and 16 s of grey during the cut waves).
- **Read cache:** IndexedDB holds chats plus messages for 30 threads (`providers.tsx:35`). It is saved as one JSON blob every 4 s (`rqPersister.ts:45`).
- **Sends:** each send carries an `X-Op-Id`. The ledger dedupes it only in Cell mode (`send_ops.py:331-336`). The composer's `anchor()` call doesn't pass `ledger=True` (`server.py:3476`). The browser queue lives in memory (`sendStash.ts:37`), so it's gone on reload and nothing retries by itself.
- **On boot:** every `claimed` row becomes `uncertain` (`send_ops.py:97-106`).
- **Shutdown:** the uvicorn graceful window is 5 s (`Dockerfile:103`). After it, the automation drain gets up to 45 s and the registry drain up to 15 s, all inside Docker's 75 s grace (`docker-compose.yml:38`). An open composer POST can be killed after 5 s and turn uncertain.
- **Health check:** `/livez` answers before egress opens (`fleet.py:1631`), so a green probe doesn't mean the Cell can send yet.
- **Sessions:** data Cells check `oi_actor` locally for 15 min (Ed25519 + `agency_copy`, `actor_token.py:110-136`; measured by reading the code). So a Control restart mostly blocks sign-in and the Cell map. But `actorRenew.ts:24,36` blocks reload on `POST /auth/actor`.
- **Cell map:** `/auth/cells` is deliberately never persisted (`cellMap.ts:16`). A stale `grant_gen` would show chats whose access was revoked.
- **Missed messages:** OF replays nothing after a WS reconnect. Catch-up on socket open (`open_catchup.py`) only covers some chats.
- **Live AE:** it is still on parallel run. The old single relay serves the AE site and ignores `X-Op-Id`.

## Rejected
- Standby overlap (v3, second relay process on the Cell DB): see P0.
- Full blue/green relay (two complete relays per Cell): every process runs singletons (WS pump, automation supervisor, run slots, tx ingest, proxy rebalance, retention) with no leader lock → every automation would fire twice during overlap (inferred). ADR 0063: double send worse than downtime. Owner 2026-12-10 asked "allow double send and watch it?" → answered no for automations; overlap only for chatter traffic (P0).
- Persisting the Cell map: breaks revocation.
- Bigger read cache now: one-blob persister stalls main thread.
- A persistent SQLite hold for deploys: stays locked on abort.

## P0. Pre-drain, then fast swap (v4; replaces v3 standby overlap)
v3 standby overlap rejected 2026-12-10 by Codex + Gemini (measured in code): a second process on the Cell DB runs `send_ops.install()` at boot and flips the live relay's `claimed` rows to `uncertain` (`send_ops.py:106-121`); cookie/session lock, pacing gates, writes-off and send-echo stash are process-local (`of_client.py:151-166`, `of_pacing.py:164`, `account_health.py:124`, `sends_inflight.py:7-20`); nft egress is bridge-scoped and `oi-epoch watch` only stops the known service (`fleet.py:1485-1492`, `oi-epoch:399-403`). Fixing all that is bigger than the gap it hides.
- Before stop, deploy calls loopback `POST /_local/drain` on the **live** relay: automation executor stops claiming, in-flight runs finish (cap 45 s); pumps/SSE/reads/composer sends keep serving chatters the whole time.
- Image is already loaded on the Box (`docker load` before the Cell step).
- Then swap in place: stop (fast: automations already drained; HTTP graceful covers composer POSTs) → start → `/livez?cell=` ready. Boot measured 6.0-6.5 s (p3 drill). Target chatter-visible gap <= 10 s, hidden by P1 outbox (sends wait) + P3 (cache reads, chip, 2 s probe, GET dial retry).
- Drain endpoint failing or timing out → deploy proceeds with today's path (drain inside SIGTERM).
- Next app: same idea later only if T0 shows its restart gap matters (compose couples app to relay).

## Safety nets (behind P0)

### P1. Durable outbox in the browser
- **Save before sending:** the send goes into IndexedDB (`oi-outbox`, keyed by opId) *before* the first POST. Each row holds the exact request (account, fan, text, vault media ids, price, reply-to) and the principal (user id + agency).
- **What gets queued:** transport errors, bare 502/503/504, 503 `writes_paused`, and 409 `cell_held`. The bubble shows "Waiting to send", with no red and no retry button.
- **Replay only through the ledger:** replays reuse the same opId, and only where the ledger is proven. The composer's `anchor()` gets `ledger=True` in Cell mode. A bare 502 may hide a send OF already accepted; the replay is safe because the ledger answers with the stored result, or with `op_uncertain` if the relay died mid-send.
  - Where `X-Op-Id` is ignored (the old relay), the outbox stays **off**. Today's manual retry remains there.
- **Uncertain sends:** never retried automatically. The chatter is asked to check the chat, as today.
- **One flusher per browser:** a `navigator.locks` leader flushes the outbox, oldest first, one fan at a time, so two tabs can't race on one opId.
  - Before each replay it looks the Creator's Cell up again in the live map, in case the Creator moved.
  - It flushes after the Cell reports **ready** (P3), not just `/livez`.
  - The chatter can delete a queued bubble. The delete takes the same lock.
- **Principal check:** after a reload, a row is replayed only if its principal matches the current session. Otherwise it is shown as "not sent".
- **Ledger answers on replay:**
  - `op_pending` means the first try is still `claimed`. The outbox waits and asks again; it does not treat this as uncertain.
  - `op_conflict` means the body digest differs. The bubble says "check the chat" and the outbox never mints a new opId. The row stores the exact body bytes, so a replay's digest always matches.
- **Order and age:** a new send to a fan who already has a queued row waits behind it. A row older than 10 min becomes "not sent", so a laptop waking hours later doesn't send into a changed chat.
- **Creator moved:** a move or carve copies the whole frozen DB, so ledger rows reach the new Cell (inferred, `cell_move.py:310-336`, `cell_carve.py:482-490`). T3 proves this with a fault test.
- **Uploads:** a send with a fresh upload still in progress goes into the queue only once the upload finishes. If the page reloads with an upload unfinished, the bubble shows "not sent, attach again", never a send without the media.

### P2. Drain that fits the grace window
- **New sends paused:** SIGTERM sets an in-memory `draining` flag. *New* composer sends get 503 `writes_paused` and refused, which P1 queues. Sends already admitted keep their wire permit and finish.
- **Budget, all inside `stop_grace_period` (120 s, `docker-compose.yml`):** HTTP graceful 35 s (`Dockerfile:108`), automation drain 45 s, 30 s after a deploy pre-drain (`automation_executor.py:191-192`), registry 10 s, persist 5 s (`events_persist.py:18`). If drain overruns, we log it and count it in T0.
- **Deploy check:** the deploy waits until `/api/cell/hold` reports in-flight = 0 (read-only) before stop, capped at 30 s.

### P3. The browser sees each Cell separately
- **Readiness:** `/livez?cell=<id>` goes through the existing `X-Cell-Id` routing (`fleet.py:660-663`) and answers `ready` only when egress is open and the epoch is owned.
- **Banner:** the updating banner and the outbox flusher watch the chatter's own Cells. The banner shows only when **every** Cell the chatter uses is down. Its "back in 5 minutes" text goes.
- **Creator chip:** a Creator on a Cell that is down shows a small "updating, sends wait" chip instead of grey. Its chats read from the cache, and that Cell is probed every 2 s until ready (not 10–60 s backoff), then its queries refresh.
- **Caddy:** a dial retry of about 2.5 s for GET only (a split matcher), less than the 3.5 s paint cap. POSTs are never retried at the edge.
- **Reload while Control restarts:** `actorRenew` stops blocking reload. A cached `oi_actor` is still valid on Cells for 15 min.
- **Cells roll deploy notice, 0 s, no sleep:** `cell_deploy.py` posts `deploy_notice` with `in_s=0` to Control right before Control's swap and never waits (owner: no extra waits). With a deadline already past, the reducer opens no countdown modal (`deployNotice.ts` `open: a.until > a.now`); tabs then poll `/api/build-id` for the relay's `LINGER_S` (600 s) and show the "updated — reload" toast once Control's app is new. ASSUMPTION (inferred): every tab loads the app from Control's origin, so Control's build is the one to watch; posting before Control, not before the first Cell, keeps the 600 s poll window clear of a long roll. Chatters also see the per-Cell banner, which says sends queue and go out when the update ends. The non-Cells relay keeps `announce-update.sh`.

### P4. No lost fan messages
- **Catch-up:** extend `open_catchup` with overlapping scans and per-thread backfill. Each thread pages back to the newest message we already hold for that thread, not one newest-message time per account.
- **Limits:** it only reads and stays within the 429 budget. Late rows are fine (memory: the DB is a best-effort cache of OF).

## Tickets

| # | Ticket | Checks |
|---|---|---|
| T0 | Measure the routine `fleet.py deploy` gap per Cell on the Cell stack: grey seconds, failed reads, uncertain sends, drain overruns, app/Control gap. Probe every 1 s. **OF calls counted separately from ledger rows.** | reviewer |
| T1 | P2: in-memory draining flag, shutdown budget, `stop_grace_period` 120 s, read-only wait for in-flight before stop | codex |
| T2 | `/livez?cell=` reports `ready` (egress open + epoch owned) and `ledger: on`; the outbox works only when ledger is on. The composer already goes through the ledger in Cell mode (`send_ops.py:333`), so there is no anchor change. | codex |
| T3 | P1 outbox: reducer + IndexedDB, save before POST, `navigator.locks` flusher, principal check, upload rules, op_pending wait, op_conflict = check the chat, 10 min age limit, order per fan, bubble states, vitest tables. Ledger fault tables (lost ACK, pending, conflict, Creator moved) land here. | fable |
| T4 | P3: per-Cell banner + chip + 2 s probe while down, GET-only Caddy dial retry, non-blocking actorRenew | codex |
| T5 | P4: catch-up per thread with overlap | codex |
| T6 | Drills: kill during an OF call, revoke mid-queue, two-tab flush and cancel, drain overrun, actor token expiry during Control downtime | reviewer |
| T7 | Proof on the real path: rolling deploy with a chatter typing on Cell A and one on Cell B. B sees nothing. A sees the chip, the send goes out by itself once, and OF shows exactly 1 message plus 1 ledger row. Screenshots + DB row. | reviewer |

**Done:** T7 green, all measured. Chatters see 0 failed reads in cached chats, make 0 manual retries, and get 0 double sends, and other Cells are untouched.

**Old relay (AE site):** gets only P3's banner fix until the Cell cut. Making the old relay ledger-safe is a separate decision. No owner decision is needed for this plan.

## Measured: gen 57 (first Cells roll with P0)
- Swap gap per Cell (measured): s02 10.0 s, s04 8.9 s, s05 8.9 s, s03 16.7 s, s01 Control 19.9 s.
- Roll probe: 63 samples, 1 login 502 at 00:14:06 during the Control swap; no other red.
- All 5 old relays answered 404 on `POST /_local/drain` (they predate it), so every Cell ran the SIGTERM fallback (drain inside SIGTERM). The next roll is the first with a real pre-drain.

## What breaks this plan
- T0 shows a gap over 2 min per Cell. Then we need a warm boot with egress closed during drain (a new design round).
- T0 shows the app/Control gap matters. Then we bring back Next blue/green, which first needs app and relay decoupled in compose.
- OF accepts a send but the ledger stays `claimed`, and the process dies. That send is `uncertain` by design, so the chatter checks it. We accept this and count it in T0.

**Order:** T0 → T2 → T1 + T3 → T4 + T5 in parallel → T6 → T7.

## Review log
- 2026-12-10, Codex: redirect. Adopted: ledger boundary, drain budget, save before POST + tabs, readiness ≠ livez, per-thread catch-up, fault-test ticket, OF-call count. Deferred cache expansion and Next blue/green.
- 2026-12-10, Gemini 4 Neon: redirect. Adopted: grace overflow, `cell_held` handling, tab lock, uploads, Caddy retry < paint cap, don't persist Cell map, actorRenew, compose coupling, Cells already verify sessions (P5 session work dropped), `/livez?cell=` in place of a new route, in-memory flag in place of a SQLite hold.
- F1 2026-12-10, Fable gate: continue with 3 fixes. Adopted: T2 re-scoped (the anchor already goes through the ledger), op_pending waits and asks again, op_conflict means check the chat plus exact body bytes, age limit, order per fan, T6 split, ticket order. Check run: ledger rows travel with move and carve (whole DB copy, inferred); a T3 fault test proves it.
