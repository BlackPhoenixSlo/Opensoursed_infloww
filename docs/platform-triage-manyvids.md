# ManyVids triage evidence (recipe step 0, 2026-12-24)

Run: curl with a generic UA at nice 10, logged out. Visited on `www.manyvids.com`: `/` (age gate), `/Login` (308 then 200), `robots.txt`, and 30 public JS chunks of `/Login` (grep only, never run). Also `help.manyvids.com/hc/en-ca` (challenged, stopped) and `infloww.com/`. 36 requests to ManyVids hosts. No public creator profile opened (request budget spent on chunks). No signup, no form submit, no captcha, nothing under any `capture/out/`. Header and cookie names only.

Labels: measured = seen in fetched HTML/JS; inferred = reasoning.

## Verdict

ManyVids is a Next.js site on Vercel behind CloudFront, with a separate API host `api.manyvids.com` (REST + GraphQL) and an inbox websocket. No public developer API found. Cloudflare managed challenge fired on the help center, so it is ineligible by the doc's rule. Accounts possible is U (needs OC). Eligibility: creator DMs O (inbox routes, creator side unconfirmed), accounts U, challenge fired (help center) so not clean.

## Evidence per column

- Signing headers: measured: no signing/HMAC header name in the 30 chunks. Custom names seen: `x-datadog-trace-id`, `x-datadog-parent-id`, `x-datadog-sampling-priority`, `x-datadog-origin`, `X-B3-TraceId`, `X-B3-SpanId`, `X-B3-Sampled` (tracing, added to calls to `api.manyvids.com`), `x-amz-content-sha256` (upload path), `x-deployment-id`. Viewer fetch uses `credentials: include` (cookie auth). Logged-in traffic unseen.
- Challenge: measured: `www.manyvids.com/`, `/Login`, `robots.txt` all 200/308, no challenge page (curl, no JS). `/Login` HTML loads AWS WAF `https://3cbe7301ab0f.edge.sdk.awswaf.com/.../challenge.js` and `https://www.google.com/recaptcha/enterprise.js` (reCAPTCHA Enterprise; fires at submit, inferred, not tried). Cloudflare managed challenge fired on `https://help.manyvids.com/hc/en-ca` (403, header name `cf-mitigated: challenge`, "Just a moment"), first fetch; stopped, not retried. The root `/` serves an 18+ age gate ("ENTER" / "I'M NOT OVER 18"), not a bot challenge.
- API host + style: measured: `https://api.manyvids.com` (also `https://dev.api.manyvids.com` in an allowlist). GraphQL `https://api.manyvids.com/graphql`; REST `/user/viewer` (cookie), `/auth/token/v1`, `/auth/viewer/v1`, `/auth/logout/v1`, `/auth/agekey/*`, `/inbox`, `/creator-analytics/event`. Feature flags `https://ff.manyvids.com/flags/v1/manyvids-next.json`.
- Websocket: measured: `wss://api.manyvids.com/inbox/wss/` in chunk `207vparsrleac.js`, beside REST `https://api.manyvids.com/inbox` with `/v1/rooms`, `/v1/room-messages`, `/v1/message`, `/v1/read`, `/v1/upload`, `/v1/report`. Frames unseen.
- Official API: none found. `help.manyvids.com` challenged; web search 2026-12-24 for "ManyVids developer API documentation" returned only third-party Apify scrapers (they call an internal API). No developer host probed. Cell U.
- Login: measured: `/Login` and `/Login/email` routes, `/2FA`, `/forgo...` (forgot), `/Create-Free-Account`; token endpoint `/auth/token/v1`; reCAPTCHA Enterprise + AWS WAF; age-key verification `/auth/agekey/create/v1`, `/start-verification/v1`. Social login not read.
- DMs + mass messages: measured: inbox routes above (viewer bundle; creator side unconfirmed). Mass message route unseen. Cell marked O for DMs only.
- Sales visibility: measured only `/creator-analytics/event(-batch)` (usage telemetry, not sales). Cell U.
- Currency + language: measured `lang="en"` on `/`; help links `en-ca`. Currency unseen. Cell: O lang only.
- Accounts/KYC: U (help center challenged, no public doc read).
- Roster demand: U.
- Infloww lists it: D `https://infloww.com/` 2026-12-24 (www redirects 308 to apex): names OnlyFans, Fansly, Fanvue, mym; ManyVids not named (0 matches). `/platforms` 404.
- Terms text: U.

## Hosts seen (measured, names only)

- Web: `www.manyvids.com`
- API: `api.manyvids.com`, `dev.api.manyvids.com`; websocket `api.manyvids.com/inbox/wss/`
- CDN/media: `cdn3.manyvids.com`, `cdn5.manyvids.com`, `img.manyvids.com`, `logos.manyvids.com`, `assets.vidchat.manyvids.com`, two `cloudfront.net` hosts
- Challenge: `help.manyvids.com` Cloudflare; `3cbe7301ab0f.edge.sdk.awswaf.com`; `www.google.com/recaptcha`
- Telemetry/flags: `us.i.posthog.com`, `app.posthog.com`, Datadog browser agent, `va.vercel-scripts.com`, `ff.manyvids.com`, `e.manyvids.com`
- Help: `help.manyvids.com` (Zendesk-style `/hc/en-ca`)

## T notes (training knowledge, not marks)

- T: ManyVids is a clip store with fan messaging, payouts in USD, creators verified by ID.

## Step 1: what the owner provides

- Creator account (OC) and ID verification outcome, payout country; one fan account.
- Whether DMs and mass messages ("blast") exist for the owner's creator account.
- Browser pass of the Cloudflare help-center challenge to read KYC and payout pages.
