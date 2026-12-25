# LoyalFans triage evidence (recipe step 0, 2026-12-24)

Run: curl with a generic Chrome-on-Linux UA at nice 10, logged out, no cookies kept. Fetched from `www.loyalfans.com`: `/`, `/login`, `/register`, `/robots.txt`, `/sitemap/sitemap-index.xml`, `/sitemap/xmls-static/static.xml`, `/sitemap/posts/0.xml`, `/terms`, `/help`, one public profile from the posts sitemap, plus `/api` once (404; `robots.txt` disallows `/api/*`, so this one probe was a slip and was not repeated). From `cdn-static.loyalfans.com`: the 2 entry JS files (`main-*.js`, `scripts-*.js`), grep only, never executed. One request each to `loyalfans.zendesk.com/hc/en-us` (challenged) and `help.loyalfans.com` (no answer), plus `www.infloww.com/`, `/platforms`, `infloww.com/loyalfans`. About 20 requests to the site. No signup, no form submit, no captcha, nothing under any `capture/out/`. Header and cookie names only.

Labels: measured = seen in fetched HTML/JS; inferred = reasoning.

## Verdict

LoyalFans is an Angular single-page app on nginx behind an AWS load balancer. It has creator messaging with per-message pricing (D, help article found by search). It has no public developer API. The creator-help center (Zendesk) answers with a Cloudflare managed challenge. Accounts are not confirmed.

Eligibility: creator DMs D, accounts possible U (needs OC), no challenge O fails (Cloudflare challenge fired on the help center). Ineligible.

## Evidence per column

- Signing headers: measured: the one HTTP interceptor in `main-*.js` sets `authorization: Bearer <session token>` on relative `/api/...` calls and `X-Api-Version` (a fixed version string, value not recorded) on every call except one third-party host. No HMAC or signing header name in `main` or `scripts`. Lazy chunks (259 named in `main`) not fetched, to stay light; logged-in traffic unseen.
- Challenge: measured: `/`, `/login`, `/register`, `/terms`, `/help`, profile all HTTP 200 with the same 104 KB SPA shell (no challenge; curl runs no JS). Cloudflare managed challenge ("Just a moment...", `cf-mitigated: challenge`) fired on `https://loyalfans.zendesk.com/hc/en-us`, first fetch; stopped. `WebFetch` of a Zendesk article got 403 too. A reCAPTCHA site key is wired in `main` config (`reCaptchaSiteKey`); where it fires is unseen (inferred: login or register submit).
- API host + style: measured: same-origin relative paths on `www.loyalfans.com`: `/api/v1/auth/refresh-token`, `/api/v2/guest/tracking-links/touch`, `/api/v2/tracking-links`; REST, versioned `v1`/`v2`, Bearer session token with a refresh endpoint. The nginx server returns 404 on bare `/api`. Static assets on `cdn-static.loyalfans.com`, images on `public-cdn2.loyalfans.com`. Most routes sit in unfetched lazy chunks.
- Websocket: measured: no `ws://`, `wss://`, pusher, socket.io, echo, centrifugo or ably string in `main` or `scripts` (2.5 MB). Lazy chunks unseen, so realtime stays unknown. The landing HTML loads the Lovense cam SDK (`api.lovense-api.com/cam-extension/static/js-sdk/broadcast.js`).
- Official API: none found. Searched: `www.loyalfans.com/api` (404), robots, sitemap (no developer path), `help.loyalfans.com` (no answer), web search 2026-12-24 (only third-party scrapers: UltimaScraperAPI and Apify actors, which use a session cookie). Not a mark.
- Login: measured partial: Bearer session token plus refresh-token endpoint (above); the login form is JS-rendered, so its methods (email, social, MFA) are unseen. Cookie names on every response: `AWSALB`, `AWSALBCORS`.
- DMs + mass messages: D `https://loyalfans.zendesk.com/hc/en-us/articles/10063696766236-Settings-Messages-Overview` 2026-12-24 (read from the search excerpt only; page itself challenged): Settings / Messages sets message pricing, message automation and other message settings. Mass messages not seen anywhere.
- Sales visibility: U. A third-party guide says payouts run in fixed half-month windows (`https://www.sirency.com/blog/loyalfans-creator-guide`, not a mark).
- Currency + language: measured: `lang="en"` on `/`. Currency unseen.
- Accounts/KYC: U. Third-party only: no step-by-step verification guide is published; the studio agreement lets LoyalFans check ID through a third-party service (Sirency summary, not a mark).
- Infloww lists it: measured: `https://www.infloww.com/` 2026-12-24 names OnlyFans, Fansly, Fanvue and MYM, not LoyalFans; `/platforms` 404, `infloww.com/loyalfans` 404. Web search found no Infloww page naming it.
- Roster demand, terms text: U. The terms pages (`/terms-and-conditions`, `/payout`, `/privacy-policy`) are in the sitemap but JS-rendered, so no text was read.

## Hosts seen (measured, names only)

- Web: `www.loyalfans.com`
- API: `www.loyalfans.com/api/...` (same origin)
- Websocket: none seen
- CDN/media: `cdn-static.loyalfans.com`, `public-cdn2.loyalfans.com`, `fonts.gstatic.com`
- Challenge: `loyalfans.zendesk.com` Cloudflare managed challenge; reCAPTCHA (Google, key only)
- Telemetry/analytics: `www.googletagmanager.com`, `static.hotjar.com`
- Other: `api.lovense-api.com` (cam SDK), `influencery.com` (string in `main`)

## What the owner provides

- A creator account, a fan account and the KYC result (OC), and where payouts go.
- A browser pass of the Cloudflare challenge on the help center, and a read of the terms and payout pages.
- Partner or agency route: ask LoyalFans whether one exists; nothing public.
- Roster demand (OC) and the terms judgement.
