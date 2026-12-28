# privacy-mirror-check

Headless checks for Privacy Manager (the mirrored privacy.com.br creator UI served in the frame under `/privacy-manager/`),
copied from `scripts/fansly-mirror-check/`. `scripts/loyalfans-mirror-check/` imports this dir, so a change here needs both stacks.
They fake the login and the Relay with one Playwright route on the context
(`mocks.py`: `/auth/me`, `/chatter/me`, `/admin/employees`, `/admin/accounts` with one OnlyFans creator and no
privacy.com.br creator (`Relay.privacy` adds two, Paula A and B), `/admin/settings/applied` with the `privacy_manager` flag, `/api/of/v2/users/me`, `/img`,
`/events`), so no Relay and no privacy.com.br is needed. With no privacy.com.br creator the app's "privacy.com.br Login"
prompt opens on every Privacy Manager page; an init script cancels it as it mounts and counts it
(`window.__oiLoginCancelled`). "Local" is `BASE`'s host:port exactly. That route aborts and fails
the run on every request to another host:port before it is sent; every non-GET to `/privacy-mirror/`, that is a
navigation, from a frame with a `/privacy-mirror/` ancestor (srcdoc and nested frames included), with a `/privacy-mirror/`
Referer, or whose frame cannot be read; and every request from a frame with a `/privacy-mirror/` ancestor to a path
outside `/privacy-mirror/` and `/img` (in prod it would hit the real Relay). A context `request` listener also fails any
off-host request the route never sees (redirect hops, popups), and the browser resolves no host but localhost, so none
leaves; a page the script fetches itself (plants, the dark boot script) is not followed to another host either. A
WebSocket off localhost is held by `route_web_socket` and never connected (closing it in that handler deadlocks the
sync API), service workers are blocked. Needs a Next dev
server on port 3092 (env `PORT`; never Fansly's 3091). Each script exits non-zero on a failed check.

On the derived fixture, `mock_stack.py` does the whole run: it moves the committed `app/public/privacy-mirror/` tree and
copies `app/lib/privacy-mirror-pages.ts` / `privacy-mirror-build.ts` aside, derives the fixture (`derive_fixture.py`,
output `.scratch/privacy-mirror-check/fixture-capture`), generates into the app, starts `next dev --webpack -p 3092`
(dist dir `.next/privacy-mock-check`, so it runs beside another dev server on the same app), runs the checks, stops Next
(after a browser warm-up: a cold dev server serves the second load a half-written chunk) and restores the tree, the lib files and
`app/tsconfig.json` (Next adds the dist dir's types to it) on any exit (a failed check, an exception, SIGINT, SIGTERM or SIGHUP). It refuses
when port 3092 is taken, and exits 1 "busy" when another run, Privacy's or LoyalFans', holds `.scratch/mirror-check.lock` (taken before
anything is moved). The backup lives in `.scratch/privacy-mirror-check/bak`; a leftover one (a killed run) is put back
first when it matches git HEAD, otherwise the run exits 1 and leaves it for a manual restore. It exits 1 when `git status`
of the guarded paths differs after the restore. With arguments it runs those check commands instead of the default four (`{X}` is the fixture):

    nice -n 10 venv/bin/python scripts/privacy-mirror-check/mock_stack.py
    nice -n 10 venv/bin/python scripts/privacy-mirror-check/mock_stack.py "render.py --capture {X} --plan {X}/mirror_plan.json --plant-post"

On the real tree (start Next on 3092 yourself), `--plan` defaults to `fansly/capture/mirror_plan.privacy.json` and
`--capture` is the capture the mirror was generated from.

render.py opens every page the pages table routes (`pages.mjs`: every `PRIVACY_MIRROR_SECTIONS` entry `privacyRouteOf`
answers) in the frame with `?creator=of1` and clicks every `oi-state-link`, `oi-state-backdrop` and plain in-frame link to a
State page (privacy.com.br opens a chat thread from its row) a user can reach, open shadow roots included, by the
Fansly rule (several points inside the wire where `elementFromPoint`, followed down through open shadow roots, is the wire in the frame and the frame in the top
page; a covered wire is hovered first). It fails a wire that does not land on its target with its frame and `?creator=`, a
State no chain of reachable wires from a non-State page opens, a State with no reachable wire back to its parent or to a
page that opens it (a State opened from another State, plan `via`, closes back to that State), and a
State holding a visible overlay (`.dialog-overlay`, `.el-overlay`, `[role=dialog][aria-modal=true]`) with room around its dialog whose backdrop wire
is unreachable (a dialog that fills the frame leaves nothing to click outside it). With no privacy.com.br creator every page must show the "No privacy.com.br creator linked yet" hint and
every `[data-oi-avatar]` must stay on its `/privacy-mirror/static/` placeholder. It also fails on a request off localhost,
a non-GET from the frame, a localhost 404, an off-host reference in any frame (`[src]`, `[srcset]`, `[href]`, `[poster]`,
`[action]`, `[data]`, `style` and stylesheet `url(` text, meta refresh, open shadow roots included; requested or not), a page error or an empty pages table. Page content is the composed text a user sees (`innerText`, open shadow roots and slots included); an empty one fails. That text (frame, and top
document without the hint, the mock handles and the Platform switch's own `privacy.com.br` line) goes through the generator's `textKinds` (`kinds.mjs`: the manifest's
identities, the other people the generator collects from the same capture docs, BRL, CPF/CNPJ, phone, ipv4/6, digit runs,
email, handle, remote, privacy-host); any hit fails. Date-picker day cells (`.el-date-table td` holding one or two digits) are left out:
the generator checks each as its own text, and read in a row the day grid is a digit run. Screenshots and `requests.json` go to
`.scratch/privacy-mirror-check/render/`; it prints `pages checked: N, failed: M`.

navigate.py: on Homepage the top bar `header.privacy-header` and its State openers are shown and every `.pwt-tab-bar`
(searched through open shadow roots) is hidden; each top-bar State opens and closes through a reachable close control
back to home that is not the opener toggle (the toggle when it is the only way back); the first home State with a reachable opener that shows an overlay
with room around its dialog closes through its backdrop. A modified in-frame click opens a new tab with `?creator=`, a plain one stays in the tab; two
in-frame clicks to two other mirror pages and two browser backs keep `?creator=` without a reload. `/privacy-manager?creator=of1`
lands on Homepage, and on Profile when the role lacks Homepage's OnlyFans grant. With no privacy.com.br creator the login
prompt opens on Homepage. Creator switch A → B (two privacy.com.br creators, B's `/users/me` held 2 s): picking B in the
Creator select moves `?creator=` to B, A's name or handle never shows after the click, B's shows only after its answer, and
no login prompt opens. Flag-off (bare, Homepage, a chat State) show
"Privacy Manager is not available." and denied roles (bare with no pages, Homepage, the chat State) show "Your role does not
allow this page", each on its own URL with no iframe and no `/users/me` request. `--strict` turns a skipped backdrop close or
a skipped two-hop into a failure; it is used on the derived fixture. Screenshots to `.scratch/privacy-mirror-check/navigate/`.

dark.py: on Homepage, Profile, Messages and the first two States, in dark mode no screencast frame of the frame's box is
light during load and the frame keys dark (html `data-theme=dark` and `.dark-mode`, body without `light-mode`) at
readyState interactive; in light mode no frame is darker than the settled page and the dark keys are off; toggling the app
theme light → dark → light flips them each time in the same document. Screenshots to `.scratch/privacy-mirror-check/dark/`.

clickall.py is Fansly's Click sweep (`scripts/fansly-mirror-check/README.md`) with its own `INERT` list (ADR-0079): every
routable page, States included, at desktop 1440x900 and phone 390x844 (touch), with `?creator=of1`, sorted into `alive`,
`dead-broken`, `inert-by-design` and `unreachable`. No Built pages, so no `skipped-risky`. The modal layer is
`[data-radix-popper-content-wrapper]`, `[role=dialog]`, `[role=menu]`, `.dialog-overlay`, `.el-overlay`. `header` is not
shared chrome: the top bar's State openers are wired under home only, so its controls are clicked per page and listed with
page globs. The two phone-menu States, skipped as Variant rows, are listed as `not-mirrored` with `sig: None`; they match
nothing, and sweeping either page raises until its controls are listed. Stricter than the source:
The pointer rests on a control until its hover effect has settled (3 s at most), so the effect is no reaction to the click.
A mirror that sets `WORDS_ONLY` (LoyalFans) gets an `error` for a page with no control at all, or `words-only` when it shows text and its viewport and page are named there. Off here: 12 of Privacy's pages have none.
`--strict` also fails on any `unreachable` row without a matching `covered` entry (`summary.uncovered_unreachable`). Report
to `.scratch/privacy-mirror-check/clickall/`. `mock_stack.py` runs it by default:

    clickall.py --capture {X} --plan {X}/mirror_plan.json --strict --strict-states

On the real tree pass `--real-tree`: it swaps the fixture `INERT` for `INERT_REAL` (profile view switch; the period
picker's disabled and available days, its paging, and its disabled arrows `covered` by the picker header; and the header
logo `covered` by the full-screen subscription manager on `follow/subscriptions` and step flow on `settings/becomecreator`).

Negative controls, each a switch that must make its run fail (`...` = render.py's `--capture`/`--plan`):

    render.py ... --plant-remote-img   # a remote <img> planted in the first page: request off localhost
    render.py ... --plant-post         # a fetch POST planted in the first page: non-GET from the mirror
    render.py ... --empty-table        # an empty pages table
    render.py ... --plant-ip           # <p>198.51<span hidden>x</span>.100.7</p>
    render.py ... --plant-name         # <p>brisa<span hidden>x</span>luar</p> (the fixture creator)
    render.py ... --plant-form         # an auto-submitted <form method=post target=_top>: non-GET navigation
    render.py ... --plant-preconnect   # <link rel=preconnect href=https://example.org>: off-host reference
    render.py ... --plant-srcdoc-post  # a srcdoc iframe doing a fetch POST: non-GET from a mirror descendant
    render.py ... --plant-redirect     # the first page answers 302 to another host
    navigate.py --frame-flag-off       # a mirror iframe left mounted on the flag-off panel
    dark.py --force-light-paint        # the frame's dark boot script disabled

`test_clickall.py` covers matching, the exit rules and the collect/probe/settle path on stub pages. `test_mock_stack.py` covers the Relay's off-host, frame-POST and outside-the-tree aborts, the restore on failure,
exception and signal, the busy lock and a leftover backup (restored when it matches HEAD, refused otherwise).
