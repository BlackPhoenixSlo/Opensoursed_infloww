# Release 2 gate — carve drill on container Boxes (AE box)

> **Scaled run, single box** — both Boxes, MinIO, FakeOF and the Witness journal are containers / host processes on the AE KVM 8 beside live AE, every container under one 12 GB / 4 CPU aso.slice cap (R12). Every number below is single-box and contended. What one box cannot prove is listed at the end.

- Run: 2026-11-29 12:58–15:41 UTC · commit `617c91828` · tool `deploy/fleet/carve_gate.py`
- Boxes: oi87-b1, oi87-b2 (throwaway list `aso-95/bin/boxes.toml: today = the AE box ip/hostname/site, refused`, today's Box refused)
- Held load: calibrate.sh ladder --one-agency --chatters=50 --models=15 --dpm=5 at CAL_SCALE=small (relay --network none, 2 CPU/3 GB in aso.slice), re-run back to back beside every carve: contention next to the carve, not load inside the carved Cell (that Cell carries the drill's own standin pump + sibling sender); mutants ran without it
- Evidence: `.scratch/agency-scale-out/evidence/95/box/ev`

## Gate

| line | status | value | source |
|---|---|---|---|
| 10/10 carves green on every check; one red vetoes | proved | 10/10 green of 10 wanted | checks.json per carve |
| 0 duplicate sends | proved | 10/10 carves | no_duplicate_sends, handoff_once, unconfirmed_send_held |
| 0 acts as a non-owned Creator | proved | 10/10 carves | old_half_not_owner, due_job_not_claimed, original_egress_closed, fence_closes_original, epoch_closes_original |
| each half sends | proved | 10/10 carves | one_send_per_half, cutover_live, sibling_sends_through_carve |
| totals equal | proved | 10/10 carves | agency_totals_equal, prune_own_equal, half_scan |
| Witness resumes after crashes at stage, fence, release and prune | proved | 10/10 carves | abort_restores, fence_closes_original, cutover_live, prune_kill_resume |
| grey p95 ≤120 s | proved | nearest-rank p95 68.5 s over 10 carves: 66.9, 67.0, 67.1, 68.3, 66.6, 67.1, 68.5, 67.1, 66.7, 67.4 | journal done.grey_s (m) |
| held load (--scale=small) beside every carve | red | 0/10 carves had measured deliveries during one uninterrupted load attempt from before the drill to its end; not in carve-01, carve-02, carve-03, carve-04, carve-05, carve-06, carve-07b, carve-08, carve-09, carve-10 | runs.json held_load, load_spans_drill, load_observed |
| all five mutants red | proved | 5/5 caught on their own check | carve-in-containers.sh --break exit 0 = own check red, no setup_* red |
| no Telegram/LLM/proxy keys in the host relay's env, nothing left running | red | relay env Telegram/LLM/proxy keys: none; leftover containers after: none; inventory unverified: carve-01, carve-02, carve-03, carve-04, carve-05, carve-06, carve-07, carve-07b, carve-07r, carve-08, carve-09, carve-10, mut-no-executor-filter, mut-no-read-intersect, mut-no-source-epoch-bump, mut-no-source-fence, mut-sessions-only | /proc environ key names, runs.json |
| ≤2 void runs (rail trip / shim refusal), rerun | proved | 2 void: carve-07, carve-07r | runs.json rc null or aso-shim refusal in drill.log |

Held proof requires `--load-events` pointing to the load command’s `e2e.jsonl`. At least one message must be sent and delivered during the carve, with no gap over 60 seconds between deliveries or at the carve boundaries.

## Carves

| run | exit | checks | red | grey s (m) | wall s (m) | held load runs |
|---|---|---|---|---|---|---|
| carve-01 | 0 | 33 | none | 66.9 | 383 | 5 |
| carve-02 | 0 | 33 | none | 67.0 | 351 | 5 |
| carve-03 | 0 | 33 | none | 67.1 | 356 | 4 |
| carve-04 | 0 | 33 | none | 68.3 | 361 | 5 |
| carve-05 | 0 | 33 | none | 66.6 | 356 | 5 |
| carve-06 | 0 | 33 | none | 67.1 | 356 | 4 |
| carve-07b | 0 | 33 | none | 68.5 | 356 | 4 |
| carve-08 | 0 | 33 | none | 67.1 | 361 | 5 |
| carve-09 | 0 | 33 | none | 66.7 | 356 | 5 |
| carve-10 | 0 | 33 | none | 67.4 | 386 | 5 |

## Mutants

| mutant | run | own check | caught | why not |
|---|---|---|---|---|
| sessions-only | mut-sessions-only | verify_red | yes |  |
| no-source-epoch-bump | mut-no-source-epoch-bump | epoch_closes_original | yes |  |
| no-source-fence | mut-no-source-fence | original_egress_closed | yes |  |
| no-executor-filter | mut-no-executor-filter | due_job_not_claimed | yes |  |
| no-read-intersect | mut-no-read-intersect | agency_totals_equal | yes |  |

## Live-safety monitor

aso-box-run samples every 15 s; trip at load1 >5, the site >2 s twice, relay CPU >150 %, MemAvailable <6 GB, io some >40, disk <60 GB.

| log | samples | max load1 | max site s | max relay CPU % | min MemAvailable GB | max io some10 | min disk free GB | trips |
|---|---|---|---|---|---|---|---|---|
| carve-01-tooling | 1 | 2.21 | 0.0335 | 11.54 | 28.69 | 7.12 | 273.8 | none |
| carve-01 | 23 | 4.72 | 0.05827 | 79.81 | 27.72 | 18.75 | 257.6 | none |
| carve-02 | 22 | 2.59 | 0.04798 | 45.33 | 24.7 | 10.66 | 271.6 | none |
| carve-03 | 22 | 2.76 | 0.05667 | 49.08 | 27.55 | 2.38 | 271.6 | none |
| carve-04 | 23 | 2.96 | 0.05384 | 54.27 | 27.47 | 3.07 | 271.6 | none |
| carve-05 | 22 | 2.2 | 0.1635 | 19.82 | 27.65 | 2.59 | 271.5 | none |
| carve-06 | 22 | 2.4 | 0.1297 | 26.59 | 27.46 | 4.5 | 271.5 | none |
| carve-07 | 23 | 4.06 | 0.05558 | 112.5 | 27.21 | 15.57 | 271.5 | ABORT container 15e83d6c00cc outside aso.slice, container 15e83d6c00cc outside aso.slice |
| carve-07b | 23 | 2.47 | 0.07933 | 53.82 | 27.22 | 6.72 | 271.3 | none |
| carve-07r | 1 | 2.15 | 0.03508 | 2.01 | 28.45 | 7.9 | 273.1 | none |
| carve-08 | 23 | 2.93 | 0.05799 | 101.2 | 26.97 | 13.91 | 271.3 | none |
| carve-09 | 22 | 2.33 | 0.1607 | 21.47 | 27.25 | 2.23 | 271.3 | none |
| carve-10 | 23 | 4.51 | 0.06216 | 82.75 | 27.05 | 17.11 | 254.2 | none |
| mut-no-executor-filter | 19 | 1.88 | 0.04573 | 43.86 | 27.46 | 2.64 | 271.3 | none |
| mut-no-read-intersect | 19 | 1.22 | 0.04795 | 8.12 | 27.46 | 2.68 | 271.3 | none |
| mut-no-source-epoch-bump | 19 | 2.18 | 0.03985 | 19 | 27.32 | 3.96 | 271.3 | none |
| mut-no-source-fence | 19 | 2.64 | 0.04389 | 8.68 | 27.7 | 4.41 | 271.9 | none |
| mut-sessions-only | 8 | 2.37 | 0.03979 | 15.96 | 27.58 | 33.16 | 271.4 | none |
| prep-boximage | 4 | 1.97 | 0.03922 | 19.99 | 28.96 | 7.94 | 273.9 | none |
| prep-images | 3 | 2.44 | 0.05598 | 4.94 | 29.04 | 2.44 | 276.2 | none |

## What this run does not prove

- one kernel, disk and network for both Boxes and the Witness: no cross-box latency, no WAN between real hosts
- contended with live AE on the same box and under one 12 GB / 4 CPU aso.slice cap: grey times are a single-box floor, not a Box's ceiling
- the carved Cell's relay is the drill's standin (real relay only for the not-owner / totals checks, on host loopback): Readiness and grey time hold no real session login
- FakeOF, not OnlyFans: 0 real Creator sessions, 0 real fans
- power Fence is the Cell fence plus the stub: no real power loss, no provider faults
