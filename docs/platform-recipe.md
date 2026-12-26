# Platform recipe

How a new Platform (site #2 onward) joins the Relay. Terms follow `CONTEXT.md` → Platforms; decisions in ADR-0053 to ADR-0057. The creator-UI copy (Mirror) is `docs/platform-mirror-recipe.md`.

## What one entry buys

One Platform registry entry plus one Backend module covers **Relay dispatch** only: client, Live connection, eviction, revenue tick, send check, API error and Lacks flags. OnlyFans has no Backend module; its empty slot is the default path.

These are separate edits, each owned by a step below:

- capture route `POST /admin/session/<key>` (Fansly's is `POST /admin/session/fansly`): a pasted-session Platform sets `pasted_session=True` on its `service/platform_metadata.py` entry and its Backend declares `PasteBody` (the paste body model; its class name is the OpenAPI component) + `paste_session(body) -> (account_id, session)` (raise `SessionRefused` for a 400); `service/accounts_admin_api.py` registers the route from the registry, no edit there. The flag also routes that path in Cells (Caddy intake, `cell_mode`, `cell_scope.json`), and adds it to `INTAKE_PATHS` in `app/lib/cellRoute.ts` (`deploy/fleet/tests/test_cell_route_mirror.py` fails until it does)
- `/img` host allowlist: the Backend module declares its CDN, never `service/img_api.py`: `CDN_SUFFIXES` (suffixes fetched through the account's client, e.g. Fansly's `(".fansly.com",)`), or for a Backend that fetches its own media `MEDIA_HOSTS`, `PUBLIC_MEDIA_HOSTS` (shared cache), `AUTH_HOST`, `media_url_ok(url)` and `fetch_media(client, url, *, timeout, headers=None)` (Privacy's); optional `UNREACHABLE` is the 502 detail when the fetch fails. `platforms.cdn_suffixes()` / `media_backend(host)` / `public_media_hosts()` / `unreachable_detail(client)` read them
- login extension host matches and interceptor (`loginExtensionMulti/manifest.json`, `fansly_interceptor.js`, `fansly_bridge.js`)
- the app Platform table (`PLATFORMS` in `app/lib/platformTable.ts`)
- the `Dockerfile` runtime-file `COPY` list (Fansly's names five `fansly/*.py` files; never the whole folder)
- manager flag + Mirror: the key in `MANAGER_PLATFORMS` (`service/platform_metadata.py` and `app/lib/featureFlags.ts`, kept equal by the registry test; `MIRROR_PLATFORMS` too if it ships a Mirror)
- manager pages: add `service/<key>_pages.py` (`PAGES`: page → label, read prefixes, OnlyFans counterpart page; dict order = nav order); `settings_schema.MANAGER_PAGES` loads it for every `MANAGER_PLATFORMS` key, so roles, built-in role defaults and route permissions pick it up with no edit to `settings_schema.py` or `permissions.py`
- app nav: in `app/lib/navData.ts` the `<KEY>_PAGES` block (label, href, OnlyFans `of` page) and one `MANAGER_NAV_DATA` entry (group label, Role settings tab, links, `fullAi`); its group icon is one `MANAGER_ICON` entry in `app/lib/nav.ts` (missing = compile error). The sidebar, `allNavLinks`, Permission pages, built-in role pages and the Role settings tab derive from them; a password-login Platform also sets `loginId` on its `PLATFORMS` row
- capture rig: the site's hosts in `fansly/capture/sites.py`

Every other shared file that names a Platform key sits in `SHARED_MENTIONS` (`service/tests/test_platform_registry.py`) with a line cap and a reason; `case_platform_names_stay_in_their_own_modules` fails on a new file or a higher count. A Platform's own files (`<key>_*.py`, `remote_login_<key>.py`) are exempt.

## Registry contract

`service/platforms.py`:

- `Platform(key, label, session_file, backend, lacks, login, ...)`, frozen; the trailing keyword switches (about 40, each defaulting to OnlyFans behaviour) are read from the dataclass itself, not listed here; `login` names the Browserbase login driver module (`"remote_login_<key>"`, the `LoginDriver` Protocol in `service/remote_login.py`), imported on first use
- `Lack`, a `str` Enum, value == name; members and reasons: `LACK_REASONS` in `service/tests/test_platform_registry.py`
- `ONLYFANS`, `FANSLY`, `FANVUE`, `PRIVACY`; `ALL`, `KEYS`, `SESSION_FILES`
- `service/platform_metadata.py` (stdlib only, symlinked into `deploy/fleet/bin`): `PlatformMetadata(key, session_file, requires_proxy, ...)` per entry, plus `PLATFORM_KEYS`, `ADMITTED_PLATFORMS`, `MANAGER_PLATFORMS`, `PASTED_SESSION_PLATFORMS`; fleet, Cell scripts and deploy checks read these
- `get(key)` strips and lower-cases first: missing, `None` or empty → `ONLYFANS`; a registered key → its entry; any other string → `UnknownPlatform(key)` (label "Unknown platform", no Backend module, every Lack, outside `ALL`). `require(key)` / `require_account(aid)` raise `UnknownPlatformKey` (a `ValueError`) where `get` would answer Unknown; `for_account(aid)`, `backends()`
- An Unknown platform account refuses every name with `platform_unknown:<key>` (`refusal_for_account`): client loads build nothing (`client_pool.get`, the executor's client factory, the Relay's client loader answering 501), and `run_once` finalises the claimed job skipped with that reason without calling the kind

A caller reads `p = platforms.for_account(aid)` and runs today's OnlyFans code when `p.backend is None` or the Lack is absent. Never compare a Platform key outside the registry's files. The source scan (`scan()` in `service/tests/test_platform_registry.py`) builds its probes from every non-OnlyFans registry entry's key, label and entry name, so it covers a new Platform as soon as step 6 registers it.

Backend module contract (`service/fansly_backend.py` is the model):

- `get_client(aid)` — cached Shim client; `FileNotFoundError` when no session is captured
- `drop(aid | None)` — evict one or all; `client_pool.evict` calls every backend's
- `ws(client)` — the Live connection
- `async revenue_tick(aid) -> TickResult` — takes no lock; callers hold `transaction_ingest._tick_locks[aid]`
- `check_sendable(**kw)` — the Shim's send check
- `APIError` — registered by the server's startup loop over `ALL`
- `Shim` — the Shim class, for the Capability test

Fansly's entry reads its `session_file` from `fansly_backend.SESSION_FILENAME`; that constant is a convention, not part of the contract.

## Steps

A step is done when its check passes.

| # | Step | Check | Model |
|---|---|---|---|
| 0 | Triage: logged-out look at signing headers, anti-bot challenge, JSON API host, websocket | one row per site in `docs/platform-triage.md`, every cell a Triage mark | Sonnet medium |
| 1 | Owner: creator + fan accounts, two Chrome profiles on two ports | both account ids print before any capture | owner, Sonnet |
| 2 | Auth / signer | signer reproduces every captured request; authenticated identity GET returns the creator | Opus; Fable consulted |
| 3 | Free capture loop → recipes doc | every row proven or ruled out with evidence | Sonnet medium |
| 4 | Shim | shape tests on scrubbed fixtures; Capability test passes | Opus |
| 5 | Websocket | recorded-frame translate test and pump test: one persisted inbound row, one automation trigger | Opus |
| 6 | Registry entry + Backend module; `Dockerfile` runtime `COPY` names the new Shim package files | `scan()` flags the new key and entry name; the new Backend module (plus any revenue or route file) is on `ALLOWED`; the registry test's hard-coded `ALL` / `KEYS` / `SESSION_FILES` / `backends()` / `free_follow` asserts name the new entry; registry, dispatch and scan tests pass; `scripts/run-tests.sh`; the image imports the Backend module | Opus |
| 7 | Session capture: extension hosts + interceptor, relay route, app login card, wizard entry | identity proven before anything is written; cross-Platform id collision rejected (409); link and relink through the real modal | Opus, Sonnet screenshots |
| 8 | `/img` host allowlist: `CDN_SUFFIXES` (or own-fetch `MEDIA_HOSTS`…) on the Backend module | avatar 200, unlisted host refused; `IMG_DECISIONS` in the registry test names the new hosts | Opus |
| 9 | App Platform table + Capabilities | vitest + Platform switch screenshot | Opus |
| 10 | Paid capture + revenue lane | each Proof purchase reconciled to its receipt: kind, amount, currency, buyer; one row across websocket + poll + restart; free actions bank nothing | owner, Opus |

Step 2 and the capture rig: hosts are per site in `fansly/capture/sites.py`, picked by `CAPTURE_SITE` (default `fansly`); `start_chrome.sh` still takes `PORT` + `PROFILE`.

Step 7's route follows Fansly's order: validate id → collision check → prove identity on an unpooled, pathless client → collision check again → only then write session (0600) + meta and run `post_bootstrap_hooks`. Unproven identity → 400, collision → 409, nothing written either way.

## Owner's action order

One Capture session per Platform, creator side recorded before and after each action:

1. tier + payment method
2. follow
3. DMs, typing, read both ways
4. free media
5. list create / add / members / rename / delete
6. block + unblock
7. username search
8. one paid sub (not a gift code)
9. one-person broadcast: one send, one schedule + cancel
10. one chat PPV at minimum price
11. one chat tip
12. optional post tip and post unlock
13. auto-renew off

Free actions (1–7) turn Blocked methods into built or Unsupported ones. Paid actions (8–12) are Proof purchases: a money code joins the Banking set only after one (ADR-0055).

A new Platform inherits Fansly's evidence rules: ADR-0069 (what a Grade allows per kind), ADR-0070 (a Fan-facing write lifts through a Live check in two PRs), a Platform row in the Verdict table (`KIND_VERDICTS` in `service/tests/test_platform_kind_verdicts.py`), and its own Lift table, one row per refusal reason, like Fansly's in `fansly/FANSLY_PARITY_STATUS.md`.

## Trap list

Fields whose names lie. Fansly's cost was here, not in the build. Each site's recipes doc carries its own row per trap:

- **Unread source** — which field the creator's unread state really comes from, and whether the creator reading marks it. Most of Fansly's later fixes were read/unread meaning.
- **Purchase visibility** — what the creator side can see of a purchase. Fansly has no creator-side sales ledger; its one money signal is a notification row (`service/fansly_revenue.py`), gross only, refunds invisible.
- **Id width** — ids above 2^53 lose digits in the browser's `JSON.parse`. Fansly snowflakes do; every id leaves the Shim as a string.
- **Time units** — seconds vs milliseconds vs fractional seconds, per field. Fansly mixes millisecond ints with a seconds-with-fraction `createdAt` (`fansly/STATIC_VALUES.md`).
- **Money units** — dollars vs cents vs thousandths, per field. Fansly's `accountMediaPrice` is 1/1000 dollar.

## Copy vs import

- **Copy:** the `fansly/` layout (client, signer, Shim, websocket, capture tooling) and `service/fansly_backend.py` as the Backend module template, plus the Platform markers (`platform_unsupported` / `platform_blocked` / `platform_live_check` in `fansly/fansly_shim.py`; a `returns=` may not be callable or report a success). One whole Shim per Platform; never split into shared parts (ADR-0053).
- **Import:** `service/of_shapes.py` readers, the outbound word guard (`_guard_outbound` in `service/of_client.py`; Fansly's local copy also flattens its HTML and stays local).

## API-only variant

A Platform with an official API and OAuth consent (Fanvue, ADR-0085) has no signer, capture rig or login extension. Its steps:

| Step | Becomes |
|---|---|
| 0–3 Triage, accounts, signer, capture loop | the provider's API docs plus a fake answering them (`fanvue/fake_fanvue*.py`); real-provider proof only on a sandbox Creator after consent |
| 5 Websocket | signed webhook plus a poll pump, one persisted row per message |
| 7 Session capture | consent link: authorize → callback → encrypted grant file (ADR-0086); identity read before anything is written |
| 10 Paid capture | money from the provider's earnings feed only (ADR-0089) |

Steps 4, 6, 8 and 9 are unchanged.

## Decided

| Item | Decision |
|---|---|
| Account-id prefixing | no prefix: a Fanvue Creator's account id is its bare lowercase UUID (ADR-0087) |

## Fanvue

Trap rows (`docs/fanvue-read-surface.md` holds the route table):

- **Id width** — UUIDs never leave the Shim; every other Fanvue id leaves as a numeric Id alias under 2^53 (messages in [1.5e15, 5e15)), mapped back through the Alias map (ADR-0088).
- **Money units** — every amount is an integer of USD cents; the row's `currency` is informational and never converts or skips a row (ADR-0089). Three amounts per sale: `gross` is the Creator's price (the ledger's `amount_cents`), `net` the Creator's cut after Fanvue fees (`net_cents`), `total` what the fan's card paid (gross plus fan tax and fee, kept in `raw_json`).
- **Time units** — every date is an ISO 8601 UTC string (`2026-06-09T08:39:33Z` in the docs samples; the parser also takes fractions and offsets); no epoch ints. The earnings window's `startDate`/`endDate` are ISO UTC too.
- **Purchase visibility** — the earnings feed shows every sale as its own row with `transactionOrderId`, `messageUuid`/`postUuid` and the buyer's UUID. A refund or chargeback is its own negative row naming the sale in `reversedTransactionOrderId`; the original is never rewritten. `earnings/summary` leaves reversals out of every figure, and `top-spenders` counts gross of them (a refunded sale stays in).

Proofs (Phase 04 fills the money, time and purchase-visibility rows). Each money Lack lifts only with its record in `fanvue/fixtures/receipts/` and its row here, date and relay sha filled (`service/tests/test_fanvue_receipts.py` holds the Lack → record table); a kind joins `fanvue_revenue.BANKING_SOURCES` only with its `<kind>.json` receipt fixture:

| Lack | Proof (fixture or W-read record) | Date | Relay sha |
|---|---|---|---|
| PURCHASE_LINKAGE | `ppv_message.json` (chat PPV $3, sandbox Creator; banked 300/255, linked to the Relay's send) | 2026-12-06 | de7317a94f |
| REFERRALS | `referrals_w_read.json` (W read of the sandbox Creator's `source=referral` earnings through the Relay's referrals chart and tile: 0 rows, $0) | 2026-12-06 | eb6e84e3ac |
| TIP_LEDGER | `tip.json` (chat gift €3.00, sandbox Fan → sandbox Creator; banked 324/276 USD, linked to Fanvue's own TIP message, no extra row) | 2026-12-06 | 72310530fe |
| — (Banking kind `ppv_post`, no Lack) | `ppv_post.json` (post unlock $3, sandbox Fan → sandbox Creator, one freshly uploaded image the Fan never had; banked 300/255, linked by `postUuid`, post read stamped 1/1 media owned) | 2026-12-06 | 8aac6a42c0 |

Still held on Fanvue (2026-12-06): RENEWAL_STATE (no auto-renew sitting; rebill join unobserved, recheck from 2027-01-06), LAPSE_DETECTION and RETURN_DETECTION (no clean empty roster or return observed); each lifts with its record and row above.

Mass message stays held (`send_mass_message` Lack plus its live-check grant). Lift precondition: Fanvue resolves `includedLists` list IDs at delivery, not at the POST, so the members the Relay checks and pins under a grant cannot bind who receives it; a fan added to the list in between still gets the message. Lift only once the API takes an explicit recipient set or a list snapshot.

`tip_post` stays out of the Banking set until a post tip is bought from a post the owner made by hand (the Relay cannot create posts); it is the optional proof item, dropped first under the $30 cap (spec story 43.4), and `tip_post.json` needs `tipContext: post`.

## Parked until site #2's capture

Signer, socket envelope, money codes, its Lacks flags, popup layout. Decide each from that site's capture, not from Fansly's.
