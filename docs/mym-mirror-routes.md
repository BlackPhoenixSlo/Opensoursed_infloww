# MYM Mirror routes (logged out, 2026-11-30)

Input for the MYM Manager Mirror (`/mym-manager/*`) capture sitting. Plan: `fansly/capture/mirror_plan.mym.json`. Rig site: `CAPTURE_SITE=mym` (`fansly/capture/sites.py`). Triage: `docs/platform-triage-mym.md`.

Method: curl with a browser UA at nice 10, logged out, into a fresh `/tmp` dir; grep only, never executed. Fetched:

- the HTML of `creators.mym.fans/`, `/app`, `/app/login`, `/app/tools/automatic-messages`, plus `mym.fans/` and `/app/sign-in`;
- the creator SPA build `korben-creators` (entry `index-6f72b26b.js` plus 211 chunks reached through imports);
- the fan SPA build `korben-fans` (176 files);
- the legacy Symfony build (`main.2ef51915.js`, `cookie-first-init.*.js`);
- the GTM container and the CookieFirst banner that the creator HTML loads;
- RudderStack's `XhrQueue` and `BeaconQueue` plugins from `cdn.rudderlabs.com`.

Route classes were also checked by logged-out GETs on `creators.mym.fans`. An SPA route returns 200 with the `korben-creators` HTML. A server route returns 302 to `/app/sign-in` (Symfony "Redirecting to"). An unknown path returns 404. Names only: no DSN keys, site keys, tokens or ids are kept.

Labels: measured = the string or behaviour was seen in the fetched files or responses; inferred = reasoning.

## Facts that shape the rig

- The creator UI lives on `creators.mym.fans` (measured). The SPA router has `basename:"/app"` (AppShell chunk). `VITE_FRONT_APP_CREATOR_URL` is `creators.mym.fans/app` and `VITE_FRONT_APP_FAN_URL` is `mym.fans/app`. `mym.fans` is the fan app plus legal pages. So `web_origin = https://creators.mym.fans`, and every plan URL starts with `/app`.
- The creator UI is two apps on one origin (measured):
  - the new React SPA (`korben-creators`): chat, Push, post composer, MYM Cloud, Studio, settings index, agency, playlists, bookings, advent calendar;
  - legacy Symfony pages (`cdn.mym.fans/build/<hash>/main.*.js`, jQuery): statistics/incomes, notifications, subscribers, saved replies, promotions, payouts, account settings.
  The SPA links to the legacy pages with full-page `href`s (`new URL('/app'+path)` in the `StudioIndex` and `SettingsIndex` chunks and the nav bar).
- There are two API hosts (measured). The default axios client uses `apiUrl = https://api.${VITE_FRONT_API_HOSTNAME}`, which is `api.mym.fans`. It serves `/creators/me`, `/medias/*`, `/bookings/*`, `/categories` and `/check/text-compliance`. `styxApiUrl = https://styx.${...}` serves `/v1/*` and `/v2/*` (chats, pushes, cloud, posts, feature flags). Logged out, `api.mym.fans/creators/me` returns 401 and `styx.mym.fans` returns 403 (istio-envoy). Legacy pages call `/app/ajax/*` and `/api/*` on `creators.mym.fans` itself.
- Auth (measured, `AppShell` `pr()`): the token comes from the `mym_access_token` cookie first. Without that cookie it comes from Amplify Cognito `currentSession()`, which keeps its keys in localStorage. The token is sent as `Authorization: Bearer`. Rule 14 applies: carry cookies and localStorage together.
- Realtime (measured, `AppShell`): there is no WebSocket. Chat events stream over SSE through `fetch`: `GET styx.mym.fans/v1/messaging/events` (`text/event-stream`; events `message.created`, `message.deleted`, `message.updated`, `typing`, `chat.read`, `reset`, `bye`). Creator chat polling is off: `VITE_CHAT_POLLING_ENABLED` is empty in the creator env block. A GET, so the gate lets it through. Legacy live streaming uses a WebRTC adaptor socket, which the gate's WebSocket stub covers.
- Writes when a page opens, all halting today:
  - opening a chat POSTs `/v1/chats/{fan}/ack` (`markChatAsRead`, a read receipt; the coordinator measured it as automatic on chat open);
  - `POST /v1/seen-items/{key}` (onboarding/announcement seen, `AppShell`);
  - `POST /v1/chats/{fan}/typing` (`notifyTyping`) from the composer;
  - legacy `POST /api/story/{id}/display` (story view, `main.*.js`).
- No dark theme: no `prefers-color-scheme` or theme attribute in the creator CSS/JS (measured). Phone breakpoint `min-width: 1024px` (100 hits). Icons are Font Awesome 6.5.2 Free from `cdnjs.cloudflare.com` and SVG from `VITE_ICON_BASE_PATH`. Fonts are Roboto (Google Fonts) and, on the fan side, NN Nouvelle Grotesk (`cdn.mym.fans`).
- Bundle hash: the build dir is `korben-creators/<64-hex>/`, and the entry `index-<8hex>.js` changes per release. It does not match the rig's `/main[.-]<hex>/` snapshot regex. The legacy `main.<8hex>.js` does match.

## Placeholder mapping (only the existing `mirror.PLACEHOLDERS`)

Placeholders only need to match one path segment (`[^/]+`), so the names are labels. The mapping:

| placeholder | MYM id |
|---|---|
| `{groupId}` | chat conversation = the fan's user id (`/chat/:userId`) |
| `{postId}` | post id (`/post/:id/edit`, `/posts/:id`); scheduled Push id (`/push/:id/*`) |
| `{albumId}` | MYM Cloud collection id (`mym-cloud/collections/:id`); playlist id (`/v2/tools/playlists/:id`) |
| `{listId}` | chat message id (`send-private-media/:messageId`, `propose-price/:messageId`); advent-calendar day (`days/:day`) |
| `{coperformerId}` | agency relationship id (`/reglages/agence/:id`); media id (`/medias/:id`) |
| `{username}` | unused (the creator UI has no `/{handle}` route; the public profile is fan-side) |

## Counts

- Creator SPA routes (AppShell route table, `AdventCalendarRoutes`): 49 non-auth paths in the plan, plus 15 auth/flow paths out of scope.
- Legacy pages linked from the SPA: 19 in the plan.
- Plan: 168 rows = 68 pages + 100 states. 5 tracer pages and 1 tracer state. 105 rows are optional. 3 rows are phone variants. There are no dark rows (no dark theme).

## Creator routes: SPA (`korben-creators`, basename `/app`)

The route source is the AppShell route table, measured. The "server" column is the logged-out GET status, also measured. "What it is" is inferred from component, chunk and test-id names.

| route | what it is | server | plan |
|---|---|---|---|
| `/app` | redirects to `/app/profile` (`window.location.replace`) | 200 SPA | not a row |
| `/app/profile` | own profile (feed, details, bio, socials); nav "Profile", logo link | 302 | tracer; 7 states |
| `/app/profile/edit` | profile edition (category, hashtags) | 302 | 2 states |
| `/app/posts/{postId}` | single own post (`Dx="/posts/:id"`) | 404 | optional |
| `/app/chat` | chat inbox (`chat-list`, status filter from `/v1/chats/status_counts`) | 200 SPA | tracer; 6 states |
| `/app/chat/{groupId}` | conversation (`chat-conversation-*`, quick replies, voice notes, side panels) | 302 | tracer; 18 states (1 tracer) |
| `/app/chat/{groupId}/user-info` | fan info panel page (`UserInfoPage`) | 200 SPA | page |
| `/app/chat/{groupId}/private-media/configuration` | propose private media (MYM "Privates") form | (SPA route) | optional; 2 states |
| `/app/chat/{groupId}/private-media/mym-cloud` | pick from MYM Cloud | (SPA route) | optional |
| `/app/chat/{groupId}/private-media/mym-cloud/collections/{albumId}` | pick from a collection | (SPA route) | optional |
| `/app/chat/{groupId}/send-private-media/{listId}` | deliver a requested private media | (SPA route) | optional |
| `/app/chat/{groupId}/send-private-media/{listId}/mym-cloud` | ... from MYM Cloud | (SPA route) | optional |
| `/app/chat/{groupId}/send-private-media/{listId}/mym-cloud/collections/{albumId}` | ... from a collection | (SPA route) | optional |
| `/app/chat/{groupId}/propose-price/{listId}` | price a fan's private-media request | (SPA route) | optional |
| `/app/chat/{groupId}/instant-live/configuration` | propose an instant live | (SPA route) | optional |
| `/app/chat/{groupId}/private-gallery` | private gallery (link `_D` only, no route seen) | - | optional |
| `/app/push/configuration` | Push (mass message) composer: targets, price, discount, MOD, schedule, playlists, media, email option | 200 SPA | 11 states |
| `/app/push/mym-cloud` | Push media from MYM Cloud | (SPA route) | page |
| `/app/push/mym-cloud/collections/{albumId}` | ... from a collection | (SPA route) | optional |
| `/app/push/recap` | Push recap before send | 200 SPA | optional |
| `/app/push/confirmation` | after send | (SPA route) | optional |
| `/app/push/{postId}/edit` | edit a scheduled Push | (SPA route) | 1 state |
| `/app/push/{postId}/recap` | edit recap | 200 SPA | optional |
| `/app/push/{postId}/confirmation` | after edit | (SPA route) | optional |
| `/app/post/configuration` | new post composer (media, schedule, playlists, visibility) | 200 SPA | 4 states |
| `/app/post/mym-cloud` | post media from MYM Cloud | (SPA route) | page |
| `/app/post/mym-cloud/collections/{albumId}` | ... from a collection | (SPA route) | optional |
| `/app/post/confirmation` | after publish | (SPA route) | optional |
| `/app/post/{postId}/edit` | edit post | 200 SPA | 2 states |
| `/app/post/{postId}/confirmation` | after edit | (SPA route) | optional |
| `/app/mym-cloud` | MYM Cloud media vault (medias / collections / voice notes, search, selection, import) | 200 SPA | tracer; 13 states |
| `/app/mym-cloud/collections/{albumId}` | one collection | 200 SPA | 5 states |
| `/app/medias/{coperformerId}` | media details (`__="/medias/:id"`) | 404 | optional |
| `/app/studio` | Tools hub (nav "Studio"): tiles to cloud, playlists, bookings, friends + legacy links | 200 SPA | page |
| `/app/v2/tools/playlists` | playlists | 200 SPA | 2 states |
| `/app/v2/tools/playlists/{albumId}` | one playlist | (SPA route) | 2 states |
| `/app/amis` | friends (co-creators) | 200 SPA | 1 state |
| `/app/catalog/bookings` | bookings calendar (`/catalog/*` falls back here) | 200 SPA | 5 states |
| `/app/studio/advent-calendar` | advent calendar (flag `kP`; off redirects to `/app/studio`) | 200 SPA | optional; 3 states |
| `/app/studio/advent-calendar/reglages` | advent settings | (SPA route) | optional |
| `/app/studio/advent-calendar/mym-cloud` | advent media pick | (SPA route) | optional |
| `/app/studio/advent-calendar/days/{listId}` | one day | (SPA route) | optional; 1 state |
| `/app/studio/advent-calendar/days/{listId}/mym-cloud` | day media pick | (SPA route) | optional |
| `/app/reglages` | settings index (nav "Settings"); holds `settings-logout`, never click it | 200 SPA | page |
| `/app/reglages/agence` | managed-by agency + agency API access (suspend/resume) | 200 SPA | 2 states |
| `/app/reglages/agence/{coperformerId}` | one agency request/contract | (SPA route) | optional; 1 state |
| `/app/settings/notifications-preferences` | notification preferences (toggles are writes) | 302 to `/app/login` | page |
| `/app/aide-contact` | help center (Zendesk search + messenger) | 200 SPA | optional; 1 state |
| `/app/live/configuration` | live setup | 500 | optional |
| `/app/welcome` | onboarding | 302 | optional |

Out of scope (auth or flow, never navigated): `/app/login`, `/app/login/mfa`, `/app/login?logout=true` (logout), `/app/signup`, `/app/signup-choice`, `/app/signup/email`, `/app/signup/email/confirmation`, `/app/signup/social-network/confirmation`, `/app/password/recovery`, `/app/password/recovery/confirmation`, `/app/password/reset`, `/app/password/reset/success`, `/app/oauth2/callback`, `/app/connect/authorize` (OAuth consent: approve/deny POSTs), `/app/sign-in` (302 to `/app/login`), `/app/redirect/bookings/{id}`, and `creators.mym.fans/` (marketing `CreatorLanding`).

## Creator routes: legacy Symfony pages linked from the SPA

Route source: hrefs in `AppShell` (nav), `StudioIndex` and `SettingsIndex` (measured). All return 302 logged out, except automatic-messages (200, server-rendered). What each page holds logged in is not known; its states in the plan are optional and inferred.

| route | linked as | plan |
|---|---|---|
| `/app/incomes` | nav Statistics (`nav-income`) | tracer; 2 states |
| `/app/notifications` | nav Notifications | 1 state |
| `/app/account/my-followers` | Studio: subscribers | 2 states |
| `/app/predefined/messages` | Studio: saved replies | 1 state |
| `/app/tools/automatic-messages` | Studio: auto replies | page |
| `/app/settings/promotions/campaigns` | Studio: promos | page |
| `/app/account/tools/voucher/list` | Studio: coupons | page |
| `/app/account/sponsorship` | Studio: referral | page |
| `/app/settings/promotions` | Studio: tracking | page |
| `/app/account/broadcast-chats-history` | Studio: Push history | 1 state |
| `/app/live-history` | Studio: live history | optional |
| `/app/personal-information` | Settings: personal info | page |
| `/app/connexion-security` | Settings: security | 1 state |
| `/app/account/preferences` | Settings: preferences | page |
| `/app/certification` | Settings: certification (KYC) | page |
| `/app/monetization` | Settings: rules | page |
| `/app/payouts` | Settings: payouts | 1 state |
| `/app/payment-accounts` | Settings: payout methods | page |
| `/app/my-account` | string in the creator bundle | optional |

## Fan-side routes (`mym.fans`, not in the creator plan)

A creator sees fan pages only where the creator app links them. Measured links: `${fanUrl}/{username}/advent-calendar` (AdventCalendarPage, AppShell) and the legal pages on `mym.fans/app/*` (`links` chunk). Under `CAPTURE_SITE=mym`, `nav` refuses `mym.fans`, so a fan capture needs a fan rig (see LAUNCH deltas).

Measured in `korben-fans` (chunk in brackets): `/:username`, `/:username/advent-calendar` (router), `/app/feed` (index, navTargets), `/app/messages` (Messages), `/app/media/{id}` (Feed, Messages), `/app/search` (navTargets), `/app/trending` (navTargets), `/app/notifications` (navTargets), `/app/my-account` (MyAccount), `/app/my-account/advent-calendars`, `/app/bookmarks`, `/app/favorites`, `/app/hidden-creators`, `/app/invoices`, `/app/payment-methods`, `/app/personal-information`, `/app/profile/edit`, `/app/reservations`, `/app/subscriptions/active`, `/app/settings/notifications-preferences` (all MyAccount), `/app/connexion-security`, `/app/delete-account` (ConnexionSecurity), `/app/fan-booking`, `/app/chat/username/{u}` (Reservations), `/app/subscription/{id}`, `/app/redirect/chat-live/{id}`, `/app/redirect/bookings/{id}`, `/app/tips/create/{id}`, `/app/t/{id}`, `/app/verify`, `/app/help`, auth (`/app/sign-in`, `/app/register`, `/app/sign-out`, `/app/oauth2/callback`), legal (`/app/cookies`, `/app/tos`, `/app/terms-of-use`, `/app/terms-of-sale`, `/app/privacy`, `/app/legal-mentions`, `/app/child-protection`, `/app/content-policy`, `/app/anti-exploitation`). Full fan list with the fan API: `.scratch/mym/triage-routes.txt`.

## API endpoints by feature (creator bundle, measured strings; host per client)

Host notes: `S` = `styx.mym.fans` (explicit `styxApiUrl` client). `A` = `api.mym.fans` (default client; inferred for paths without an explicit base). `C` = `creators.mym.fans` (legacy, same origin).

- **Identity:**
  - `GET A /creators/me` (`creator-me`, AppShell `getMe`);
  - `GET A /creators/me/profile-picture`;
  - `GET S /v1/korben/feature-flags`;
  - writes: `PATCH A /creators/me`, `POST A /creators/me/terms`, `PATCH|POST A /creators/me/profile-picture[/media]`.
- **Chat:**
  - reads (S): `GET /v1/chats` (cursor, limit, query, status), `GET /v1/chats/{fan}/messages`, `GET /v1/chats/{fan}/metadata`, `GET /v1/chats/status_counts`, `GET /v1/chats/messages/unread` (nav badge), `GET /v1/chats/messages?ids=`, `GET /v1/messaging/events` (SSE), `GET /v1/users/{id}`, `GET /v1/users/{id}/total_spent`;
  - writes (S): `POST /v1/chats/{fan}/ack|nack|typing`, `POST /v2/chats/messages` (Idempotency-Key), `PATCH /v1/chats/{fan}`, `DELETE /v1/chats/messages/{id}?for=`, `POST|PATCH|DELETE /v1/chats/standard-replies[/{id}]` (quick replies), `POST /v1/chats/private_media/accept|decline|deliver`, `POST /v1/subscriptions/{id}[/unblock]`, `PATCH /v1/users/{id}`;
  - legacy writes (C): `POST /app/ajax/chat/fan/{id}/live`, `GET /app/ajax/chat/fan/{id}/advent-calendar`.
- **Push / mass:**
  - reads (S): `GET /v2/pushes`, `GET /v2/pushes/{id}`, `GET /v2/pushes/calendar`, `GET /v2/pushes/calendar/restrictions`, `GET /v2/pushes/{id}/calendar/restrictions`, `GET /v2/pushes/prices`, `GET /v2/pushes/discount-durations`, plus a `push-creator-audience` query (path not seen) and `GET A /creators/me/audience`;
  - writes (S): `POST /v2/pushes`, `PATCH|DELETE /v2/pushes/{id}`.
  - The history page is legacy (`/app/account/broadcast-chats-history`).
- **Posts:**
  - reads: `GET /v1/posts?perPage=`, `GET /v1/posts/{id}`, `GET /v1/posts/calendar`, `GET /v1/posts/calendar/restrictions`;
  - writes: `POST /v1/posts`, `PATCH|DELETE /v1/posts/{id}`, `POST A /check/text-compliance` (a POST on preview, so it halts).
- **Media / vault (MYM Cloud):**
  - reads (S): `GET /v1/cloud?`, `GET /v1/cloud/collections`, `GET /v1/cloud/collections/{id}`, `GET /v1/cloud/collections/{id}/items`, `GET /v1/cloud/audios`, `GET /v1/medias/{id}`, `GET /v2/medias/{id}`, `GET /v1/audios/{id}`, `GET A /creators/medias`;
  - writes (S): `DELETE /v1/cloud/medias`, `PATCH /v1/cloud/medias/{id}`, `POST|PATCH|DELETE /v1/cloud/collections[/{id}][/medias]`, `DELETE /v1/cloud/audios`, `POST|PATCH|DELETE /v1/audios[/{id}]`, `POST A /medias/upload`, `PATCH A /medias/{id}/multipart/{upload}`;
  - playlists: `GET|POST /v2/creators/playlists`, `GET|PATCH|DELETE /v2/creators/playlists/{id}`, `DELETE .../mods|posts`.
- **Earnings / stats:** none in the SPA. `/app/incomes` and `/app/payouts` are legacy and server-rendered; their endpoints can only be learned logged in. The fan side has `GET /v1/users/{id}/total_spent` (spend per fan, shown in the chat header).
- **Lists / audience:** `GET A /creators/me/audience`; subscribers is legacy (`/app/account/my-followers`); friends: `GET|POST|PUT|DELETE S /v1/creators/me/friends[/{id}]`.
- **Profile:** `GET A /categories`; `PATCH A /creators/me`; `POST A /creators/referral`.
- **Settings:**
  - `GET|PUT S /v1/notification-preferences`;
  - agency: `GET S /v1/relationships/me/recruitments[/{id}][/contract]`, `POST .../accept|decline|end|acceptance-code`;
  - agency API keys: `GET S /v1/users/api-keys/agency-access`, `POST .../suspend|resume` (consent version string `v1-2026-11-17b`; `held_keys` count);
  - OAuth consent: `GET /v1/users/oauth/authorizations/{id}`, `POST .../approve|deny`.
- **Other:**
  - bookings: `GET A /bookings/dates|search|calendars/providers`, `POST|DELETE A /bookings/calendars/*`;
  - advent calendar: `GET S /v1/advent-calendars/me`, `PUT|DELETE .../days/{d}`, `POST .../publish|unpublish`;
  - seen-items: `GET|POST S /v1/seen-items[/{key}]`;
  - help: `GET /articles/search` (Zendesk).

## Telemetry (`sites.MYM.telemetry`, exact host + path, faked 204 by the gate)

A fake answers inside the browser, so nothing leaves. No pair is on a `*.mym.fans` host, and the tests pin that.

| host | path | label |
|---|---|---|
| `sentry.mym-service.tech` | `/api/10/envelope/` | measured: the creator init uses `VITE_CREATORS_SENTRY_DSN` (path `/10`); envelope builder `.../api/${projectId}/envelope/` is in the `monitoring` chunk; no `tunnel` |
| `sentry.mym-service.tech` | `/api/20/envelope/` | measured: the fan init uses `VITE_FANS_SENTRY_DSN` (path `/20`) |
| `sentry.mym-service.tech` | `/api/11/envelope/` | measured DSN `VITE_LIVE_SENTRY_DSN` in the env block; neither SPA init uses it (inferred: live app); harmless to fake |
| `mympierreqvocc.dataplane.rudderstack.com` | `/v1/page`, `/v1/track`, `/v1/identify` | measured: the XhrQueue plugin posts `${dataplane}/v1/${type}`; `page`, `track` and `identify` calls are in the `trackingImplementation`/`index` chunks; legacy pages use the same dataplane (hidden input) with SDK v3 |
| `mympierreqvocc.dataplane.rudderstack.com` | `/v1/batch` | measured (XhrQueue batch URL builder; batching is off by default, so it fires only if config turns it on) |
| `www.google-analytics.com`, `region1.google-analytics.com`, `analytics.google.com` | `/g/collect` | measured: GA4 (`__googtag`, `__gaawe`) and these host + path strings are in the GTM container that the creator HTML loads unconditionally |
| `www.facebook.com` | `/tr/` | inferred: GTM custom HTML loads `connect.facebook.net` fbevents (16 `fbq` refs); the pixel is usually a GET, POST only for large payloads |
| `consent.cookiefirst.com` | `/track-api-call.json` | measured: CookieFirst banner `fetch(..., {method:"POST", keepalive})` on load |
| `api.cookiefirst.com` | `/prod/consent` | measured: CookieFirst consent POST (fires on a consent click only) |

Not faked (any of these firing halts the sitting and names the host):

- Hotjar:
  - loads only with CookieFirst performance/advertising consent, or on impersonation (`cookie-first-init`, measured);
  - recorder paths carry the site id, and recordings use a WebSocket (stubbed);
  - so decline optional cookies in the rig profile.
- Google Ads (`__awct`, `www.google.com/ccm/collect`, `gmp/conversion`, `adservice.google.com/pagead/regclk`: id-bearing paths, mostly GET pixels, inferred).
- Pingdom RUM (`rum-static.pingdom.net` loader in GTM; GET beacon, inferred).
- RudderStack `/beacon/v1/batch` (`useBeacon:false`, and the gate stubs `sendBeacon`).
- RudderStack Bugsnag/error reporting and device-mode destinations (enabled by remote `sourceConfig`, unknown).
- Zendesk messenger on `/app/aide-contact` (its POSTs are conversation writes).
- `polyfill.io` (legacy pages load it with a RudderStack mount callback; GET).

GET-only, nothing to fake: RudderStack `sourceConfig` (`api.rudderstack.com`), plugins from `cdn.rudderlabs.com`, `gtm.js`, CookieFirst `consent.js`, `edge.cookiefirst.com/prod/site-cookies`, Hotjar `static.hotjar.com` loader.

## Only learnable logged in

- the `/creators/me` shape and which field is the username/id;
- the `/v1/chats` list shape and its unread field;
- the legacy pages' DOM, states and endpoints (incomes, payouts, notifications, subscribers);
- whether `/app/profile` and `/app/chat/{id}` are served by the SPA or by Symfony once logged in (both 302 logged out);
- the `/v1/seen-items` triggers;
- which On-open writes fire per page;
- whether GA, FB, Hotjar or Zendesk fire on creator pages;
- advent-calendar flag state;
- exact selectors for each opener.
