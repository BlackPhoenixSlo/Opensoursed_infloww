# Phase 03 — Proof + ship

**Objective.** On a head that already contains origin/main, Phase 2's Acceptance block passes unchanged (the `--strict --strict-states` Click sweep clean outside the parked groups, the profile edit X 3/3 on Repeat loads at desktop and phone, every State closing at least as many Closers as in the pre-fix inventory with none `not-closed`, the planted dead X caught, screenshots and request log checked), the Testbox full suite is green with its vitest section shown to have run, and that tree is merged, live on public and AE through deploy-all, and confirmed byte-for-byte by a static check on both hosts.

## Problem Statement

The owner clicks the X on the profile edit popup in Fansly Manager and sometimes nothing happens: it closes when opened from the pencil, but not when the popup's URL is opened directly a second or third time. Other popup buttons are dead, and the Click sweep reports hundreds of dead clicks without saying which are bugs. Phases 1 and 2 fix the sweep and the clicks and leave the proof as scripts and one Acceptance block, but nothing yet shows that the proof holds on the tree that merges (after origin/main lands on top), that the full suite agrees, or that the fixed pages are what public and AE now serve.

## Solution

A run-and-ship checklist with no new code. The coordinator merges origin/main into the branch, runs Phase 2's Acceptance block unchanged on that head (it carries every check Phases 1 and 2 built), runs the full suite on a Testbox, opens one PR whose body states the results and the owner items, merges it once green, ships it with deploy-all, checks both hosts serve the changed mirror pages byte-for-byte, and adds a WATCH line.

The PR body states, for its head:

- the Click sweep's per-viewport counts from `report.json` beside the plan's 2026-11-29 baseline;
- the Closer totals beside #1348's 48/48, and the pre-fix inventory line (closed then, closed now, States below pre-fix: 0, not-closed: 0);
- the Repeat load lines for the X (3/3 desktop, 3/3 phone), labelled measured when Phase 2's step-0 red was seen on the same harness, else inferred, with the harness and server mode named (dev or production build, plain or held);
- the planted dead X's failure line;
- the screenshot paths and the request-log line;
- the Testbox result, with the vitest section shown to have run;
- owner items: the parked groups from `parked.json` (the profile pencil among them, cause "target unobserved", if Phase 2 parked it), and the Live-Fansly-only dead groups (37 desktop / 18 phone) as unclassified: only the remainder that does not match a Mock row by (page, signature, label) if the 2026-11-29 live `report.json` exists locally, else all of them (none found 2026-11-29).

## User Stories

1. As the owner, I want Phase 2's Acceptance block run unchanged on the PR head and its last line `phase 2 acceptance: ok` required, so that the proof describes the tree that merges and is not restated by a second script that can drift.
2. As the owner, I want the sweep gated by Phase 1's `--strict --strict-states` exit inside that block, with any remaining `dead-broken` group equal to Phase 2's parked list, so that one gate decides and nothing unlisted ships.
3. As the owner, I want the PR body to show each viewport's `alive`, `dead-broken`, `inert-by-design` and unreachable counts beside the plan's baseline (live desktop 37 dead / 133 alive, phone 18 / 124; Mock desktop 310 dead / 452, phone 217 / 378), so that I can see what moved.
4. As the owner, I want the Closer totals printed beside #1348's 48/48 and the inventory line (no State below its pre-fix closed count and no `not-closed` row against Phase 2's pre-fix run) in the PR body, so that "48/48 still" reads against a real inventory.
5. As the owner, I want the Repeat load lines for the X labelled measured or inferred by whether Phase 2's step-0 red was seen on the Mock stack (dev or production build, plain or held, named) or only by the live-Fansly fallback, so that the claim is labelled honestly.
6. As the owner, I want the screenshot paths (pencil-opened popup, then Profile after the X, desktop and phone) and the request-log result from the block linked in the report, so that I see the trigger, the settled end state and the side effects.
7. As the owner, I want the full suite run on a Testbox, so that the laptop is not loaded and the generator's ~27-minute vitest file runs whole.
8. As the owner, I want the Testbox log to show the frontend vitest section ran (no "skipping frontend"), and any red not in the testbox skill's known-reds list reproduced on origin/main on the same box and listed in the PR body before it is waived, so that this PR hides no new failure.
9. As the owner, I want origin/main merged into the branch before the proof and re-checked as an ancestor of the head right before the merge, so that every other merge is in the proven tree and the merge commit's tree equals it.
10. As the owner, I want a parallel-merge-train check before the merge and before deploy-all, so that this ship does not collide with another session's.
11. As the owner, I want the PR merged once the block and the Testbox are green, so that the blocked GH Actions billing does not stall the ship.
12. As the owner, I want deploy-all to ship the merge to every target it covers, with its pinned private sha checked to contain the merge, so that public and AE both get the fixed mirror.
13. As the owner, I want a live static check that each mirror page this effort changed is served byte-identical on app.inflowwww.com and agency.example to the tree deploy-all pushed to that target, so that I know the fix is what the hosts serve.
14. As the owner, I want one WATCH.md line on `fansly_mirror_errors` for three days after deploy, so that a browser error on `/fansly-manager/` after this change is seen by the 4-hour sweep.
15. As the owner, I want the parked groups (including the profile pencil if Phase 2 parked it as target unobserved) and the Live-Fansly-only dead groups listed in the PR body as owner items, the live ones narrowed to the unmatched remainder when the 2026-11-29 live `report.json` is on this machine, so that nothing left open is hidden.
16. As the owner, I want the final report in two sentences plus the Ship line, with screenshot paths, and every heavy run at nice 10 with only the coordinator's own dev server killed, so that it reads at a glance and the machine and other sessions are left alone.

## Implementation Decisions

- **Owns.** Nothing in the tree. Coordinator-only, never a ticket: the final run of Phase 2's Acceptance on the PR head, the Testbox full suite, PR, merge, deploy-all, the live static check and the WATCH.md line.
- **Not owned.** The Click sweep, its gate and Inert list (Phase 1). `closers.py`, the Acceptance block, `parked.json` and the pre-fix inventory (Phase 2).
- **Interfaces.**
  - The block is taken from Phase 2's spec, never retyped: `awk '/^## Acceptance/{f=1;next} f&&/^```/{n++; if(n==2) exit; next} f&&n==1' docs/spec/fansly-clickfix/phase-02-fix-broken-clicks.md > "$OUT/p2-acceptance.sh"`, then `test -s`, `bash` it with `tee`, and grep its last line.
  - PR body inputs, all from the block's own outputs: `.scratch/fansly-mirror-check/clickall/report.json` (`summary`), `.scratch/fansly-clickfix/closers-{repeat,head,plant,shots}.txt`, the inventory line it prints, `.scratch/fansly-clickfix/parked.json`, the screenshot files under `.scratch/fansly-mirror-check/closers/shots/`, and the decision log's step-0 red lines.
- **Schema.** None.
- **Contracts.**
  - Live static check: for each path under `app/public/fansly-mirror/pages/` that the merge changed versus its merge-base, fetch the same path from `https://app.inflowwww.com` and `https://agency.example` to a file with `curl -fsS -o`, write the blob at the sha deploy-all pushed to that target (`$PUB` for public, `$S` for AE, from the deploy-all RUN folder) to a file with `git show`, and `cmp` them; each fetch and each `git show` must succeed on its own. When the merge changed no static page, the check is deploy-all's `live.py --phase after` (host HEAD = pushed sha) plus the same fetch-and-`cmp` for `profile/state-edit.html`. A 401/403 at either edge stops the check and is reported, not worked around.
  - WATCH line: `- <PR#>-fansly-clickfix | added <deploy date> | expires +3d | fansly_mirror_errors | Fansly click fixes + profile-edit X Repeat load (public <PUB short> + AE <S short>) | <PR url>`. `fansly_mirror_errors` exists in the proxy-health watch checks (`scripts/proxy-health/watch.py:203`), so no new check is added.
- **Order.** Merge origin/main and commit; run the block; then the Testbox full suite on the same commit. Any code change after that restarts the order.
- **Merge rule.** GH Actions billing is blocked, so the merge gate is this Phase's Acceptance (the block plus the Testbox suite) on the PR head. Right before merging, the coordinator fetches and checks `origin/main` is still an ancestor of the head (else merge it in and restart the order), runs the merge-train check, merges with `gh pr merge --merge`, then runs deploy-all per its skill (standing OK: a green gate deploys without asking) and checks the private sha deploy-all pinned contains the merge commit.
- **Screenshots are not committed.** They stay under `.scratch/fansly-mirror-check/closers/shots/` and the report links their absolute paths (the owner reads the report on this machine).

ASSUMPTION: the Closer total is printed beside #1348's 48/48, not required to equal 48, because the #1348 script and its counting rule are lost (rung 1: no script found in this worktree's `.scratch`, `~/oi-fansly-mirror`, the main checkout or other worktrees; gate rule rung 5: Phase 2's inventory check is the gate); overturned if the owner wants the total pinned.
ASSUMPTION: the Live-Fansly-only dead groups (37 desktop / 18 phone) stay unclassified and are listed in the PR body as owner items, and no Phase runs a live sweep (rung 2: the plan's build loop is "Mock stack only" and the live re-check is optional; rung 4: a PR line is one edit to undo). An offline join of the live rows to the Mock report by (page, signature, label) would list only the unmatched remainder, but needs the 2026-11-29 live `report.json`, and none exists locally (rung 1: search of 2026-11-29, Phase 1 Further Notes), so all are listed; overturned if that report turns up (then only the remainder is listed), or if the owner wants them classified, which needs a read-only live sweep run as its own task.
ASSUMPTION: the live static check compares served bytes with the tree deploy-all pushed to each target, at the same `app/public/...` path, not with private main, because public-sync re-anonymizes (rung 3: deploy-all pushes per-target trees); overturned if a target tree lays the mirror out elsewhere, then the path maps per target.
ASSUMPTION: screenshots are linked by absolute local path and not committed (rung 4/5: no new committed binaries in a tree that ships to public; `.scratch` is excluded); overturned if the owner wants them in the PR.

## Testing Decisions

- The seam is Phase 2's Acceptance block, run as a script, and its outputs; this Phase adds no test and no script. A good check here reads exit codes and the block's files, never a print format the block does not grep itself.
- Proof the checks can fail lives in the block: the planted dead X, the pre-fix inventory comparison and the parked-set equality. Phase 2's step-0 red is the evidence the Repeat load check can fail on the real bug; this Phase only labels it.
- Prior art: deploy-all's `live.py`, the testbox skill's run and known-reds list, and the proxy-health WATCH format.

## Acceptance

```bash
#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
OUT=.scratch/fansly-clickfix; mkdir -p "$OUT"
# coordinator: git fetch origin && git merge origin/main && commit, before everything below
git merge-base --is-ancestor origin/main HEAD
git diff --quiet
git diff --cached --quiet
awk '/^## Acceptance/{f=1;next} f&&/^```/{n++; if(n==2) exit; next} f&&n==1' docs/spec/fansly-clickfix/phase-02-fix-broken-clicks.md > "$OUT/p2-acceptance.sh"
test -s "$OUT/p2-acceptance.sh"
bash "$OUT/p2-acceptance.sh" 2>&1 | tee "$OUT/p2-acceptance.log"
grep -q '^phase 2 acceptance: ok$' "$OUT/p2-acceptance.log"
git diff --quiet
echo "phase 3 head proof: ok"
# coordinator: blacksmith auth status && blacksmith testbox warmup testbox-16.yml --idle-timeout 5  (or reuse a live 16-vCPU box)
# coordinator: blacksmith testbox run --id "$TBX" "venv/bin/pip install -q -r requirements.txt pytest && pnpm --dir app install --frozen-lockfile && venv/bin/python -m playwright install chromium && TZ=Europe/Ljubljana RUN_TESTS_JOBS=16 nice -n 10 scripts/run-tests.sh" | tee "$OUT/testbox.txt"
# coordinator: grep -q 'Frontend (vitest' "$OUT/testbox.txt" && ! grep -q 'skipping frontend' "$OUT/testbox.txt" && grep -Eq 'Test Files' "$OUT/testbox.txt"
# coordinator: exit 0, or every red is in the testbox skill's known-reds list or reproduces on origin/main on the same box (each listed in the PR body); then blacksmith testbox stop --id "$TBX"
# coordinator: merge-train check (merge-* worktrees, fresh merges on origin/main), then gh pr create (body: sweep summary vs baseline, closers totals + per-State inventory line vs 48, repeat lines labelled measured/inferred with server mode, plant line, Testbox line, screenshot absolute paths, request-log line, owner items: parked.json groups incl. the pencil if parked as target unobserved, live-only 37/18 groups unclassified, narrowed to the unmatched remainder only if the 11-29 live report.json exists)
# coordinator: git fetch origin && git merge-base --is-ancestor origin/main <PR head>  (else merge origin/main and restart from the top), then gh pr merge <PR> --merge
# coordinator: deploy-all per .claude/skills/deploy-all/SKILL.md (merge-train check again first); keep RUN, PUB, S; git merge-base --is-ancestor <merge> <private sha deploy-all pinned>
# coordinator: T=$(mktemp -d); for p in $(git diff --name-only "$(git merge-base <merge>^1 <merge>^2)" <merge> -- app/public/fansly-mirror/pages); do
# coordinator:   u=${p#app/public}
# coordinator:   curl -fsS -o "$T/pub" "https://app.inflowwww.com$u"; git show "$PUB:$p" >"$T/pub.want"; cmp "$T/pub" "$T/pub.want"
# coordinator:   curl -fsS -o "$T/ae" "https://agency.example$u"; git show "$S:$p" >"$T/ae.want"; cmp "$T/ae" "$T/ae.want"; done
# coordinator: no static page changed -> live.py --phase after green + the same fetch-and-cmp for app/public/fansly-mirror/pages/profile/state-edit.html on both hosts
# coordinator: append the WATCH line to the watch list
# coordinator: final report = 2 sentences + Ship line, screenshot absolute paths linked
```

## Depends on

- **Phase 1 — Harness truth**: the Click sweep with phone "covered" and frame-reload errors fixed, the Inert list with reasons, `report.json` with a `summary`, and `--strict`. Used only through Phase 2's block.
- **Phase 2 — Fix broken clicks**: every fix, the regenerated pages, `closers.py`, `parked.json`, the step-0 pre-fix inventory and red lines, and the Acceptance block this Phase runs. The final run waits for it.

## Out of Scope

- New scripts or tests of any kind: this Phase re-runs Phase 2's block.
- A pre-fix tree swap (tar out, restore under a trap) and a base-vs-head Closer run here: cut by the six-hats review; Phase 2's step-0 inventory and red runs replace them.
- A scratch Live-Fansly Repeat load driver and any live sweep: cut by the six-hats review; the live re-check is optional in the plan and its numbers never gate (CONTEXT "Live-Fansly run").
- `repeat_load.py` and Repeat load for Closers outside the X's State: D3 and Phase 2 story 3.
- Sweeps on the Derived fixture: the committed real tree is what ships and what the plan's numbers were measured on.
- New negative controls for the Click sweep: Phase 1's scope, and its pytest tables carry the gate.
- Changing which modal buttons the generator wires as Closers (e30adcac0): generator wiring is Phase 2's.
- A new proxy-health watch check: `fansly_mirror_errors` already covers browser errors on `/fansly-manager/`.
- A live click proof on public or AE: needs a signed-in Fansly session on prod hosts; the plan asks only for a static check there.
- An rwl review of this PR: reviews run in windows every 4 merges / 4 PRs / 600 changed files (owner instruction), not per PR.
- Committing screenshots: no new binaries in a tree that ships to public; linked by local path.
- Slop: the change touches no volume or concurrency (repo rule: opt-in only; plan: "Slop: no").
- Fixing parked or live-only groups: owner items in the PR.
- Re-capturing Fansly: the plan allows it only on :9231 if ever needed.

## Further Notes

- ASSUMPTION: static mirror paths on app.inflowwww.com and agency.example are fetchable without signing in, because the app's proxy matcher covers only `/`, `/messages-pro` and boot-path requests (`app/proxy.ts:19`; rung 1 for the app, edge auth unknown); overturned by a 401/403 at either edge, then the static check is reported blocked and parked for the human.
- ASSUMPTION: a Testbox red that reproduces on origin/main on the same box does not block the merge when listed in the PR body (rung 3: the testbox skill keeps a known-reds list, and pre-existing reds on main have not blocked merges, e.g. memory `clockrecordsmodal-dst-red.md`); overturned if the owner wants a fully green run first.
- ASSUMPTION: the merge uses a merge commit (`gh pr merge --merge`), as recent history shows (`Merge pull request #1363 …`; rung 3); with origin/main an ancestor of the head, the merge commit's tree equals the proven head tree.
- The Review below refers to the draft before the six-hats rewrite: its story numbers, `repeat_load.py`, the pre-fix discrimination run and the live driver are superseded by this text, D3 and the Six hats subsection.

## Review

codex · 2026-11-29 (blind call + draft call, `codex exec --sandbox read-only`, both exit 0, outputs fresh and non-empty)

Blind call:
- B1 (current `clickall.py --strict-states` exits 0 with only `error`/`no-frame`/`gone`/`unreachable` rows; `clickall.py:192–209`) — **accept**: the gate is now Phase 1's `--strict --strict-states` exit plus a coverage check from `report.json` that each of the 9 State pages whose HTML holds a modal (measured on today's tree) has modal rows at both viewports; per-page coverage of non-State pages is not checkable because shared chrome is claimed once per viewport (`clickall.py:101–104`) (stories 2–3, Contracts, Acceptance).
- B2 (alternatives: Derived fixture only / fixture plus committed tree / live) — **reject**: Phase 1 shows the fixture has none of the named States and the Inert list targets the committed tree (P1 Further Notes); generator changes are proved by Phase 2's fixture runs and the Testbox vitest suite (Out of Scope).
- B3 (define the coverage denominator; publish an enumerated Closer inventory; render.py accepts one return edge per State) — **accept**: closers.py writes `closers.json`, runs on the pre-fix tree too, and no Closer closed there may be lost on the head (story 9, Pre-fix run, Acceptance).
- B4 (generator wires modal Save/Confirm/Apply/Create as Closers, `wire.mjs:38`, vs ADR-0079 "write controls stay silent") — **reject**: a Save that dismisses to the parent by GET is an Alive click, not a write; ADR-0079 governs dead clicks; generator wiring is Phase 2's; the Closer proof already fails on any non-GET (Out of Scope).
- B4b (each Inert entry needs page-and-signature evidence; reasonless rows) — **accept**: acceptance asserts every `inert-by-design` row has a `reason` (story 3).
- B5 (pin proof and release; `--check` exits 0 when the mirror dir is absent, `fansly-mirror.mjs:318–320`; deploy smoke checks only root/build id) — **accept**: Acceptance greps `--check`'s "pages match the table" line; the static check compares bytes per page; merge and deploy pins are checked (Merge rule).
- B6 (test through the real route, iframe and input; verify open and closed states, `?creator=`, modal gone; define when the second same-URL load happens) — **partial**: `--shots` now checks the State route before the open screenshot and the parent route before the closed one; round semantics follow the plan's measured sequence (ASSUMPTION in Implementation Decisions), and the CONTEXT definition gap is flagged.
- B7 (three named controls already carry parent links in the HTML: `profile/state-edit.html:6945`, `state-custom-range.html:6331`, `state-notes-edit.html:8317`) — **reject** for this spec: root-cause input for Phase 2, no Phase 3 decision rests on it.
- B8 (make the proof red for the right reason: revert-and-replay; plant wrong-target Closer, missing frame, unwired control; sweep may count an eval exception or `select` as alive) — **partial**: revert-and-replay is the pre-fix run; the plant is now a wrong-target X with an X-specific failure; sweep plants and alive-rule fixes are Phase 1's (Out of Scope).
- B9 (`pages.mjs` fails in the sparse workspace, `app/lib/nav` missing) — **reject**: artifact of the review workspace's sparse checkout, not of the repo.

Draft call:
- D1 (Repeat load iterations after a successful close start on the parent, not "frame already shows the same URL" per CONTEXT.md:336–337; pre-fix grep loose) — **partial**: the plan's own measured sequence (`goal_fansly_clickfix.txt:4`, "closed 0 / NOT closed 1") failed on a round that began after a close, so rounds follow the plan (rung 2) and the CONTEXT entry is flagged as too narrow; discrimination is now "a pre-fix run exits non-zero with `NOT closed`", which is the right test whichever round fails.
- D2 (measured: the plant removes the X's href, so the X drops out of a parent-href candidate set and the other Closers keep the run green; plant assertion generic) — **accept**: Closers are found by class and label, a non-parent href is a `wrong target` failure, the plant sets the href to `#`, and Acceptance requires the `fa-xmark` `wrong target` line.
- D3 (measured: `closers: closed 2/2` passes the grep; dynamic denominator shrinks; two `aria-label="Open"` links to Profile on `profile/state-edit` counted as Closers — confirmed: `grep -o … | uniq -c` shows 2 `Open`, 3 `Close`, 1 `Toggle`, 1 backdrop) — **accept**: `Open` wires excluded; base-vs-head inventory check added; 48 stays a printed reference (ASSUMPTION).
- D4 (measured: the Python asserts pass on a Home-only report, disagreements, unused entries, reasonless Inert rows; story 4 should say Broken) — **accept**: gate is `--strict --strict-states` (P1:58–59, 105–108), modal-State coverage and reason checks added (a Home-only report now fails the modal-State check), story 4 reworded.
- D5 (PNG check only tests bytes; request check accepts `0 logged`, never reads `requests.json`, later runs overwrite it; PR readers cannot open local paths) — **partial**: shots are taken only after route checks, logged > 0 is required in closers.py's exit, `requests.json` is asserted per run with separate `--out` folders; local absolute paths stay (owner's global rule: screenshots linked in the report, which the owner reads on this machine).
- D6 (Live-Fansly fallback makes an optional check a gate and cannot run through `mocks.py`, which fakes login/accounts/`/users/me` with `fa1`; raw URL logs could carry creator ids, `app/lib/mediaUrl.ts:13–19`) — **accept**: the live run is optional and non-gating (plan + CONTEXT), uses its own scratch driver without `mocks.py`'s route, prints only paths and pass/fail.
- D7 (Phase 3 duplicates Phase 2's `repeat_load.py`, drops its held-reply seam, and its Depends on omits `VIEWPORTS`/`pages.mjs`; repeating every Closer and adding navigate/dark exceed the plan) — **partial**: accept consuming `repeat_load.py` (plain and `--hold-ms 2000`, head and pre-fix), dropping closers.py's `--repeat` and the every-Closer repeat, and fixing Depends on; reject dropping navigate.py/dark.py (owner's global "Run every check you safely can", rung 2).
- D8 (CONTEXT "Derived fixture" says Mock sweeps use the fixture; matching capture is an undeclared dependency) — **partial**: real-tree sweep kept (P1 already flags the glossary line); matching capture is now proven by a scratch regeneration diffed against the committed tree, and Depends on names Phase 2's capture copy.
- D9 (measured: `false && true` does not trip `set -e`, so the clean-tree check is bypassable; readiness probe can hit a foreign listener; inherited `PORT`; no restore trap; `--merge` commit and deploy pin unverified) — **accept**: clean checks split, port checked free and `PORT` exported, restore trap added (and `--diff-filter=d` so branch-deleted files do not break the tar), ancestor check before merge and deploy-pin check added.
- D10 (green Testbox exit can skip vitest, `run-tests.sh:51–56`; waiver broader than the skill's known-reds) — **partial**: Testbox log must show the vitest section ran; the reproduce-on-main waiver stays (house precedent) but each waived red is listed in the PR body.
- D11 (measured: `[ "$(false | shasum)" = "$(false | shasum)" ]` passes; no-change branch checks only 200; live.py is an anonymous context, so not an auth fallback) — **accept**: fetch and blob each to files with their own exit status, then `cmp`; the no-change branch compares bytes too; a 401/403 is reported blocked, not worked around.

### Six hats

Six-hats review of the phase set, 2026-11-29, reconciled here for the bullets that touch this spec. The spec above is the rewrite this reconcile produced; the report's line numbers refer to the earlier draft.

- **accept** — White: the `--strict-states` gate here was right and Phase 1 was stale. Kept: the gate is Phase 1's `--strict --strict-states` exit, now inside Phase 2's block (Phase 1 updated).
- **accept** — White: this spec was never updated after D3 (`repeat_load.py`, no `--repeat`/`--hold-ms`). Rewritten: no `repeat_load.py`; `closers.py` with `--repeat` and `--hold-ms` is Phase 2's and runs inside its block.
- **partial** — White: nobody classifies the Live-Fansly-only dead groups. Not classified (rung 2: Mock-stack build loop, optional live re-check), but now listed in the PR body as owner items (story 15, ASSUMPTION), so they are surfaced, not just reported as a count.
- **accept** — White: the "Repeat load" glossary fix had no owner. Moved to Phase 2 (its story 36), the Phase whose round semantics it describes; this spec no longer carries the note.
- **accept** — Red: the pre-fix swap with Next running is unsettling. Removed.
- **accept** — Black: Closer discovery contradicted Phase 2. This spec no longer defines a rule; Phase 2's single union rule governs.
- **accept** — Black: Repeat load breadth contradicted Phase 2. Resolved in Phase 2: the X's State only.
- **accept** — Black: "no pytest added" contradicted Phase 1's `test_clickall.py`. Line dropped; Phase 1's pytest runs inside Phase 2's block.
- **accept** — Black: the tar swap, restore and scratch live driver are destructive or complex and unasked. Both removed (Out of Scope).
- **partial** — Green: drop the pre-fix swap and the base-vs-head inventory. The swap goes; the inventory stays, moved to Phase 2's step 0 (saved pre-fix `closers.json`, compared in its Acceptance), because without it a lost Closer just shrinks the total and the proof still passes.
- **accept** — Green: drop the scratch live driver. Removed.
- **reject** — Green: drop the navigate/dark gates. Owner rule "Run every check you safely can" (rung 2); they run inside Phase 2's block with one rerun each for host-load flakes, so they cost this Phase nothing extra.
- **accept** — Green: move closers.py into Phase 2 as its first ticket, making this a run-and-ship checklist. Done.
- **accept** — Green: do less, run Phase 2's acceptance plus the Testbox suite and deploy. Done: the Acceptance extracts and runs Phase 2's block verbatim.
- **accept** — Yellow: a committed closers.py fixes the lost 48/48 proof. Kept, owned by Phase 2; this Phase prints its totals beside 48.
- **accept** — Blue: rewrite this spec to match D3, one Closer rule, one breadth, drop the stale pytest line. Done.
- **accept** — Blue: apply the YAGNI cuts. Done (Out of Scope).

### Fable gate F1

Fable plan gate, 2026-11-29: continue with edits. Coordinator decisions (decisions.md, F1 block) applied above in their own sections; lines below are the items that touch this spec.

- **F1b adopted** — the Repeat load label names the server mode Phase 2's red came from (dev or production build, plain or held) (Solution, story 5).
- **F1d adopted** — an unobserved pencil reaches the PR as a parked group with cause "target unobserved", not an Inert entry (Solution, story 15, Acceptance comment).
- **F1e partial** — live-only groups are narrowed to the unmatched remainder only if the 2026-11-29 live `report.json` exists locally; none found, so all 37 / 18 are listed (Solution, story 15, ASSUMPTION).
- **F1h adopted** — the inventory line reports per-State closed counts against the pre-fix run plus `not-closed`, not a set of lost signatures (Objective, Solution, story 4).
- **Labels** — ticket 08 (head proof + PR body) carries Checks: codex; ticket 09 (merge, deploy-all, live check, WATCH) carries Checks: none, a coordinator step with no per-ticket check.
