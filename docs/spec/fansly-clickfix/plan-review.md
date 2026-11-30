# Plan review — fansly-clickfix

Plan: `goal_fansly_clickfix.txt`. Specs: `phase-01-harness-truth.md`, `phase-02-fix-broken-clicks.md`, `phase-03-proof-and-ship.md`. Reviewed 2026-11-29 after the codex adversary rounds and the six-hats review of the set; each spec's `## Review` carries its per-bullet reconcile lines (`### Six hats`).

## Workstreams

| Wave | Phase | Spec | Depends on |
|---|---|---|---|
| 1 | Phase 1 — Harness truth | `phase-01-harness-truth.md` | none |
| 2 | Phase 2 — Fix broken clicks | `phase-02-fix-broken-clicks.md` | Phase 1 |
| 3 | Phase 3 — Proof + ship | `phase-03-proof-and-ship.md` | Phase 1, Phase 2 |

Phase 2's step 0 (`closers.py` built and run red on the pre-fix tree, ticket 04) and its baseline regeneration (ticket 10, split out by Fable gate F1) need only today's `mocks.py`, `pages.mjs`, `VIEWPORTS`, the capture and the committed tree, so both start in wave 1. The named-control work (ticket 06) waits for Phase 1's harness and classification (02, 03) and the baseline (10), not for the X fix (05); the remaining-groups step and Acceptance (07) wait for Phase 1, 05 and 06. Phase 3 is ticket 08 (head proof, PR body) plus the coordinator's ticket 09 (merge, deploy, static check, WATCH).

## Adversary

- Phase 1 — codex (blind + draft): 14 accepted, 7 partial, 4 rejected; needs-human: none.
- Phase 2 — codex (blind + draft): 15 accepted, 3 partial, 1 rejected; needs-human: none.
- Phase 3 — codex (blind + draft): 10 accepted, 7 partial, 4 rejected; needs-human: none. Its B3/D3 inventory, D6 live-driver and D7 `repeat_load.py` outcomes are superseded by D3 and the six-hats rewrite (the inventory survives in Phase 2's step 0).

## Six hats

Bullets about the set as a whole; bullets about one spec are reconciled in that spec's `### Six hats`.

- **accept** — Opening verdict: the specs no longer agreed, and Phases 1 and 3 built machinery the plan never asked for. Fixed by one owner per tool (Phase 1: `clickall.py`; Phase 2: `closers.py` and the only Acceptance block that proves the clicks; Phase 3: none) and the cuts listed below.
- **accept** — Red: ~850 lines of spec felt gold-plated, each adversary round adding and nothing removed. Phase 1 lost the recheck, `--fault` and the mutation check; Phase 3 became a checklist that runs Phase 2's block; `repeat_load.py`, the pre-fix swap and the live driver are gone.
- **accept** — Red: the core is right, P1 → P2 → P3 and "a Dead click with no Inert entry is `dead-broken`". Order and rule kept unchanged.
- **accept** — Recommendation: keep the three-phase cut and order; resolve the P2/P3 contradictions (repeat-load script, Closer discovery, repeat breadth); fix P2's exact-signature assert; remove the P1 fault/recheck and P3 pre-fix-swap machinery. All done, with two partials and two rejects decided per spec: Closer discovery is a union of parent href and labels rather than parent href alone (measured: the scrub relabels Closers `Lorem ipsum`, and a parent-href-only rule lets the planted `#` X pass); the pre-fix inventory stays, moved into Phase 2's step 0 (without it a lost Closer passes); Phase 1's claim-scope rewrite stays (`clickall.py:101` makes page-keyed Inert matches depend on job order); navigate.py and dark.py stay (owner rule "Run every check you safely can").

## Cut (YAGNI)

- **Marking Inert controls in the page** (a Read-only note, a `data-oi-inert` marker): ADR-0079 and the plan ("not markup hacks"); the list lives in the click sweep.
- **A new Mirror capture or capture-rig change:** the plan allows re-capture only "if ever needed", on :9231; every fix uses what the capture holds or lists the control as not mirrored.
- **Sweeping the Derived fixture** (under `--strict` or as the proof): the committed real tree is what ships and what the plan's numbers came from; the fixture is the generator's no-capture proof.
- **A fresh-page recheck of unreachable rows, any fallback click, `--fault` switches and a mutation check:** six-hats cut; the A/B root-cause step and the phone ceiling cover the probe, the full run covers the retry path, the pytest tables cover classification and the gate.
- **A worker-count row diff:** shared chrome lands on whichever page's job reaches it first, so the diff is noise.
- **Wiring the new pytest into `run-tests.sh`:** matches `scripts/of-mirror-check/test_sweep_diff.py`; Phase 2's block runs it.
- **Seeding Built-page mocks:** row controls stay unreached and are mostly `skipped-risky` by verb; a later effort.
- **The Live-Fansly run as a gate, a live sweep, and fixing live-only groups:** the plan makes the Mock stack the build loop and the live re-check optional; live-only groups go to the owner in the PR.
- **A scratch Live-Fansly Repeat load driver:** six-hats cut; the live method stays only as Phase 2's fallback for observing the X's red and green.
- **A pre-fix tree swap after the fix** (tar out, restore under a trap) and a base-vs-head run in Phase 3: six-hats cut; Phase 2's step-0 inventory and red replace them.
- **`repeat_load.py`:** D3, one `closers.py`.
- **Repeat load over every State:** six-hats cut; breadth is the X's State, every other Closer gets one direct load.
- **New negative controls for the Click sweep in Phase 3:** Phase 1's scope.
- **Making Inert controls work** (writes, outside links, fan profiles, uncaptured States): the goal accepts them as deliberately inert.
- **Built-page controls beyond rows classified `dead-broken`:** risky ones are `skipped-risky`.
- **Fixing parked groups:** past Phase 2's stop rule they go to the owner, listed in the PR.
- **Changing which modal buttons the generator wires as Closers:** house decision e30adcac0.
- **Touching the OF mirror:** ADR-0066.
- **A new proxy-health watch check:** `fansly_mirror_errors` already covers `/fansly-manager/` browser errors.
- **A live click proof on public or AE:** needs a signed-in Fansly session on prod hosts; the plan asks for a static check only.
- **An rwl review per PR:** reviews run in windows (owner instruction).
- **Committing screenshots:** no new binaries in a tree that ships to public; linked by local path.
- **Slop:** no volume or concurrency change (repo rule and plan).

## Not yet specified

- Plan line 20, "fansly/test_lift_table.py fails any `owner:` cell": no spec mentions it. It matters only if a Phase edits a lift table after pulling origin/main; nobody owns the check.
- Plan line 6, "Follow OF mirror precedent (… scripts/of-mirror.mjs, app/lib/ofMirror*.ts)": Phase 1 follows only the of-mirror-check README's "Writes:" lines; neither source file is cited as evidence for any Inert reason.
- Plan line 6, "Classify each dead group", for the live run's 37 desktop / 18 phone: decided (unclassified, listed in the PR as owner items) but no Phase classifies them.
- Plan line 11, "x.py-style repeat-load test": read as `closers.py --repeat 3`; the original x.py is not cited anywhere, so the round semantics rest on the plan's measured sequence (line 4) alone.

## Open questions

Every ASSUMPTION across the specs, sharpest first, each with what falls if it is wrong. Fable gate F1 (2026-11-29) vetoed two earlier ones: a tab for the page already shown no longer stays `dead-broken` (it counts alive, F1c), and an unobserved profile pencil no longer goes Inert (it is parked by name, F1d). F1 also added the production-build rung (1), the drift scope (7) and the new entries at the end (33, 34, 35).

1. **P2: the Mock stack reproduces the X bug on one rung of the ladder: dev plain, dev with held replies, the second reading, or the same on a production build** (story 5 and the hypotheses). Falls: if every rung on both server modes stays green, the red and green move to the live-Fansly fallback and the PR labels the Repeat load result inferred, unless the live green is seen.
2. **P2: the stop rule's bound is ten single-group causes, every shared cause fixed.** Falls: if the owner wants every group fixed, `parked.json` must be empty and Phase 2 may run far longer than planned.
3. **P2: "fixed" for a named control means Alive where the mirror holds the target, else Inert with an observed reason.** Falls: if the owner wants every named control alive, a re-capture is needed.
4. **P1: the phone `unreachable` ceiling is 10% of phone rows.** Falls: a clean run with more real covers fails Phase 1 until the ceiling moves to the measured count.
5. **P1: claims move from per-viewport to per-page.** Falls: past 30 minutes at `--jobs 4`, page content goes back to per-viewport claims with a re-click of each Dead row on every other page.
6. **P1/P3: Live-Fansly-only dead groups stay unclassified and are listed in the PR.** The F1e offline join (live rows matched to Mock rows by page, signature, label, listing only the remainder) needs the 2026-11-29 live `report.json`, and none exists locally, so all 37 / 18 are listed. Falls: a live `dead-broken` the Mock stack hides would ship; classifying them needs a read-only live sweep as its own task.
7. **P2: a baseline regeneration that differs from the committed tree blocks only generator-changing work** (F1f). Falls: an intended main change would stall generator tickets until explained; app-side work goes on.
8. **P2: Closer discovery is the union of parent href and `Close`/`Toggle` labels, minus `Open`.** Falls: a parent-href wire that is not a dismissal would be clicked as a Closer, and closers.py excludes it by signature.
9. **P2: the step-0 pre-fix inventory survives in `.scratch` until Phase 3.** Falls: Phase 3 stops and the coordinator re-creates it from the merge-base in a separate scratch worktree.
10. **P2: "closed" means top URL = parent with `?creator=` and the parent's frame loaded.** Falls: if the bug shows only on one side, the rule still requires both and the decision log names which side failed.
11. **P2: one committed `closers.py` and no `repeat_load.py` (D3).** Falls: a second script and its ticket.
12. **P1: `gone` fails `--strict`.** Falls: transient controls need Inert entries or a rule change.
13. **P1: an opener for a State the capture never took is `not-mirrored`.** Falls: those groups stay Broken and need a capture.
14. **P2: a control whose Fansly click opens a State the capture lacks is "not mirrored".** Falls: same as 15, for Phase 2's named controls.
15. **P1: a `#` anchor is `not-mirrored` only with label or unwired-link evidence.** Falls: unproven `#` anchors stay `dead-broken` and swell the worklist.
16. **P1: the Inert list and `classify` live in `clickall.py`.** Falls: they move to a sibling module, a refactor only.
17. **P1: `--capture` is `$HOME/Downloads/fansly-live-capture`.** Falls: `CAP=` points elsewhere; the scrub would otherwise miss identities.
18. **P2: regeneration uses a scratch copy with digests backfilled, then `gate.py manifest`.** Falls: the original capture's manifest would be updated in place instead.
19. **P2: the no-arg plan default is right for the real capture.** Falls: the pulled plan does not rebuild the capture complete, which stops the work.
20. **P2: the evidence's "fixture clickall" means the real tree on the Mock stack.** Falls: the named rows came from the Derived fixture and the named-control asserts target the wrong pages.
21. **P2: `report.json` keeps `rows` with `viewport`, `page`, `signature`, `result`.** Falls: the named-control and parked-set parses follow Phase 1's final format.
22. **P1: the story-18 check matches selectors as a class subset (exact for `a.username-wrapper`).** Falls: a named control matched by nothing fails Acceptance until the check is loosened.
23. **P2: focused repros use Phase 1's `--pages`.** Falls: a throwaway `.scratch` script on `mocks.reach`.
24. **P2: named-control landing checks go into `navigate.py`.** Falls: they move to whichever script another Phase claims.
25. **P1: the new pytest is not wired into `run-tests.sh`.** Falls: one line in `run-tests.sh`.
26. **P1: Acceptance symlinks `venv` and `app/node_modules` from the main checkout.** Falls: the coordinator provides them another way.
27. **P3: the Closer total is printed beside 48, not pinned.** Falls: the owner wants 48 exactly, which the lost #1348 counting rule cannot settle.
28. **P3: static mirror paths are fetchable without signing in.** Falls: a 401/403 blocks the static check, reported and parked for the owner.
29. **P3: a Testbox red that reproduces on origin/main does not block, when listed.** Falls: the merge waits for a fully green run.
30. **P3: the merge uses a merge commit.** Falls: a squash merge breaks "merge tree = proven tree" and the ancestor check.
31. **P3: the static check compares against each target's pushed tree.** Falls: paths map per target if a tree lays the mirror out elsewhere.
32. **P3: screenshots are linked by local path, not committed.** Falls: the owner wants them in the PR.
33. **P1: the oracle detects a tab for the page already shown by Fansly's `selected` mark (or `aria-current`/`aria-selected`) or an href to the shown page.** Falls: a `dead-broken` same-page tab without such a mark shows up, and the oracle reads the target from the generator's `TABS`/`MENU` tables instead.
34. **P2: an unobserved profile pencil stays `dead-broken` and is parked by name with cause "target unobserved", never Inert.** Falls: an observation of its target makes it Alive or a reasoned Inert entry.
35. **Ticket 10: the baseline regeneration writes to a temp stage, not over the committed tree.** Falls: if the generator cannot write elsewhere, it writes in place and the tree is restored by `cp` from a backup.

## Needs the human

- Phase 1: none from the adversary or six-hats reviews.
- Phase 2: none from the reviews. At runtime the PR names the owner items it produces: groups parked by the stop rule (`parked.json`), and the profile pencil, parked by name in `parked.json`, if its target stays unobserved.
- Phase 3: none from the reviews. At runtime the PR lists the Live-Fansly-only dead groups (37 desktop / 18 phone) as unclassified, and any static check blocked by a 401/403.
