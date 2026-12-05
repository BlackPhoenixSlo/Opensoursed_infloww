# privacy.com.br build: plan review (2026-11-30)

Plan: `.scratch/privacy-build/plan.md`. Specs: `phase-01-privacy-manager-mirror.md` (thread "privacy.com.br Manager", `--phases 1`), `phase-02-relay-auth-shim-poller.md` and `phase-03-relay-registry-revenue.md` (thread "privacy.com.br Relay + API", `--phases 2,3`). Inputs this round: one codex adversary per spec, one six-hats plan review, the owner facts of 2026-11-30 (saved sandbox logins, "fill them freely", fan LTC top-up not credited, creator verification up to 48 h, "park and continue") and three coordinator rulings.

## Workstreams

| Wave | Phase | Spec | Depends on |
|---|---|---|---|
| 1 (now) | 1 pre-login: 3, 7, 11, 13, 17–20, 24, 39, 40 | phase-01 | nothing |
| 1 (now) | 2 pre-login: 33, 11, 1, 12 | phase-02 | nothing |
| 2 | 1 rig PR: 4, 5 (adopt #1468 fields, add thread root on top) | phase-01 | PR #1468 merged |
| 2 | 2 sign-in + auth capture + lifetime probe: 13–21 | phase-02 | wave 1 story 33; sandbox logins; `:9265`/`:9266` lock |
| 3 | 1 tracer pass A (pre-verification OK), then 6, 9, 10 | phase-01 | wave 2 rig PR (5) + story 40; `:9265` lock |
| 3 | 2 free actions 1–7 (ungated `record.py`), Trap rows: 22, 23; verification-blocked rows `deferred` | phase-02 | wave 2 sign-in; `:9265`/`:9266` lock |
| 4 | 1 fill, pass B, 12, 14–16, tracer go, then 21–23, 25–37 | phase-01 | creator verified; one fan chat at zero unread (phase-02 action 3 or the fill); story 6 |
| 4 | 2 Shim + poller: 2–10, 24–31; re-take `deferred` rows | phase-02 | wave 3 captures (re-takes: verification) |
| 5 | 3 steps 6–9: 1–23 | phase-03 | phase-02 Shim, poller, RECIPES; phase-01 verify-app `--privacy` (story 36) for story 22 |
| 6 | 3 step 10: 24–27, 31 (28–30 only on a non-USD receipt) | phase-03 | fan top-up credited; creator verified; wave 5 |

Phases 1 and 2 share no files (`sites.py`/`drive.py`/`gate.py`/`selftest.py`/`mirror.py` vs `record.py` + the `run-tests.sh` privacy block), so their PRs merge in any order; the later one rebases a `run-tests.sh` conflict. Shared hardware: one attached session per CDP port, `~/.cache/capture-rig/<port>.lock` via `mkdir`.

## Adversary

- phase-01: reviewer codex (exec, read-only, high), blind + draft calls · accept 18 · partial 7 · reject 4 · needs-human 2 (D3 rig-field ownership, D4 nav in Phase 1), both resolved by coordinator rulings 2026-11-30.
- phase-02: reviewer codex (exec, read-only, high), blind + draft calls · accept 15 · partial 3 · reject 1 · needs-human 1 (B2+D1 ungated sandbox writes for actions 1–7), resolved by coordinator ruling 2026-11-30.
- phase-03: reviewer codex (exec, read-only, high), blind + draft calls · accept 18 · partial 4 · reject 3 · needs-human 0.

## Six hats

Per-spec bullets are reconciled in each spec's `## Review` → `### Six hats`. Set-level bullets:

- W1 (plan.md:47 omits Phase 1 gate dependency) **partial**: plan.md:47 rewritten. Under the ruling Phase 2's free actions run ungated with `record.py`, so the dependency on Phase 1 stories 5, 6, 40 applies only to a gated (non-sandbox) session, none planned.
- R1 (three outside blockers unnamed) **accept**: `## Outside blockers` below; each spec's Depends on names its share.
- R2 (Phases 2–3 first merge too big) **partial**: phase-03 keeps one merge (observed coupling), built as separate tickets/commits.
- K1 (creator verification unstated) **accept**: plan.md Depends on, phase-01 story 3 floor and Depends on, phase-02 `deferred` rows, phase-03 step 10.
- K2 (crypto top-up, not card) **accept**: plan.md:15 keeps the verbatim owner line plus an owner-update sub-bullet; phase-02 and phase-03 reworded. ADR-0080's field list is extended at phase-03 story 31, since this run does not edit ADRs.
- K3 (shared `:9265`, rig files, `deferred` status) **accept**: lock rule and file split in both Depends on; `deferred: <reason>` in phase-02's contract and Acceptance.
- Y1–Y3 **accept**: no plan change; Y3 lets phase-01 pass A run before verification.
- G1 (rig PR first) **partial**: phase-01 lands 39 and 40 now, 4 and 5 after #1468, and 6 after pass A. Phase 2 no longer waits on it (ruling). Absorbing #1468's fields is rejected (ruling: adopt).
- G2 (subtotal refactor only on non-USD) **accept**: phase-03 stories 28–30 are conditional; story 26 banks only USD rows until then.
- G3 (cadence check, 72 h cap, `grep '25 pages'`) **accept / partial / accept**: phase-02 story 32 dropped; the probe runs through the verification wait but the 72 h cap stays; phase-01 Acceptance asserts the plan name.
- U1 (pre-login now, spec edits first) **accept**: this round's edits; waves 1–2 above.
- U2 (ask the owner three things) **partial**: nothing is asked. D3 and issue 09's ungated writes are settled by the rulings, and pass A before verification by rung 4. The #1468 merge date stays an outside blocker.
- U3 (order after verification) **partial**: Phase 2's sitting no longer waits for pass A. Pass B waits for verification and the fan chat. Step 10 waits for the top-up credit.
- Recommendation **accept**.

## Cut (YAGNI)

- AE/prod deploys, public-repo forward, WATCH.md lines, `privacy_mirror_errors` watch check (phase-01 story 38): plan binding constraints; watch checks land with the deploying PR.
- Slop runs: owner rule, no volume change.
- Webhooks, a public box, a websocket: polling first (decision 6); a socket only on measured loss.
- Session refresh (only if a capture shows a same-id refresh), Relay-side Browserbase session reuse (only if an emailed new-device code is seen): decisions 4 and 5.
- Placeholder registry row, Backend or `remote_login_privacy` before step 6; generic `/admin/session/{key}` route: decision 2, ADR-0068.
- Social sign-in: needs third-party credentials (issue 04).
- FX conversion and FX/BRL-threshold policy: ADR-0080, owner's call.
- Multi-currency formatter, subtotals and non-USD reader refusals unless a receipt shows a non-USD row: six hats G2.
- Cadence check (phase-02 story 32): not asked; 429 back-off covers it.
- pt-BR outbound writer chain: not a recipe step (issue 08).
- Viewport verb and dark-capable `save`; mirroring the phone menus: tooling skip with a reason (LAUNCH.md delta 7).
- Shared Fansly/privacy generator or frame: ADR-0066, premature.
- All-models view: Fansly pick precedent.
- Agency-login capture, pt-BR translation, shipping unlicensed fonts/icons: owner defaults, rule 5.
- Automatic re-capture after a site release: house precedent is manual.
- `privacy/capture/` rig copy: the rig is site-parameterized.
- Stateful fake: owner clicks are M (ADR-0069).
- Pre-step-6 Lift-check refactor: buys nothing until registration.
- Lifting Lacks/Blocked methods or building broadcast from step 10 evidence: their own Lift PRs (ADR-0070).
- Replay or geo checks from a Relay host: AE out of bounds.
- Downtime catch-up in the poller: no backend `ws()` reconnect hook; Phase 3 wiring choice.
- Fleet admission, Cell placement, failover for privacy Creators; `remote_db.py` session detection: OnlyFans-only, Fansly precedent; prod-only.

## Not yet specified

- Mirror recipe steps 7 (Shim-backed read-only data in the Manager) and 8 (writes): each gets its own planning run.
- Lift follow-up PRs, and ADR-0070's second PR (caller-side `live_check` for `unblock_user` and other Fan-facing writes).
- AE deploy, its WATCH.md checks and the per-agency flag on AE; public-sync of the Mirror.
- Downtime catch-up hook (reconnect replay) for backend `ws()` Platforms.
- The FX policy, BRL spend thresholds, and chatter pay or commission on BRL sales (only if a non-USD receipt appears).
- pt-BR outbound reply chain (issue 08).

## Open questions

Sharpest first; each names what falls if it is wrong.

1. phase-03: the $30 cap counts every wallet top-up as charged. If wrong (only debits count), there is more purchase headroom; nothing breaks.
2. phase-01: tracer pass A may run before verification. If the pending page set differs, pass A is re-run after verification and its Tracer facts are replaced.
3. phase-02: verification- or funds-blocked operations are `deferred` and stay Blocked. If the site never unblocks them, those methods stay Blocked and their Lift rows say why.
4. phase-01: the coordinator's no-log identity compare against `PRIVACY_CREATOR_USERNAME` replaces the owner's eye check. If the owner wants the eye check, pass B waits for him.
5. phase-01: the coordinator fills the sandbox creator. If the owner fills it himself, story 1 waits for him.
6. phase-01: the reader table counts as a field #1468 cannot express. If #1468 or the Fanvue thread ships readers, story 6 adopts that form.
7. plan-review: PR #1468 is the PR for `feat/fanvue-mirror-prep` (b2dd94caa). This is the coordinator's report; it was not verified here (no network). If it is wrong, phase-01 stories 4 and 5 block on the right PR.
8. phase-03: multi-currency work only on a non-USD receipt, non-USD rows Seen until then. If a non-USD Creator onboards first, its revenue reads empty until stories 28–30 land.
9. phase-03: the coordinator may make the paid purchases. If the owner wants to buy himself, step 10 waits for him.
10. phase-03: the first merge carries registry, Backend, app row, paste path and Browserbase driver. If step 6 merges alone, the wizard must skip rows without a card and `remote_login_api` must refuse the key.
11. phase-02: free actions 1–7 are recorded ungated with `record.py` (ruling). If any session touches a non-sandbox account, the gate and phase-01 stories 5, 6, 40 become prerequisites.
12. phase-02: Dead session after `DEAD_RETRIES` consecutive auth failures; 403/429/5xx never park. If expiry answers differently, story 19's shape joins the rule.
13. phase-02: the first poll is a baseline and downtime messages are not emitted. If the owner wants catch-up, the baseline seeds from the newest persisted message.
14. phase-02: interval 30 s, page 20. If 429s or challenges are measured, the interval is raised.
15. phase-02: the poller diffs Shim output, not raw snapshots. If the chat list has no last message, a per-chat read is needed and cadence is revisited.
16. phase-02: the lifetime probe runs hourly, up to 72 h. If sessions die in under a day, relink-not-refresh is revisited (issue 03).
17. phase-02: Live-check methods are built only where callers already gate. If Phase 3 wants all of them Blocked, story 27 narrows.
18. phase-02: the money allowlist is "keys a free DM needs". If a needed non-money key is missing, story 30 adds it.
19. phase-02: both directions are emitted. If echoes cost a per-chat read, inbound only.
20. phase-02: reason string `session_expired`, session and identity files under `~/.cache/capture-rig/`, test-local Platform and stand-in `privacy_backend`. Each falls to an owner rename or path, or to Phase 3 registration.
21. phase-02: the payment half of action 1 waits for step 10. If the owner wants it earlier, it runs once the top-up is credited.
22. phase-03: non-USD rows never bump lifetime spend, and readers skip them. The owner's threshold policy overturns this.
23. phase-03: `amount_cents` holds ISO minor units (CLP whole pesos). If a site unit differs, the Trap row names the conversion.
24. phase-03: the extrato is single-currency per Creator. Mixed rows force per-row currency through every Creator-scoped read.
25. phase-03: cross-Creator sum inventory is `tx_rollup` and `stats_employees` plus the step 10 test. Another mixed sum joins the subtotal contract.
26. phase-03: `revenue_tick` is a no-op before step 10. If Phase 2 records a sales read, it counts Seen codes.
27. phase-03: dedup through `reserve_proven` under `_jobs_lock`. If the owner wants this for every Platform, scope grows.
28. phase-03: exact `/img` media hosts; the Verdict fake only as far as `same` rows need; brand logo; `profileHost` `privacy.com.br`; English `sessionPrompt`; parity doc path. Each falls to capture evidence or an owner licence answer.
29. phase-01: placeholders under a "no creator linked yet" hint, not NoCreators. If the owner wants the panel, the pages are first seen in Phase 3.
30. phase-01: nav is deep-link only until Phase 3 (ruling). Owner acceptance of an earlier slot would draw it.
31. phase-01: route-word slugs with OnlyFans-counterpart grants. These fall to an owner rename or the Tracer facts.
32. phase-01: copied (not parameterised) frame, route, doc, pick and check modules. Extract once the Fansly thread ends.
33. phase-01: variant rows skipped for tooling. If the owner wants phone menus, a viewport verb story is added.
34. phase-01: `?v=` bundle-hash fallback. If logged-in assets have no `?v=`, another build marker is needed.
35. phase-01: CAPTURE_LOG and Tracer facts locations, Mock port 3092. These fall to Phase 2 claiming them or a port registry.
36. phase-01: owner-question defaults (icons not shipped, empty States above the floor, creator-only). Any owner answer overturns them.
37. phase-01: On-open fakes use the JS-expected shape, else `200 {}`. A recorded reply shape replaces it.
38. phase-01: stories 23 and 25–36 wait for the tracer go. If the owner wants the app shell on fixtures first, they move earlier.

## Needs the human

- phase-01: none open (D3, D4 resolved by rulings).
- phase-02: none open (B2+D1 resolved by ruling).
- phase-03: none.
- Non-blocking owner policies, each with a default already taken: font/icon licence OK (default not shipped, phase-01 story 22, LAUNCH.md q2), FX and BRL spend-threshold policy (default: no bump, non-USD Seen, phase-03), issue 09's roster demand and automation terms (default: the owner's build brief plus the handed-over logins are the go for sandbox work).

## Outside blockers

- **PR #1468** (Fanvue rig fields, unmerged): phase-01 stories 4 and 5, and through story 5 every Mirror capture (pass A, pass B, the sitting) and all that follows the tracer go. Blocks nothing in phase-02 or phase-03.
- **Creator verification** (up to 48 h): phase-01 pass B, the fill items the site refuses, stories 12 and 14–16, and everything after the tracer go (21–23, 25–37); phase-02 operations the site refuses before it (parked `deferred`, re-taken after); phase-03 step 10. Does not block phase-01 pass A, phase-02 sign-in, auth or the lifetime probe, or phase-03 steps 6–9.
- **Fan top-up credit** (~$9 LTC, not credited): phase-03 step 10 only (stories 24–27, 31; 28–30 when triggered), and any phase-02 operation that needs funds (`deferred`). Phases 1–2 are otherwise unaffected.

## Fable gate
F1 2026-11-30 → continue, trimmed. Build now: 01 (On-open guarded by site key, not a per-site table; id format class in key-shape log), 02, 06, 27, 28. Parked till PR #1468 + tracer A: 03, 07, 08. Labels: 02 → fable, 27 → codex. Likeliest wrong contract: id shape 37→38→46,55 (generator rejects non-numeric accountId; Fanvue hit uuid ids).
