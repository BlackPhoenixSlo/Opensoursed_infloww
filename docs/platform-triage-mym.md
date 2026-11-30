# MYM triage evidence (recipe step 0, 2026-11-30)

Run: curl with a browser-like UA at nice 10, logged out. Visited: `mym.fans/`, `/app/sign-in`, `/app/register`, `/login` (404), one public creator profile (landing-listed handle), `creators.mym.fans/`, both `robots.txt`, `developers.mym.fans/`, `styx.mym.fans/`, `support.mym.fans/` (help center), `infloww.com/mym`, `infloww.com/platforms`, two Infloww blog posts. Downloaded 11 entry JS files plus 62 lazy chunks the fan and creator entries import (fans 46, creators 14, by name) into a fresh `/tmp` dir, grep only, never executed. No signup, no form submit, no captcha, nothing under any `capture/out/`. Header/cookie names only; the bundle embeds a `VITE_*` config block whose keys and DSNs are not recorded here.

Labels: measured = seen in fetched HTML/JS/docs; inferred = reasoning.

## Verdict

MYM is a French fan platform with creator DMs and a "Push" mass-message feature (measured in bundle routes), no public developer API or portal (none found), and a Cloudflare managed challenge on the help center. Infloww states an official MYM partnership (D), so a partner/agency integration likely exists but is not public (inferred, not a mark). Eligibility: creator DMs O, challenge fired on help center (O, ineligible), accounts possible U (needs OC).

## Evidence per column

- Signing headers: measured: no signing/HMAC header name in the 73 files. Custom names seen: `X-Platform` (per-app value, not recorded), `Idempotency-Key` (on chat message POST), `X-XSRF-TOKEN` (axios default), `x-request-id`. Auth is Cognito (Bearer access token inferred: `accessToken` returned by `/v1/users/fan/login`, `Authorization` string present). Creator-side logged-in traffic unseen.
- Challenge: measured: `mym.fans/`, `/app/sign-in`, `/app/register`, creator profile, `creators.mym.fans/` all HTTP 200, no challenge (curl, no JS). Cloudflare managed challenge ("Just a moment...", HTTP 403, `server: cloudflare`) fired on `https://support.mym.fans/hc` (Zendesk help center), first fetch; stopped, not retried. reCAPTCHA keys (`VITE_RECAPTCHA_SITE_KEY`, `VITE_RECAPTCHA_CHALLENGE_SITE_KEY`) and `RecaptchaChallenge` in the fan bundle; fires at login/register submit (inferred, not tried). `developers.mym.fans` and `styx.mym.fans` return CloudFront 403 (no challenge page).
- API host + style: measured: `https://styx.mym.fans` (`https://styx.${apiHostname}`, host `mym.fans`) REST JSON, `/v1/...` and `/v2/...`; also `https://public.mym.fans/api` (`VITE_FRONT_API_LIVE_HOSTNAME`); legacy PHP session endpoints `mym.fans/app/ajax/*.json` (cookies `PHPSESSID`, `_locale`, `id_creator_origin`). Behind CloudFront + istio-envoy.
- Websocket: measured: no websocket (no `wss://`, socket.io/pusher/ably/centrifugo/mercure/firebase/appsync string). Realtime is a server-sent-events stream read with fetch: `GET styx.mym.fans/v1/messaging/events` (`text/event-stream`, creators AppShell chunk), event types `message.created|deleted|updated`, `typing`, `chat.read`, `reset`, `bye`. Creator build has chat polling off (`VITE_CHAT_POLLING_ENABLED` empty); fan build polls (20 s list, 4 s thread) beside the stream. `/v1/chats/{id}/ack|nack|typing` exist; the creator view acks on chat open.
- Official API: below.
- Login: measured: AWS Cognito (user pool region eu-west-3, hosted UI `//auth.mym.fans`, `oauth2/callback`); email + password `POST /v1/users/fan/login`, register, forgot/reset; MFA page `/app/login/mfa`; Facebook and Google sign-in strings; phone check via Vonage key (`VITE_FRONT_APP_VONAGE_KEY`). Creator login on `creators.mym.fans/app` unseen.
- DMs + mass messages: measured (bundle routes): `/v1/chats`, `/v1/chats/{id}/messages`, `/v2/chats/messages` (POST with `type: private_media`, `Idempotency-Key`), `/v1/chats/status_counts`, `/v1/chats/messages/unread`; mass messages = "Push": `GET|POST /v2/pushes`, `/v2/pushes/calendar`, `/v2/pushes/calendar/restrictions`, `/v2/pushes/prices`, `/v2/pushes/discount-durations`; creator UI `creators.mym.fans/app/chat` and `/account/broadcast-chats-history`. D `https://infloww.com/blog/how-to-scale-on-mym` 2026-11-30: monetization via messaging, Push (teaser/offer/urgency, 3 segments), MOD; `https://infloww.com/mym` 2026-11-30: Messages Pro + Vault Pro run on MYM, PPVs in the creator's currency. MYM help center unreachable (challenge).
- Sales visibility: measured partial: `/v1/users/{id}/total_spent`, `/app/ajax/purchase-history.json`, `/app/invoices` (fan side); creator income endpoints unseen. D `infloww.com/mym`: Spender Insights, income permission.
- Currency + language: measured: `lang="fr"`, hreflang fr/en/de/it/pl/es/pt/ru; price/currency format read per locale (`resolveLocale`). Currency: EUR inferred (French operator; third-party guides say EUR, not verified). D `infloww.com/mym`: "creator's own currency" (multi-currency, not specified).
- Accounts/KYC: no official MYM page read (help center challenged). Third-party only (not a mark): `https://www.sirency.com/blog/mym-creator-guide` 2026-11-30: certification needs passport or national ID with matching contact details, SMS-confirmed mobile, selfie with document, Yoti age estimation; payout by bank (IBAN/local format) or PayPal, min about EUR 50; tax notes "France only", professional accounts need company details and invoice MYM; no residency limit stated. Cell stays U.
- Infloww lists it: D `https://infloww.com/mym` 2026-11-30 (page "Mym CRM & Management Software"; nav lists mym; "official partner", "$50 per creator account per month"). `/platforms` returned 404 today (cell in scorecard cites `/mym`).
- Roster demand, terms text: U.

## Official API

No public developer API, but an agency API exists (measured, 212-chunk creator bundle fetch, logged out): a verified agency uploads a signed contract to MYM and sends a request; the creator accepts by SMS code; one agency per creator, agency phone/email distinct from the creator's; the agency then holds API keys that let its CRM tools act on the creator account; the creator can suspend/resume them (creator endpoints `/v1/users/api-keys/agency-access` GET, `/suspend`, `/resume`; `/v1/relationships/me/recruitments`; `agency.api.*` locale strings). Key issuance, API host, auth header, scopes, rate limits and docs sit on the agency side, unseen. Separately, an MCP OAuth consent flow for creators (measured, `Consent-*` chunk): route `/app/connect/authorize`, styx `/v1/users/oauth/authorizations/{id}` approve/deny → `redirect_to`, scopes chat:read, chat:write, fans:read, revenue:read, media:sell, media:manage, posts:manage, client kind `local_app`, certified creators only; MCP server host unseen (`mcp.mym.fans` well-known 404). Earlier pass (73 files): Searched: `developers.mym.fans` (CloudFront 403, nothing), `styx.mym.fans/` (403), `mym.fans`/`creators.mym.fans` HTML and 73 JS files (no developer/API-key/OAuth-app/webhook strings besides the first-party Cognito login), `robots.txt` (no docs path), help center `support.mym.fans` (Cloudflare challenge, stopped), web search (only third-party blogs; no developer portal). Partner route: D `https://infloww.com/blog/how-to-scale-on-mym` 2026-11-30 "Infloww is the only CRM with an official mym partnership" and "Infloww Success Managers may qualify for bespoke mym deals"; Infloww app bundle carries a `mymEnter` flag (repo `docs/infloww-layouts/creators-manage.md` row #20). Inferred, not public: a private partner/agency API exists for approved partners. Credential type, scopes, coverage, rate limits: unknown.

## Hosts seen (measured, names only)

- Web: `mym.fans`, `creators.mym.fans`
- API: `styx.mym.fans`, `public.mym.fans/api`, `mym.fans/app/ajax/*`
- Websocket: none; SSE on `styx.mym.fans` (`/v1/messaging/events`)
- CDN/media: `cdn.mym.fans` (build assets), `media.prod-v2.mym.fans` (media, signed path), `cdn.jsdelivr.net`, `cdnjs.cloudflare.com`, `polyfill.io`, `fonts.googleapis.com`, `fonts.gstatic.com`
- Auth/SSO: `auth.mym.fans` (Cognito hosted UI), `cognito-idp`/`cognito-identity` (eu-west-3, AWS SDK strings), Facebook (`connect.facebook.net`), Google
- Challenge: `support.mym.fans` Cloudflare managed challenge; reCAPTCHA (Google)
- Fraud/risk: none seen besides reCAPTCHA
- Telemetry/analytics: `sentry.mym-service.tech`, `mympierreqvocc.dataplane.rudderstack.com`, `cdn.rudderlabs.com`, `api.rudderstack.com`, `static.hotjar.com`, `www.googletagmanager.com`, `consent.cookiefirst.com`
- Payments: only `paypal` strings in the bundle; fan checkout provider unseen
- Other: `support.mym.fans` (Zendesk), `www.trustpilot.com`, embed hosts (youtube, vimeo, soundcloud, mixcloud, twitch, wistia, vidyard, streamable, dailymotion `api.dmcdn.net`, `videodelivery.net`, `cdn.embed.ly`, `noembed.com`), `w.soundcloud.com`, Vonage (key only)

Telemetry beacon paths (measured from config strings; standard SDK paths inferred): Sentry DSN host `sentry.mym-service.tech`, project ids 10 (creators) and 20 (fans) so envelope POST `/api/20/envelope/` and `/api/10/envelope/` (inferred from DSN shape); RudderStack dataplane `mympierreqvocc.dataplane.rudderstack.com` `/v1/batch` (SDK default, inferred); Hotjar `static.hotjar.com` script.

## Appendix: logged-out route strings

156 route strings (fan `/app/*`, `/api/*`, `/v1/*`, `/v2/*`, creators `/app/*`) extracted from the fan and creator entry chunks plus lazy chunks (measured, grep). Listed in `/tmp/mym-triage-routes.txt` (not committed; the bundle strings, no values). Counts: about 68 `/app/*`, 39 `/v1|/v2|/api`, 5 creators.

## Step 1: what the owner provides

Owner decision first: MYM partner route or capture route. Eligibility needs OC on accounts possible.
- Account facts: can a non-French/non-EU owner get a creator account (OC), creator account, one fan account, KYC passed (passport/ID + selfie), payout country.
- Partner route: ask MYM or Infloww for the partner/agency API terms (credentials, scopes, rate limits); none public.
- Capture route: two Chrome profiles (creator on `creators.mym.fans/app`, fan on `mym.fans/app`) per recipe step 1; owner passes reCAPTCHA at login; help center needs a browser for the Cloudflare challenge.
- Roster demand (OC), terms text (owner reads), VPN/country requirements.
