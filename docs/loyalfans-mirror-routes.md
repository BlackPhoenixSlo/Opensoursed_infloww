# LoyalFans Mirror routes (2026-12-25)

Input for the LoyalFans Manager Mirror (`/loyalfans-manager/*`) capture sitting. Plan: `fansly/capture/mirror_plan.loyalfans.json`. Rig site: `CAPTURE_SITE=loyalfans` (`fansly/capture/sites.py`). Triage: `docs/platform-triage-loyalfans.md`.

Method: curl with a generic browser UA, logged out, one file at a time; grep only, never executed. Fetched: the `/` shell, and all 530 lazy chunks plus the 3 entry scripts of build `main-QCYOUW2H.js` (`appVersion 4.5.1-20261223152723`) from `cdn-static.loyalfans.com`. Four single GETs on `www.loyalfans.com` for the logged-out answers below: two pages and two `/api` paths. `robots.txt` disallows `/api/*`, so those two are not to be repeated. No signup, no form submit, no captcha. Names only: no keys, tokens or ids kept.

Labels: measured = the string is in the bundle or the response was seen; inferred = reasoning. Response shapes are a client-side reading of the bundle; pages, redirects and read POSTs were also seen in gated logged-in sessions.

## Facts that shape the rig

- One Angular SPA serves creator, fan and studio on `https://www.loyalfans.com` (measured). Every page path returns 200 with the same shell logged out, so an HTTP status says nothing about a route. Creator and fan modules are separate chunks behind role guards.
- The API is same-origin `/api/v1/*` and `/api/v2/*` (measured). Logged out it answers 403 JSON `{success:false, httpCode:403, message, error?}`. Headers: `authorization: Bearer <token>` and `X-Api-Version: 3.4.4`. No signer.
- The token lives in the cookie `NEXOSESSION` (14 days) (measured). `401 error:token_expired` leads to `POST /api/v1/auth/refresh-token`. Rule 14: a profile copy carries cookies and localStorage (`colorScheme`) together.
- **Most reads are POSTs** (measured: 435 of 539 call sites). The inbox `POST /api/v2/messages`, `/api/v2/PM/list`, `/api/v1/notifications/counter`, earnings, lists, vault and analytics would each halt the default-deny gate. The site's `read_posts` list holds the judged reads.
- **Some writes are GETs** (measured). `GET /api/v1/messages/mark-conversation/{read|unread}/{uid}` runs when a thread opens; `mark-conversations-as-read/read`, `friendship/{follow,request,cancel-friend-request,confirm-friend-request,reject-friend-request}/{x}` and `auth/confirm/{email-change,recovery-email-change}/{x}` also write. The gate lets GETs through, so `session_paths` refuses these.
- Realtime is socket.io on `https://interact.loyalfans.com`, token in the query (measured). The gate's WebSocket stub covers it. No polling fallback starts, so nothing needs a polling fake. The read receipt is also a socket emit (`private-message-seen`, 1 s after a thread opens), so the stub drops it.
- Chat wire (measured, `chunk-DpFa69BS.js`, `chunk-BMr5ziBD.js`, `chunk-CRudSL0m.js`): Engine.IO 4; thread `GET v1/messages/with/{uid}?mid=&timezone=`; send `POST v2/messages/send-message {request_id (client uuid), lcm (paid), message, media, price, to_uid, expiration_date, parent_message_id, …}`; message fields `id`, `uid`, `own`, `created_at.date`, `seen_at.date`, `request_id`, `is_locked`. Marking read by hand uses the same `mark-conversation` GET; edit and unsend exist only as socket emits.
- Other writes on page open (measured): `POST /api/v2/stories/view`, `/api/v2/features-tips-notifications/{should-show,messages-automation,global}/dismiss`, `/api/v1/view-video`, `/api/v1/auth/refresh-token`. All halt; none is faked.
- Three calls on the site's own host are answered on this machine, empty, and never reach the site: `POST /api/v2/features-tips-notifications/should-show` (may count a tip as shown), `POST /api/v2/social/recent-media/{x}` (a name in the path, so it can't be listed exactly) and `POST /api/v1/notifications` (its answer carries the badge count; whether reading clears it is not measured). So those three blocks are captured empty.
- `/api/v1/auth/user/me` carries upload keys beside the identity (measured, field names `adt.pk`, `adt.sk`). Never log or keep that body.
- Dark theme is `body.darkMode` + `html.dark`, from localStorage `colorScheme` (measured). Breakpoints (max-width): 767, 959.98, 1279.98, 599.98, 900 px. Fonts: Roboto and Bebas Neue (Google Fonts).
- Threads are `/messages/w/{slug}` on desktop and `/messages/m/w/{slug}` on phone (measured). Only our own fan's thread opens in the rig (`proved_fan`). Phone gap: the site picks the phone thread by the device, not the width, and at 500 px a desktop browser draws no thread, so `messages/thread/state-phone` stays `missing` and the mirror shows the desktop thread full width on phone.
- The vault is a dialog ("Media Cloud", `app-media-cloud`) opened from the menu or the composer, not a route (measured), so its rows are states of `home` and of the thread.
- Bundle hash: `main-<8 base32 chars>.js`. English strings are inline; other languages load from `cdn-static.loyalfans.com/assets/i18n/`.

## Placeholder mapping

| placeholder | LoyalFans id |
|---|---|
| `{username}` | the capture creator's own slug (public profile) |
| `{slug}` | chat partner slug |
| `{listId}` | user list or fans group |
| `{labelId}` | post label |
| `{shortId}` | tracking link short id |
| `{postSlug}` | post |

## Counts

226 rows = 98 pages + 128 states; 156 optional; 5 phone variants; 3 dark variants; 520 distinct API paths.

## Creator routes in the plan

Addresses that send a creator elsewhere (measured in a gated session, 2026-12-25): `/`, `/lists`, `/my-profile` and its tabs, `/purchases`, `/search`, `/tracking-links`, `/settings/history`, `/settings/payment-methods` → `/profile`; `/analytics` → `/analytics/dashboard`; `/fans` → `/fans/subscribers`; `/settings` → `/settings/profile`; `/settings/general` → `/settings/notifications/email`; `/settings/promo-tools` → `/settings/promo-tools/referrals`; `/settings/earnings/payment-method`, `/settings/forms/w9` → `/settings/earnings/payout-method`; `/my-shout-outs` → `/my-shout-outs/settings`; `/settings/{account,earnings}/managed-accounts` → `/404`. `/settings/privacy/account-privacy` opens only by its link. An unknown address opens as a stranger's public profile.

Route paths are measured (router tables in the main and creator chunks). "What it is" is inferred from component and string names.

| route | what it is | plan |
|---|---|---|
| `/profile` | creator home: own posts, stories, scheduled and campaign sidebars | tracer; 38 states |
| `/profile/posts` | own profile tab | optional |
| `/profile/media` | own profile tab | optional |
| `/profile/audios` | own profile tab | optional |
| `/profile/gifs` | own profile tab | optional |
| `/profile/photos` | own profile tab | optional |
| `/profile/videos` | own profile tab | optional |
| `/photo-gallery` | profile photo albums | optional |
| `/scheduled-posts` | scheduled posts list | optional |
| `/audio-store` | own audio store | optional |
| `/store` | own video store | optional |
| `/messages` | inbox, no conversation open | tracer; 11 states |
| `/messages/w/{slug}` | the free chat between the two sandbox accounts; opened by its address, never from an inbox row | tracer; 24 states |
| `/mass-message-statistics` | mass message statistics | tracer; 4 states |
| `/schedule` | scheduled content calendar | page; 7 states |
| `/fans/subscribers` | subscribers; lists and followers sit beside it | page; 8 states |
| `/fans/{listId}` | one user list; the site has no /lists page for a creator | optional; 4 states |
| `/fans/followers` | followers | page; 1 states |
| `/manage-labels` | manage labels | page; 2 states |
| `/manage-labels/{labelId}` | manage labels / detail | optional |
| `/analytics/dashboard` | statistics dashboard | tracer; 6 states |
| `/analytics/subscriptions` | analytics / subscriptions | optional |
| `/analytics/campaigns` | analytics / campaigns | optional |
| `/analytics/video-store` | analytics / video store | optional |
| `/analytics/image-store` | analytics / image store | optional |
| `/analytics/audio-store` | analytics / audio store | optional |
| `/analytics/calls` | analytics / calls | optional |
| `/analytics/lives` | analytics / lives | optional |
| `/analytics/timeline-posts` | analytics / timeline posts | optional |
| `/analytics/shoutouts` | analytics / shoutouts | optional |
| `/analytics/referrals` | analytics / referrals | optional |
| `/analytics/downloads` | analytics / downloads | optional |
| `/tracking-links` | needs the account permission link_tracking; without it the site opens home | optional |
| `/profile/subscription-discounts` | promotional campaigns | page; 5 states |
| `/notifications` | not captured: whether reading the list clears the badge is not known; the mirror shows a not-yet page (reasons for every such page: `app/lib/loyalfans-mirror-not-captured.ts`, never on screen) | optional; 2 states |
| `/settings/promo-tools/referrals` | referrals | optional |
| `/tube-marketing` | marketing content | optional |
| `/payout` | commission page | optional |
| `/hashtags` | hashtags | optional; blank on the live site, so not published |
| `/media-feed` | media feed | optional |
| `/creators` | discover creators | optional |
| `/creators/popular` | top | optional |
| `/search` | only /search/<type> with a typed query is a page; the bare address opens home | optional |
| `/tutorials` | tutorials | optional |
| `/media-kit` | media kit | optional |
| `/media-kit/profile-photos` | media kit / profile photos | optional |
| `/{username}` | own profile page, as fans open it | page; 3 states |
| `/{username}/about` | public profile / about | optional |
| `/{username}/photos` | its list call has the name in the path, so it stays refused; the same grid is /profile/photos | optional |
| `/{username}/videos` | its list call has the name in the path, so it stays refused; the same grid is /profile/videos | optional |
| `/{username}/gallery` | public profile / gallery | optional |
| `/{username}/audio-store` | public profile / audio store | optional |
| `/{username}/post/{postSlug}` | own post | optional |
| `/settings/video-store` | video store | optional; 1 states |
| `/store/my-video` | store / my video | optional; blank on the live site, so not published |
| `/image-store` | image store | optional; 1 states |
| `/live-recorded-videos` | live recorded videos | optional |
| `/my-shout-outs/requests` | my shout outs / requests | optional |
| `/my-shout-outs/reviews` | my shout outs / reviews | optional |
| `/my-shout-outs/videos` | my shout outs / videos | optional |
| `/my-shout-outs/settings` | my shout outs / settings | optional |
| `/settings/stream` | Stream settings | optional |
| `/broadcast` | go-live setup; never press start, deny camera | optional |
| `/settings/profile` | settings / profile | page; 3 states |
| `/settings/account` | settings / account | page |
| `/settings/account/settings` | settings / account / settings | page |
| `/settings/account/security` | 2FA + password | page |
| `/settings/account/security/2fa` | settings / account / security / 2fa | page; 2 states |
| `/settings/account/security/password` | settings / account / security / password | page |
| `/settings/account/linked-accounts` | settings / account / linked accounts | optional |
| `/settings/account/delegated-account` | delegate access (max 20) | page; 1 states |
| `/settings/privacy/account-privacy` | opened by its link in the settings menu; by address the site opens home | page |
| `/settings/privacy/blocked-regions` | settings / privacy / blocked regions | optional |
| `/settings/privacy/release-forms` | settings / privacy / release forms | optional |
| `/settings/privacy/watermark` | settings / privacy / watermark | optional |
| `/settings/messages` | settings / messages | page |
| `/settings/messages/messages-settings` | settings / messages / messages settings | page |
| `/settings/messages/messages-prices` | settings / messages / messages prices | page |
| `/settings/messages/message-price-rules` | settings / messages / message price rules | page; 1 states |
| `/settings/messages/individual-prices` | settings / messages / individual prices | page; 1 states |
| `/settings/messages/messages-automation` | settings / messages / messages automation | page; 2 states |
| `/settings/earnings` | settings / earnings | page |
| `/settings/earnings/summary` | settings / earnings / summary | page |
| `/settings/earnings/statements` | settings / earnings / statements | page; 2 states |
| `/settings/earnings/payout-status` | settings / earnings / payout status | page |
| `/settings/earnings/payout-method` | masked payout details; never press reveal | page |
| `/settings/forms/w8ben` | tax form; owner fills nothing, never saved with values | optional |
| `/settings/notifications/email` | settings / notifications / email | page |
| `/settings/notifications/internal` | settings / notifications / internal | page |
| `/settings/notifications/push` | settings / notifications / push | page |
| `/settings/display` | settings / display | page |
| `/settings/audio-store` | settings / audio store | optional |
| `/settings/store/general` | video store settings | optional |
| `/settings/store/discounts/fans` | settings / store / discounts / fans | optional |
| `/settings/store/discounts/global` | settings / store / discounts / global | optional |
| `/settings/store/discounts/videos` | settings / store / discounts / videos | optional |
| `/settings/video-store/general` | video store settings | optional |
| `/settings/video-store/discounts` | video store discounts | optional |

Out of scope: `login`, `register`, `auth/*`, `reset`, `social-authentication*`, `account-confirmation*`, `confirmation/under-manage`, `reactivate-account`, `newsletter/*`, `oauth/:token`, `social/twitter/callback`, `set-payout-method`, `setup*`, `application`, `away`, `redirect`, legal pages, the studio area (`studio/*`), and fan-only pages (`saved`, `wallet/gift-card`, `watch/:modelId`, `fan/:slug`, `stream`).

## API endpoints by feature

Measured path strings, version prefix kept, `/api/` dropped. `{x}` is a value built at run time. The verb is the call the client makes; POST does not mean write here. A few paths are built in pieces and miss from the verb scan; `v2/fs/list` (vault listing) is the one that matters.

**Identity, session, login** (34)

- GET: `v1/auth/user/me`, `v1/guest/model/{x}/about`, `v2/auth/confirm/email-change/{x}`, `v2/auth/confirm/recovery-email-change/{x}`, `v2/setup`, `v2/setup/account-sync`
- POST: `v1/auth/confirm`, `v1/auth/login-token`, `v1/auth/refresh-token`, `v1/auth/resend-confirmation`, `v1/auth/reset`, `v1/auth/social/auth-attempt`, `v1/auth/social/google`, `v1/auth/social/google/register`, `v1/auth/social/twitter`, `v1/auth/social/twitter/auth-attempt`, `v1/auth/user/magazine-sso`, `v1/logout`, `v2/auth/confirm/sync/get`, `v2/auth/confirm/sync/post`, `v2/auth/legacy/oauth`, `v2/auth/lj/account-sync/performer`, `v2/auth/lj/account-sync/performer/link`, `v2/auth/lj/account-sync/studio`, `v2/auth/lj/account-sync/studio/link`, `v2/auth/login`, `v2/auth/register`, `v2/auth/under-management/action`, `v2/auth/under-management/get-invite`, `v2/guest/tracking-links/touch`, `v2/profile/me`, `v2/setup/account-sync`, `v2/setup/member`, `v2/setup/{x}`, `v2/system-status`

**Messages, mass, automations, message prices** (47)

- GET: `v1/messages/mark-conversation/`, `v1/messages/mark-conversations-as-read/read`, `v1/messages/unread`, `v1/messages/unread/counter`, `v1/messages/with/`, `v2/messages/automations`, `v2/messages/automations/available-rules`, `v2/messages/automations/{x}`, `v2/messages/gallery/`, `v2/messages/get-message/{x}/{x}`, `v2/nl2sql/smart-segments/recent`, `v2/nl2sql/smart-segments/search`, `v2/nl2sql/smart-segments/top-fans`, `v2/settings/message-prices`, `v2/settings/message-pricing/rules`, `v2/settings/message-pricing/rules/groups`, `v2/settings/messages`, `v2/settings/prices`
- POST: `v2/PM/list`, `v2/PM/list/partner/{x}`, `v2/messages`, `v2/messages/automations/create-bundle`, `v2/messages/automations/delete`, `v2/messages/automations/edit-bundle`, `v2/messages/automations/set-active`, `v2/messages/buy`, `v2/messages/conversation/theme`, `v2/messages/mass-message/bundle`, `v2/messages/mass-message/stats`, `v2/messages/mass-message/stats/bump-messages`, `v2/messages/mass-message/stats/receivers`, `v2/messages/mass-message/unsend`, `v2/messages/mass-message/update-scheduled/bundle`, `v2/messages/mass-messages/users-list`, `v2/messages/message-prices`, `v2/messages/message-pricing`, `v2/messages/react`, `v2/messages/send-message`, `v2/messages/upload/media/audio`, `v2/nl2sql/smart-segments/get-users`, `v2/nl2sql/smart-segments/suggestion`, `v2/settings/message-prices`, `v2/settings/message-pricing/individual`, `v2/settings/message-pricing/individual/list`, `v2/settings/message-pricing/rules/set`, `v2/settings/message-pricing/rules/set-priority`, `v2/settings/messages`, `v2/settings/prices`
- DELETE: `v1/messages/delete-conversation/`, `v2/settings/message-pricing/rules/{x}`

**Fans, friends, lists, notes, blocking** (44)

- GET: `v2/friendship/cancel-friend-request/`, `v2/friendship/cancel-friend-request/{x}`, `v2/friendship/confirm-friend-request/`, `v2/friendship/confirm-friend-request/{x}`, `v2/friendship/follow/`, `v2/friendship/reject-friend-request/`, `v2/friendship/reject-friend-request/{x}`, `v2/friendship/request/`, `v2/friendship/status/{x}`, `v2/user-lists/ordering`
- POST: `v1/friends`, `v1/friends/counters`, `v1/friends/follow`, `v1/friends/get-friend`, `v1/friends/groups`, `v1/friends/online`, `v1/friends/recent`, `v1/friends/remove`, `v1/friends/unfollow`, `v1/friendship-requests`, `v1/privacy/general/block-user`, `v1/privacy/general/unblock-user`, `v1/search`, `v1/search/chat-room/navigation`, `v1/search/get-model-instance`, `v1/search/get-model-static-instance`, `v1/search/get-top-hashtags`, `v2/followers`, `v2/friends`, `v2/private-notes/get`, `v2/private-notes/save`, `v2/search/influencers`, `v2/search/recommended`, `v2/suggestions`, `v2/user-lists`, `v2/user-lists/clear`, `v2/user-lists/create`, `v2/user-lists/delete`, `v2/user-lists/friends`, `v2/user-lists/ordering`, `v2/user-lists/pin`, `v2/user-lists/update`, `v2/user-lists/users`, `v2/user-lists/users/add`, `v2/user-lists/users/remove`

**Vault (Media Cloud) and uploads** (33)

- GET: `v1/gallery`, `v1/gallery/album/profile-photos`, `v1/gallery/album/{x}`, `v1/gallery/get-image/{x}`
- POST: `v1/gallery/album/create`, `v1/gallery/album/profile-photos/add-photo`, `v1/gallery/album/{x}/add-photos`, `v1/gallery/album/{x}/update-title`, `v1/gallery/photo/set/album-cover`, `v1/gallery/photo/set/profile-photo`, `v1/upload`, `v1/upload/audio`, `v1/upload/base64`, `v1/upload/image-message`, `v1/upload/video-message`, `v2/fs/make-folder`, `v2/fs/move`, `v2/fs/remove`, `v2/fs/rename`, `v2/fs/upload`, `v2/mediakit`, `v2/upload/audio/process`, `v2/upload/audio/process/status`, `v2/upload/gif/encode/data`, `v2/upload/gif/fs/encode/data`, `v2/upload/image/preview`, `v2/upload/image/process`, `v2/upload/video/adt/duration`, `v2/upload/video/encode/data`, `v2/upload/video/encode/data/status`, `v2/upload/video/fs/encode/data`, `v2/upload/video/scheduled-mm/encode/data`
- DELETE: `v1/gallery`, `v1/gallery/photos`

**Money, prices, analytics** (43)

- GET: `v2/settings/subscription/tiers`, `v2/subscriptions/bundles/available-periods`
- POST: `v1/balance`, `v1/funds/invoice`, `v1/funds/offline-tip`, `v1/funds/offline-tip/configuration`, `v1/funds/payments-history`, `v1/funds/tip`, `v1/funds/transaction-history/list`, `v1/funds/transactions-history/list`, `v1/funds/transactions-summary`, `v2/analytics`, `v2/analytics/reports`, `v2/analytics/reports/download`, `v2/analytics/reports/export`, `v2/analytics/reports/list`, `v2/analytics/update-dashboard`, `v2/funds/earnings/months`, `v2/funds/earnings/summary`, `v2/funds/transactions-history/list`, `v2/funds/transactions-summary`, `v2/purchases`, `v2/purchases/batch-actions/favorite`, `v2/purchases/batch-actions/label/add`, `v2/purchases/batch-actions/label/remove`, `v2/purchases/favorites`, `v2/purchases/labels`, `v2/purchases/labels/add`, `v2/purchases/labels/create`, `v2/purchases/labels/delete`, `v2/purchases/labels/remove`, `v2/settings/income-statistics/subscribers`, `v2/settings/subscription/tiers/create`, `v2/settings/subscription/tiers/delete`, `v2/settings/subscription/tiers/edit`, `v2/settings/subscriptions`, `v2/subscriptions-campaigns`, `v2/subscriptions-campaigns/create`, `v2/subscriptions-campaigns/redeemers`, `v2/subscriptions-campaigns/stop`, `v2/subscriptions/bundles/create`, `v2/subscriptions/bundles/delete`, `v2/subscriptions/bundles/list`

**Posts, stories, schedule, labels** (76)

- GET: `v1/social/get-object/`, `v1/social/post/`, `v1/social/post/{x}`, `v2/bookmarks`, `v2/bookmarks/categories-configuration`, `v2/social/timeline/`, `v2/timeline/label/configuration`
- POST: `v1/comments`, `v1/comments/add-comment`, `v1/comments/delete-comment`, `v1/comments/edit-comment`, `v1/post/create-post`, `v1/post/create-post/video`, `v1/post/delete-post`, `v1/post/edit-post`, `v1/post/edit-post/compliant`, `v1/post/edit-post/get-post`, `v1/post/edit-post/tags-release-forms`, `v1/scheduled-posts`, `v1/scheduled-posts/delete-post`, `v1/scheduled-posts/post-scheduled-post`, `v1/social/get-tippers/`, `v1/social/object/revenue/`, `v1/timeline`, `v2/bookmarks/bookmark`, `v2/bookmarks/categories`, `v2/bookmarks/categories-configuration/update`, `v2/bookmarks/categories/clear`, `v2/bookmarks/categories/delete`, `v2/bookmarks/categories/save`, `v2/bookmarks/categories/update`, `v2/bookmarks/set-category`, `v2/hashtags/details`, `v2/hashtags/list`, `v2/hashtags/suggestions`, `v2/polls/vote`, `v2/polls/voters`, `v2/post/set-pinned`, `v2/posts/person-tags/message/update-tag-release-form`, `v2/posts/person-tags/release-forms/create`, `v2/posts/person-tags/release-forms/list`, `v2/posts/person-tags/release-forms/rename`, `v2/posts/person-tags/tagged-creators/list`, `v2/scheduled-events`, `v2/scheduled-events/delete`, `v2/scheduled-events/event`, `v2/scheduled-events/future`, `v2/scheduled-events/list`, `v2/scheduled-events/post-now`, `v2/social/feed`, `v2/social/photos`, `v2/social/photos/`, `v2/social/recent-media/{x}`, `v2/social/videos`, `v2/social/videos/`, `v2/stories`, `v2/stories/archive`, `v2/stories/buy`, `v2/stories/create`, `v2/stories/create/video`, `v2/stories/delete`, `v2/stories/highlights`, `v2/stories/highlights/create`, `v2/stories/highlights/delete`, `v2/stories/highlights/update`, `v2/stories/history`, `v2/stories/react`, `v2/stories/view`, `v2/stories/viewers/list`, `v2/timeline/label`, `v2/timeline/label/add-to-post`, `v2/timeline/label/clear`, `v2/timeline/label/configuration`, `v2/timeline/label/delete`, `v2/timeline/label/list`, `v2/timeline/label/remove-from-post`, `v2/timeline/label/update`

**Tracking links, referrals, promotion** (13)

- GET: `v2/marketing-content/categories`, `v2/marketing-content/get-video/{x}`, `v2/marketing-content/show/{x}/{x}`, `v2/syndication/profile`
- POST: `v2/marketing-content/conversions`, `v2/marketing-content/create/video`, `v2/marketing-content/delete`, `v2/marketing-content/list`, `v2/marketing-content/statistics`, `v2/marketing-content/update`, `v2/syndication/profile`, `v2/syndication/profile/{x}`, `v2/syndication/videos/{x}/opt-in`, `v2/syndication/videos/{x}/opt-out`

**Delegate and studio** (32)

- GET: `v1/studio/model-management/application/{x}`, `v2/application`, `v2/application/idv/session`, `v2/application/idv/status`
- POST: `v1/studio/earnings`, `v1/studio/earnings/model`, `v1/studio/earnings/model/transactions`, `v1/studio/model-management`, `v1/studio/model-management/create`, `v1/studio/model-management/create/idv/session`, `v1/studio/model-management/create/idv/status`, `v1/studio/model-management/creator/set-suspension-status/{x}`, `v1/studio/model-management/documents`, `v1/studio/model-management/identification`, `v1/studio/model-management/invite`, `v1/studio/model-management/login-model`, `v1/studio/model-management/profile`, `v1/studio/model-management/release-model`, `v1/studio/payments`, `v1/studio/payments/invoice`, `v1/studio/payments/sessions`, `v2/delegate/approve`, `v2/delegate/get-delegated`, `v2/delegate/get-delegated-to`, `v2/delegate/login`, `v2/delegate/remove`, `v2/delegate/search-users`, `v2/delegate/set`
- PUT: `v2/application/contact-info`, `v2/application/documents`, `v2/application/profile`, `v2/application/supplement`

**Notifications and settings** (68)

- GET: `v1/settings`, `v2/settings/account`, `v2/settings/audios-store`, `v2/settings/display`, `v2/settings/email-notifications`, `v2/settings/notifications`, `v2/settings/payout-method/idv/session`, `v2/settings/payout-method/idv/status`, `v2/settings/payout-methods/w8-data`, `v2/settings/payout-methods/w9-data`, `v2/settings/privacy`, `v2/settings/privacy/blocked-{x}`, `v2/settings/privacy/watermark`, `v2/settings/trial-days-coupons`, `v2/settings/videos-store`
- POST: `v1/notifications/counter`, `v1/settings/promo-tools`, `v1/settings/promo-tools/update-twitter`, `v1/settings/referrals`, `v1/settings/security/social-accounts`, `v1/settings/security/social-accounts/google/disconnect`, `v1/settings/security/social-accounts/google/get-redirect`, `v1/settings/security/social-accounts/google/sign-up`, `v1/settings/security/social-accounts/twitter/disconnect`, `v1/settings/security/social-accounts/twitter/get-redirect`, `v1/settings/security/social-accounts/twitter/sign-up`, `v1/settings/user-mentions`, `v2/features-tips-notifications/global/dismiss`, `v2/features-tips-notifications/messages-automation/dismiss`, `v2/features-tips-notifications/should-show`, `v2/features-tips-notifications/should-show/dismiss`, `v2/settings/accept-terms`, `v2/settings/account/email`, `v2/settings/account/password`, `v2/settings/account/recovery-email`, `v2/settings/audios-store`, `v2/settings/audios-store/allow-download`, `v2/settings/audios-store/mass-action/allow-download`, `v2/settings/deactivate-account`, `v2/settings/delete-account-pre-request`, `v2/settings/delete-account-request`, `v2/settings/display`, `v2/settings/email-notifications`, `v2/settings/newsletter-subscription`, `v2/settings/notifications`, `v2/settings/payout-method/abandon`, `v2/settings/payout-method/authorize`, `v2/settings/payout-method/authorize/verify`, `v2/settings/payout-method/get`, `v2/settings/payout-method/reveal`, `v2/settings/payout-method/reveal/authorize`, `v2/settings/payout-method/set`, `v2/settings/payout-method/status`, `v2/settings/payout-method/submit`, `v2/settings/payout-methods/w8-data`, `v2/settings/payout-methods/w9-data`, `v2/settings/privacy`, `v2/settings/privacy/blocked-{x}`, `v2/settings/privacy/watermark`, `v2/settings/push-notifications/get`, `v2/settings/push-notifications/init`, `v2/settings/push-notifications/set`, `v2/settings/reactivate-account`, `v2/settings/security/2fa`, `v2/settings/security/2fa/email/initialize`, `v2/settings/security/2fa/email/verify`, `v2/settings/security/2fa/set-default`, `v2/settings/security/2fa/sms/initialize`, `v2/settings/security/2fa/sms/verify`, `v2/settings/security/2fa/totp/initialize`, `v2/settings/security/2fa/totp/verify`, `v2/settings/security/2fa/{x}/remove`, `v2/settings/set-subscription-status`, `v2/settings/set/subscription-price/pre-check`, `v2/settings/trial-days-coupons/create`, `v2/settings/videos-store`, `v2/settings/videos-store/allow-download`, `v2/settings/videos-store/mass-action/allow-download`

**Everything else** (129)

- GET: `v1/blocked-users/`, `v1/chat-room/tips-menu`, `v1/chat/history/`, `v1/countries`, `v1/countries/checkout`, `v1/newsfeed`, `v1/profile/tmdb/movie`, `v1/profile/tmdb/tv`, `v1/sign/campaign`, `v2/age-verification`, `v2/age-verification/session/incode`, `v2/age-verification/session/yoti/{x}`, `v2/away`, `v2/buy/checkout`, `v2/cards`, `v2/live-videos`, `v2/newsfeed/private-gallery`, `v2/newsfeed/purchased`, `v2/profile`, `v2/profile/can-become-model`, `v2/profile/{x}/{x}`, `v2/reaction/{x}/list`, `v2/report`, `v2/shoutouts/get-configs`, `v2/shoutouts/get-shoutout/`
- POST: `v1/chat-room/block-list`, `v1/chat-room/block-member`, `v1/chat-room/session/check`, `v1/chat-room/session/invite`, `v1/chat-room/session/revert/invite`, `v1/chat-room/snapchat`, `v1/chat-room/tips-menu`, `v1/chat-room/unblock-member`, `v1/chat/lovense/mtoken`, `v1/chat/performer`, `v1/chat/toy/set-state`, `v1/cover/delete`, `v1/cover/set`, `v1/cover/update`, `v1/crawl`, `v1/deposit/get-redirection`, `v1/deposit/one-time-token`, `v1/device/tokens/clear`, `v1/foreign/user`, `v1/foreign/user/gallery`, `v1/foreign/user/gallery/album`, `v1/foreign/user/gallery/album/profile-photos`, `v1/pre-booked-shows`, `v1/profile`, `v1/profile/social-block-friend`, `v1/profile/social-unblock-friend`, `v1/recommended-videos`, `v1/report`, `v1/report/live-video`, `v1/report/message`, `v1/sign/campaign`, `v1/sign/refer`, `v1/sign/validate-voucher`, `v1/subscribers/unsubscribe`, `v1/subscribers/verify`, `v1/traffic/sign`, `v1/view-video`, `v2/advanced-search`, `v2/advanced-search/suggestions`, `v2/advanced-search/top`, `v2/age-verification/session`, `v2/audios-store`, `v2/buy/local-payment-method`, `v2/buy/packages`, `v2/cards/delete`, `v2/cards/local-payment-method/delete`, `v2/charge`, `v2/charge/inovio/3ds`, `v2/charge/inovio/3ds-subscribe`, `v2/charge/inovio/{x}`, `v2/charge/local-payment/shoutouts`, `v2/charge/local-payment/{x}`, `v2/charge/save-card`, `v2/charge/shoutout`, `v2/charge/subscribe`, `v2/charge/wallet/subscribe`, `v2/creators`, `v2/creators/categories`, `v2/creators/instance`, `v2/creators/shoutouts`, `v2/discounts/subscriptions/create`, `v2/download`, `v2/ecommerce-engine/buy`, `v2/ecommerce-engine/buy-pre-check`, `v2/follow`, `v2/images-store`, `v2/my-images-store`, `v2/live-videos/delete`, `v2/managed-creator/confirm`, `v2/managed-creators`, `v2/managed-creators/payment-split/update`, `v2/managed-creators/stats/creator/payments-history`, `v2/managed-creators/stats/creator/transactions-summary`, `v2/managed-creators/stats/summary`, `v2/newsfeed/photos`, `v2/newsfeed/purchased/photos`, `v2/newsfeed/purchased/videos`, `v2/newsfeed/store`, `v2/newsfeed/videos`, `v2/profile/change-account-type`, `v2/profile/keywords`, `v2/profile/nickname/exists`, `v2/profile/properties`, `v2/profile/username/exists`, `v2/reaction`, `v2/rename-user`, `v2/shoutouts-requests`, `v2/shoutouts-requests/videos`, `v2/shoutouts/3ds`, `v2/shoutouts/action`, `v2/shoutouts/enable`, `v2/shoutouts/get-model-configs`, `v2/shoutouts/get-model-reviews`, `v2/shoutouts/get-model-shoutouts`, `v2/shoutouts/requests`, `v2/shoutouts/review`, `v2/shoutouts/reviews`, `v2/shoutouts/set-public`, `v2/shoutouts/showcase-video/upload`, `v2/shoutouts/update-configs`, `v2/shoutouts/upload`, `v2/shoutouts/videos`, `v2/video-call/price`, `v2/video-call/status`, `v2/videos-store`, `v2/videos-store/bookmark`
- DELETE: `v2/profile/keywords/{x}`

## Read-POST evidence

A POST is listed in `sites.LOYALFANS.read_posts` only after its own halt, by exact host and path. Host is always `www.loyalfans.com`. "Fan ok" / "creator ok" = a gated session on that account passed it.

A path with several body shapes is listed only when every call site of that exact path is a read; its row names each site with its fields. No field may mark, view, change or start anything. The one named exception is `/api/v2/user-lists`. The list holds for the build in the table head only: a session starts with a build check and stops when it differs.

| path | body | call site (build 4.5.1-20261223152723) | halted | verdict | why | fan ok | creator ok |
|---|---|---|---|---|---|---|---|
| `/api/v2/system-status` | `{}`, no fields | `chunk-DC-TFuNY.js:615975`, `chunk-DC-TFuNY.js:614526` | 2026-12-25 04:33Z, fan | read | Sends nothing about the account, its presence or a chat. The answer holds the up/down state of the chat and streaming services; the page shows a maintenance box or hides the chat. | yes | yes |
| `/api/v2/delegate/get-delegated-to` | `{}`, no fields | `chunk-AZvClgRB.js:70558`, `chunk-BMr5ziBD.js:91386`, `chunk-DCqhM5G02.js:11113`, `chunk-DCqhM5G02.js:12192`, `chunk-Dm5cyQiS2.js:27734`, `chunk-Dm5cyQiS2.js:67466` | 2026-12-25 04:44Z, fan | read | Empty body. The answer's `users` only fills the "switch account" list in the menu. Switching itself is `delegate/login`, a different path that stays refused. | yes | yes |
| `/api/v2/suggestions` | `{chunk, promotional}` | `chunk-BE5mMOpM.js:75298`, `chunk-BE5mMOpM.js:78239` | 2026-12-25 04:47Z, fan | read | Sends a chunk size. The answer is only drawn as suggested creators. | yes | no |
| `/api/v2/stories/highlights` | `{page, limit, slug}` | `chunk-C4vE2n2M2.js:2381`, `chunk-C4vE2n2M2.js:47325` | 2026-12-25 04:48Z, creator | read | Sends page, limit and slug. The answer is only drawn as the highlights row. | yes | yes |
| `/api/v2/scheduled-events/future` | `{limit}` | `chunk-0XFWSbmL2.js:673`, `chunk-Dbd3iI1Z.js:3371194` | 2026-12-25 04:49Z, creator | read | Sends a limit. The answer is only drawn in the scheduled-content sidebar. | no | yes |
| `/api/v2/subscriptions-campaigns` | `{page, sort, dir}` | `chunk-B1Ais3Vu2.js:1894`, `chunk-Dbd3iI1Z.js:3357666` | 2026-12-25 04:49Z, creator | read | Sends page and sort order. The answer is only drawn in the campaign sidebar; create and stop are other paths. | no | yes |
| `/api/v2/settings/security/2fa` | `{}`, no fields | `chunk-CkLuNcMU.js:6788`, `chunk-AZvClgRB.js:236360` | 2026-12-25 05:01Z, fan | read | Empty body. The answer only shows which methods are on. No code is sent; setting one up uses other paths. | yes | yes |
| `/api/v1/settings/security/social-accounts` | `{}`, no fields | `chunk-AZvClgRB.js:116651`, `chunk-AZvClgRB.js:124328` | 2026-12-25 05:03Z, fan | read | Empty body. The answer only fills the linked-accounts list. | yes | yes |
| `/api/v2/delegate/get-delegated` | `{}`, no fields | `chunk-AZvClgRB.js:70477`, `chunk-AZvClgRB.js:74414`, `chunk-AZvClgRB.js:93571`, `chunk-BMr5ziBD.js:90943` | 2026-12-25 05:04Z, fan | read | Empty body. The answer only fills the list of helpers; set, approve and remove are other paths. | yes | yes |
| `/api/v2/stories` | see call sites | chunk-Dbd3iI1Z.js:3404549 {slug}: my stories list on open; chunk-CiU1aEQ0.js:74319 {slug}: click on an avatar ring; chunk-hMC9VGvQ.js:7970 {page, limit}: stories row on home, and its scroll | 2026-12-25 04:47Z, fan | read | Sends a page or a slug. The list is only drawn; playing and played marks are local. | yes | yes |
| `/api/v1/timeline` | see call sites | chunk-BDTO5OrK2.js:11234 {limit, page_token}: home list; chunk-B6hKc9bh2.js:11300 {limit, q, photo, page_token, page}: my photos; chunk-Dllj8OhG.js:12361 {limit, q, video, page_token, page}: my videos; chunk-CzlRItIU:5832 {limit, timeline_label_id, timeline_label_option, q, page_token}: label page and its add-posts picker | 2026-12-25 04:48Z, creator | read | Sends filters and a page token. The answer is only drawn as the list of own posts. | no | yes |
| `/api/v2/posts/person-tags/release-forms/list` | `{page, limit, search_term}` | `chunk-D3TYR3T92.js:1374`, `chunk-DOkZCtD9.js:184218`, `chunk-DO1OAs452.js:47484` | 2026-12-25 05:08Z, creator | read | Sends paging and search. The answer only fills the form list. | no | yes |
| `/api/v2/settings/message-pricing/individual/list` | `{limit, page, search_term}` | `chunk-CkLuNcMU.js:6227`, `chunk-DJd3MYYz2.js:124239` | 2026-12-25 05:11Z, creator | read | Sends paging and search. The answer only fills the price table. | no | yes |
| `/api/v2/funds/earnings/months` | see call sites | chunk-Cjkl5vVW.js:95445 {}: earnings page; chunk-Cjkl5vVW.js:62855 {date_from, date_to, type, withCalendarAddons}: statements page date ranges | 2026-12-25 05:14Z, creator | read | Empty body or dates. The answer only fills the month picker and labels. | no | yes |
| `/api/v2/funds/earnings/summary` | `{date_from, date_to}` | `chunk-CkLuNcMU.js:1125`, `chunk-Cjkl5vVW.js:96266` | 2026-12-25 05:14Z, creator | read | Sends dates. The answer only draws the summary. | no | yes |
| `/api/v2/funds/transactions-history/list` | see call sites | chunk-Cjkl5vVW.js:62453 {page, limit, date_from, date_to, withCalendarAddons, type}: statements page; chunk-PqLSxBoK.js:99674 {page, limit, date_from, date_to, member_uid, timezone}: one fan's spend box | 2026-12-25 05:15Z, creator | read | Sends dates, type and paging. The answer only fills the table. | no | yes |
| `/api/v1/funds/payments-history` | `{}`, no fields | `chunk-CkLuNcMU.js:1204`, `chunk-Cjkl5vVW.js:37585`, `chunk-DmqllopA.js:11566` | 2026-12-25 05:16Z, creator | read | Empty body. The answer only fills the payout list. | no | yes |
| `/api/v2/settings/payout-method/status` | `{}`, no fields | `chunk-1NaJ5KzH.js:65751`, `chunk-Cjkl5vVW.js:16430`, `chunk-D7k2otle2.js:13516` | 2026-12-25 05:17Z, creator | read | Empty body. The answer only shows which payout method is set; changing or revealing it uses other paths. | no | yes |
| `/api/v1/funds/transaction-history/list` | `{page, limit, date_from, date_to}` | `chunk-CkLuNcMU.js:2649`, `chunk-Bj56cu9f2.js:11127` | 2026-12-25 05:20Z, fan | read | Sends dates and paging. The answer only fills the table. | yes | no |
| `/api/v1/settings/referrals` | `{page, limit}` | `chunk-D-7DAbpI.js:7651`, `chunk-D-7DAbpI.js:15392` | 2026-12-25 05:24Z, creator | read | Sends paging. The answer only fills the referral table. | no | yes |
| `/api/v2/messages` | see call sites | chunk-CnDR2TeI.js:426232 {limit, page_token, user_list_id, search_term, and true for a picked filter: all, without_reply, unseen, followers, subscribers_active, subscribers_canceled, subscribers_expired}: inbox list; chunk-CnDR2TeI.js:425063 {user_uid}: one row again after a socket delete; chunk-CnDR2TeI.js:428907 {user_uid}: one row after a socket message; chunk-CnDR2TeI.js:429683 {}: list after a socket message; chunk-wkrJjqAg.js:15146 no body: header dropdown | 2026-12-25 05:36Z, fan | read | The inbox list. Sends limit, page token, list id, search text, or one partner's uid. Measured before (RECIPES.md): the list call leaves unread counts as they were. | yes | yes |
| `/api/v2/messages/mass-message/stats` | `{page}` | `chunk-DpFa69BS.js:5962`, `chunk-B3RW02wR.js:57989` | 2026-12-25 05:37Z, fan | read | Sends a page number. The answer only fills the statistics table. | yes | yes |
| `/api/v2/scheduled-events` | `{month, year, timezone, type}` | `chunk-0XFWSbmL2.js:259`, `chunk-OtfgC6Ox2.js:167894` | 2026-12-25 05:38Z, creator | read | Sends month, year, time zone and type. The answer only fills the calendar. | no | yes |
| `/api/v2/scheduled-events/list` | `{eventDay, timezone, type, page, limit}` | `chunk-0XFWSbmL2.js:338`, `chunk-OtfgC6Ox2.js:168253` | 2026-12-25 05:39Z, creator | read | Sends a day, time zone, type and paging. The answer only fills the day list. | no | yes |
| `/api/v2/user-lists` | see call sites | chunk-DC-TFuNY.js:619218 {limit, covers_limit}: lists page on open; chunk-DC-TFuNY.js:623387 {limit}: list picker on open; chunk-CkxoMlF0.js:2058 {page, search_term, limit}: list panel, first page and search; chunk-CkxoMlF0.js:3514 {page, limit}: list panel, next page; **EXCEPTION chunk-DC-TFuNY.js:620656 {limit, reset_cache, covers_limit}: runs after a finished list, fan or block change**; **EXCEPTION chunk-CkxoMlF0.js:3962 {page, limit, reset_cache}: runs after a removal, an add or a block, and can run before the server answers or after it refuses** | 2026-12-25 06:13Z, creator | read | Named exception (lead, 2026-12-25). Four call sites send paging, search text or a cover count and only draw the lists. The two marked sites also send `reset_cache`, which makes the server re-read its covers. 620656 runs after a finished list, fan or block change; 3962 can run before the server answers a change or after it refuses one. Every sender of both starts with a click (tick, untick, confirm, unblock, discount change); none runs on load, focus or a timer, and the capture makes none of those clicks. `reset_cache` is not visible in a session (the gate logs no bodies), so the number of calls was watched: one per page or picker opened. No child path comes in with it. | yes | yes |
| `/api/v2/user-lists/users` | `{id, page, limit, search_term, dir, sort, discount_status, subscription_status, type}` | `chunk-CVbjx4tB2.js:1483`, `chunk-PqLSxBoK.js:7283`, `chunk-DTSDV1RE2.js:83407` | 2026-12-25 06:13Z, creator | read | Sends a list id, paging and filters. The answer only fills the member table. | yes | yes |
| `/api/v2/timeline/label/list` | `{page, limit, search_term, with_covers, covers_limit, slug}` | `chunk-DOkZCtD9.js:83878` | 2026-12-25 06:18Z, creator | read | Sends paging, search and the own slug. The answer only fills the label list. | no | yes |
| `/api/v2/analytics` | `{widgets}` | `chunk-6AfOH4GK.js:158293` | 2026-12-25 06:19Z, creator | read | Sends widget names. The answer only draws the dashboard; saving the layout is another path. | no | yes |
| `/api/v2/marketing-content/list` | `{page, limit, orderBy, sort}` | `chunk-D-_MaGzy.js:2898`, `chunk-B7laNmcK.js:85436` | 2026-12-25 06:21Z, creator | read | Sends paging and sort. The answer only fills the video table. | no | yes |
| `/api/v2/purchases` | `{group_by, source, type, favorite, labels, search_term, page}` | `chunk-DX5COUpQ2.js:23067`, `chunk-DX5COUpQ2.js:142719` | 2026-12-25 06:23Z, fan | read | Sends filters and paging. The answer only fills the purchase list. | yes | no |
| `/api/v2/purchases/labels` | `{search_term, page, limit}` | `chunk-DX5COUpQ2.js:23378`, `chunk-DX5COUpQ2.js:144169` | 2026-12-25 06:23Z, fan | read | Sends paging and search. The answer only fills the label filter. | yes | no |
| `/api/v2/social/feed` | `{tags, page_token}` | `chunk-DpyQEh4j.js:254`, `chunk-BdGLqL9Z.js:5560` | 2026-12-25 06:24Z, fan | read | Sends tags and a page token. The answer only fills the feed. | yes | yes |
| `/api/v2/creators` | `{target, limit, online, page_token}` | `chunk-DcMSBZLl.js:1142`, `chunk-zA1LAQSs.js:1401`, `chunk-DWuPGfU3.js:22252` | 2026-12-25 06:25Z, fan | read | Sends a category, limit and page token. The answer only fills the creator rows. | yes | yes |
| `/api/v2/advanced-search/top` | `{q, limit, object_type}` | `chunk-DCqhM5G02.js:2351`, `chunk-BKDkLIV1.js:59149` | 2026-12-25 06:26Z, fan | read | Sends the search text and a fixed limit. The answer only fills the top results; the bundle has no saved or recent searches. | yes | yes |
| `/api/v2/newsfeed/photos` | `{limit, q, page, photo, page_token}` | `chunk-CrXF_n7r.js:5226`, `chunk-CrXF_n7r.js:10977` | 2026-12-25 06:32Z, fan | read | Sends filters and paging. The answer only fills the photo grid. | yes | no |
| `/api/v2/newsfeed/videos` | `{limit, q, page, video, page_token}` | `chunk-idUUuHVY.js:5216`, `chunk-idUUuHVY.js:11573` | 2026-12-25 06:33Z, fan | read | Sends filters and paging. The answer only fills the video grid. | yes | no |
| `/api/v2/shoutouts-requests` | `{page, status}` | `chunk-DwIuYP1d2.js:2567`, `chunk-Kav8tBJK.js:10547` | 2026-12-25 06:35Z, fan | read | Sends page and status. The answer only fills the request table. | yes | no |
| `/api/v2/my-images-store` | `{page, limit}` | `chunk-Dh5wyd-M2.js:2675` | 2026-12-25 06:38Z, creator | read | Sends paging. The answer only fills the own image store list. | no | yes |
| `/api/v2/analytics/reports` | `{report, type}` | `chunk-6AfOH4GK.js:14628`, `chunk-6AfOH4GK.js:14786`, `chunk-6AfOH4GK.js:15070`, `chunk-6AfOH4GK.js:15243`, `chunk-6AfOH4GK.js:89368`, `chunk-6AfOH4GK.js:89526`, `chunk-6AfOH4GK.js:89810`, `chunk-6AfOH4GK.js:89983`, `chunk-6AfOH4GK.js:126628`, `chunk-6AfOH4GK.js:126769`, `chunk-6AfOH4GK.js:322351`, `chunk-6AfOH4GK.js:322488`, `chunk-6AfOH4GK.js:322758`, `chunk-6AfOH4GK.js:322928`, `chunk-6AfOH4GK.js:355841`, `chunk-6AfOH4GK.js:355990`, `chunk-6AfOH4GK.js:370878`, `chunk-6AfOH4GK.js:371015`, `chunk-6AfOH4GK.js:404936`, `chunk-6AfOH4GK.js:405106`, `chunk-6AfOH4GK.js:405406`, `chunk-6AfOH4GK.js:405555`, `chunk-6AfOH4GK.js:446726`, `chunk-6AfOH4GK.js:446876`, `chunk-6AfOH4GK.js:464938` | 2026-12-25 06:46Z, creator | read | Sends a report config. The answer only draws the chart; `export` and `update-dashboard` are other paths. | no | yes |
| `/api/v2/analytics/reports/list` | `{limit, page}` | `chunk-6AfOH4GK.js:305877` | 2026-12-25 06:52Z, creator | read | Sends paging. The answer only lists past downloads. | no | yes |
| `/api/v1/foreign/user/gallery` | `{slug, limit, page_token}` | `chunk-CYE0enx72.js:1066`, `chunk-CEhxDZ9F.js:30242` | 2026-12-25 06:53Z, fan | read | Sends a slug and paging. The answer only fills the album list. | yes | yes |
| `/api/v2/audios-store` | see call sites | chunk-DUQPUiik.js:61061 {limit, slug, type, privacy}: more audio beside one audio; chunk-DUQPUiik.js:62620 {slug, page, limit, type, privacy}: next page of it; chunk-DbJht84W.js:18461 {type, slug, page, limit, q, prices, download}: audio store page; chunk-1a5sUUqA2.js:12706 {type, page, limit, q, prices, download}: own audio store in settings | 2026-12-25 06:54Z, fan | read | Sends filters and paging. The answer only fills the audio list. | yes | yes |
| `/api/v1/chat-room/block-list` | `{}`, no fields | `chunk-eFow6grr2.js:654`, `chunk-BJ0m-4JG.js:154957`, `chunk-BJ0m-4JG.js:188524` | 2026-12-25 06:55Z, creator | read | Empty body. The answer only fills the blocked members list; block and unblock are other paths. | no | yes |
| `/api/v2/social/photos` | `{limit, q, photo, page_token, page}` | `chunk-B6hKc9bh2.js:5253`, `chunk-B6hKc9bh2.js:10764` | 2026-12-25 07:22Z, creator | read | Sends paging and an empty filter. The answer is only added to the own photo grid. | no | yes |
| `/api/v2/social/videos` | `{limit, q, video, page_token, page}` | `chunk-Dllj8OhG.js:5240`, `chunk-Dllj8OhG.js:11268` | 2026-12-25 07:23Z, creator | read | Sends paging and an empty filter. The answer is only added to the own video grid. | no | yes |
| `/api/v2/social/photos/{slug}` | `{limit, q, sfc, page, page_token}` | `chunk-B9Gj1Cgp2.js:12002` (`getPhotos`) | 2026-12-25 10:20Z, creator | read | Only call site. Sends paging, the search text and the free-content filter (`?sfc`). The answer is only added to the profile's photo grid. The gate passes it for our own creator's handle only (`profile_reads`). | yes, 2026-12-25 11:34 CET | yes, 2026-12-25 11:51 CET |
| `/api/v2/social/videos/{slug}` | `{limit, q, page, page_token}` | `chunk-_jlo7o9i.js:12774` (`getVideos`) | 2026-12-25 10:20Z, creator | read | Only call site. Sends paging and the search text. The answer is only added to the profile's video grid. Same handle rule. | yes, 2026-12-25 11:34 CET | yes, 2026-12-25 11:51 CET |
| `/api/v1/scheduled-posts` | `{limit, page_token}` | `chunk-COC-FjqS.js:4852`, `chunk-COC-FjqS.js:6180` | 2026-12-25 07:24Z, creator | read | Sends paging only. The answer only fills the scheduled posts list; editing and deleting are other paths. | no | yes |
| `/api/v2/videos-store` | see call sites | chunk-Dbd3iI1Z.js:1257288, 1257415, 1257589 {q, page, limit, type}: video picker of the story editor; chunk-B0Gef_Kt.js:21472 {prices, durations, download, limit, q, slug, type, page}: store page of one creator; chunk-tY7n6uPl2.js:58830 {limit, slug, type, privacy}: more videos beside one video; chunk-tY7n6uPl2:64363 {slug, page, limit, type, privacy}: next page of it; chunk-Bh9J4YDI2.js:132009 {filters, page, limit, slug, type, q}: own video store; chunk-DVK6be532.js:4008 {bookmarked, creator_type, durations, followed, hashtag, limit, model_uid, page, prices, search_term, sort, download, slug}: video store search | 2026-12-25 07:26Z, creator | read | Every call site sends paging, filters or one video's slug to show it. None marks a view or changes a video. | no | yes |
| `/api/v2/private-notes/get` | `{user_uid}` | `chunk-CQ4oH4kE.js:7030` (`loadNotes`) | 2026-12-25 09:22Z, creator | read | Only call site. Sends the partner's uid of the open chat; the answer only fills the note box (`note.content`). No mark, view or presence field. Saving is `private-notes/save`, which stays a halt. | yes (API, 08:25Z: 200, no row, count or seen time changed) | yes |

## Telemetry

Faked with 204 by the gate (`sites.LOYALFANS`), third-party hosts only:

| host | path | source |
|---|---|---|
| `www.google-analytics.com`, `region1.google-analytics.com`, `analytics.google.com` | `/g/collect` | gtag + GTM loader in the shell (measured); collect paths inferred from gtag |
| `stream-log.dditscdn.com`, `log.dditscdn.com` | `/v1/ngs/report` | video player log (measured; remote logging off by default) |
| `pagead2.googlesyndication.com` | `/ccm/collect` | Google tag, consent ping (measured: halted the first creator home page) |
| `www.googletagmanager.com` | `/td` | Google Tag Manager diagnostics, POST after about five pages (measured on both accounts); the script itself still loads |
| `firebaseinstallations.googleapis.com`, `fcmregistrations.googleapis.com` | prefix `/v1/projects/` | Firebase messaging (measured config, SDK paths inferred) |

Not faked, so a write halts the run: `lfmetrics.loyalfans.com` (Fingerprint proxied on the site's own host), S3 upload buckets, payment hosts, Zendesk, Polotno, Hotjar, Rollbar (disabled in config). Hotjar is loaded by the shell; if its POST halts the first page, add the exact pair from the halt line.

## Only learnable logged in

- Response shapes, id widths (`id` next to `uid`), and whether `slug` or `uid` is the stable partner key.
- Which response states zero unread for one thread before it is opened.
- Answered 2026-12-27: amounts are US dollars (site terms) and a receipt carries a stable id and the buyer, no message (`loyalfans/RECIPES.md`, Receipts).
- Whether the token works outside the browser, and whether a refresh kills the old token.
