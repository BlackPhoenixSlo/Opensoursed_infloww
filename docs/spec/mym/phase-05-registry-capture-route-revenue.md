# Phase 05 — Registry, session capture route, /img, app table, revenue lane

**Objective.** MYM is a registered Platform an agency links from the extension (and, once proven, from a Browserbase login), sees in the Platform switch with its own Capabilities and media, and banks Proof-purchase-reconciled money in its Native currency through a read path that never adds euros to dollars.

## Problem Statement

An agency running MYM Creators today has nowhere to put them: the Platform switch shows MYM as a disabled "Coming soon" row, the Add creator modal has no MYM card, the login extension does not know `creators.mym.fans`, the Relay has no registry entry or Backend module so nothing would dispatch, and `/img` refuses MYM media hosts. Even once linked, MYM money would be wrong twice over: every money reader sums `amount_cents` as if it were all dollars (about 21 `SUM(amount_cents)` sites and the rollups, the app's `$`-only `fmtCents`), so the first EUR row would silently inflate agency totals; and nothing has yet proven which MYM row is a fan's gross purchase, in which currency, against a real receipt.

## Solution

Recipe steps 6-10 for MYM, plus one generic cluster that lands first:

- **Currency-safe read path (generic, any Platform).** Every money reader is classified and made safe: totals across Creators come back one subtotal per currency ("$1,200 · €340"), single-Creator views label that Creator's currency, and a reader not yet made safe explicitly reads USD rows only and says what it left out. Shared with Fanvue and privacy.com.br; MYM only requires it before its first banked row.
- **Registry + Backend.** `mym` joins the Platform registry with every Lack, its Backend module wraps the Phase 3/4 Shim and MYM Live connection, and the image ships the `mym/` runtime files.
- **Linking.** The extension lifts the Cognito cookies from the Creator's dedicated Capture login on `creators.mym.fans`; `POST /admin/session/mym` proves `/creators/me` before writing anything, refuses a cross-Platform id with 409, and writes the MYM session file. Browser login answers 501 until `remote_login_mym` lands, then works with SMS MFA.
- **App.** MYM becomes a real Platform table row and a real Platform switch row; `/img` serves MYM media.
- **Revenue.** The owner's Proof purchases (sandbox fan to sandbox creator, ≤US$30 charged per Platform; working ceiling €25 incl. VAT) put MYM money codes in the Banking set, each row in Native currency, gross incl. VAT, once per receipt across stream, poll and restart.

## User Stories

Tier labels: no story here is `[pre-login]` (plan.md:39 tiers the whole Phase post-login); `[logged-in]` needs the sandbox creator/fan sessions on rig Chromes :9263/:9264 and Phase 3's proven captured session (creator may be unverified); `[certified]` needs the creator's MYM verification. A tier names what the story itself needs; a `[logged-in]` story that rests on a `[certified]` Phase 04 story (the Shim, the id-width, unread-source and money Trap rows, the media hosts; Depends on) waits for it, so registration (B-F) lands after certification in practice, while cluster A, the 501 guard (21) and the login driver (45-48) do not.

### A. Currency-safe read path (generic; shared with other Platforms; lands before MYM banks; plan tiers it post-login (plan.md:39), testable on synthetic rows)

1. `[logged-in]` As the owner, I want every Relay site that sums money (`amount_cents`, `gross_cents`, `net_cents`, `net_or_80_cents`, `fee_cents`, `vat_cents`, `lifetime_spend_cents`) listed in one money-reader table with its class (`per_creator`, `grouped`, `usd_only`), so that no reader stays currency-blind unnoticed.
2. `[logged-in]` As a developer, I want a source scan that fails when a new money sum appears in `service/` outside that table, so that the inventory cannot rot (the registry's `scan()` precedent).
3. `[logged-in]` As an agency manager, I want every total across Creators (revenue by day/kind, per-model totals, employee and shift revenue, invoices, reports) to come back as one subtotal per currency, so that €340 never adds to $1,200.
4. `[logged-in]` As an agency manager, I want a single Creator's money (stats row, fan spend, fan drawer, PPV prices) labelled in that Creator's currency, so that a EUR Creator never shows `$`.
5. `[logged-in]` As an agency manager, I want a reader that is not yet made safe to read USD rows only and report which currencies and how many rows it left out, so that under-reporting is visible and never a guess (ADR-0055).
6. `[logged-in]` As the owner, I want a writer for a native-currency Platform (registry `currency=None`, MYM today) to reject a row whose currency is missing, not ISO, or outside the supported minor-digit table, or whose amount is malformed or not from the price field and unit the recipes doc pins for that code, counting and skipping it, so that no row is given USD or EUR by default (ADR-0083); writers for USD-label Platforms (OnlyFans, Fansly) pass their registry currency, as `fansly_revenue.py:185` does today.
7. `[logged-in]` As the owner, I want a writer to refuse a row whose currency differs from the currency that Creator already banks in, counted and logged once per change, so that per-Creator rollups and lifetime counters stay single-currency without a rollup migration.
8. `[logged-in]` As an agency manager, I want each Creator's currency on the accounts list (`AccountMeta.currency`), recorded when its first row banks and read from the Platform registry for OnlyFans and Fansly, so that the app labels money without a per-request ledger scan; until a Creator's first row banks its currency is `null` and its money renders as a bare amount with no symbol (never `$`).
9. `[logged-in]` As an operator, I want automation thresholds (follow-up, autoreply, spend rules) to keep comparing in the Creator's native minor units, so that no FX source is needed (ADR-0083).
10. `[logged-in]` As an operator, I want both PPV-to-sale link paths (`_link_ppv_message` and `relink_orphan_ppvs`) to link a sale only when its currency equals `money.account_currency(aid)` (`Message` has no currency column; story 7 makes the Creator's currency the message currency) and leave it unlinked otherwise, so that a price coincidence across currencies never credits a chatter.
11. `[logged-in]` As an agency manager, I want `fmtCents`, `fmtPrice`, `fmtCentsBlankZero` and `fmtSpend` to take an ISO code (USD when omitted, a bare amount for `null`) and a `fmtTotals` that renders one figure per currency, so that one formatter rule serves every surface.
12. `[logged-in]` As a developer, I want an app source scan that lists every importer of the money formatters with its class (`per_creator`, `cross_creator`, `usd_only`), so that a new money surface must say how it handles currency.
13. `[logged-in]` As the owner, I want an all-USD database to give the same numbers as today on every reader, so that OnlyFans and Fansly agencies see no change beyond an added `currency` field.

### B. Registry entry, Backend module, image

14. `[logged-in]` As the Relay, I want a `MYM` registry entry (key `mym`, every Lack, login `remote_login_mym`, no login proxy, no free follow, no list page), so that every per-Platform branch asks the registry and never compares `"mym"`.
15. `[logged-in]` As the Relay, I want `mym_backend` to give the Backend module contract (`get_client`, `drop`, `ws`, `revenue_tick`, `check_sendable`, `APIError`, `Shim`) over the Phase 3 client and Phase 4 Shim and MYM Live connection, so that dispatch, eviction, Live connection start and the startup error loop pick MYM up with no new branch.
16. `[logged-in]` As the Relay, I want `get_client` to raise `FileNotFoundError` naming the MYM extension when no session file exists, and the Phase 3 `SessionDeadError` when the session is dead, so that a Creator without a session is "Please login mym", not an error.
17. `[logged-in]` As the Relay, I want `revenue_tick` at registration to bank nothing and report its counts (empty Banking set), so that the revenue lane contract holds before any Proof purchase (ADR-0055).
18. `[logged-in]` As a developer, I want the registry tests' hard-coded `ALL`, `KEYS`, `SESSION_FILES`, `backends()` and `free_follow` asserts, the `scan()` probes and `ALLOWED` (`mym_backend.py`, `mym_revenue.py`, `remote_login_mym.py`) to name MYM, so that step 6's check passes.
19. `[logged-in]` As a developer, I want MYM's row in the Verdict table (`KIND_VERDICTS`) and its own Lift table (`## Lift table` in MYM's parity doc beside the `mym/` package, read by the Lift table test per Platform), so that every MYM refusal reason has a row and an owner.
20. `[logged-in]` As the owner, I want the `Dockerfile` runtime `COPY` to name each `mym/` runtime file the Phases 3-4 created, never the whole folder, so that capture tooling and captures never ship in the image.

### C. Browser login guard

21. `[logged-in]` As an agency user, I want `POST /admin/login/remote/start` for a Platform whose login driver module is not installed to answer 501 "browser login is not available for <label> yet, link with the extension", before any Browserbase session starts, so that MYM fails clearly until `remote_login_mym` exists.
22. `[logged-in]` As an agency user, I want the Add creator modal to offer MYM the extension method only while browser login answers 501, so that no one is sent to a dead button.

### D. Session capture route, extension, app card

23. `[logged-in]` As an agency user, I want the login extension to read the token store ticket 08 measured (Amplify cookies `CognitoIdentityServiceProvider.<clientId>.<user>.{accessToken,idToken,refreshToken,clockDrift,userData}` + `LastAuthUser` on `.creators.mym.fans`, JS-readable, `deviceKey` when present; no `mym_access_token` cookie, no Cognito localStorage keys), every `creators.mym.fans` cookie with its attributes through `chrome.cookies` (HttpOnly included, as the fan side's `fans_*` cookies are), the tab's user agent and accept-language from a signed-in MYM creator tab, so that one click copies a MYM session.
24. `[logged-in]` As an agency user, I want the MYM interceptor to pick the creator id from the creator app's own `GET api.mym.fans/creators/me` response, so that the blob names its account without an extra request.
25. `[logged-in]` As the owner, I want the extension never to clear MYM storage, switch MYM accounts or trigger a MYM sign-out, so that it never revokes the refresh token the Relay holds (ADR-0082).
26. `[logged-in]` As an agency user, I want the MYM card in Add creator and on relink to say the session must come from a dedicated MYM sign-in in its own browser profile that is never signed out, so that the Capture login rule is in front of whoever links.
27. `[logged-in]` As the Relay, I want `POST /admin/session/mym` to follow Fansly's order (validate id, collision check, prove identity on an unpooled pathless client via `GET /creators/me`, collision check again, then write), so that nothing is written for an unproven or colliding session.
28. `[logged-in]` As an agency user, I want an unproven session (401, wrong creator, malformed tokens, a fan-side `fans_*`/`x-platform: fans` session) to answer 400 with the tokens scrubbed from the message and nothing on disk, so that a bad paste is safe.
29. `[logged-in]` As an agency user, I want an id already held by another Platform's Creator to answer 409, so that a MYM id never overwrites an OnlyFans or Fansly Creator.
30. `[logged-in]` As the Relay, I want a proven session written as the MYM session file (schema v1, atomic 0600, `generation` one above any previous file, `captured_at`), the meta upserted with platform `mym` and the creator's name, then `post_bootstrap_hooks` run, so that the pool is evicted and the Live connection restarts on the new tokens.
31. `[logged-in]` As an agency user, I want a relink of the same Creator to replace its session (generation bumped so an in-flight refresh of the old one cannot overwrite it), and a relink that proves a different creator, or any 400/409, to leave the previous session file and meta byte-identical, so that relink never mixes two creators.
32. `[logged-in]` As the owner, I want the MYM route behind the same `credential_write` dependency, cell reservation path and audit credential scrub as Fansly's, MYM staying out of `ADMITTED_PLATFORMS` (`creator_reservations.py:26`, so cell mode answers 409 `platform_not_admitted`), so that MYM tokens never reach logs or audit rows.

### E. `/img`

33. `[logged-in]` As an agency user, I want `/img` to serve MYM media and avatars from the exact MYM media hosts the Phase 4 recipes doc lists (`media.prod-v2.mym.fans` at least), so that avatars and chat media render.
34. `[logged-in]` As the owner, I want `/img` to refuse every other host (including the API hosts `styx.`/`api.mym.fans`) and to send no `Authorization` to the media host, so that `/img` is no SSRF hole and the bearer never leaves for a CDN.

### F. App Platform table and Platform switch

35. `[logged-in]` As an agency user, I want a `mym` Platform table row (label, every Capability it lacks per the Drift test, extension login default, its own linker and session form, session prompt, no login proxy, logo), so that `can`/`useCan` and the Drift test know MYM.
36. `[logged-in]` As an agency user, I want the Platform switch to list mym as a real, pickable row with its unread count and drop it from "Coming soon" (Fanvue stays), so that MYM Creators get their own view.
37. `[logged-in]` As an agency user, I want MYM Creators to carry the Platform badge on Creator tabs, pickers and the composer, and Messages Pro to list them with every Platform's Creators while a send never mixes Platforms, so that MYM behaves like Fansly in shared surfaces (ADR-0057).

### G. Proof purchases and revenue lane

38. `[certified]` As the owner, I want to make the Proof purchases from the sandbox fan to the sandbox creator (one chat PPV at minimum price, one chat tip, one paid sub if the creator can sell one, optional post unlock), the card total ≤US$30 for the Platform (binding, plan.md:10) with a working ceiling of €25 incl. VAT, card only through `request_secret` and only at this step, each recorded creator side before and after, so that each money code has a receipt.
39. `[certified]` As the owner, I want each Proof purchase reconciled to its receipt (kind, gross amount incl. VAT, Native currency, buyer, time) before its code joins MYM's Banking set, so that only proven codes bank (ADR-0055).
40. `[certified]` As the Relay, I want `mym_revenue.run_one_tick` to read the creator-side money source the recipes doc proves, write one `Transaction` per receipt with `provider_transaction_id`, Native currency through story 6-7's guard, `amount_cents` = fan gross incl. VAT, and `net`/`fee`/`vat` NULL unless proven, so that MYM revenue is exact or absent.
41. `[certified]` As the owner, I want one row per receipt across the Live connection, the poll and a Relay restart, so that no purchase is double-counted.
42. `[certified]` As the owner, I want free actions and unbanked codes to bank nothing and be counted (logged on change), so that a follow or free message never reads as revenue.
43. `[certified]` As the owner, I want the first Banking-set code to merge only after cluster A has merged, proven by an end-to-end test (OnlyFans USD rows + a MYM EUR tick through the cross-Creator readers give two subtotals), so that the merge order is a test, not a memory.
44. `[certified]` As the owner, I want a MYM money Lack to lift only on its own observation, its Lift table row updated in the same PR: `TIP_LEDGER` on the tip receipt, `PURCHASE_LINKAGE` only on evidence tying a receipt to its outbound PPV, renewal/lapse/return never in this Phase (a first sub receipt shows none of them), so that lifting one never opens another.

### H. `remote_login_mym`

45. `[logged-in]` As an agency user, I want `remote_login_mym` (LoginDriver on `creators.mym.fans`) to fill email (`input#username`) and password, submit, and read MYM's refusal text ("This account does not exist or the password is incorrect."), so that a wrong password ends the login with MYM's reason.
46. `[logged-in]` As an agency user, I want MYM's SMS MFA (`form-login-mfa`, `name="code"`, no submit button) to go through the existing OTP reducer with a driver-supplied code entry (type or paste, then Enter), so that one owner-supplied code is submitted once.
47. `[logged-in]` As an agency user, I want MYM's lockout texts ("too many times… 10 minutes", "Too many invalid attempts") to end the login even while the code field is on screen, so that we never keep typing into a locked account.
48. `[logged-in]` As the owner, I want OnlyFans and Fansly logins unchanged by that lockout check (it is a driver opt-in), proven by their existing regression tests, so that the shared poll fix costs them nothing.
49. `[logged-in]` As the Relay, I want `logged_in()` to signal ready only (Amplify accessToken cookie present, off the login path) and `capture()` to prove identity with `GET /creators/me` from Relay egress and return that id as uid, so that expected-id checks, relink and the session file all use the creator id, never Cognito's user name.
50. `[logged-in]` As the Relay, I want a captured login saved through the same `mym_backend.prove`/`save` as the route, so that both link paths write one shape.
51. `[logged-in]` As the owner, I want MYM Browserbase logins unproxied (`bind_login_proxy=False`), no CAPTCHA solving (house `solveCaptchas: False` + `detect_challenge` + live view), and our dev/proof runs driving the driver on one held Browserbase session per account outside the per-job worker (which creates and releases one per job, `remote_login.py:349-380`) with codes only via `request_secret`, so that the owner's rules hold.
52. `[logged-in]` As an agency user, I want the Browser method offered for MYM once the driver is installed, the MYM card saying that Google/Facebook/Apple sign-in creators link with the extension (the Relay cannot tell a creator's sign-in method), so that each creator has a working path.

### I. AE egress refresh

53. `[logged-in]` As the owner, I want one `InitiateAuth REFRESH_TOKEN_AUTH` made from AE's egress with the Sandbox session when MYM is registered on AE, recording success, whether a new refresh token comes back, and the refreshed token's answer on `api /creators/me` and one `styx` GET (names and status codes only), so that ADR-0082's Relay-IP refresh is proven where the Relay that holds MYM sessions runs; the laptop's egress is measured (ticket 08 item 3), AE's is not. A rejected or rotating answer stops the AE rollout and reopens ADR-0082 (browser-owned refresh). needs-human for its timing only: it runs at the owner's AE go (plan: live registration waits for AE).

## Implementation Decisions

- **Owns.**
  - Generic: a new Relay `money` module (currency check, per-Creator currency guard and record, grouping helpers); every money reader the inventory classifies `grouped` or `usd_only`; the Platform registry's per-Platform label currency; `accounts` meta `currency`; app `format` (code-aware formatters, `fmtTotals`), `AccountMeta.currency` in the app's relay types, the cross-Creator total surfaces.
  - MYM: `platforms` (the `MYM` entry), `mym_backend` (new), `mym_revenue` (new, revenue lane and Banking set), `remote_login_mym` (new), `remote_login` (two optional driver hooks), `remote_login_api` (501 guard), `accounts_admin_api` (`POST /admin/session/mym`), `img_api` (MYM hosts), `Dockerfile` runtime `COPY`, the login extension (manifest, background, popup, new MYM interceptor + bridge), app `platform` (`PLATFORMS` row), `nav` (`PLATFORM_NAV.mym = []`, forced by `Record<Platform, NavNode[]>`, `app/lib/nav.ts:284`; Phase 02 replaces it with `MYM_NAV`), `PlatformSwitcher`, `AddCreatorModal` linkers + a MYM session card, MYM's parity doc with its Lift table, the registry/verdict/lift tests' MYM rows.
- **Interfaces.**
  - `money`: `SUPPORTED = {"USD": 2, "EUR": 2, "GBP": 2, "CAD": 2, "AUD": 2}`; `check(code) -> str | None` (normalised ISO code or None = skip); `admit(account_id, code) -> bool` (False on a second currency; read-only) and `record(account_id, code)` (writes meta `currency`, called only after the first row's commit, so a rolled-back insert pins nothing); `account_currency(account_id) -> str | None` (meta, else the Platform's label currency); `group(rows, key="currency") -> dict[str, int]`.
  - `Platform` gains `currency: str | None = "USD"`; `MYM.currency = None` (native per row, learned at first bank).
  - Readers classified `grouped` return a `currency` on every row and split rows by it; totals become `{code: cents}` maps under a new key beside the old scalar, which stays only while every row is USD (all-USD responses keep their values).
  - `mym_backend`: the seven contract names plus `SESSION_FILENAME = "mym_session.json"`, `session_blob(...)`, `prove(session) -> (me, session)`, `save(session, me, *, nickname, make_active) -> Path`, `SessionRefused`; it adds no transport of its own.
  - `remote_login.LoginDriver` gains two optional members, read with `getattr`: `locked_out(page) -> str | None` (checked before the OTP branch of `_poll`) and `enter_otp(page, code) -> bool` (used by `_enter_otp` instead of fill + submit button). OnlyFans and Fansly define neither.
  - `remote_login_api.remote_login_start`: after the Platform key check, `importlib.util.find_spec(p.login) is None` → 501.
  - App: `fmtCents(c, currency = "USD")`, same for `fmtPrice`, `fmtCentsBlankZero`, `fmtSpend`; `fmtTotals(t: Record<string, number>)`; formatting via `Intl.NumberFormat("en-US", {style: "currency", currency})` with today's digit rules, so USD output is byte-identical.
- **Schema.** No migration. `Transaction.currency` already exists (`service/db/models.py:494`); the per-Creator currency is a `currency` field in the account's `meta.json`, beside `platform`. The MYM session file is Phase 3's schema v1; this Phase writes it, adding nothing.
  ```
  meta.json  + "currency": "EUR"   # set once by money.record after the first banked row commits
  ```
- **Contracts.**
  - `POST /admin/session/mym` (`credential_write`):
    ```
    { accountId: str, cognito: { client_id, username, access_token, id_token, refresh_token,
        device_key?, device_group_key?, clock_drift? },
      cookies: [{ name, value, domain, path, secure, httpOnly, sameSite, expires? }],
      user_agent: str, accept_language?: str, nickname?: str, make_active = true }
    200 { ok: true, account_id, platform: "mym", name }   400 unproven / bad id   409 Platform collision
    ```
    `access_exp` is derived by the Relay from the JWT (Phase 3), never trusted from the body.
  - Extension → clipboard/app: the same JSON as the route body; the extension popup gets a MYM section like Fansly's (status line, copy, add account), hosts `https://creators.mym.fans/*` (cookies + content scripts) and `https://api.mym.fans/*` (interceptor observation only).
  - `/admin/accounts` rows gain `currency: string | null`.
  - `/img`: allowlist by exact host for MYM (not a `.mym.fans` suffix); the MYM fetch goes through a bare session without `Authorization` from the Relay's egress (MYM is unproxied), redirects not followed off that exact host list.
- Registration order inside one PR: registry entry, Backend module, Platform table row, switcher change, Verdict and Lift rows and Dockerfile `COPY` land together, because the Drift test and registry asserts fail on any one alone.
- `revenue_tick` at registration calls `mym_revenue.run_one_tick` with an empty Banking set; the Banking set grows one proven code per PR.
- Revenue source: the per-sale creator-side money endpoint the Phase 4 recipes doc's "Purchase visibility" row names as candidate, proven by story 39's reconciliation (stable per-sale id, buyer, row currency, VAT-incl. gross); a cumulative counter or unlock event alone keeps banking closed; the lane is a poll under `transaction_ingest._tick_locks[aid]` (callers hold it); a money frame on the SSE stream, if capture shows one, only triggers an early tick, never writes a row itself.
- MYM Live connection events never reach `event_transcoder._record_inbound_payment` (it writes `currency="USD"`, `event_transcoder.py:534`); MYM money enters only through `mym_revenue`.
- Account-id collisions across Platforms stay a 409 (no prefixing; parked until capture by the recipe).
- Every Fan-facing MYM write stays behind ADR-0069/0070; this Phase lifts no write.

## Testing Decisions

The highest seam is the Relay's public surface (routes and public reader functions) over the `_harness` temp DB and a temp accounts dir, never `service/chatterly.db`; six seams in all, because the Phase spans Relay, extension-fed routes, login driver, revenue and app:

1. **Money readers** (`[logged-in]` tier per plan, synthetic rows): one new `test_currency_read_path` seeds an OnlyFans Creator with USD rows and a synthetic Creator with EUR rows (meta `currency: EUR`), calls each `grouped` reader's public function (`stats.revenue`, per-model stats, employee stats, clock/shift revenue, invoices, reports) and asserts per-currency subtotals; `usd_only` readers assert the EUR rows are excluded and disclosed; an all-USD seed asserts today's values; `money.check`/`admit`/`record` tables (a rolled-back first insert leaves meta `currency` unset); both PPV link paths given equal-price USD and EUR candidates link none across currencies; `/admin/accounts` carries `currency` (`null` before first bank); the money-sum source scan. Prior art: `service/tests/test_stats_revenue.py`, `scan()` in `service/tests/test_platform_registry.py`.
2. **Registry contract** (`[logged-in]`): existing `test_platform_registry`, `test_platform_dispatch`, `test_platform_table_drift`, `test_platform_capability`, `test_platform_kind_verdicts`, `test_platform_lift_table` extended to name MYM, with the harnesses themselves extended: the Verdict driver gets a MYM client stand-in instead of the OnlyFans one it gives every non-Fansly Platform (`test_platform_kind_verdicts.py:297-314`), and the Lift test reads each Platform's own parity doc instead of Fansly's alone (`test_platform_lift_table.py:15-19`); `remote_login_start` 501 case in the dispatch tests asserting zero Browserbase session creates and no job. Prior art: those files.
3. **Session capture route** (`[logged-in]`): `test_session_ingest_identity` gains MYM cases with the Shim's request layer patched to scrubbed `/creators/me` fixtures: 400 on 401/wrong id with nothing on disk, 409 on a Fansly-held id, a fan-side session 400, 200 writes 0600 file with bumped generation and meta, the pooled client evicted and the Live connection restarted on the new tokens, relink of another creator and every 400/409 leave the old file and meta byte-identical, a refresh holding the old generation started before a relink cannot overwrite the relinked file, one blob produced by the extension's MYM interceptor fixture parsed by the route (wide creator id kept exact); `test_cell_creator_reservations` and `test_audit_credential_scrub` gain the MYM route. Prior art: those files.
4. **`/img`** (`[logged-in]`): MYM host allowed on a cold cache, `styx.`/`api.mym.fans` and an unlisted host refused 400, a redirect off the MYM host list not followed, no `Authorization` on the upstream request. Prior art: `service/tests/test_img_fetch_cap.py`.
5. **Login driver** (`[logged-in]`): new `test_remote_login_mym` on a fake page built from the recorded MFA/lockout DOM; `test_remote_login_decide`, `test_remote_login_fansly`, `test_remote_login_browserbase` stay green unchanged plus one case each pinning that a page with an OTP field and no driver `locked_out` still goes to OTP; a Browser relink refuses a proved id that differs from the expected one and saves through `mym_backend.save`. Prior art: `service/tests/test_remote_login_fansly.py`.
6. **Revenue lane** (`[logged-in]` registration case, `[certified]` rest): new `test_mym_revenue`: at registration an empty Banking set banks nothing and reports counts; on scrubbed recorded receipts one row, one announcement and one lifetime-spend update per receipt across stream trigger + poll + restart, a MYM Live money frame writes no row through `event_transcoder`, a malformed amount skipped, unbanked codes counted, missing currency skipped, a second currency refused, and the end-to-end cross-Creator grouping of story 43. Prior art: `service/tests/test_fansly_revenue.py`.
- **App** (`[logged-in]`; formatters and scan on synthetic data): vitest tables for the formatters (USD byte-identical, EUR/GBP/CAD/AUD symbols, `fmtTotals`), the formatter-importer scan, `platform.test.ts`, `PlatformSwitcher.test.tsx`, `AddCreatorModal.test.tsx` (MYM link and relink cards wired, extension only while 501) and a MYM card test beside `fanslyLogin.test.tsx`; the switch shows a nonzero MYM unread count; a composer send with MYM and Fansly Creators picked is refused (ADR-0057); `fmtTotals` on a mixed USD/EUR total renders two figures. Prior art: those files.
- **Real path** (`[logged-in]`, house rule): verify-app on a throwaway local stack: link and relink a MYM Creator through the real modal, Platform switch screenshots desktop + phone, the meta row and `/admin/accounts` response as the side-effect check; a MYM avatar through `/img` returns 200.

## Acceptance

```sh
set -e
cd "$(git rev-parse --show-toplevel)"
PY=$PWD/venv/bin/python

# [logged-in] generic currency-safe read path (plan tier; synthetic rows)
nice -n 10 $PY service/tests/test_currency_read_path.py  # [logged-in]
nice -n 10 $PY service/tests/test_stats_revenue.py  # [logged-in]
(cd app && nice -n 10 pnpm exec vitest run lib/format.test.ts)  # [logged-in]
grep -q 'currency' service/money.py  # [logged-in]
grep -q 'fmtTotals' app/lib/format.ts  # [logged-in]

# [logged-in] registry, Backend, image list, guard, route, /img, app table, login driver
nice -n 10 $PY service/tests/test_mym_revenue.py  # [logged-in] registration case; certified cases skip until recorded receipts exist
nice -n 10 $PY service/tests/test_platform_registry.py  # [logged-in]
nice -n 10 $PY service/tests/test_platform_dispatch.py  # [logged-in]
nice -n 10 $PY service/tests/test_platform_table_drift.py  # [logged-in]
nice -n 10 $PY service/tests/test_platform_capability.py  # [logged-in]
nice -n 10 $PY service/tests/test_platform_kind_verdicts.py  # [logged-in]
nice -n 10 $PY service/tests/test_platform_lift_table.py  # [logged-in]
nice -n 10 $PY service/tests/test_session_ingest_identity.py  # [logged-in]
nice -n 10 $PY service/tests/test_cell_creator_reservations.py  # [logged-in]
nice -n 10 $PY service/tests/test_audit_credential_scrub.py  # [logged-in]
nice -n 10 $PY service/tests/test_img_fetch_cap.py  # [logged-in]
for t in remote_login_mym remote_login_fansly remote_login_decide remote_login_browserbase; do nice -n 10 $PY service/tests/test_$t.py; done  # [logged-in]
(cd service && $PY -c 'import platforms, mym_backend; assert platforms.get("mym") is platforms.MYM and platforms.MYM.backend is mym_backend and not platforms.MYM.bind_login_proxy')  # [logged-in]
grep -q 'https://creators.mym.fans/\*' loginExtensionMulti/manifest.json  # [logged-in]
grep -q '^COPY mym/' Dockerfile || exit 1  # [logged-in]
if grep -qE '^COPY mym/ ' Dockerfile; then exit 1; fi  # [logged-in] never the whole folder
grep -q 'key: "mym"' app/lib/platform.ts  # [logged-in]
if grep -q 'name: "mym"' app/components/shell/PlatformSwitcher.tsx; then exit 1; fi  # [logged-in] Coming soon row gone
(cd app && nice -n 10 pnpm exec vitest run lib/platform.test.ts components/shell/PlatformSwitcher.test.tsx components/setup/AddCreatorModal.test.tsx)  # [logged-in]
# manual: [logged-in] nice -n 10 docker build -t oi-relay-mym-check . && docker run --rm oi-relay-mym-check python -c 'import service.mym_backend as m; m.Shim'  (runtime import path per CMD service.server, Dockerfile:105; parked if it needs an image pull)
# manual: [logged-in] verify-app local stack: link + relink a sandbox MYM Creator through the real modal, junk token -> 400 and no new dir, Fansly-held id -> 409; Platform switch screenshots desktop + phone; meta row + /admin/accounts response
# manual: [logged-in] MYM avatar via /img -> 200; unlisted host -> 400
# manual: [logged-in] Browserbase MYM login on the sandbox creator: SMS code via request_secret, uid == /creators/me id
# manual: [logged-in] story 53, at the owner's AE go only: one REFRESH_TOKEN_AUTH from AE egress, no new RefreshToken, refreshed token 200 on api /creators/me and one styx GET (status codes only)

# [certified] Proof purchases + revenue lane
nice -n 10 $PY service/tests/test_mym_revenue.py  # [certified]
# manual: [certified] owner makes the Proof purchases (card via request_secret, card total <= US$30, working ceiling EUR 25 incl. VAT), each reconciled to its receipt: kind, amount, currency, buyer; one row across stream + poll + restart

# all tiers
nice -n 10 scripts/run-tests.sh  # [logged-in][certified]
```

## Depends on

- **Phase 3** — the `mym/` client (header builder), session schema v1 loader and atomic save with `generation`, Cognito refresh, JWT exp parsing and the `SessionDeadError` seam (pre-login); the creator token store and `/creators/me` on captured tokens are measured (ticket 08, done). Phase 3's deferred **Typed session death** ticket (stories 24b, 25-28, Phase 04 17b) lands before or with the registration PR (stories 14-20), because story 16 raises `SessionDeadError` into `account_health` and the ws pump.
- **Phase 4** — the MYM Shim with Platform markers and a Capability test passing in isolation (the registered check runs here), its `me()` (story 49), the MYM Live connection (`ws()`), the id-width migration if any (story 50), and the recipes doc's Trap rows: id width (before 24, 27, 30), unread source (before 36), money units and currency switch (before 38-44), purchase visibility as a candidate source that story 39 proves (not a precondition of 38), and media/avatar hosts (before 33-34). All but `me()` are `[certified]` in Phase 4. D-mcp does not hold this Phase: MCP is certified-only and its host is unknown (ticket 08 item 6), the web Shim route stands (ADR-0081), and the Backend seam allows a later swap.
- **Phase 1** — rig Chromes :9263/:9264 signed in and ticket 08's first sitting (done 2026-11-30).
- **Cluster A of this Phase** before story 39's first Banking-set code (merge order, story 43).
- **MYM certification** of the creator (owner uploads ID / Passport; MYM review up to 48 h) before every `[certified]` story.
- **Owner** reads MYM's terms before any non-sandbox Creator links (ADR-0081); this Phase links sandbox Creators only. The owner's AE go before story 53.
- Phase 2 depends on this Phase, not the other way: its app wiring and Mock stack checks need this Phase's `mym` row in `app/lib/platform.ts`, the registry entry and the `/img` allowlist (Phase 02 Depends on). This Phase depends on nothing in Phase 2. The MYM Relay + API thread lands the row first and hands off to the MYM Manager thread, which then replaces `PLATFORM_NAV.mym = []` with `MYM_NAV` and so links the switcher's mym row to `/mym-manager/*`.

## Out of Scope

- FX or any converted single total: ADR-0083 (no rate source, unwinding a banked conversion is impossible).
- A currency dimension in `tx_hourly`/`tx_daily` and a migration: not needed while each Creator banks one currency (story 7); its own ticket only if the currency-switch Trap row overturns that.
- Per-currency automation thresholds: ADR-0083 assumption; owner call if wanted.
- Account-id prefixing across Platforms: parked by the recipe until capture; 409 refuses collisions meanwhile.
- The MYM Manager route, its flag and `MYM_NAV`: Phase 2.
- MCP consent route, OAuth login and the Agency API client: ticket 07 / ADR-0081.
- Webhook registration: owner, waits for AE.
- MYM in the remote login queue (OnlyFans only today): YAGNI until a MYM agency needs bulk login.
- `/img` re-sign on 403 (`cdn_resign` is OnlyFans's): MYM signed URL lifetime unknown; add only if capture shows expiry breaks tiles.
- Lifting any Fan-facing write, MYM price inputs from `/v2/pushes/prices`: ADR-0070 two-PR lifts, the Shim's tickets.
- Extension multi-account switching for MYM: would need clearing MYM storage next to the refresh token; one Capture login per profile (ADR-0082).
- A fan-side MYM session file: ADR-0082, creator only.
- Deploys, AE, public sync: owner rule.

## Further Notes

- Placement of the read path: generic and testable on synthetic rows, but tiered post-login like the rest of this Phase (plan.md:39), so the pre-login execution pass does not build it; it folds with the privacy.com.br thread's proposed ADR-0080 (same rule: Native currency, no FX, per-currency subtotals) per ADR-0083's merge note, so whichever spec lands second adopts the first's `money` module. Cluster A stays here, `[logged-in]` (coordinator 2026-11-30).
ASSUMPTION: if the privacy.com.br thread's `money` module lands on main first, cluster A adopts it (its currency check, guard and grouping helpers) and builds only what MYM still lacks, rather than a second module (rung 5, one module; ADR-0083 merge note). Overturned if that module's rules differ from ADR-0083 (an FX default or a single total), then the conflict goes to the owner before cluster A merges.
- Per-Creator single currency is a guard, not proof: it never infers a currency, it refuses a second one.
ASSUMPTION: each Creator banks in one currency (rung 5: avoids a rollup migration; rung 4: a refusal is undoable, a mixed rollup is not). Overturned by the Phase 4 currency-switch Trap row showing a creator legitimately banks in two currencies; then currency joins the rollup keys in its own migration ticket under the single-alembic-head gate.
ASSUMPTION: the Creator's currency lives in `meta.json` and OnlyFans/Fansly label USD through the registry's `currency` field (rung 3: meta already holds `platform` and `name`; registry over key compares). Overturned if `/admin/accounts` needs it from the ledger instead.
ASSUMPTION: supported codes are USD, EUR, GBP, CAD, AUD, all two minor digits (rung 1: MYM bundle symbol table, `.scratch/mym-relay/issues/06`); any other code is skipped and counted. Overturned by a receipt in another currency; then it joins the table with its digit count.
ASSUMPTION: a Creator with `currency: null` renders money as a bare amount, no symbol (rung 4: a missing label is visible, a wrong `$` is not). Overturned if the row's own currency is on hand at render; then that labels it.
ASSUMPTION: the per-Creator currency is written after the first row commits, never inside `admit` (rung 4: no pin without a banked row). Overturned if a race between two first rows in different currencies is measured; then `record` re-checks under `_tick_locks[aid]`.
ASSUMPTION: `fmtTotals` orders subtotals by amount descending, code as tie-break (rung 6). Overturned by owner preference.
ASSUMPTION: an all-USD response keeps its old scalar totals beside the new per-currency map (rung 4, additive). Overturned if no caller reads the scalar, then it goes.
ASSUMPTION: the app label is `mym`, as the existing Coming soon row and Infloww's switcher show it (rung 3); the registry label is `MYM` (glossary). Overturned if the owner wants `MYM` in the app.
ASSUMPTION: the creator app calls `GET api.mym.fans/creators/me` on load, so the interceptor gets the id for free (rung 3: Fansly's blob carries `accountId` from the page). Overturned by capture showing no such call; then the extension makes that one GET from the tab.
ASSUMPTION: MYM media is served by exact hosts without bearer and is not IP-bound (rung 5; MYM is unproxied, so the Relay's egress is the session's anyway). Overturned by a capture where the media GET needs `Authorization` or fails off-browser.
ASSUMPTION: the lockout check and MFA code entry are optional driver hooks rather than a reorder of `_poll` (rung 4: OnlyFans/Fansly paths untouched; reordering could turn a wrong-code retry into a failed login). Overturned if their regression tests show the hooks change behaviour.
ASSUMPTION: the 501 guard keys on whether the driver module is installed, for any Platform (rung 5: one generic check, no MYM branch). Overturned if a Platform needs browser login off for another reason; then it becomes a registry field.
ASSUMPTION: the binding cap is ≤US$30 per Platform as charged (plan.md:10); the €25 incl. VAT working ceiling keeps it under $30 up to EUR/USD 1.20 (rung 4: €27 would pass $30 above 1.11). Overturned by the owner stating a different reading.
ASSUMPTION: the revenue lane is a poll and an SSE money frame only triggers an early tick (rung 3: Fansly's poll is its only money writer; rung 5). Overturned by capture showing the poll source cannot see a purchase the stream carries.
ASSUMPTION: at registration MYM has `free_follow=False` and `list_page=None` (rung 3: every Lack at start, Fansly precedent; issue 03 D3 shows no creator fan-list endpoints). Overturned by capture showing free follow or a list endpoint.
ASSUMPTION: a paid sub is part of the Proof purchases only if the certified creator can sell one under the cap (rung 5). Overturned by the owner adding it regardless.

## Review

Reviewer: codex exec (high), 2026-11-30. Two calls in a sparse workspace without `docs/spec/`; caveat: the workspace's git objects still held the spec commit, and call 1's log shows it excluded `docs/spec` from its greps and read no Phase 05 text.

Blind call:
- **reject** split the Phase at first relink and first ledger write: the tiers already split it, and registration must land as one PR because the Drift test and registry asserts fail on any part alone.
- **partial** capture the creator credential the browser actually uses: story 23 and Depends on (Phase 3) now take the store the first creator capture proves; see the needs-human line below.
- **reject** keep one Backend module whichever transport wins: already ADR-0081/0082 (Backend module is the only seam; refresh fallback reopens issues 04/05); no change.
- **accept** money source from capture, cumulative counter keeps banking closed: Revenue source decision rewritten.
- **accept** relink as a guarded commit: story 31 (400/409 leave old file and meta byte-identical), seam 3 (refresh-vs-relink interleave, eviction + Live restart asserted); story 32 keeps MYM out of `ADMITTED_PLATFORMS` (`creator_reservations.py:26`).
- **reject** a registry row does not wire login or the app: already stories 21-22, 36 (501 guard before Browserbase, link/relink cards, Coming soon row dropped); the harness half is accepted under the draft call.
- **accept** `/img` needs a fetch contract: redirects not followed off the MYM host list, cold-cache case in seam 4 (`img_api.py:384` checks only the first host).
- **accept** losses downstream: both PPV link paths (story 10), and MYM Live events kept out of `event_transcoder._record_inbound_payment`, which writes USD (`event_transcoder.py:534`).
- **accept** fake at MYM HTTP/SSE, fan session as negative case: story 28 and seam 3 refuse a `fans_*`/`x-platform: fans` session.
- **accept** one announcement and one spend update per receipt, equal-price PPV across currencies: seams 1 and 6.
- **partial** falsifiers (refresh off egress, rotation, browser-bound media, receipt without stable id): already ADR-0082 and Further Notes ASSUMPTIONs; the receipt-field falsifier is now in the Revenue source decision.
- **reject** `tx_daily` sums EUR and USD into one bucket (measured `[(2000, 2)]`): that is the case story 7's single-currency guard exists for; the measurement confirms the guard, no new decision.

Draft call:
- **accept** purchase cap: binding is ≤US$30 per Platform (`plan.md:10`); €27 came from this run's own map, not the owner, and passes $30 above EUR/USD 1.11; Solution, story 38, Acceptance and the ASSUMPTION now say ≤US$30 with a €25 working ceiling.
- **accept** cluster A tier: `plan.md:39` lists the read path under Phase 5 Post-login; cluster A is relabelled `[logged-in]`, still tested on synthetic rows.
- **resolved (was needs-human)** creator auth contract. Position A (plan D-session, `plan.md:18`, ADR-0082): Amplify `CognitoIdentityServiceProvider.*` JS-readable cookies on `creators.mym.fans`, Relay refreshes via Cognito. Position B (measured bundle, `docs/mym-mirror-routes.md:25`; coordinator fact that the fan side uses HttpOnly `fans_access_token`/`fans_refresh_token` + `x-platform: fans`): the creator app reads a `mym_access_token` cookie first and Amplify localStorage only as fallback, so the token may be HttpOnly and non-Cognito, which changes the route body, the extension read, `logged_in()` and the refresh design. Settled by: the first logged-in creator capture on rig Chrome :9263 listing every `creators.mym.fans` cookie with its HttpOnly flag, the localStorage keys, and which token the Bearer on `GET api.mym.fans/creators/me` carries. The spec now carries both stores and gates stories 14-37, 45-52 on Phase 3's capture.
  - **Resolved 2026-11-30 (coordinator, measured on creator rig :9263, ticket 08):** creator cookies on `.creators.mym.fans` are Amplify `CognitoIdentityServiceProvider.<clientId>.<user>.{accessToken,idToken,refreshToken,clockDrift,userData}` + `LastAuthUser`, all JS-readable; the only HttpOnly cookie is `PHPSESSID`; no `mym_access_token` cookie; no Cognito keys in localStorage. The creator React app sends `Authorization: Bearer <accessToken>` (no cookies, no `x-platform`) on styx `/v1/chats`, `/v1/chats/status_counts`, `/v1/chats/messages/unread`, `/v1/seen-items`, `/v1/messaging/events`. From Python: `/creators/me` Bearer accessToken 200, idToken 401, none 401; styx `/v1/messaging/events` Bearer 200 `text/event-stream`, none 403; one `REFRESH_TOKEN_AUTH` 200 with no new RefreshToken, refreshed token 200 on `/creators/me`. Cognito cookies + Bearer → spec stands; ADR-0082 holds. The fan app (cookies + `x-platform: fans`) is a separate credential used only for sandbox fan actions, never by the Relay.
- **accept** story 6 too broad, malformed amounts: scoped to native-currency Platforms (USD-label writers pass their registry currency, `fansly_revenue.py:185`) and the pinned price field/unit per code.
- **accept** null currency and admit-before-commit: `null` renders a bare amount (story 8/11), `record` writes meta only after the first row commits; ASSUMPTIONs added.
- **accept** story 46 resend and story 52 social-login detection were outside D-login: resend dropped, story 52 is card text; story 51 proof runs hold one session outside the per-job worker (`remote_login.py:349-380`).
- **accept** story 44 overstates: each Lack lifts on its own observation; renewal/lapse/return stay Lacks this Phase.
- **accept** Phase 4 id width and unread source missing from Depends on: added with story numbers; Capability test passes in isolation in Phase 4, registered here.
- **accept** purchase visibility circular, MCP can reopen the route, ADR-0081 terms review: candidate source from Phase 4, proven by story 39; D-mcp result and owner terms read added to Depends on.
- **accept** negative shell checks pass under `set -e` (`!` and non-final `&&` are exempt): replaced with `|| exit 1` / `if ...; then exit 1; fi`; Docker smoke imports `service.mym_backend` per `Dockerfile:105`.
- **partial** money tests pass with corrupt attribution: PPV linker, `/admin/accounts` currency and a mixed `fmtTotals` render added; the empty registration tick is now a `[logged-in]` Acceptance line. Rejected half: story 43's test does enforce the rule, since it cannot pass without cluster A's grouped readers; presence before banking is what ADR-0083 requires.
- **accept** link tests pass with broken extension or stale refresh: interceptor-fixture blob through the route, refresh-vs-relink interleave, eviction + Live restart, 501 with zero Browserbase creates, Browser relink expected-id refusal through `mym_backend.save`.
- **accept** harnesses need more than a MYM row: Verdict driver MYM stand-in (`test_platform_kind_verdicts.py:297-314`), per-Platform Lift doc (`test_platform_lift_table.py:15-19`), nonzero unread and mixed-Platform composer refusal in app tests.

### Six hats
Six-hats over the whole set, 2026-11-30; coordinator decisions 1-11 of the same day are rung 2. Labels: W White, R Red, K Black, G Green.
- W3 the AE-egress refresh is unproven and no Phase owns it: **accept** — story 53 owns it at registration on AE; needs-human for timing only (the owner's AE go).
- R3 cluster A feels like another thread's job: **partial** — it stays here, `[logged-in]`; if privacy.com.br's `money` module lands first, cluster A adopts it (ASSUMPTION in Further Notes).
- K2 Phase 02 needs this Phase's `platform.ts` row while this spec called Phase 02 independent: **accept** — Depends on rewritten: Phase 02 depends on this Phase, the Relay thread lands the row first, and `PLATFORM_NAV.mym = []` (forced by `nav.ts:284`'s `Record<Platform, …>`) is this Phase's, replaced by Phase 02's `MYM_NAV`.
- K3 cluster A overlaps privacy.com.br's `money` module: **partial** — same as R3; the id migration half is Phase 04 story 50.
- G2d hand cluster A to whichever thread lands `money` first: **partial** — same as R3: adopt if it lands first, otherwise build here.
- G3 hold registration, `remote_login_mym` and the extension until D-mcp: **partial** — taken: the MCP route stays a later swap behind the Backend seam; rejected: the hold. MCP is certified-only, its host is unknown (ticket 08 item 6), and ADR-0081's web Shim route stands. Depends on no longer gates 14-37 and 45-52 on D-mcp.
- Y1 the needs-human items were settled by measurement: **accept** — story 23 reads the measured store only; the `mym_access_token` / localStorage branch is gone.
- Y3 the safety stance: **accept**, no change.
