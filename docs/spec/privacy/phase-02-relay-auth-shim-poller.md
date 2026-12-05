# Phase 02 — Relay auth, capture loop, Shim, Live poller

**Objective.** privacy.com.br has a proven Credential set per operation, a recipes doc whose every row is proven or ruled out with evidence, a whole Shim in its own `privacy/` package that passes shape and refusal tests on scrubbed fixtures and the Capability test, and a Live poller whose chat events persist one inbound row and fire one automation trigger through the real pump, bank nothing, with an auth 401 parking the account as a Dead session. Nothing is registered yet: Platform recipe steps 2–5 only.

## Problem Statement

An agency owner who runs privacy.com.br Creators cannot run them in Inflowwww: the Relay has no client that can talk to privacy.com.br, no record of which credentials each request needs, and no Live connection that would bring a Fan's DM into the inbox or fire an auto-reply. privacy.com.br has no official API (`docs/platform-triage-privacy.md` "Official API (none found)"), so everything has to come from the logged-in web app's own traffic, and the costs Fansly paid were in fields whose names lie (Platform recipe Trap list). The capture recorder drops redirect hops (ADR-0065 context, `fansly/capture/CAPTURE_LOG.md:83-99`), so an auth hand-off by redirect would be invisible. Phase 3 cannot register the Platform until a Shim and a Live connection exist and are proven offline.

## Solution

Before any capture, only what is known without privacy.com.br traffic is built: the recorder keeps every redirect hop and the extra-info headers, the fixture guard exists, and the privacy test block runs. Then the coordinator signs in once in the two rig Chrome profiles from the saved sandbox logins and the free actions of the owner's action order (1–7) are taken between the two sandbox accounts, recorded with `record.py` outside the gate (coordinator ruling). The coordinator turns that capture into `privacy/RECIPES.md`: a signer-or-none verdict, an auth table with one Credential set per operation, one row per free operation with its Grade, and the five Trap list rows, each proven or ruled out with evidence. A replay from the laptop proves the identity GET returns the creator and measures how long a session lives. From scrubbed, ordered fixtures a whole Shim, `PrivacyShimClient`, answers the OnlyFans client's methods in OnlyFans's shape with money stripped; everything not proven stays Blocked. A Live poller, built once against recorded snapshots, diffs the Shim's chat reads into non-banking chat events for the pump and turns a persistent auth 401 into `of_ws.SessionDead`. Phase 3 then only has to wire it in.

## User Stories

1. As a maintainer, I want `scripts/run-tests.sh` to run every `privacy/test_*.py` through `scripts/run_tests_parallel.py` in a block beside the Fansly one, landing with the first privacy test (story 11's), so that privacy checks run in the full suite from then on. [pre-login]
2. As a Relay operator, I want `PrivacyAPIError` to carry `status_code`: the upstream HTTP status when a response exists, else 502 (never None, which makes `_backend_api_error_handler` raise, `service/server.py:315-319`), and its Blocked and Unsupported subclasses a class-level 501, so that the server's Backend API error handler answers a privacy 401 or 4xx with that status and a network failure with 502. [post-login]
3. As the Relay pump, I want the Live poller to expose `events()` as an async iterator, `stop()`, and `send_typing(fan_id) -> bool` that returns False until typing is proven (`of_ws.emit_typing` calls it on every registered pump, `service/of_ws.py:224-228`), polling on a per-account interval (30 s, injectable with its sleep), so that Phase 3's `ws()` can return it and the pump needs no change. [post-login]
4. As an agency chatter, I want every message that arrived between two polls emitted once, oldest first, in both directions, for every chat whose last message changed (and, for a chat new to the snapshot, every message newer than the previous poll), paging `list_chats` until a chat older than the previous poll is reached, read only through reads the Unread source Trap row proved leave unread unchanged, so that a Fan who sends three messages in one interval reaches the inbox as three rows and polling never marks a chat read. [post-login]
5. As an agency owner, I want the first poll after a poller starts to be a baseline that emits nothing, plus a bounded in-run dedup ring, so that a Relay restart or a message seen in two polls never fires an auto-reply twice (the transcoder schedules the hook even when the `Message` row already exists, `service/event_transcoder.py:174,201-211`). [post-login]
6. As an agency owner, I want each polled event built from an allowlist of the keys a free DM needs (id, text, sender, created time, media ids and types), with every price, tip, opened and unlock key dropped and no tip, PPV or unlock event type ever emitted, so that a polled message can never bank money or fire the tip hook (ADR-0055, ADR-0080). [post-login]
7. As an agency owner, I want the poller to raise `of_ws.SessionDead("session_expired")` once `of_ws_decide.DEAD_RETRIES` consecutive polls answer with the auth-failure shape the capture proved (an auth 401 unless story 19 shows another), any successful poll resetting the count and other failures neither counting nor resetting it, and to back off and retry on every other failure (403, 429, 5xx, challenge, network), so that an expired privacy.com.br session pauses its automations while a Cloudflare hiccup never parks a healthy Creator. [post-login]
8. As an owner reading Relay logs, I want the poller to log message ids and counts only, never DM text or identity values, so that the relay log (not gitignored) holds no Fan words. [post-login]
9. As the Relay pump, I want a pump test that runs `server._ws_pump_for_account` with a test-local Platform whose stand-in backend returns the Live poller over the real Shim on the recorded fixtures, through the persistence worker into a temporary SQLite DB, with sending disabled, and sees after the baseline poll one persisted inbound `Message` row and exactly one `on_inbound_message` trigger, and a creator-sent message persisted as outbound with no trigger, so that step 5's "one persisted inbound row, one automation trigger" holds on recorded snapshots. [post-login]
10. As the Relay pump, I want the same test to drive the persistent auth-failure shape and see the pump return parked, the account marked dead with `session_expired`, and the client evicted, so that decision 4's 401 path is proven end to end. [post-login]
11. As the coordinator, I want `privacy/fixture_guard.py` to scan given files for every value in a coordinator-supplied identity file and for credential-shaped strings (JWT, Bearer, long hex or base64), printing counts per file only and exiting non-zero on any hit, so that no identity value or token reaches a commit. [pre-login]
12. As a maintainer, I want every privacy check to pass `scripts/comment_budget.py --check`, so that the new package adds no comment beyond a non-obvious why. [pre-login]
13. As the owner, I want my sandbox creator signed in on rig CDP :9265 and my sandbox fan on :9266 from the saved logins (`~/relay-state/local.env`, `PRIVACY_CREATOR_*`, `PRIVACY_FAN_*`; values never in docs or logs), an interactive Turnstile passed by me, a TOTP or emailed code reaching an agent only by request_secret and never from my mailbox, reusing Phase 1's step 0 sign-in when it already holds, so that the step 2 capture has both accounts. [post-login]
14. As the coordinator, I want a signer-or-none verdict in `privacy/RECIPES.md` (any header that changes per call) and a `Server Actions:` line (`none`, or the per-deploy re-derive rule for `Next-Action` writes, issue 02 (b)), and only on a signer a `privacy/privacy_signer.py` with `privacy/test_signer_vectors.py` reproducing every captured signed request (Fansly layout), so that no signer is built that the capture did not show. [post-login]
15. As the coordinator, I want an auth table in `privacy/RECIPES.md` with one row per Shim method the capture proved, naming its minimum Credential set (Bearer, cookie jar, Strangler hand-off) proven by replay with each other credential omitted, plus a `Token location:` line (localStorage, readable cookie or httpOnly cookie), so that the client sends exactly what each request needs and Phase 3 can pick its interceptor. [post-login]
16. As the coordinator, I want `privacy/bootstrap_from_capture.py` to build `privacy_session.json` from the creator capture holding only the fields the auth table proved, written with `atomic_json.write_atomic` (mkstemp 0600, fsync, replace) to a path outside the repo and only after the identity check matches, tested on a synthetic capture where a wrong identity or a failed write leaves any prior file untouched, so that a local session exists for replay without a refresh token or expiry the capture never showed. [post-login]
17. As the coordinator, I want `privacy/privacy_client.py whoami --session S --identity I` to replay the identity GET, compare it with the identity file's `creator` value, print only `identity: match` or `identity: mismatch`, and exit non-zero on mismatch or error, so that step 2's "authenticated identity GET returns the creator" is proven without printing an id. [post-login]
18. As the coordinator, I want every read the Shim builds replayed from the laptop with plain requests and with curl_cffi impersonation (`of_origin.IMPERSONATE`), the result recorded in `privacy/RECIPES.md`, so that impersonation is dropped only if plain replay of the whole read set is clean. [post-login]
19. As the coordinator, I want a laptop-only session-lifetime probe (identity GET hourly, nice 10, up to 72 h or the first auth failure; it starts as soon as story 17 works and does not wait for creator verification, so it can run through the verification wait) recording the failure's status and body shape in a `Session lifetime:` line, so that relink-not-refresh and the poller's auth-failure rule are confirmed or overturned by measurement. [post-login]
20. As the Relay, I want an in-process single-flight refresh in the client, with a concurrency test, only if the Capture session (browser traffic, not the probe) shows a refresh call that keeps the same creator id, otherwise none, so that refresh is built only on evidence. [post-login]
21. As the coordinator, I want `privacy/RECIPES.md` to record whether any sign-in sent an emailed new-device code (owner reports it; mailbox never read), so that Phase 3's login driver knows whether Relay-side session reuse is needed. [post-login]
22. As the owner, I want one Capture session taking the free actions 1–7 between the two sandbox accounts (tier; follow; DMs, typing, read both ways; free media; list create, add, members, rename, delete; block and unblock; username search), by me or the coordinator, recorded with `record.py` outside the gate (coordinator ruling; the owner allows these writes on the sandbox accounts) creator side before and after each, one Actions row per operation (each list operation its own row) in `privacy/RECIPES.md` with its Grade (Provenance, Coverage), evidence and status `proven`, `ruled out` or `deferred: <reason>` (an action the site refuses before creator verification or that needs funds; a deferred operation stays Blocked and is re-taken in a later session), so that Blocked methods become built, Live-check or Unsupported ones on evidence. [post-login]
23. As the coordinator, I want the five Trap list rows (Unread source, Purchase visibility, Id width, Time units, Money units) in `privacy/RECIPES.md`, each proven, ruled out or `deferred: <reason>` (Purchase visibility and Money units may wait for step 10's paid sitting) with its evidence, including from before/after unread counts whether the creator reading marks unread and which reads change state, plus a `Media hosts:` line, so that the Shim's fields cannot lie and Phase 3 has its `/img` hosts. [post-login]
24. As the coordinator, I want the id-shape decision recorded from capture: decimal ids within int64 leave the Shim as strings; non-numeric ids or decimals above 2^63-1 get a stable int64 mapping inside the Shim (`dm_plan` `int()`s them into SQLite, `service/event_transcode_decide.py:212`); media ids reach the poller event as ints (`media_ids` keeps only ints, `service/event_transcode_decide.py:22-31`); the creator account id's form chosen so `str(fromUser.id)` of a creator-sent message equals the Relay account id (direction test, `service/event_transcode_decide.py:191`) and Phase 3's collision check can reject a clash, so that `Fan.fan_id` and `Message` keys stay integers, photos reach the image lane, and accounts never collide. [post-login]
25. As a worker building the Shim, I want scrubbed fixtures in `privacy/fixtures/` (synthetic ids and names, response bodies keyed by method, path and query, each key an ordered list consumed one per request, the Fansly `reads.json` layout) that `fixture_guard.py` passes, so that I build from evidence, including successive polls and cursors, without reading capture output. [post-login]
26. As the Relay, I want `PrivacyShimClient` to answer the OnlyFans client's methods the capture proved (at least `me`, `list_chats`, `get_messages`; measured: every thread GET marks the chat read, so `get_messages(peek=True)` refuses with `peek_marks_read` and background reads use the rooms list + socket) in OnlyFans's response shape, with time fields converted per the Trap rows and every money key (`price`, `isTip`, `tipAmount`, `isOpened`, unlock and purchase keys) dropped from chat reads until Phase 3 step 10, so that existing Relay code reads privacy.com.br Creators unchanged and history ingestion and payer rules see no privacy money (decision 7; `service/automations/scrape_chats.py:105-117`). [post-login]
27. As an agency owner, I want every Shim method not proven by capture marked with the copied neutral Platform markers: `platform_blocked` with a reason by default, `platform_unsupported` only when the capture proves no equivalent, a Fan-facing write from M or W evidence as a `platform_live_check` method only when every Relay caller of it already runs `side_effect_gate.live_check` before any effect (today `_block_user`, `service/server.py:4761-4767`; `unblock_user` does not, so it stays Blocked), every money method Blocked, and `check_sendable` refusing every payload part not proven (price always), each refusal tested with zero transport calls, so that no caller gets a fake success (ADR-0056, ADR-0068 to ADR-0070). [post-login]
28. As the app, I want every id the Shim returns to be a string, held by a shape test over every id field, so that ids above 2^53 survive the browser's `JSON.parse`. [post-login]
29. As a maintainer, I want the Capability test to pass for `PrivacyShimClient` through `test_platform_capability.failures` with a stand-in module named `privacy_backend` and an Unreached list that starts empty, each entry added with a privacy.com.br reason, so that every route-reached OnlyFans method is built or marked before Phase 3 registers it. [post-login]
30. As the Relay pump, I want a recorded-snapshot translate test: ordered recorded chat-list and message responses through the real Shim into the Live poller, proving the diff, catch-up between polls including a burst across pages, restart baseline (one already-delivered and one downtime message: neither emitted), and money stripping, so that automations rely on a diff proven on real shapes. [post-login]
31. As the Relay pump, I want the pump test to feed a recorded money-bearing message (price, tip or unlock keys present upstream) and see zero `Transaction` rows, `Fan.lifetime_spend_cents` unchanged and no tip hook, and a recorded photo message reach `on_inbound_image`, so that the non-banking rule and the media lane hold through the pump. [post-login]
32. Dropped (Six hats G3a): the plan never asks for a cadence check; story 7's back-off on 429 and challenge covers a too-fast interval, and the interval stays injectable.
33. As the coordinator, I want `fansly/capture/record.py` to keep every redirect hop as its own row and merge `requestWillBeSentExtraInfo` / `responseReceivedExtraInfo` headers into it, tested on synthetic CDP events (POST → 302 → GET with a cookie in extra info yields two rows and the cookie header), so that an auth hand-off by redirect or cookie is not lost before the auth table is written. [pre-login]

## Implementation Decisions

- **Owns.** New package `privacy/`: `privacy_client` (transport, session, API errors, `whoami` CLI), `privacy_shim` (`PrivacyShimClient`, markers, translators, `check_sendable`), `privacy_poller` (the Live poller), `privacy_signer` (only on a signer verdict), `bootstrap_from_capture`, `fixture_guard`, `fixtures/`, `RECIPES.md`, and its `test_*.py` scripts. Rig fix: `fansly/capture/record.py` and a new `fansly/test_record_redirects.py` (story 33). New Relay tests in `service/tests/`: a pump test and a privacy Capability test. One block in `scripts/run-tests.sh`. Phase 2 edits no non-test file under `service/` (decision 2; no test hooks in `service/`), no registry, no app file, no `Dockerfile`.
- **Build order.** Pre-login: stories 33, 11, 1, 12. Post-login, in order of what the outside blockers allow: sign-in and auth capture (13–21) need only the sandbox logins and story 33; the free actions (22, 23) run ungated as soon as the sign-in holds, any verification-blocked operation `deferred`; the Shim and poller (24–31) build from whatever rows are proven. Everything else waits for the capture: the poller's diff needs the chat-list shape and the Unread source row (`.scratch/privacy/issues/05-realtime.md:17`), the session fields are unknown (`.scratch/privacy/issues/03-session-store-refresh.md:17`), and `PrivacyAPIError` has no caller before the client. No synthetic-first poller or Shim.
- **Interfaces.**
  - `PrivacyAPIError(message, *, status_code=502, response=None)`: `status_code` is the upstream HTTP status whenever a response exists, else 502; `PrivacyBlocked` and `PrivacyUnsupported` subclass it with class-level 501 (Fansly `FanslyBlocked` precedent).
  - `PrivacyLivePoller(client, *, interval_s=30.0, sleep=asyncio.sleep, page=20)`: `events()` async-iterates `{"api2_chat_message": {...}}` dicts; `stop()` ends the iteration cleanly; `send_typing(fan_id)` returns False unless typing is proven; raises `of_ws.SessionDead("session_expired")` per story 7. It calls only the Shim's `list_chats(limit=page, offset=...)` and `get_messages(chat_id, order="desc", peek=True, before_id=...)`.
  - Measured overturn (RECIPES Trap "Unread source"): thread GETs mark read, so the Live source is `PrivacyWebSocket(client)` in `privacy/privacy_ws.py` (socket `message` in-events, one rooms-list reconcile after a reconnect, never `get_messages`); same `events()`/`stop()`/`send_typing` contract and story-7 dead counter. Ticket 37 Redesign note.
  - `PrivacyShimClient(session)`: OnlyFans client method names and shapes; `me()` returns the creator with a string `id`; class constant names any page limits capture shows.
  - `check_sendable(**kw)`: module-level, refuses unproven payload parts with a `platform_lacks:` reason.
  - `PrivacyShimClient.SEND_REFUSALS: dict[str, str]` (payload field → `platform_lacks:<field>` reason, every unproven send part, `price` always) and classmethod `send_refusal(asked) -> str | None` returning the first matching reason, Fansly shape (`fansly/fansly_shim.py:832-838`); `check_sendable` refuses from the same map. Phase 3 reads both (`service/tests/test_platform_lift_table.py:84`, `service/side_effect_gate.py:205`).
  - Phase 3 contract (for its Backend module): `APIError = PrivacyAPIError`, `Shim = PrivacyShimClient`, `ws(client) -> PrivacyLivePoller(client)`, session file name `privacy_session.json`.
- **Schema.** None — ids map to the existing integer `Fan.fan_id` / `Message` keys through story 24's rule; no table or column changes.
- **Contracts.**
  - Live poller event: the OnlyFans `api2_chat_message` subset `event_transcoder` reads for a free DM (`id`, `text`, `fromUser.id`, `createdAt`, `media[].id` as int and type); message and user ids as decimal strings within int64; no `price`, `tipAmount`, `isTip`, `isOpened`, unlock or purchase key. A creator-sent message uses OnlyFans' echo shape instead: no `fromUser`, `chatUserId` = the fan id; a sender that is neither the room's fan nor the creator is dropped.
  - `privacy_session.json`: a JSON object of only the auth table's proven fields; mode 0600 via `atomic_json.write_atomic`; never a password; no `refresh_token` or `expires_at` unless captured.
  - Identity file: a JSON object `{"creator": "...", "fan": "...", "other": [...]}` kept outside the repo by the coordinator; the guard scans every value, `whoami` compares `creator`.
  - `privacy/RECIPES.md`: lines `Signer:` (`none` or `privacy_signer.py`), `Server Actions:`, `Token location:`, `Session lifetime:`, `Emailed new-device code:` (`yes` or `no`), `Media hosts:`; three tables, each under its own heading `## Auth`, `## Actions`, `## Trap` (Auth: first column the Shim method; Actions: first column `<n>.<operation>` for action n of 1–7; Trap: first column the trap name) whose last two columns are `Evidence` (non-empty) and `Status` (`proven` or `ruled out`; Actions and Trap rows also `deferred: <reason>`, Auth rows never); no other tables. Values are roles, counts and shapes, never identity values.
  - Fixtures: `{"responses": {"<METHOD> <path>[?<query>]": [body, ...]}}` with synthetic ids, served in order.
- Transport is curl_cffi with `of_origin.IMPERSONATE` (OF precedent, decision 3) unless story 18 measures plain requests clean on every built read.
- The capture uses the existing site-parameterized rig (`CAPTURE_SITE=privacy`, `fansly/capture/sites.py` `PRIVACY`, CDP :9265 creator, :9266 fan); no `privacy/capture/` copy. Only the coordinator reads capture output (under the gitignored `fansly/capture/out/`, `fansly/.gitignore:19`; `record.py` run without verbose) and writes RECIPES rows and fixtures; workers read only `RECIPES.md` and `privacy/fixtures/`, and see counts.
- Imports, not copies: `service/of_shapes.py` readers and the outbound word guard (`_guard_outbound` via a local wrapper, Fansly precedent); Platform markers are copied into `privacy_shim` with neutral names (recipe Copy rule, ADR-0068).
- The pump test registers a test-local `platforms.Platform` with a stand-in module only inside the test process (`_third_backend` precedent in `service/tests/test_platform_dispatch.py`); it is not a registry row.

## Testing Decisions

Seams, highest first; each test checks external behaviour:

1. **The pump, `server._ws_pump_for_account`** (service/tests pump test, stories 9, 10, 31): input is the real Shim on recorded fixtures behind the Live poller; output is persisted `Message` rows and directions, `webhook_dispatch.on_inbound_message` / `on_inbound_image` calls, `Transaction` rows and `Fan.lifetime_spend_cents` unchanged, the dead-session map and the pump's return value. Also `_backend_api_error_handler` answering `PrivacyAPIError` with 401, 502 (no response) and 501 (Blocked) (story 2).
2. **`PrivacyLivePoller.events()`** (`privacy/test_poller.py`, stories 3–8, 30): ordered recorded snapshot sequences in, event list out; diff, paging, baseline, dedup, money allowlist, auth-failure count vs other errors, typing False, log lines.
3. **`PrivacyShimClient` public methods over fixtures** (`privacy/test_shim_shapes.py`, stories 24, 26–28): transport replaced by an ordered fixture server keyed by method, path and query; asserts OnlyFans shape, string ids, int64 mapping, converted time units, no money keys, marker verdicts, and every Blocked/Unsupported method and `check_sendable` refusal with zero transport calls.
4. **Capability** (service/tests privacy Capability test, story 29): `scan()` + `failures()` from `test_platform_capability` over a stand-in module.
5. **CLIs and rig** (`privacy/test_fixture_guard.py` story 11, `privacy/test_bootstrap.py` story 16, `fansly/test_record_redirects.py` story 33) on synthetic input; `privacy/test_signer_vectors.py` only on a signer.

Prior art: `service/tests/test_fansly_ws_pump.py`, `service/tests/test_ws_session_dead.py`, `service/tests/test_platform_dispatch.py` (`_pump_once`, `_third_backend`, `case_backend_api_error_with_status_code_answers_it`), `fansly/test_ws_translate.py`, `fansly/test_shim_shapes.py`, `fansly/test_signer_vectors.py`, `fansly/test_fansly_capability.py`, `service/tests/test_platform_capability.py`.

`privacy/test_*.py` are plain scripts run as `python <file>` (the script's directory on `sys.path`, as `fansly/` tests), exiting non-zero on failure; `scripts/run-tests.sh` gains, inside its `if [ -z "$PATTERN" ]` branch beside the Fansly block, `"$PY" "$ROOT/scripts/run_tests_parallel.py" "$ROOT/privacy" -j "$JOBS" --timeout "${RUN_TESTS_TIMEOUT:-600}" || fail=1`. The service/tests files run in the existing Backend block and insert `privacy/` on `sys.path` as the Fansly ones insert `fansly/`.

## Acceptance

```sh
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
PY=venv/bin/python

# pre-login
grep -q '"$ROOT/privacy"' scripts/run-tests.sh
nice -n 10 $PY scripts/run_tests_parallel.py privacy -j 4
nice -n 10 $PY fansly/test_record_redirects.py
$PY scripts/comment_budget.py --check

# manual: coordinator signs in on rig :9265 (creator) and :9266 (fan) from local.env, holding ~/.cache/capture-rig/<port>.lock while attached
# manual: free actions 1-7 between the sandbox accounts, recorded with record.py (no gate, coordinator ruling); coordinator writes privacy/RECIPES.md, privacy/fixtures/, the session file and the identity file
: "${PRIVACY_SESSION:?coordinator: path to privacy_session.json outside the repo}"
: "${PRIVACY_IDENTITY:?coordinator: path to the identity file outside the repo}"

# post-login
test "$(stat -f %Lp "$PRIVACY_SESSION")" = 600
out="$($PY privacy/privacy_client.py whoami --session "$PRIVACY_SESSION" --identity "$PRIVACY_IDENTITY")"
test "$out" = 'identity: match'
$PY privacy/fixture_guard.py --identity "$PRIVACY_IDENTITY" privacy/fixtures/*.json privacy/RECIPES.md
grep -qE '^Signer: (none|privacy_signer\.py)$' privacy/RECIPES.md
if grep -q '^Signer: privacy_signer.py$' privacy/RECIPES.md; then test -f privacy/test_signer_vectors.py; fi
for l in 'Server Actions' 'Token location' 'Session lifetime' 'Media hosts'; do grep -qE "^$l: .+" privacy/RECIPES.md; done
grep -qE '^Emailed new-device code: (yes|no)$' privacy/RECIPES.md
for t in 'Unread source' 'Purchase visibility' 'Id width' 'Time units' 'Money units'; do grep -q "^| $t |" privacy/RECIPES.md; done
for m in me list_chats get_messages; do grep -q "^| $m |" privacy/RECIPES.md; done
for n in 1 2 3 4 5 6 7; do grep -qE "^\| $n\.[a-z]" privacy/RECIPES.md; done
awk -F'|' '/^## / { sec=$0 } /^[|]/ && !/^[|] *-/ && !/Status *[|]$/ { s=$(NF-1); e=$(NF-2); gsub(/^ +| +$/, "", s); gsub(/^ +| +$/, "", e); ok = (s == "proven" || s == "ruled out" || (sec != "## Auth" && s ~ /^deferred: ./)); if (!ok || e == "") { print NR": "s; bad=1 } } END { exit bad }' privacy/RECIPES.md
grep -c 'deferred: ' privacy/RECIPES.md || true
nice -n 10 $PY scripts/run_tests_parallel.py privacy -j 4
nice -n 10 $PY service/tests/test_privacy_pump.py
nice -n 10 $PY service/tests/test_privacy_capability.py
nice -n 10 scripts/run-tests.sh
```

## Depends on

Pre-login stories need nothing. Post-login stories need (Six hats R1, K1, K3):
- the sandbox creator and fan sign-ins on rig :9265/:9266 (saved logins, story 13), which Phase 1's step 0 may already provide;
- story 33 landed before the capture;
- no gate for the free actions: the coordinator ruling allows actions 1–7 between the two sandbox accounts, recorded with `record.py`. Phase 1 step 1's privacy gate (stories 5, 6, 40; `docs/spec/privacy/phase-01-privacy-manager-mirror.md`) is needed only for a gated session (a non-sandbox account), and none is planned, since today's gate reads only Fansly paths (`fansly/capture/gate.py:495-522`);
- creator verification (up to 48 h) only for the operations the site refuses before it; those rows are `deferred: creator verification` and the rest of the Phase proceeds;
- the shared rig: Phase 1 drives the same :9265 creator Chrome. One attached session per port at a time, via `~/.cache/capture-rig/<port>.lock` (`mkdir`, removed on stop). This Phase owns `record.py` and the `run-tests.sh` privacy block; Phase 1 owns `sites.py`, `drive.py`, `gate.py`, `selftest.py`, `mirror.py`. The sets are disjoint, so story 33 and Phase 1's rig PRs merge in any order; a `run-tests.sh` conflict is fixed by whichever lands second rebasing.

PR #1468 and the fan top-up credit block nothing here. Phase 3 depends on this Phase's Shim and Live poller.

## Out of Scope

- `PRIVACY` registry entry, `service/privacy_backend.py`, app Platform row, `Dockerfile` COPY, scan/drift/registry tests: Phase 3 (decision 2: they land together at step 6).
- Session capture route, prove-then-save, extension hosts and interceptor, `remote_login_privacy`, Browserbase session lifetime and login dedup, app login card: Phase 3 (step 7); its save reuses `atomic_json.write_atomic`.
- Lacks flags on the entry: Phase 3 sets every Lack (decision 9); this Phase only records evidence.
- `/img` host allowlist: Phase 3 (step 8); this Phase only records `Media hosts:`.
- Capabilities, Verdict table row, Lift table, Platform switch screenshot: Phase 3 (step 9).
- Payment method (part of action 1), paid actions 8–13, Proof purchases, `revenue_tick`, money fields in chat reads, any Banking: Phase 3 step 10 (paid only from the sandbox fan's crypto top-up once it is credited; ADR-0055, ADR-0080).
- Live checks of Fan-facing writes, and caller-side `live_check` for methods that lack it (e.g. `unblock_user`): need a registered Relay route; after Phase 3 (ADR-0070 PR 2).
- Replay or Cloudflare geo checks from a Relay host: AE is out of bounds; only with the owner's OK.
- A socket: only on measured loss or latency (decision 6); webhooks: never.
- Messages that arrive while the Relay is down: not emitted by the poller (no Live connection replays them; the backend `ws()` path has no reconnect hook, `service/server.py:964-970`); a reconnect catch-up hook is Phase 3's wiring choice.
- Dead-session copy for `session_expired` (the app falls back to "OnlyFans session" text): app work, Phase 3.
- A privacy Stateful fake: only W-graded Reversible writes need one; owner clicks are M (ADR-0069).
- A `privacy/capture/` rig copy: the rig is already site-parameterized.
- pt-BR outbound chain (`.scratch/privacy/issues/08`), Mirror (Phase 1), slop runs, LLM prompts (none in this Phase).
- An all-Blocked Shim skeleton or a synthetic-first Live poller before capture: neither has a known upstream shape; both land after it.

## Further Notes

- ASSUMPTION: the Live poller diffs the Shim's OnlyFans-shaped `list_chats` / `get_messages` output, not raw privacy.com.br snapshots (rung 5: one chain); overturned if capture shows the chat list cannot yield a last message without a per-chat read costing more than the cadence allows.
- ASSUMPTION: the first poll after start is a baseline and downtime messages are not emitted (rung 3: the OnlyFans and Fansly sockets replay nothing; OnlyFans's catch-up is `full_ai_catchup` on reconnect, outside the Live connection; Fansly's backend `ws()` has the same gap); "restart dedup" in decision 6 is read as no double trigger across a restart; overturned if the owner wants downtime catch-up, then the baseline seeds from the newest persisted `Message` per chat.
- ASSUMPTION: an auth failure becomes a Dead session only after `DEAD_RETRIES` consecutive auth failures, reset by any success, and 403, 429, challenge and 5xx never park (rung 3: `of_ws_decide`; rung 4: a wrong park pauses a Creator); the counter is the poller's own, not `of_ws_decide.decide`, whose dead count survives unrelated failures (`service/of_ws_decide.py:38-47`); overturned by story 19 showing expiry answers with another status or a 200 envelope, then that shape joins the rule.
- ASSUMPTION: reason string `session_expired` (rung 3: `.scratch/privacy/issues/03`); overturned by an owner-chosen reason name.
- ASSUMPTION: the poller emits both directions and lets the transcoder decide (rung 3: `fansly/test_ws_translate.py` passes echoes); overturned if outbound echoes cost a per-chat read the cadence cannot afford.
- ASSUMPTION: interval 30 s per account and page 20 chats (rung 5; `.scratch/privacy/issues/05`); overturned by measured 429s or challenges in the capture or Phase 3's real path, or the capture's page size.
- ASSUMPTION: an operation the site refuses before verification or for lack of funds is `deferred: <reason>` and stays Blocked, not graded (rung 2: owner "park and continue"); overturned when re-taken after verification or the top-up.
- ASSUMPTION (needs-human, see Review): the gated sitting stays read-only (plan binding constraint "Capture read-only behind the default-deny gate (ADR-0065)"); owner-driven sandbox writes for actions 2–7 are recorded ungated only if the go/no-go says so (plan: actions 1–7 between the owner's own sandbox accounts, "never writes to non-sandbox accounts"). Without that, write operations of 2–7 are graded I or B and stay Blocked, while their reads (list members, username search, DM reads) are still observed under the gate. Resolved 2026-11-30 (coordinator ruling, owner brief rung 2: the sandbox accounts may be filled freely, fan↔creator messages included): actions 1–7 between the two sandbox accounts are taken and recorded with `record.py`, graded on that evidence; the default-deny gate stays mandatory for the Mirror sitting and any non-sandbox session.
- ASSUMPTION: the payment-method half of action 1 waits for step 10 (rung 2: paid actions only at the revenue step). Owner update 2026-11-30: payment is the fan's crypto (LTC) top-up, not a card; the top-up is the owner's and is not taken by this Phase.
- ASSUMPTION: lifetime probe hourly up to 72 h (rung 5; the plan asks for the measurement, the cap bounds it); the cadence check is dropped (G3a); overturned by an owner cap on probe traffic or a session dying in under a day (then relink-not-refresh is revisited, issue 03).
- ASSUMPTION: the local session file and identity file live outside the repo under `~/.cache/capture-rig/` (rung 4: nothing secret can be committed); overturned by an owner path.
- ASSUMPTION: the pump test uses a test-local Platform and the Capability test a stand-in module named `privacy_backend` (rung 3: `_third_backend`); Phase 3's registration makes the shared Capability case cover the Shim and drops the stand-in.
- ASSUMPTION: a Fan-facing write with M or W evidence is built in this Phase as a Live-check method only where its callers already gate it (rung 2: ADR-0070 "every caller runs `side_effect_gate.live_check` before any claim"); overturned if Phase 3's review wants all of them Blocked until the Live check can run.
- ASSUMPTION: the money allowlist is "keys a free DM needs", decided in code from what `event_transcoder` reads (rung 5); overturned if a needed non-money key is found missing in story 30.

## Review

Reviewer: codex exec (model_reasoning_effort high, read-only sandbox), 2026-11-30. Both calls exit 0, outputs fresh. Blindness caveat (measured, codex log): the sparse workspace's git object store let both calls `git show` committed `.scratch/privacy/*` and `docs/spec/privacy/phase-0{1,3}*`; the blind call did not read this spec (no `docs/spec/privacy` path in its log). Findings verified in-repo before reconciling.

Blind call (B):
- B1 first milestone = identity read + gap-tested inbound DM — **partial**: order already identity first (story 17); the inbound DM test now runs on recorded fixtures (story 9).
- B2 gate read-only vs free-action writes — **needs-human**, merged with D1. Resolved, see D1.
- B3 recorder drops redirect hops and extra-info cookies (measured synthetic POST→302→GET; ADR-0065 context cites the same) — **accept**: new pre-login story 33, Depends on and Owns updated.
- B4 restart dedup: hook fires even when the row exists; one row can coexist with two triggers — **accept**: verified `service/event_transcoder.py:201-211`; story 5 cites it, story 30 adds the delivered + downtime restart case.
- B5 int64: 2^63 overflow, non-numeric ValueError in `dm_plan` (measured) — **accept**: story 24 maps decimals above 2^63-1 too.
- B6 Browserbase one-long-lived-session vs per-job runner, login dedup — **reject** for Phase 2: Phase 3 step 7; story 21 records the evidence; added to Out of Scope.
- B7 per-action/case verdict, refusal before claims, zero transactions through step 9 — **accept**: stories 22 (per-operation rows), 27 (refusal, zero transport calls), 31 (zero Transaction/spend).
- B8 seam: real pump through persistence worker into temp SQLite, sending disabled; pass Shim directly to `failures()` — **partial**: seam wording accepted (story 9); stand-in module kept (rung 3 `_third_backend`, equivalent).
- B9 only recorder fix, recipes table and pump cases are honestly pre-capture; poll cursor, Shim, session wait — **accept**: build order rewritten, stories 2–10 retagged post-login.

Draft call (D):
- D1 ungated owner-click capture contradicts plan "Capture read-only behind the default-deny gate" — **needs-human** (resolved 2026-11-30, coordinator ruling from the owner brief: actions 1–7 between the two sandbox accounts are allowed and recorded with `record.py`; the gate stays mandatory for the Mirror sitting and any non-sandbox session; stories 22 and 23 and the gate ASSUMPTION rewritten): spec position = plan also asks actions 1–7 and bans only non-sandbox writes (`plan.md:16,39`), so owner sandbox writes ungated; reviewer position = binding constraint `plan.md:19` says read-only gated, faked writes cannot be M. Settling evidence: the owner's go/no-go (issue 09) naming whether actions 2–7 may be taken ungated. Default until then: gated, writes I/B and Blocked. Sub-points **accept**: reads of 2–7 still observable under the gate; "owner adds a card earlier" overturn dropped (`plan.md:15`).
- D2 gate dependency missing (gate reads Fansly paths only; Phase 1 owns privacy readers) — **accept**: Depends on names Phase 1 step 1 for any gated sitting.
- D3 ADR-0070 guarantee is at the caller, `unblock_user` ungated (`service/server.py:4761-4777` verified) — **accept**: story 27 builds a Live-check method only where callers already gate; list operations split per row (story 22).
- D4 story 26 money conversion leaks into history ingestion and payer rules (`scrape_chats.py:105-117` verified) — **accept**: Shim drops money keys until step 10 (decision 7); story 31 adds the money-bearing pump case.
- D5 poller stories 3–10 should be post-login (issue 05 "Builds: post-login") — **accept**: retagged; synthetic-first build dropped; story 9 now runs on recorded fixtures; `list_chats` paging added (story 4); cadence check runs the real poller (story 32; later dropped, six hats G3a).
- D6 restart test passes by dropping messages — **partial**: baseline kept (rung 3, OF/Fansly replay nothing, backend `ws()` has no reconnect hook); test now asserts the delivered + downtime case explicitly and the ASSUMPTION states the reading of "restart dedup".
- D7 string media ids dropped (`media_ids` int-only, verified), prefixed account id inverts direction (`dm_key` str compare, verified), no `send_typing` (`of_ws.py:224-228` verified) — **accept**: event contract, story 24, story 3, story 9/31 photo and outbound cases.
- D8 `status_code=None` → handler TypeError (`server.py:315-319` verified); `decide` dead count survives other failures (verified) — **accept**: 502 default; poller's own consecutive counter reset on success.
- D9 Acceptance passes empty RECIPES tables and a pipeline masks a non-zero whoami — **accept**: `pipefail`, exit-checked whoami against `creator`, required Auth/Actions rows, non-empty Evidence column, signer vectors file, value lines.
- D10 stories 14–21, 32 lack proving seams (Next-Action rule, whole-read-set replay, probe cannot see refresh, bootstrap failure paths, single-flight, token location, media hosts) — **accept**: stories 14–20, 23, 32 rewritten (32 later dropped); `privacy/test_bootstrap.py` added. The pre-existing-0600 point is covered by the bootstrap test, not Acceptance.
- D11 static fixture map cannot model successive polls or prove peek safety — **accept**: ordered, query-keyed fixtures (story 25); unread safety comes from the Unread source Trap row (before/after counts), not the fake.
- D12 Capability is inventory only; Fansly `UNREACHED` is Fansly-specific — **accept**: refusal tests with zero transport calls (story 27, seam 3); Unreached starts empty (story 29).

Counts: accept 15 · partial 3 · reject 1 · needs-human 1 (B2+D1 merged, resolved by the ruling). Stories: 4 pre-login (1, 11, 12, 33) · 28 post-login · 1 dropped (32, six hats G3a) (was 12 pre / 20 post).

### Six hats
Six-hats plan review, 2026-11-30, reconciled against this spec. Ids: W white, R red, K black, Y yellow, G green, U blue.
- W1 **partial**: the Phase 1 gate dependency is named in plan.md and Depends on, but the coordinator ruling runs the free actions ungated with `record.py`, so Phase 1 stories 5, 6, 40 gate only a non-sandbox session, none planned.
- W3b **accept**: Interfaces add `SEND_REFUSALS` and `send_refusal` (Fansly shape).
- R1 **accept**: Depends on names creator verification and the shared rig; PR #1468 and the top-up block nothing here.
- K1 **accept**: verification-blocked operations are `deferred`, not a stall (stories 22, 23).
- K2 **accept**: Out of Scope and the action 1 ASSUMPTION say crypto top-up, not card.
- K3a **accept**: one-session-per-port lock, disjoint file split, free merge order.
- K3b **accept**: `deferred: <reason>` status for Actions and Trap rows, never Auth; contract headings and the Acceptance awk updated.
- Y1 **accept**: no change; stories 1, 11, 12, 33 start now.
- G3a **accept**: story 32 and the `Cadence:` line dropped.
- G3b **partial**: the probe starts once `whoami` works and runs through the verification wait. The 72 h cap stays: the plan asks for the measurement, and an unbounded probe never finishes.
- U3 **partial**: this Phase's sitting no longer waits for Phase 1's pass A (ungated ruling); its action 3 may supply Phase 1's fan chat.
- New owner facts (rung 2, not six-hats): saved logins rewrite story 13.
