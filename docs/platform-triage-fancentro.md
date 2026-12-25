# FanCentro triage evidence (recipe step 0, 2026-12-24)

Run: curl with a generic browser UA at nice 10, logged out. Visited on `fancentro.com`: `/`, `/login`, `/robots.txt`, `/sitemap/sitemap.xml`, `sitemap_main.xml`, `sitemap_profiles.xml`, `/become-a-creator`, `/chat` (302), one public creator profile (first handle in the profiles sitemap), `/support/terms`, plus two 404 probes (`/support/tos`, `/api`). Also `creatorhelp.fancentro.com/hc/en-us` (challenged, stopped), `support.fancentro.com/`, and a `developers.fancentro.com` probe (no DNS). Downloaded 6 JS files from `assets-cdn77.fan-centro.net` (main 870 KB, vendor 2.5 MB, 3 small chunks, LoginPage) to a scratch dir, grep only, never executed. About 21 requests in all (12 to `fancentro.com`). No signup, no form submit, no captcha, nothing under any `capture/out/`. Header, cookie and field names only.

Labels: measured = seen in fetched HTML/JS/docs; inferred = reasoning.

## Verdict

FanCentro is a clips + subscription + DM platform (80% payout, DM targeting to subscribers and free followers, agency accounts exist). The fan site has no challenge for curl and uses a first-party REST API on the same host. A Cloudflare managed challenge fires on the creator help center. Two blockers: no public creator API found, and the terms ban automated or AI chat on the creator side and any robot access. Eligibility: creator DMs O; accounts possible U (needs OC); challenge fired (creator help center), so ineligible under the rule as written.

## Evidence per column

- Signing headers: measured: none in the 6 files. Custom names seen: `Authorization: Bearer` (token from `/login`), axios default `X-XSRF-TOKEN`, meta `csrf-token` read; `X-ASSET-*`, `X-CUE` etc. belong to the bundled video player, not the API. Page response cookies (names only): `test_group`, `__Host-platform`, `__Host-ss`, `LBSERVERID`. Logged-in creator traffic unseen.
- Challenge: measured: `/`, `/login`, `/become-a-creator`, profile, `/support/terms`, `support.fancentro.com` all 200, no interstitial (curl, no JS). Cloudflare managed challenge ("Just a moment", HTTP 403, `cf-mitigated: challenge`, `server: cloudflare`) fired on `https://creatorhelp.fancentro.com/hc/en-us` on first fetch; stopped, not retried. The main site is `server: openresty` / `x-powered-by: Express`, not Cloudflare. reCAPTCHA in the bundle (react-google-recaptcha v2 and v3 provider, enterprise option; login/register/reset posts carry `g-recaptcha-response` and `captcha_type`); fires at submit (inferred, not tried). Sentry only for telemetry (`o447951.ingest.sentry.io`), plus GTM.
- API host + style: measured: same origin `https://fancentro.com`, config block with paths `/api/v2/api` (main API), `/api/v1/api` (legacy), `/api/ssr`, `/api/content`, `/messaging-api`, `/messaging` (websocket path), `/notifications`, `/nosysis`. REST JSON, axios. Routes seen under `/api/v2/api`: `/login`, `/logout`, `/refreshToken`, `/register`, `/forgot-password`, `/reset-password`, `/2fa/*`, `/sso/google|x|discord`, `/user/...`, `/purchase/...`, `/tip/...`, `/model/...`, `/my-list`, `/spots`. robots.txt disallows `/login*`, `/lapi*`, `/purchases*`, `/audience*`, `/managemydata*` (`/audience` is a creator-side path, inferred).
- Websocket: measured: the config names `messagingWS` path `/messaging` (host assumed same origin, inferred). No `new WebSocket` or socket.io/pusher/ably string in the 6 files; the real connection sits in lazy chunks unseen. Official API: none, so no webhooks.
- Official API: U none found: no developer portal (`developers.fancentro.com` has no DNS; `fancentro.com/api` is 404 HTML), no API text in terms, web search 2026-12-24 found nothing, creator help center challenged. No agency API flow seen in the 6 files.
- Login: measured: email + password `POST /api/v2/api/login` with reCAPTCHA token; Google, X, Discord SSO (`/sso/google|x|discord`); 2FA (`/2fa/setup|activate|disable|forgot`); `/refreshToken`. Creator-side login page unseen (`/login` is the fan page; "become a creator" is a `/user/become-model` upgrade, so creators share the account system, inferred).
- DMs + mass messages: O `https://fancentro.com/become-a-creator` 2026-12-24: "Direct Messaging ... keep 80% payout", "DM Targeting: Send DMs with locked or unlocked content to your paid subscribers AND your free followers". `/chat` redirects when logged out. Message API paths (`/messaging-api`) unseen beyond the base path.
- Sales visibility: U. The marketing page gives only the 80% payout; creator dashboard/earnings endpoints unseen.
- Currency + language: D terms (`https://fancentro.com/support/terms` 2026-12-24): "All Fan Payments will be charged in USD or Euros unless we allow you to pay using cryptocurrency"; O `lang="en"`. Payment processor: CentroBill / Eurobill (footer).
- Accounts/KYC: U. Terms mention an age-verification provider and Creator or Agency accounts; creator ID/KYC page is behind the challenged help center.
- Infloww lists it: D `https://www.infloww.com/` 2026-12-24: names OnlyFans, Fansly, Fanvue, mym; no FanCentro. `/platforms` 404. Search of infloww.com 2026-12-24: only a blog post naming FanCentro as an alternative site.
- Roster demand: U.
- Terms text: D `https://fancentro.com/support/terms` 2026-12-24 (owner judges): Creator communication "will not be conducted through any automated system, artificial intelligence, chatbot, bot, or other automated means" and AI use is explicitly prohibited; Agency accounts may be run "by an authorized representative of the Agency"; users agree not to "use any robot, spider, or other automatic device, process, or means to access the Website".

## Hosts seen (names only)

- Web/API: `fancentro.com` (same-origin API and messaging paths)
- CDN/assets: `assets-cdn77.fan-centro.net`
- Help: `creatorhelp.fancentro.com` (Zendesk-style `/hc`, Cloudflare challenge), `support.fancentro.com` (Apache, fan support)
- Telemetry: `o447951.ingest.sentry.io`, `browser.sentry-cdn.com`, `www.googletagmanager.com`
- Captcha: Google reCAPTCHA (`www.gstatic.com`, `recaptcha.net` strings)

## Step 1: what the owner provides

- Accounts (OC): can the owner open a creator (or agency) account, pass KYC, and a fan account; payout country.
- Terms: owner reads the no-bots/no-AI clause before any build; it conflicts with automated DMs.
- Capture route: two Chrome profiles per recipe step 1; owner passes reCAPTCHA at login; creator help needs a browser for the Cloudflare challenge.
- Roster demand (OC).
