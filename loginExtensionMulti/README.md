# Inflowwww Login Capture (OF, Fansly + more)

Login capture for the Inflowwww relay: OnlyFans, Fansly and privacy.com.br, plus
copy-only buttons for more platforms.

## Load it
Chrome → `chrome://extensions` → Developer mode → **Load unpacked** → pick this
folder.

## OnlyFans
1. Click **Log in to OnlyFans**, sign in.
2. Open a chat so the page fires a signed `/api2/v2/` request.
3. **Copy curl** → paste it on the relay's Creators page (Paste cURL).
   Copy refuses when the browser's cookies belong to another account than the capture.

## Fansly
1. Click **Log in to Fansly**, sign in (password + the one-time email code).
2. The content script lifts the session out of `localStorage`
   (`session_active_session` + `device_device_id`) — no signing needed.
3. **Copy Fansly session** → gives you the exact JSON the relay stores.
   Copy refuses when the Fansly tab is signed out or signed in to another account than the capture.
4. On the relay's Creators page, open **Connect Fansly**, paste the copied
   JSON into the box, and click **Connect Fansly account**. (That card POSTs to
   `/admin/session/fansly` for you.)

   Fallback if you're scripting without the UI:
   ```
   curl -X POST <relay>/admin/session/fansly \
     -H 'content-type: application/json' \
     -d '<paste the copied JSON>'
   ```
   Either way the relay writes `sessions/accounts/<accountId>/fansly_session.json`,
   stamps the account `platform=fansly` + the creator's display name, links
   ownership, and the inbox starts serving Fansly data through the same UI.

## More platforms (beta)
One **Copy session** button each. The relay has no Setup card for these yet; the JSON is for whoever builds one.
Nothing is stored, cleared or logged out: the button reads the open tab once and puts the JSON on the clipboard.
Chrome asks for that one site's access on the first click (`optional_host_permissions`), so an update never turns
the extension off. Fanfix and FanCentro copy all cookies and page storage of the site, and the popup says so.

Every blob has `platform`, `accountId` (string or `null`), `user_agent`, `accept_language`, plus:

| platform | extra fields | signed-in check |
| --- | --- | --- |
| `mym` | `cognito` (Amplify tokens), `cookies` | tokens present, id from `api.mym.fans/creators/me` |
| `justforfans` | `cookies` | cookie `jffUserID` is not `0` |
| `loyalfans` | `token` (cookie `NEXOSESSION`), `cookies` | cookie present; a guest may have one too, so the popup warns |
| `manyvids` | `cookies` | id from `api.manyvids.com/auth/viewer/v1` |
| `passes` | `access_token`, `refresh_token`, `device` | token present, id = JWT `sub` |
| `subs` | `cookies` (next-auth) | `subs.com/api/auth/session` has a user |
| `fanfix`, `fancentro` | `cookies`, `local_storage`, `session_storage` | none: where these sites keep the login is not known yet |

Built from each site's public code; only MYM's shape was checked against a real login. Passes and MYM renew their
tokens, so a second user of a copied session can sign the browser out. FanCentro's creator pages live on a second
site that is not covered. Fanvue is missing on purpose: it links by its official sign-in. To add a platform, add one
row to `EXTRA_PLATFORMS` in `platforms.js` and its hosts to the manifest.

## Multiple accounts (OnlyFans and Fansly)
One switcher serves both sites. They differ in exactly one respect — where the
browser keeps the session — so `background.js` declares that difference once in
a `PLATFORMS` descriptor and every flow is written against it:

| | OnlyFans | Fansly |
| --- | --- | --- |
| session lives in | cookies | page `localStorage` |
| reached via | `chrome.cookies` | `chrome.scripting` (MAIN world) |

1. **+ Save current & log in to another** — files the live session under its
   account id, clears it, and reloads so you get a clean login screen. The site
   is never told to log out, so the saved session stays valid. If another
   account signed in meanwhile, that login is left alone and the popup says so.
2. Sign in to the next account; it appears in the list on its own.
   A login you forgot comes back only when you save it with the button above.
3. **Use** swaps that session back in and reloads — the page returns signed in
   as that account, and the copy button immediately yields its material. It
   refuses when the login in the browser now is not saved yet. If the saved
   login cannot be put back, the browser ends up signed out. An OnlyFans row
   that holds another account's cookies (2.1.3 could save one) is refused
   before anything changes. The active row has **Use** too: it puts a login
   back after the site lost it.
4. **×** forgets a saved login locally (it does not log the account out).

Clearing a Fansly login leaves the device id (`device_device_id`) in place;
**Use** writes back the one saved with that login.

The "active" row is the account of the last capture, if it is saved; nothing
else is stored about it. So it follows a sign-in on the site itself.


## What each file does
| file | world | role |
| ---- | ----- | ---- |
| `interceptor.js` / `bridge.js` | MAIN / ISOLATED | OF capture (headers + signing rules) |
| `fansly_interceptor.js` / `fansly_bridge.js` | MAIN / ISOLATED | Fansly capture (localStorage session + live headers) |
| `privacy_interceptor.js` / `privacy_bridge.js` | MAIN / ISOLATED | privacy.com.br capture, registered by `background.js` once the user allows the site (Bearer token from the page's own `service.privacy.com.br` requests; account id = JWT `uid`); copy-only, no account switching |
| `popup.{html,js}` | — | OF curl, Fansly session, privacy.com.br session, More platforms |
| `platforms.js` | popup | the `EXTRA_PLATFORMS` table and its Copy session button |
| `background.js` | worker | the `PLATFORMS` descriptor + one generic set of account flows (snapshot / save / switch / forget) shared by both sites |

The Fansly capture never needs `fansly-client-check` — that's derived, and the
relay recomputes it. Only the token, session id, account id, device id and user
agent are captured.
