# fansly-mirror-check

Headless checks for Fansly Manager (the mirrored Fansly creator UI served in the frame under `/fansly-manager/`).
They fake the login and the Relay with one Playwright route on the context (`mocks.py`: `/auth/me`,
`/chatter/me`, `/admin/employees`, `/admin/accounts` with two Fansly creators, `/admin/settings/applied`,
`/api/of/v2/users/me`, `/img`, `/events`), so no Relay and no Fansly is needed. That route aborts every
request to a host other than localhost before it is sent and fails the run on it (a WebSocket off localhost is
caught by `route_web_socket` and never connected to its server, service workers are blocked); the abort is the proof nothing
leaves the machine. Needs a Next dev server (port from env `PORT`, default 3091). Each script exits non-zero on a
failed check.

They need the generated tree: `app/public/fansly-mirror/` and the filled `app/lib/fansly-mirror-pages.ts` /
`fansly-mirror-build.ts`. Those exist on private main only; the committed table is empty and render.py fails on it.
To prove the scripts without the real capture, derive a capture from the committed generator fixture
`app/lib/__fixtures__/fansly-mirror/capture` with `derive_fixture.py` (output `.scratch/fansly-mirror-check/fixture-capture`,
git-ignored). The derivation is needed because that fixture has no top-bar avatar/balance openers with their States,
no in-frame link to a mirror page and a Built page, no Fansly-style States (an `xdModal back-drop` modal, a State opened
from a sibling State's open dropdown, a `hover-visible` opener), no non-`img` profile avatar, and a stylesheet (the theme
marker) on one page only, so navigate.py, dark.py and render.py's reachability paths would have nothing to drive; the committed fixture stays as it is because the generator's tests pin it.
`cp` the two lib files first, then generate, start Next, run, stop Next, and restore:

    cp app/lib/fansly-mirror-pages.ts app/lib/fansly-mirror-build.ts <backup dir>/
    nice -n 10 venv/bin/python scripts/fansly-mirror-check/derive_fixture.py
    X=.scratch/fansly-mirror-check/fixture-capture
    nice -n 10 node scripts/fansly-mirror.mjs --capture $X --plan $X/mirror_plan.json --out app/public/fansly-mirror --lib app/lib
    cd app && nice -n 10 pnpm exec next dev --webpack -p 3091 &
    nice -n 10 venv/bin/python scripts/fansly-mirror-check/render.py --capture $X --plan $X/mirror_plan.json
    nice -n 10 venv/bin/python scripts/fansly-mirror-check/navigate.py --strict
    nice -n 10 venv/bin/python scripts/fansly-mirror-check/dark.py
    pkill -f "next dev --webpack -p 3091"
    cp <backup dir>/fansly-mirror-*.ts app/lib/ && rm -rf app/public/fansly-mirror

On the real tree, `--plan` defaults to `fansly/capture/mirror_plan.json` (the generator's default) and `--capture` is
the capture the mirror was generated from.

render.py opens every page `routableFanslyPages()` lists (`pages.mjs` reads it from `app/lib/fansly-mirror-route.ts`)
in the frame with `?creator=` and clicks every `oi-state-link` and `oi-state-backdrop` a user can reach onto its target page:
at a point inside the wire where `elementFromPoint` is the wire in the frame and the frame in the top page (several points
are tried; a covered wire is hovered first, for `hover-visible` openers). A wire that is `display:none`, zero-size or still
covered is counted as unreachable, not clicked, and the run prints `unreachable wires: N`. It fails a State page that no chain
of reachable wires from a non-State page opens (two States opened only from each other fail), a State page with no reachable
wire back to its parent, and a State page holding an overlay (`.back-drop` or `.cdk-overlay-backdrop`) whose backdrop wire
is unreachable. A dropdown State (no such overlay; its backdrop sits on `body`, under the page) needs no reachable backdrop,
only a way back: its close control or the opener toggle (ASSUMPTION, coordinator decision pending owner veto). An `[data-oi-avatar]`
must be an `img` on `/img?` or carry an inline `background-image` on `/img?`. It checks the four
shadowed landings (`scheduled`, `lists`, `notifications`, `statistics/earnings`) reach their Built pages with no
mirror frame, and fails on a request off localhost, a non-GET request from the mirror frame, a localhost 404, a page
error or an empty pages table. The rendered `innerText` (top document and frame, every opened state) goes through the
generator's `textKinds` (`scripts/fansly-mirror/kinds.mjs`, via `kinds.mjs` here; it strips `\p{Cf}` and soft hyphens
itself) with every kind on: identity (the manifest's identities plus the other people the generator collects from the
same capture docs), ipv4, ipv6, digit-run, email, amount, handle, remote, fansly-host; any hit fails. `--capture` is
required, so the identities are always the ones the mirror was generated from. Screenshots and
`requests.json` go to `.scratch/fansly-mirror-check/render/`; it prints `pages checked: N, failed: M`.

navigate.py finds its targets by structure, not by label: the top bar's openers are the visible `a.oi-state-link`s
outside `[data-oi-nav]` whose href is `home/state-avatar-menu` / `home/state-balance-menu`; an in-frame link is the first
reachable `a[target=_top]` (not a state link) to another mirror page; the generator labels a State's opener toggle
`aria-label="Toggle"` and its close controls `"Close"`. It checks the rail hidden and both openers shown; the avatar and balance menus each open
and close through a reachable state link back to home that is not the opener toggle (when the toggle is the only way back it
clicks it and says so); "close it (backdrop)" runs on the first home State opened from home whose page holds an overlay, and is
printed as skipped with the reason when none does (the dropdown rule above). The in-frame part clicks each page linked from home in turn until one links onward, then clicks onward and goes back
twice; when none does (the real tree: home links only to pages whose onward links sit in the hidden rail) it prints
"two-hop skipped" after one hop and back on each. Likewise the hand-off starts from the first mirror page with a Built
link when home has none (the real tree). Both are ASSUMPTIONs pending owner veto; `--strict` turns either into a
failure and is used on the derived fixture. A failed step does not stop the run: the next part
reloads home and carries on, and every failure is listed at the end; a modified click opens a
new tab with `?creator=` and a plain one stays in the tab; two in-frame clicks and browser back keep `?creator=` without a
reload; mirror → Built hand-off (the first reachable home link to a Built page, Scheduled Posts first);
an A → B creator switch with B's `/users/me` held 2 s never shows A's handle and shows B's after it answers;
`/fansly-manager?creator=fb2` lands on Homepage with `?creator=fb2`; flag-off and denied-role deep links show their
panel with no iframe and no `/users/me` request. Screenshots to `.scratch/fansly-mirror-check/navigate/`.

dark.py: in dark mode no screencast frame of the frame's box is light during load and `bright-theme` is off at
readyState interactive; in light mode no frame is darker than the settled page and `bright-theme` is on; toggling the
app theme light → dark → light flips `bright-theme` each time. Screenshots to `.scratch/fansly-mirror-check/dark/`.

clickall.py clicks everything a user would take for clickable, on every page `routableFanslyPages()` lists (States included)
and the four Built pages, at desktop 1440x900 and phone 390x844 (touch): `a`, `button`, `[role=button]`, `.btn`, checkboxes,
radios, `select`, `[tabindex]` (not `-1`) and the outermost element with a `pointer` cursor, visible and reachable by the same
`elementFromPoint` rule as render.py. A click is alive when within 600 ms the top or frame URL (fragment ignored) changes, the
frame's visible elements or their boxes change, or a new page, file chooser or dialog opens (intercepted, not followed);
a link for the page already shown (its href path is the shown page and its query does not change creator) or Fansly's
current mark with no link (`.tab-nav-item.selected`, `.tab-nav-item2.selected`, `.nav-bar-item.selected`,
`[aria-current=page]`, `[aria-selected=true]`, the control itself and not a link or button inside it) is `alive` with
`same_page: true`. Controls are collected once the same frame has come back for 800 ms; a frame evaluate that hits a
detached frame or a null document finds the frame again, collects again, finds the control again by signature, label and
order, and retries once (`gone` if it is no longer there, `error` if the retry fails, `no-frame` if no frame comes back).
On desktop the pointer hovers the control and the control is probed again, so the click lands where the hovered page has
it. A frame that detaches while a click settles is judged against the frame found again: a top navigation, new page or
frame URL change is alive; anything else is a remount the click did not cause, and the click is run once more on the new
frame. A row that took a retry carries `retried`. An unreachable row carries `why` (`hidden`, `zero-size`, `covered`, `behind`)
and, for `covered` or `behind`, `covered_by` (`frame` or `top`, then the covering element's signature, or `offscreen`). On a State page,
a control outside the State's layer (`a.oi-state-backdrop`, `.back-drop`, `.cdk-overlay-backdrop`, `.active-modal` or a
modal) whose every probe point hits inside that layer (an offscreen point counts only when the frame's centre is inside
it) is reported as unreachable with reason `behind`. Every row
carries `dupes`, the same-identity controls on its page that the one click stood for.
Shared chrome (a control inside `header`, `nav`, `footer`, `aside` or `[data-oi-nav]`, its row's `chrome` is true, and not
in a State's modal) is clicked once per viewport; every other control once per page (signature: tag, up to four sorted classes, then `{name}` per matching `SIG_MARKS` row, a derived mark no real class can spell, nearest modal or chrome
landmark, label; built by `signature()`). A Built page is loaded at its landing (`BUILT`, so the sweep does not go through the mirror's redirect; render.py checks that) and it clicks only inside `main` and skips labels like
delete/remove/send/post/pay/withdraw/sign out (`skipped-risky`). A click with no reaction is `dead-broken` unless an entry in
`INERT` matches it, then `inert-by-design` with the entry's `kind` and `reason`. An entry is `{"pages": glob or tuple of globs,
"sig": exact signature, "label": exact label after redaction or None, "viewports": (...), "kind": "write" | "external" |
"not-mirrored" | "covered", "reason": the evidence in a few words}`; `pages: "*"` is only for a shared-chrome signature (matching page
content raises). A `covered` entry matches an unreachable row with the same `covered_by` signature and records its reason. Shared chrome needs `pages: "*"` (it is claimed once per viewport, so a page-scoped entry raises). An Alive click stays `alive` even when an entry matches it; an entry that matched no Dead click or expected coverage
on the pages and viewports swept is unused. Labels, signatures, `covered_by`, `why`, every failure line and every Inert label
and reason go through `textKinds` like render.py's text; row and failure hits are written as `[redacted]`, an Inert hit fails
the run. Report to `.scratch/fansly-mirror-check/clickall/`: `report.md` opens with the Dead-broken groups (viewport,
signature, label, pages, count), then the Inert groups with kind and reason, then every row; `report.json` is `{"rows",
"failures", "summary"}`, `summary.viewports[<vp>]` counting every result and `summary.unused_inert` listing unused entries, `summary.empty_pages` listing viewport and page pairs where no control was exercised (alive, dead-broken, inert-by-design or skipped-risky; on a non-State page a shared-chrome control already clicked on another page counts), and `summary.dead_broken_in_state_modals` counting Broken controls inside State modals.
Prints `clickables: N, alive: A, dead-broken: B, inert-by-design: I, skipped: S` per viewport and in total, then
`not counted: unreachable U, gone G, error E, no-frame F`, `unused inert entries: K` and `dead-broken in State modals: M`.
Exits 0 unless a request leaves localhost, the mirror sends a non-GET or an Inert label or reason holds an identity;
`--strict` also fails on B, E, F, G or K above 0 or if a selected page is in `empty_pages`; `--strict-states` also fails on M above 0 (controls
inside a State's modal: `.cdk-overlay-container`, `.back-drop`, `[role=dialog]`, `.modal-*`). `--jobs 4` browser
processes, `--viewports desktop,phone`, `--pages <glob>` limits the run to matching page keys.

    nice -n 10 venv/bin/python scripts/fansly-mirror-check/clickall.py --capture $X --plan $X/mirror_plan.json --strict-states

The derived fixture's `messages/thread/state-edit-profile` is Fansly's Edit profile popup shape (`div.btn` Cancel and Save in
`.modal-footer`, an icon-only `i.fa-xmark` in `.modal-header`), so `--strict-states` there proves the generator wires them.

closers.py is the Closer proof: every Closer on every State page `routableFanslyPages()` lists returns to its parent, at
desktop and phone (clickall.py's `VIEWPORTS`, one signed-in tab each). A Closer is every `a.oi-state-backdrop` plus every
`a.oi-state-link` not labelled `Open` whose href path is the State's parent or whose `aria-label` is `Close` or `Toggle`; a
label-found Closer pointing anywhere else is a `wrong target` and is not clicked. For each Closer and each of `--repeat N`
rounds (default 1) it loads the State URL with `?creator=fa1` directly (each round is a Repeat load after the initial discovery load, wherever the last round
left the tab), probes it with `mocks.reach`, clicks (desktop) or taps (phone) the probe point and waits for the top URL to be
the parent with `?creator=fa1` and the parent's frame loaded; each round re-finds the Closer by signature on the fresh load. A
round is `unreachable` only when the probe finds no point; a missing frame, a vanished Closer or a failed click is `not closed`.
Signatures use clickall.py's `class_sig()`
(`backdrop` for a backdrop), `#2`, `#3` for repeats on one State. Prints only State keys, generator-made `/fansly-manager/`
and `/fansly-mirror/pages/` paths (any other path prints as `(other path)`) and signatures: `FAIL: <vp> <state> <sig>: not closed (top <path>, frame <path>)`,
`FAIL: <vp> <state> <sig>: wrong target <path>`, `FAIL: <vp> <state>: no reachable Closer`, `FAIL: <vp> <state>: no Closer checked`, `repeat <vp> <state> <sig>: <closed>/<N>`
(N > 1), `closers <vp>: closed C/R reachable, unreachable U, States S`, `closers: closed C/R (<viewports run, joined by +>)`,
`requests: n logged, a aborted`. Writes `closers.json` (per Closer: `viewport, state, sig, result, top, frame,
default_prevented, href_has_creator, frame_ready_state, top_before, top_after`, result `closed | not-closed | unreachable |
wrong-target`, paths and click-time diagnostics from the last round, null when no click reached the Closer) and `requests.json` (the Relay log) to `--out`
(default `.scratch/fansly-mirror-check/closers`). Exits 0 only when at least one State was checked, every State had a Closer checked (no frame or a check error prints
`FAIL: <vp> <state>: no Closer checked`), every reachable Closer closed on every round, none has a wrong target, a request was logged and the Relay recorded no
failure. Every State needs a reachable Closer except the three phone Home States (avatar menu, balance menu and post create). `--only <key>[,...]`
limits the States, `--viewports desktop,phone`, `--hold-ms N` holds the Relay's `/users/me` replies N ms, `--shots` opens each
`--only` State (default `profile/state-edit`) from its parent's opener and closes it by its `fa-xmark` Closer (else the first
`Close`), screenshotting `<vp>-<key, / as __>-1-open.png` and `-2-closed.png` only after each landing is checked.

    nice -n 10 venv/bin/python scripts/fansly-mirror-check/closers.py --only profile/state-edit --repeat 3

Negative controls, each a switch that must make its run fail (`...` = render.py's `--capture`/`--plan`):

    render.py ... --plant-remote-img   # a remote <img> planted in the first page
    render.py ... --empty-table        # routableFanslyPages({})
    render.py ... --plant-ip           # <p>198.51<span hidden>x</span>.100.7</p>
    render.py ... --plant-name         # <p>velvet<span hidden>x</span>moth</p> (the fixture creator)
    navigate.py --frame-flag-off       # a mirror iframe left mounted on the flag-off panel
    dark.py --force-light-paint        # the frame's dark boot script disabled
    closers.py --viewports desktop --only profile/state-edit --plant-dead-closer   # the Edit profile X's href served as "#": exits 1 on "FAIL: desktop profile/state-edit i.…fa-xmark…: wrong target"; a run that planted nothing fails too

`derive_fixture.py --sibling-cycle` adds two thread States opened only from each other; render.py on a mirror generated from it
must fail both. The derived thread's `hover-visible` opener uses Fansly's real pattern: shown only under a `.hover-zone` class
that Fansly's JS adds on mouseenter. The generator emits a `:hover` twin of every rule keyed on a class in `HOVER_CLASSES`
(`scripts/fansly-mirror/css.mjs`), so render.py reaches that opener by hovering.

The generator's own guard runs without a server: `node scripts/fansly-mirror.mjs --check`. Nothing is exported,
served or deployed until `--check` and render.py are green on the same tree.
