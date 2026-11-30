# Phase 01 — Harness truth

**Objective.** A Click sweep on the Mock stack over the committed Fansly mirror finishes at desktop and phone with no `error` or `no-frame` rows. Phone Unreachable rows stay under 10% of phone rows, and each Unreachable row says why and what covered it. Every Dead click is sorted into `dead-broken` or `inert-by-design` against an Inert list that gives each entry a reason. `dead-broken` is then exactly Phase 2's worklist.

## Problem Statement

The Click sweep (`scripts/fansly-mirror-check/clickall.py`) is the only tool that says which Fansly Manager clicks work, and its numbers cannot be trusted today. The 2026-11-29 runs reported these Dead clicks:

| Run | Viewport | Dead | Total clickables |
|---|---|---|---|
| Mock stack, committed tree | desktop | 310 | 452 |
| Mock stack, committed tree | phone | 217 | 378 |
| Live-Fansly run | desktop | 37 | 133 alive |
| Live-Fansly run | phone | 18 | 124 alive |

These numbers have three faults:

1. At phone, about 355 controls come back "covered/unreachable". A fresh single-page probe found every one of them clickable, so this is likely a harness artifact (inferred). Those controls are never clicked, which hides both working and broken ones.
2. About 35 frame errors ("null querySelector") follow frame reloads. A frame evaluate that is not wrapped and runs during a reload or remount escapes the job's loop. The job then writes one `error` row and drops every control left on that page.
3. The sweep has only `alive` and `dead`. A Save button that is silent on purpose is counted the same as a Closer that fails to close. So nobody can tell which of the ~500 dead clicks are bugs.

An operator using Fansly Manager meets the real bugs in that pile, such as popup closers and pencils that do nothing. The people fixing them have no list they can trust.

## Solution

The person running the sweep starts the Mock stack and runs `clickall.py` as today. The run now does the following:

- It clicks what a user can reach at phone as well as at desktop.
- It survives frame reloads: it finds the frame again, finds the control again by identity, and retries.
- It never counts a click alive because a snapshot failed or the frame detached.
- It counts a click on a link or tab for the page already shown as alive: Fansly's own click there changes nothing either, so the control behaves like Fansly.
- Every control it reports as unreachable says why, and what covered it. On a State page, the parent page's content behind the State's backdrop is left out of collection, not reported unreachable; the parent page's own sweep clicks it.
- Signatures keep today's format, frozen in one pure function with a pytest table, and every collected control says explicitly whether it is shared chrome.
- It sorts every Dead click into `dead-broken` or `inert-by-design`, using an Inert list kept in the check script. That list names each Inert control by page and signature, with a reason kind (`write`, `external` or `not-mirrored`) and a short reason that names its evidence. The generated pages stay as they are.

The report lists three outcomes: `alive`, `dead-broken` and `inert-by-design`. `report.md` opens with the `dead-broken` groups, which is Phase 2's worklist, then the Inert groups with their reasons, then the full table. A new `--strict` flag fails the run on any `dead-broken`, `error`, `no-frame` or `gone` row, and any Inert entry that matched nothing. It is the zero-Broken gate Phase 2's Acceptance uses, and Phase 3 re-runs.

## User Stories

1. As the person running the Click sweep, I want phone controls that a user can tap to be tapped and not reported as covered, so that the phone numbers describe the mirror and not the harness.
2. As the person running the Click sweep, I want every row reported as unreachable to say what covered it (the element hit in the frame or in the top page, as a signature), so that a real overlap (app chrome over the frame) can be told apart from a probe bug. Parent content behind a State's backdrop is not a row at all (story 35).
3. *(Cut by the six-hats review: no fresh-page recheck. Story 4's A/B root-cause step and the phone `unreachable` ceiling under Testing Decisions guard against a probe that agrees with itself.)*
4. As the person running the Click sweep, I want the cause of the ~355 phone "covered" rows measured and fixed in the harness's probe or load path, so that a clean full phone run has `unreachable` under 10% of phone rows, with the cause and the fix written in the decision log.
5. As the person running the Click sweep, I want a frame that reloads or remounts in the middle of a page to be found again, the control found again by `(sig, label, ord)` in a fresh collect, and the failed step retried, so that ~35 "null querySelector" errors stop wiping the rest of a page's controls and a retry never probes a different control through a stale index.
6. As the person running the Click sweep, I want a step that still fails after its retry to cost one row (`error`, with the reason), not the whole page, so that one flaky control never hides its neighbours.
7. As the person running the Click sweep, I want a frame that detaches during the settle window to be judged against a frame found again (URL changed, or snapshot changed against the pre-click one), and not counted alive just because it detached, and a pre-click snapshot that fails twice to make the row `error` rather than comparing against nothing, so that neither a remount the click did not cause nor a failed snapshot shows up as an Alive click.
8. As the person running the Click sweep, I want a page's controls collected only after the frame has stopped remounting (the frame element unchanged for a quiet window), so that probes do not run against a document that is about to be replaced.
9. As the person running the Click sweep, I want each Dead click sorted into `dead-broken` or `inert-by-design`, so that the dead total splits into bugs and controls that are silent on purpose.
10. As the person running the Click sweep, I want an Inert list in the check script: entries matched by page glob, signature and optional exact label, each with a viewport set, a reason kind (`write`, `external`, `not-mirrored`) and a reason, so that each Inert control is named and explained in one place (ADR-0079).
11. As the person running the Click sweep, I want a Dead click that no Inert entry matches to be `dead-broken` by default, so that a new or renamed control shows up loudly instead of passing as inert.
12. As the person running the Click sweep, I want an Alive click to stay `alive` even when an Inert entry matches it, and such a match not to count as using the entry, so that a control fixed later is never hidden behind the list.
13. As the person running the Click sweep, I want the run to list Inert entries that matched no Dead click, and `--strict` to fail on them, so that entries a recapture or a fix made stale are removed instead of piling up.
14. As the person running the Click sweep, I want every Dead group in the committed tree's Mock-stack run classified once, by the plan's three Inert reasons and the OF mirror's precedent for each, with every non-Inert group left as `dead-broken`, so that Phase 2 gets one complete worklist. The Mock-stack run had 310 dead at desktop and 217 at phone before the harness fixes; the counts change once they land.
15. As the person running the Click sweep, I want a Fansly control whose click would write (Save, Create, Like, Follow, Send, upload, a settings toggle) to be listed as `write`, following the OF mirror's "Writes:" lists, so that the list draws the read-only line where the OF mirror draws it. An OF "Read-only:" control that does not write (a filter button, for example `scripts/of-mirror-check/README.md:736–738`) is not `write` evidence; such a Fansly control is `not-mirrored` when the filtered view was never captured, else `dead-broken`.
16. As the person running the Click sweep, I want a control that leaves for another site (help centre, social link, app store, payment provider) listed as `external`, so that outside links are named and not mistaken for broken ones.
17. As the person running the Click sweep, I want a control whose target the mirror does not hold listed as `not-mirrored`. That covers a link the generator rewrote to `#` because no Mirror page matched, and an opener for a State the capture never took. I want this so that missing pages are named, and recapture stays out of this effort. A `#` href alone does not prove which reason applies, because the generator writes `#` for an outside URL, an unmapped Fansly route and a mapped route with no page alike (`scripts/fansly-mirror.mjs:177–191`). Each entry's reason therefore names the evidence it rests on: the visible label or icon, the surrounding markup, or the generator's unwired-link report.
18. As the person running the Click sweep, I want the controls the plan names as broken left out of the Inert list, so that each comes out `dead-broken` for Phase 2, or `alive` when the harness fixes show its death was a harness artifact (noted in the decision log; Phase 2 still checks where it lands), and never `inert-by-design`. They are: desktop `statistics/overview/state-custom-range` `button.btn.modal-close`; desktop and phone `profile/state-edit` `i.fa-pencil.margin-left-1`; phone `messages/thread/state-notes-edit` `a.username-wrapper` (the fan links with exactly that class, href `#`; the `a.col-name.username-wrapper` link to the profile page is a different control), `div.btn.large.solid-blue` and `div.icon-right.pointer`.
19. As a Phase 2 implementer, I want `report.md` to open with the `dead-broken` groups (viewport, signature, label, the pages it appears on, count), so that I can work through the list group by group.
20. As a Phase 2 implementer, I want to delete an Inert entry I judge wrong and see its controls come back as `dead-broken`, so that a classification mistake is a one-line fix.
21. As the Phase 3 shipper, I want the summary line to read `clickables: N, alive: A, dead-broken: B, inert-by-design: I, skipped: S`, per viewport and in total, so that "0 dead-broken" is one grep away.
22. As the Phase 3 shipper, I want `--strict` to exit non-zero on any `dead-broken`, `error`, `no-frame` or `gone` row, any unused Inert entry, or any request the run already fails on (off localhost, non-GET from the mirror), so that one exit code gates the click work.
23. As the Phase 3 shipper, I want `--strict-states` kept, failing on `dead-broken` inside a State's modal (an `inert-by-design` there passes), so that the existing popup gate keeps its meaning under the new labels.
24. As the Phase 3 shipper, I want `report.json` to carry a `summary` object (per-viewport counts for every result, unused entries) beside `rows` and `failures`, so that acceptance checks read numbers rather than parsing prose.
25. As the owner, I want no identity value (real label, username, id) in the Inert list or in any report: Inert labels and reasons go through the same `textKinds` scrub as row labels, and a hit fails the run; row `covered_by` and `why` text and every `failures` line go through the same scrub and are masked before any report is written, so that the list can ship to the public repo with the rest of the script and no new report field carries what labels used to.
26. As the owner, I want the generated pages and the generator untouched by this Phase, so that the Leak guard (`markup-policy.mjs`, `node scripts/fansly-mirror.mjs --check`) stays green and no markup hacks enter (ADR-0079).
27. As a maintainer, I want the classification and the Inert-match logic to be one pure function, and the exit decision (`--strict`, `--strict-states`, failures) another, each with a pytest table, so that the sorting rules and the gate are proved in seconds without a dev server.
28. As a maintainer, I want the README's clickall paragraph to describe the new outcomes, `--strict`, `--pages`, the Inert list's entry shape and the summary lines, so that the doc matches the script.
29. As the person running the Click sweep, I want the sweep to stay on the Mock stack (`next dev --webpack -p 3091`, nice 10, no Relay, nothing off localhost), so that the build loop never touches Fansly or a paid service.
30. As the operator of Fansly Manager, I want the broken clicks behind these numbers found reliably, so that the follow-up fixes (Phase 2) cover every real dead control I would hit, and only those.
31. As the person running the Click sweep, I want only shared chrome (a control inside `header`, `nav`, `footer`, `aside` or `[data-oi-nav]`) claimed once per viewport, and page content claimed once per page, with each row listing how many same-identity occurrences it stood for, so that a dead control on one page is never hidden by an alive control with the same signature and label on another.
32. *(Cut by the six-hats review: no `--fault` switches and no mutation check. The full run, which hit ~35 reload errors before, exercises the retry path, and the `classify`/`exit_code` tables prove the dead-broken path. `--pages <glob>` stays, for Phase 2's focused repros.)*
33. As a maintainer, I want CONTEXT.md's "Derived fixture" entry corrected to say Mock-stack sweeps run on the committed tree, and the Derived fixture is the generator's no-capture proof, so that the glossary matches what this Phase sweeps (Further Notes).
34. As the person running the Click sweep, I want a click on a link or tab for the page already shown counted `alive` with `same_page: true` (an anchor whose href path is the shown page, or a tab Fansly's markup marks current: `.tab-nav-item.selected`, `.tab-nav-item2.selected`, `[aria-current=page]`, `[aria-selected=true]`), so that a control that behaves like Fansly's (its click changes nothing there either) is neither a Broken control nor a fourth Inert reason; ADR-0079's three reasons stay as they are.
35. As the person running the Click sweep, I want a State page's collection to leave out the parent page's controls behind the State's backdrop (the probe's hit is the State's own backdrop), never counting them `unreachable`, so that `unreachable` counts only real misses and those controls are clicked on the parent page's own sweep.
36. As a Phase 2 implementer, I want the signature format frozen in one pure `signature(tag, classes, landmark)` with a pytest table, and every collected control to carry an explicit `chrome` boolean, so that `closers.py`, Inert entries and the plan's named selectors keep matching while the harness changes, and claim scope and the `pages: "*"` guard never guess chrome from landmark text (a `[div…]` landmark is a `[data-oi-nav]` div or a modal div alike).

## Implementation Decisions

- **Owns.**
  - The Click sweep script (`scripts/fansly-mirror-check/clickall.py`): harness fixes, the Inert list, classification, report and flags.
  - Its README paragraph (`scripts/fansly-mirror-check/README.md`).
  - A new pytest table beside the script (`scripts/fansly-mirror-check/test_clickall.py`).
  - The CONTEXT.md "Derived fixture" entry (story 33).
  - Nothing else. `mocks.py` changes only if the frame-stability wait belongs in its `mirror_frame` helper (render.py and navigate.py share that helper, so a change there must keep them green).
- **Interfaces.**
  - CLI: today's flags stay (`--capture`, `--plan`, `--jobs`, `--viewports`, `--strict-states`), plus `--strict` and `--pages <glob>` (limits a run to matching page keys, for Phase 2's focused repros).
  - Module level:
    - `INERT`: the Inert list, a list of entries.
    - `classify(rows, inert, swept) -> unused`: pure. It sets each Dead row's result to `dead-broken`, or to `inert-by-design` with `kind` and `reason`. It leaves every other result alone and returns the entries that matched no Dead row. `swept` is the set of `(viewport, page)` pairs the run covered; an entry none of whose viewports and pages were swept is not reported unused, so `--viewports desktop` or `--pages` runs do not fail `--strict` on entries they never looked at.
    - `exit_code(summary, failures, strict, strict_states) -> int`: pure, the whole exit decision under Contracts.
    - `signature(tag, classes, landmark) -> str`: pure, today's format frozen: the tag, then up to four sorted classes that do not start with `oi-` and hold none of `:`, `[`, `]`, `/`, each prefixed `.`, then ` [<landmark>]`, where the landmark is the closest modal or chrome ancestor's local name plus its first class, or `page`. `COLLECT` returns the parts and Python builds the string, so `closers.py` imports the same function (Phase 2) and harness changes cannot move the format.
    - `COLLECT` returns `chrome` per control: true when the control sits inside `header`, `nav`, `footer`, `aside` or `[data-oi-nav]`.
    - The `__main__` guard stays, so pytest can import the module (the venv has Playwright).
- **Schema.** None (no tables). Inert entry shape, trimmed to the decision:
  ```python
  {"pages": "statistics/*",        # fnmatch glob, or tuple of globs, against the row's page key; "*" only for a shared-chrome signature
   "sig": "a.footer-link [footer]", # exact Click sweep signature (tag, ≤4 sorted classes, landmark)
   "label": None,                   # exact label after redaction, or None for any
   "viewports": ("desktop", "phone"),
   "kind": "external",              # write | external | not-mirrored
   "reason": "Fansly help centre, outside site (label 'Help', footer link list)"}
  ```
  `classify` raises when an entry with `pages: "*"` matches a row whose `chrome` is false, so a page-content entry must name its pages (ADR-0079: matched by signature and page). The guard reads the row's `chrome`, never the landmark text, which cannot tell a `[data-oi-nav]` div from a modal div.
- **Contracts.**
  - **Row results.** These are `alive`, `dead-broken`, `inert-by-design`, `skipped-risky`, `unreachable`, `gone`, `error` and `no-frame`. `dead` no longer appears in any output.
    - `inert-by-design` rows carry `kind` and `reason`.
    - `alive` rows from a click on the page already shown carry `same_page: true` (story 34).
    - Every row with a control carries `chrome` (boolean).
    - `unreachable` rows carry `why` (`hidden`, `zero-size` or `covered`), plus `covered_by` when covered.
    - Every counted row carries `dupes`: how many same-identity occurrences the claim stood for (1 when unique).
  - **`report.json`.** `{"rows": [...], "failures": [...], "summary": {...}}`. The summary holds:
    - `viewports`: `{<vp>: {<result>: count}}`, one key for every result above.
    - `unused_inert`: a list of entries, each given as page glob, signature, label and kind.
  - **`report.md`.** Three sections, in this order: Dead-broken groups (viewport, signature, label, pages, count), Inert groups (with kind and reason), then the full table.
  - **Stdout.** One line per viewport and one in total: `clickables: N, alive: A, dead-broken: B, inert-by-design: I, skipped: S`. Then these lines:
    - `not counted: unreachable U, gone G, error E, no-frame F`
    - `unused inert entries: K`
    - `dead-broken in State modals: M`
  - **Exit codes.**
    - Without flags: 0 unless a request leaves localhost, the mirror sends a non-GET, or any scrub hit lands in an Inert label or reason.
    - `--strict-states` also fails when M is greater than 0.
    - `--strict` also fails on B, E, F, G (`gone`) or K greater than 0.
  - **Who reads these.** Phase 2 reads `report.md` and its Acceptance gates on `--strict --strict-states`. Phase 3 re-runs Phase 2's Acceptance, so the same exit code gates the ship.
- **Claim scope.** A claim is `(viewport, page-or-"", sig, label)` as today, but the page part is `""` only when the control's `chrome` is true (inside `header`, `nav`, `footer`, `aside` or `[data-oi-nav]`); page content and State-modal controls are claimed per page. Today's claim drops the page for every non-modal control (`clickall.py:98–119`), so a dead control can vanish behind an alive one elsewhere. Same-identity duplicates on one page still collapse to one click (the first `ord`), counted in `dupes`. The ticket writes the full run's wall time and clickable count beside today's in the decision log, so the cost of per-page claims is measured, not guessed.
- **Classification runs after the scrub.** Inert labels match the redacted label, so a label that carries an identity can only be matched by `label: None`. Shared chrome is claimed once per viewport by whichever job reaches it first, so its row's page varies from run to run; only those entries use `pages: "*"`. Page content and State-modal controls are claimed per page, so their page key is stable.
- **Scrub coverage.** The run sends every row's `label`, `signature`, `covered_by` and `why`, every `failures` line, and every Inert entry's `label` and `reason` through one `kinds.mjs` call. Row and failure hits are masked (`[redacted]`) before any report is written. An Inert hit becomes a `failures` line, so the run exits non-zero even without `--strict`.
- **Click oracle.** A pre-click `SNAP` failure goes through the retry helper; if it fails again the row is `error`, never a comparison against `None` (today `before=None` makes any later snapshot differ, `clickall.py:121–133`). A detach in the settle window is judged per story 7. A select, a new page, a dialog, a file chooser and a main-frame navigation request still count as alive, as today. A click on a link or tab for the page already shown counts alive with `same_page: true` (story 34): the oracle knows it before the click, from an anchor whose href path is the shown page or from Fansly's current-tab mark.
- **Phone "covered" fix.**
  - Root cause first. Run an A/B on the same page and control: sweep probe vs fresh probe, using `covered_by`. Candidates, all inferred:
    - The frame remounts between collect and probe.
    - The top page's scroll or viewport offset under `is_mobile`, between the frame's `scrollIntoView` and `parent.document.elementFromPoint`.
    - State left behind by an earlier tap on the shared per-viewport page.
  - The fix goes in the probe or load path. Done means phone `unreachable` is under 10% of phone rows on a full run, with the A/B result (cause and fix) in the decision log.
  - On a State page, a control whose probe hit is the State's own backdrop (`a.oi-state-backdrop`, or Fansly's `.back-drop` / `.cdk-overlay-backdrop`) is parent content: it is dropped from that page's collection before claiming and is not a row (story 35). The parent page's own job clicks it. Other covers that stay real (app chrome over the frame) are correct `unreachable` rows.
- **Frame-reload fix.**
  - Every frame evaluate in a job goes through one helper. On a detached-frame error or a null-document error, the helper finds the frame again with `mirror_frame` (or reloads the page when the frame has gone), runs `COLLECT` again, finds the control's new index by `(sig, label, ord)`, and retries once. `PROBE` reads `window.__oiCA`, which a new document does not have (`clickall.py:25–39`), so an index from the old collect is never reused. A control the new collect lacks is `gone`. A second failure writes that row as `error` and the job goes on.
  - `load()` returns only after the iframe element has stayed the same for a quiet window. `FanslyMirrorFrame` keys its iframe on `src|shown`, so it remounts when the creator pick resolves (inferred cause; observed in `app/components/fansly-manager/FanslyMirrorFrame.tsx`).
  - A detach during the settle window is judged as in story 7.
- **How dead groups are classified.** The input is one full Mock-stack run on the committed tree after the harness fixes. Dead rows are grouped by viewport, signature and label. Each group is decided from the committed, scrubbed page markup around the control, with no capture read:
  - Fansly would write (the OF mirror's "Writes:" controls, the RISKY verbs, toggles and uploads): `write`. A write-looking label is not enough when the generator already wired the control (for example a modal Save that `wire.mjs` treats as a Closer, `scripts/fansly-mirror/wire.mjs:38–62`); such a control is alive or broken, never Inert.
  - Clearly outside Fansly (help, social, store, payment), shown by its label, icon or surrounding markup: `external`.
  - An anchor rewritten to `#` by the generator whose label or the generator's unwired-link report shows a Fansly page the plan does not hold, or an opener whose State was never captured: `not-mirrored`. `#` alone is not evidence (story 17).
  - Anything else: no entry, so it stays `dead-broken`. That includes an opener or Closer of a State the mirror holds, a link or tab to a mirrored page, and the plan-named popup controls in story 18.
  - A tab for the page already shown (the generator gives it no wire, `scripts/fansly-mirror/menus.mjs:63`) is not Dead at all: the oracle counts it alive (story 34), so it needs no entry.
  - Each `reason` names its evidence in a few words, so a wrong entry is visible when read.
- **Sweep scope.** The run covers every routable Mirror page of the committed tree (`mirror_pages()`, which drops the landings that route to Built pages or redirect, `app/lib/fansly-mirror-route.ts:12–26`; the tree holds 65 page files including 14 States) plus the four Built pages, both viewports, `--jobs 4`, nice 10. Built pages stay in: the plan's goal is "every click in the Fansly Manager mirror (/fansly-manager/*…)" (goal line 1), and today's sweep already covers them. `--capture` is the capture the tree was generated from (for the scrub's identities), and `--plan` defaults to `fansly/capture/mirror_plan.json`.
- Work starts on a branch with `origin/main` merged (#1359 touched `fansly/capture` docs and `server.py`).
- No code comments, except for a why that is not obvious, for example why a detach is judged against a re-found frame.

ASSUMPTION: the Inert list and `classify` live in `clickall.py` itself, as ADR-0079 names it (rung 3/5), and are not in a sibling module. This is overturned if the list grows past what keeps the script readable. A sibling `inert.py` imported by clickall would then follow the of-mirror-check `dead_*.py` precedent.

ASSUMPTION: an opener for a Fansly State the capture never took counts as `not-mirrored` (rung 5). The plan names only write, external and not-mirrored as Inert reasons, and recapture is out of this effort. This is overturned if the owner wants those openers treated as Broken controls and recaptured.

ASSUMPTION: an anchor the generator rewrote to `#` is listed `not-mirrored` only when its label or the generator's unwired-link report points at a Fansly page the plan does not hold, and is decided without reading the capture (rung 4/5). A `#` anchor without such evidence stays `dead-broken`. This is overturned if Phase 2 or review finds a listed one whose Fansly target is a Mirror page. Deleting its entry turns it back to `dead-broken`.

ASSUMPTION: the oracle knows a tab for the page already shown by Fansly's own current-tab mark (`selected` on `.tab-nav-item` / `.tab-nav-item2`, present on the committed tab rows by grep of `app/public/fansly-mirror/pages`, rung 1 for the mark) or by an anchor whose href path is the shown page, not by reading the generator's `TABS`/`MENU` tables (rung 5). This is overturned if the full run shows a `dead-broken` menu item or tab whose generator target is the shown page without such a mark; the oracle then reads that target from the generator's tables through `pages.mjs`.

ASSUMPTION: claims for page content move from per-viewport to per-page (rung 4/5: more clicks, nothing hidden; kept over the six-hats cut because today's page-less claim, `clickall.py:101`, makes page-keyed Inert matches and the unused-entry gate depend on which job won the claim, and never clicks a dead copy on a second page). This is overturned if the measured full run takes over 30 minutes at `--jobs 4`. Page content would then be claimed per viewport again, and each Dead row re-clicked on every other page that holds it.

ASSUMPTION: `gone` fails `--strict` (rung 4: loud first; a transient control can be listed later). This is overturned if a clean run shows `gone` rows that are legitimately transient, in which case they get their own exemption list with reasons.


## Testing Decisions

- **Seam 1 (primary): the Click sweep run on the Mock stack.** Its public interface is the CLI, its exit code, its stdout summary lines and `report.json`. Harness truth can only be observed here, so every harness story (1, 2, 4–8, 13, 21–25, 34, 35) is proved by one full desktop and phone run on the committed tree. That run checks:
  - `error`, `no-frame` and `gone` are 0.
  - Every `unreachable` row carries a `why`.
  - No `unreachable` row on a State page is covered by a backdrop (story 35).
  - Every row with a control carries a boolean `chrome`; every `same_page` row is `alive`.
  - Phone `unreachable` is under 10% of phone rows (it was ~355 of ~733 before), so the old phone bug cannot pass on self-reported zeroes.
  - No row is `dead`, and every `inert-by-design` row has a valid kind and a reason.
  - Each control in story 18 has at least one row, every row `dead-broken` or `alive` and none `inert-by-design`; an `alive` one is noted in the decision log as a harness artifact for Phase 2.
- **Seam 2: `classify` and `exit_code` in a pytest table.** The test (`scripts/fansly-mirror-check/test_clickall.py`) imports the module and passes made-up rows and entries. It covers:
  - Dead with a match gives `inert-by-design` with kind and reason; dead without a match gives `dead-broken`.
  - Alive with a match stays `alive` and the entry counts as unused.
  - Page glob vs exact page, `"*"`, and a tuple of globs.
  - Label `None` vs an exact label vs a `[redacted]` label.
  - A viewport outside the entry's set does not match.
  - `skipped-risky`, `unreachable`, `gone` and `error` rows are left alone.
  - Unused entries come back in input order; an entry whose viewports and pages were not in `swept` is not unused.
  - An entry with `pages: "*"` that matches a row with `chrome: false` raises; the same entry over `chrome: true` rows matches.
  - `signature`: tag only; one class; more than four classes (first four sorted kept); `oi-` classes and classes holding `:`, `[`, `]` or `/` dropped; landmark `page` vs a chrome landmark vs a modal landmark; the plan's named selectors (story 18) and the profile edit X (`i.blue-1-hover-only.fa-fw.fa-xmark.fal`) built from their parts give today's strings.
  - `exit_code`: 0 on a clean summary; 1 for each of B, E, F, G, K > 0 under `--strict` only; 1 for M > 0 under `--strict-states` only; 1 for any `failures` line with or without flags.

  The test asserts outcomes only, never internals. It runs via `scripts/run_tests_parallel.py --pytest scripts/fansly-mirror-check`.
- **Prior art.**
  - `scripts/of-mirror-check/test_sweep_diff.py` is a pure pytest table beside a Playwright check.
  - `scripts/proxy-health/test_*.py` shows the `run_tests_parallel.py --pytest` loop.

ASSUMPTION: the new pytest file is not wired into `scripts/run-tests.sh`, matching `scripts/of-mirror-check/test_sweep_diff.py` (rung 3). This is overturned if the owner wants check-script tables in the full suite.

## Acceptance

```bash
#!/usr/bin/env bash
set -euo pipefail
cd repo
MAIN=${MAIN:-$HOME/repo}
[ -e venv ] || ln -s "$MAIN/venv" venv
[ -e app/node_modules ] || ln -s "$MAIN/app/node_modules" app/node_modules
CAP=${CAP:-$HOME/Downloads/fansly-live-capture}
OUT=.scratch/fansly-mirror-check
CA=scripts/fansly-mirror-check/clickall.py
mkdir -p "$OUT"

nice -n 10 venv/bin/python scripts/run_tests_parallel.py --pytest scripts/fansly-mirror-check -j 8
node scripts/fansly-mirror.mjs --check
python3 scripts/comment_budget.py --check

if lsof -ti tcp:3091 -sTCP:LISTEN >/dev/null; then echo "port 3091 busy: not ours, stop"; exit 1; fi
(cd app && nice -n 10 pnpm exec next dev --webpack -p 3091 > "../$OUT/next.log" 2>&1 &)
trap 'lsof -ti tcp:3091 -sTCP:LISTEN | xargs kill 2>/dev/null || true' EXIT
until curl -sf -o /dev/null http://localhost:3091/fansly-manager/home; do sleep 3; done

SECONDS=0
nice -n 10 venv/bin/python $CA --capture "$CAP" --jobs 4 --viewports desktop,phone | tee "$OUT/clickall.log"
echo "full run: ${SECONDS}s" | tee -a "$OUT/clickall.log"
cp "$OUT/clickall/report.json" "$OUT/report-full.json"
cp "$OUT/clickall/report.md" "$OUT/report-full.md"

grep -E '^clickables: [0-9]+, alive: [0-9]+, dead-broken: [0-9]+, inert-by-design: [0-9]+, skipped: [0-9]+$' "$OUT/clickall.log"
grep -E '^unused inert entries: 0$' "$OUT/clickall.log"

venv/bin/python -I - "$OUT/report-full.json" <<'EOF'
import json, re, sys
r = json.load(open(sys.argv[1])); s = r["summary"]; rows = r["rows"]
assert not r["failures"], r["failures"]
for vp in ("desktop", "phone"):
    v = s["viewports"][vp]
    assert v["error"] == 0 and v["no-frame"] == 0 and v["gone"] == 0, (vp, v)
    assert v["alive"] > 0, (vp, v)
ph = s["viewports"]["phone"]
assert ph["unreachable"] < 0.1 * sum(ph.values()), ph
assert s["unused_inert"] == [], s["unused_inert"]
assert not any(x["result"] == "dead" for x in rows)
for x in rows:
    if x["result"] == "unreachable":
        assert x.get("why") in ("hidden", "zero-size", "covered"), x
    if x["result"] == "inert-by-design":
        assert x["kind"] in ("write", "external", "not-mirrored") and x["reason"].strip(), x
    if x["signature"] != "-":
        assert isinstance(x.get("chrome"), bool), x
    if x.get("same_page"):
        assert x["result"] == "alive", x
    if x["result"] == "unreachable" and x["page"].rsplit("/", 1)[-1].startswith("state-"):
        assert not re.search(r"backdrop|back-drop", x.get("covered_by") or ""), x
def has(sig, want, exact):
    tag, *cls = sig.split(" [")[0].split(".")
    wtag, *wcls = want.split(".")
    return tag == wtag and (set(wcls) == set(cls) if exact else set(wcls) <= set(cls))
named = [("desktop", "statistics/overview/state-custom-range", "button.btn.modal-close", False),
         ("desktop", "profile/state-edit", "i.fa-pencil.margin-left-1", False),
         ("phone", "profile/state-edit", "i.fa-pencil.margin-left-1", False),
         ("phone", "messages/thread/state-notes-edit", "a.username-wrapper", True),
         ("phone", "messages/thread/state-notes-edit", "div.btn.large.solid-blue", False),
         ("phone", "messages/thread/state-notes-edit", "div.icon-right.pointer", False)]
for vp, page, want, exact in named:
    hit = [x for x in rows if x["viewport"] == vp and x["page"] == page and has(x["signature"], want, exact)]
    res = [x["result"] for x in hit]
    assert res and set(res) <= {"dead-broken", "alive"}, (vp, page, want, res)
print("phase 1 full run: ok")
EOF

# manual: read the Dead-broken and Inert sections at the top of .scratch/fansly-mirror-check/report-full.md; each Inert reason should name its evidence and read true for its control. A wrong entry is deleted, not argued.
```

## Depends on

No earlier Phase. Phase 2 (Fix broken clicks) consumes this Phase's `dead-broken` worklist. Phase 3 (Proof + ship) re-runs Phase 2's Acceptance, which gates on `--strict --strict-states`.

Input, not a Phase: the capture root and `mirror_plan.json` the committed tree was generated from, which the scrub needs to know what an identity is. The coordinator names them (`CAP=`); the run reads the capture only through `kinds.mjs`, as render.py already does, and nobody cats it.

## Out of Scope

- **Fixing any Broken control, including the profile-edit Repeat load and the popup controls in story 18.** Phase 2 owns them. This Phase only makes them show up as `dead-broken` (or `alive`, when the harness fixes show the death was a harness artifact).
- **Editing the generator or the generated pages (`wire.mjs`, `markup-policy.mjs`, `app/public/fansly-mirror/**`).** ADR-0079 rules out markup markers, and generator changes belong to Phase 2.
- **A runtime Read-only note for Inert controls, as the OF mirror has.** ADR-0079 rejects it for this effort.
- **The Live-Fansly run.** It is optional in the plan, and its numbers inform but never gate (CONTEXT "Live-Fansly run"). The Inert list is keyed on the generated pages, which are the same in both stacks. Phase 3 decides whether to run it.
- **The Closer proof (48/48) and the Repeat-load 3/3 test.** Phase 2 builds `closers.py` and runs them; Phase 3 re-runs them.
- **Screenshots, the full suite on testbox, the PR, merge, deploy-all and WATCH.md.** Phase 3.
- **Recapturing Fansly.** The plan allows a recapture only "if ever needed", and uncaptured States are listed `not-mirrored` instead.
- **Sweeping the Derived fixture under `--strict`.** Its pages are made up and the Inert list targets the committed tree. The README's fixture run keeps `--strict-states` only.
- **A fresh-page recheck of unreachable rows (and any fallback click on recovered rows), `--fault` switches and a mutation check.** Cut by the six-hats review as YAGNI: the A/B root-cause step and the phone ceiling cover the probe, the full run (which hit ~35 reload errors before) covers the retry path, and the pytest tables cover classification and the gate.
- **Wiring the pytest table into `run-tests.sh`.** This follows house precedent; see the assumption under Testing Decisions.
- **Slop.** The plan says no, and the repo rule is opt-in only.
- **Seeding Built-page mocks.** Built pages run on today's mocks, which default to empty lists (`scripts/fansly-mirror-check/mocks.py:30–56`), so row-level controls such as Scheduled's Cancel are not reached; they are `skipped-risky` by verb anyway. Seeding them is a later effort.
- **Comparing one-worker and four-worker runs.** Shared-chrome rows land on whichever page reaches them first, so a row diff would be noise; the full run proves the paths instead.

## Further Notes

- CONTEXT "Derived fixture" says Mock-stack sweeps run on a mirror generated from the Derived fixture. They don't. The plan's 310/452 and 217/378 numbers and every named popup State come from the committed 65-page tree on the Mock stack. The Derived fixture has none of those States (`ls app/lib/__fixtures__/fansly-mirror/capture`). This Phase sweeps the committed tree. This Phase corrects the glossary line (story 33).

ASSUMPTION: `--capture` for the committed-tree sweep is `$HOME/Downloads/fansly-live-capture` (exists, `ls` 2026-11-29; fansly/capture/README.md "R=~/Downloads/fansly-live-capture"). The run reads it only through `kinds.mjs`, which already does that, and nobody cats it (rung 1/3). This is overturned if the tree was generated from another capture root, in which case `CAP=` points there.

ASSUMPTION: the phone `unreachable` ceiling in Acceptance is 10% of phone rows (rung 5: the old ~355 of ~733 fails it by far; State-backdrop covers no longer count, story 35). This is overturned if a clean run, after the A/B root-cause fix, measures more real covers, in which case the ceiling moves to that measured count with the evidence in the report.

ASSUMPTION: the worktree has no `venv` or `app/node_modules`, so Acceptance symlinks them from the main checkout, following the worktree symlink practice in memory (rung 3). `next dev --webpack` accepts the symlink. This is overturned if the coordinator provides them another way.

ASSUMPTION: Dead groups seen only in the Live-Fansly run (37 desktop / 18 phone) that do not reproduce on the Mock stack are not classified in this Phase (rung 2: the build loop is "Mock stack only"); Phase 3 lists them in the PR body as unclassified, for the owner. Joining the live rows offline to the Mock report by (page, signature, label), so only the unmatched remainder is listed, needs the 2026-11-29 live `report.json`; none exists locally (rung 1: `find` over the home directory, depth 6, no `clickall` folder, and no Fansly `report.json` in the checkouts or `/tmp`, 2026-11-29), so all 37 / 18 stay listed. This is overturned if that report turns up, then Phase 3 lists only the remainder, or if a live re-check shows a `dead-broken` there that the Mock stack hides.

ASSUMPTION: the story-18 check matches the plan's selectors as a subset of the signature's classes, except `a.username-wrapper`, matched exactly so the `a.col-name.username-wrapper` profile link is not swept in. The signature keeps at most 4 sorted classes, so a selector cut off by that limit needs the check loosened, not the signature widened (rung 5). This is overturned if a named control turns out not to be matched at all.

## Review

codex · 2026-11-29 (blind call, then draft call; both exit 0, workspace `/private/tmp/claude-501/fcx-ws.83eZ/review`). codex could not run the browser sweep (sparse checkout, `pages.mjs` → `ERR_MODULE_NOT_FOUND`), so every finding about live behaviour is inferred or from code; it measured the reporting defects with a stubbed `worker()`.

Blind call:
- **accept** — False greens in the click oracle: a `SNAP` failure before the tap leaves `before=None`, so any later snapshot "changes"; a detach counts alive (`clickall.py:121–133`). Rewritten under Click oracle and story 7: a second snapshot failure is `error`, never alive.
- **reject** — An enabled `select` always counts alive. A native picker changes no DOM, and today's rule (`clickall.py:134`) is deliberate; kept.
- **partial** — Same sig and label with different `ord` give one tap. Kept the per-page collapse (clicking every row of a list adds time, not findings) but each row records `dupes`, and claim scope changes (story 31).
- **reject** — A main-frame navigation request counts alive. It is a real reaction to the click, and a navigation that leaves localhost already fails through Relay.
- **accept** — The exit code ignores `error`, `gone` and `no-frame`. `--strict` now fails on E, F and G, decided in a pure `exit_code` with a pytest table.
- **accept** — Dedupe only proven shared chrome, keep page and viewport. Claim scope rewritten: page content is claimed per page; `pages: "*"` only for a chrome signature, enforced in `classify`.
- **partial** — A tab for the page already shown is dead and fits none of the three reasons (`menus.mjs:63` skips `href === here`). It stays `dead-broken` for Phase 2 rather than adding a fourth reason against ADR-0079 and CONTEXT "Inert control"; ASSUMPTION added.
- **accept** — An Inert entry needs evidence: `#` covers outside, unmapped and missing pages alike (`scripts/fansly-mirror.mjs:177–191`); the Notes State has one profile link and seven `#` links under `username-wrapper`; Profile Save is already wired as a Closer (`wire.mjs:38–62`). Stories 15, 17, 18 and the classification rules now require evidence in each reason, refuse `write` for wired controls, and match `a.username-wrapper` exactly.
- **reject** — The base fixture has 16 pages and 1 State, and the Derived fixture lacks the named States. This Phase sweeps the committed tree, not a fixture (Further Notes); a fixture sweep under `--strict` is out of scope.
- **partial** — Built-page mocks default to empty lists, so row controls are never reached (`mocks.py:30–56`). Recorded as out of scope; those controls are mostly RISKY-verb skips anyway.
- **reject** — Carry forward the account-modal exclusion. That rule guards real Fansly `/settings/account`; the Mock stack serves static pages and Relay blocks anything off localhost.
- **accept** — The scrub covers only labels and signatures (`clickall.py:154–161`), while `why`, the new `covered_by` and `failures` lines can carry text. Scrub coverage widened (story 25, Scrub coverage).
- **partial** — Test through the real shell and iframe with a planted dead, a planted inert and a genuinely covered control. Added `--fault plant-dead` and `--fault remount` with Acceptance runs. Rejected the planted inert control: it would need a test-only entry in the shipped Inert list, and `classify`'s table already proves matching.
- **accept** — Falsify the phone diagnosis with independent fresh-document probes. The recheck now uses Playwright's trial tap/click on a fresh page, not `PROBE`, and the A/B root-cause step stays.
- **partial** — Falsify "harness fixed" by reverting the fix once, and compare one-worker against four-worker runs. Mutation check added (Seam 1b). Worker-count diff rejected: shared-chrome rows land on whichever page reaches them first, so the diff is noise (Out of Scope).
- **partial** — Falsify the three-way split with a control that is silent on purpose for another reason. Same case as the current-page tab above; kept `dead-broken` plus ASSUMPTION.

Draft call:
- **accept** — Acceptance passed on a synthetic report with 355 phone covers, a recheck count of 0 and every named control `alive` (codex ran the assertions). Acceptance now requires a `recheck` verdict on every unreachable row, phone `unreachable` under 10% of phone rows, and at least one `dead-broken` (no `inert-by-design`) per named control.
- **accept** — The recheck can agree with the same broken probe. Its verdict comes from Playwright's trial action, every unreachable row records it, and `gone` counts as a disagreement. Partial on "add a known-tappable control that fails under the old probe": the A/B root-cause step covers that, with no extra committed check.
- **accept** — A retry can probe the wrong control, since `__oiCA` dies with the document (`clickall.py:25–39`). The retry helper re-collects and re-resolves by `(sig, label, ord)`; remount, exhausted retry and detach paths are proved by `--fault remount` plus the mutation check.
- **accept** — The Inert rules could hide wiring bugs (`#` ambiguity, OF "Read-only:" filters listed under "Writes: none" at `scripts/of-mirror-check/README.md:736–738`, and the eight `a.username-wrapper` links). Same rewrite as the blind finding: evidence-bearing reasons, OF "Writes:" only, exact selector match.
- **accept** — The page-less claim plus `pages: "*"` can suppress or misclassify a different control. Claim scope and the `"*"` guard rewritten.
- **accept** — `--strict` is untested, and Phase 3 does not invoke it (`phase-03-proof-and-ship.md:125–135` runs `--strict-states` plus row counts). Added the `exit_code` table and a plant-dead `--strict` run that must fail. The Phase 3 mismatch is noted under Contracts and Depends on for the plan review; that file is not this spec's to edit.
- **accept** — `set -e` with `| tee` swallowed the sweep's exit (codex measured `acceptance-continued`), and `pkill -f` could kill someone else's server on 3091. Acceptance now uses `bash` with `pipefail`, refuses a busy 3091, and on exit kills only the listener on the port it found free.
- **partial** — Built pages widen the scope, and the 65-page inventory is wrong. Inventory fixed to `mirror_pages()` (`fansly-mirror-route.ts:12–26`). Built pages kept: the plan's goal names "every click in the Fansly Manager mirror (/fansly-manager/*…)" (goal line 1), and today's sweep already covers them.
- **accept** — "Depends on: None" leaves out the capture input, and reports emit unscrubbed blocker signatures, exception text and URLs. Added an Input line naming the coordinator-supplied `CAP=` and widened scrub coverage. Partial on the capture-output rule: `kinds.mjs` reads the capture root as render.py already does, and the hard rule forbids catting `fansly/capture/out`, which this run never touches.

### Six hats

Six-hats review of the phase set, 2026-11-29, reconciled here for the bullets that touch this spec. Story and line numbers in the six-hats report refer to the pre-reconcile draft.

- **accept** — White: the `--strict-states` warning was stale, since Phase 3 already gates with `--strict --strict-states`. "Who reads these" and Depends on now say Phase 2's Acceptance gates on `--strict --strict-states` and Phase 3 re-runs it.
- **partial** — White: nobody classifies the dead groups seen only live (37 desktop / 18 phone). Kept unclassified here (rung 2: the build loop is "Mock stack only"), but no longer silently parked: Phase 3 lists them in the PR body as owner items (Further Notes ASSUMPTION). A live sweep is not added to any Phase.
- **accept** — White: the "Derived fixture" glossary fix had no owner. This Phase owns it (story 33, Owns).
- **accept** — Black: the story-18 assert failed if a harness fix made a named control alive. Story 18, the Seam 1 check and Acceptance now take `dead-broken` or `alive`, never `inert-by-design`, with an alive one noted in the decision log for Phase 2.
- **partial** — Black: per-page claims cost more clicks, unmeasured. Kept (see the claim-scope reject below), and the cost is now measured: Acceptance prints the full run's wall time and the ticket logs it beside today's, with a 30-minute fallback in the claim-scope ASSUMPTION.
- **accept** — Green: drop the `--fault` switches and the mutation check. Stories 28 and 32, the CLI, Contracts, Testing (Seam 1b) and Acceptance no longer carry them. `--pages` stays for Phase 2's focused repros. The retry path is exercised by the full run, which hit ~35 reload errors before; the dead-broken path is proved by the `classify`/`exit_code` tables.
- **accept** — Green: drop the trial-tap recheck. Story 3, the Recheck decision, `recheck_disagreements`, its stdout line and its two ASSUMPTIONs are gone. Every Unreachable row must carry `why`, and the 10% phone ceiling plus story 4's A/B root-cause step stay as the guard.
- **reject** — Green: drop the claim-scope rewrite. Today's claim key is `(vp, key if (is_state(key) and c["modal"]) else "", sig, label)` (`clickall.py:101`), so a non-modal control is clicked on whichever page's job reached it first. Under page-keyed Inert entries that makes a match, and so the "unused Inert entry" gate, depend on job order, and a dead copy on a second page is never clicked. Per-page claims are what let Acceptance's per-page named-control and unused-entry checks fail when the tree is broken. Kept, with the measured-cost fallback above.
- **accept** — Yellow: the pure, tabled `exit_code` makes "0 dead-broken" one trustworthy exit code. Kept as is.
- **accept** — Yellow: Inert entries must name their evidence; `#` alone does not count. Kept as is.
- **accept** — Blue: soften the story-18 assert and own the glossary line. Done (see above).
- **accept** — Blue: apply the YAGNI cuts. The fault, mutation and recheck machinery is cut; claim scope stays, for the reason given in the reject above.

### Fable gate F1

Fable plan gate, 2026-11-29: continue with edits. Coordinator decisions (decisions.md, F1 block) applied above in their own sections; lines below are the items that touch this spec.

- **F1c adopted** — a link or tab for the page already shown counts `alive` in the oracle with `same_page: true` (story 34, Click oracle, How dead groups are classified); the "tab stays `dead-broken`" ASSUMPTION is replaced by one on how the oracle detects it. ADR-0079's three Inert reasons are unchanged.
- **F1e partial** — the offline join of live dead rows to the Mock report by (page, signature, label) runs only if the 2026-11-29 live `report.json` exists locally; none found, so the live-only ASSUMPTION stands with all 37 / 18 listed (Further Notes).
- **F1g adopted** — on a State page, parent content behind the State's backdrop is dropped from collection, not counted `unreachable` (story 35, Phone "covered" fix, Seam 1, Acceptance assert; story 2 and the 10% ASSUMPTION reworded).
- **F1h adopted (this spec's half)** — signature format frozen in a pure `signature()` with a pytest table, and `COLLECT` emits an explicit `chrome` boolean that claim scope and the `pages: "*"` guard read (story 36, Interfaces, Schema, Contracts, Claim scope, Seam 2, Acceptance). The per-State Closer inventory half is Phase 2's.
