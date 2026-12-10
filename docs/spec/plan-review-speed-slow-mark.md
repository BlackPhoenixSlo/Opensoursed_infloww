# Plan review: speed-aware Quality mark and cross-Cell holds

Reviews `.scratch/speed-slow-mark/plan.md` and its two specs, `docs/spec/phase-01-speed-slow-mark.md` and `docs/spec/phase-02-cross-cell-holds.md`, on 2026-12-09.

Inputs: codex blind + draft review per spec (each spec's `## Review`); one six-hats report on the plan and both specs; coordinator positions on the six-hats bullets (holder rule decided by the coordinator: every bound Creator counts, decision 16 amended).

Spec-level bullets are reconciled in each spec's `## Review` › `### Six hats`. This file holds the set-level lines.

## Workstreams

| Wave | Phase | Spec | Depends on |
|---|---|---|---|
| 1 | 01 Quality mark end to end (dead, rotating, slow) | `docs/spec/phase-01-speed-slow-mark.md` | none |
| 2 | 02 Cross-Cell holds at pick time | `docs/spec/phase-02-cross-cell-holds.md` | Phase 01 (exclusion seam: Phase 02 extends `excluded_labels()` only; lands second on `rebalance_loop`) |

Phase 01 is built as three tracer-bullet slices in one PR: (a) probe core in `service/speed_probe.py` + sweep + digest, (b) marks + picks, (c) Quality move (Phase 01 Further Notes "Ticket slices"). Phase 02 ships as one PR containing tickets 06–08, after Phase 01 merges: 06 never merges without 07 (07 writes holds on loop start and every 600 s; without it a quiet Cell's file ages past 24 h and its holds vanish).

## Adversary

- `docs/spec/phase-01-speed-slow-mark.md` — codex (gpt, reasoning high, blind + draft): accept 14 · partial 7 · reject 4 · needs-human 0. Six-hats: accept 7 · partial 6 · reject 0.
- `docs/spec/phase-02-cross-cell-holds.md` — codex (gpt-6.2-sol, effort high, blind + draft): accept 12 · partial 4 · reject 2 · needs-human 0 (holder rule raised in both calls, resolved by the coordinator). Six-hats: accept 4 · partial 1 · reject 1.
- Fable plan gate F1 (2026-12-09): **redirect**; all 8 objections accepted by the coordinator; per-item lines in each spec's `### Fable plan gate` and in `## Review` below.

## Six hats

- **White 1** — phases cut as marks/picks/moves then holds; both edit `rebalance_loop`, Phase 02 restructures it into a 600 s holds tick — **accept**: Phase 02 in wave 2 after Phase 01; merged-loop case at interval 600 and 0 added to Phase 02 Testing.
- **Blue 2** (process part) — write the duplication paragraph, then run the Fable plan check — **accept**: paragraph is in Phase 01 Further Notes; the Fable check is the coordinator's next step (spec-auto 4b), run on these specs as amended here.
- **Blue 3** — ship the phases separately, Phase 2 after Phase 1, with a merged-loop test — **accept**: two PRs, wave order above, test in Phase 02.
- **Black 3** (set part) — the two `rebalance_loop` edits were only an "integration constraint" — **accept**: covered by the Phase 01 next-tick case and the Phase 02 merged-loop case; Phase 02 lands second.
- **Green 3** (set view) — YAGNI candidates across both specs — **partial**: the costliest, the 600 s holds tick, is kept (holds expire otherwise at interval 0 or above 24 h); shared-failure guard, `watch.py` regexes, Control mount, custom/legacy holds kept; picks ignoring marks at interval 0 kept after a rung 4/5 re-check. Nothing cut; reasons per item in each spec's Six hats.
- **Recommendation** — go ahead, split Phase 1 so marks/picks ship before the Quality move, settle AE duplication and the rotation gap first — **partial**: rotation gap and AE duplication settled in writing (Phase 01); Phase 1 split into ordered slices of one PR, not separate ships, because the feature ships ON and the plan requires moves (rung 2).

## Cut (YAGNI)

Both specs' Out of Scope plus the six-hats cuts, deduplicated:
- Moving a Creator already on a collided IP: the nightly `proxy_collisions` job owns it (plan).
- Cross-host / cross-Box holds and holds on non-fleet stacks (public, Twin, legacy AE relay): need a network channel; the nightly job covers them (plan, decision 15).
- A Box-wide reservation making concurrent picks exclusive: decision 15 fixes the snapshot mechanism; the seconds-wide race is accepted.
- Exit-IP identity for holds (two entries, one exit IP): decision 15 (amended F1) keys by the Pool label identity; the nightly job's host:port check remains.
- Persisting streaks or the previous exit across a restart: costs at most one pass / one comparison (plan; Phase 01 ASSUMPTION).
- Sharing Quality marks or Speed readings between Cells (six-hats Green 2): a second Box protocol; per-Cell cost accepted with numbers (Phase 01 Further Notes). AE is outside this ship.
- Dead only after two passes (six-hats Green 2): a dead mark only excludes and clears on the next clean probe; transport-only errors plus the shared-failure guard already remove the false-dead cases.
- Moving Creators off a dead-marked bound proxy: decision 14, the failover owns outages.
- Ranking pick candidates by measured speed: ADR 0098 (about 140 probes a pass).
- Holding the Quality move back until the post-deploy premise check (six-hats Green 1): plan decisions 7/14 require moves; the check stays a post-deploy read.
- UI surface, holds telemetry, holds in the sweep digest: the plan asks for none; another agent owns `summarize.py` beyond one regex.
- Sweep and ops items (collision launcher, billing/expiry, pool count line): another agent owns them.
- A `deploy/fleet` change for Phase 01: move-off modes already zero `PROXY_REBALANCE_INTERVAL_S`.
- Holds in `sync_pool`'s startup orphan rebinds: rare; the nightly job covers them.
- Freeing a dead-session Creator's IP; a deactivation-driven holds rewrite: every bound Creator counts (decision 16 amended).
- Per-account identity in the holds file; HMAC or salted keys: over-exclusion is harmless; proxies.json sits in clear on the same Box.
- Deleting stale holds files; a configurable staleness window or holds tick: the 24 h mtime rule suffices.
- An ADR for decision 15: reversible by unsetting one env value.
- AE deploy: AE stays out of deploy-all (plan, repo CLAUDE.md).

## Not yet specified

Each plan line checked against the specs:
- L3 ship to private main + default deploy-all targets → Phase 01 Acceptance manual line; the ship itself is the run's, not a spec's.
- Decisions 1–14, 17 → Phase 01 (stories 5–50, Implementation Decisions); scope add item 3 "between probes" → Phase 01 story 10 (added this review).
- Decisions 15–16 (+17) → Phase 02 (stories 1–30); disabled-Creator rule → Phase 02 story 10.
- L37 tests → Phase 01 seams 1–5, Phase 02 Testing.
- Out of scope L40 → both specs' Out of Scope.

Gaps: none open (CONTEXT.md Quality mark and ADR 0098 amended by the coordinator, 4b318480e9).

## Open questions

Every ASSUMPTION across the specs, sharpest first, with what falls if it is wrong.
1. Rotation between probes is an in-memory hashed comparison, cleared by the next clean probe (P01). Wrong → a proxy whose exit switches every few hours is marked for one pass and never moves; OF sees a moving IP.
2. An `http_<status>` from Cloudflare is no evidence; every other exception marks `dead` (P01). Wrong → either a route that only answers with statuses stays pickable, or a transient TLS/connect blip excludes a working proxy for 30 min.
3. Shared-failure guard: ≥ 4 finished probes, > half `dead` → no `dead` marks this pass (P01). Wrong → a real mass death of proxies goes unmarked for that pass, or a Cloudflare outage below the threshold dead-marks part of the pool.
4. Marks ignored at `PROXY_REBALANCE_INTERVAL_S=0` (P01). Wrong → a live stack running with moves off gets no steering from marks.
5. Streak counts mixed rotating/slow passes; clean/dead resets; `cap`/skip leaves it (P01). Wrong → moves fire too early (owner wants same kind twice) or too late (unprobed pass should break the run).
6. Per-Cell duplicate probing on AE (GUESS ≈ 140 probes / 140 MB per pass, ≈ 6.7 GB a day) is acceptable and disagreements last ≤ one pass (P01). Wrong → metered proxy bandwidth cost, or a measured bad bind from disagreeing marks.
7. Deactivated Creators hold an idle IP each; AE has spare (P02). Wrong → a Box runs out of unheld free proxies.
8. Holds written on a fixed 600 s tick regardless of rebalance period (P02). Wrong → owner wanted holds to follow the rebalance period exactly.
9. Move-target probe budget is 3 per `failover_pool` call, not per Creator (P01). Wrong → fewer Creators move per pass than the owner expects.
10. Move-target probes share the pass's 120 s deadline (P01). Wrong → measured capped passes block moves.
11. Move-target readings set/clear marks (P01). Wrong → target probes should be advisory only.
12. Deactivated Creators stay on a rotating/slow proxy and don't trigger a move (P01). Wrong → owner wants them moved with the others.
13. Quality move does not block the next rebalance; `held_ids` prevents churn (P01). Wrong → measured churn right after a Quality move.
14. Kill switch leaves marks in the file (P01). Wrong → owner wants the switch to clear them.
15. `PROXY_SLOW_INTERVAL_S` ≤ 0 / unparsable = 1800, floor 600, never an off switch (P01). Wrong → owner expects 0 = off like the rebalance knob.
16. Legacy session-only binding changes publish on the next holds tick (P02). Wrong → a seconds-wide window matters for legacy entries.
17. Control Cells get the holds mount (P02). Wrong → Control must stay read-only on the Box.
18. Phase 01 as three slices in one PR (P01, coordinator). Wrong → review asks for the Quality move in a later PR.
19. Idle rotation order: never-probed, oldest, registry order (P01). Wrong → coverage shows some idle proxy never probed.
20. Relay probe uses a plain curl_cffi Session, no impersonation (P01). Wrong → Cloudflare starts refusing it (now no evidence, so marks just stop).
21. Digest `marked=N` counts any kind incl. idle sample rows; Quality move lines counted as rebalance info; `watch.py` regexes extended (P01). Wrong → owner wants kinds broken out or Quality moves to raise the verdict.
22. First pass on the first rebalance tick after boot (P01). Wrong → owner wants a full-interval boot delay.
23. `quality_since` resets only on kind change (P01). Wrong → owner wants a stamp per kind.
24. Glossary/ADR amendments come from the coordinator's step (P01). Wrong → they join Phase 01's Owns (see Not yet specified).
25. `write_holds` registered in server.py (P02). Wrong → review prefers self-registration.
26. No ADR for decision 15 (P02). Wrong → it amends ADR 0030/0078/0098's stance on pick inputs.
27. Herd guard has no minimum probe count; the pass cap of 3 counts sources that moved, in registry order (P01, F1). Wrong → a small pool's genuinely slow proxies stay put, or more or fewer moves per pass than wanted.
28. The failover retry demotes only `excluded_labels()` (marks, holds), never down or herd-guarded labels (P01, F1). Wrong → a pool-wide outage still strands Creators.

## Needs the human

- Phase 01: none.
- Phase 02: none (holder rule resolved by the coordinator 2026-12-09: every bound Creator counts).
- Post-deploy reads (not blocking; need prod, which this run may not read; from Fable F1's next check): on AE, per Cell and tier, the count of unheld free Pool proxies (read-only, proxies.json + the holds dir) once Phase 02 ships; and whether AE pool entries share a host:port under different users (gateway-style), which F1's key change already makes safe.

## Review
- F1 **accept** — 06 could merge without 07, letting a quiet Cell's holds age past 24 h: Workstreams ship Phase 02 as one PR with 06–08.
- F1 **accept** — Fable's next check (AE per-tier unheld-free count, host:port uniqueness) needs prod reads this run may not do: both added to Needs the human as post-deploy reads; the key change (Phase 02 Review) removes the uniqueness risk.
