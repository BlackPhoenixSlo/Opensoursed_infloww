# Where you're logged in (AE only) — strategy

Goal: like Instagram "Where you're logged in". Owner and each chatter see every device signed in to their login (laptop, phone, Android/iOS app), with place and last active, and can log one out or all others. Owner also sees every chatter's devices (spot shared logins).

AE-only (owner 2026-12-16): env `LOGIN_DEVICES` default off, on in AE env; read marked `##ae_only`, reason in `scripts/proxy-health/flags_off.py` `ENV_KNOBS`.

## Today (measured from code, 2026-12-16)
- Session = stateless signed cookie `chatterly_session` = `principal_id.issued_ms.sig` (`service/signed_cookie.py`), 30 d, users (`service/auth.py`) and chatters (`service/chatters.py`).
- Only kill switch is per-login `sessions_valid_after` (`account_security.revoke_sessions`) = sign out everywhere. No per-device row, so no list and no single-device logout.
- `client_addr.edge()` already gives real IP + `cf-ipcountry`; `last_seen_at` touched every 300 s per login.

## Design
1. **Table `login_sessions`** (one migration): `sid` (random 16 B, PK), `kind` (user|chatter), `principal_id`, `created_at`, `last_seen_at`, `country` (never raw IP), `user_agent` (≤512), `revoked_at`. Index `(kind, principal_id)`.
2. **Cookie gets a 3rd field** `principal_id.issued_ms.sid.sig`. Login inserts the row. Old 2-field cookies stay valid (no sid → shown as "Older session" once, row created lazily on next touch) so the deploy logs nobody out (zero-downtime rule).
3. **Check on the hot path stays cheap**: reuse the existing 300 s touch — when `session_verdict` says `touch`, also `UPDATE login_sessions SET last_seen_at, country WHERE sid` and read `revoked_at`. Between touches, revoked sids sit in an in-process set fed by the existing `sessions_revoked` event (same path sign-out-everywhere uses across Cells). No extra query per request.
4. **Device label** from user agent, pure function `device_label(ua) -> {kind: desktop|phone|tablet|app, os, browser}` with a table test; our Android/iOS shells send a distinct UA token → "Inflowwww app on Android". Country flag from `country`; city skipped (no paid GeoIP; YAGNI).
5. **API**: `GET /api/auth/sessions` (mine, current one marked), `POST /api/auth/sessions/{sid}/logout`, `POST /api/auth/sessions/logout-others`; owner: `GET /api/chatters/{id}/sessions` + same logout. Logout = set `revoked_at` + emit `sessions_revoked`. Every logout writes `audit_log`.
6. **UI**: Settings → Security → "Where you're logged in" list (icon, "Chrome on Mac · SI · Active now / 3 h ago", "This device" badge, Log out); Employees → chatter drawer → same list read-only + Log out. Reducer not needed (list + one action).
7. **Retention**: delete rows revoked or idle > 30 d (matches `SESSION_INACTIVITY_SECONDS`) in an existing daily periodic.

## Later (only if asked)
- New-device alert to owner ("chatter X logged in from new country").
- Limit devices per chatter.

## Tickets
1. Migration + model + `device_label` (+ tests).
2. Cookie sid mint/parse with backward compat; insert on user + chatter login (+ tests: old cookie still works, revoked sid → 401 after touch/event).
3. Touch + revoke cache wiring.
4. API routes + audit.
5. Settings + chatter-drawer UI, AE env flag, flags_off entry.
6. Proof: verify-app (2 browsers + phone, log one out), then `ae-live-shot` Settings → Security desktop + phone.

## Risks
- Hot-path cost: bounded by the 300 s touch; revoke takes effect instantly on the same Cell via event, ≤300 s worst case elsewhere.
- Cookie format change touches `actor_token`/`push_scope` parsers → all parse via `signed_cookie`, update together in ticket 2.
