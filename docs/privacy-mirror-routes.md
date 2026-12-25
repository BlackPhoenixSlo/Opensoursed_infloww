# privacy.com.br Mirror routes (logged out, 2026-11-30)

Route and capture notes behind the Privacy Manager Mirror (`/privacy-manager/*`, built); the passes below are the 2026-12-02/03 sitting log. Plan: `fansly/capture/mirror_plan.privacy.json`, rig site `CAPTURE_SITE=privacy` (`fansly/capture/sites.py`). Triage evidence: `docs/platform-triage-privacy.md`.

Method: curl with a browser UA at nice 10, logged out, GETs of public pages and static assets only (no signup, form, captcha; no cookie/header/query/token values kept). Read: `robots.txt`, `sitemap.xml`, the HTML of `/auth`, `/login`, `/becomeCreator` (301 to `/becomecreator`), all 52 linked `/help/pt` articles, 12 Next.js chunks, 9 `/assets/scripts/*.js`, the `privacy-web-auth` web component. The app is Next.js App Router built with Turbopack: no `_buildManifest.js`, so the logged-in route table is not in public JS. Logged-in routes come from `robots.txt` Disallow lines and JS strings; UI names come from help articles.

Labels: measured = the string is in a fetched file (source named); inferred = reading of names, or a URL guessed for a UI name.

## Counts

- Planned routes: 44 pages: 43 measured (20 robots Disallow, 1 JS string, `/` and `/settings/creator` from the tracer, 3 links in the saved B3 pages, 9 settings rows clicked in pass C, 8 account-menu links in pass C), 1 inferred (`/posts/{postId}` id segment).
- Out of scope: 23 measured route strings plus the public legal/institutional pages (below), never navigated.
- UI names with no known URL (measured in help articles): 13, each mapped to a URL, a State with an opener, or a named reason (below).
- Plan: 136 rows = 44 pages + 92 States; 5 tracer pages (`home`, `chat`, `myprivacy`, `vault`, `settings`) + 2 tracer States (`chat/state-filters`, `chat/state-thread`); 89 optional (the 9 account-menu/settings rows added in pass C are optional, default state only). The thread rows needing the live socket (`chat/state-thread`, `-vault-picker`, `-gif-picker`, `-emoji-picker`) are optional with a `synthetic` reason: the socket stays closed (receive-only gate shelved), so the thread pane comes from a synthetic thread fixture at generation. `gate.py plan --check` with `CAPTURE_SITE=privacy`: `plan OK: mirror_plan.privacy.json, 44 pages, 92 states, 0 error(s)`.
- Link harvest (`sites.PRIVACY.link_pages`): `chat`, `myprivacy`, `settings` and pages under `settings/`. `home` is left out: its feed links 11 other creators' `/profile/<x>` (measured, B3 save), which no plan row can cover; its one other link, `/topcreators`, is planned by hand. `vault` had no same-origin links (measured).
- User media (`sites.PRIVACY.user_media_labels`): host labels `image` and `video`. `image.privacy.com.br` (61 requests) and `video.privacy.com.br` (1) are in the B3 gate log (measured); that they serve creator/fan media and not UI art is inferred from the names, so they are never kept as assets.

## Creator routes (in the plan)

| route | what it is | label | plan |
|---|---|---|---|
| `/` | feed / landing after login | measured (Tracer facts A, B, B2: signed-in landing) | tracer; 25 States |
| `/topcreators` | Em Alta rankings ("Top Creators"), `?type=overall` | measured (link in the saved B3 `home` page) | optional |
| `/profile/{username}` | own public profile (bio menu, friends bar, plans) | measured (JS `/profile/${e}` in `paymentTracking.js` and a chunk) | 5 States |
| `/{username}/tips` | tips on a profile | measured (robots `/*/tips`) | optional |
| `/{username}/live` | a profile's live | measured (robots `/*/live`) | optional |
| `/posts/{postId}` | single post | measured prefix (robots `/posts/`), id segment inferred | optional; 2 States |
| `/chat` | chat inbox ("Área do Creator", help); a thread opens in-pane at `/chat` (`chat/state-thread`, opener a thread row) | measured (robots `/chat`; help "Como usar o Chat"; `nav /chat/<id>` redirects to `/chat`, B3) | tracer; 22 States (11 thread States) |
| `/accountstatus` | account status (chat header icon) | measured (link in the saved B3 `chat` page) | 0 |
| `/myprivacy` | Meu Privacy: left nav Summary, Statement, Subscribers, Superfans, Stats, Live, Accesses | measured (robots `/myprivacy`; help "Meu Privacy > Extrato", "Meu Privacy > Resumo > Vendas Internacionais"; left nav B) | tracer; 15 States |
| `/banco` | Meu Banco: saldo nacional/internacional, Pix key, saque, extrato de saques | measured (robots `/banco`; help "Definições > Meu Banco") | 4 States |
| `/vault` | saved media ("acervo de mídias salvas") | measured (robots `/vault`) | tracer; 6 States |
| `/colecoes` | collections | measured (robots) | 1 State |
| `/postsarquivados` | archived posts | measured (robots) | 0 |
| `/lixeira` | trash | measured (robots) | 0 |
| `/agendado` | scheduled posts | measured (robots; help "Como agendar uma publicação") | 2 States |
| `/creator-hub` | creator hub | measured (robots) | 0 |
| `/live` | lives | measured (robots) | optional |
| `/follow` | followers / following | measured (robots); content inferred | 1 State |
| `/meeting` | 1:1 video call room | measured (robots); content inferred from help "Videochamada 1:1" | optional |
| `/notificacao` | notifications (Mimo filter, help) | measured (robots; help "Mimo") | 3 States |
| `/referrals` | creator referral link | measured (robots; help "Como funciona o link de indicação") | 0 |
| `/mywallet` | Carteira (fan wallet, Pix top-up) | measured (robots; help "Conheça a Carteira") | optional; 1 State |
| `/subscriptions` | my subscriptions (fan side) | measured (robots) | optional |
| `/becomecreator` | become creator (existing creator: likely redirect) | measured (robots; JS `/becomeCreator`, 301 to `/becomecreator` measured) | optional |
| `/verificacao-identidade` | identity verification (KYC vendors) | measured (robots) | optional; a visit may start a KYC session (write: halts) |
| `/settings/creator` | Definições / Configurações (`/settings` redirects here) | measured (robots `/settings`; help; B2/B3 landing) | tracer; 13 States |
| `/settings/my-profile` | own profile settings ("See profile") | measured (link in the saved B3 `settings` page) | 0 |
| `/settings/restrictions` | Restricted subscribers | measured (settings row, pass C) | 0 |
| `/settings/partners` | Partners | measured (account menu, pass C) | 0 |
| `/promotion` | Offers | measured (account menu, pass C) | 0 |
| `/calendar` | Calendar | measured (account menu, pass C) | 0 |
| `/collabs` | Collabs | measured (account menu, pass C) | 0 |
| `/notes` | Notes | measured (account menu, pass C) | 0 |
| `/content-leak-report` | content leak report | measured (account menu, pass C) | 0 |
| `/documentos` | documents | measured (account menu, pass C) | 0 |
| `/bug-report` | bug report (never submit) | measured (account menu, pass C) | 0 |
| `/settings/personal` | settings row Personal Data | measured (pass C click) | 0 |
| `/settings/security-menu` | settings row Security (accesses list) | measured (pass C click) | 2 States, optional |
| `/settings/refer` | settings row Referral Link | measured (pass C click) | 0 |
| `/settings/privacy` | settings row Privacy | measured (pass C click) | 0 |
| `/settings/chat-settings` | settings row Automations (view only) | measured (pass C click) | 0 |
| `/settings/subscription` | settings row Subscription prices | measured (pass C click) | optional |
| `/settings/theme` | settings row Theme | measured (pass C click) | optional |
| `/settings/language` | settings row Language | measured (pass C click) | optional |

## UI names with no known URL (help articles, measured)

Each maps to a URL, a State with an opener, or a named reason. The B2/B3 controls live in open shadow roots, which `drive.py` selectors now pierce. If a planned click navigates instead, `save` refuses on the URL and the coordinator adds a page row.

| UI name (pt-BR, as in help) | help article | maps to |
|---|---|---|
| Menu principal (Meu Privacy, Definições, Ajuda, Tornar-se Criador) | `34234d36…`, `d0b27854…`, `0fd60e61…` | State `home/state-main-menu`; its items go to `/myprivacy`, `/settings/creator`, `/help` (out of scope), `/becomecreator` |
| foto de perfil menu (Definições at the end) | `56d6cbee…`, `3677c9c4…` | State `home/state-avatar-menu` |
| nova publicação: mídias, legenda, enquete, questionário, comentários, mídia de prévia, valor, calendário | `aab50adb…`, `f715f15a…` | States `home/state-post-create`, `home/state-composer-*` |
| três pontinhos > Editar / Excluir | `7692ca44…` | States `home/state-post-menu`, `-post-edit`, `-post-delete-confirm` |
| lupinha (search) | `7cd8c12f…` | State `home/state-search` |
| Em Alta (rankings) + feed carousel | `e9ee3aff…` | URL `/topcreators` (page `topcreators`, measured link) + State `home/state-em-alta-carousel` (Top Creators block) |
| menu inicial bottom centre (phone) | `65f5d907…` | State `home/state-phone-menu`, skipped: no viewport verb (Variant rows) |
| Chat top icons: "+", calendário, engrenagem, filtros | `7af18bcb…` | States `chat/state-new-message`, `-schedule`, `-settings`, `-filters` (tracer); the header's "Account status" icon is URL `/accountstatus` |
| in-chat: áudio, fotos/vídeos, videochamada paga, acervo, solicitação de mídia, GIFs, emojis | `7af18bcb…`, `fc2aad61…`, `a1e5239b…` | States `chat/state-thread-*`, opener: open a thread (`chat/state-thread`, a thread row; in-pane, URL stays `/chat`) |
| Extrato filters: Período, Forma de pagamento, Tipo de entrada, Situação | `959356b1…` | States `myprivacy/state-extrato-*`, opener: left nav Statement, then the filter |
| Meu Banco: saldo nacional/internacional, chave Pix, saque, extrato de saques | `c00a1923…`, `65f5d907…` | URL `/banco` + States `banco/state-*` |
| Configurações > Dados Pessoais; Segurança e Privacidade; Habilitar verificação em dois fatores; Link de Indicação; Excluir Conta; Meus Cartões | `d0b27854…`, `cd00fd0a…`, `56d6cbee…`, `0fd60e61…`, `3677c9c4…`, `02f65ec8…` | States `settings/state-*` on `/settings/creator` (rows have no hrefs, B: click rows); Meus Cartões `settings/state-cards` (optional): location unknown, no link in the five saved pages (light or shadow); learnable in pass C |
| Programa de Afiliados (commission %, approval mode; "na plataforma") | `b96daa8b…` | State `settings/state-affiliates` (optional): location unknown, no link in the five saved pages (light or shadow); learnable in pass C |

## Out of scope (measured, never navigated)

- Session / auth (a visit can end the session or start a login): `/auth` (`?route=sign-in`, `sign-up`, `recovery-password`), `/auth/authorize`, `/auth/recovery-password` (help links `/v2/auth/recovery-password`, 301 measured), `/login`, `/redefinesenha`, `/cadastro`, `/Strangler/Login`, `/strangler/Signout`, `/strangler/Authorize`, `/qr`, `/tiktok`.
- Verification callbacks: `/age-verification`, `/age-verification-callback`.
- Fan purchase / checkout / chat to a creator: `/me/acquisitions/<a>/<b>` (JS), `/checkout/` (sitemap), `/*/chat` (robots).
- Staff / API: `/admin`, `/api/` (robots).
- Public, logged-out: `/help/<lang>`, `/help/<lang>/categories/<uuid>`, `/help/<lang>/articles/<uuid>`, legal and institutional pages (`/termos`, `/privacidade`, `/about`, `/brand`, `/contato`, `/howitworks`, `/centroTransparencia`, `/politica*`, `/dmca`, `/usc2257`, sitemap policy pages).
- Framework: `/sw.js`, `/manifest.webmanifest`.

## Telemetry fakes (`sites.PRIVACY.telemetry`)

A fake answers 204 inside the browser; nothing leaves. Exact (host, path), POST only. No allow (continue) exists for any `privacy.com.br` write.

| host | path | label |
|---|---|---|
| `privacy.com.br` | `/cdn-cgi/zaraz/t` | measured in pass A (15 hits) |
| `privacy.com.br` | `/api/log-exception` | measured: a chunk's error reporter calls `navigator.sendBeacon("/api/log-exception", …)` and falls back to `fetch("/api/log-exception", {method: "POST", keepalive: true})`; the gate's stub makes sendBeacon return false, so the fetch is what the gate sees; did not fire in pass A, kept because the call is in the bundle (Datadog had no SDK call, so it was dropped) |
| `www.google.com` | `/ccm/collect` | measured in pass A (10 hits) |
| `ad.doubleclick.net` | `/ccm/s/collect` | measured in pass A (2 hits) |
| `privacy.com.br` | `/api/track` | measured in pass A (4 hits) |
| `service.privacy.com.br` | `/event-logger-queue-receiver/queued-message/send` | in `sites.PRIVACY.telemetry` |

Datadog intake (CSP host only) never fired in pass A, so it is not faked and halts if it ever does. On-open fake (`gate.ON_OPEN`): `service.privacy.com.br/mediavideotoken/generate` answers `{"content":""}` (the media hub reads `data.content` as a video token).

Halts on purpose (writes, measured): `POST /api/theme` (`themeManager.js` `reportThemeChange`, fired by any theme switch), any other path on `service.privacy.com.br`, `api.privacy.com.br`, `modules.privacy.com.br`, Turnstile.

GET-only, nothing to fake: `service.privacy.com.br/ping` (4 s reachability probe), `/cdn-cgi/zaraz/s.js`, `/assets/js/turnstile.js`, `challenges.cloudflare.com/turnstile/v0/api.js`, fonts, cdnjs/jsdelivr libs.

Not covered (any of these firing halts the sitting and names the host; add it then): the support chat bubble ("Olá! Como podemos te ajudar?", vendor unseen), GTM/GA if `dataLayer` loads a tag, pixels run client-side (Zaraz normally runs them at the edge, inferred), the realtime chat transport (WebSockets are stubbed closed; an HTTP fallback would halt).

## Hosts (names only)

- Web: `privacy.com.br` (Next.js + legacy "Strangler" backend, Cloudflare). `www.` unseen.
- API: runtime settings `ENDPOINT_API_AUTH`, `ENDPOINT_API_PROFILE`, `ENDPOINT_API_REFER` (values unseen); `service.privacy.com.br` (`/ping`); `api.privacy.com.br` exists (530 to curl).
- Components / CDN: `modules.privacy.com.br`, `cdn.privacy.com.br`, `cdnjs.cloudflare.com`, `cdn.jsdelivr.net`, `fonts.googleapis.com`.
- Challenge: Cloudflare bot management, `challenges.cloudflare.com` (Turnstile at login).
- KYC (permissions-policy): `api.sumsub.com`, `saas.veriff.com`, `cadastro.io`, `cadastro.combateafraude.com`, `widget.legitimuz.com`, `verify.legitimuz.com`.
- Rig: `api_origin` is `https://service.privacy.com.br` (Tracer facts); `body_hosts` (`record.py` matches by substring) covers every `*.privacy.com.br`.

## Checklist coverage (recipe deep-details checklist, pre-sitting)

Re-run on the revised plan after the tracer (spec story 12): `plan --check` checks only the required list, not this checklist.

| checklist row | plan ids | not planned: reason |
|---|---|---|
| Routes: nested and id routes, redirects, landing tab | all 44 pages; id: `profile`, `profile/tips`, `profile/live`, `post`; nested: `settings/my-profile` and the eight settings row pages; redirect: `becomecreator`, `settings` (`/settings` → `/settings/creator`); landing: `home` (measured), `myprivacy/state-extrato`; in-pane thread: `chat/state-thread` | |
| Dialogs (teleported, per opener page), confirm modals, toasts | `home/state-post-create`, `-post-edit`, `-post-delete-confirm`, `profile/state-edit`, `chat/state-new-message`, `chat/state-welcome-editor`, `chat/state-thread-paid-media`, `-thread-video-call`, `-thread-media-request`, `banco/state-pix-key`, `-withdraw`, `colecoes/state-create`, `mywallet/state-recharge`, `settings/security/state-password`, `-2fa`, `settings/state-delete-account`; per opener: vault picker on `home/state-composer-vault-picker` + `chat/state-thread-vault-picker`, post menu on `home`, `profile`, `post`, media viewer on 4 pages | success/error toasts: need a write or a failed request; the gate halts writes |
| Dropdowns, sort/filter, kebab (own + others'), avatar menu, phone overlays | `home/state-main-menu`, `-avatar-menu`, `-notifications-menu`, `-post-menu`, `profile/state-bio-menu`, `-post-menu`, `post/state-menu`, `chat/state-filters`, `-new-message-recipients`, `chat/state-thread-menu`, `myprivacy/state-extrato-period`, `myprivacy/state-extrato-payment-method`, `myprivacy/state-extrato-entry-type`, `myprivacy/state-extrato-status`, `vault/state-filter`, `-item-menu`, `-select`, `agendado/state-post-menu`, `settings/theme`, `settings/language` (pages) | others' kebab: the creator's own feed holds own posts (inferred), add if the tracer feed shows others'; phone overlays: Variant rows below |
| Tabs, chips, date/period pickers (past + future), calendar month + day | tabs: `myprivacy/state-extrato`, `-resumo`, `-resumo-international`, `-subscribers`, `-superfans`, `-stats`, `-live`, `-accesses`, settings row pages `settings/personal`, `-security`, `-privacy`, `-refer`, `-chat-settings`, `-subscription-prices`, `banco/state-international`, `-withdrawals`, `follow/state-tab`, `notificacao/state-type-tab`; chips: `notificacao/state-mimo-filter`; past: `myprivacy/state-extrato-period`; future: `home/state-composer-schedule`, `chat/state-schedule-day`, `agendado/state-calendar-day`; month: `chat/state-schedule`, `agendado` | |
| Hover tooltips, "i" icons, chart tooltips, focus | `myprivacy/state-info-tooltip` | hover: `drive.py` has no hover verb; focus: styles come with the captured CSS |
| Empty, loading, error + Retry, disabled with reason | empty: `chat/state-empty-filter`, `myprivacy/state-extrato-empty`, `vault/state-empty`, `notificacao/state-empty`, plus empty-only rows (LAUNCH default); loading: `home/state-loading` | error + Retry: needs a failed read, the gate has no read fault; disabled controls: in page dumps, reasons on the Inert list (spec story 26) |
| Infinite scroll, sticky header, story player, media viewer | `home/state-media-viewer`, `profile/state-media-viewer`, `vault/state-media-viewer`, `chat/state-thread-media-viewer` | infinite scroll: a static copy shows the first page; sticky header: CSS, captured with stylesheets; story player: no stories feature in the help articles (inferred) |
| Composer tools: poll, quiz, expiry, target, labels, format, tags, vault picker, upload, price | `home/state-composer-*` (poll, quiz, schedule, price, preview-media, comments-toggle, vault-picker, upload, audio); target: `chat/state-new-message-recipients`; price: `chat/state-new-message-price`; `vault/state-upload` | expiry, labels, format, tags: not in the help articles, add if the tracer composer shows them; upload progress: needs a file pick (write) |
| Number formats, cents, masked fields, line breaks | no own rows; seen in `chat`, `notificacao`, `follow` (counts), `myprivacy/state-extrato`, `banco`, `settings/subscription` (BRL), `home/state-balance` (balance amounts), `settings/personal`, `settings/state-cards`, `banco/state-pix-key` (masked), `chat/state-thread`, `profile` (line breaks) | counts and amounts become `data-oi-count` templates (spec story 21) |
| Dark first paint, theme switch, phone breakpoints | `settings/theme` (page, no choice) | dark, phone menus: Variant rows below; theme switch POSTs `/api/theme` (halts) |
| Identity (page, title/aria/alt, per row), All-models, dead session, no creator | page: `accountstatus`, `settings/my-profile`, `profile`; per row: `chat`, `chat/state-thread`, `chat/state-thread-fan-panel`, `follow`, `topcreators` | generator swap (story 20) and frame (story 32), not rows; All-models: none (story 32); dead session: capturing it ends the session (rule 14), sign-out refused; no creator: frame hint (story 32) |
| CSS chunks, fonts, icon fonts | none | collected per session from the network log (story 15); not shipped until licensed (story 22) |
| Writes: body, undo, read-back, Not-yet list | none | recipe step 8, own planning run; Not-yet list = Click sweep Inert list (story 26) |
| Scrub: ids, emails, IPs, signed URLs, `--check` | none | Leak guard + `--check` (stories 18, 23) |

## Variant rows: decision

`home/state-phone-menu`, `chat/state-phone-floating-menu`, `home/state-dark` are `skip`ped with a tooling reason; no viewport verb or dark-capable `save` gets built (YAGNI).

- `home/state-dark`: `save` refuses non-light; dark is reachable only by emulated `prefers-color-scheme` with theme "system" (`themeManager.js`; an explicit switch POSTs `/api/theme`). The app's head boot script supplies dark (spec story 33).
- The two phone menus: no viewport verb opens them, and captured CSS cannot supply an overlay absent from the capture. Known gap, not covered; listed as Not-mirrored controls on the Inert list (spec story 26).

## Rig gaps seen in the sitting

- Thread opener: the thread opens in-pane by clicking a row (`nav /chat/<id>` redirects to `/chat`, B3). Under the gate the list stays skeleton (socket stubbed), so `chat/state-thread` has no row to click until a pass C finds a list that renders; the click fence also needs every chat at zero unread.
- Selectors: `tclick`, `wait`, `save --settled`/`--reset-gone`, `links`, `text`, `probe` search light DOM first, then every open shadow root (closed roots stay unreachable; `links`/`probe` mark shadow hits with `~`). `body` and `html` count as visible, so `--settled body` works.
- Identity: `readers.privacy_creator` reads `/profile/users/me/context` (`fansly/capture/readers.py`).
- On-open fakes are per site (`gate.ON_OPEN`); Privacy fakes `service.privacy.com.br/mediavideotoken/generate` (Tracer facts).
- Bundle hash: Turbopack chunks have no `main-<hash>.js`, so `bundle_hash` is empty; the build id is the `?v=<timestamp>` asset query and `x-deployment-id`.
- Dark and phone rows: skipped, see Variant rows.
- `CAPTURE_SITE=privacy gate.py plan --check` validates the Privacy plan against `required_routes`/`required_states` (every page and State) and names the file.
- Plan `via`: a State opened from another State names it (`via`, a State under the same parent; chains allowed, no loops; `plan --check` enforces). All 10 `chat/state-thread-*` are `via chat/state-thread`; composer, post-menu, new-message, schedule, extrato, resumo and password sub-States carry theirs too.
- Generator: `scripts/privacy-mirror.mjs` routes each captured page and link by its plan page URL and `nav` path (`/settings` → `settings`), so `/chat/<id>` maps nowhere; the section table `scripts/privacy-mirror/sections.mjs` puts each plan page under one nav section (a captured page outside it fails the run), and `--check` reconciles manifest ids (`PRIVACY_MIRROR_ENTRIES`), HTML files, the pages table and routes one to one. A page that lands on a route another captured entry's own URL lands on (`/live` → `/`, `/notificacao` → `/creator-hub`) gets no page: its URL links to that route, its States follow it, and it is listed in `PRIVACY_MIRROR_REDIRECTS`; a landing path no plan page maps (`/bug-report` → `/bugreport`) routes by the entry's own URL and links there; a landing no captured entry owns and no plan page maps still fails. An entry with an empty `bundle_hash` is read as the manifest's build. A State wires from its `via` State (else its parent page) by its opener selector (`tclick <selector>` with an optional ` (note)` or ` on /path` reads as `<selector>`; `:not(<simple>)` allowed); a prose opener publishes the State as a deep link only, unwired from its parent and counted, but its backdrop and close controls still lead back; a State whose opener resolves to the same control as an earlier State's opener on the same page or State gets no page and is listed in `PRIVACY_MIRROR_REDIRECTS` onto that State (one control opens one thing); and only States opened from the same page or State link to each other. Plan `wire` gives a State whose capture opener is prose a plain selector to wire from (refused when the capture opener is already a selector or the wire is not one); plan `same` lists a real duplicate as a redirect onto another captured page or State (`banco/state-withdrawals` → `myprivacy/state-extrato`, `myprivacy/state-resumo` → `myprivacy`); with a `wire` its parent links that selector to the target (unless the target is the parent) and sibling States link it there too; `same` with `via`, or onto another `same` row, is refused. Nothing is folded by comparing views. A State opened from home's top bar (`header.privacy-header`) is linked from the same control on every other page. A close inside `[hidden]` or inline `display: none` is never wired, a State whose opener sits in a selected tab (`[role=tab][aria-selected=true]`) gets no backdrop, only its toggle, and a dialog State with no overlay whose own close or back arrow (`[class*=back-button]`) is wired gets no page-wide backdrop. A captured first-run tour or push prompt (`.onboarding-tour` / `.push-banner` dialog) is dropped. The header logo (`#privacy-header--logo-button`) links home. Open declarative shadow roots (`<template shadowrootmode="open">`, nested too) are mirrored: every scrub, rewrite and leak check walks into them, a State opener inside one is wired like light markup (the frame follows `composedPath()`), and a closed or plain `<template>` is dropped with its content (the leak guard refuses one). The tab bar (`.pwt-tab-bar`) is hidden but its prominent Post item, and the top bar (`header.privacy-header`) is lifted over the float-menu layer: a full-width menu opened from it still closes from its top-bar opener. The blank image is one faint grey pixel, so a blanked photo shows as a placeholder in both themes.
- Generator text review: long or name-shaped text outside a scrub rule fails the run unless it is reviewed UI copy (`scripts/privacy-mirror/ui-text.mjs`: exact strings compared after the identity swap, plus calendar day labels, date ranges and "Ends in N days"); country names count only as picker items (`li.el-select-dropdown__item`, `option`), and reviewed copy is never collected as a person. Device rows (`device`, `location` classes) are blanked like session data; creator cards (`name-line`, `cover-card(-stacked)-name`, `recent-profiles__name`, `recently-viewed-item`) are names and `notification-item__preview` is message text.
- Generator dark key (measured on the real capture): privacy.com.br keys dark on `:root[data-theme=dark]`, `.dark-mode` and `:host-context(.dark-mode)`, so the boot script sets `data-theme="dark"` and `dark-mode` on `<html>`; a run fails when no stylesheet (shadow-root styles included) keys dark that way. In CSS, 8-hex `#RRGGBBAA` colours, `data-v-<id>` Vue scopes and same-text `@keyframes <name>-<id>` names are not digit runs.

## Tracer facts (pass A, logged in, 2026-12-02, pre-verification)

Five gated sessions on :9265 (`/`, `/chat`, `/myprivacy`, `/vault`, `/settings`), English UI, `light-mode` body, no halts once the open-time writes below were faked; 6–8 faked POSTs per page open. Names and counts only.

| field | fact | label |
|---|---|---|
| Landing route | `/` (creator home feed) | measured |
| Thread URL shape | unknown in the web UI; no thread opened (pass A rule). API side: `GET /chat/messages?roomId=<hex24>…` (RECIPES) | open, pass B |
| Thread root (ticket 05) | `/chat` confirmed: the chat list lives at `/chat`, no other chat route seen | measured |
| `/me` path | `GET /profile/users/me/context` (19 keys) on `service.privacy.com.br`; `GET /walletcore/accounts/me` (15 keys) is the wallet | inferred (identity reader, ticket 11) |
| API host | `service.privacy.com.br`, Bearer only (`api_origin` set, ticket 12) | measured |
| Realtime | socket.io `service-websocket.privacy.com.br/chat/` (RECIPES); gate stubs WebSockets, so `/chat` list stays skeleton although `GET /chat/rooms` (35 keys) was continued | measured / skeleton cause inferred |
| Open-time writes | `www.google.com/ccm/collect`, `ad.doubleclick.net/ccm/s/collect`, `privacy.com.br/api/track` (telemetry, 204), `service.privacy.com.br/mediavideotoken/generate` (on-open fake `{"content":""}`), plus `/cdn-cgi/zaraz/t` | measured |
| Extrato / Resumo | `/myprivacy` loads; tab URLs not checked | open, pass B |
| Dados Pessoais / Segurança | settings rows (Subscription, Personal Data, Security, Privacy, Referral Link, Automations) on `/settings/creator` (`/settings` redirects there) have no hrefs: click rows, not sub-routes | inferred |
| Key shapes | 20 GET paths, 1–58 keys each: `/chat/{rooms,rooms/unread-count,rooms/amount-spent,configurations,bundles/settings}`, `/financial/*` (7), `/notificationaction/…/creatorhub/{uuid}`, `/notificationfeed/notification-feed`, `/profile/users/me/context`, `/ranking/…/{username}`, `/timelinequeries/feed/…`, `/vault/{bundles,categories,medias}`, `/walletcore/accounts/me` | measured |
| Other hosts | `modules.`, `image.`, `cdn.privacy.com.br`, `res.pagsmile.com`, `stats.g.doubleclick.net`, `vjs.zencdn.net`, cdnjs, jsdelivr, Google fonts | measured |
| Audit | unread audit fails on pass A by design (no identity/unread reader yet, ticket 11) | expected |

## Tracer facts (pass B, 2026-12-02): NO-GO, replaced by the later passes below

One gated session on :9265 (20261202T202343-1da9), 0 writes, sandbox thread not opened.

| field | fact | label |
|---|---|---|
| Identity | `/profile/users/me/context` fires on `/myprivacy` (not on `/`); creator username equals the owner-confirmed one (no-log compare) | measured |
| Landing route | `/` home feed, signed in | measured |
| Verification walls | none on `/`, `/myprivacy`, `/vault`, `/settings/creator`; KYC-gated actions stay `deferred` (owner's document upload) | measured / deferred |
| Chat fence | `/chat/rooms` returns `rooms[]` only (no paging); a 1-room inbox never requests page 2, and unread-count arrives before page 1, so the fence cannot open → `chat/thread` and `chat/state-filters` not taken (ticket 62) | measured |
| Thread URL shape | still unknown (fence closed) | open, pass B2 |
| Saved pages | content lives in web components (`privacy-web-*`, 2–6 shadow roots per page); snapshot drops shadow content, so saves are hollow (ticket 63) | measured |
| Session token in markup | the live JWT sits in a `token` attribute on the web components and in Next.js flight data; raw saves must strip it (ticket 63) | measured |
| Extrato / Resumo | `/myprivacy` left nav: Summary, Statement, Subscribers, Superfans, Stats, Live, Accesses; inside shadow DOM, no light-DOM links, so tab URLs unknown | measured / open |
| Relay 38 check | no front-end inbound/outbound view yet | n/a |
| Audit | FAIL: no thread seen in two unread observations (fence) | measured |

## Tracer facts (pass B2 + B3, 2026-12-03, after 62/63/64): GO for pages, NO-GO for chat thread + filters

Gated sessions on :9265 (B2 20261203T045140-9fe4, B3 20261203T045448-e547), 0 writes, sandbox thread not opened.

| field | fact | label |
|---|---|---|
| Identity | accountId and role equal the owner-confirmed profile; username and display name equal it after case-folding only (the earlier "mismatch" was case) | measured |
| Saved pages | `home`, `myprivacy`, `vault`, `settings` (lands on `/settings/creator`), `chat` saved with shadow content (2–29 open shadow roots, 0 closed), 0 JWT/bearer shapes | measured |
| Settled selector | `--settled body` never matches (body has no client rects); `html` works | measured |
| Thread URL shape | `nav /chat/{groupId}` redirects back to `/chat`; the thread opens in-pane with no URL change (inferred). The list stays skeleton under the gate (socket stubbed), so no row to click | measured / inferred |
| `chat/state-filters` | filters icon sits inside a shadow root; `tclick`/`links` use `document.querySelector` and cannot reach it; plan row is not optional, so `skip` is refused | measured |
| Service workers | frozen 2, gone 1, none closed, no HALT/TRIP | measured |
| Audit (B3) | PASS: continued 1041, writes 0, faked 57, groups observations 19, groups compared 1; warn: unverified fake `/mediavideotoken/generate` on home | measured |
| Go/no-go | GO for the five pages; NO-GO for `chat/thread` and `chat/state-filters` until drive gets shadow-piercing selectors and a thread opener that works with a skeleton list (ticket 14 re-plans) | decided |

## Tracer facts (pass C, 2026-12-03, closed socket)

Six gated sessions on :9265 (20261203T082220-34ba … 20261203T083719-5471), self-test 8/8 first, 0 writes, faked = telemetry only, one refused `OPTIONS /auth/identity/info` (session route), no halt, sandbox thread not opened.

| field | fact | label |
|---|---|---|
| `/myprivacy` tabs | element-ui tabs in a shadow root: `#tab-summary`, `#tab-statement`, `#tab-subscribers`, `#tab-friendships` (Superfans), `#tab-stats`, `#tab-statsLive` (Live), `#tab-accesses`; a click switches the pane in place, URL stays `/myprivacy` (Statement pane: Sales Statement, Period, Payment method filters) | measured |
| `/settings/creator` rows | `li.<name>-icon` (`subscription`, `personal-data`, `security`, `privacy`, `referral`, `chat-settings` = Automations, `restricted-subscribers`, `theme`, `language`); each row navigates to its own page: Subscription `/settings/subscription`, Personal Data `/settings/personal`, Security `/settings/security-menu` (View all accesses), Privacy `/settings/privacy`, Referral Link `/settings/refer`, Automations `/settings/chat-settings`, Restricted subscribers `/settings/restrictions`, Theme `/settings/theme`, Language `/settings/language`; the plan turns the eight planned rows into pages (2FA and password become States of `settings/security`) | measured |
| Account menu | `#privacy-header--avatar-button` (light DOM on `/settings/creator`) opens a link list: own profile and its `preview?mode=checkout` / `mode=subscriber`, `/MyPrivacyStats`, `/Follow`, `/Banco`, `/mywallet`, `/settings/refer`, `/promotion` (Offers), `/settings/chat-settings`, `/settings/partners`, `/Vault`, `/calendar`, `/collabs`, `/notes`, `/colecoes`, `/subscriptions`, `/content-leak-report`, `/documentos`, `/bug-report`, `/settings`, `/ajuda`, Live (coming soon), Account Integration, Log out; the coordinator added rows for `/promotion`, `/settings/partners`, `/calendar`, `/collabs`, `/notes`, `/content-leak-report`, `/documentos`, `/bug-report` and the `/settings/restrictions` row; the rest are planned already or out of scope | measured |
| Trusted clicks | dropped while the capture tab sat behind other tabs; `drive.py tclick` now brings the tab to front first, then tabs, rows, links and the account menu respond | measured |
| Meus Cartões / Programa de Afiliados | not among the settings rows or the account menu; nearest are Wallet (`/mywallet`) and Partners (`/settings/partners`), unconfirmed; both rows optional, skipped with reason | measured (not found) |
| `/accountstatus` | "Customize status": Visibility radios Online / Offline / In chat, Cancel, Set status (a write) | measured |
| `/topcreators` | redirects to `?tab=destaques`; tabs Highlights / Top Creators, a tutorial overlay, creator carousel | measured |
| `/settings/my-profile` | "My Profile": avatar, Share profile, rows Username and Identity, Cover image/biography/location, Social Media, Change Password, Pause account, Delete Account | measured |
| `/creator-hub` | notifications feed, tabs Notifications / Highlights / Ask, filters All, Sales, Tips, Comments, Feed, Subscriptions, Chat | measured |
| Audit | one `/chat` visit gives one observation with the room → "no thread seen in two observations"; a sitting needs `/chat` loaded twice (later sessions PASS) | measured |
| Chat list | still skeleton under the closed socket; `/chat` header buttons: Mass message, Scheduled messages, Settings, Filter conversations, Account status | measured |

## Open questions (only learnable logged in)

After pass C: where Meus Cartões and Programa de Afiliados live (not in the creator UI seen); the chat thread comes from the synthetic fixture (coordinator, option 1). Also open: open-time writes beyond the five pages (thread open, composer, media viewer); whether a creator sees `/mywallet`, `/subscriptions`, `/becomecreator`; whether opening 2FA setup or the support bubble writes; icon/font files actually loaded (FontAwesome svg-core 6.4 via jsdelivr, element-plus, Google fonts seen in the auth component).
