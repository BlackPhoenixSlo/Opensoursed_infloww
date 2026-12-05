# privacy.com.br triage evidence (recipe step 0, 2026-11-30)

Run: curl with a browser-like UA at nice 10, logged out, plus public help/legal pages. Visited: `privacy.com.br/` (302 to `/auth?route=sign-in`), `/login` (same page), `/help/pt` and its 53 articles, `/termos`, `/politicaPLDAML`, `/centroTransparencia`, `/howitworks`, `/about`, `/robots.txt`, `/sitemap.xml`, `www.infloww.com/` and `/platforms`. Read 12 Next.js chunks, 9 `/assets/scripts/*.js`, `/assets/js/turnstile.js`, and the `privacy-web-auth` login web component (`modules.privacy.com.br`) for hosts and header/field names. No signup, no form submit, no captcha, nothing under any `capture/out/`. No public creator profile fetched (no handle in sitemap or robots). Values of headers/cookies/queries/site keys not recorded. Route and API string inventory: scratch `.scratch/privacy/bundle-notes.md` (not shipped).

Labels: measured = seen in fetched HTML/JS/docs; inferred = reasoning.

## Verdict

Creator DMs and mass messages exist (D, help article). No official API found. No challenge fired on any logged-out page (curl 200; Turnstile is loaded on demand in the auth form, and only fires at submit, inferred). Accounts: the terms define a non-Brazil creator track ("Pessoas Fisicas Internacional": nationality, ID document, face liveness; no CPF, no phone) and pay-out in USD for "other countries" (D terms). But the help center says withdrawals go by Pix only to a bank account with the same CPF/CNPJ as registered (D), and the Pix balance help line is Brazil-only. So how a foreigner is actually paid is contradictory in public text: unknown, needs the owner to try. Accounts possible stays U (needs OC). Surface is pt-BR, Brazilian legal entities (BVI + Lisbon), BRL.

## Evidence per column

- Signing headers: measured: no custom signing header name in the public JS. Auth component sets `Authorization: Bearer`; request body fields seen: `TurnstileToken`, `clientSignals`, `MfaTicket`, `TwoFactorCode`. Logged-in app traffic unseen (inferred: a capture is needed for any signer).
- Challenge: measured: curl got 200 on `/auth`, help and legal pages, no interstitial; Cloudflare in front (`server: cloudflare`, `__cf_bm` cookie name, bot management). Turnstile (`challenges.cloudflare.com/turnstile/v0/api.js`) is loaded by `/assets/js/turnstile.js` and rendered by the auth component with per-flow config (flows `login`, `register`; modes server-set); token sent as `TurnstileToken` on login/register submit (inferred fires at submit; not tried). No challenge fired.
- API host + style: measured: auth/profile/referral API bases are runtime settings (`ENDPOINT_API_AUTH`, `ENDPOINT_API_PROFILE`, `ENDPOINT_API_REFER`), host unseen in static JS (`api.privacy.com.br` exists, returns Cloudflare 530 to curl, not an inferred app host). Legacy session hand-off at `privacy.com.br/Strangler/Login` (token query), so the web app is Next.js + legacy backend. Style: JSON over axios (REST-like), GraphQL unseen.
- Websocket: U for a measured lib: the chat realtime transport is behind login. Public JS: no socket.io/pusher/firebase/signalr strings (only the word "ably" in one chunk, library unconfirmed).
- Official API: none found, below.
- Login: measured: email or CPF plus password; Google; Apple; X (TikTok flag `TIKTOK_LOGIN_ENABLED` present); 2FA authenticator code (`MfaTicket`+`TwoFactorCode`); Turnstile in login and register (D `https://privacy.com.br/help/pt/articles/5f4d8582-f760-4399-aa77-a9b110756ca8` 2026-11-30 for signup methods).
- DMs + mass messages: D `https://privacy.com.br/help/pt/articles/7af18bcb-ef1f-47d8-b980-d170b5853f13` 2026-11-30: Chat; "+" sends "mensagens individuais ou coletivas" filtered by followers, expired, top buyers; calendar schedules sends; welcome message auto; paid media in chat, audio, video calls.
- Sales visibility: D `https://privacy.com.br/help/pt/articles/959356b1-86a4-453f-bb68-1ad00abb3a17` 2026-11-30 ("Entenda seu extrato de vendas"), and `3d7331b2-5f11-447c-b579-b525556b81f9` (Meu Privacy > Extrato, Resumo > Vendas Internacionais). Format and ids unseen.
- Currency + language: D terms `https://privacy.com.br/termos` 2026-11-30: creator pay-out by location: BR BRL, AR ARS, MX MXN, CO COP, CL CLP, UK GBP, EU EUR, other countries USD; platform cut 20%. O `lang="pt-BR"`; help available in pt, en, es (sitemap hreflang).
- Accounts/KYC: D `https://privacy.com.br/termos` 2026-11-30: Brazilian creators: CPF, mobile phone, nationality, ID (RG/CNH/RNM/RNE), face liveness; International creators: nationality, ID document, liveness (no CPF listed). D `https://privacy.com.br/politicaPLDAML` 2026-11-30: KYC incl. document + liveness + PEP/sanctions; Receita Federal lookup only for Brazil residents. Pay-out: D `.../articles/65f5d907-8d12-4c31-a2bb-2e50741f66b2`: Pix withdrawal to account with the same CPF/CNPJ, min R$ 30, 15 days hold on card/international sales. Foreign bank/USD payout route: not described in the help center (unknown).
- Fan requirements: D `.../articles/02f65ec8-fb6f-4fb8-b80d-ba1c8d252e51` 2026-11-30: Pix is for national accounts with CPF only (cap R$ 2,000); card caps R$ 200 per purchase; abroad top-up with crypto; CPF asked "when required" for some profiles/features (terms).
- Infloww lists it: O `https://www.infloww.com/` 2026-11-30 names OnlyFans, Fansly, Fanvue, mym only; `/platforms` returned 404 to curl (earlier Fanvue run read it). Privacy.com.br not named.
- Roster demand, terms text: U (terms read for KYC only; ban/automation clauses not read; owner judges).

## Official API (none found)

Looked: `privacy.com.br/{developers,developer,api,docs,api-docs,openapi.json}` (all 308 to `/`), `/swagger` 403, `help.privacy.com.br` (302 to `/help`), sitemap and robots (none), 53 help articles (no API/webhook text), terms (no API clause), web search 2026-11-30 (only unrelated Privacy.com US cards). No portal, no OAuth/API keys, no scopes, no webhooks, no rate limits published. Capture route only.

## Hosts seen (names only)

- Web: `privacy.com.br` (Next.js, Cloudflare), `blog.privacy.com.br`, `privacystore.com.br`
- API: runtime-configured (unseen); `service.privacy.com.br` (`/ping` reachability probe); `api.privacy.com.br` exists (530 to curl)
- Websocket: none seen logged out
- CDN/media: `cdn.privacy.com.br`, `modules.privacy.com.br` (web components, 403 at root), `cdnjs.cloudflare.com`, `cdn.jsdelivr.net`
- Auth/SSO: `appleid.cdn-apple.com` (Apple sign-in SDK); Google and X via popup (hosts unseen); `/Strangler/Login` same-origin
- Challenge: Cloudflare (`__cf_bm`), `challenges.cloudflare.com` (Turnstile)
- Fraud/KYC (permissions-policy header): `api.sumsub.com`, `saas.veriff.com`, `cadastro.io`, `cadastro.combateafraude.com`, `widget.legitimuz.com`, `verify.legitimuz.com`
- Telemetry/analytics: Cloudflare Zaraz events via `privacy.com.br/cdn-cgi/zaraz/` (inferred), `dataLayer`; Datadog hosts only in CSP frame-ancestors (`*.datadoghq.com/.eu`, `browser-intake-datadoghq.com/.eu`)
- Payments: none loaded logged out (checkout providers unseen)
- Other: `fonts.googleapis.com`, social links `www.instagram.com`, `www.facebook.com`, `twitter.com`, `www.youtube.com`

## Step 1: what the owner provides

Owner decision first: is a non-Brazil creator pay-out route acceptable (Pix-only withdrawal is documented; USD pay-out only in terms)? Needed:
- One creator account (International track if the owner is outside Brazil): email, ID document, face liveness (owner-side), then a withdrawal route confirmed with Privacy support. This settles accounts possible (OC).
- Creator + fan accounts on two Chrome profiles per recipe step 1 (fan card cap R$ 200; Pix needs a CPF, crypto top-up abroad), and a pass through Turnstile at login by the owner.
- Chat/mass-message and earnings routes need a capture: no API.
- OC cells still needed: accounts possible, roster demand. Both U.
