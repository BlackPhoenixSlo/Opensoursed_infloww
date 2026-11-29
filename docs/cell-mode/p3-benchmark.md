# Phase 3 recovery benchmark — scaled run (containers on the AE box)

> **Scaled run, single box** — every Box and the Witness is a container on the AE box beside live AE, all under one 12 GB / 4 CPU aso.slice cap (R12). What one box cannot prove is listed at the end.

- Run: 2026-11-29 10:53Z · commit `7b336197d127` · tool `deploy/fleet/benchmark.py`
- Boxes: oi52-box, oi54-b1, oi54-b2, oi56-b1, oi56-b2, oi58-box (throwaway list `list.toml`)
- Evidence: `.scratch/agency-scale-out/evidence/65/box/ev`

| drill | exit | minutes |
|---|---|---|
| move | 0 | 9.6 |
| failover | 0 | 3.0 |
| control | 0 | 2.0 |
| witness | 0 | 0.8 |
| upgrade | 0 | 13.8 |

## Story 30

10 proved · 0 red · 6 not proved

| line | result | value / why | source |
|---|---|---|---|
| 10 moves: grey p95 ≤90 s | proved | p95 16.0 s over 10 timed moves (16, 13, 13, 13, 13, 13, 13, 13, 13, 13) | move |
| hashes 10/10 | proved | 11/11 finished moves: copy digest = hash digest | move journals |
| 0 lost, 0 duplicates | proved | lost 0 (byte-identical copies); duplicates 0 (source makes no FakeOF call after the epoch write) | move |
| one sibling Cell on the source Box stays live through each move | proved | s03 live while s02 moved 11×; grey p95 16.0 s | move/sibling.json (ticket 53) |
| busiest Box killed and back ≤10 min after the Fence | proved | 3 Cells restored in parallel; Fence confirmed → ready max 49.904 s (s02 49.017, s03 49.456, s04 49.904) | failover |
| 15 min after the failover: inbox p95 ≤1 s | not proved | owner inbox p95 311.5 ms, route p95 7.1 ms (GET /admin/chats/recent, top hold); limit 1000 ms; ramp/hold ladder only (calibrate refuses --soak beside live accounts) on a standalone calibrate Cell at --scale=small beside the drills, not the restored Cell; contended with live AE; held 0 s of 900 s (R12 15-min load cap) | soak |
| CPU ≤70% | not proved | relay 81.2 % of one core = 27 % of its 3-CPU cap; host non-idle p95 1.6/8 vCPU = 20 % (whole calibrate run); limit 70 %; ramp/hold ladder only (calibrate refuses --soak beside live accounts) on a standalone calibrate Cell at --scale=small beside the drills, not the restored Cell; contended with live AE; held 0 s of 900 s (R12 15-min load cap) | soak |
| RAM ≥25% free | not proved | host MemAvailable min 28.4 of 31 GB = 92 % free over 10 monitor samples; limit ≥25 % free; ramp/hold ladder only (calibrate refuses --soak beside live accounts) on a standalone calibrate Cell at --scale=small beside the drills, not the restored Cell; contended with live AE; held 0 s of 900 s (R12 15-min load cap) | soak |
| steal p95 <10% | not proved | host steal p95 1.7 % over the calibrate stages (host.csv); limit <10 %; ramp/hold ladder only (calibrate refuses --soak beside live accounts) on a standalone calibrate Cell at --scale=small beside the drills, not the restored Cell; contended with live AE; held 0 s of 900 s (R12 15-min load cap) | soak |
| disk free ≥30% + 2× largest DB through the 15 min | not proved | free min 268 GB over 10 monitor samples; need 30 % of 387 GB + 2× 9.2 GB largest DB = 134 GB; ramp/hold ladder only (calibrate refuses --soak beside live accounts) on a standalone calibrate Cell at --scale=small beside the drills, not the restored Cell; contended with live AE; held 0 s of 900 s (R12 15-min load cap) | soak |
| Control cell killed and back ≤10 min after the Fence | proved | Fence confirmed → ready 21.544 s; kill → ready 42.4 s; data Cell kept serving (42 pings) | control |
| Witness crashed after every move step, incl. after an external write and before its journal line | proved | 37 processes killed before/after each step; abort probes past the boundary refused | move |
| Witness crashed after every failover step | not proved | the container drill kills fleet.py only after `down`; per-step resume is test_failover pytest | — |
| a front Box killed through the public hostname | proved | public hostname answered 200 with one front Box killed | witness |
| dead Box paged at 2 min with the exact command, again at 15 min | proved | 3/3 pager checks (recording notifier only) | witness |
| N/N+1 smoke after each step | proved | 21/21 checks | upgrade |

## Timings: kill → page → operator start → Fence confirmed → ready → first good backup

**busiest Box (failover drill)**

| stage | at (s after kill) | since previous stage (s) | label | note |
|---|---|---|---|---|
| kill | 0.0 | — | measured |  |
| page | 120.0 | 120.0 | inferred | dead-Box rule fires at 2 min (witness drill, tick clock) |
| operator start | 1.4 | 1.4 | measured | the drill starts `fleet.py failover` at once: no human, no wait for the page |
| Fence confirmed | 22.4 | 21.0 | measured | Hostinger stub |
| ready | 72.3 | 49.9 | measured | slowest Cell s04; includes the drill's refusal rounds (hash, epoch, bucket, stale) before the accepted restore |
| first good backup | — | — | not proved | drills run no backup after ready; Cells cron backs up every 5 min (inferred ≤5 min + one run) |

**Control cell (control drill)**

| stage | at (s after kill) | since previous stage (s) | label | note |
|---|---|---|---|---|
| kill | 0.0 | — | measured |  |
| page | 120.0 | 120.0 | inferred | dead-Box rule fires at 2 min (witness drill, tick clock) |
| operator start | 1.0 | 1.0 | measured | the drill starts `fleet.py failover` at once: no human, no wait for the page |
| Fence confirmed | 21.1 | 20.1 | measured | Hostinger stub |
| ready | 42.4 | 21.3 | measured | Control cell, standin Readiness |
| first good backup | — | — | not proved | drills run no backup after ready; Cells cron backs up every 5 min (inferred ≤5 min + one run) |

## Data lost per class

| class | moves | busiest Box failover | Control failover |
|---|---|---|---|
| Own data | 0 (byte-identical: data/, service/, .env hashed) (measured) | 0 messages below the count read just before the kill across 3 Cells (s02 157→163, s03 143→149, s04 129→135); `--accept-stale` copy, writes between that read and the kill not counted (measured) | not proved: backup taken right before the kill; restored rows not compared |
| sessions | 0 (byte-identical: data/, service/, .env hashed) (measured) | not proved: restic small-file snapshot restored, not compared | not proved |
| media | 0 (byte-identical: data/, service/, .env hashed) (measured) | not proved: media snapshot restored, not compared | not proved |

## Live-safety monitor

aso-box-run samples every 15 s; trip at load1 >5, the site >2 s twice, relay CPU >150 %, MemAvailable <6 GB, io some >40, disk <60 GB.

| log | samples | max load1 | max site s | max relay CPU % | min MemAvailable GB | max io some10 | min disk free GB | trips |
|---|---|---|---|---|---|---|---|---|
| drill-b-control | 8 | 3.13 | 0.0406 | 13.63 | 28.2 | 29.42 | 269.1 | none |
| drill-b-failover | 12 | 1.85 | 0.04941 | 18.7 | 27.68 | 2.01 | 289.6 | none |
| drill-b-move | 36 | 4.3 | 0.1591 | 61.64 | 27.57 | 28.08 | 270.8 | none |
| drill-b-upgrade | 52 | 1.57 | 0.05471 | 28.49 | 27.34 | 1.54 | 289.6 | none |
| drill-b-witness | 3 | 1.03 | 0.03888 | 11.74 | 28.16 | 2.55 | 290.3 | none |
| soak | 10 | 3.15 | 0.04713 | 6.1 | 28.37 | 3.62 | 267.7 | none |

## What this run does not prove

- one kernel, disk and network for every Box: no cross-box latency, no WAN or WireGuard between real hosts
- no real power loss: the Fence is the Hostinger stub
- no provider independence and no provider faults
- contended with live AE on the same box: every number is a floor, not a Box's ceiling
- Box count scaled down to each drill's 1–2 Boxes under the 12 GB / 4 CPU aso.slice cap, not 8–11
- Readiness is a standin: no real session login in any ready number
- Witness pager uses a recording notifier on a tick clock (Telegram keys stripped); the front Box hostname is a drill hostname, not the public one
- soak runs on a standalone calibrate Cell at --scale=small with a synthetic seed, ≤15 min, not on the restored Cell
- control drill runs its Box half only: the loop half (host relays behind a 127.0.0.1-published Caddy) needs a published port R12 forbids on drill networks; it stays proved in containers (ticket 64)
