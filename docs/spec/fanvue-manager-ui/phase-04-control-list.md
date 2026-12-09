# Phase 04 — Control list

**Objective.** Every interactive control inside the Fanvue Manager (its nav entries and every Manager page, in every fixture state) carries a Control table id, renders as its Control status says (wired works, greyed shows its reason on hover, focus and tap, hidden is absent), a vitest Control sweep fails on any control that does not, and a generated Control table doc lists every control and the not-yet list with each item parked.

## Problem Statement

An operator opening a Manager page cannot tell a control that works from one that never will or one that is coming later: a button the Official API cannot back, or a write this read-only effort has not built, would look clickable and do nothing (ADR-0081 rejects exactly this). Developers adding the 110 Manager pages (Phase 03) have no check that a new button, link, input or menu item was given a Control status, so dead controls slip in unnoticed. The owner and reviewers have no single readable view of what is wired, what is greyed and why, and which greyed writes are waiting on what.

## Solution

Each Manager page control carries its Control table row id in the DOM. A greyed control looks disabled, stays focusable, and shows its reason as a tooltip, as its accessible description and, on click or tap, as a short inline note; it never calls a read or sends anything. A hidden control is simply not rendered. A vitest Control sweep renders every Manager page on the Fixture provider in each data state and at desktop and phone width, opens every menu and dialog it finds, and fails when any interactive element lacks an id, uses an id the Control table does not list for that page, renders a hidden row, renders a greyed row without its reason, or when a listed row never renders. A generated doc, `docs/fanvue-manager-controls.md`, prints the Control table per page with counts and a "Not yet" section where every Not wired control is parked with its reason and what unparks it; a vitest fails when the doc is stale.

## User Stories

1. As an operator, I want a greyed control to look disabled, so that I do not expect it to work.
2. As an operator, I want to hover or focus a greyed control and read its Lacks reason, so that I know Fanvue's Official API cannot do it.
3. As an operator on a phone, I want a tap on a greyed control to show its reason inline for a few seconds, so that touch screens (no hover) still tell me why.
4. As an operator using a screen reader, I want a greyed control's reason as its accessible description, so that I hear why it is unavailable.
5. As an operator, I want a greyed write control to say it is Not wired (read-only for now), so that I can tell "Inflowwww has not built it" from "Fanvue cannot do it".
6. As an operator, I want clicking, tapping or pressing Enter/Space on a greyed control to do nothing beyond the note, so that nothing is sent to Fanvue or the Relay.
7. As an operator, I want controls with no sensible disabled state to be absent, so that pages have no meaningless greyed noise.
8. As an operator, I want every wired link inside the Manager to open a Manager page that exists, so that no link dead-ends.
9. As a developer, I want the Control sweep to fail when a button, link, input, select, textarea, menu item, tab, option or any element with a click/key/change handler on a Manager page has no Control table id, so that no control ships without a Control status.
10. As a developer, I want the sweep to fail when a rendered id is not a Control table row for that page (or for the Manager nav), so that typos and copy-pasted ids are caught.
11. As a developer, I want the sweep to fail when a `hidden` row's id appears in the DOM, so that hidden means hidden.
12. As a developer, I want the sweep to fail when a `greyed` element is not marked greyed (aria-disabled, its reason as title and accessible description) or is natively disabled, so that every greyed control can show its reason.
13. As a developer, I want the sweep to fail when a `wired` element carries the greyed marks, so that a working control never looks broken.
14. As a developer, I want the sweep to fail when a `wired` or `greyed` row of a page never renders in any swept state, so that the Control table holds no stale rows and no control hides behind an unswept state.
15. As a developer, I want the sweep to open every menu, popover, dialog and disclosure it finds (two levels deep) and check the controls inside them, including portalled ones, so that controls behind a click are covered too.
16. As a developer, I want the sweep to run each page in the loaded, empty, error, loading, lacks and reauth fixture states at desktop width and the loaded state at phone width, so that Retry buttons, empty-state calls to action, relink controls and phone-only controls are covered.
17. As an operator, I want a control whose read the Relay refuses at runtime with `501 platform_lacks:<reason>` to turn greyed (or hidden) with the reason Capability presentation gives, so that a Shim gap the static table missed still never looks clickable and dead.
18. As a developer, I want the sweep to fail if any fetch happens during it, so that it proves greyed and disclosure clicks never reach the network.
19. As a developer, I want the sweep to fail when its page set differs from the Manager page registry or from the Control table's page set, so that a new page is swept the day it lands and a removed page leaves no rows.
20. As a developer, I want the sweep split into shards that run in parallel workers, so that 110 pages stay within the app's iterate loop budget.
21. As a developer, I want a plant test that feeds the sweep deliberately broken pages (unmarked button, unmarked clickable div, unknown id, rendered hidden row, greyed without reason, natively disabled greyed, stale row, a fetch on click) and expects each to be reported, so that the sweep itself cannot silently go blind.
22. As a developer, I want one way to mark a control from its row id (spread props onto the element), so that pages do not hand-write the greyed attributes and note.
23. As a developer, I want the Control sweep's failure message to name the page, state, viewport, element and the missing or wrong part, so that I can fix it without debugging the sweep.
24. As the owner, I want `docs/fanvue-manager-controls.md` to list every Manager page's controls with status and reason, plus totals (wired, greyed Lacks, greyed Not wired, hidden), so that I can read the Manager's coverage in one place.
25. As the owner, I want the doc's "Not yet" section to list every Not wired control with its reason and its park (later writes planning run, or a named Relay read not landed), so that the not-yet list is either zero or each item parked with a reason.
26. As a developer, I want a vitest to fail when the doc does not match the Control table, regenerated by one documented command, so that the doc can never drift.
27. As a developer, I want the sweep to fail on a Not wired row without a reason or a park, and on a hidden row without a reason, so that nothing is parked silently.
28. As a public reader, I want the doc to hold no identity values and no Fanvue copy text, so that it can ship to public with the Manager.

## Implementation Decisions

- **Owns.**
  - *Control marking*: the one helper that turns a Control table row id into element props (the id attribute; for greyed rows the greyed marks and the tap note): a `useManagerControl(id)` hook beside the Control table, landed before any Manager page (`.scratch/fanvue-manager-ui/cross-spec.md` 9).
  - *Greyed note*: the inline reason note a greyed control shows on activation, reusing the house Not wired note pattern (`useNotWiredNote` / `NotWiredNote`), not a new component.
  - *Control sweep*: a test-only module `fanvueControlSweep` (render a Manager page with a given `FanvueReads`, viewport and state; collect interactive elements; open disclosures; return findings) plus its shard test files and its plant test.
  - *Control table doc*: a pure `controlTableDoc(table) → string` beside the Control table, its vitest, and the generated `docs/fanvue-manager-controls.md`.
  - The vitest config's slow-jsdom list gains the sweep shards if a shard measures past the default timeout.
- **Interfaces.**
  - Control marking: `useManagerControl(id: ControlId, { refusal?: ReadFailure, field? }) → { greyed: boolean, props, note } | null` (or the same function inside Phase 03's resolver). `greyed` is true when the props carry the greyed marks (a greyed row, or a wired row with a lacks refusal), so callers never sniff the props. Wired row → `greyed = false`, `props = { "data-oi-control": id }`, `note = null`. Greyed row → `{ "data-oi-control": id, "aria-disabled": "true", title: <reason>, "aria-describedby": <id of a visually hidden reason node>, onClick, onKeyDown (every key but Tab, Escape and Cmd/Ctrl/Alt combos other than Enter or Space) and onMouseDown (then focus the element) guarded: preventDefault, stopPropagation, open the note; onChange puts the default value back and opens the note, so the page's own onChange never runs }`, plus `readOnly` on text fields; `note` is the reason node and the click note, rendered beside the control. Never native `disabled` on a greyed control (it drops focus and clicks, which silences the reason). Hidden row → the hook returns `null` and the caller renders nothing; rendering a hidden row is a sweep failure.
  - Reason text shown: a Lacks reason is the row's reason verbatim (the Control table took it from Relay ticket 11's `capabilityPresentation`, the same text as the Relay's `501 platform_lacks:<reason>`); a Not wired reason is prefixed the house way, `not wired: <reason>` (as `notWiredTitle`).
  - Control sweep: `sweepPage(route, { reads, state, viewport }) → Finding[]` and `sweepShard(k, n)` which runs `it.each` over every registry route whose index mod n is k. `Finding = { page, state, viewport, element: string, problem: "unmarked" | "unknown-id" | "hidden-rendered" | "greyed-unmarked" | "greyed-disabled" | "wired-greyed" | "lacks-reason-mismatch" | "dead-link" | "fetch" | "stale-row" }`.
  - Control table doc: `controlTableDoc(table: ControlTable) → string`, deterministic (pages in registry order, rows in table order).
- **Schema.** None (no tables). Fields this Phase needs from Phase 01's Control table row, by meaning: `id`, `page` (an In-scope route, or the Manager nav), `label`, `status` (`wired | greyed | hidden`), `reason` (required when greyed or hidden), whether a greyed row is a Lacks reason or Not wired, and for Not wired rows a `park`:
  Phase 01's `park: "writes" | "relay"` (cross-spec.md 10). `writes` = the later writes planning run the plan names; `relay` = a typed Read surface route not landed yet, named in the row's reason (today: the two coming fan-retention and spending routes).
- **Contracts.**
  - DOM: `data-oi-control="<row id>"` on every interactive element inside the Manager layout; status is read from the Control table, never duplicated in the DOM. Composite children (options, menu items, tabs, radios inside an element with role `listbox | menu | menubar | tablist | radiogroup | grid` that itself carries `data-oi-control`) inherit the container's id unless they carry their own.
  - Interactive element, for the sweep: `a[href]`, `button`, `input` (not `type=hidden`), `select`, `textarea`, `summary`, `[contenteditable=true]`, `[tabindex]:not([tabindex="-1"])`, roles `button link tab menuitem menuitemcheckbox menuitemradio option switch checkbox radio combobox slider textbox searchbox`, and any element whose React props carry `onClick`, `onPointerDown`, `onMouseDown`, `onKeyDown` or `onChange` (read from React DOM's props key on the node, which catches a clickable `div` jsdom cannot otherwise see).
  - Scope: the Manager layout's root and portals opened from it (the sweep scans `document.body`, and renders only the Manager layout and page, not the app shell).
  - Wired `a[href]`: must resolve to a route in the Manager page registry under `/fanvue-manager`, or to another in-app path; no external hrefs in this effort.
  - Doc file: `docs/fanvue-manager-controls.md`, header line naming the regenerate command, then totals, then one section per page (table: id, label, status, reason), then `## Not yet` grouped by park.
- **Runtime lacks.** The Read surface has no passthrough: only typed `/api/of/v2/*` and `/admin/*` routes, and a Shim gap answers `501 platform_lacks:<reason>`. Control marking takes an optional refusal for the control's read: a wired row whose read was refused renders greyed with the refusal text verbatim as Phase 01's `readFailure` returns it, which by contract is the presentation's reason (cross-spec.md 3). A `502` with `upstream_status: "reauth_required"` is the page's relink state (Phase 02), not a Control status.
- **Sweep run.** States: loaded (the Fixture provider), empty (fixture lists emptied), error (every read rejects with a 5xx), loading (reads never settle), lacks (every read rejects with `501 platform_lacks:<reason>`), reauth (every read rejects with the `502 reauth_required` body), all at desktop; loaded at phone (`window.matchMedia` stubbed so the house `useMediaQuery` phone queries match). The sweep takes the empty, error, loading, lacks and reauth `FanvueReads` from Phase 01's Fixture provider overrides (cross-spec.md 5). While pages are still landing, Control rows on pages not yet in the registry report as pending, not failures; the closing ticket makes the page-set check strict (cross-spec.md 22). `fanvue_manager` flag on. A `fetch` spy that fails the page on any call. Disclosure pass: click each wired element with `aria-haspopup` or `aria-expanded="false"`, rescan, recurse once more (depth 2), close with Escape; ids visited per page are de-duplicated.
- **Lacks-state rule.** Only in the lacks state may a `wired` row render greyed, and then its shown reason must equal the refusal text (cross-spec.md 3); every other check is unchanged.
- **Stale-row check.** Per page, the union of ids seen over all swept states and viewports must contain every `wired` and `greyed` row of that page; a route's `nav#` row must be seen on at least one page only where it is a sidebar entry or hub child, other route coverage being Phase 03's inventory test (cross-spec.md 23).
- **Row checks without render.** Every Not wired row has a non-empty reason and a park; every hidden row has a non-empty reason. Those run once over the table, inside the doc test.
- **Shards.** Six shard files (the app's `maxWorkers`), each `sweepShard(k, 6)`.
- **Browser click sweep rejected.** A Playwright sweep (as `clickall.py`) needs a running Next server and a browser per run and sorts outcomes after the fact; the Fanvue Manager owns its markup, so a static id per control is checked in jsdom at the vitest seam, and Phase 05 drives the real path.

ASSUMPTION: the DOM carries only the row id and the sweep reads status from the Control table (rung 5: one source of truth); overturned if Phase 05 or a browser reader needs the status in the DOM, then the hook adds `data-oi-status`.
ASSUMPTION: greyed = `aria-disabled` + title + `aria-describedby` + tap note, never native `disabled` (rung 3: `NotWiredMenuRow` and `useNotWiredNote` in the chat menus); overturned if the owner wants an InfoTip icon instead.
ASSUMPTION: Not wired titles use the house `not wired: <reason>` prefix (rung 3: `notWiredTitle`, glossary Not wired), not the OF mirror's "Not available in Inflowwww yet"; overturned with the glossary's own Lacks reason ASSUMPTION.
ASSUMPTION: the marking helper lives in Phase 03's resolver if it has one, else a `useManagerControl` hook beside the Control table (rung 4: add to what exists over a second helper); overturned by Phase 03's spec naming its resolver.
ASSUMPTION: the `Park` field (`writes | relay`) is added to Not wired rows if Phase 01's row shape has no equivalent (rung 5); overturned when Phase 01's shape already names what unparks a row.
ASSUMPTION: the sweep enumerates pages from the Manager page registry Phases 02/03 keep, as `fansly-mirror-pages` does for Fansly (rung 3); overturned if pages are only Next file routes, then the sweep globs the page files.
ASSUMPTION: a runtime `501 platform_lacks` greys a wired control through Capability presentation rather than showing an error (rung 2: the Relay's decided contract "grey or hide that control"); overturned if Phase 03's page states treat a refusal as the error state.
ASSUMPTION: clickable non-semantic elements are found through React DOM's props key on the node (rung 5); overturned if a React upgrade drops the key, which the plant test reports first.
ASSUMPTION: disclosure depth 2 and the seven state/viewport runs (rung 5); overturned when a row fails the stale-row check only because it sits deeper or in another state, then that case is added.
ASSUMPTION: the sweep wraps the Fixture provider for empty, error, loading, lacks and reauth (rung 5); overturned if Phase 01's Fixture provider exposes those states.
ASSUMPTION: no external links on Manager pages in this effort (rung 5); overturned when a row needs one, then it gets an explicit external flag in the table.
ASSUMPTION: scope is the Manager layout (nav + page); the app shell and the PlatformSwitcher's Fanvue tile are outside (rung 2 reading of ADR-0081 "every control on every Manager page, nav entries included"); overturned if the owner counts the switcher tile as a Manager control.

## Testing Decisions

- One seam: vitest (jsdom) over rendered Manager pages and the pure Control table. External behaviour only: what renders, its attributes and accessible description, what a click shows, whether fetch was called. No assertions on hook internals.
- Control sweep shards: every registry page × the seven state/viewport runs; zero findings expected. Failure messages list every finding for the page, not just the first.
- Plant test: a tiny fake registry of planted pages, one per `Finding.problem`, plus one clean page; asserts the sweep reports exactly the planted problem on each and nothing on the clean one (mutation proof, as `scripts/of-mirror-check/plants/phase4-fail.json`).
- Greyed behaviour test (inside the sweep, per greyed element): `toHaveAccessibleDescription(reason)`, `title` equals the shown reason, `aria-disabled="true"`, not `:disabled`; a click and Enter keypress show the note with the reason and cause no fetch and no navigation.
- Doc test: `expect(controlTableDoc(CONTROL_TABLE)).toMatchFileSnapshot(<repo>/docs/fanvue-manager-controls.md)`, plus the row checks (Not wired has reason + park, hidden has reason), plus the doc holds no UUID-shaped or email-shaped string.
- Iterate with `pnpm exec vitest related --run <changed files>`; full `pnpm test:run` before PR (CLAUDE.md test loop).
- Prior art: `app/app/page.render.test.tsx` + `app/components/home/dashboardControls.ts` (a static control catalogue whose rendered `[data-control]` set must equal the catalogue, checked against a doc on disk); `scripts/fansly-mirror-check/clickall.py` + `test_clickall.py` (Inert list with reason per entry, stale entries fail); `scripts/of-mirror-check/dead*.py` (the OF Not-yet sweep, `data-oi-wired` marker, `ALLOWED` write set); `app/lib/ofMirrorBrowserOnly.test.ts` (disabled + title + marker asserted per button); `scripts/proxy-health/flags_off.py` + `test_flags_off.py` (each listed item carries a reason; an unlisted one fails); `scripts/comment_budget.py --check` (a checked artifact with a documented update command).

## Acceptance

```sh
cd repo/app
# sweep (all shards), plants, doc + row checks: zero findings
nice -n 10 pnpm exec vitest run fanvueControlSweep fanvueControlDoc
# the plant test exists and ran (sweep cannot be blind)
nice -n 10 pnpm exec vitest run fanvueControlSweep.plants --reporter=verbose | grep -q "unmarked"
# doc exists, is committed and matches the table
test -s ../docs/fanvue-manager-controls.md
git diff --exit-code -- ../docs/fanvue-manager-controls.md
grep -q '^## Not yet' ../docs/fanvue-manager-controls.md
# no identity values in the doc
! grep -Eiq '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' ../docs/fanvue-manager-controls.md
! grep -Eq '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' ../docs/fanvue-manager-controls.md
# no mirror markup or plumbing reused
! git grep -nE 'FanslyMirrorChrome|ofMirror' -- components/fanvue-manager
# full app suite before PR
nice -n 10 pnpm test:run
cd .. && { [ -x venv/bin/python ] && venv/bin/python scripts/comment_budget.py --check || python3 scripts/comment_budget.py --check; }
```

## Depends on

- Phase 01: the Control table (every row with id, page, status, reason, Lacks vs Not wired, and the Capability each read-backed row needs) and the Fixture provider (`FanvueReads`).
- Relay ticket 11 (outside this effort's Phases): `capabilityPresentation(platform, cap)` and the `fanvue` Platform table row; until it lands the lacks-state rule runs against the Control table's own reasons.
- Phase 02: the `/fanvue-manager/*` route, Manager layout and nav, the `fanvue_manager` flag, the Manager page registry, and the tracer pages the sweep first runs on.
- Phase 03 is not a prerequisite for landing the marking helper and the sweep (pages enter the sweep as they join the registry); this Phase is done only once Phase 03's pages are all in the registry and the sweep is green over them.

## Out of Scope

- Authoring Control table rows, statuses and reason text: Phase 01 (derived from the Gap table through Capability presentation); this Phase renders and checks them.
- Building the remaining pages and their fixture states: Phase 03.
- Desktop + phone, light + dark screenshots, including one with a greyed note open: Phase 05's verify-app Fanvue run, the effort's screenshot seam.
- A Playwright/browser click sweep: rejected above; Phase 05 is the real-path proof.
- Building any write: the plan defers writes to a later planning run; every write control stays greyed Not wired, parked `writes`.
- The app shell, the PlatformSwitcher Fanvue tile and the `fanvue_manager` flag itself: Phase 02.
- Keyboard shortcuts with no visible control, drag-and-drop targets and context menus on right click: none planned for an original read-only UI (YAGNI); a future one gets a row when it is built.
- Moving the Fansly Manager to Control statuses: ADR-0081 binds the Fanvue Manager only.
- An ESLint rule for unmarked JSX controls: the render sweep sees resolved DOM including dynamic ids, which a static lint cannot (YAGNI).

## Further Notes

- Not-yet list "at zero": cannot be zero in a read-only effort (every write is Not wired); the plan's other branch, each parked with a reason, is the one this Phase enforces.
ASSUMPTION: "not-yet list" = the Control table's Not wired rows, not its Lacks rows (rung 3: glossary Lacks reason vs Not wired); overturned if the owner wants Lacks rows in it too, then the doc section widens.
- Ticket order: the marking helper and the sweep should land before the bulk of Phase 03, so pages are born marked rather than retrofitted.
ASSUMPTION: ticket ordering above (rung 4: cheaper to mark at birth than retrofit 110 pages); overturned by the coordinator's ticket order.
- Doc generation uses vitest's built-in file snapshot (`toMatchFileSnapshot`, regenerate with `pnpm exec vitest run fanvueControlDoc -u`); no repo test uses it yet.
ASSUMPTION: file snapshot over a new script (rung 5: no new tooling); overturned if the repo wants a `--check/--write` script like `comment_budget.py`.
ASSUMPTION: six shards, each expected under the slow-jsdom 15 s per-test timeout (rung 5, unmeasured: house jsdom renders take 0.6–2.3 s alone per `vitest.config.ts`); overturned by measurement, then shard count or the slow-jsdom list changes.
- Greyed is never the guard: the Relay still refuses with `platform_lacks:` before any side effect (ADR-0081); the sweep's fetch spy only proves the UI sends nothing.
