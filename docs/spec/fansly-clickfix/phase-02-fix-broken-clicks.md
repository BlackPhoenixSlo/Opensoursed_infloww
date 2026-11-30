# Phase 02 — Fix broken clicks

**Objective.** On the mock stack, a Click sweep at desktop and phone passes Phase 1's `--strict --strict-states` gate except for the `dead-broken` groups this Phase's stop rule parks, each listed in `.scratch/fansly-clickfix/parked.json` and named in the PR as an owner item. The profile edit popup's X closes on three Repeat loads in a row at both viewports, checked by a committed `closers.py` that went red on the pre-fix tree first (dev server, then held replies, then a production build, before anything is parked); every State keeps at least as many closed Closers as on the pre-fix tree and no Closer is `not-closed`; every popup control the 2026-11-29 evidence named lands where Fansly's click would or is a listed Inert control with an observed reason, and is never parked, except the profile pencil when its Fansly target stays unobserved, which is parked by name for the owner; every other Broken control within the stop rule is fixed in the generator (or, for a Built page, in its component) and the mirror regenerated from the real capture.

## Problem Statement
An operator working in Fansly Manager clicks controls that look exactly like Fansly's and nothing happens, with no hint whether that is on purpose. The worst case: opening the Edit profile popup by its URL (a bookmark, a shared link, a reload) and clicking its X closes it once; open it by URL again and the X does nothing, a third time the same (measured 2026-11-29 on the live local stack: "closed 0", "NOT closed 1", "NOT closed 2"; the pencil-then-X user flow closes 3/3). Inside popups the mock-stack sweep found more dead controls: the custom date range popup's Close on desktop, the Edit profile popup's pencil beside the display name at both widths, and in the thread notes popup on phone the fan name link, the blue action button and the clear icon. Beyond popups, the sweep reports hundreds of dead clicks per viewport; Phase 1 sorts them into Inert controls (dead on purpose) and Broken controls (dead by mistake), and the Broken ones are still dead.

## Solution
Every named bug is first reproduced by a failing check on the mock stack, so the fix rests on an observed root cause, not a guess. This Phase's first ticket builds the one committed Closer proof script, `closers.py` (decision D3), on the pre-fix tree, and records it red there: the X fails a Repeat load, and an all-States run saves the pre-fix Closer inventory. The red is sought on the dev server, then with held Relay replies, then on a production build of the app (`next build && next start`), before the X may be parked or sent to the live method. A baseline regeneration from the real capture is its own ticket, runnable from the start, and blocks only work that changes the generator. The X is then fixed where the root cause sits (the frame or the generated wire), and `closers.py --only profile/state-edit --repeat 3` proves it closes on three direct loads in a row at desktop and phone, with the picked Creator kept, while a plain all-States run proves every State still closes at least as many Closers as before and none fails to close. Each named popup control gets a destination check in `navigate.py` and becomes an Alive click when the mirror holds what Fansly's click shows (a State, a mirrored page, a Closer), by a generator change and a regeneration from the real capture; a control whose Fansly click would write, leave for an outside site or reach something the mirror does not hold goes on Phase 1's Inert list with its reason and the observation behind it. Every other `dead-broken` group in Phase 1's report is handled the same way, group by group, under a stop rule: every root cause shared by two or more groups is fixed, at most ten single-group causes are fixed in report order, and the rest are parked for the owner. Generated HTML is never hand-edited.

## User Stories
1. As an operator, I want the Edit profile popup's X to close the popup on the first, second and third direct load of its URL, so that a bookmarked or reloaded popup is never a trap.
2. As an operator, I want the pencil-then-X flow on the profile page to keep closing 3/3 at desktop and phone, so that the fix does not break the path that works today.
3. As an operator, I want every Closer of the X's State (the Edit profile popup) checked on three Repeat loads, since `--repeat` over `--only profile/state-edit` clicks each of that State's Closers, and every Closer on every other State checked on one direct load, so that the X fix is checked beside its siblings without a repeat run of every State.
4. As the implementer, I want `closers.py --only profile/state-edit --repeat 3` (one tab per viewport, direct load with `?creator=`, click at the reachability probe's point, wait for the parent URL with the Creator kept and the parent's frame loaded), built by this Phase's first ticket, as my red-then-green check, so that the bug is reproduced red before any fix and proven green after with the same tool Phase 3 re-runs.
5. As the implementer, I want the red sought on the mock stack in a fixed ladder: the dev server plain; then with the Relay replies the frame waits on held (`/users/me`, and the accounts list if needed) for a set delay; then the second reading of "load again" (a second direct load while the State is shown); then the same rungs on a production build (`next build && next start -p 3091`, nice 10), because the 2026-11-29 evidence did not record the app's server mode and dev compiles and caches differently; only if all of that stays green, the documented live-Fansly local method is the one place the red is observed, and the green is then observed by the same method; the X is never parked before the production-build rung has run, so that the root cause is observed and never asserted and red and green come from one harness.
6. As the implementer, I want the root cause written into the PR and the decision log in one line (which of: the frame's remount key, frame readiness on a cached load, a same-URL router push, the `target=_top` fallback, or another cause found), with the red command and its output line, so that the next person does not re-derive it.
7. As the implementer, I want the root cause pinned by a unit test at the module that owns it (the frame component, the frame-ready helper, the route helper or the generator), red before the fix and green after, with its red output recorded in the decision log, so that the bug cannot come back without a fast test failing.
8. As an operator, I want the custom date range popup's Close button to return to the overview page at desktop as it already does at phone, so that the popup can be dismissed at either width.
9. As the implementer, I want the Close's desktop death reproduced by clicking it alone on the mock stack and the cause observed (wire covered or zero-size at desktop, a desktop-only layout, or a harness artifact Phase 1 already removed), so that the fix lands in the right place or is correctly found to need none.
10. As an operator, I want the pencil beside the display name in the Edit profile popup to do what Fansly's does when the mirror holds the result, so that the popup's controls are not decorative.
11. As the owner, I want that pencil listed as an Inert control with its reason when Fansly's pencil reaches something the mirror does not hold (an in-place editor or a modal that was never captured), so that it stops counting as broken without faking behaviour.
12. As the owner, I want Fansly's pencil target observed without opening any `/settings/account` modal, and, if it cannot be observed that way, the pencil parked by name in `parked.json` with the cause "target unobserved; live check skipped (account-modal risk)" and named as an owner item, never put on the Inert list, so that the no-account-modal rule holds while classifying it and the Inert list holds only observed reasons.
13. As an operator on a phone, I want the thread notes popup's blue action button to close the popup back to the thread, as its wire already says (house decision e30adcac0: notes Create closes its popup), so that the popup's main action is not dead on phone.
14. As the owner, I want the creator name link outside the notes modal (`.creator-alias`, already wired to the profile page) left alone unless Phase 1's report names it `dead-broken`, so that Phase 2 fixes the control the plan named, not a neighbour.
15. As the owner, I want the fan name link in the notes popup's header (`href="#"`, beside the fan's display name) listed as an Inert control, reason not-mirrored (Fansly's click opens a fan's profile, a Not-mirrored page), so that no fan page is invented and the fan link never lands on the Creator's profile.
16. As the owner, I want the notes popup's clear icon (`fa-trash-undo`) classified by what Fansly's click is observed to do: deleting a saved note is `write`; clearing an unsaved draft with nothing the mirror holds to show is `not-mirrored`; showing something the mirror holds makes it Broken, so that the scrubbed, empty field is never taken as the evidence.
17. As the implementer, I want each named popup control reproduced by a failing focused check at its viewport before I change it, using the Click sweep's own reachability and alive rules, so that "fixed" means the same thing as in the sweep.
18. As the implementer, I want every `dead-broken` group in Phase 1's classified report, within the stop rule (Implementation Decisions), taken one at a time: reproduced, root-caused, then fixed (generator for a Mirror or State page, the component for a Built page) or moved to the Inert list with reason, so that the sweep ends with zero `dead-broken` outside the parked list, without a blanket allowlist.
19. As the owner, I want a Broken mirror control fixed in the generator's wiring tables or State wiring rules, never by editing generated HTML, so that the next regeneration keeps the fix.
20. As the owner, I want fixes that need no new markup attribute, and any attribute that is unavoidable added to the Leak guard's allowlist in the same change, so that `--check` stays green and the guard stays tight.
21. As the owner, I want Inert list entries in Phase 1's shape (page glob, signature, optional exact label, viewport set, kind `write`/`external`/`not-mirrored`, reason with the evidence in a few words), and a Phase 1 entry Phase 2 finds wrong deleted so its controls come back as `dead-broken`, so that a recapture that renames classes turns them loud again (ADR-0079).
22. As the owner, I want a control whose Fansly click is observed to need a State the capture lacks treated as not mirrored, so that no fix depends on a new live capture.
23. As the implementer, I want the mirror regenerated only from the real capture, through a scratch copy with missing sha256 digests backfilled (a stored digest that mismatches fails) and the manifest rebuilt, so that the generator's digest check passes without touching the original capture.
24. As the implementer, I want a regeneration with no generator change to reproduce the committed mirror byte-for-byte before I regenerate with my change, as its own piece of work runnable from the start, and that result recorded in the decision log, so that every diff in the regenerated tree is mine; a drift blocks only work that changes the generator, never an app-side fix.
25. As a reviewer, I want the regenerated tree's diff confined to the pages and assets the fix touches, plus the build constant if it moves, so that an unintended change is visible in the PR.
26. As the owner, I want no identity value, capture content or session file printed, logged or committed while regenerating or reproducing, and the capture read only by scripts that print counts or booleans, so that the capture's live data stays on the machine.
27. As the implementer, I want generator tests for each new wiring rule run locally with a `-t` filter, and the full generator file left to Phase 3's testbox run, so that local iteration stays in minutes, not 27.
28. As a reviewer, I want render.py, navigate.py and dark.py still green on the regenerated tree, so that the fix does not break the Closer reachability and navigation they already prove.
29. As the implementer, I want `navigate.py` to gain destination checks for the named controls (custom range Close at desktop lands on the overview, notes blue button at phone lands on the thread, pencil then X on the profile page closes 3/3 at desktop and phone), so that an Alive click that lands on the wrong page fails.
30. As Phase 3, I want this Phase's Acceptance block to be the whole proof, so that Phase 3 re-runs it unchanged on the merge head and only ships.
31. As the owner, I want no new code comment unless its why is non-obvious, and the comment budget check green, so that the repo rule holds.
32. As a developer, I want one committed Closer proof script, `scripts/fansly-mirror-check/closers.py`, with `--only`, `--repeat N`, `--hold-ms N`, `--shots`, `--plant-dead-closer` and `--out`, built on `mocks.py` (Relay, context, sign-in, frame lookup, the reach probe), `pages.mjs` and clickall.py's `VIEWPORTS`, recording the top URL and the frame URL separately, so that "reachable", "phone" and "closed" mean the same in every Fansly check and the #1348 proof is never lost again (D3).
33. As the owner, I want `closers.py`'s all-States run on the pre-fix tree saved as `.scratch/fansly-clickfix/closers-prefix/closers.json` in step 0, and, on the final tree, every (viewport, State) closing at least as many Closers as it did there, with zero `not-closed` rows, so that "48/48 still" is checked against a real inventory, a lost Closer still lowers its State's count, and a signature that moves with the harness work cannot read as a lost Closer.
34. As the owner, I want `--plant-dead-closer` (the served profile edit page with the X's href set to `#`) to make `closers.py` fail on a line naming the X, so that a green Closer proof means something.
35. As the owner, I want `--shots` screenshots of the profile edit popup opened from the pencil and closed by the X, at desktop and phone, each taken only after the route was checked, plus each run's request log checked for at least one request, no non-GET from the mirror and nothing aborted, so that the trigger, the end state and the side effects are shown.
36. As a developer, I want `closers.py` in the fansly-mirror-check README with its negative control, printing only State keys, generator-made `/fansly-manager/` paths and class signatures, and CONTEXT.md's "Repeat load" entry corrected to the plan's measured sequence (a direct load of the State URL, wherever the previous round left the tab), so that the next person finds the tool and the glossary matches the proof.
37. As the owner, I want every `dead-broken` group the stop rule parks written to `.scratch/fansly-clickfix/parked.json` as `{viewport, page, signature, label, cause}` and named in the PR body as an owner item, so that nothing parked is silently dropped.
38. As the implementer, I want each `closers.json` row to carry diagnostics read at click time: `default_prevented` (the click event's), `href_has_creator` (boolean: the Closer's href keeps `?creator=`), `frame_ready_state` (the frame document's `readyState` at the click), `top_before` and `top_after` (top URL paths before the click and after the wait), so that a red row already points at one of the Repeat-load hypotheses instead of needing a second instrumented run.

## Implementation Decisions
- **Owns.**
  - The Fansly mirror frame (`FanslyMirrorFrame`) and the frame-document helper (`fanslyMirrorDoc`: `onFanslyFrameReady`, `useFanslyDoc`), and the route helper (`withCreator`) only if the root cause is there.
  - The generator's wiring modules: State and Closer wiring and the override stylesheet (`scripts/fansly-mirror/wire.mjs`), menu, tab and selector wiring (`scripts/fansly-mirror/menus.mjs`), and the generator entry (`scripts/fansly-mirror.mjs`) only where a wiring rule needs its page context.
  - The Leak guard's attribute allowlist (`scripts/fansly-mirror/markup-policy.mjs`) only if a fix cannot avoid a new attribute.
  - The regenerated mirror tree (`app/public/fansly-mirror/`) and its pages table and build constant, written only by the generator.
  - A Built page component (`app/components/fansly-manager/Fansly{Scheduled,Lists,Notifications,Earnings}.tsx`) only for a Built-page row Phase 1's report names `dead-broken`, with a vitest at that component.
  - New destination cases in `scripts/fansly-mirror-check/navigate.py` for the named controls, and a held-reply knob for the accounts list in `mocks.py` (beside its existing per-account `/users/me` `delay`) only if the repro needs it; `closers.py --hold-ms` uses the `/users/me` delay either way.
  - Inert list entries (data only) added to, or wrong ones deleted from, Phase 1's list in the Click sweep; the list's shape, matching and report logic stay Phase 1's.
  - New cases in the generator test file and a unit test at whichever app module holds the X root cause.
  - The Closer proof script (`scripts/fansly-mirror-check/closers.py`), its README paragraph and its "Negative controls" line. First ticket of this Phase.
  - CONTEXT.md's "Repeat load" entry (story 36).
  - `.scratch/fansly-clickfix/parked.json` and `.scratch/fansly-clickfix/closers-prefix/` (local evidence, not committed).
- **Not owned.** The Click sweep's collection, probing, alive rule, report format and harness fixes (Phase 1). The final run on the merge head, the full suite on the Testbox, PR, merge, deploy-all and WATCH (Phase 3). The capture rig (`fansly/capture/`) is used, never changed. `scripts/of-mirror.mjs` and the OF mirror are untouched.
- **Interfaces.**
  - `closers.py [--viewports desktop,phone] [--only <state key>[,…]] [--repeat N] [--hold-ms N] [--shots] [--plant-dead-closer] [--out DIR]`, against the Mock stack on `PORT` (default 3091). Defaults: both viewports, every State page `routableFanslyPages()` lists, `--repeat 1`, `--out .scratch/fansly-mirror-check/closers`.
  - One browser context and tab per viewport, signed in through `mocks.sign_in`. **Closer discovery (one rule):** every `a.oi-state-backdrop`, plus every `a.oi-state-link` not labelled `Open` whose href path is the State's parent path or whose `aria-label` is `Close` or `Toggle`. A Closer found by label whose href path is not the parent (render.py's parent rule) is a `wrong target` failure and is not clicked. The union is needed because the scrub relabels some Closers `Lorem ipsum` (the notes X and blue button, `state-notes-edit.html`), which a label rule misses, and the plant sets the X's href to `#`, which a parent-href rule silently drops; the `Open` wires a State carries to its parent (two on `profile/state-edit`) are openers, not Closers.
  - For each Closer and each of N rounds, in the same tab: direct load of the State URL with `?creator=fa1` (wherever the previous round left the tab, the plan's measured sequence), probe with `mocks.reach`, click (desktop) or tap (phone) at the probe point, wait for the top URL to be the parent with `?creator=fa1` and the parent's frame to be loaded. Unreachable Closers are counted, not clicked. `--hold-ms N` delays the Relay's `/users/me` replies by N ms.
  - Closer signature: built by importing clickall.py's pure `signature()` (Phase 1 story 36), or `backdrop`; until Phase 1 lands, today's sweep rule in the same format (tag plus up to four sorted non-`oi-` classes), switched to the import when it lands. The profile edit X reads `i.blue-1-hover-only.fa-fw.fa-xmark.fal` on today's tree. Same-signature Closers on one State get `#2`, `#3` suffixes in document order.
  - Output lines: `FAIL: <vp> <state> <sig>: not closed (top <path>, frame <path>)`; `FAIL: <vp> <state> <sig>: wrong target <path>`; `FAIL: <vp> <state>: no reachable Closer`; `repeat <vp> <state> <sig>: <closed>/<N>` (only when N > 1); `closers <vp>: closed <C>/<R> reachable, unreachable <U>, States <S>`; `closers: closed <C>/<R> (desktop+phone)`; `requests: <n> logged, <a> aborted`.
  - Files in `--out`: `closers.json` (`[{viewport, state, sig, result, top, frame, default_prevented, href_has_creator, frame_ready_state, top_before, top_after}]`, result `closed | not-closed | unreachable | wrong-target`, `top`/`frame` and the diagnostics from the last round; `href_has_creator` is a boolean, never the href) and `requests.json` (the Relay log).
  - Exit 0 only when every reachable Closer closed on every round, no Closer has a wrong target, every State has a reachable Closer, at least one request was logged and the Relay recorded no failure.
  - `--shots`: for each `--only` State (default `profile/state-edit`), at each viewport, open the parent, click the user's opener (the pencil on Profile), check the top URL is the State and its frame loaded, screenshot, click the Closer whose signature contains `fa-xmark` (else the first `Close`), check the top URL is the parent with `?creator=` and its frame loaded, screenshot. A failed route check is a `FAIL:` line and no screenshot. Files `<vp>-<state key with / as __>-1-open.png` and `…-2-closed.png` in `--out`.
  - `--plant-dead-closer`: the Relay's `extra` hook (render.py's `plant` precedent) serves `profile/state-edit.html` with the X's href replaced by `#`, keeping its class and label; the run must exit 1 with a `wrong target` line for the `fa-xmark` signature.
  - The README gains a closers.py paragraph and a line under "Negative controls".
  - `navigate.py` keeps its CLI and output style; each new case prints one line `<label> -> <top path> | frame <frame path>` and calls its existing `fail` on a wrong landing.
  - The frame, frame-ready helper and route helper keep their exported names and signatures; the fix changes behaviour only.
  - The generator CLI is unchanged. New wiring is table rows or rule terms in the existing modules (a `SELECTORS`-style row for a control that opens a mirrored page, a State wiring term for a Closer the rules miss, an override rule for a hit-box problem).
- **Schema.** None.
- **Contracts.**
  - Consumed from Phase 1: the Click sweep's `--strict` exit, its `report.json` (`rows`, `failures`, `summary`) with results `alive | dead-broken | inert-by-design | skipped-risky | unreachable | gone | error | no-frame`, and its Inert entry shape (page glob, signature, optional exact label, viewports, kind, reason).
  - State wires keep their form: an `a` with class `oi-state-link` or `oi-state-backdrop`, a `/fansly-manager/` href, `target="_top"` and an `aria-label`; Closers are found by closers.py's one discovery rule (Interfaces).
  - The capture contract is the existing Capture manifest; the scratch copy's manifest is rebuilt by the capture rig's own `manifest` command, never hand-written.
- **Order of work.** Pull `origin/main` first (the plan: #1359 touched the capture docs and `server.py`). Then: (0) the `closers.py` ticket, on the pre-fix tree: all-States run saved to `.scratch/fansly-clickfix/closers-prefix/`; `--only profile/state-edit --repeat 3` red, plain then with `--hold-ms 2000` if plain stays green; `--plant-dead-closer` red; each red command and its output line in the decision log; (1) baseline regeneration from the scratch capture, byte-identical to the committed tree, recorded: its own ticket, runnable beside step 0 from the start, and required only before work that changes the generator (an app-side X fix does not wait on it); (2) `closers.py --only profile/state-edit --repeat 3` red, climbing story 5's ladder (dev plain, dev held, second reading, then production build with the same rungs) before the live fallback or parking; root cause; unit test red; fix; green 3/3 per viewport on the server mode that went red; (3) each named popup control: focused repro red and its `navigate.py` case red, then fix or Inert entry; (4) Phase 1's remaining `dead-broken` groups, one at a time, under the stop rule; (5) regenerate once from the real capture with all generator changes; (6) Acceptance.
- **Repeat-load hypotheses** (to be confirmed or killed by the red check, none assumed): the frame's remount key includes the picked Creator, so a click landing before the picker settles goes to a frame that is replaced; the frame-ready helper treats the initial `about:blank` as ready and a fast cached load is missed; the click handler's `router.push` targets a URL the router already holds and does nothing; the handler's `preventDefault` suppresses the `target=_top` fallback while the push is lost; Next's client cache serves a stale segment. The red repro tries both readings of "load again": direct load then X, three times; and a second direct load of the same URL while the State is still shown, then X (CONTEXT "Repeat load"). If closers.py stays green on the first, the second runs from a throwaway script in `.scratch/fansly-clickfix/`. Both readings run on the dev server and then on a production build (`next build && next start -p 3091`), since the 2026-11-29 evidence's server mode was not recorded (guess: dev). If the mock stack cannot reproduce the bug on either server mode, even with held replies, the documented live-Fansly local method (read-only, non-GETs blocked except login, `CHATTERLY_TEST_MODE=1`, temp DB, password read only from the T3 secret file) is the one fallback for observing it; the green is then observed by the same method, its worktree, session file and temp DB are deleted after, and the fix still needs a red-then-green unit test.
- **Stop rule.** Group Phase 1's remaining `dead-broken` groups (viewport, signature, label) by root cause after reproducing each. Fix every cause shared by two or more groups. Fix at most ten single-group causes, in the report's order. Park the rest: write each parked group to `parked.json` with its one-line cause, and name them in the PR as owner items. The X, the named popup controls and any Closer in the pre-fix inventory are never parked, with one exception: the profile pencil whose Fansly target stays unobserved (Verdict rule) is parked by name.
  ASSUMPTION: the stop rule's bound is ten single-group causes, with every shared cause fixed (rung 5 plus coordinator guidance: the plan's "any other dead-broken group" is unbounded, and a shared generator cause fixes many groups for one change); overturned if the owner wants every group fixed, in which case the bound goes and `parked.json` must be empty.
- **Fix placement.** A Closer the generated page already wires but the sweep finds dead (custom range Close, notes popup button) is a hit-testing or frame problem: fix it in the override stylesheet or the frame, not by adding wires. A control with no wire whose Fansly target the mirror holds gets a generator wiring row. A Built page control is fixed in its component. Everything else is an Inert entry.
- **Classifying a named control's Fansly target.** In order: the generated (scrubbed) pages of the State and its parent; scripts over the scratch capture that print only booleans or counts (does a captured State or page hold the result); the capture recipes; then the optional live re-check that records only the URL and the overlay's class after one click and touches nothing further. No agent opens, lists or prints raw capture documents (recipe step 15; the plan's "never cat fansly/capture/out"). The live re-check is never run on the profile pencil if the capture or recipes suggest it opens an account-settings modal.
- **Regeneration.** Copy `~/Downloads/fansly-live-capture` with `cp -R` into `.scratch/fansly-clickfix/capture` (git-ignored); a short script writes each page meta's `sha256` (`file` and `png` digests of its own html and png) only where it is missing, fails on a stored digest that does not match, and prints only counts; `fansly/capture/gate.py manifest --root <copy>` must print `complete=true audit.passed=true`; then `node scripts/fansly-mirror.mjs --capture <copy>` and `--check`. A capture that will not rebuild complete under the pulled plan stops the work and is reported; no plan edits.
  ASSUMPTION: the scratch-copy path and the backfill-then-`gate.py manifest` procedure follow how #1337 regenerated (memory note, rung 3); overturned if the owner wants the original capture's manifest updated in place.
  ASSUMPTION: a baseline regeneration that differs from the committed tree blocks only the generator-changing work (named-control wiring, remaining groups fixed in the generator, the final regeneration) until the drift is explained in the decision log; the X's app-side fix, Inert entries and Built-page fixes go on (rung 4: a known baseline is cheaper than untangling mixed diffs, and only generator diffs can mix with it); overturned if the drift is a known, intended main change.
- **Verdict rule for the named popup controls.** The plan lists them under "fix"; the plan's goal admits two end states, "works like Fansly" or "deliberately inert (write/external/not-mirrored)".
  ASSUMPTION: "fixed" for a named control means it ends as an Alive click landing where Fansly's would when the mirror holds what Fansly's click shows, else as an Inert entry whose reason cites the observation (rung 2 reading of the plan's goal line); overturned if the owner wants every named control alive, which would need a re-capture.
  ASSUMPTION: a control whose Fansly click is observed to open a State the capture lacks (an uncaptured in-place editor, a skipped optional State) is "not mirrored", the plan goal's word covering States as well as pages (rung 2 reading of "not-mirrored"); overturned if the owner wants such States captured.
  ASSUMPTION: the profile pencil whose Fansly target cannot be observed from the generated pages, count-only capture scripts, recipes or a safe live click stays `dead-broken` and is parked by name in `parked.json` with the cause "target unobserved; live check skipped (account-modal risk)", named as an owner item in the PR; it never goes on the Inert list, which holds only observed reasons, and ADR-0079 gains no "target unobserved" reason (rung 4: a parked row is one deleted line and stays loud in the sweep; floor 3 is met by parking, not by an unobserved Inert reason); overturned by an observation of its target, which makes it Alive or a reasoned Inert entry.
- **Repro tooling.**
  ASSUMPTION: one committed `closers.py`, built here as the first ticket, is both the X's red-then-green check and the Closer proof Phase 3 re-runs, and no `repeat_load.py` exists (D3, coordinator decision, rung 5: one checker, one `mocks.py` consumer); overturned if the owner wants the repeat check as its own script.
  ASSUMPTION: named-control destination checks go into `navigate.py` as new cases (rung 3: it already holds the mirror's landing checks and close checks); overturned if another Phase claims `navigate.py`.
  ASSUMPTION: focused repros of single controls run the sweep scoped with Phase 1's `--pages <glob>` (rung 5: no second committed checker); overturned if `--pages` cannot isolate a control, then a throwaway script in `.scratch/fansly-clickfix/` built on `mocks.reach`.

## Testing Decisions
- **Seams.**
  - The served mirror on the mock stack (Next dev on :3091, mock Relay): `closers.py` (its CLI, exit code, output lines and `closers.json`), the new `navigate.py` cases and the `--strict --strict-states` Click sweep, all driving real clicks (desktop) and taps (phone) in Chromium and asserting only top URLs (with `?creator=`), frame documents and the sweep's outcomes.
  - The X root cause's owning module, through its public interface: the frame component rendered with a fake iframe and a mocked router (assert a Closer click on a second load pushes the parent URL once), or the frame-ready helper with a fake iframe whose document changes (assert the handler binds to the document that is shown), or the route helper's pure function. Which one is decided by the red check.
  - The generator CLI on the synthetic fixture capture (`app/lib/__fixtures__/fansly-mirror/capture`), through generated page text: each new wiring rule gets a case in the State-markup describe block (a page holding the control's markup gains the expected `oi-state-link`, and a near-miss does not), and `--check` stays green.
  - A Built page fix: vitest at its component, asserting what the user sees after the click.
  - `closers.py`'s pure rules, in a pytest table beside it (`test_closers.py`, as Phase 1's `test_clickall.py`): Closer discovery as (signature, wrong-target) pairs, the round result, the output-line formats, the exit rule, the `closers.json` fields and the plant's rewrite (the X's href to `#`, class and label kept); never wire indexes, private keys or exact generated HTML.
  ASSUMPTION: added in execution after ticket 04's reviews, plant rewrite in round 2 (coordinator, rung 3: Phase 1 tests the sweep's pure rules the same way); overturned if the owner wants closers.py proved only through the served mirror.
- **What a good test asserts.** Where the click lands (top URL, frame document, generated href), never internal state, call counts on helpers, or class names the fix introduced.
- **Pre-fix red.** Acceptance runs on the final tree and cannot show red; stories 4, 5, 7 and 17 are proven by the red command and its output line in the decision log, recorded in step 0 (the X) and before each fix (the rest). There is no later swap back to the pre-fix tree: the step-0 inventory is what Acceptance compares against, and the plant proves the proof can fail on the final tree.
- **Local vs testbox.** Generator tests locally only with `-t` filters on the new and touched cases; app tests with `vitest related --run` on the changed files; the full suites belong to Phase 3 on the testbox.
- **Prior art.** `fanslyMirrorGenerator.test.ts` ("fansly-mirror States on Fansly's own modal and dropdown markup": closer `it.each` table, sibling wiring, menu wiring); `fanslyMirrorDoc.test.ts` (fresh-document identity runs); `OfManagerChrome.test.tsx` (fake iframe `contentDocument`); the mirror checks `navigate.py` (held `/users/me` replies, A to B creator switch, close checks), `render.py` (wire reachability, parent rule, `--plant-*` switches and the Relay `extra` hook) and `dark.py` (`--force-light-paint`), and `clickall.py` (probe and snapshot rules, `VIEWPORTS`, `report.json`); `mocks.py`'s `Relay` request log.

## Acceptance
```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
MAIN=${MAIN:-repo}
PY=$MAIN/venv/bin/python
C=scripts/fansly-mirror-check
X=.scratch/fansly-clickfix/capture
OUT=.scratch/fansly-clickfix; CL=.scratch/fansly-mirror-check/closers
PRE=$OUT/closers-prefix/closers.json; PARKED=$OUT/parked.json
mkdir -p "$OUT"
[ -e app/node_modules ] || cp -c -R $MAIN/app/node_modules app/node_modules
test -s "$PRE"
[ -e "$PARKED" ] || echo '[]' > "$PARKED"

# guard and pages table on the committed (regenerated) tree
node scripts/fansly-mirror.mjs --check | tee "$OUT/check.txt"
grep -q 'pages match the table; no leak found' "$OUT/check.txt"

# regeneration from the real capture reproduces the committed tree (final-tree reproducibility; the pre-change baseline is story 24's logged run)
[ -d $X ] || cp -R ~/Downloads/fansly-live-capture $X
$PY -I - "$X" <<'PY'
import hashlib, json, pathlib, sys
root = pathlib.Path(sys.argv[1]); n = bad = 0
for meta in (root / "pages").rglob("*.meta.json"):
    base = str(meta)[: -len(".meta.json")]
    m = json.loads(meta.read_text())
    d = {k: hashlib.sha256(pathlib.Path(base + ext).read_bytes()).hexdigest() for k, ext in (("file", ".html"), ("png", ".png"))}
    if "sha256" in m:
        bad += m["sha256"] != d; continue
    m["sha256"] = d; meta.write_text(json.dumps(m)); n += 1
print(f"backfilled {n} metas, mismatched {bad}")
sys.exit(1 if bad else 0)
PY
nice -n 10 $PY fansly/capture/gate.py manifest --root $X | grep -q 'complete=true audit.passed=true'
STAGE=$(mktemp -d)
nice -n 10 node scripts/fansly-mirror.mjs --capture $X --out $STAGE/fansly-mirror --lib $STAGE/lib
diff -r $STAGE/fansly-mirror app/public/fansly-mirror
cmp $STAGE/lib/fansly-mirror-pages.ts app/lib/fansly-mirror-pages.ts
cmp $STAGE/lib/fansly-mirror-build.ts app/lib/fansly-mirror-build.ts
rm -rf "$STAGE"

# fast tests: Phase 1's sweep tables, new generator cases (filtered), the app modules touched
nice -n 10 $PY scripts/run_tests_parallel.py --pytest $C -j 8
(cd app && nice -n 10 pnpm exec vitest run lib/fanslyMirrorGenerator.test.ts -t "States on Fansly's own modal and dropdown markup")
(cd app && nice -n 10 pnpm exec vitest related --run components/fansly-manager/FanslyMirrorFrame.tsx lib/fanslyMirrorDoc.ts lib/fansly-mirror-route.ts)
# plus any Built page component this Phase changed: vitest related --run components/fansly-manager/<that file>
$PY scripts/comment_budget.py --check

# mock stack on a port nobody else holds; only our own server is killed
! curl -sf -o /dev/null http://localhost:3091/ || { echo "port 3091 already served"; exit 1; }
export PORT=3091
(cd app && exec nice -n 10 pnpm exec next dev --webpack -p 3091 >/dev/null 2>&1) & NEXT_PID=$!
trap 'pkill -P $NEXT_PID 2>/dev/null; kill $NEXT_PID 2>/dev/null || true' EXIT
for _ in $(seq 1 90); do kill -0 $NEXT_PID && curl -sf -o /dev/null http://localhost:3091/fansly-manager && break; sleep 2; done
kill -0 $NEXT_PID

# the X (and its State's other Closers) on three Repeat loads per viewport
nice -n 10 $PY $C/closers.py --only profile/state-edit --repeat 3 --out $CL/repeat | tee "$OUT/closers-repeat.txt"
grep -Eq '^repeat desktop profile/state-edit [^ ]*fa-xmark[^ ]*: 3/3$' "$OUT/closers-repeat.txt"
grep -Eq '^repeat phone profile/state-edit [^ ]*fa-xmark[^ ]*: 3/3$' "$OUT/closers-repeat.txt"
# only if the root cause needed held replies: closers.py --only profile/state-edit --repeat 3 --hold-ms 2000 --out $CL/repeat-held, same greps
# only if the red needed the production-build rung: stop the dev server, run `next build` then `next start -p 3091` (nice 10, own PID) and repeat the greps above against it

# every Closer on every State once; none that closed on the pre-fix tree is lost
nice -n 10 $PY $C/closers.py --out $CL/head | tee "$OUT/closers-head.txt"
grep -Eq '^closers: closed [0-9]+/[0-9]+ \(desktop\+phone\)$' "$OUT/closers-head.txt"
$PY -I - "$PRE" "$CL/head/closers.json" <<'PY'
import collections, json, sys
pre_rows = json.load(open(sys.argv[1])); head_rows = json.load(open(sys.argv[2]))
count = lambda rows: collections.Counter((r["viewport"], r["state"]) for r in rows if r["result"] == "closed")
pre, head = count(pre_rows), count(head_rows)
below = sorted(k for k in pre if head[k] < pre[k])
notc = [(r["viewport"], r["state"], r["sig"]) for r in head_rows if r["result"] == "not-closed"]
print(f"closers: pre-fix closed {sum(pre.values())}, head closed {sum(head.values())} (#1348 reference: 48), States below pre-fix {len(below)}, not-closed {len(notc)}", below[:20], notc[:20])
assert pre and not below and not notc
assert all(isinstance(r.get("href_has_creator"), bool) and "frame_ready_state" in r and "top_before" in r for r in head_rows if r["result"] != "unreachable")
PY

# the proof can fail: a planted wrong-target X must fail on a line naming the X
if nice -n 10 $PY $C/closers.py --viewports desktop --only profile/state-edit --plant-dead-closer --out $CL/plant > "$OUT/closers-plant.txt" 2>&1; then echo "planted dead Closer passed"; exit 1; fi
grep -Eq '^FAIL: desktop profile/state-edit [^ ]*fa-xmark[^ ]*: wrong target' "$OUT/closers-plant.txt"

# screenshots (trigger + settled end state) and the side-effect check
nice -n 10 $PY $C/closers.py --only profile/state-edit --shots --out $CL/shots | tee "$OUT/closers-shots.txt"
for v in desktop phone; do for s in 1-open 2-closed; do test -s $CL/shots/$v-profile__state-edit-$s.png; done; done
$PY -I - $CL/repeat $CL/head $CL/shots <<'PY'
import json, sys
for d in sys.argv[1:]:
    log = json.load(open(f"{d}/requests.json"))
    assert log, d
    assert not [e for e in log if e.get("aborted")], d
    assert not [e for e in log if e["method"] != "GET" and "/fansly-mirror/" in e["url"]], d
print("requests: logged, no aborts, no mirror writes")
PY

# named-control landings, pencil-then-X 3/3, no navigation or dark-boot regressions (one rerun each: they flake under host load)
nice -n 10 $PY $C/navigate.py || nice -n 10 $PY $C/navigate.py
nice -n 10 $PY $C/render.py --capture $X --plan fansly/capture/mirror_plan.json
nice -n 10 $PY $C/dark.py || nice -n 10 $PY $C/dark.py

# Click sweep under Phase 1's gate; the only dead-broken left are the parked groups, and never a named control
set +e
nice -n 10 $PY $C/clickall.py --capture $X --jobs 4 --viewports desktop,phone --strict --strict-states | tee "$OUT/clickall.log"
RC=${PIPESTATUS[0]}
set -e
$PY -I - "$RC" "$PARKED" <<'PY'
import glob, json, re, sys
rc = int(sys.argv[1]); parked = json.load(open(sys.argv[2]))
r = json.load(open(".scratch/fansly-mirror-check/clickall/report.json"))
rows, s = r["rows"], r["summary"]
assert not r["failures"], r["failures"]
assert s["unused_inert"] == [], s["unused_inert"]
for vp in ("desktop", "phone"):
    v = s["viewports"][vp]
    assert v.get("alive", 0) > 0, (vp, v)
    assert v.get("error", 0) == 0 and v.get("no-frame", 0) == 0 and v.get("gone", 0) == 0, (vp, v)
g = lambda x: (x["viewport"], x["signature"], x["label"])
dead = {g(x) for x in rows if x["result"] == "dead-broken"}
want = {(p["viewport"], p["signature"], p["label"]) for p in parked}
assert all(p.get("cause", "").strip() for p in parked), "parked group without a cause"
assert dead == want, ("dead-broken not parked", sorted(dead - want)[:20], "parked but not dead", sorted(want - dead)[:20])
assert (rc == 0) == (not parked), (rc, len(parked))
root = "app/public/fansly-mirror/pages/"
modal = re.compile(r'class="[^"]*\b(?:back-drop|cdk-overlay-backdrop|modal-header|modal-body|modal-footer|modal-content)\b|role="dialog"')
modal_states = {f[len(root):-5] for f in glob.glob(root + "**/state-*.html", recursive=True) if modal.search(open(f).read())}
for vp in ("desktop", "phone"):
    missing = modal_states - {x["page"] for x in rows if x["viewport"] == vp and x.get("modal")}
    assert not missing, (vp, sorted(missing))
assert all(x.get("reason", "").strip() for x in rows if x["result"] == "inert-by-design")
def has(sig, want, exact):
    tag, *cls = sig.split(" [")[0].split(".")
    wtag, *wcls = want.split(".")
    return tag == wtag and (set(wcls) == set(cls) if exact else set(wcls) <= set(cls))
named = [("desktop", "statistics/overview/state-custom-range", "button.btn.modal-close", False, {"alive"}, False),
         ("desktop", "profile/state-edit", "i.fa-pencil.margin-left-1", False, {"alive", "inert-by-design"}, True),
         ("phone", "profile/state-edit", "i.fa-pencil.margin-left-1", False, {"alive", "inert-by-design"}, True),
         ("phone", "messages/thread/state-notes-edit", "a.username-wrapper", True, {"alive", "inert-by-design"}, False),
         ("phone", "messages/thread/state-notes-edit", "div.btn.large.solid-blue", False, {"alive"}, False),
         ("phone", "messages/thread/state-notes-edit", "div.icon-right.pointer", False, {"alive", "inert-by-design"}, False)]
for vp, page, want_sig, exact, ok, may_park in named:
    hit = [x for x in rows if x["viewport"] == vp and x["page"] == page and has(x["signature"], want_sig, exact)]
    mine = [p for p in parked if p["viewport"] == vp and p["page"] == page and has(p["signature"], want_sig, exact)]
    assert not mine or (may_park and all(p["cause"].startswith("target unobserved") for p in mine)), ("named control parked", vp, page, want_sig)
    allowed = ok | ({"dead-broken"} if mine else set())
    assert hit and all(x["result"] in allowed for x in hit), (vp, page, want_sig, [x["result"] for x in hit])
print(f"sweep: rc {rc}, parked groups {len(parked)}; named controls accounted for")
PY
echo "phase 2 acceptance: ok"
# manual: none; every step above runs unattended. The coordinator commits.
```

## Depends on
- **Phase 1 — Harness truth.** Provides a Click sweep whose phone "covered" and frame-reload errors are gone, `--strict`, `--pages`, the Inert list with reasons in the check script, and the classified report. Phase 2's work list beyond the named bugs is that report's `dead-broken` rows, and its done-condition is `--strict --strict-states` passing outside the parked list. Step 0 (`closers.py` on the pre-fix tree, which needs only today's `mocks.py`, `pages.mjs`, clickall.py's `VIEWPORTS` and the State wire contract) and the named-control repros can start before Phase 1 lands; the remaining-groups step and Acceptance cannot. If Phase 1 moves `VIEWPORTS`, closers.py imports it from its new home.

## Out of Scope
- A new Mirror capture or any capture-rig change: the plan allows re-capture only "if ever needed", and every fix here either uses what the capture holds or lists the control as not mirrored.
- Answering Inert controls in the page (a Read-only note or a `data-oi-inert` marker): rejected by ADR-0079 and the plan ("not markup hacks").
- Click sweep logic, harness fixes, report format: Phase 1.
- Full suite on the testbox, PR, merge, deploy-all, live static checks, WATCH line: Phase 3.
- A pre-fix tree swap after the fix (tar out, restore): cut by the six-hats review; the step-0 inventory and red runs replace it.
- A Repeat load run over every State: cut by the six-hats review; Repeat load breadth is the X's State, other Closers get one direct load.
- A second repeat-load script (`repeat_load.py`): D3, one `closers.py`.
- Fixing parked groups: past the stop rule they go to the owner, listed in the PR.
- Making Inert controls work (writes, outside links, fan profiles, uncaptured States): the goal accepts them as deliberately inert.
- Built pages' own controls beyond rows Phase 1 classifies `dead-broken`: the sweep marks risky ones `skipped-risky`; a Built page `dead-broken` row is in scope through story 18 and the Built-page Owns line, nothing beyond it.
- Live-Fansly re-checks beyond the single read-only observation fallback: the plan makes the mock stack the build loop and the live run optional.
- The OF mirror: ADR-0066 keeps it untouched.

## Further Notes
- ASSUMPTION: "closed" means the top URL is the parent path with `?creator=` kept and the parent's frame is loaded, this Phase's closers.py rule (rung 3: render.py's parent rule; the 2026-11-29 "NOT closed" did not record which side stayed, and closers.py records both paths); overturned if the step-0 red shows the bug only in one of the two, then the rule still requires both and the decision log names which side failed.
- ASSUMPTION: the Closer discovery rule is the union of the parent-href and `Close`/`Toggle` label rules, minus `Open` wires (rung 1: measured wire labels, `profile/state-edit` has 2 `Open`, 1 `Toggle`, 3 `Close` and a backdrop, and `messages/thread/state-notes-edit` relabels its X and blue button `Lorem ipsum`; rung 5 for the union); overturned if a State carries a parent-href wire that is not a dismissal, then it is excluded by signature in closers.py.
- ASSUMPTION: the step-0 pre-fix inventory in `.scratch/fansly-clickfix/closers-prefix/closers.json` survives until Phase 3 runs on this machine (rung 4: `.scratch` is local and git-ignored; nothing deletes it); overturned if it is lost, then Phase 3 stops and the coordinator re-creates it from the merge-base in a separate scratch worktree, never by swapping files in this one.
- ASSUMPTION: the Click sweep's `report.json` keeps `rows` with `viewport`, `page`, `signature`, `result` (rung 3: today's `report.json` and Phase 1's contract); overturned by Phase 1's final format, in which case the named-control parse follows it.
- ASSUMPTION: the regeneration's no-arg plan default (`fansly/capture/mirror_plan.json`) is correct for the real capture, as the generator and README say for the real tree (rung 1 by `scripts/fansly-mirror.mjs:45`; flagged because the pull of #1359 may move the plan); overturned if the pulled plan no longer rebuilds the capture complete, which stops the work per Regeneration above.
- ASSUMPTION: the evidence's "fixture clickall" means the real generated tree on the mock stack, not the derived fixture, because its selectors (`button.btn.modal-close`, `i.fa-pencil.margin-left-1`, `div.icon-right.pointer`) match the committed pages `statistics/overview/state-custom-range` and `profile/state-edit` and `messages/thread/state-notes-edit` (rung 1, grep of the generated pages); overturned if Phase 1 finds those rows came from the derived fixture.
- Observed in the committed pages, informing (not deciding) the repros: the custom range Close already carries a `Close` State wire to its parent; the notes popup's blue button carries a Closer wire labelled `Lorem ipsum` (e30adcac0); the notes modal header's fan link is `href="#"`, which the frame swallows (`FanslyMirrorFrame.tsx:23`), while the `.creator-alias` creator link outside the modal carries a `/fansly-manager/profile` href; the Edit profile pencil beside the display name (a row with no input) and the notes clear icon (`fa-trash-undo`) carry no wire.

## Review
codex · 2026-11-29. Blind call ran in the shared workspace without the specs; the draft call also read `docs/spec/fansly-clickfix/` phase 1 and 3 from the main worktree by absolute path (read-only sandbox), which helped cross-spec checks and did not affect blindness of the first call.

Blind call:
- B1 Reproduce in the browser first; the X, custom range Close and notes Create already point to their parents, so a dead report cannot tell a missed hit from a failed navigation — **accept**, already the spec's order of work and Fix placement; no rewrite needed.
- B2 Pencil and clear icon: establish what each does before choosing; native markup or a scoped frame handler could reproduce local edit mode — **partial**: observation-first adopted (story 16, Verdict rule); a frame handler is rejected (ADR-0079 rejects a Fansly hook layer) and the pencil row has no input for native markup to act on (`profile/state-edit.html:6945`, codex's own measurement).
- B3 Fan link is `#` because the generator could not map it; mapping it to the Creator's profile would land on the wrong person — **accept**, story 15 now says so explicitly.
- B4 Submit-like Closers (notes Create) vs ADR-0079's write rule is undecided — **reject**: house decision e30adcac0 ("notes Create + promotion Save close their popup") already made it; story 13 now cites it.
- B5 Zero `dead-broken` needs a coverage denominator and named assertions; `unreachable`/`gone`/`error`/`no-frame` rows pass silently — **accept**: Acceptance now uses `--strict`, checks both viewports ran and asserts each named control's result.
- B6 Derived fixture cannot exercise the real profile route — **partial**: browser checks already run on the real tree; the fixture is used only for generator markup cases, where a page holding the control's markup suffices.
- B7 Test at the real Next route; add the same-URL-while-shown sequence, Creator preserved, request log — **accept**: both Repeat-load readings in the hypotheses step; closers.py keeps `?creator=` and logs requests; screenshots stay Phase 3.
- B8 Falsifiers: a green untouched baseline on mock falsifies the bug for that build; render.py and watch.py can be green with a silent dead click — **accept**, covered by story 5's held-reply/live fallback and by `--strict` plus navigate.py landing cases rather than render.py.

Draft call:
- D1 The sweep predicate passed on `[]`, `['dead']` and error rows (measured by codex) — **accept**: replaced by `--strict` plus viewport and named-control assertions.
- D2 Stories 2, 8, 13, 14, 17 had no landing check; alive means any change — **accept**: new `navigate.py` cases (story 29) assert landings and pencil-then-X 3/3; story 14 reworded (D6); story 17 is proven by logged red (Testing: Pre-fix red).
- D3 Header-label Closer selector misses Closers (notes X is labelled `Lorem ipsum`, `state-notes-edit.html:8317`); paths only, Creator not checked; Acceptance covers only the profile State — **accept**: Closers found by parent-path rule, `?creator=` required, `closers.py --repeat 3` over every State added.
- D4 Acceptance runs only on the final tree, so pre-fix red is unproven; live fallback conflicts with mandatory mock red — **accept**: red recorded in the decision log, Phase 3's discrimination run re-proves; story 5 reordered as mock, then held replies, then live; held-reply run made conditional.
- D5 Inert defaults: the empty notes field is a scrub artifact (`scripts/fansly-mirror/scrub.mjs:230-236`), not evidence; the unobserved pencil needs evidence — **partial**: clear icon now decided by observation only (story 16, assumption removed); the pencil's unobserved fallback is kept but labelled "target unobserved" and named as an owner item, since floor 3 forbids leaving it open.
- D6 Story 14 targeted the `.creator-alias` link outside the modal, not the plan's fan link (verified `state-notes-edit.html:8317`) — **accept**: story 14 now leaves it alone unless Phase 1 names it.
- D7 Built-page `dead-broken` rows become obligations with no owner for React fixes — **accept**: Built page components added to Owns for such rows only, fixed in the component with a vitest; the plan's "any other dead-broken group" keeps them in scope.
- D8 `pkill -f` can kill another session's server; readiness accepts any responder — **accept**: port-free precheck, own PID tracked and killed, `kill -0` gates readiness.
- D9 Wrong Phase 1 Inert shape; append-only contradicts Phase 1 story 20 — **accept**: story 21 and Contracts use Phase 1's shape and allow deleting a wrong entry.
- D10 Story 29's handoff of `repeat_load.py` was false; Phase 3 owns `closers.py` and offers it early — **accept**: `repeat_load.py` dropped; closers.py is the red/green check and a Depends on; this also resolves the coordinator's noted overlap.
- D11 Raw capture inspection contradicts recipe step 15 (`docs/platform-mirror-recipe.md:32`); the backfill overwrote stored digests and the final diff does not prove the pre-change baseline — **accept**: classification uses generated pages and count-only scripts; backfill fills only missing digests and fails on mismatch; Acceptance's regeneration relabelled as final-tree reproducibility, baseline logged per story 24.

### Six hats

Six-hats review of the phase set, 2026-11-29, reconciled here for the bullets that touch this spec. Story and line numbers in the six-hats report refer to the pre-reconcile draft.

- **accept** — White: Phase 3 still named `repeat_load.py` and gave closers.py no repeat mode, against D3. This Phase now owns and builds the one `closers.py` with `--repeat`, `--hold-ms`, `--only`, `--shots` and `--plant-dead-closer` (story 32, Owns, Interfaces); Phase 3 only re-runs it.
- **accept** — White: the "Repeat load" glossary fix had no owner. This Phase owns it (story 36, Owns), because its closers.py round semantics are what the entry must describe.
- **accept** — White: no cap on "any other dead-broken group". Stop rule added (Implementation Decisions, stories 18 and 37): every shared cause fixed, at most ten single-group causes, the rest parked in `parked.json` and named in the PR; Acceptance requires the remaining `dead-broken` set to equal the parked set and never to hold a named control, so parking cannot hide a broken named control or an unlisted group.
- **partial** — Black: Closer discovery contradicted Phase 3 (parent href here, label there). One rule now, but not parent href alone: the union of parent href and the `Close`/`Toggle` labels, minus `Open` (Interfaces, Further Notes ASSUMPTION). Measured on the committed tree: `profile/state-edit` carries 2 `Open`, 1 `Toggle`, 3 `Close` and a backdrop; `state-notes-edit` relabels its X and blue button `Lorem ipsum`, which a label rule misses. A parent-href-only rule drops the planted `#` X silently, so the plant would pass on a broken proof; the label half keeps it a `wrong target` failure.
- **accept** — Black: Repeat load breadth contradicted Phase 3 (every State here, the X there). Breadth is now the X's State: `--repeat 3 --only profile/state-edit` clicks each of its Closers three times; every other Closer gets one direct load in the all-States run (story 3, Acceptance).
- **accept** — Black: the named-control assert compared signatures exactly and would fail on a correct tree. Acceptance now uses Phase 1's `has()` subset match (exact only for `a.username-wrapper`).
- **accept** — Green: limit Repeat load breadth to the X. Done, as above.
- **accept** — Green: move closers.py into this Phase as its first ticket. Done: step 0 of Order of work, on the pre-fix tree, so its red (the X on Repeat load, and the plant) and the pre-fix Closer inventory are recorded before any fix; the backward dependency on Phase 3 is gone from Depends on and Contracts.
- **accept** — Yellow: a committed closers.py replaces the lost #1348 proof, and red-before-fix makes the root cause measured. Kept and made concrete (stories 4, 5, 32, 33).
- **accept** — Blue: one Closer rule, one breadth, fix the signature match. Done; the rule is the union above, for the measured reason given.
- **accept** — Blue: give this Phase the stop rule and its glossary line. Done.
- Not from the six-hats report, recorded for the plan review: dark.py joins the regression checks (story 28, Acceptance) because Phase 3's run-and-ship checklist re-runs this block and the owner's rule is "Run every check you safely can" (rung 2); the Acceptance block now ends with `phase 2 acceptance: ok`, which Phase 3 greps.

### Fable gate F1

Fable plan gate, 2026-11-29: continue with edits. Coordinator decisions (decisions.md, F1 block) applied above in their own sections; lines below are the items that touch this spec.

- **F1a adopted** — the baseline regeneration (story 24, Order of work step 1) is its own ticket, runnable from the start; the named-control work blocks on it and on Phase 1's classification, not on the X fix.
- **F1b adopted** — the X's red ladder gains a production-build rung (`next build && next start`) after the dev-server rungs; the X is never parked or sent live before it has run (Objective, Solution, story 5, Order of work, Repeat-load hypotheses, Acceptance comment). The 11-29 evidence's server mode is unrecorded (guess: dev).
- **F1d adopted** — no "target unobserved" Inert reason: an unobserved pencil is parked by name for the owner (story 12, Verdict rule ASSUMPTION, Stop rule exception, Acceptance named list).
- **F1f adopted** — baseline drift blocks only generator-changing work (story 24, Regeneration ASSUMPTION).
- **F1h adopted (this spec's half)** — closers.py imports Phase 1's frozen `signature()`, and the Closer inventory is compared per (viewport, State) by closed count ≥ pre-fix plus zero `not-closed` (story 33, Interfaces, Acceptance).
- **F1i adopted** — closers.json rows carry `default_prevented`, `href_has_creator` (boolean), `frame_ready_state`, `top_before`, `top_after` (story 38, Interfaces, Acceptance).
