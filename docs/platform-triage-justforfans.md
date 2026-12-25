# Just for Fans triage evidence (recipe step 0, 2026-12-24)

Run: curl with a generic UA at nice 10, logged out, about 16 requests to `justfor.fans`. Visited: `/` (302 to `/search`), `/search`, `/login.php`, `/robots.txt`, `/sitemap.xml`, one public profile linked from `/search`, `/legal` and `/legal?tab=p-terms`, `/support` and `/api` (both 302 to an error page), `/managerrequest.php` (302), `justfor.zendesk.com/hc/en-us`; `help.justfor.fans` and `developers.justfor.fans` do not resolve. Downloaded three public JS files (`passkey.js`, `global.js`, `profile.js`) to a scratch dir, grep only. About 6 requests to `infloww.com`. Web search for public docs. No signup, no form submit, no captcha, nothing under any `capture/out/`. Header/cookie names only.

Labels: measured = seen in fetched HTML/JS/headers; inferred = reasoning.

## Verdict

JFF is a server-rendered PHP site (jQuery, `*.php` pages and `/ajax/*.php` endpoints), US-dollar only, behind Cloudflare. No public API, no developer docs, no websocket seen (chat polls). The only challenge was the Zendesk help center. Login is email-first with passkeys and Twitter/X; no captcha seen on the login page. Creator DMs and mass messages are not shown on any public page (U). Eligibility: creator DMs U, accounts U (needs OC), no challenge on in-scope pages is not clean (help center challenged).

## Evidence per column

- Signing headers: measured: no signing header name in `global.js`, `profile.js`, `passkey.js` (no `setRequestHeader`, no custom `headers:` except `Content-Type: application/octet-stream` in one upload). Session is the `PHPSESSID` cookie (name only; flags Secure, HttpOnly, SameSite=Lax). Logged-in traffic unseen.
- Challenge: measured: `/`, `/search`, `/login.php`, one public profile, `/legal`, `/sitemap.xml` all 200 (or 302), no interstitial (curl, no JS). Cloudflare managed challenge (`cf-mitigated: challenge`, HTTP 403, `challenges.cloudflare.com` in CSP) fired on `https://justfor.zendesk.com/hc/en-us` (the help center the site's Zendesk snippet points at), first fetch; stopped, not retried. Profile page carries the passive Cloudflare `/cdn-cgi/challenge-platform/scripts/jsd/main.js` script. No Turnstile, reCAPTCHA or hCaptcha string on the login page or profile; fires at submit unknown (not tried).
- API host + style: measured: same origin `justfor.fans`, no separate API host. Server-rendered pages `*.php` plus jQuery `$.ajax` to `/ajax/*.php` (seen: `passkeyLogin`, `passkeyRegister`, `passkeyVerify`, `playlists`, `LiveChatBuy`, `tip`, `polls`, `getLikes`, `addComment`, `pollChat`, `getPostForTray`, `getGalleryPhotos`, `videothumbs`). `robots.txt` disallows `/ajax/`, `/messages`, `/dashboard`, `/subscriptions`. Media/video: `content.jwplatform.com`.
- Websocket: measured: no `wss://`, `new WebSocket`, `EventSource`, socket.io/pusher strings in the three JS files or the profile HTML. `pollChat.php` string in the profile page (live chat polling, inferred from the name). Messaging pages are logged-in, unseen.
- Official API: none found. `/api` 302 to `explore.php?error=usernotfound`; `developers.justfor.fans` no DNS; Zendesk help challenged; web search 2026-12-24 found no official docs (a third-party directory lists the product as "web-only"). Not a mark; cell stays U.
- Login: measured: `/login.php` form `POST /login?Action=CheckEmail` (field `Email`, email first), then passkey (WebAuthn via `/assets/js/passkey.js`), and Twitter/X (`twitter.com/oauth/authorize`, `oauth_token` string). Cookie `PHPSESSID` (name only).
- DMs + mass messages: U. `/messages` exists (robots disallow, a logged-in page); no public page or doc read. Third-party search found no JFF mass-message info.
- Sales visibility: U. `/sales` and `/dashboard` are nav/robots paths (logged-in); `/ajax/tip.php`, `LiveChatBuy.php` exist. Nothing readable logged out.
- Currency + language: measured: `JFFCurrency.init({"currency":"USD","rates":null})` in the HTML; legal footer "All prices are in US Dollars (USD). Local currency amounts are approximate estimates." Page language English (Google Translate banner CSS present).
- Accounts/KYC: U. Third party only (not a mark): `https://www.sirency.com/blog/justforfans-creator-guide`, `https://www.bustle.com/life/how-to-get-paid-on-justforfans` (government ID + selfie, W-9 for US creators, review about 72 h; payout min about $50 unverified). Site footer has `/managerrequest.php` "Model Management" (302 logged out), so a manager role seems to exist (inferred).
- Roster demand: U.
- Infloww lists it: D `https://www.infloww.com/` 2026-12-24: names OnlyFans, Fansly, Fanvue and mym; Just for Fans not named (`/platforms` 404, `/mym` 200 does not name it). Marked D with the absence; a listing would flip this.
- Terms text: D `https://justfor.fans/legal?tab=p-terms` 2026-12-24 (owner judges): bans "any robot, spider, or other automatic device or manual process to screen scrape, monitor, mine, or copy" pages, profiles or content without written permission of J4F; account credentials may not be shared between users; no agency/automation clause for creators; "No Agency/Employment Relationship" clause; no API terms.

## Hosts seen (measured, names only)

- Web/API: `justfor.fans` (pages and `/ajax/*.php`)
- Websocket: none
- CDN/media: `content.jwplatform.com`, `cdn.jsdelivr.net`, `code.jquery.com`, `kit.fontawesome.com`, `fonts.googleapis.com`, `cdn.userway.org`
- Auth/SSO: `twitter.com` (OAuth), WebAuthn passkey on same origin
- Challenge: Cloudflare (`/cdn-cgi/challenge-platform/`, `challenges.cloudflare.com`) on `justfor.zendesk.com`
- Telemetry/analytics: `www.googletagmanager.com`
- Other: `static.zdassets.com` (Zendesk snippet), `justfor.zendesk.com` (help), `mobiscroll`/`videojs` plugins self-hosted

## Step 1: what the owner provides

- Accounts: a JFF creator account (passes ID + selfie, W-9 or equivalent, payout country) and one fan account (OC on accounts possible); both ids before any capture.
- Whether the owner has a Model Management / agency arrangement with JFF, or can ask JFF for API terms (none public).
- Terms text: owner reads `/legal?tab=p-terms` (no-automation clause); roster demand (OC).
- Capture route needs a browser for the Cloudflare-challenged help center and for the passkey/X login.
