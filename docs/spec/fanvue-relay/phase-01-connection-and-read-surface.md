# Phase 01 — Connection + read surface (Manager-first)

**Objective.** A Fanvue Creator links through the Consent link into an encrypted Fanvue grant, shows up as a registered Platform whose every automation is Blocked, and answers every ticket-12 read route plus the two new insights routes in OnlyFans shape. All of it runs and is demoable against the Fanvue fake before the owner's real consent exists. Plan: `.scratch/fanvue-relay/map.md` "Phase order for spec-auto (re-cut …)" item 1; tickets 04, 05, 06, 07, 09, 12; ADRs 0085–0088; owner decisions 2026-11-30 #1 and #2, and the owner reversal of 2026-11-30 relayed by the coordinator (AI runs on Fanvue as on OF/Fansly).

## Problem Statement
An agency that runs creators on Fanvue cannot add them to the Relay. There is no Fanvue Platform, no way to connect a creator, and no route that returns a Fanvue creator's chats, vault, lists or stats. The Fanvue Manager thread is building its own UI on our API client, so it is blocked until a typed read surface exists that it can call by creator id. Fanvue ids are UUIDs, so they also open a security hole: the isolation middleware only treats 5–12-digit path segments as account ids, so a UUID path skips the agency check.

## Solution
The user picks Fanvue in Add Creator, clicks "Connect with Fanvue", approves on Fanvue's own consent page in their own browser, and comes back to a linked creator. The Relay proves the creator, keeps its tokens encrypted in that creator's account dir, refreshes them itself, and marks the creator "reconnect" if the chain dies. The Manager UI reads the existing `/api/of/v2/*` and `/admin/*` routes with `X-Account-Id = <creator uuid>`, plus two new insights routes. Answers come back in the shapes the OF Mirror already reads, with Fanvue UUIDs turned into Id aliases. A read Fanvue cannot serve answers `501 platform_lacks:<method>`, never a fake success. Every automation on a Fanvue creator refuses with a named reason until Phase 02 builds its writes. A developer or the Manager thread gets the same surface on a laptop with no Fanvue account: `verify-app up --fanvue` seeds a synthetic Fanvue creator served by the Fanvue fake.

## User Stories
1. As an agency owner, I want a Fanvue creator's id to be its bare lowercase UUID, so that it can never collide with an OnlyFans or Fansly id and the Platform always comes from meta.
2. As an agency owner, I want any request whose path holds another agency's Fanvue creator UUID answered 403, for GET and DELETE alike, so that UUID ids get the same isolation as numeric ones.
3. As an agency owner, I want a UUID account id written in a non-canonical case refused at the edge, so that a case-insensitive disk can never resolve it to someone else's account dir.
4. As an agency owner, I want an authorisation failure to come before any Platform check, so that a 501 never tells a foreign agency that a creator id is a Fanvue creator.
5. As the operator, I want the Fanvue app's client id and secret in Setup → Keys (env fallback, compose env names), so that no secret lives in git.
6. As a user, I want the Fanvue link card to say "Fanvue app not configured" with a link to Setup → Keys while the keys are unset, and to work as soon as they exist, so that the platform turns itself on once its config is there.
7. As a user, I want one "Connect with Fanvue" button that opens Fanvue's consent page in my own browser, so that I never type a creator password into our app.
8. As a user on iOS standalone, I want the consent to navigate the same window and return me to Creators, so that a blocked popup never strands the link.
9. As the Relay, I want link start to build the redirect from the request host and refuse any host outside `FANVUE_REDIRECT_URIS` before sending the user to Fanvue, so that a LAN or Tailscale origin never produces a redirect Fanvue rejects.
10. As the Relay, I want link start to answer 503 "set APP_PUBLIC_URL" when no host resolves, and to refuse new links under `OI_CELL_MAP`, so that a link never starts somewhere its callback cannot land.
11. As the Relay, I want PKCE S256 and a 32-byte state held in memory for 10 minutes and used once, so that a replayed or forged callback is refused.
12. As the Relay, I want the consent to ask once for every creator-grantable scope plus the system scopes, so that no later lift forces every creator to consent again.
13. As the Relay, I want the callback to validate and pop the state on every branch, `?error=` included, so that a stale link record never lingers.
14. As the Relay, I want a token answer with no refresh token, or a granted scope short of the required set, refused, so that a grant we cannot keep alive or use is never saved.
15. As the Relay, I want the callback to prove the creator through `GET /v1/users/me` and keep only uuid and handle, so that the creator's email is never stored or logged.
16. As a user, I want a fan account or an agency team member refused with "connect each creator directly", so that only creator consent makes a grant in this phase.
17. As an agency owner, I want a creator UUID that another agency already holds refused with 409 and a relink of a creator I do not own refused with 403, even when two callbacks for the same UUID land at once, so that consent can never take over someone else's creator.
18. As an agency owner, I want a Relink to require the proved UUID to equal the creator being relinked, so that relinking A with B's consent is refused.
19. As the Relay, I want the collision check to run before a Cell reservation is admitted, or the reservation rolled back on refusal, so that a refused link leaves nothing behind.
20. As the Relay, I want meta written first and then the grant written through the fsync writer under the grant file lock at the next generation, so that a crash never leaves a grant with no creator.
21. As a user, I want the callback to answer 303 to a clean URL with `Referrer-Policy: no-referrer`, and the app to poll the link until linked or error, so that the code never sits in my history or a referrer.
22. As the Relay, I want a linked creator to get the same post-link hooks as a Fansly capture (load client, start pump, clear the dead state), linked to the principal that started the link, and reported `linked` only once the saved grant reads back, so that it works immediately and for the right user.
23. As the operator, I want each grant stored as an AES-256-GCM body inside a plaintext envelope, written atomically with fsync and 0600, so that tokens are encrypted at rest as Fanvue's policy §10.2.2 asks.
24. As the operator, I want the token key from `FANVUE_TOKEN_KEY` (plus previous keys), else generated once into `service/secrets/fanvue_token_key` and never regenerated while grants exist, and kept out of backup bundles and image layers, so that a stolen backup or image decrypts nothing.
25. As the Relay, I want a refresh to run single-flight under a per-grant thread lock plus a file lock, re-read the file inside the lock, and persist the new tokens before anyone gets the access token, so that a single-use refresh token is never presented twice.
26. As the Relay, I want a Relink's generation to discard any refresh, health update or delete that holds an older one, so that an in-flight refresh cannot overwrite a fresh consent.
27. As an agency owner, I want `invalid_grant`, a second 401, an unknown key or a failed decrypt to make the grant a Dead grant and the creator read `reauth_required` with a Platform-aware notice, so that I know to reconnect it on Fanvue, not OnlyFans.
28. As an agency owner, I want the recovery probe never to clear a Dead grant, only a Relink, so that a dead chain is not reported as recovered.
29. As the operator, I want `invalid_client` or a client-id mismatch reported as an app config error that marks no creator dead, so that a wrong key never forces every creator to reconnect.
30. As an agency owner, I want deleting a Fanvue creator to evict it and remove its dir under the grant lock and generation check, so that an in-flight refresh cannot recreate the file.
31. As the operator, I want the OAuth `code` and `state` kept out of the uvicorn access log, the API access log and the audit body log, and Fanvue errors to carry only method, templated path, status and Fanvue's error code, so that no credential or personal data reaches a log.
32. As the Relay, I want every Fanvue call to pass Admission exactly once: 200 points per 60 s and 6 in flight per app and creator, the creator-route key and the per-endpoint keys, resynced from the rate-limit headers by scope, so that UI, automations and sweeps share one budget.
33. As the Relay, I want Admission shares P0 human 70, P1 automation sends 60, P2 poller 40 and P3 background 30, so that a human click always finds room.
34. As the owner, I want AI automation sends and the context reads they make to run at P1, so that AI replies get the automation share and are never queued behind sweeps at P3.
35. As the Relay, I want a Manager click to run at P0 and a mount revalidate at P3, with a 10 s per-(account, path) floor on `refresh=true` wherever `refresh` bypasses a cache, so that a remount storm cannot drain the window and a deliberate refresh still fetches.
36. As the Relay, I want a 429 waited out once per key when its Retry-After is at most 120 s and refused beyond that, with `of_pacing.absorb_429` skipped for Fanvue, so that one layer owns Fanvue backoff.
37. As the Relay, I want every Fanvue UUID turned into an Id alias before it leaves the Shim and back before every call, every lookup scoped to the request's creator, with unknown aliases and kind mismatches raising, so that shared code keeps its integer ids and never acts on a guessed id.
38. As a Manager user, I want message aliases to follow send time, so that "higher id is newer" and paging back with `before_id` work unchanged.
39. As the Relay, I want "before alias X" turned into Fanvue's `sentBefore` and `receivedBefore` pair from X's send time, dropping anything at or above X, and offsets turned into Fanvue cursors from a per-client cursor book, so that paging never does arithmetic on aliases and never skips or repeats a message at a page boundary.
40. As the Relay, I want every background message read to send `markAsRead=false` on the pinned API version, so that reading a chat never marks it read on Fanvue.
41. As a Manager user, I want me, chats, chat folders, one chat, messages, chat media (creator-only included), vault media and folders, lists and their members, schedules (scheduled mass messages and scheduled posts), the mass queue, notifications, top spenders, earnings summary and chart, the subscribers chart and tracking links served for a Fanvue creator in OnlyFans shape, so that the UI reuses the OF readers.
42. As a Manager user, I want the new `GET /api/of/v2/insights/fan-retention` and `GET /api/of/v2/insights/spending` routes, answering 501 on OnlyFans and Fansly, so that Fanvue-only insights get typed routes, not a passthrough.
43. As a Manager user, I want Fanvue money shown in OF-shape dollars and every id that is Fanvue-only either declared as an alias kind or dropped, so that no raw UUID other than the creator's own reaches the browser.
44. As a Manager user, I want a read Fanvue cannot serve answered `501 platform_lacks:<method>`, so that the app greys or hides the control instead of showing an empty success.
45. As a Manager user, I want a Dead grant answered 502 `reauth_required` with the client evicted, and the app's load-error text to name Fanvue and say "Reconnect Fanvue", so that the error is accurate and Fanvue's own body is never forwarded.
46. As a Manager user, I want Fanvue media through `/img` from `*.fanvue.com` hosts with a bare session that carries no bearer token, so that thumbnails load without leaking the creator's token to a CDN.
47. As an agency owner, I want each Fanvue Manager read under its own read-only `/fanvue-manager/*` page in role permissions, so that a role can be granted Fanvue messages without Fanvue stats, and no Fanvue page ever grants a write.
48. As the Relay, I want a Fanvue registry entry with every Lack set, `login=""`, the 04 §5 flags and a Backend that exposes the unchanged contract, so that shared code dispatches to Fanvue the way it does to Fansly.
49. As the Relay, I want `remote_login.driver("fanvue")` to refuse with "fanvue links by consent", so that no password login path exists for Fanvue.
50. As the owner, I want every automation kind on a Fanvue creator refused with `not_built:unproven_kind` before it runs, and the Verdict table to hold that row for every kind and branch, so that nothing reads or writes Fanvue on its own until Phase 02 lifts it with evidence.
51. As the owner, I want every Fanvue Shim marker reason to have a Lift-table row, so that the lift path of every refusal is written down.
52. As a test author, I want a Fanvue fake answering the API and token endpoints with synthetic UUID fixtures, recording calls, refusing unmodelled ones and classifying effects by operation, so that the Shim, the Verdict harness and the demo stack share one fake.
53. As a Manager thread developer, I want `scripts/verify-app/drive.py up --fanvue` to seed a synthetic Fanvue creator whose relay calls are answered by the Fanvue fake, so that I can drive the read surface on a laptop before any consent exists.
54. As a Manager thread developer, I want `docs/fanvue-read-surface.md` (the route table) and a golden JSON fixture of every built route's response, pinned by the route test, so that I build against a contract that cannot drift silently.
55. As an app user, I want a Fanvue row in the Platform table with logo, `relink` "fanvue", `loginDefault` "consent", no extension form or session prompt, `bindsProxy` false and `profileHost` fanvue.com, its lacks held by the drift test, so that the switcher, the wizard and the profile line know Fanvue.
56. As the operator, I want the Fanvue runtime modules in the relay image by name, never the whole folder, and `service/secrets/` excluded from the build context, so that the Backend imports in the built image and no host secret is baked into a layer.
57. As the coordinator, I want two posts of branch and sha: ping #1 "fake-backed read surface" once isolation, registry, alias map, read Shim, fake and `verify-app --fanvue` pass on the fake, and ping #2 "real read surface on the sandbox creator" once consent, grant, backup exclusion and permissions land and story 58 passes, so that the Manager thread can start building before any OAuth work exists.
58. As the owner, I want a five-minute hand step (create the laptop dev app, consent once), after which the agent proves the `/admin/accounts` row, the encrypted grant and a first real `/api/of/v2/users/me`, so that the real path is proven, not only the fake.

## Implementation Decisions
- **Owns.**
  - Relay core: `server` (isolation middleware, `_proxy` priority and Fanvue error branch, Backend API-error handler, post-link hooks), `accounts`, `platforms`, `automation_executor` (kind gate, dead-session probe), `account_health`, `notifications_api`, `remote_login`, `secrets_store`, `img_api`, `of_stats_api` (two new routes), `of_tracking_api`, `permissions`, `accounts_admin_api` (delete), `audit_log` plus the access-log filters, `db.models` and one alembic migration, plus its `own_data.TABLES` rows: `fanvue_ids` and `fanvue_webhook_events` keyed by `account_id`, so the Alias map goes out in the Creator's own-data export (`service/own_data.py`; `test_own_data` goes red on an unclassified table).
  - New Relay modules: `fanvue_backend` and `fanvue_link_api`.
  - New `fanvue/` package: `fanvue_client`, `fanvue_grant`, `fanvue_ids`, `fanvue_shim`, `fake_fanvue`.
  - Tests: new `service/tests/test_fanvue_*.py`; Fanvue rows in `test_platform_kind_verdicts` and every `_kind_verdicts_*`; `test_platform_table_drift` (its `loginDefault` validator, `service/tests/test_platform_table_drift.py:98`, accepts `consent`); `test_account_isolation_gate`; the regenerated route-order and OpenAPI goldens (`service/tests/test_route_order.*.golden.json`) and the Cell scope draft (`scripts/cell_scope_scan.py` output) for the new routes.
  - Docs and fixtures: the Lift table in `fansly/FANSLY_PARITY_STATUS.md`, `docs/fanvue-read-surface.md`, the golden fixture `app/lib/__fixtures__/fanvue-read-surface.json`.
  - App: `app/lib/platform.ts`, `app/lib/relay.ts` (`describeLoadError`), `AddCreatorModal` and `addCreatorWizard`, new `FanvueConnectCard` and `fanvueConnect` (+ tests).
  - Demo: `scripts/verify-app/drive.py` `--fanvue`, a new `scripts/demo-shots/fanvue_demo.py` (subcommands `creator-id`, `fan-name` and `calls` read the running fake), and the `relay_guarded` hook.
  - Packaging: `Dockerfile`, `.dockerignore` (the four modules only; `service/secrets/` is already ignored, `.dockerignore:10`), `docker-compose.yml`.
  - Backup: `deploy/ae/ae-backup` leaves `service/secrets/fanvue_token_key` out of the bundle and drops any `FANVUE_TOKEN_KEY` line from the bundled `.env` copy (ADR-0086). A code change on this branch only; nothing runs against AE.
  - Separate commit: `docs/platform-recipe.md` (the API-only variant, the decided "account-id prefixing: no prefix" row, and a Fanvue section holding the Id width trap row (UUIDs never leave the Shim; Id aliases stay under 2^53, ADR-0088) plus an empty Proofs table `| Lack | Proof (fixture or W-read record) | Date | Relay sha |` that Phase 04 fills, with its money, time and purchase-visibility rows).
- **Interfaces.**
  - `platforms`:
    - `FANVUE = Platform("fanvue", "Fanvue", "fanvue_session.json", fanvue_backend, frozenset(Lack), login="", bind_login_proxy=False, free_follow=False, list_page=None, confirms_empty_active_roster=False, retry_unconfirmed_list_adds=True, mass_walk_flags_need_walk=True, manual_mass_fan_hold=True, open_kinds=frozenset())`. It joins `ALL`.
    - New field `open_kinds: frozenset[str] | None = None`. None means every kind runs, which is today's behaviour for OF and Fansly.
    - New `kind_refusal(aid, kind) -> str | None`, which answers `not_built:unproven_kind` when the kind is not in the account's open kinds.
    - The Lack enum does not change. There is no `ai_messaging` Lack (owner reversal).
  - `automation_executor.run_once`: right after the existing `unknown_refusal` short-circuit, the run closes as skipped with `kind_refusal`'s reason, through the same `run_decide.outcome` path. `_probe_dead_sessions` skips accounts whose Platform is Fanvue.
  - `fanvue_backend` keeps the Backend contract unchanged:
    - `Shim = FanvueShimClient`, `APIError = FanvueAPIError`, `SESSION_FILENAME`, `session_path`.
    - `get_client` uses pool plus lock and raises `FileNotFoundError` when there is no grant. `drop` behaves as Fansly's.
    - `ws(client)` returns an idle Live connection: `events()` waits until cancelled, `connected_at=None`, and `send_typing` refuses `not_built:send_typing` (`FanvueBlocked` default). Phase 02 replaces it with the Fanvue poller.
    - `revenue_tick` returns an empty tick (the Banking set is empty; Phase 04 builds the lane).
    - `check_sendable` refuses every send (`not_built:send_message`, `FanvueBlocked` default) until Phase 02.
    - `prove(grant) -> me` and `save(grant, me, *, nickname, make_active, expected_account_id)`.
  - `fanvue_client.FanvueClient(grant_store, transport)` (the refresh ticket adds `clock`, the rate-limit ticket adds `priority`):
    - `request(method, path_template, *, path_params, query, json) -> dict`.
    - The transport is a `requests.Session`-like object. Production uses a real session; tests and the demo use `fake_fanvue.FakeFanvue.transport()`.
    - Errors: `FanvueAPIError(method, path_template, status, code)`, with subclasses `FanvueAuthDead`, `FanvueAppConfigError`, `FanvueRateLimited`, `FanvueNotFound`, `FanvueUnsupported` (501) and `FanvueBlocked` (501). A `403 Insufficient scopes` is `FanvueAuthDead` with reason `missing_scope` (ticket 04 §8), so the creator reads `reauth_required` and a Relink re-consents. Every API call carries the pinned `X-Fanvue-API-Version: 2025-06-26`.
  - `fanvue_grant`:
    - `GrantStore(path)` with `load()`, `access_token()` (refreshes when inside 60 s of expiry), `force_refresh(seen_token)`, `write_new(tokens, client_id, generation)` and `mark_dead(reason, generation)`.
    - A refresh whose reply is lost or times out re-presents the same refresh token once, inside the lock, before anything else (ticket 05 §4 grace window); `invalid_grant` on that second try is dead.
    - `token_key()` resolves the key from env or the generated file. Token fields are `repr=False`.
  - `fanvue_ids`:
    - `to_alias(account, kind, uuid, *, sent_at_ms=None) -> int` and `to_uuid(account, kind, alias) -> str`.
    - `sent_ms(alias) -> int` (`alias // 1000` for kind `message`).
    - `UnknownAlias(LookupError)`, with a per-process cache.
    - `message_aliases(account, page) -> list[int]`: sorts one page oldest first by (send time, uuid) before allocating, so ties are decided per page (ticket 15 review).
    - Kinds in this phase: `fan` (= chat), `message`, `media`, `list`, `mass`, `post`, `vault_folder`, `tracking_link`, `user` (notification originators; capture override below).
  - `fanvue_shim.FanvueShimClient`:
    - The OFClient read methods in the route table below, plus `me`, `user_id`, `account_id` and `LIST_PAGE = None`.
    - Every OFClient write method Fansly built is marked `platform_blocked` (Phase 02 builds them).
    - The web-only gaps are marked `platform_unsupported("no Fanvue API endpoint; web route barred by API policy §5.1.10")`: tagged users, locked text, like/pin message, gif search, follow/unfollow, resubscribe, payout reads, notifications_read, notifications_count, vault hash lookup, like_post, user_posts on another Creator's wall (the own wall reads `GET /v1/creators/{uuid}/posts`, ticket 56) and search_chat.
    - `SEND_REFUSALS` holds tagged_users and locked_text.
    - `.http` is a bare session with no Authorization header, and `.timeout_s` is set (both for `/img`).
  - `fanvue_link_api`, with every route under `credential_write`:
    - `POST /admin/fanvue/link/start {expected_account_id?}` returns `{link_id, authorize_url}`.
    - `GET /admin/fanvue/oauth/callback` answers 303.
    - `GET /admin/fanvue/link/{link_id}` returns `{state: pending|linked|error, account_id?, error?}` and checks the principal.
    - `link_id` is a random URL-safe token, never UUID-shaped.
    - The link record holds the starting principal. The callback refuses a request whose principal differs, and the post-link hooks link that principal, not whoever `_get_request_user()` returns (`service/server.py:1682`).
    - Link completion runs under one process-wide lock keyed by the proved creator UUID: collision check, Cell admission, meta write, grant write and the agency link happen inside it, so two concurrent callbacks for one UUID give one owner and one 409.
    - The record turns `linked` only after the saved grant is re-read and decrypted. If the grant write fails on a first link, the new meta and dir are removed and the record turns `error`; on a Relink the old grant stays.
  - `fake_fanvue.FakeFanvue`:
    - It is seeded from synthetic fixtures (UUIDs `00000000-0000-4000-8000-…`).
    - It answers `/v1/*` for the built reads, `/oauth2/token` (authorization_code with a checked PKCE verifier, and refresh_token with rotation: reuse gives `invalid_grant`) and `/v1/users/me`.
    - It pages thread messages exactly as the pinned OpenAPI does: a `sentBefore` / `receivedBefore` pair in, a `dateFilter` pair out, `null` at the end, at most 50 rows, broadcasts interleaved with DMs (`openapi-v1.json` `/v1/chats/{userUuid}/messages`). It never offers an opaque cursor on a route upstream lacks one.
    - It records `calls` as `(method, path, body, query)` and lists `unmodelled` calls.
    - `effect(call)` classifies `POST /v1/chats/messages/batch` and `POST /v1/insights/fans/profiles` as reads, and any GET with `markAsRead=true` as a write.
    - Knobs: `fail(path, status, headers)`, `revoke()` and `rotate_secret()`.
    - It is never in the image.
  - App:
    - `platform.ts`: the `PLATFORMS` row is `{ key: "fanvue", label: "Fanvue", relink: "fanvue", loginDefault: "consent", extensionFormId: "", sessionPrompt: "none", bindsProxy: false, profileHost: "fanvue.com", lacks: <drift-derived>, logo }`. The `loginDefault` union widens to `"browser" | "extension" | "consent"`, and every consumer of `loginDefault` / `relink` / `extensionFormId` switches exhaustively.
    - `relay.ts`: `describeLoadError(error, notFound, platformLabel = "OnlyFans")` gains a `reauth_required` branch → "Reconnect {P}". It reads the structured `body.detail.error`, because `parseResponse` flattens `{error, message}` to the message (`relay.ts:131-132`); the test builds its `RelayError` through `parseResponse` from a real `{detail: {error: "reauth_required", message: …}}` body. Phase 03 adds only the 501 → `refusalText` branch and the label call sites.
    - `fanvueConnect.ts`: `reduce(state, action)` with
      - states `idle | not_configured | starting | awaiting(link_id) | linked(account_id) | error(reason)`;
      - actions `start | started | poll | error | reset`;
      - pure `canStart(state)` and `pollDelay(state)`.
      `FanvueConnectCard` only dispatches. It opens `about:blank` synchronously in the click handler and then sets the location; in iOS standalone it navigates the same window to `/creators?fanvue_link=<id>`. The button text is "Connect with Fanvue". The card carries no AI statement or attestation (owner reversal).
    - `AddCreatorModal`: a `fanvue` section `{platform: "fanvue", method: "consent"}`, a `LINKERS.fanvue` entry, a Relink map entry, and phone notes without "use Browser login".
- **Schema.** One alembic migration, declared in `db.models` as well because boot uses `create_all`. The single-head check passes before the branch is handed over.
  ```
  fanvue_ids(account_id TEXT NOT NULL, kind TEXT NOT NULL, uuid TEXT NOT NULL, alias BIGINT NOT NULL,
             tombstoned_at DATETIME NULL,
             UNIQUE(account_id, kind, uuid), UNIQUE(account_id, kind, alias), UNIQUE(account_id, alias))
  fanvue_webhook_events(event_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, type TEXT NOT NULL,
                        raw BLOB NOT NULL, received_at DATETIME NOT NULL, applied_at DATETIME NULL)
  ```
  - Every alias is assigned explicitly, never by an omitted key. Message aliases are `sent_at_ms*1000 + k` in [1.5e15, 5e15), allocated after sorting each page oldest first (sentAt, then uuid). Every other kind counts up on one counter per account in [1e14, 1e15), so within a creator an alias names exactly one row and `to_uuid` with the wrong kind raises instead of resolving another kind's row.
  - The map stays per Creator (ADR-0088), so the same integer can name different fans of two creators. Every lookup takes the request's account. Lifting any kind that matches the global `Blacklist.fan_id` (Phase 02) must first make that match account-scoped or uuid-keyed for Fanvue.
  - There is no `sent_at` column: a message's send time is `alias // 1000`.
  - `tombstoned_at` and `fanvue_webhook_events` stay unused until Phase 02. They ship here so the effort has one migration.
- **Grant blob** (`fanvue_session.json`, ADR-0086), trimmed to the decision:
  ```
  {v, kid, client_id, grant_id, generation, kind:"creator", dead_at, nonce,
   ct: AES-256-GCM(AAD=f"{grant_id}:{generation}",
                   {access_token, refresh_token, expires_at, scope, obtained_at, refreshed_at})}
  ```
  It is written by temp file, fsync, `os.replace`, a directory fsync, then 0600. If the persist fails after a successful refresh, the client alerts, keeps serving from memory and retries the write on every call.
- **Contracts.**
  - Scope request (pinned by a test): `openid offline_access offline read:self read:chat write:chat read:fan read:insights read:media write:media read:post write:post read:creator write:creator read:tracking_links write:tracking_links read:experience write:experience`. Granted ⊇ the same set minus the system scopes.
  - Route table (trimmed; `docs/fanvue-read-surface.md` is the full contract, one row per route: route → Shim method → Fanvue endpoint → built / `platform_lacks:`):

    | Route | Shim method | Fanvue endpoint | Phase 01 |
    |---|---|---|---|
    | `/api/of/v2/users/me` | me | GET /v1/users/me | built (uuid→id, handle→username, displayName→name; email dropped) |
    | `/api/of/v2/chats` | list_chats | GET /v1/chats (filter=unread, customListId, search; cursor book) | built; pinned/priority filters `platform_lacks:` |
    | `/api/of/v2/chats/folders` | chat_folders | GET /v1/chats/lists/custom | built |
    | `/api/of/v2/chats/{chat_id}` | get_chat | GET /v1/chats/{userUuid} | built |
    | `/api/of/v2/chats/{chat_id}/messages` | get_messages | GET /v1/chats/{userUuid}/messages (markAsRead=false, before_id→sentBefore+receivedBefore) | built |
    | `/api/of/v2/chats/{chat_id}/pinned`, `…/messages/search` | get_pinned_messages, search_chat | — | unsupported |
    | `/api/of/v2/chats/{chat_id}/media[/{kind}]` | chat_media | GET /v1/chats/{userUuid}/media (mediaType; `from_user`=creator → keep `ownerUuid`=creator) | built; `from_user` is accepted as a string, see Chat media |
    | `/api/of/v2/vault/media[/{media_id}]`, `/api/of/v2/vault/lists` | vault_media, vault_media_by_id, vault_lists | GET /v1/media (variants, status=ready, folderName), /v1/media/{uuid}, /v1/vault/folders | built |
    | `/api/of/v2/lists`, `/lists/{list_id}`, `/lists/{list_id}/users` | get_lists, get_list, list_users_in | /v1/chats/lists/custom (+ /smart), /custom/{uuid} | built |
    | `/api/of/v2/schedules`, `/schedules/later/chat`, `/schedules/later/post`, `/api/of/v2/messages/queue` | schedules, schedules_later_chat, schedules_later_post, scheduled_messages | GET /v1/chats/mass-messages; GET /v1/posts?includeUnpublished=true (future `publishAt` only) | built; `schedules` merges both, so the calendar keeps scheduled posts |
    | `/api/of/v2/users/notifications` (+ `/count`) | notifications (notifications_count) | GET /v1/notifications | built (count from `isRead` over the newest 100, coordinator 2026-12-02) |
    | `/api/of/v2/subscriptions/subscribers/top` | subscribers_top | GET /v1/insights/top-spenders | built for `by=total`; other `by` `platform_lacks:` |
    | `/api/of/v2/payouts/stats`, `/api/of/v2/earnings/chart` | earning_stats, earnings_chart | GET /v1/insights/earnings/summary | built |
    | `/api/of/v2/subscriptions/subscribers/chart` | subscribers_chart | GET /v1/insights/subscribers | built |
    | `/admin/of-tracking-links?account_id=` (+ `/{campaign_id}/fans`) | the methods `of_tracking_api` calls | GET /v1/tracking-links, /{uuid}/users | built; see Tracking links |
    | `/admin/stats/revenue` | — (DB ledger) | — | served from the DB; Fanvue rows empty until Phase 04 |
    | **new** `/api/of/v2/insights/fan-retention?periods` | fan_retention_summary | GET /v1/insights/fan-retention-summary | built; 501 elsewhere |
    | **new** `/api/of/v2/insights/spending?start&end&cursor` | spending | GET /v1/insights/spending | built; 501 elsewhere |

  - Error mapping (Backend API-error handler plus the Fanvue branch in `_proxy`). Fanvue's response body is never forwarded:

    | Error | Answer | Side effects |
    |---|---|---|
    | `FanvueAuthDead` (incl. `missing_scope`) | 502 `{detail: {error:"reauth_required", message:"Reconnect Fanvue"}}` | evict the client, `mark_session_dead` |
    | `FanvueAppConfigError` | 503 `{detail: {error:"fanvue_app_not_configured", message:…}}` | none |
    | `FanvueRateLimited` | 503 + Retry-After | none |
    | `FanvueUnavailable` (a 200 body saying retry, e.g. dynamic members `unavailable: true`) | 503 `{upstream_status: 200, upstream_body:<code>}` + Retry-After | none |
    | `FanvueUnsupported` / `FanvueBlocked` | 501 `platform_lacks:<method>` | none |
    | `FanvueNotFound`, `UnknownAlias` | 404 | none |
    | any other `FanvueAPIError` | 502 `{upstream_status, upstream_body:<fanvue error code>}` | none |

  - Admission priority comes from a ContextVar. `_proxy` sets it from `_current_priority()`: an interactive read is P0 and a background read is P3. The executor lane entry sets P1. Unknown is P1.
  - The app's mount revalidate sends `refresh=true` with no `X-Priority` (`app/lib/ofMirrorDataQueries.ts:43`), which `_current_priority()` reads as `user` (`service/server.py:2020`). So on a Fanvue account a `refresh=true` request without an explicit `X-Priority` runs at P3; `X-Priority: user` keeps P0. OF and Fansly are unchanged.
  - The golden fixture is `{route: response}` for every built route, captured from the fake. The route test fails when a response drifts from it; a regen script rewrites it.
- **Isolation fix (07 site 1).** The middleware's segment scan adds every UUID-shaped segment (8-4-4-4-12 hex, any case), lowercased, to the candidate set beside the 5–12-digit ones. This is house precedent, so no route matcher is needed. `accounts.account_dir` raises `NotAnAccountId` for a UUID-shaped id that isn't canonical lowercase. Fan, message and media aliases are 15–16 digits, so they never become candidates.
- **Admission (04 §7, amended).**
  - In memory per (client_id, creator), under the one-process-owns-an-account invariant.
  - Debit up front, 1 per request. The batch read costs ceil(chats/10), capped at 20, which is also the charge when Content-Length is missing. A mass-history page (`GET /v1/chats/mass-messages`, behind schedules and the queue) costs ceil(page/25) (ticket 04 §7). Six in flight, one slot reserved for P0.
  - Shares are 70/60/40/30 per 60 s. Unused share can be borrowed by higher priorities only (CONTEXT.md "Admission share"). P3 never borrows.
  - For the owner reversal: the context reads an AI reply makes before sending run at P1, not P3, so AI replies draw on the 60-point automation share plus any idle P2/P3 share. P1 never borrows from P0.
- **Message paging.** Fanvue pages a thread by a `sentBefore` / `receivedBefore` pair; sending only `sentBefore` returns only the creator's own messages (`openapi-v1.json` `/v1/chats/{userUuid}/messages`). For `before_id=X` the Shim sends both, set to X's send time plus 1 ms as ISO 8601, then drops every row whose alias is ≥ X, so same-millisecond siblings below X are kept and nothing above X repeats. `limit` above 50 is served by walking pages until `limit` rows or `dateFilter: null`.
- **Chat media.** `/api/of/v2/chats/{chat_id}/media[/{kind}]` take `from_user` as a string. On OF and Fansly a non-integer still answers 422, as today. On Fanvue only the creator's own account id is accepted, and the Shim keeps items whose `ownerUuid` is the creator; any other value answers 422. The app's creator-only call (`app/hooks/useFanChatMedia.ts:70`) then works unchanged.
- **Tracking links.** These routes keep their `?account_id=` selector (`service/of_tracking_api.py:93`); the read-surface doc says so, since they take no header. On Fanvue the serializer takes the link's own `linkUrl` and `source: "fanvue"`, never the OF URL builder (`service/of_tracking_api.py:31`), and a Fanvue error re-raises into the error map instead of the `of_available:false` empty answer, so a Dead grant still answers 502 `reauth_required`. OF behaviour is unchanged.
- **Local read effects.** A Fanvue read makes no Fanvue write. Local effects stay as on OF: the thread-head hooks fire (`service/server.py:2926`), and a deferred-history click enqueues a `scrape_chats` run that the kind gate closes as skipped.
- **Cursor book.** A per-client in-memory map: `(method, query) → {offset: nextCursor}`, filled whenever a page is served.
  - Offset 0, or an offset already in the book, costs one call.
  - An unknown offset walks forward from the nearest known one at the caller's priority, up to 5 pages; beyond that it answers 409 `cursor_lost`. The read-surface doc states the 409 as contract; how the Manager UI recovers is the Manager thread's.
- **Money and time.** Fanvue cents become OF-shape dollars at the Shim edge (house precedent: Fansly converts at its edge). Times pass through as ISO 8601 strings.
- **Refresh floor.** `refresh=true` on a Fanvue account is honoured at most once per 10 s per (account, path), on the routes where `refresh` bypasses a cache: the `_account_ttl` routes and the message tail cache. Inside the floor the route serves that cache. The first `refresh=true` fetches, and one after the floor fetches again. The message head always fetches, as on OF (`service/server.py:2915`), under the P0/P3 rule above.
- **Permissions.** `PAGE_MAP` gains `/fanvue-manager/messages`, `/vault`, `/lists`, `/insights`, `/queue`, `/notifications` and `/tracking-links`. Each holds the route prefixes of its rows in the route table, and every one of those prefixes is listed for its page in `READ_ONLY_GRANTS` (`service/permissions.py:432`), so a Fanvue page never authorises a POST, PATCH or DELETE (today a plain prefix matches every method). The import-time assert needs a writer page per prefix (`service/permissions.py:443`), so the one prefix only Fanvue would grant, `/api/of/v2/insights`, is also granted by `/of-manager/statistics`; both insights routes are GET-only.
  - Page grants stay per prefix, not per Platform (house rule), so an OF page that grants a prefix also reads a Fanvue creator on it.
- **Packaging.** `Dockerfile` COPYs `fanvue_client.py`, `fanvue_grant.py`, `fanvue_ids.py` and `fanvue_shim.py` by name. `.dockerignore` ignores `fanvue/*` except those four. `docker-compose.yml` relay `environment` names `FANVUE_CLIENT_ID`, `FANVUE_CLIENT_SECRET`, `FANVUE_REDIRECT_URIS` and `FANVUE_TOKEN_KEY`. `secrets_store.KNOWN` gains the first two.
- **Redaction.** The query-stripping filter (beside `_RedactShareSecret`) covers `/admin/fanvue/oauth/callback` on both the uvicorn and the API access loggers. `audit_log` skips body capture for `/admin/fanvue/*`.
- **Evidence gates.** `open_kinds=frozenset()` and the `platform_blocked` markers are ADR-0069 evidence gates, not feature flags. The branch's commit message says so, so the `flags_off` sweep does not count them.

## Testing Decisions
Every seam drives public interfaces against the Fanvue fake; no test reaches into private state. New backend tests are house-style scripts (`python <file>` runs every case and exits non-zero on a failure, like `service/tests/test_account_isolation_gate.py`), never pytest-only files, because `run_tests_parallel.py` runs files as scripts (`scripts/run_tests_parallel.py:32`) and a pytest-only file exits 0 with no case run.
- **Seam 1, the main one: the Relay HTTP surface.** `_harness.make_client()` on `server.app`, with the Fanvue fake installed as the `FanvueClient` transport and a temp accounts dir and DB, two synthetic creators in two agencies.
  - `test_fanvue_read_surface`:
    - every built route answers in OF shape and matches the golden fixture;
    - every refused route answers 501 `platform_lacks:<method>`;
    - the two new routes answer 501 for OF and Fansly accounts;
    - message ids sit inside [1.5e15, 5e15) and fall as `before_id` pages back;
    - paging a thread with more than 50 messages on one date, tied timestamps across a page boundary and broadcasts interleaved with DMs returns every message exactly once, fan messages included;
    - creator-only chat media (`from_user=<creator uuid>`) answers 200 with only the creator's items, and a foreign `from_user` answers 422;
    - `schedules` holds a scheduled post and a scheduled mass message;
    - tracking links: `linkUrl` passes through, and a Dead grant answers 502, not `of_available:false`;
    - the fake saw `markAsRead=false` on every message read and no write effect;
    - an unknown alias, and a known alias of another kind, answer 404;
    - no raw UUID other than the creator's appears in any body;
    - money is in dollars;
    - a Dead grant answers 502 `reauth_required` and flags the account;
    - `refresh=true` fetches once, a repeat inside the floor makes no fake call and serves the cache, and one after the floor (fake clock) fetches again, on an `_account_ttl` route and on the message tail;
    - a `refresh=true` request without `X-Priority` is admitted at P3 and one with `X-Priority: user` at P0;
    - `/img` for a `*.fanvue.com` URL reaches the fake CDN with no `Authorization` header;
    - a role holding only `/fanvue-manager/messages` reads Fanvue chats, gets 403 on Fanvue stats, and gets 403 on `POST /admin/of-tracking-links` and every chat write.
  - `test_fanvue_link`:
    - start, then the fake consent, then the callback, then poll → linked; the meta and the encrypted grant are on disk at 0600; the starting owner then reads `/api/of/v2/users/me` for the creator;
    - after `fanvue_backend.drop` (the restart stand-in: pool emptied, grant read again from disk) the creator still reads, and a later forced refresh keeps it readable;
    - the callback answers 303 with `Referrer-Policy: no-referrer`;
    - a wrong PKCE verifier, an expired state (fake clock past 10 min) and a replayed state are refused;
    - polling another principal's `link_id` is refused, and a callback under another principal is refused;
    - an unlisted host, Cell mode and unset keys are refused; unset keys answer the `not_configured` state the card shows;
    - `?error=` pops the state;
    - a fan, a team member, dropped scopes and a missing refresh token are each refused;
    - 409 on a foreign UUID, 403 on a foreign relink, a mismatched relink refused;
    - two concurrent callbacks for one UUID from two agencies give one owner, one saved grant and one 409;
    - a grant write failure on a first link leaves no meta and no dir, and the poll reads `error`;
    - a refused link leaves no reservation;
    - dummy code, state, Basic and Bearer values and the fake's email are pushed through each sink and appear in no API access log, audit row, `AppError` row, run row or error body; the uvicorn access-log filter is driven with a uvicorn-shaped `LogRecord`, since `TestClient` never emits one;
    - delete during a refresh leaves no dir, and a health update or delete holding an older generation after a Relink is discarded;
    - the recovery probe leaves a Dead grant dead;
    - `remote_login.driver("fanvue")` refuses with "fanvue links by consent".
  - `test_account_isolation_gate` gains UUID-path cases (GET and DELETE, upper and lower case) and the "authorise before Platform" ordering case.
- **Seam 2: the Verdict harness** (`automation_executor.run_once` via `test_platform_kind_verdicts._drive`).
  - Fanvue joins `KIND_VERDICTS` and every `_kind_verdicts_*` `VERDICTS`. Every kind and branch is `gated:not_built:unproven_kind`.
  - `_drive` selects the Fanvue fake for `platform == "fanvue"` and uses synthetic UUID account ids. The fake must record zero calls.
  - The existing lift-table test runs unchanged against the new Shim's markers; the drift test runs after its validator accepts `consent`. The Lift table gains every new reason, `not_built:unproven_kind` included.
- **The Alias map public interface.** `test_fanvue_ids.py` drives `to_alias` / `to_uuid` / `sent_ms` / `message_aliases` / `clear_cache` on a temp DB: tie ordering, paging across pages, per-kind key casing and cross-Creator scoping are only deterministic here; the read routes (Seam 1) cover the HTTP projection once they exist (ticket 15 review).
- **Migration.** `test_fanvue_migration.py` follows `test_owner_tokens_migration.py`: a scratch SQLite stamped at the previous head, `upgrade` to the new revision, shape equal to `Base.metadata.create_all` (columns, `UNIQUE(account_id, alias)`, indexes), then `downgrade` drops both tables. Upgrading from an empty base is not the house check: it fails today at `0002_saved_replies` (measured, `alembic upgrade head` on a scratch DB), because boot uses `create_all` and stamps.
- **Seam 3: the `FanvueClient` public interface** (fake transport and fake clock), for invariants HTTP cannot reach deterministically. `test_fanvue_client` covers:
  - Admission per key and share, borrowing (higher priorities only; P1 never takes P0's share), the reserved in-flight slot, the batch cap of 20 and the mass-history ceil(page/25) charge;
  - 429 resend once or refuse beyond 120 s;
  - resync by `X-RateLimit-Scope`;
  - single-flight refresh across two threads and two processes (a second process through the file lock): the fake sees one refresh grant;
  - a lost refresh reply re-presents the same token once;
  - a newer generation on disk is adopted;
  - a second 401 or `invalid_grant` gives `FanvueAuthDead`; `403 Insufficient scopes` gives `FanvueAuthDead(missing_scope)`; `invalid_client` and a client-id mismatch give an app config error with nothing marked dead;
  - an unknown kid and a failed decrypt give `reauth_required`;
  - the key is never regenerated while a grant exists;
  - the scope set is pinned.
- **Fake fidelity: the fake against a committed capture.** Where a scrubbed real capture exists (`.scratch/fanvue-relay/capture/fixtures/`), one case compares the fake's response shape for that endpoint with it, so the fake follows Fanvue rather than the Shim (ticket 22 review).
- **Named exception to "no private state": resets and page-size knobs.** Tests may clear the tracking caches (`of_tracking_api._COMPUTED`, `_CLAIMERS_CACHE`, `_CLAIMERS_FAILED`, as the OnlyFans tracking tests already do) and shrink `fanvue_shim.PAGE_MAX` / `WALK_PAGE_CAP` to reach paging and cap paths with a small fake; assertions still go through Seam 1 (ticket 22 review).
- **Seam 4: the app** (vitest).
  - `fanvueConnect.test.ts` is a table over `reduce`, `canStart` and `pollDelay` (template `fanDrawerForm.test.ts`).
  - `platform.test.ts` gains the fanvue row and the `consent` login default.
  - `AddCreatorModal.test.tsx` and `addCreatorWizard.test.ts` gain the Fanvue section, with the consent card the only method.
  - A `relay.test.ts` row covers `describeLoadError` for `reauth_required` with the label.
  - `FanvueConnectCard.test.tsx`: the click opens `about:blank` synchronously, then sets its location to `authorize_url`; with standalone iOS mocked it navigates the same window; a `not_configured` start shows the Setup → Keys link.
- **Real path.** `verify-app up --fanvue` drives the app on a normal boot (supervisors on, unlike `_harness`).
  - The owner logs in, Creators lists the synthetic Fanvue creator with the Fanvue logo, and Add Creator → Fanvue shows the Connect card. Screenshots are taken of the trigger and the settled state.
  - A browser read of the Fanvue creator's chat list shows a synthetic fan name that only the fake holds, and `fanvue_demo.py calls` shows the fake received `GET /v1/chats` and no write. That proves browser → relay → Shim → fake; no Fixtures fallback (the router answers `{}` for unmatched `/api/*`, `scripts/demo-shots/capture.py:103`, which would hide a broken dispatch).
  - `api /admin/accounts` shows the row with `platform: "fanvue"` and the UUID id, and the relay log (copied to the run's evidence at `down`) holds no Traceback except two named harness artefacts, matched on exception line (plus raising frame for the KeyError) and never naming Fanvue or her id: `KeyError: 'headers'` raised at `of_client.py:366` (the fixture OnlyFans Creators' `{}` sessions) and `database is locked` from any frame (SQLite contention with the seed's long write on a loaded laptop).
- Prior art:
  - `service/tests/test_fansly_mass_reads_routes.py` (HTTP plus Fansly stub);
  - `service/tests/test_account_isolation_gate.py`;
  - `service/tests/test_platform_kind_verdicts.py` with `fansly/stateful_fake.py` and `fansly/test_stateful_fake.py`;
  - `service/tests/test_platform_table_drift.py`, `service/tests/test_platform_lift_table.py`;
  - `scripts/demo-shots/fansly_relay.py` and `fansly_nova.py` (the demo install pattern);
  - `app/components/chat/fanDrawerForm.test.ts`, `app/components/setup/addCreatorWizard.test.ts`.

## Acceptance
```sh
set -e
cd "$(git rev-parse --show-toplevel)"
MAIN="$(git worktree list --porcelain | awk '/^worktree /{print $2; exit}')"
[ -e venv ] || ln -s "$MAIN/venv" venv
[ -e app/node_modules ] || ln -s "$MAIN/app/node_modules" app/node_modules
test "$(PYTHONPATH=. venv/bin/alembic -c service/db/migrations/alembic.ini heads | grep -c '(head)')" = 1
nice -n 10 venv/bin/python scripts/run_tests_parallel.py service/tests fanvue -j 8
for t in test_fanvue_migration test_own_data test_platform_kind_verdicts test_platform_lift_table test_platform_table_drift test_account_isolation_gate test_fansly_mass_reads_routes test_route_order test_cell_scope; do
  nice -n 10 venv/bin/python "service/tests/$t.py"
done
venv/bin/python scripts/comment_budget.py --check
(cd app && nice -n 10 pnpm exec vitest run lib/platform.test.ts lib/relay.test.ts components/setup/)
test -s docs/fanvue-read-surface.md
test -s app/lib/__fixtures__/fanvue-read-surface.json
for m in fanvue_client.py fanvue_grant.py fanvue_ids.py fanvue_shim.py; do grep -q "$m" Dockerfile; done
grep -qx 'service/secrets/' .dockerignore
grep -q 'fanvue_token_key' deploy/ae/ae-backup
if git grep -nE 'access_token"?: ?"[A-Za-z0-9._-]{20,}' -- fanvue service app/lib/__fixtures__; then exit 1; fi
D=scripts/verify-app/drive.py
F=scripts/demo-shots/fanvue_demo.py
unset VERIFY_APP_RUN
nice -n 10 venv/bin/python $D up --fanvue
UUID="$(venv/bin/python $F creator-id)"
RUN="$(ls -td .scratch/verify-app/*/ | head -1)"
venv/bin/python $D login --as owner --goto /creators
venv/bin/python $D click --role button --name "Page 3" --exact
venv/bin/python $D wait --text "Nova Rae (Fanvue fake)"
venv/bin/python $D screenshot --path fanvue-creators.png
venv/bin/python $D snapshot --path fanvue-creators.yml
grep -q '^ *- cell "Fanvue"$' "$RUN/fanvue-creators.yml"
venv/bin/python $D api /admin/accounts > .scratch/fanvue-accounts.json
grep -q '"platform": "fanvue"' .scratch/fanvue-accounts.json
grep -q "$UUID" .scratch/fanvue-accounts.json
venv/bin/python $D goto /messages-pro
venv/bin/python $D click --role tab --name "Nova Rae (Fanvue fake)"
venv/bin/python $D wait --text "$(venv/bin/python $F fan-name)"
venv/bin/python $D screenshot --path fanvue-chats.png
venv/bin/python $F calls > .scratch/fanvue-calls.txt
grep -q 'GET /v1/chats' .scratch/fanvue-calls.txt
if grep -qE '^(POST|PUT|PATCH|DELETE) ' .scratch/fanvue-calls.txt; then exit 1; fi
venv/bin/python $D down
venv/bin/python - "$RUN/relay.log" "$PWD" "$UUID" <<'PY'
import re, sys
log, root, uuid = sys.argv[1:]
records = re.split(r"\n(?=\d{4}-\d\d-\d\d )", open(log).read().replace(root, ""))
LOCKED = ("sqlite3.OperationalError: database is locked",
          "sqlalchemy.exc.OperationalError: (sqlite3.OperationalError) database is locked")
def block_known(b):
    lines = b.splitlines()
    files = [i for i, ln in enumerate(lines) if ln.lstrip(" |").startswith('File "')]
    if not files:
        return False
    exc = next((ln for ln in lines[files[-1]:] if ln and not ln.startswith((" ", "|"))), "")
    if exc == "KeyError: 'headers'":
        return lines[files[-1]].endswith('/service/of_client.py", line 366, in __init__')
    return exc in LOCKED
def known(r):
    if re.search(rf"fanvue|{uuid}", r, re.I):
        return False
    blocks = re.split(r"Traceback \(most recent call last\):", r)[1:]
    return bool(blocks) and all(block_known(b.split("\n\nDuring handling")[0].split("\n\nThe above exception")[0]) for b in blocks)
sys.exit("\n".join(r for r in records if "Traceback" in r and not known(r)) or None)
PY
nice -n 10 scripts/run-tests.sh
# manual (floor 2, image build): nice -n 10 docker build -t fanvue-relay-check . && docker run --rm fanvue-relay-check python -c 'import service.fanvue_backend as b; b.Shim'
# manual: agent posts branch feat/fanvue-relay + HEAD sha to coordinator 42155d2a and the Manager thread twice: ping #1 after build step 1 (fake), ping #2 after story 58 (sandbox creator)
# manual: owner, in the sandbox creator account on fanvue.com/dev, creates an API-only app with redirect http://127.0.0.1:3000/admin/fanvue/oauth/callback and the scopes above; agent opens request_secret (file) for the client id + secret before the dialog closes
# manual: owner starts a laptop dev stack on a scratch DB with the app on 127.0.0.1:3000, clicks Connect with Fanvue and approves
# manual: agent proves the /admin/accounts row (platform fanvue, uuid id), fanvue_session.json is an encrypted envelope at 0600, and one real GET /api/of/v2/users/me answers through the app
```

## Depends on
No earlier Phase; it builds on the branch base (origin/main f228a579a). Inside the Phase, the UUID isolation fix lands before the consent routes (ticket 06 merge gate, `.scratch/fanvue-relay/issues/06-linking.md:42`), and the registry, Shim, alias map and grant store land before the read routes (`.scratch/fanvue-relay/issues/12-manager-read-surface.md:43`). The fake carries every automated check; only the manual real-provider proof waits on the owner's hand steps (laptop dev app, redirect, keys, consent). Build order (one spec, two pings, story 57):
1. UUID isolation fix → registry + `open_kinds` → alias map → read Shim → Fanvue fake → `verify-app --fanvue`. Tracer bullet on the fake: seeded creator → `me` → chat list → two thread pages → one media load; then the rest of the route table. Ping #1 "fake-backed read surface".
2. Consent routes + grant store → backup exclusion → permissions → owner hand steps (story 58). Ping #2 "real read surface on the sandbox creator".

The Phase still owes every route row an outcome before ping #1. The isolation fix still lands before the consent routes (ticket 06 gate), so the order above keeps it.

## Out of Scope
- The Fanvue poller, Echo frames, mark-read and unread wiring, the reply-side unread resets, and 07 sites 3–5 (sender paths, `of_live_window`, the `events.py` int fallback). These are Phase 02's inbound work; nothing reads them before then.
- Every Shim write (send, mass, vault upload, posts, lists, notes), 04's gate items G1–G7, the shared error classes in the mass and paging catch tuples, and opening any automation kind. All Phase 02.
- The webhook receiver. Phase 02, late. Only its table ships here.
- 09's other callers: the `of_upload` +1, the `scrape_chats` gap detection, Phase 02, with the 09 callers; while every kind is Blocked, nothing here pages by adjacency. Own-data export of `fanvue_ids` is in this Phase (Owns, with the migration). Prune adds nothing: Creator delete removes only the account dir (`service/accounts.py:311`) and no Creator table is pruned, so `fanvue_ids` stays like `messages` and a relink of the same UUID keeps its Fans' keys. Cell move waits on Fanvue Cell admission (below); the fleet refuses Fanvue in Release 1.
- `CAP_MODE`, new caps, grey sites, `refusalText` and the reason-parity fixture. Phase 03 (ticket 11). Phase 01's row lacks come from the drift test alone.
- `fanvue_revenue` and the Proof purchases. Phase 04.
- AI on Fanvue. AI kinds are Blocked here like every kind and lift in Phase 02 through the shared chain with no Fanvue-specific guards or disclosure (owner reversal). There is no `ai_messaging` Lack, no `ai_authorised_at` stamp and no attestation in the card.
- Agency-member grants and Fanvue Cell admission. 05 §5 phase 2; the fleet refuses Fanvue in Release 1. That covers 07 site 2: cellRoute, fleet, `oi-cell-stage`.
- The web route, `remote_login_fanvue`, a capture route and extension hosts: barred by policy §5.1.10 (ADR-0085).
- Live webhook registration, the AE Fanvue app and the AE redirect URI. AE is out of scope for this effort (owner: local branch only).
- PRs, merges and deploys (owner).

## Further Notes
- ASSUMPTION: every automation kind on Fanvue is refused before it runs by a registry `open_kinds` set and one reason `not_built:unproven_kind`. Read-only kinds would otherwise run as soon as the read Shim exists, and `scrape_chats` would hit the unfixed 09 adjacency sites. Rung 3 (the executor's `unknown_refusal` short-circuit) plus rung 4. Overturned if Phase 02 lifts kinds per Shim method instead; then the field is dropped in the same change.
- ASSUMPTION: the isolation fix scans UUID-shaped path segments instead of using the route matcher 07 suggested, because the existing gate already scans segments and `is_account` decides. Rung 3. Overturned if a route carries a UUID-shaped segment that is not an account id and `is_account` would wrongly match it.
- ASSUMPTION: AI sends and their context reads get room from P1's own 60-point share plus idle P2/P3 share, with no borrowing from P0 and no floor (rung 5; ticket 04 §7 and CONTEXT.md "Admission share" allow higher-only borrowing). Overturned by a mixed-load trace where P1 queues past its budget while P0 sits idle.
- ASSUMPTION: a Fanvue `refresh=true` read without an explicit `X-Priority` is admitted at P3, because the app's mount revalidate sends it with no header (`app/lib/ofMirrorDataQueries.ts:43`) and `_current_priority()` reads that as user (`service/server.py:2020`); `X-Priority: user` keeps P0 and OF/Fansly are unchanged (rung 4, Fanvue-only). Overturned if a user-clicked Refresh reaches the relay without the header; then the app sends `X-Priority: user` on that click.
- ASSUMPTION: Manager page keys `/fanvue-manager/{messages,vault,lists,insights,queue,notifications,tracking-links}` follow the OF Manager's section names (rung 3). The Manager thread may rename them in one `PAGE_MAP` edit.
- ASSUMPTION: an unknown offset walks at most 5 pages before 409 `cursor_lost` (rung 5). Overturned if the app's paging hits it in normal use.
- ASSUMPTION: the `refresh=true` floor is 10 s per (account, path) (rung 5, matching the poller cadence).
- ASSUMPTION: Fanvue's signed media URLs load with a bare session and no bearer (rung 1 for "signed and short-lived", `tutorials_working-with-media.md:13,33`; inferred for no bearer). Overturned by a 401 from `media.fanvue.com` on the first real read.
- ASSUMPTION: the laptop dev app's redirect is pinned to `http://127.0.0.1:3000/admin/fanvue/oauth/callback`, with `next dev` on its default port rewriting `/admin/*` to the relay (rung 5). The owner may pick another port; it then goes into `FANVUE_REDIRECT_URIS` and the app's redirect list together.
- ASSUMPTION: `verify-app --fanvue` lets the Fanvue creator's `/api/of/*` reads fall through the browser router to the relay, so the demo runs the real Shim on the fake (rung 3, the `fansly_relay` install), and `/messages-pro/<uuid>` lists that creator's chats. If the passthrough cannot be built the Acceptance fails; there is no Fixtures fallback, because the router's `{}` answer (`scripts/demo-shots/capture.py:103`) would hide a broken dispatch.
- ASSUMPTION: background sweeps that call OF-only client methods on every account skip or refuse a Fanvue creator through the Shim's missing-method refusal. Any crash the demo stack logs is a Phase 01 bug, not Phase 02's.
- ASSUMPTION: the Lift table stays one table in `fansly/FANSLY_PARITY_STATUS.md`, with a reason shared by Fansly and Fanvue keeping one row that names both (rung 3, `test_platform_lift_table.PARITY`).
- ASSUMPTION: the recipe-doc edit (`docs/platform-recipe.md`) lands in this Phase as a separate commit, opening the Fanvue section with the Id width trap row and the Proofs table Phase 04 fills; the map lists it with no Phase and no other doc for Fanvue recipes exists (rung 4). Overturned if a per-site `fanvue/` recipes doc is wanted; then the section moves there and Phase 04's pointers follow. The `.dockerignore` secrets line already landed (`.dockerignore:10`, measured).
- ASSUMPTION: the backup exclusion is a code edit to `deploy/ae/ae-backup` here (skip `service/secrets/fanvue_token_key`, drop `FANVUE_TOKEN_KEY` from the bundled `.env`); nothing runs on AE (rung 4, ADR-0086 needs it, owner: local branch only). Overturned if the owner wants the key in backups, which ADR-0086 rejects.
- ASSUMPTION: `describeLoadError`'s platform label and `reauth_required` branch (reading `body.detail.error`) are built here because ticket 12 §2 needs them for the read surface. Phase 03 (11 §6) adds only its 501 branch and call sites.
- ASSUMPTION: Fanvue refusals the app branches on use FastAPI's `{detail: {error, message}}` shape (dead grant, missing scope, app not configured), one shape for Phase 01 and Phase 03 (rung 3: `HTTPException(detail=dict)` is house practice; six-hats Black). Overturned if the Backend API-error handler cannot emit a dict detail; then both Phases read the flat `error` field instead.
- ASSUMPTION: `fanvue_ids` gets no prune path; it lives and dies like `messages` because Creator delete prunes no Creator table (rung 3, `service/accounts.py:311`). Overturned if a Creator-data purge is built; then `fanvue_ids` joins it.
- ASSUMPTION: the Phase stays one spec with two pings instead of a 01a/01b split (rung 4, coordinator steer; the owner's "read surface first" is met by ping #1). Overturned if build step 1 cannot reach ping #1 without consent code; then step 2 becomes its own Phase.
- ASSUMPTION: the sandbox creator can consent to its own app (06, rung 2 + 5). The falsifier is a refused first consent; then a second test creator is a hand step.
- ASSUMPTION: one creator keeps one UUID across consent, relink and webhooks (ADR-0087, rung 5).
- Policy note, not a decision: the owner reversal runs AI on Fanvue with no §4.3.2 duties (creator authorisation, pause, never deny being AI). That risk falls on the single Fanvue app that serves every creator (ADR-0085). Phase 01 builds no AI, so nothing here depends on it.
- ASSUMPTION: message paging sends `sentBefore` and `receivedBefore` both set to X's send time plus 1 ms and drops rows whose alias is ≥ X, so tied timestamps across a page edge are kept (rung 5). Overturned if Fanvue filters at second or day granularity (the OpenAPI types it `date` while its example is a date-time); then the pad widens to that unit and the drop rule stays.
- ASSUMPTION: chat media takes `from_user` as a string and honours only the creator's own UUID, filtering `ownerUuid`; OF and Fansly keep the int check and still 422 a non-int (rung 5). Overturned if the Manager thread needs fan-sent media, which Phase 02's Shim adds.
- ASSUMPTION: non-message aliases share one counter per account, with `UNIQUE(account_id, alias)`, so one integer never names two kinds of one creator; cross-creator reuse stays allowed (ADR-0088 per Creator, rung 2; the counter shape is rung 4). Overturned if a caller resolves an alias without the request's account.
- ASSUMPTION: `schedules` merges scheduled mass messages with unpublished posts that have a future `publishAt` (`/v1/posts?includeUnpublished=true`) (rung 1 for the field, rung 5 for the merge). Overturned if the Manager thread's calendar wants posts from a separate route.
- ASSUMPTION: tracking links keep the `?account_id=` query, pass Fanvue's `linkUrl` through, set `source: "fanvue"` and re-raise Fanvue errors into the error map, leaving OF's swallow-to-`of_available:false` path as is (rung 1 for `linkUrl`, rung 5 otherwise). Overturned if the app reads tracking links only through `X-Account-Id`.
- ASSUMPTION: every Fanvue page prefix goes in `READ_ONLY_GRANTS`, grants stay per prefix rather than per Platform, and `/api/of/v2/insights` is also granted by `/of-manager/statistics` to satisfy the import-time assert (rung 3, `service/permissions.py:432,443`). Overturned if the owner wants a Fanvue page to stop reading OF creators on a shared prefix.
- ASSUMPTION: the link lock is process-wide and keyed by the proved UUID; one relay process owns each account, so no cross-process lock is needed (rung 3, the grant file lock covers the write). Overturned if two relay processes serve one accounts dir.
- ASSUMPTION: new backend tests are plain scripts that exit non-zero on failure, not pytest-only files, because the runners execute files as scripts (`scripts/run_tests_parallel.py:32`, rung 3).

## Review
codex, 2026-12-01. Two calls (blind, then draft) on a sparse read-only workspace. The draft call cited a Phase 02 spec path it could reach through the workspace's git objects; the blind call says it opened no phase spec.

Blind call:
- B1 Reuse typed Relay routes, small typed Fanvue routes only where the contract cannot carry a field. **accept**: already the route table's rule; the new Message paging, Chat media and Tracking links sections are those exceptions.
- B2 Shared agency grant or prefixed/string ids as alternatives. **reject**: per-Creator grant and bare UUID are ADR-0086/0087 and owner decisions; agency grants are 05 §5 phase 2, Out of Scope.
- B3 Prove one vertical slice before filling the table. **partial**: Depends on now names the tracer bullet (consent → me → chats → two pages → one media) and the in-Phase order; the whole table stays in the Phase (map item 1).
- B4 Tracking needs `?account_id=`, builds an OnlyFans URL, swallows failures. **accept**: new Tracking links section (keep the query, `linkUrl`, `source: "fanvue"`, errors re-raised) and tests.
- B5 Revenue scopes from its query and reads rollups. **reject**: the spec already serves `/admin/stats/revenue` from relay rollups and earnings from insights; the Fanvue revenue lane is Phase 04.
- B6 Registration starts a pump, supervisor and `revenue_tick`; Verdict inventory. **partial**: idle `ws`, empty `revenue_tick` and full Verdict rows were already specced; added a normal-boot demo (supervisors on) with no Traceback in `stack.log`.
- B7 Isolation scans digits only, `PAGE_MAP` grants writes, `/img` checks cache before a client. **partial**: UUID isolation was already in; read-only grants accepted (Permissions); `/img` cache-first is house behaviour and a signed URL needs no client, so only a no-`Authorization` test is added.
- B8 Durable link completion, persist failure, generation fences, redaction, backup without the key. **accept**: `linked` only after grant re-read, first-link failure cleanup, older-generation updates discarded, sink canaries, `ae-backup` exclusion.
- B9 Fake at outbound HTTP, two creators, two principals, restart. **accept**: two creators in two agencies, foreign-principal callback and poll, restart via `drop` then re-read.
- B10 Paging falsifier: >50 messages on one date, tied timestamps, broadcasts. **accept**: Message paging section (date pair, +1 ms, drop ≥X, walk past 50), fake pages per OpenAPI, test case.
- B11 Per-Creator counters let different fans share an alias for blacklist. **partial**: the per-Creator map is ADR-0088 (rung 2); lookups take the request's account, and an account-scoped blacklist match is a Phase 02 lift precondition; nothing reads the blacklist while every kind is Blocked.
- B12 Sandbox consent can overturn loopback, UUID and creator-route coverage; a mixed trace can starve a click. **partial**: the three falsifiers already sit in ASSUMPTION lines; the starve half is accepted as mount revalidate at P3 and no P0 borrowing.
- B13 The slice is open (0 Fanvue files). **reject**: observation, no decision to change.

Draft call:
- D1 Fanvue page prefixes grant writes; grants should be Platform-aware. **partial**: every Fanvue prefix goes in `READ_ONLY_GRANTS` and a limited-role HTTP test is added; Platform-aware grants rejected, grants stay per prefix (house rule, `service/permissions.py:432`).
- D2 Concurrent first links race; hooks link the request user. **accept**: per-UUID lock around collision check, admission, meta, grant and agency link; the starting principal is linked; concurrency test.
- D3 Chat media `from_user` int gives 422. **accept**: Chat media section, string `from_user`, creator-only, OF/Fansly unchanged.
- D4 Schedules lose scheduled posts. **accept**: schedules merges `/v1/posts?includeUnpublished=true` future posts; test.
- D5 Aliases collide across kinds and creators; same-ms page edge. **partial**: one non-message counter per account plus `UNIQUE(account_id, alias)` and kind-mismatch 404 accepted; cross-creator detection rejected (ADR-0088 per Creator, lookups scoped by request); page edge fixed by Message paging.
- D6 Tracking contract bypassed. **accept**: as B4.
- D7 Admission misses batch cap 20, mass-history ceil(page/25), 403 Insufficient scopes. **accept**: costs per ticket 04, `missing_scope` → `reauth_required`, client tests.
- D8 Refresh-floor test hides a no-op Refresh; head has no TTL. **accept**: first fetches, repeat held, after-floor fetches again; floor only on `_account_ttl` routes and the tail cache, head always fetches.
- D9 Stories 5–11, 13, 21–22, 45–46, 49 unproved. **accept**: PKCE, expired/replayed state, foreign poll, 303 + Referrer-Policy, owner reads after link, `not_configured`, `/img` no bearer, `remote_login` refusal, `FanvueConnectCard` popup and iOS tests.
- D10 Grant lifecycle failure cases and ticket 05 canaries. **partial**: old-generation update, recovery probe, failed decrypt, client-id mismatch, 0600, uvicorn `LogRecord`, Basic/Bearer/personal canaries through `AppError` and run rows, lost-reply re-present all accepted; the public-sync scan rejected (owner: local branch only, nothing syncs).
- D11 `&&` hides a missing file under `set -e`; pytest-only files exit 0. **accept**: one check per line; new tests are plain scripts.
- D12 Demo proves a seed only; router `{}` hides broken dispatch. **accept**: accounts row asserted (platform + UUID), browser chat read of a fake-only fan name, `fanvue_demo.py calls` shows `GET /v1/chats` and no write, no Fixtures fallback.
- D13 One-head and grep checks pass without a working migration or image. **partial**: all four modules grepped and a built-image import added as a manual line (floor 2: image build); upgrade-from-base rejected because it fails today at `0002_saved_replies` (measured), replaced by a house per-revision migration test.
- D14 Drift test rejects `consent`; route and cell goldens. **accept**: validator edit, goldens and Cell scope regenerated, both suites in Acceptance.
- D15 `.dockerignore` `service/secrets/` already landed. **accept**: dropped from the separate commits.
- D16 Backup exclusion unowned. **accept**: `deploy/ae/ae-backup` edit owned and grepped; nothing runs on AE.
- D17 P0 floor and reverse borrowing exceed the re-cut; app `cursor_lost` belongs to the Manager thread. **accept**: floor and P0 borrowing dropped; 409 `cursor_lost` is a documented contract only.
- D18 "None" is right only for predecessor phases. **partial**: kept "no earlier Phase", added the in-Phase order and the owner hand steps the manual proof waits on.

Six-hats (plan review, 2026-12-01):
- White/Black: `fanvue_ids` prune/export/Cell move unowned, so own-data export silently omits the Alias map. **partial**: export accepted but lands here, not in Phase 02, because the migration that adds `fanvue_ids` turns `test_own_data` red unless `own_data.TABLES` classifies it (measured, `service/tests/test_own_data.py:81`); prune rejected, since Creator delete prunes no Creator table today (`service/accounts.py:311`, measured) and keeping rows keeps Fan keys on relink; Cell move stays out with Fanvue Cell admission.
- White: Phase 04 edits a "Fanvue recipes doc" and Proofs table that do not exist; the id-width trap row has no Phase. **accept**: this Phase's recipe commit opens a Fanvue section in `docs/platform-recipe.md` with the Id width trap row and an empty Proofs table; Phase 04 adds its money, time and purchase rows and Proofs rows there.
- Red/Green: Phase 01 too big for "read surface first"; split 01a/01b. **partial**: one spec kept, with a Build order and two pings (story 57): ping #1 on the fake-backed read surface before any OAuth work, ping #2 on the sandbox creator. A 01a/01b split would duplicate the Owns and Acceptance lists for no ship gain (local branch, coordinator commits).
- Black: dead-grant shape differs (`{upstream_status}` here vs `detail.error` in Phase 03). **accept**: error table answers `{detail: {error:"reauth_required", message}}` (app-not-configured too); `describeLoadError` reads `body.detail.error`.
- Black: work owned twice (`from_user`, `describeLoadError`, drift "consent" widening). **accept**: all three stay here; Phase 02 drops `from_user`, Phase 03 drops the widening and keeps only its 501 branch and call sites.
- Blue 2: recipe commit gets Proofs table + id-width row. **accept**: as above.
- Blue 3: Fable gate, then this Phase's tracer bullet with the ping after fake reads. **accept**: Build order step 1 ends at ping #1.

## Capture (2026-12-01, measured)

Read-only sandbox capture, `.scratch/fanvue-relay/capture/DIFF.md` (rung 1). These override the lines above where they conflict:
- `notifications_count` is built, from `GET /v1/chats/unread` (`unreadChatsCount`, `unreadMessagesCount`, `unreadNotifications{…}`), not unsupported. It also fills `me.chatMessagesCount` and `me.notificationsCount`.
- The Alias map keys are opaque strings, not only UUIDs. Vault folders key on `name` (no id); smart lists key on slugs (`subscribers`, `muted`, …), returned as a bare array. `list_users_in` serves smart slugs via `/chats/lists/smart/{slug}` and custom lists via `/custom/{uuid}`. Only UUID keys are lowercased.
- Notification payloads carry raw `post_uuid`, `originator.uuid` and `receiverUuid`; the Shim aliases them (kind `user` / `post`) or drops them, so story "no raw UUID but the creator's" holds.
- Media URLs need the `variants` query param; without it `variants: []`.
- Rate-limit headers show only the tightest bucket (`x-ratelimit-scope` = `actor` | `route`); `/v1/creators/{own}/…` has its own actor budget; a 403 debits points. Admission resyncs per scope seen, never assumes one scope per response.
- Paging is `{data, nextCursor, total}`; `hasMore = nextCursor != null`. Smart lists, automated messages, promotions and free-trial links are unpaged.
- `me.subscribePrice` needs `GET /v1/users/account` (not on `/users/me`).
- Dynamic lists answer 403 `FORBIDDEN` with every scope granted (inferred plan gate): the dynamic-list read is Unsupported → `platform_lacks:dynamic_lists` until shown otherwise.
- Timestamps are ISO with ms and `Z`; money is integer cents, `currency: null`; free items have `price: null`.
- ASSUMPTION: link start's host is `x-forwarded-host` (else `Host`) with `x-forwarded-proto` (else the scheme), validated by `toolbox_decide.public_base`; only when that fails does `APP_PUBLIC_URL` stand in, and only then the 503 `no_public_host` answers. The redirect `{base}/admin/fanvue/oauth/callback` must equal an entry of `FANVUE_REDIRECT_URIS` (comma- or space-separated); unset refuses every host with 400 `redirect_not_allowed` (rung 3, `mcp_oauth._request_host` + toolbox precedent). Overturned if a proxy in front of the relay rewrites `Host` without `x-forwarded-host`; then `APP_PUBLIC_URL` goes first.
- ASSUMPTION: start checks keys (503 `{error:"fanvue_app_not_configured", state:"not_configured"}`), then host. On a Cell the three link routes are `closed` rows in `service/cell_scope.json`, so the route guard answers 403 `cell_scope_closed` before any handler runs (rung 3, the guard is how every Cell refusal is made). Overturned if the card must show `not_configured` on a Cell too.
- ASSUMPTION: the callback always answers 303 to a relative `/creators?fanvue_link=<link_id>` (or `?fanvue_link_error=expired|principal_mismatch` when no record or a foreign principal), and every refusal lands on the record as `error` for the poll: `expired`, `principal_mismatch`, `consent:<code>`, `token_exchange:<code>`, `no_refresh_token`, `missing_scope`, `prove_failed`, `account_mismatch`, `not_configured`, `save_failed` (rung 4). Overturned if ticket 30's card needs a different return path or reason set.
- ASSUMPTION: the scope check requires every pinned non-system scope (`fanvue_client.SCOPES` minus `openid offline_access offline`) in the token response's `scope`; system scopes may be dropped silently (rung 5). Overturned if Fanvue omits granted scopes from the token response; then the check reads `/v1/users/me` permissions instead.
- ASSUMPTION: `fanvue_backend.save(tokens, me, *, client_id, make_active=True)` takes the token dict, not a grant object, and holds `fanvue_grant.path_lock(<grant path>)` (a per-path re-entrant lock, so per creator UUID) across meta, grant write and read-back; `GrantStore.write_next` reads the generation under the same lock and raises `GrantCorrupt` rather than overwrite an unreadable grant. Ticket 26's refresh and 28's collision check take this one lock. `make_active=True` follows the `remote_login` precedent, and meta.json is chmodded 0600 beside the grant (rung 3). Overturned if two relay processes share one accounts dir; then the lock becomes a file lock.
- ASSUMPTION: the link is `linked` once the grant reads back; a failure in the post-link hooks (client load, pump restart, agency link) is logged and shown on the poll as `warning: "post_link_hooks_failed"` beside `state: "linked"` (rung 4). Overturned if ticket 30's card needs the agency link to be part of `linked`; then the hook failure becomes an error that also drops the saved grant.
- ASSUMPTION: after the hooks the callback reads back (`auth.account_ids_for`) that the starting user's agency sees the Creator; if not, or if the read-back itself fails, the link still ends `linked` with `warning: "agency_link_missing"`, because `_sync_and_link_after_bootstrap` logs and swallows a failed agency link (rung 4). The terminal result is published once, after hooks and read-back, so a poll never sees `linked` without its warning. Overturned if that helper starts raising; then the read-back goes.
- ASSUMPTION: Connect with Fanvue is owner-only: `/admin/fanvue` is in `chatters._CHATTER_BLOCKED_ADMIN_PREFIXES` (the `/admin/login` precedent), so a chatter session gets 403 on start, poll and callback, since a chatter's link would save a grant with no agency (rung 3).
- ASSUMPTION: `GET /admin/fanvue/oauth/callback` passes the account-isolation 401 with no session (`fanvue_link_api.anonymous_surface`, the `mcp_api.anonymous_surface` precedent) so an expired Relay session still pops the state, records `session_expired` and answers the clean 303; nothing is exchanged or saved without a session matching the starting principal (rung 3). The share-token gate is unchanged: an expired session still carries its cookie. Overturned if the callback ever needs to work with no cookie at all behind `SHARE_TOKEN`.
- ASSUMPTION: a first link whose grant write or read-back fails removes the account dir it created (or only the meta.json it created if the dir already existed); when meta.json already existed, even unreadable, its exact bytes are put back and the old grant is left alone. A fresh meta.json is created with `O_EXCL` at 0600 before `upsert_account` fills it, so it is never readable wider (rung 3).
- ASSUMPTION: the post-link hooks run `server.post_bootstrap_hooks` from the sync callback (threadpool, context copied), so `_get_request_user()` there is the starting principal because a foreign principal was already refused (rung 3, `remote_login._capture_and_persist`). Overturned if the callback ever completes off the request (e.g. a background retry); then the hook takes the principal explicitly.
