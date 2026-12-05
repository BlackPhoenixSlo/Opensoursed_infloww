# Platform triage

Which site becomes Platform #2. Recipe step 0 (`docs/platform-recipe.md`) writes one row here per site; the owner picks from this table. Terms follow `CONTEXT.md` → Platforms.

## Triage marks

Every scorecard cell except Notes holds exactly one mark, written `<mark> <evidence>`:

| Mark | Means | Evidence it carries |
|---|---|---|
| O | seen logged out on the wire | page, and request host or header name (never a value) |
| D | public doc | URL and `YYYY-MM-DD` |
| OC | owner-confirmed | `owner YYYY-MM-DD` |
| P | asked, pending | who was asked and `YYYY-MM-DD` |
| U | unknown | nothing (bare `U`) |

Training-knowledge remarks are T notes in the Notes column. A T note is never a mark and never moves a cell off U.

Notes also record where each candidate came from. A provenance note is not a mark and is evidence for no column.

Id, time and money units are not columns: they stay unknown until recipe step 3's capture fills the site's Trap list.

## Scorecard

Rows in triage order: Fanvue first, then the other owner-named sites, then the rest. Fanvue's row was filled by the 2026-11-30 step 0 run; every other row is U: no observation has been made yet.

Columns:

- Step 0: signing headers; challenge and where it fires; API host and style; websocket.
- Cost: official creator API (access requirements, creator operations covered); login method; creator DMs and mass messages; creator-side sales visibility; currency and language.
- Gates: accounts/KYC; roster demand; Infloww lists it; terms text (D, the owner judges it).

| Site | Signing headers | Challenge (where) | API host + style | Websocket | Official creator API | Login method | Creator DMs + mass messages | Creator-side sales visibility | Currency + language | Accounts/KYC | Roster demand | Infloww lists it | Terms text | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Fanvue | O no custom signing header name in the 84 public JS chunks of `/` and `/signin`; official API sends `Authorization` + `X-Fanvue-API-Version` only (D `https://api.fanvue.com/docs/authentication/overview.md` 2026-11-30); logged-in web-app calls unseen | O `/signin` HTML references AWS WAF `https://883588753499.edge.sdk.awswaf.com/883588753499/e069b14f6d9b//challenge.js`; curl got 200 on `/`, `/signin`, `/discover`, no challenge page (curl runs no JS); Turnstile loader in sign-in/sign-up chunks, form submit not tried | O `https://api.fanvue.com` (45 refs in public chunks), REST JSON, `/v1/...` paths, Bearer token; OAuth host `auth.fanvue.com`; also D `https://api.fanvue.com/docs/v1/api-reference/overview` 2026-11-30 | O Pusher client library in public chunks (`js.pusher.com`; lib default `ws-<cluster>.pusher.com`), app key and cluster unseen logged out; official API documents webhooks, no websocket (D `https://api.fanvue.com/docs/llms.txt` 2026-11-30) | D `https://api.fanvue.com/docs/authentication/overview.md` 2026-11-30: OAuth2 + PKCE, confidential client, no API keys; creator or agency admin consents; covers chats, mass messages, vault media, earnings/insights, subscribers/followers, webhooks; detail `docs/platform-triage-fanvue.md` | O `/signin` sets `__Host-next-auth.csrf-token` and `fv-auth.callback-url` cookies (names only); chunks offer email + Forgot password, magic link, Google, Facebook, X; Turnstile loader present | D `https://api.fanvue.com/docs/v1/api-reference/send-a-message-as-creator.md` and `send-a-mass-message.md` 2026-11-30: `POST /v1/chats/mass-messages` (scopes `write:chat`, `read:fan`), per-chat send, scheduled sends | D `https://api.fanvue.com/docs/v1/api-reference/get-earnings-data.md` 2026-11-30: `GET /v1/insights/earnings` per-transaction invoices incl. reversals; `creator.payment.*` webhooks (`read:creator`) | D `https://api.fanvue.com/docs/core-concepts/insights-metrics.md` 2026-11-30: amounts in USD cents, `currency: USD`; O `lang="en"` on `/` | D `https://help.fanvue.com/en/articles/9506878-passing-kyc` 2026-11-30: creators need valid in-date government ID or passport plus selfie | U | D `https://www.infloww.com/platforms` 2026-11-30: page names Fanvue | U | owner-named; T: none; step 0 run 2026-11-30, curl + public JS only; no public creator profile fetched (no handle found in sitemap); no signup/submit/captcha |
| MYM | O no signing/HMAC header name in 73 public JS files of `mym.fans/` and `creators.mym.fans/`; custom names `X-Platform`, `Idempotency-Key` (chat POST), axios `X-XSRF-TOKEN`; logged-in traffic unseen | O `support.mym.fans/hc` returned Cloudflare managed challenge "Just a moment" (403) on first curl, stopped; `mym.fans/`, `/app/sign-in`, `/app/register`, creator profile, `creators.mym.fans/` all 200 no challenge; reCAPTCHA keys in fan bundle, submit not tried | O `https://styx.mym.fans` (+ `public.mym.fans/api`, `mym.fans/app/ajax/*.json`), REST JSON `/v1/...` `/v2/...`, Cognito session; `developers.mym.fans` and `styx.mym.fans/` CloudFront 403 | O no websocket string in 73 files; SSE stream `styx.mym.fans/v1/messaging/events` (creators AppShell chunk, read via fetch); creator build chat polling off, fan build polls | O no public developer API; creator bundle has an agency API-key flow (verified agency + signed contract, creator SMS consent, `/v1/users/api-keys/agency-access`, suspend/resume), key host/scopes/limits on the agency side unseen; D `https://infloww.com/blog/how-to-scale-on-mym` 2026-11-30 states an official MYM partnership; detail `docs/platform-triage-mym.md` | O `mym.fans/app/sign-in` and bundle: AWS Cognito (eu-west-3, `auth.mym.fans`), email + password `/v1/users/fan/login`, MFA page, Facebook, Google; cookies `PHPSESSID`, `_locale` (names only) | O bundle routes `/v1/chats`, `/v2/chats/messages`, `/v2/pushes` (mass-message "Push"), creators `/app/chat`; D `https://infloww.com/blog/how-to-scale-on-mym` 2026-11-30 (messaging + Push) | O fan-side `/v1/users/{id}/total_spent`, `/app/ajax/purchase-history.json`; creator income endpoints unseen | O `lang="fr"`, hreflang fr/en/de/it/pl/es/pt/ru on `mym.fans/`; D `https://infloww.com/mym` 2026-11-30 "creator's own currency"; EUR unmeasured | OC owner 2026-11-30: sandbox creator + fan accounts created; creator verification pending (up to 48 h) | U | D `https://infloww.com/mym` 2026-11-30: names mym, "official partner" (`/platforms` was 404 today) | U | owner-named as "MCM", read as MYM; step 0 run 2026-11-30, curl + public JS only; help center challenged, no MYM KYC page read (third-party guide `sirency.com/blog/mym-creator-guide` says passport/ID + selfie, France-only tax notes, no residency limit stated: not a mark); no signup/submit/captcha |
| privacy.com.br | O no custom signing header name in the public Next.js chunks, `/assets/scripts/*.js` and the `privacy-web-auth` web component; auth component sends `Authorization` Bearer and body fields `TurnstileToken`, `clientSignals`; logged-in traffic unseen | O `https://privacy.com.br/auth?route=sign-in` served by Cloudflare (`__cf_bm` cookie name), curl got 200 on `/`(302 to `/auth`), help and legal pages, no interstitial; Turnstile loader `/assets/js/turnstile.js` renders in login and register flows, fires at submit (inferred, not tried) | O API base is runtime-configured (`ENDPOINT_API_AUTH`, `ENDPOINT_API_PROFILE`, `ENDPOINT_API_REFER`), host unseen in static JS; legacy `/Strangler/Login` hand-off; `service.privacy.com.br/ping`; JSON via axios | U | U none found: `/developers`, `/api`, `/docs`, `/openapi.json` redirect to `/`; no API text in 53 help articles or terms; web search 2026-11-30; detail `docs/platform-triage-privacy.md` | O `/auth` auth component: email or CPF + password, Google, Apple, X, 2FA code (`MfaTicket`, `TwoFactorCode`), Turnstile; D `https://privacy.com.br/help/pt/articles/5f4d8582-f760-4399-aa77-a9b110756ca8` 2026-11-30 | D `https://privacy.com.br/help/pt/articles/7af18bcb-ef1f-47d8-b980-d170b5853f13` 2026-11-30: chat, individual or collective messages filtered by followers/expired/top buyers, scheduled sends, auto welcome message | D `https://privacy.com.br/help/pt/articles/959356b1-86a4-453f-bb68-1ad00abb3a17` 2026-11-30: sales statement (extrato) and balance; formats unseen | D `https://privacy.com.br/termos` 2026-11-30: pay-out BRL in Brazil, USD in other countries (also ARS, MXN, COP, CLP, GBP, EUR); O `lang="pt-BR"`, help in pt/en/es | D `https://privacy.com.br/termos` 2026-11-30: Brazilian creators CPF + phone + ID + liveness; International creators nationality + ID + liveness (no CPF); but D `https://privacy.com.br/help/pt/articles/65f5d907-8d12-4c31-a2bb-2e50741f66b2` 2026-11-30: withdrawal by Pix only to an account with the same CPF/CNPJ | U | O `https://www.infloww.com/` 2026-11-30 names OnlyFans, Fansly, Fanvue, mym only; `/platforms` 404 to curl | U | owner-named; step 0 run 2026-11-30, curl + public JS only; no public creator profile fetched (no handle found); no signup/submit/captcha |
| LoyalFans | U | U | U | U | U | U | U | U | U | U | U | U | U | named in `web/src/blog/onlyfans-alternatives.md` |
| FanCentro | U | U | U | U | U | U | U | U | U | U | U | U | U | named in `web/src/blog/onlyfans-alternatives.md` |
| ManyVids | U | U | U | U | U | U | U | U | U | U | U | U | U | candidate source: Infloww blog alternatives list |
| Just for Fans | U | U | U | U | U | U | U | U | U | U | U | U | U | candidate source: Infloww blog alternatives list |
| Fanfix | U | U | U | U | U | U | U | U | U | U | U | U | U | T: candidate from training knowledge only |
| Passes | U | U | U | U | U | U | U | U | U | U | U | U | U | T: candidate from training knowledge only |

## Triage run limits

Step 0 is its own run, invoked by the owner with network allowed. It may only:

- stay logged out: no signup, no form submit, no captcha;
- stop at the first challenge, and record the page and the point where it fired;
- open the landing page, the login page, one public creator profile, public help and public developer docs;
- record request hosts and header names, never values (no header, cookie, query or body value);
- write nothing under any `capture/out/`.

Findings go into the scorecard cells as marks.

## Eligibility

A site is eligible only when all three hold:

- creator DMs exist: D or O;
- accounts are possible: OC;
- no challenge fired on the in-scope pages: O.

A U on any of the three leaves the site ineligible. An ineligible site is never ranked.

## Ranking

Eligible sites rank by roster demand (OC) first, then by an evidenced integration route only. Creator traffic nobody has seen counts as unknown, never as cheap. When no site is eligible the doc reads "insufficient evidence" and nothing is ranked.

Ties and the final pick are the owner's. This doc never picks site #2.

## Open questions

- An official-API site: a whole Shim, or an API client behind the Backend contract?
- Account-id prefixing stays parked through recipe step 3.
- Whether Fanvue is called site #2 or #3 is naming only.

## Status

Insufficient evidence: no site is eligible. Fanvue has creator DMs (D) and no challenge fired (O), but accounts are possible is U (needs OC), so it stays ineligible; the owner must confirm accounts or API credentials (`docs/platform-triage-fanvue.md`). MYM has creator DMs (O) and accounts possible (OC, owner 2026-11-30), but a Cloudflare challenge fired on its help center (O), so it is ineligible under the rule as written; the app pages themselves served no challenge (`docs/platform-triage-mym.md`). privacy.com.br's row was filled the same day (`docs/platform-triage-privacy.md`): creator DMs D, no challenge fired O, accounts possible still U, so it is ineligible too. Every other row is U.
