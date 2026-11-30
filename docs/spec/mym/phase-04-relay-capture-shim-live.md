# Phase 04 — Relay capture loop, Shim and Live connection

**Objective.** A MYM Creator's chats reach the Relay the way Fansly's do: every MYM wire row the Relay needs is proven or ruled out in MYM's recipes doc, the MYM Shim answers the OnlyFans client's methods from scrubbed captured fixtures and passes the Capability test, and the MYM Live connection turns MYM's event stream into exactly one persisted row and one automation trigger per message, all still unregistered.

## Problem Statement

An agency owner who adds a MYM Creator expects her chats to show up, be persisted and wake the same automations an OnlyFans or Fansly chat does. Today the Relay knows nothing of MYM beyond logged-out bundle strings: nobody has recorded what MYM actually sends, so no field can be trusted (Fansly's cost was in names that lie: unread meaning, id width, time and money units). There is no client that answers the Relay's OnlyFans-shaped calls from MYM, and no Live connection: MYM has no websocket, only a server-sent-event stream of thin frames that say which chat changed, so a naive port would either miss messages, mark chats read behind the Creator's back (MYM's creator view acks on open, and on OnlyFans a plain thread GET marked chats read, ADR-0050), double-persist on replay or hammer MYM with polls.

## Solution

Build in two tiers.

Pre-login, with no captured evidence: the MYM Live connection (`MymLive`) as a self-contained, unregistered module. It reads the event stream through `httpx` streaming with a generic server-sent-event parser, keeps a reconnect/degraded state machine, fetches a thread per `message.created` (debounced), runs the Chat-list resync (60 s, 30 s degraded), dedupes with a wall-clock cutoff, a per-fan cursor and a bounded id ring, never calls ack or nack, and yields the same event dicts `FanslyWebSocket` yields. It talks to MYM only through the OnlyFans client methods the Shim will answer (`get_messages`, `list_chats`), so its message handling needs no MYM message shape. Fake-clock tests pin its budget; a step-5 tracer pushes synthetic frames through the Relay's receipt path (`events.handle_event`): one row, one trigger, a replay still one, a delete evicts once. The ws pump's catch for Phase 03's `SessionDeadError` waits in Phase 03's deferred **Typed session death** ticket, so no shared Relay path changes for an unregistered Platform.

Logged-in (uncertified creator): the Shim's identity method on the measured `/creators/me` shape, and the stream-auth row ticket 08 already measured. Certified (a chat, a fan message, a thread or a frame exists only once MYM certifies the creator, ticket 08 item 4): one free Capture session loop that fills MYM's recipes doc row by row, with a Trap list row each for unread source, purchase visibility, id width, time units, money units and currency switch, plus a stream-auth row; a read-only, parser-only event-stream tail (the `fansly/tail_ws.py` precedent) because the rig's recorder cannot see a fetch-streamed body; the MYM Shim built from scrubbed fixtures, with every method built, Unsupported, Blocked or Live-check; the Capability test run on it; the pump test re-run on recorded frames; the id-width migration if the ids need one; and the MCP consent route researched.

## User Stories

Tiers: `[pre-login]` (now, no captured evidence), `[logged-in]` (Sandbox sessions, uncertified creator OK), `[certified]` (needs a chat, a fan message, a thread or a frame, which an uncertified creator cannot get: ticket 08 item 4). `[deferred]`: see Phase 03's **Typed session death** ticket.

1. [pre-login] As the Relay, I want a MYM Live connection object that offers `events()`, `stop()` and `send_typing()` exactly as `FanslyWebSocket` does, so that the existing ws pump can drive it unchanged once Phase 05 registers it.
2. [pre-login] As the Relay, I want `events()` to yield only `{"api2_chat_message": <OnlyFans-shaped message>}` and `{"chat_message_deleted": {"id": str, "fan_id": str}}`, so that the Relay's existing receipt and transcoder routes handle MYM with no new branch.
3. [pre-login] As the Relay, I want a server-sent-event parser that follows the text/event-stream rules (field lines, `data` joined by newlines, blank-line dispatch, `:` comments ignored, CR/LF/CRLF endings, a frame split across chunks reassembled, a partial frame at stream end discarded), so that frames are read correctly whatever chunk boundaries MYM's edge uses.
4. [pre-login] As the Relay, I want the stream opened as `GET styx.mym.fans/v1/messaging/events` with `Accept: text/event-stream` and exactly the auth headers and cookies Phase 03's header builder returns for the stream (Bearer per D-live today), re-read on every connect, so that a refreshed credential is used without restarting the pump and the stream-auth row's finding (Bearer, or the cookie + `x-platform` form the fan app was measured using) lands in Phase 03's builder, not here.
5. [pre-login] As the Relay, I want each `message.created` frame (fan side and creator side) to schedule one thread fetch for that fan, debounced 250 ms per fan, and a frame for a fan whose fetch is in flight to mark it for exactly one more fetch after, so that a burst of frames costs one newest-page `get_messages(fan, limit=20)` and a frame landing mid-fetch is never lost.
6. [pre-login] As the Relay, I want a creator-side `message.created` to yield its message with `fromUser.id` = the Creator, so that the transcoder routes it as `Outbound` (cache bust only, never persisted; `event_transcode_decide.dm_key`), the Fansly behaviour, not as the persisting `Echo` form.
7. [pre-login] As the Relay, I want a `message.deleted` frame to yield `chat_message_deleted` once per message id, so that unsend reaches the existing receipt-path unsend handling (`events.handle_event` → `drop_unsent_thread_pages`).
8. [pre-login] As the Relay, I want `typing`, `chat.read`, `message.updated`, `bye` and any unknown frame type dropped without a request, so that no frame type the Relay does not use costs a MYM call.
9. [pre-login] As the Relay, I want a Chat-list resync on every stream open and every `reset` frame, then every 60 s while streaming, so that a frame the stream never sent is still found.
10. [pre-login] As the Relay, I want the stream treated as degraded after an open answered 404, 429, 501 or 503, or after 5 consecutive failed connects or drops, with the resync every 30 s and the stream retried after 5 minutes, so that a broken stream degrades to slow polling instead of a reconnect storm.
11. [pre-login] As the Relay, I want ordinary drops reconnected with jittered exponential backoff from 1 s to 30 s (the `FanslyWebSocket` constants), and the degraded counter reset by a stream that delivers a frame, so that a flapping edge recovers fast.
12. [pre-login] As the Relay, I want the resync to page the chat list and a thread fetch to page older messages with `before_id` back to each fan's cursor, at most 5 pages per walk, logging a gap with ids only when the cap stops it, so that a long silence loses nothing silently and never pages without end.
13. [pre-login] As the Relay, I want a wall-clock cutoff taken when `events()` starts, so that messages created before it set cursors but yield nothing, messages created after it yield even when the first resync finds them, and a Relay restart never replays history.
14. [pre-login] As the Relay, I want a per-fan cursor (`createdAt` plus the ids seen at that `createdAt`) and a bounded id ring (512, the `FanslyWebSocket` size), so that a message reached by both a frame and a resync, by a replayed frame, or at the same timestamp after ring eviction is yielded once.
15. [pre-login] As the Relay, I want at most one MYM request in flight per Creator besides the stream itself (thread fetches and resyncs share one worker), so that a steady-state Creator costs 1 stream, 1-2 list walks a minute and one thread walk per burst, each walk at most 5 wire requests.
16. [pre-login] As the Relay, I want a 429 with `Retry-After` on any of the Live connection's requests to hold every one of them until the cooldown ends, so that MYM's rate limit is honoured once, not per request kind.
17. [pre-login] As the Relay, I want a 401 on the stream open to force one token refresh through Phase 03's client and reopen once, and a refresh rejection to leave `events()` as Phase 03's `SessionDeadError`, so that a dead session ends the Live connection with a typed reason.
17b. [pre-login] [deferred] As the Relay, I want the ws pump to park on `SessionDeadError` as it parks on `of_ws.SessionDead`, so that a dead session parks the pump instead of retrying every 10 s forever (`service/server.py` generic `except Exception`). Part of Phase 03's deferred **Typed session death** ticket: it edits `server.py` for a Platform not yet registered.
18. [pre-login] As a Creator, I want the Live connection never to call `/v1/chats/{fan}/ack`, `/nack`, `/typing` or any client method that marks a chat read, so that the Relay reading my chats never sends a read receipt to my fans.
19. [pre-login] As the Relay, I want `send_typing()` to return `False` without a request, so that typing stays off until an ADR-0070 Live check lifts it.
20. [pre-login] As the Relay, I want `stop()` to end a blocked stream read within one second, so that eviction and shutdown never hang on an idle stream.
21. [pre-login] As the owner, I want Live connection log lines to carry frame types and ids only, never a token, header, body or message text, so that the Relay log, which is not gitignored, never holds a fan's words or a credential.
22. [pre-login] As a developer, I want fake-clock tests that run `events()` over simulated minutes and count wire requests by kind, concurrency and timing, including paging, `reset` bursts and reconnects under one cooldown, so that the budget in stories 5, 9-12 and 15-16 is pinned without real time or network.
23. [pre-login] As a developer, I want a step-5 tracer that feeds `MymLive.events()` output through the Relay's receipt path and sees: one synthetic inbound frame → exactly one persisted inbound row and one automation trigger; the frame replayed and a resync naming the same chat → still one; a creator-side frame → zero rows; a delete frame → one thread-cache eviction, so that step 5's check holds before any capture.
24. [pre-login] As a developer, I want the MYM Live connection to stay unregistered (no registry entry, no Backend module `ws()`), so that no Creator's pump can start on it before Phase 05.
25. [pre-login] As a developer, I want the `mym/` test files picked up by `scripts/run-tests.sh`, so that the full suite runs them.
26. [logged-in] Done: ticket 08's first sitting (2026-11-30) settled account ids, relay-egress token use and refresh, stream auth and the tier split (items 1-3, 6, 7). Its items 4-5 (account-wide delivery, id types) are re-measured by hand once certified (Phase 03 stories 37-38), before story 27 here.
27. [certified] As the owner, I want one free Capture session loop on the Sandbox accounts (creator :9263, fan :9264) in the Platform recipe's action order 1-7 (13 only if MYM offers a free subscription, else Phase 05 after the paid one), one row per run, every row marked proven or ruled out with the captured request or frame named, and the exact media and avatar hosts seen recorded for Phase 05's `/img`, so that each Blocked method becomes built or Unsupported on evidence.
28. [certified] As the owner, I want MYM's recipes doc to hold a Trap list row for unread source: which field carries a chat's unread state, which of `/v1/chats/status_counts` and `/v1/chats/messages/unread` matches the creator's badge, and whether opening the stream, the list walk or the thread walk marks anything read, measured from Relay egress with the exact request shapes `MymLive` sends (newest page, `before_id` pages, list pages), no browser tab on that chat, unread before and after each, so that read safety and the UNREAD_TOTAL Lack rest on measurement.
29. [certified] As the owner, I want a Trap list row for id width: the JSON type and width of chat, fan, message and media ids, and whether a chat id equals its fan id, so that ids leave the Shim as strings and a non-integer or out-of-`BigInteger` id blocks the recorded pump test until story 50 lands.
30. [certified] As the owner, I want a Trap list row for time units per field (seconds, milliseconds, ISO, timezone), so that the Shim's `createdAt` the Live connection's cursor compares on is right.
31. [certified] As the owner, I want a Trap list row for money units per field (major or minor units, with or without VAT) and one for currency switch (what MYM's reference-currency setting changes on old and new rows), recorded from the creator's free pages, so that Phase 05's currency-safe revenue lane starts from measured fields (ADR-0083).
32. [certified] As the owner, I want a Trap list row for purchase visibility listing every creator-side surface where a sale could appear (incomes, chat rows, notifications, stream frames), with its proof cell left to Phase 05's Proof purchases, so that the revenue lane knows where to look before any money moves.
33. [certified] As the owner, I want the stream's real frames recorded by a read-only tail that runs only `MymLive`'s transport and parser (no resync, no thread fetch) over the captured session from the Relay's egress, writing frame types and field names with ids replaced, because the rig recorder only saves a body at `loadingFinished` and a stream never finishes, so that the frame fields `MymLive` reads are confirmed or corrected without running reads not yet qualified.
34. [certified] As the owner, I want the tail sitting to record heartbeat, `bye`, `retry`, `reset`, frame `id` and whether a reconnect with `Last-Event-ID` replays, token-expiry behaviour, and that frames arrive incrementally (not only at close) from Relay egress, so that the reconnect state machine is tuned to MYM, not guessed.
35. [logged-in] As the owner, I want a stream-auth row in the recipes doc stating ticket 08's measurement: the creator app opens `/v1/messaging/events` with `Authorization: Bearer <accessToken>`, no cookies, no `x-platform`; from plain Python Bearer is 200 `text/event-stream` and none is 403, so that Phase 03's header builder already carries what the stream needs. Measured; the row is written when the recipes doc is created.
36. [certified] As the owner, I want scrubbed fixtures (synthetic ids, placeholder text, no token, cookie, email or real handle) made from the capture, so that shape tests run offline and nothing live lands in git.
37. [certified] As the Relay, I want a MYM Shim (`MymShimClient`) that answers the OnlyFans client's methods in OnlyFans's response shape from MYM's styx and api hosts through Phase 03's client, every id leaving as a string, so that every Relay caller works on a MYM Creator unchanged.
38. [certified] As the Relay, I want every Shim method that has no MYM equivalent marked `platform_unsupported`, every one not yet captured marked `platform_blocked`, and every Fan-facing write built from capture marked `platform_live_check`, `mark_chat_read` and `mark_all_chats_read` (an ack is a read receipt) included, so that the Side-effect gate refuses before any send, claim or write (ADR-0068, ADR-0069, ADR-0070).
39. [certified] As the Relay, I want fan-list methods marked Unsupported (MYM shows no creator fan-list endpoints) unless the capture finds one, so that list automations refuse honestly.
40. [certified] As the Relay, I want the Shim's messages never to carry `tipAmount` or a positive `price` in this Phase, so that a Live connection frame banks no money; whether the Live path ever banks is Phase 05's revenue-lane decision (ADR-0055, ADR-0083).
41. [certified] As the Relay, I want the Shim's sends to follow the Signer decisions: text and PPV on `POST /v1/chats/messages` unkeyed and never blindly re-sent, voice/audio offers on `POST /v2/chats/messages` with the `Idempotency-Key` Phase 03's client derives, so that a retried send never doubles.
42. [certified] As a developer, I want shape tests on the scrubbed fixtures for every built read, the message/chat-list shapes the Live connection consumes, and every built write replayed against its captured request over a fake transport, so that a MYM field rename fails a test, not a Creator's inbox.
43. [certified] As a developer, I want the Capability test run on `MymShimClient` before registration, so that a reachable OnlyFans client call the Shim neither answers nor marks fails now, not at Phase 05.
44. [certified] As a developer, I want every marker reason the Shim raises listed in the recipes doc with the capture or grant that lifts it, so that Phase 05's Lift table is a copy, not a re-derivation.
45. [certified] As a developer, I want the pump test re-run on recorded frames and a recorded thread page through the real Shim's `get_messages` over a replay fake, plus a tip-shaped recorded message leaving zero `Transaction` rows, so that one row, one trigger, replay-still-one and no banking hold on MYM's real wire.
46. [certified] As a developer, I want the recorded tail to confirm whether the stream delivers `message.created` for a chat that is not open, so that the Chat-list resync's role (safety net vs only source) is measured.
47. [certified] As the owner, I want the MCP consent route researched on the certified creator (server URL, metadata, dynamic client registration, loopback `127.0.0.1` redirect, tool coverage of chat list/read/send, PPV and media sell, fans, revenue, push), with the finding written as ticket 07's answer, so that D-route and D-login are re-decided on evidence only if chat and revenue are covered.
48. Cut: folded into the `[certified]` relabel of stories 27-46 (ticket 08 item 4 settled the tier split).
49. [logged-in] As the Relay, I want `MymShimClient.me()` to map `GET api /creators/me` (Phase 03's client `me()`) to the OnlyFans `OfMe` shape (`id` as a string, `username`, `name`, `avatar`, `header`), tested on a scrubbed `/creators/me` fixture built from Phase 01 story 19's value shape, so that Phase 02's Identity swap, verify-app's browser fixture and the recovery probe read one mapping. It is the one Shim method an uncertified creator gives evidence for (ticket 08 item 1); Phase 02 consumes it (moved from Phase 02, Six hats G2c).
50. [certified] As the owner, I want the id-width migration in this Phase, if the id-width row (story 29) shows any chat, fan, message or media id that is not an integer within `BigInteger` (likely: the creator id is a 36-char uuid, ticket 08 item 1), cut with the single-alembic-head gate and tested on the `_harness` temp DB, never `service/chatterly.db`, so that story 45 has an owner and ids are known from a first chat before any column changes.

## Implementation Decisions

- **Owns.**
  - `mym/mym_live.py`: `MymLive` (the MYM Live connection) and its server-sent-event parser. Pre-login.
  - `mym/test_live.py`: parser, state machine and fake-clock budget tests. Pre-login.
  - `service/tests/test_mym_live_pump.py`: the step-5 tracer, later re-pointed at recorded frames. Pre-login, extended at certified.
  - `service/server.py` ws pump: the existing `except SessionDead` widened to Phase 03's `SessionDeadError` (same invalidate, mark-dead and park), with one case in `service/tests/test_ws_session_dead.py`. Deferred (story 17b, Phase 03's **Typed session death** ticket).
  - `scripts/run-tests.sh`: one "MYM (mym/test_*.py)" block in the Fansly block's form, added by whichever of Phase 03 or Phase 04 lands first.
  - `mym/RECIPES.md`: MYM's recipes doc, holding the capture row table (status, run, evidence file), the recipes, the Trap list, the stream-auth row, the marker-reason list and the loop prompt section. Certified.
  - `mym/tail_events.py`: read-only, parser-only stream tail over the captured session. Certified.
  - `mym/mym_shim.py`: `MymShimClient`, the one whole MYM Shim, on Phase 03's client. Its `me()` is logged-in (story 49); the rest certified.
  - `mym/fixtures/`: scrubbed captured fixtures. The `/creators/me` fixture logged-in; the rest certified.
  - `mym/test_shim_shapes.py`: shape and write-replay tests. Certified (the `me()` case logged-in).
  - The id-width migration under `service/db/migrations/` and its test, only if story 50 needs one. Certified.
  - `service/tests/test_platform_capability.py`: one case that runs the existing `failures()` on `MymShimClient` through a module namespace, the file's own `_Module` precedent. Certified. Phase 05's registration makes the main case cover MYM; this case then goes.
  - `.scratch/mym-relay/issues/07-mcp-oauth-route.md`: its `## Answer`. Certified.

- **Interfaces.**
  - `MymLive(client, *, transport=None, clock=time.monotonic, wall=time.time, sleep=asyncio.sleep)`. `client` is the MYM Shim (or a fake in tests); `MymLive` uses only `client.get_messages(fan_id, limit=, before_id=)` and `client.list_chats(limit=, offset=)` in OnlyFans shape (both synchronous, called through `asyncio.to_thread`), `client.account_id`, `client.proxy_url`, and Phase 03's header builder and forced refresh. `transport` is an async callable `(url, headers) -> async context` yielding `(status, retry_after, async byte chunks)`; the default is a small adapter over `httpx.AsyncClient.stream("GET", ...)` with the client's proxy, exercised by one test against a local `httpx.MockTransport`.
  - `async MymLive.events() -> AsyncIterator[dict]`, `MymLive.stop() -> None`, `async MymLive.send_typing(fan_id) -> bool` (always `False` in this Phase).
  - The parser is a pure incremental function inside `mym_live.py`: feed byte chunks, get complete `(event, data, id, retry)` frames. `id` and `retry` are parsed and ignored.
  - The one place `MymLive` reads MYM frame fields is a single translate function over the thin frame (`v`, `type`, `fan`, `from`, `side`, `msg`, as the logged-out bundle names them), so the capture's correction lands in one function.
  - `MymShimClient`: the OnlyFans client's method names, signatures and OnlyFans response shapes, with `Shim = MymShimClient` exported for Phase 05's Backend module. Exact methods built are whatever the capture proves; the rest carry markers. The chat list reads MYM's top-level `data` (measured on the fan replay, 2026-11-30).
  - `mym/tail_events.py`: `python mym/tail_events.py <session file> <out dir>`, runs `MymLive`'s transport and parser only, prints frame type counts, writes one scrubbed line per frame; never prints a token or body.

- **Schema.** None before the id-width row; Idempotency-Key needs no column (Six hats reconcile). If the id-width row finds non-integer or out-of-range ids, story 50 owns the migration, with the single-alembic-head gate, and story 45 waits on it.

- **Contracts.**
  - Live connection → pump: the `FanslyWebSocket` event contract, unchanged (`service/server.py` ws pump, `register_pump`). `api2_chat_message` carries the Shim's OnlyFans-shaped message: string `id`, `createdAt`, `fromUser.id` (the fan for inbound, the Creator for an outbound), `text`, no money fields in this Phase.
  - MYM → Live connection: `text/event-stream` over `GET https://styx.mym.fans/v1/messaging/events`, auth exactly as Phase 03's header builder returns it, read with `httpx` streaming (already in `requirements.txt`), the client's proxy if it has one.
  - Errors: Phase 03's `SessionDeadError(reason)` leaves `events()` and the pump parks on it (this Phase's pump change); every other error is absorbed by the reconnect loop.
  - Recipes doc rows: status ✅ proven, ⛔ ruled out, 🟡 waiting on Phase 05's Proof purchase (purchase visibility proof only). Each ✅ or ⛔ names the run and the evidence file under `~/Downloads/mym-live-capture/out/<run>/`.
  - Fixtures: synthetic ids of the captured type and width, placeholder text, no `eyJ` JWT prefix, cookie, email, handle or media URL token.

- **State machine.**

  | State | Stream | Resync | Leaves on |
  |---|---|---|---|
  | streaming | open | on open, on `reset`, every 60 s | drop → reconnecting; 404/429/501/503 open → degraded |
  | reconnecting | backoff 1-30 s jittered | on schedule | open → streaming; 5th consecutive failure → degraded |
  | degraded | retried after 5 min | every 30 s | open that delivers a frame → streaming |
  | stopped | closed | none | — |

  A 429 `Retry-After` anywhere sets one cooldown that holds the stream, resync and thread fetches alike. The 401 path (story 17) runs before any of these counts.

- **Dedupe.** A per-fan cursor is `(createdAt, ids at that createdAt)`. Yield a message only if its `createdAt` is at or after the cutoff, it is after the cursor (later `createdAt`, or the same `createdAt` with an id not in the cursor's set), and its id is not in the ring; then advance the cursor and ring the id. Within one fetch, yield oldest first. A walk stopped by the page cap advances the cursor only over what it yielded and logs the gap. A message whose `createdAt` is before its fan's cursor is not yielded; it is counted in one log line with ids only.

- **Read safety.** The client surface `MymLive` may call is exactly `get_messages` and `list_chats`; a test fails on any other call. If the unread-source row shows that the stream open, the list walk or the thread walk marks a chat read, that request stops at that finding and D-live re-opens (see Further Notes); a peek-style request shape (ADR-0050) is the first alternative to try.

- **Capture loop.** Free actions only (recipe order 1-7, 13 under story 27's condition) on the Sandbox accounts, Fansly's loop rules (`fansly/capture/CAPTURE_LOOP_PROMPT.md`): bring the rig up idempotently, confirm the account id, one row per run, snapshot line counts before each action, mark only on a quoted captured line. The loop runs `record.py` with no Capture gate armed (Sandbox writes are authorized; the gate is the Mirror sitting's) and never on a Chrome a gated Mirror sitting holds. The rig runs with `CAPTURE_SITE=mym` and whatever per-site fields Phase 01 has adopted from the Fanvue thread; this Phase adds no rig field. Emailed or SMS codes come only through `request_secret`.

- **Shim.** Copies the `fansly/` layout and markers (`platform_unsupported`, `platform_blocked`, `platform_live_check`, from `fansly/fansly_shim.py`), imports the `service/of_shapes.py` readers and the outbound word guard. styx `/v1` + `/v2` first, `api.mym.fans` for `/creators/me` and pushes, `/app/ajax` only where capture shows no styx equivalent (ADR-0081). Every Lack stays set; this Phase records the evidence for each Lack in the recipes doc and Phase 05 decides the set. `platform_live_check` does not refuse by itself (`fansly/fansly_shim.py` wrapper calls through); caller-side refusal proofs come with registration (Phase 05, ADR-0069/0070), and nothing calls the unregistered Shim before then.

- **Tiers.** Measured (ticket 08 items 4, 7): the uncertified creator reaches `/creators/me`, the stream (200) and an empty chat, and fans cannot see it. So every story that needs a chat, a fan message, a thread or a frame is `[certified]`; only stories 35 and 49 are `[logged-in]`.

## Testing Decisions

Seams, highest first; each test checks external behaviour only.

1. **`MymLive.events()`** with fake transport, client, clock and sleep (`mym/test_live.py`). Tables of synthetic byte streams in, yielded events and the fake's call log (kind, time, concurrency) out. Covers the parser through `events()` (chunk splits, CRLF, comments, multi-line `data`), every frame type, debounce and mid-fetch re-fetch, cutoff (before, after, found by first resync), cursor (same-timestamp after ring eviction, older-than-cursor), ring, paging cap and gap log, the state machine and its timings, cooldown, wire-request budget, 401 → one refresh → `SessionDeadError`, `stop()` latency, `send_typing`, the read-safety call surface and the no-token/no-body log rule (the `case_inbound_frame_logs_once` precedent). One test drives the default transport adapter over `httpx.MockTransport`. No test reaches a private method.
2. **Receipt path, via the step-5 tracer** (`service/tests/test_mym_live_pump.py`): `MymLive.events()` output, tagged with `__account_id` as the pump tags it, passed to `events.handle_event` on a temp account seeded with platform `mym`, the persistence queue drained; asserts Message rows, the faked `webhook_dispatch.on_inbound_message` calls (the trigger, as in `test_fansly_ws_pump.py`), zero rows for a creator-side frame and one thread-cache eviction for a delete. Pre-login on synthetic frames; certified on recorded frames through the real Shim.
3. **ws pump on `SessionDeadError`** (deferred ticket; `service/tests/test_ws_session_dead.py`): a fake Backend `ws()` whose `events()` raises it parks the pump and marks the session dead; a transient error still retries.
4. **`MymShimClient` public methods** over scrubbed fixtures (`mym/test_shim_shapes.py`). Certified; the `me()` case logged-in.
5. **Capability test** (`service/tests/test_platform_capability.py` `failures()`). Certified.

Prior art: `fansly/test_ws_translate.py` and `fansly/fansly_ws.py` (clock injection, ring), `service/tests/test_fansly_ws_pump.py` (tracer shape, temp account, faked dispatch), `service/tests/test_fansly_unsend_event.py` (receipt path), `service/tests/test_ws_session_dead.py`, `fansly/test_shim_shapes.py` and `fansly/fixtures/reads.json`, `service/tests/test_platform_capability.py` (`_Module` namespace).

## Acceptance

Run in the worktree; each block stops on the first failure.

```sh
set -euo pipefail
cd <checkout>
# [pre-login]
nice -n 10 venv/bin/python scripts/run_tests_parallel.py mym -j 8
nice -n 10 venv/bin/python service/tests/test_mym_live_pump.py
grep -qE '^\s*"\$PY" "\$ROOT/scripts/run_tests_parallel.py" "\$ROOT/mym"' scripts/run-tests.sh
! grep -nE '/(ack|nack|typing)\b|mark_chat_read|mark_all_chats_read' mym/mym_live.py
! grep -niE '\bmym\b' service/platforms.py
nice -n 10 venv/bin/python scripts/comment_budget.py --check
```

```sh
set -euo pipefail
cd <checkout>
# [deferred] Typed session death ticket (story 17b)
nice -n 10 venv/bin/python service/tests/test_ws_session_dead.py
```

```sh
set -euo pipefail
cd <checkout>
# [logged-in] Shim identity method (story 49)
nice -n 10 venv/bin/python mym/test_shim_shapes.py
```

```sh
set -euo pipefail
cd <checkout>
# [certified] manual: ticket 08 items 4-5 re-measured by hand (Phase 03 stories 37-38) before these lines
test -f mym/RECIPES.md && test -f mym/mym_shim.py
! grep -n '⬜' mym/RECIPES.md
test "$(grep -cE '^\| \*\*(Unread source|Purchase visibility|Id width|Time units|Money units|Currency switch|Stream auth)\*\*' mym/RECIPES.md)" -eq 7
! grep -nE '^\| .*\| (✅|⛔) \|' mym/RECIPES.md | grep -vE 'out/[^ |]+'
test -n "$(ls -A mym/fixtures)"
! grep -rlE 'eyJ[A-Za-z0-9_-]{10,}' mym/fixtures
nice -n 10 venv/bin/python mym/test_shim_shapes.py
nice -n 10 venv/bin/python service/tests/test_platform_capability.py
nice -n 10 venv/bin/python service/tests/test_mym_live_pump.py
# story 50, only if the id-width row needs a migration: one alembic head
(PYTHONPATH=. venv/bin/alembic -c service/db/migrations/alembic.ini heads | wc -l | grep -qx ' *1')
nice -n 10 scripts/run-tests.sh
```

```sh
set -euo pipefail
cd <checkout>
# [certified] MCP research
sed -n '/^## Answer/,$p' .scratch/mym-relay/issues/07-mcp-oauth-route.md | grep -qiE 'server url|https://'
```

## Depends on

- Phase 03 (pre-login part): the `mym/` package, Phase 03's client with its header builder, token refresh at exp-60 s, forced refresh and the platform-neutral `SessionDeadError` (`service/session_dead.py`). `MymLive`'s default transport needs them; its tests do not. The pump catch (17b) rides Phase 03's deferred **Typed session death** ticket.
- Phase 03 (logged-in part): done. Ticket 08 proved `/creators/me` and the stream on Bearer from plain Python and one refresh from the laptop's egress; the stream-auth finding is already the header builder's (Phase 03 story 15).
- Phase 01 (logged-in part): the creator Chrome :9263 and fan Chrome :9264 signed in (done) and Phase 01 story 19's `/creators/me` value shape, for story 49; the rig's MYM per-site fields, for the capture loop.
- MYM certification of the creator (owner uploads ID / Passport; MYM review up to 48 h; the rest of the checklist is done, measured 2026-11-30), then ticket 08 items 4-5 by hand (Phase 03 stories 37-38), before any `[certified]` story.

## Out of Scope

- Registry entry, Backend module (`mym_backend.ws` returning `MymLive`), Dockerfile `COPY`, `revenue_tick`, Verdict table row, Lift table, Drift test and Platform table: Phase 05 owns registration, and registration is what forces them.
- Paid actions (recipe 8-12, and 13 when it needs the paid subscription), Proof purchases, the Banking set and the purchase-visibility proof cell: Phase 05's revenue lane.
- Lifting any Lack, UNREAD_TOTAL included: Lacks lift only from capture evidence, and the set lives in Phase 05's registry entry; this Phase only records the evidence.
- Lifting a Live-check method or real `send_typing`, and caller-side refusal proofs: ADR-0070's two-PR grant and Phase 05's registration.
- Mirror capture, generator and `/mym-manager/*`: Phases 01-02.
- New capture-rig fields (plan path, On-open fakes, readers): the Fanvue thread owns them; Phase 01 adopts them.
- A Shim stub before capture: it buys nothing while unregistered (YAGNI); the only early method is `me()` (story 49), on measured evidence.
- Persisting cursors across restarts or a durable event queue: house behaviour is no replay after a restart (wall-clock cutoff).
- Honouring the stream's `retry:` field or sending `Last-Event-ID`: parsed, ignored until the tail shows MYM uses them (YAGNI).
- An MCP or Agency API client: research only (ADR-0081); a re-decision is its own ADR.
- A fan session file or fan-side Shim: D-session is creator only.

## Further Notes

ASSUMPTION: the thin frame fields are `v`, `type`, `fan`, `from`, `side`, `msg` as the logged-out bundle names them (rung 3, the bundle is the only evidence; kept to one translate function); overturned by the recorded tail (story 33).
The creator stream opens on the Bearer access token (rung 1, ticket 08 Creator credential: 200 `text/event-stream` on Bearer, 403 without).
ASSUMPTION: a frame's `fan` is the key `get_messages` takes, i.e. chat id == fan id (rung 5); overturned by the id-width row or ticket 08 item 5, then the Shim maps it.
ASSUMPTION: the stream carries `message.created` account-wide, not only for the open thread (issue 05, rung 3); overturned by story 46, then the Chat-list resync is the only source and its 60 s cadence is re-decided.
ASSUMPTION: the 30 s degraded resync and 5-page cap (issue 05, rung 5); overturned by a measured 429 or a lost message.
ASSUMPTION: the 429 cooldown is shared within one Creator's Live connection only, not with the Shim's other calls (rung 5); overturned by a measured 429 from mixed traffic.
ASSUMPTION: no request `MymLive` sends marks a MYM chat read (rung 4: the creator app sends an explicit ack; ADR-0050 shows OnlyFans GETs did); overturned by the unread-source row, which halts that request and re-opens D-live rather than letting the Relay mark chats read.
ASSUMPTION: the pump catch for `SessionDeadError` widens the existing `except SessionDead` (story 17b, in the deferred ticket; rung 5, one additive clause); overturned if Phase 03 makes `SessionDeadError` a subclass of `of_ws.SessionDead`, then the clause goes.
ASSUMPTION: Phase 03's client exposes a header builder and a forced refresh that `MymLive` can call off the event loop (rung 3, issue 02 D3 and 03 D1); if the names differ, `MymLive` adopts Phase 03's names.
ASSUMPTION (evidence blocked): the rig's `record.py` cannot save a fetch-streamed body because it reads bodies only at `loadingFinished` (`fansly/capture/record.py:246-255`); whether CDP's response-streaming call could record it was not checkable offline. Hence the Relay-side tail (rung 3, `fansly/tail_ws.py`); overturned if a rig change records the stream.
ASSUMPTION: the Relay Capture session loop runs `record.py` ungated (rung 3, `fansly/capture/CAPTURE_LOOP_PROMPT.md` arms no gate; the gate is the Mirror sitting's, `fansly/capture/README.md:54`); overturned if Phase 01 requires the gate on every MYM sitting, then the loop needs gate pass-through for Sandbox writes.
ASSUMPTION: MYM's recipes doc lives in the package as `mym/RECIPES.md`, one file holding rows, recipes, Trap list, marker reasons and loop prompt (rung 3 `fansly/` keeps its own Platform docs; rung 5 one file); overturned if the Fanvue thread lands a per-site recipes doc convention first.

## Review

Reviewer: codex (`codex exec`, model_reasoning_effort high, read-only sparse worktree, 2 calls, both exit 0, outputs fresh and non-empty), 2026-11-30. Caveat: the sparse workspace hid `docs/spec/`, but codex read other Phases' specs and `.scratch/` through git objects in the draft call; the blind call states it opened no Phase spec.

Blind call:
- B1 alternatives (full-frame translate, `Last-Event-ID` resume, poll-only) — **partial**: degraded mode already is the poll fallback and frame fields sit in one translate function; story 34 now records `id`/`Last-Event-ID` replay, sending it stays out until measured.
- B2 recorder cannot hold the stream, `tail_ws.py` writes bodies — **reject**: the spec already had a Relay-side tail that writes field names with ids replaced, never bodies.
- B3 recovery guarantee undefined (cursor advance on partial walks, event during fetch, caps) — **accept**: Dedupe and story 5 rewritten (cursor advances only over yielded messages, mid-fetch frame → one re-fetch); durable queue rejected as house behaviour (no replay after restart).
- B4 "never ack" scope: GET side effects, Relay mark-read routes, `chat.read` — **accept**: story 28 measures stream open, list and thread walks; story 38 puts `mark_chat_read`/`mark_all_chats_read` under `platform_live_check`; `chat.read` already dropped (story 8).
- B5 pump parks only `of_ws.SessionDead` (`service/server.py:986`, generic retry at `:998-1000`) — **accept**: verified, Phase 03 Owns lists only a route handler; this Phase now owns the pump catch (story 17, seam 3). `connected_at` health attribute — **reject**: `FanslyWebSocket` has none, house precedent.
- B6 Capability entry point, tip price can bank — **partial**: `_Module` case already in Owns; story 40 now bans any positive `price` in this Phase and story 45 asserts zero `Transaction` rows.
- B7 test through real Backend + pump with an enqueued job — **partial**: tracer moved to the receipt path (`events.handle_event`), see D2; a full pump run needs registration (Phase 05) and the trigger stays the `on_inbound_message` call, the `test_fansly_ws_pump.py` precedent.
- B8 falsifiers: no usable SSE from egress, bytes only at close, reconnect after expiry — **accept**: story 34 records incremental delivery and expiry from Relay egress; story 35 adds the stream-auth row.

Draft call:
- D1 pump won't park on `SessionDeadError` — **accept**: same as B5.
- D2 tracer calling `transcode` bypasses unsend (`service/events.py:208-231`, `event_transcode_decide.route` sends deletes to `other`) — **accept**: verified; tracer now drives `events.handle_event` and asserts the delete eviction.
- D3 story 6 conflates `Outbound` (cache only) with `Echo` (persists) — **accept**: verified at `service/event_transcode_decide.py:182-194`; story 6 pins `Outbound`, tracer asserts zero rows.
- D4 `before=` vs house `before_id=`, transport adapter undefined — **accept**: verified `service/of_reads.py:44-46`, `fansly/fansly_shim.py:892-894`; Interfaces use `before_id`, `to_thread`, and a tested `httpx` adapter.
- D5 cutoff/high-water rule misses or doubles (first-resync wording, same-timestamp after eviction, late-older message) — **accept**: story 13 and Dedupe rewritten to a `(createdAt, ids)` cursor; a late-older message is logged, not yielded.
- D6 budget "1-2 list reads a minute" contradicts 5-page walks — **accept**: story 15 counts walks, each ≤5 wire requests; story 22 tests paging, resets and reconnects together.
- D7 tail runs unqualified reads; mirror gate halts sends — **accept**: tail is transport + parser only (story 33); Capture loop runs `record.py` ungated, ASSUMPTION added.
- D8 uuid4 (plan D-signer) vs uuid5 (map reconcile, Phase 03); `/v1` unkeyed vs `/v2` keyed missing — **partial**: story 41 now states the route split and takes the key from Phase 03's client; the uuid4/uuid5 divergence with the plan is Phase 03's to reconcile (it owns derivation; both keep one key per op across retries).
- D9 markers and shape tests don't prove write refusal (`platform_live_check` calls through) — **partial**: built writes now replay against captured requests (story 42); caller-side refusal proofs need registration and move to Phase 05 (Out of Scope); nothing calls the unregistered Shim.
- D10 Acceptance passes on empty evidence; recipe 13 needs a paid sub; media hosts missing — **accept**: evidence-path check, non-empty fixtures, stream-auth row added; 13 conditional (story 27); media/avatar hosts recorded for Phase 05.
- D11 dependency order: fan Chrome missing, non-integer ids should block — **accept**: :9264 added to Depends on, story 29 blocks story 45 on a non-integer or out-of-range id; ticket 08 ordering already story 26.
- D12 story 39 lets the Live path bank once a code joins the Banking set — **accept**: story 40 now bans money fields in this Phase; banking on the Live path is Phase 05's call.
- D13 Lift table owned twice — **accept**: Phase 05 owns it (its Owns); this Phase lists marker reasons in the recipes doc (story 44), `MYM_PARITY_STATUS.md` dropped.
- D14 Acceptance: hardcoded path, no fail-fast, runner grep matches a comment, bare `## Answer` passes — **partial**: the hardcoded path is the worktree step 5 runs in (reject that part); `set -euo pipefail`, runner-line grep, registry-absence check and a non-empty MCP answer added.

Coordinator facts (measured 2026-11-30, fan rig :9264):
- C1 fan app opens the events stream with HttpOnly `fans_access_token` cookie + `x-platform: fans`, no Bearer — **needs-human** (below); spec made auth-agnostic meanwhile (story 4, story 35).
- C2 fan replay from Python got 200 on `/v1/chats`, top-level `data` — **accept**: noted in Interfaces; supports plain-HTTP reads (D-signer), creator side still to prove.

needs-human: stream auth. Position A (plan D-live, ADR-0082): the Relay opens the creator stream with the Cognito access token as Bearer and refreshes it itself over Cognito; nothing else is needed. Position B (C1 measurement): MYM's stream is cookie-authenticated (an HttpOnly access-token cookie plus `x-platform`), so Bearer may be refused on it, and if that cookie is minted by a styx endpoint rather than being the Cognito token, ADR-0082's Cognito-only refresh does not keep it alive and D-session needs a second credential. Settles it: in ticket 08's sitting, record the creator app's `/v1/messaging/events` request on :9263 (Authorization present?, cookie names, `x-platform` value, where the access-token cookie is set and refreshed), then from Relay egress open the stream with Bearer only and with cookie only and compare against `/creators/me`.
  - **Resolved 2026-11-30 (coordinator, measured on creator rig :9263, ticket 08):** creator cookies on `.creators.mym.fans` are Amplify `CognitoIdentityServiceProvider.<clientId>.<user>.{accessToken,idToken,refreshToken,clockDrift,userData}` + `LastAuthUser`, all JS-readable; the only HttpOnly cookie is `PHPSESSID`; no `mym_access_token` cookie; no Cognito keys in localStorage. The creator React app sends `Authorization: Bearer <accessToken>` (no cookies, no `x-platform`) on styx `/v1/chats`, `/v1/chats/status_counts`, `/v1/chats/messages/unread`, `/v1/seen-items`, `/v1/messaging/events`. From Python: `/creators/me` Bearer accessToken 200, idToken 401, none 401; styx `/v1/messaging/events` Bearer 200 `text/event-stream`, none 403; one `REFRESH_TOKEN_AUTH` 200 with no new RefreshToken, refreshed token 200 on `/creators/me`. Cognito cookies + Bearer → spec stands; ADR-0082 holds. The fan app (cookies + `x-platform: fans`) is a separate credential used only for sandbox fan actions, never by the Relay.

### Six hats
Six-hats over the whole set, 2026-11-30; coordinator decisions 1-11 of the same day are rung 2. Labels: W White, K Black, Y Yellow, G Green, B Blue.
- W1 the capture loop, Shim and recorded-frame stories are `[logged-in]` on an overturned ASSUMPTION ("unverified creator can chat"): **accept** — stories 27-34 and 36-46 relabelled `[certified]`, the Tiers decision rewritten from ticket 08 items 4 and 7, the ASSUMPTION removed, Acceptance's capture block is `[certified]`. Story 35 stays `[logged-in]` (measured already); stories 33-34's tail stays `[certified]` though the stream opens 200 uncertified, because the frame fields `MymLive` reads come from message frames.
- W2 the pre-login subset: **partial** — "now" is 1-25 except 17b, the ws pump clause, which edits `server.py` for an unregistered Platform and joins Phase 03's deferred **Typed session death** ticket (coordinator decision 2).
- W3 / K3 uuid-shaped ids make a migration near-certain and nobody owns it: **accept** — story 50 `[certified]` owns it, since ids are known only from a first chat; Schema and Out of Scope rewritten; story 29 and 45 point at it.
- K2 Phase 02 adds an identity method to this Phase's Shim, two threads in one file: **accept** — story 49 `[logged-in]` owns `MymShimClient.me()`; Phase 02 consumes it.
- G2c move the Shim identity method into Phase 04: **accept** — same as K2.
- Y1 the needs-human items were settled by measurement: **accept** — stream-auth ASSUMPTION replaced by the measured fact; story 35 records it.
- Y3 the safety stance (every Lack at start, the read-safety call surface, no FX, the Backend seam): **accept**, no change.
- B3 execute stories 1-25 with the Fansly-touching ones split out: **accept** — 17 split into 17 (now) and 17b (deferred).
