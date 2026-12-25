# Fanvue Mirror routes (logged out, 2026-11-30)

Input for a Fanvue Manager Mirror (`/fanvue-manager/*`) capture sitting, which has not run (no Fanvue entry in `fansly/capture/CAPTURE_LOG.md`); the Manager itself is built. Plan: `fansly/capture/mirror_plan.fanvue.json`, rig site `CAPTURE_SITE=fanvue` (`fansly/capture/sites.py`).

Method: curl with a browser UA at nice 10, logged out, GETs of public static assets only (no login, form, captcha; no cookie/header values kept). `www.fanvue.com` is a Next.js pages-router app, so `/_next/static/<buildId>/_buildManifest.js` lists every page. Read: the manifest of build `WceSLmNV9AIZUZIA-THz7` (same 167 pages as triage build `VjBTNTgMS-ShYBAbllZ6V`), all 167 page chunks, the 178 shared chunks they load, and the `_app` chunk's route-constant table. Per-page states come from the i18n key families in each page's chunks (e.g. `chat-sort-dialog-title` → a sort dialog on `/messages`).

Labels: measured = the route or string is in the fetched bundle; inferred = reading of names/keys. Every route below is measured; "what it is" is inferred from names and i18n keys unless a key is quoted.

## Counts

- Manifest: 167 pages. In the plan: 110. Out of scope: 57 (below).
- Plan page URLs: 136 = 110 manifest routes + 15 `/my-ai/*` rewrites (manifest `__rewrites` to `/my-ai?tab=...`) + 11 extra concrete values of `/notifications/[notificationType]` (12 values in the `_app` table).
- Query views (measured in the `_app` table): `/messages?chat=<chatUuid>` (a chat is a query, not a path), `/insights?tab=aiChatbot`. Also seen, not planned: `/settings/payouts/history?payout=<id>`, `/dev?tab=api`, `/dev/apps/<id>?tab=webhooks`, `/<handle>?dropDay=<n>`, `/shorts/<id>?episode=<n>`.
- Plan: 264 rows = 139 page rows (136 URLs; the chat, the AI chatbot view and the past/future queue day share URLs) + 125 states; 5 tracer pages + 1 tracer state; 88 optional; 8 variant rows (5 phone, 3 dark; see "Rig gaps").

## Creator routes

| route | what it is | dynamic params | label | plan |
|---|---|---|---|---|
| `/home` | creator home dashboard (earnings card + period picker, activity rail, feed tabs) | - | measured (`_buildManifest.js`) | tracer; 7 states |
| `/feed` | feed of followed creators (fan-side; shares home's chunks) | - | measured (`_buildManifest.js`) | optional; 1 states |
| `/{username}` | own public profile (posts, Media tab, drops card) | username | measured (`_buildManifest.js`) | 4 states |
| `/myprofile/edit` | edit profile hub | - | measured (`_buildManifest.js`) | 0 states |
| `/myprofile/edit/profile-info` | display name, bio | - | measured (`_buildManifest.js`) | 0 states |
| `/myprofile/edit/social-media` | social links | - | measured (`_buildManifest.js`) | 0 states |
| `/myprofile/edit/intro-video` | intro video upload | - | measured (`_buildManifest.js`) | 0 states |
| `/myprofile/edit/gender` | gender field | - | measured (`_buildManifest.js`) | 0 states |
| `/myprofile/creator-onboarding` | creator onboarding wizard | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/create` | new post composer (vault picker, schedule, price, poll, emoji, caption assistant) | - | measured (`_buildManifest.js`) | 7 states |
| `/create/story` | new story composer | - | measured (`_buildManifest.js`) | 1 states |
| `/post/{postUuid}` | single post (own post) | postUuid | measured (`_buildManifest.js`) | 1 states |
| `/post/{postUuid}/edit` | edit post (own post) | postUuid | measured (`_buildManifest.js`) | 0 states |
| `/post/{postUuid}/tips` | tips on a post (own post) | postUuid | measured (`_buildManifest.js`) | 0 states |
| `/story/{storyUuid}` | story viewer (own story; a view may be a write) | storyUuid | measured (`_buildManifest.js`) | optional; 0 states |
| `/vault` | media vault (folders, grid/list/dense views, audio record, AI voice) | - | measured (`_buildManifest.js`) | tracer; 11 states |
| `/queue` | schedule calendar (scheduled posts + messages) | - | measured (`_buildManifest.js`) | 4 states |
| `/queue/{isoDay}` | one calendar day (yyyy-MM-dd) (a past day) | isoDay | measured (`_buildManifest.js`) | 0 states |
| `/queue/{isoDay}` | one calendar day (yyyy-MM-dd) (a future day) | isoDay | measured (`_buildManifest.js`) | 0 states |
| `/drops` | drops (timed content drops) manage | - | measured (`_buildManifest.js`) | 1 states |
| `/drops/new` | new drop | - | measured (`_buildManifest.js`) | 0 states |
| `/drops/contents` | drop contents | - | measured (`_buildManifest.js`) | 0 states |
| `/media-links` | paid media links | - | measured (`_buildManifest.js`) | 1 states |
| `/media/{mediaUuid}/collaborators` | media collaborators (tagging) | mediaUuid | measured (`_buildManifest.js`) | optional; 0 states |
| `/messages` | chat inbox (filters, sort, list filters); a chat opens as ?chat=<chatUuid> | - | measured (`_buildManifest.js`) | 7 states |
| `/messages?chat={chatUuid}` | open chat (thread) | chatUuid | measured (`_app` route table) | tracer; 14 states |
| `/messages/new` | mass message composer (recipients, exclude, schedule, price, preview) | - | measured (`_buildManifest.js`) | 6 states |
| `/mass-messages` | mass message history (filters, date filter, unsend) | - | measured (`_buildManifest.js`) | 4 states |
| `/settings/creator/automated-messages` | automated messages list | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/creator/automated-messages/{automatedMessage}` | one automated message editor | automatedMessage | measured (`_buildManifest.js`) | 2 states |
| `/lists` | fan lists (fixed, dynamic/smart, favourites; filter, sort, row menu) | - | measured (`_buildManifest.js`) | 5 states |
| `/lists/{smartList}` | built-in list (values unseen logged out) (a built-in list) | smartList | measured (`_buildManifest.js`) | 0 states |
| `/lists/custom/{uuid}` | custom (fixed) list | uuid | measured (`_buildManifest.js`) | 1 states |
| `/lists/smart/{uuid}` | saved smart list | uuid | measured (`_buildManifest.js`) | 1 states |
| `/lists/smart/new` | smart list builder (filters, sort, spend range) | - | measured (`_buildManifest.js`) | 4 states |
| `/lists/smart/new/preview` | smart list builder preview | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/following` | accounts I follow (fan-side) | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/subscriptions` | my subscriptions (fan-side) | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/insights` | insights: earnings/subscribers/content/monthly chips, date filter; ?tab=aiChatbot view | - | measured (`_buildManifest.js`) | tracer; 11 states |
| `/insights?tab=aiChatbot` | AI chatbot insights view | - | measured (`_app` route table) | 0 states |
| `/insights/top-spenders` | top spenders table | - | measured (`_buildManifest.js`) | 1 states |
| `/insights/ai-chatbot-fans` | AI chatbot fans table | - | measured (`_buildManifest.js`) | 0 states |
| `/account-health` | account health (warnings, flagged media, appeals) | - | measured (`_buildManifest.js`) | 2 states |
| `/notifications/{type}` | notification type tabs: all, comments, follows, likes, purchases, subscriptions, tips, polls, promotions, account-health, payouts, at-risk | type (12 values, concrete rows) | measured (route + 12 values in `_app` table) | 12 pages |
| `/tracking-links` | tracking links (create/edit, sort, date filter) | - | measured (`_buildManifest.js`) | 4 states |
| `/growth/links` | growth links | - | measured (`_buildManifest.js`) | 1 states |
| `/growth/campaigns` | growth campaigns | - | measured (`_buildManifest.js`) | 0 states |
| `/growth/campaigns/{id}` | one campaign | id | measured (`_buildManifest.js`) | optional; 0 states |
| `/promotions` | seasonal promotions (Black Friday tabs) | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/creator-promotions` | subscription price, free trials, bundles | - | measured (`_buildManifest.js`) | 2 states |
| `/checkout/links` | checkout links (links, payments, subscriptions tabs) | - | measured (`_buildManifest.js`) | 4 states |
| `/checkout/links/new` | new checkout link | - | measured (`_buildManifest.js`) | 0 states |
| `/affiliate-links` | affiliate links | - | measured (`_buildManifest.js`) | 0 states |
| `/affiliate-links/browse` | browse affiliate offers | - | measured (`_buildManifest.js`) | 1 states |
| `/agency-tracking` | pixel/postback tracking (tabs) | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/agency-tracking/links` | tracking pixel links | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/agency-tracking/events` | tracking pixel events | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/my-ai` | My AI hub | - | measured (`_buildManifest.js`) | 0 states |
| `/my-ai/personality` | AI personality tab | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat` | AI chatbot tab | - | measured (rewrite in `_buildManifest.js`) | 1 states |
| `/my-ai/call` | AI call tab | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/voice` | AI voice tab | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/voice/design` | AI voice: design | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/voice/clone` | AI voice: clone | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/manage-fans` | AI chatbot: manage fans | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/upsell-content` | AI chatbot: upsell content | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/bundles` | AI chatbot: bundles | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/reply-delay` | AI chatbot: reply delay | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/active-hours` | AI chatbot: active hours | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/follow-ups` | AI chatbot: follow ups | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/extra-instructions` | AI chatbot: extra instructions | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/sell-exclusions` | AI chatbot: sell exclusions | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/chat/writing-style` | AI chatbot: writing style | - | measured (rewrite in `_buildManifest.js`) | 0 states |
| `/my-ai/scripts` | AI chat scripts | - | measured (`_buildManifest.js`) | 1 states |
| `/apps` | app store | - | measured (`_buildManifest.js`) | 0 states |
| `/apps/installed` | installed / consented apps | - | measured (`_buildManifest.js`) | 0 states |
| `/apps/{appUuid}` | app detail | appUuid | measured (`_buildManifest.js`) | optional; 0 states |
| `/connect-manager` | connect to a manager/agency (invites, connections) | - | measured (`_buildManifest.js`) | 1 states |
| `/fanvue-rewards` | creator rewards (active/claimed) | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/fanvue-rewards/how-it-works` | rewards explainer | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/wallet` | fan wallet / top-up | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/dev` | developer portal (apps list, API tab) | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/settings` | settings menu (phone); desktop may redirect (menu page; desktop may redirect) | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/account` | account | - | measured (`_buildManifest.js`) | tracer; 0 states |
| `/settings/account/info` | account info | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/account/change-my-password` | change password (confirm-password dialog) | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/account/delete-my-account` | delete account (view only) | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/account/enable-two-factor-authentication` | 2FA | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/account/linked-accounts` | linked accounts | - | measured (`_buildManifest.js`) | 1 states |
| `/settings/account/third-party-apps` | third-party app consents | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/notifications` | notifications hub | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/notifications/email` | email | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/notifications/email-preferences` | email preferences | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/notifications/marketing` | marketing | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/notifications/push` | push (PWA dialogs) | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/notifications/site` | on-site | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/privacy-and-safety` | privacy hub | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/privacy-and-safety/block-by-country` | geo-block | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/privacy-and-safety/blocked-users` | blocked users | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/privacy-and-safety/cookies` | cookie consent | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/creator` | creator settings hub (pixel tracking) | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/creator/creator-profile` | creator profile | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/creator/subscription-and-promotions` | subscription price + promotions | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/creator/experience-actions` | experience action pricing | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/creator/comment-controls` | comment controls | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/creator/tracking-links` | tracking links setting | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/payments` | payments hub (fan side) | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/payments/history` | payment history | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/payments/subscriptions` | my subscriptions billing | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/payments/wallet` | wallet | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/payouts` | payouts hub | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/payouts/earnings-and-payouts` | earnings + payouts (tabs, filters, payout drawer) | - | measured (`_buildManifest.js`) | 5 states |
| `/settings/payouts/earnings-and-payouts/list` | earnings list (timeframe/type chips) | - | measured (`_buildManifest.js`) | 2 states |
| `/settings/payouts/history` | payout history (?payout=<id> opens one) | - | measured (`_buildManifest.js`) | 2 states |
| `/settings/payouts/methods` | payout methods | - | measured (`_buildManifest.js`) | 1 states |
| `/settings/payouts/reports` | payout reports (date range) | - | measured (`_buildManifest.js`) | 1 states |
| `/settings/payouts/request` | request payout form (view only) | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/settings/payouts/security` | payout OTP security | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/payouts/vat` | VAT / tax | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/refer-a-friend` | referrals (chart, leaderboard, table) | - | measured (`_buildManifest.js`) | 1 states |
| `/settings/connect-management` | agency connections (same UI as /connect-manager) | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/manager` | agency: creators + team members + roles tabs | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/settings/manager/roles/new` | agency: new role | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/settings/manager/roles/{roleUuid}` | agency: one role | roleUuid | measured (`_buildManifest.js`) | optional; 0 states |
| `/settings/dashboard` | agency insights dashboard | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/settings/leaderboard` | agency chatter leaderboard | - | measured (`_buildManifest.js`) | optional; 0 states |
| `/settings/language` | language | - | measured (`_buildManifest.js`) | 0 states |
| `/settings/help-and-support` | help links | - | measured (`_buildManifest.js`) | 0 states |

States per row are listed in the plan (opener in words + the i18n key that names it). Dialogs that submit (create link, free trial, appeal, unsend, delete) are planned as "Close/Cancel only, never submit".

## Out of scope (57 manifest routes, never navigated)

- Session / auth (navigating can end the session or submit): `/logout`, `/signin`, `/signup`, `/oauth/*` (6), `/security/*` (3), `/manager/signup`.
- Invite accepts (a visit may accept): `/invite/accept`, `/creator/[managerUuid]/accept`, `/manager/[userUuid]/accept`, `/team-member/[agencyUuid]/accept`, `/app-store/agent-connect/callback`.
- Public link landings (a visit may count a click or start a checkout): `/[handle]/[trackingLink]`, `/[handle]/a/[affiliateLink]`, `/[handle]/acq/[acquisitionLink]`, `/[handle]/media/[mediaLink]`, `/[handle]/experiences/*` (2), `/experiences/*` (2), `/checkout/[slug]` (2), `/apps/[appUuid]/open`.
- Fan checkout / payment: `/payment-*` (7), `/payment-widget`.
- Fan-only or marketing: `/discover`, `/my-collection`, `/shorts/[[...seriesUuid]]`, `/fanvue-points/*` (3), `/ai-creator-course`, `/complaints-policy`.
- Developer portal internals: `/dev/profile`, `/dev/apps/*` (4), `/apps/preview` (`/dev` itself is optional in the plan).
- Framework: `/404`, `/500`, `/_error`, `/not-found`, `/__location`, `/healthz`, `/test-database-timeout`, `/.well-known/apple-developer-merchantid-domain-association`.

Route constants with no page (measured in `_app`, behaviour inferred: redirect or 404): `/earnings`, `/messages/template`.

## Web-app facts that change the rig (measured)

- The web app's API is first-party: `NEXT_PUBLIC_EDEN_BASE_URL` and `NEXT_PUBLIC_FANGUARD_BASE_URL` are `https://www.fanvue.com`, API prefix `/api/v1`, a socket path `/api/v1/ws`, plus tRPC-style `useQuery`/`useMutation` hooks (hundreds of call sites). `api.fanvue.com` is the public developer API, not what the web app calls. `sites.FANVUE.api_origin` is still `api.fanvue.com` (on-open fakes, `record.py` endpoint summary); body capture already covers `fanvue.com`.
- Realtime: Pusher, cluster `eu`, `forceTLS`, no `enabledTransports`. Under the gate's WebSocket stub Pusher falls back to HTTP streaming: `POST sockjs-eu.pusher.com/pusher/app/<key>/<n>/<session>/xhr_streaming` and `/xhr_send` (paths per session), so the gate fakes that host by path prefix.
- Media CDN: `media.fanvue.com` (`NEXT_PUBLIC_MEDIA_BASE_URL`); `drive.py assets` skips any host label `media`.
- Bundle hash: Next's `main-<hash>.js` matches the rig's `/main[.-]<hex>/` snapshot regex.

## Telemetry fakes (`sites.FANVUE.telemetry`, `telemetry_prefixes`)

A fake answers 204 inside the browser; nothing leaves. No Fanvue host is faked by prefix; the only Fanvue-owned exact entry is the analytics proxy (test-pinned).

| host | path | label |
|---|---|---|
| `www.fanvue.com` | `/activity/events` | measured: Amplitude `serverUrl = FANGUARD_BASE_URL + "/activity/events"` (first-party proxy; `/activity/flags`, `/activity/experiments` are GETs) |
| `api2.amplitude.com`, `api.eu.amplitude.com` | `/2/httpapi`, `/batch` | measured (SDK defaults in bundle; prod overrides to the proxy) |
| `o1059622.ingest.sentry.io` | `/api/6048544/envelope/` | measured (DSN in env + SDK envelope path builder; no tunnel set) |
| `analytics.production.data.primer.io` | `/sdk-logs` | measured (checkout SDK) |
| `live.ravelin.click` | `/z/err` | measured (`send("POST","z/err")`) |
| `live.ravelin.click` | `/z` | inferred (ravelinjs event path) |
| `api-iam.intercom.io` | `/messenger/web/ping` | inferred (widget loader + app id in bundle; path measured on Fansly's Intercom) |
| `www.google-analytics.com`, `region1.google-analytics.com` | `/g/collect` | inferred (gtag.js loaded with a `G-` id) |
| `www.facebook.com` | `/tr/` | inferred (fbevents.js loader in bundle) |
| `analytics.tiktok.com` | `/api/v2/pixel` | inferred (TikTok pixel loader in bundle) |
| prefix `sockjs-eu.pusher.com` | `/pusher/app/` | measured (Pusher HTTP fallback, see above) |
| prefix `api.onesignal.com` | `/apps/` | inferred (OneSignal v16 page SDK loaded from `cdn.onesignal.com`) |
| prefix `firebaseinstallations.googleapis.com`, `fcmregistrations.googleapis.com` | `/v1/projects/` | measured (URL builders in bundle; push registration) |

GET-only, nothing to fake: Amplitude flags/experiment (`/sdk/v2/flags` is GET), `sr-client-cfg*.amplitude.com/config`, `cdn.sift.com/s.js`, `js.pusher.com`, GTM/gtag loaders, AWS WAF `challenge.js`. Vercel Live (`vercel.live/_next-live/feedback`) only loads on preview deploys (inferred). Not covered: Amplitude session-replay upload (host not in bundle), Sift's beacon host (in `s.js`, not fetched), OneSignal `PATCH` (the gate fakes POST only), TikTok `/api/v2/pixel/act`. Any of these firing halts the sitting and names the host; add it then.

## Rig gaps the sitting will hit

- No Fanvue identity reader: `save` refuses `{username}` rows until a `/me`-equivalent response is parsed (gate reads Fansly's `/api/v1/account/me` on `apiv3`).
- No Fanvue unread reader: every `nav /messages?chat=<id>` is refused (deny by default) until the gate parses Fanvue's chat list unread counts. `tclick` into a chat row is not covered by that rule (same as Fansly).
- Variant rows: `"variant": "phone"` needs a viewport verb; `"variant": "dark"` needs `save` to accept a dark theme (it refuses non-light today). All are optional, so they can be skipped with a reason.
- On-open fakes are Fansly paths; Fanvue's open-time writes (read receipts, presence, view counts) are unknown until a tracer session logs them as halts.

## Only learnable logged in

Creator `/me` endpoint and shape; chat list + unread endpoint; open-time writes; the real landing route after login and `/settings` on desktop; built-in `/lists/{smartList}` values; which pages a creator (not agency) account sees vs redirects (`/settings/manager`, `/settings/dashboard`, `/settings/leaderboard`, `/agency-tracking`); populated vs empty states; exact selectors for every opener; whether the theme switch is client-only; icon/font files and their licences; whether Intercom/OneSignal/GA/TikTok actually fire on creator pages.
