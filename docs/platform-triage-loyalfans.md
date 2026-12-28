# LoyalFans triage evidence (recipe step 0, 2026-12-24)

Run: curl with a generic Chrome-on-Linux UA at nice 10, logged out, no cookies kept. Fetched from `www.loyalfans.com`: `/`, `/login`, `/register`, `/robots.txt`, `/sitemap/sitemap-index.xml`, `/sitemap/xmls-static/static.xml`, `/sitemap/posts/0.xml`, `/terms`, `/help`, one public profile from the posts sitemap, plus `/api` once (404; `robots.txt` disallows `/api/*`, so this one probe was a slip and was not repeated). From `cdn-static.loyalfans.com`: the 2 entry JS files (`main-*.js`, `scripts-*.js`), grep only, never executed. One request each to `loyalfans.zendesk.com/hc/en-us` (challenged) and `help.loyalfans.com` (no answer), plus `www.infloww.com/`, `/platforms`, `infloww.com/loyalfans`. About 20 requests to the site. No signup, no form submit, no captcha, nothing under any `capture/out/`. Header and cookie names only.

Labels: measured = seen in fetched HTML/JS; inferred = reasoning.

Update 2026-12-25: all 530 lazy chunks read (grep only) for the Mirror prep, plus 2 pages and 2 `/api` paths (403 JSON logged out; `/api/*` is disallowed in `robots.txt`, so not to be repeated). Lines marked (12-25) replace what the first run could not see. Route and endpoint inventory: `docs/loyalfans-mirror-routes.md`.

## Verdict

LoyalFans is an Angular single-page app on nginx behind an AWS load balancer. It has creator messaging with per-message pricing (D, help article found by search), mass messages and automations (measured in the bundle, 12-25). It has no public developer API. The creator-help center (Zendesk) answers with a Cloudflare managed challenge. Accounts are not confirmed.

Eligibility: creator DMs D, accounts possible U (needs OC), no challenge O fails (Cloudflare challenge fired on the help center). Ineligible by the letter; the owner overrode that mark on 2026-12-24 and accepts the ban risk.

## Evidence per column

- Signing headers: measured (12-25): none in the whole build. One HTTP interceptor sets `authorization: Bearer <session token>` and `X-Api-Version: 3.4.4` on relative `/api/...` calls. No HMAC, nonce or signing header name. Logged-in traffic unseen.
- Challenge: measured: `/`, `/login`, `/register`, `/terms`, `/help`, profile all HTTP 200 with the same 104 KB SPA shell (no challenge; curl runs no JS). Cloudflare managed challenge ("Just a moment...", `cf-mitigated: challenge`) fired on `https://loyalfans.zendesk.com/hc/en-us`, first fetch; stopped. `WebFetch` of a Zendesk article got 403 too. A reCAPTCHA site key is wired in `main` config (`reCaptchaSiteKey`); where it fires is unseen (inferred: login or register submit).
- API host + style: measured: same-origin relative paths on `www.loyalfans.com`: `/api/v1/auth/refresh-token`, `/api/v2/guest/tracking-links/touch`, `/api/v2/tracking-links`; REST, versioned `v1`/`v2`, Bearer session token with a refresh endpoint. The nginx server returns 404 on bare `/api`. Static assets on `cdn-static.loyalfans.com`, images on `public-cdn2.loyalfans.com`. Most routes sit in unfetched lazy chunks.
- Websocket: measured (12-25): socket.io client on `https://interact.loyalfans.com`, session token in the query, transports websocket then polling. Events include `private-message`, `private-message-seen`, `private-live-typing`, `private-edit-message`, `private-delete-message`, `notifications`. Message edit and delete exist only as socket emits. The landing HTML also loads the Lovense cam SDK (`api.lovense-api.com/cam-extension/static/js-sdk/broadcast.js`).
- Official API: none found. Searched: `www.loyalfans.com/api` (404), robots, sitemap (no developer path), `help.loyalfans.com` (no answer), web search 2026-12-24 (only third-party scrapers: UltimaScraperAPI and Apify actors, which use a session cookie). Not a mark.
- Login: measured (12-25): `POST /api/v2/auth/login` with username, password and a reCAPTCHA token; the answer can ask for a confirmation code or a 2FA code (email, SMS or authenticator app). Google and X sign-in exist. The session token is kept in the cookie `NEXOSESSION` (14 days) and renewed at `/api/v1/auth/refresh-token`. Delegated access exists: a creator can let another account act for it (`/api/v2/delegate/*`, up to 20). Cookie names on every response: `AWSALB`, `AWSALBCORS`.
- DMs + mass messages: measured (12-25): `POST /api/v2/messages/send-message`, `POST /api/v2/messages/mass-message/bundle` with stats, bump, unsend and schedule, plus message automations and per-fan prices. D `https://loyalfans.zendesk.com/hc/en-us/articles/10063696766236-Settings-Messages-Overview` 2026-12-24 (search excerpt only; page challenged) covers message pricing and automation settings.
- Sales visibility: measured paths (12-25): `/api/v2/funds/transactions-history/list`, `/api/v2/funds/transactions-summary`, `/api/v2/funds/earnings/{months,summary}`, and socket notices for unlocks and tips. Row fields unseen. A third-party guide says payouts run in fixed half-month windows (`https://www.sirency.com/blog/loyalfans-creator-guide`, not a mark).
- Currency + language: measured: `lang="en"` on `/`; the money pipe formats USD and does not divide (12-25), so amounts are decimal dollars (inferred until a real row is seen).
- Accounts/KYC: OC owner 2026-12-25: approved creator and fan logins given; measured: both sign in from real Chrome with no challenge and no code, `auth/user/me` says `model` (application approved) and `member`, ids differ. The creator is a live account with real fans. Verification steps still U, third-party only: no step-by-step verification guide is published; the studio agreement lets LoyalFans check ID through a third-party service (Sirency summary, not a mark).
- Infloww lists it: measured: `https://www.infloww.com/` 2026-12-24 names OnlyFans, Fansly, Fanvue and MYM, not LoyalFans; `/platforms` 404, `infloww.com/loyalfans` 404. Web search found no Infloww page naming it.
- Roster demand, terms text: U. The terms pages (`/terms-and-conditions`, `/payout`, `/privacy-policy`) are in the sitemap but JS-rendered, so no text was read.

## Hosts seen (measured, names only)

- Web: `www.loyalfans.com`
- API: `www.loyalfans.com/api/...` (same origin)
- Websocket: `interact.loyalfans.com` (socket.io, 12-25)
- CDN/media: `cdn-static.loyalfans.com`, `public-cdn2.loyalfans.com`, `fonts.gstatic.com`
- Challenge: `loyalfans.zendesk.com` Cloudflare managed challenge; reCAPTCHA (Google, key only)
- Telemetry/analytics: `www.googletagmanager.com`, `static.hotjar.com`, `lfmetrics.loyalfans.com` (Fingerprint), Firebase, `stream-log.dditscdn.com` (12-25)
- Other: `api.lovense-api.com` (cam SDK), `influencery.com` (string in `main`)

## What the owner provides

- Where payouts go (creator, fan and approval are in, 2026-12-25).
- A browser pass of the Cloudflare challenge on the help center, and a read of the terms and payout pages.
- Partner or agency route: ask LoyalFans whether one exists; nothing public.
- Roster demand (OC) and the terms judgement.
