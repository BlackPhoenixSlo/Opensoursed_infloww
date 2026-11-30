# Fanvue triage evidence (recipe step 0, 2026-11-30)

Run: curl with a browser-like UA at nice 10, logged out, plus public docs. Visited: `www.fanvue.com/`, `/signin`, `/discover`, `help.fanvue.com` (2 articles), `api.fanvue.com/docs/*` (public dev docs), `www.infloww.com/platforms`. Read 84 public JS chunks of `/` and `/signin` for hosts and header names. No signup, no form submit, no captcha, nothing under any `capture/out/`. No public creator profile fetched (sitemap held no handle). Values of headers/cookies/queries not recorded.

Labels: measured = seen in fetched HTML/JS/docs; inferred = reasoning.

## Verdict

Fanvue has an official public API that covers chats, mass messages, media, earnings and subscribers (measured, docs). Use the API client route (open question in `platform-triage.md`: API client behind the Backend contract), not capture. Eligibility is unchanged: accounts possible is U.

## Evidence per column

- Signing headers: measured: no custom signing header name in the public chunks. Header names seen are Next.js/Sentry/Primer/Firebase framework ones only. Official API: `Authorization: Bearer`, `X-Fanvue-API-Version` (D). Logged-in web-app traffic unseen, so a web-app signer is unknown (inferred: none likely; only a capture proves it).
- Challenge: measured: `/signin` and the profile-less `/discover` embed AWS WAF `challenge.js` (host in list). Curl returned 200 on `/`, `/signin`, `/discover`, no challenge page; curl runs no JS, so the WAF JS challenge was not exercised. Public chunks load Cloudflare Turnstile (`NEXT_PUBLIC_CAPTCHA_TURNSTILE_SITE_KEY` gate) on sign-in/sign-up; fires at form submit (inferred, not tried). No challenge fired.
- API host + style: measured: `api.fanvue.com`, REST JSON, `/v1/...`, Bearer token, version header `X-Fanvue-API-Version: 2025-06-26`; unversioned v0 still exists. OAuth at `auth.fanvue.com`.
- Websocket: measured: Pusher client lib in the bundle (`js.pusher.com`); inferred host `ws-<cluster>.pusher.com`, key/cluster unseen logged out. Also a socket.io string (library text only). Official API has no websocket: webhooks only.
- Official API: below.
- Login: measured: next-auth (cookie names `__Host-next-auth.csrf-token`, `fv-auth.callback-url`, `fv-auth.session-token`); email + Forgot password, magic link, Google, Facebook, X. API login is OAuth only.
- DMs + mass messages: measured (docs): `GET /v1/chats`, messages/bulk fetch, `POST /v1/creators/{creatorUserUuid}/chats/{userUuid}/message`, `POST /v1/chats/mass-messages` (+ update scheduled, delete), template messages, dynamic/smart/custom lists, automated messages.
- Sales visibility: measured (docs): `GET /v1/insights/earnings` (per-invoice, reversals), earnings summary, fan insights, subscribers/followers/subscriber history, `creator.payment.*`, `creator.subscription.*`, `creator.refund/dispute.*`, `payout.*` webhooks.
- Currency + language: amounts USD cents (`currency: USD` in docs examples); `lang="en"` on pages. Fan payment methods: cards, Apple/Google Pay, PIX, crypto (D `help.fanvue.com/en/articles/7860539-payment-methods-on-fanvue`). Payout currency per region unseen.
- Accounts/KYC: D: creators need government ID/passport + selfie (D `help.fanvue.com/en/articles/9506878-passing-kyc`). Third-party search snippets name provider Ondato (not verified on Fanvue page).
- Infloww lists it: D `https://www.infloww.com/platforms` (page names Fanvue, no further detail read).
- Roster demand, terms text: U (terms: `legal.fanvue.com` and Developer ToS/Policy exist, not read; owner judges).

## Official API (D, all `https://api.fanvue.com/docs/...`, 2026-11-30)

- Index: `llms.txt`; ref: `_llms/api-reference/v1.txt` (299 pages). Base `https://api.fanvue.com`. Authorise `https://auth.fanvue.com/oauth2/auth`; token `https://auth.fanvue.com/oauth2/token`.
- Credentials: developer registers an app at `https://www.fanvue.com/dev` (Create developer profile, Create app; accepts Developer ToS + Policy) and gets Client ID + Client Secret + registered redirect URI. No API keys, no personal tokens, no client-credentials grant, no public client (`authentication/overview.md`).
- Flow: OAuth2 auth-code + mandatory PKCE, `client_secret_basic` on token exchange, `offline_access` for a refresh token; refresh tokens rotate, single-use, reuse kills the chain.
- Who consents: the creator, or an agency admin/team member, signs in on Fanvue and approves scopes (`overview.md`, `scopes.md`). Agency tokens act on assigned creators through `/creators/{creatorUserUuid}/...` and `/agency/...` endpoints.
- App type: "API only" = OAuth for accounts that authorise you, not listable, no review (`get-started/choose-your-app-type.md`). Unapproved apps run on accounts you control with real data; no sandbox (`get-started/test-your-app.md`). Whether an unlisted app may be authorised by third-party creators: not stated in the pages read (inferred yes for API only; confirm).
- Scopes: `read/write:chat`, `read:creator`, `read:fan`, `read:insights`, `read/write:media`, `read/write:post`, `read/write:tracking_links`, `read:self`, `read/write:agency` (admin), experience scopes. Mass message needs `write:chat` + `read:fan`.
- Rate limit: 200 req/60 s per user per OAuth client (header `X-RateLimit-Limit`), `429` + `Retry-After`; higher agency limit by Discord ticket; do not poll chats, use webhooks (`authentication/rate-limits.md`).
- Endpoints seen: chats `GET /v1/chats`, bulk messages; mass `POST /v1/chats/mass-messages`; earnings `GET /v1/insights/earnings`; `GET /v1/subscribers`; followers; webhooks create/list/test/delete; vault/media upload; agency insights (chatter earnings by creator). Webhook events: `creator.message.received|sent|mass_sent|read`, `creator.payment.*`, `creator.subscription.*`, `creator.follow.created`, refunds, disputes, `payout.*`.
- Also: MCP server `https://mcp.fanvue.com/mcp`, CLI (docs). Ban risk of automated chat/mass messaging under the Developer Policy: not read.

## Hosts seen (all measured in public HTML/JS, names only)

- Web app: `www.fanvue.com`, `fadmin.fanvue.com` (frame-ancestors for embedded apps), `creatorhub.fanvue.com`
- API: `api.fanvue.com` (also serves `/docs`, Vercel/Mintlify), `mcp.fanvue.com`
- Auth/SSO: `auth.fanvue.com`; next-auth on `www.fanvue.com`
- CDN/media: `media.fanvue.com`; `www.fanvue.com` behind CloudFront (`x-amz-cf-*`)
- Help/legal: `help.fanvue.com` (Intercom, Cloudflare), `legal.fanvue.com`, `fanvue.notion.site`
- Challenge: `883588753499.edge.sdk.awswaf.com` (AWS WAF), `challenges.cloudflare.com` (Turnstile)
- Fraud/risk: `cdn.sift.com`, `live.ravelin.click`
- Websocket: `js.pusher.com`; `ws-<cluster>.pusher.com` inferred
- Telemetry/analytics: `api2.amplitude.com`, `api.eu.amplitude.com`, `sr-client-cfg*.amplitude.com`, `api.lab*.amplitude.com`, `flag.lab*.amplitude.com`, `analytics.production.data.primer.io`, `www.googletagmanager.com`, `cdn.onesignal.com`, `widget.intercom.io`, `vercel.live`
- Payments (fan checkout): `sdk.primer.io`, `sdk.production.primer.io`, `eu-prod.oppwa.com`, `js.stripe.com`, `www.paypal.com`, `applepay.cdn-apple.com`, `pay.google.com`
- Other: `fonts.googleapis.com`, `www.fanvueaicreatoracademy.com`

## Step 1: what the owner provides

Owner decision needed first: API route or capture route (recommend API).
- API route: one Fanvue creator account that has passed KYC (government ID + selfie, owner-side), a developer profile + app at `https://www.fanvue.com/dev` (type API only; Client ID, Client Secret, redirect URI on our relay), then the creator authorises the app with the scopes above (consent click, logged in as the creator). Optional: an agency account for the agency endpoints. Webhook endpoint must be public HTTPS.
- Capture route (only if the API lacks something): creator + fan accounts on two Chrome profiles per recipe step 1, and a pass through AWS WAF/Turnstile at login by the owner.
- OC cells still needed for eligibility: accounts possible (OC), roster demand (OC). Both remain U.
