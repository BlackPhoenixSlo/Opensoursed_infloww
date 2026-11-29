# Phase 3 recovery benchmark — scaled run (containers on the AE box)

> **Scaled run, single box** — every Box and the Witness is a container on the AE box beside live AE, all under one 12 GB / 4 CPU aso.slice cap (R12). What one box cannot prove is listed at the end.

- Run: 2026-11-29 10:53Z · commit `7b336197d127` · tool `deploy/fleet/benchmark.py`
- Boxes: oi52-box, oi54-b1, oi54-b2, oi56-b1, oi56-b2, oi58-box (throwaway list `list.toml`)
- Evidence: `.scratch/agency-scale-out/evidence/65/box/ev`

| drill | exit | minutes |
|---|---|---|
| move | stale or unverified evidence | 0.0 |
| failover | stale or unverified evidence | 0.0 |
| control | stale or unverified evidence | 0.0 |
| witness | stale or unverified evidence | 0.0 |
| upgrade | stale or unverified evidence | 0.0 |

## Story 30

0 proved · 0 red · 16 not proved

| line | result | value / why | source |
|---|---|---|---|
| 10 moves: grey p95 ≤90 s | not proved | stale or unverified evidence | — |
| hashes 10/10 | not proved | stale or unverified evidence | — |
| 0 lost, 0 duplicates | not proved | stale or unverified evidence | — |
| one sibling Cell on the source Box stays live through each move | not proved | stale or unverified evidence | — |
| busiest Box killed and back ≤10 min after the Fence | not proved | stale or unverified evidence | — |
| 15 min after the failover: inbox p95 ≤1 s | not proved | no measured soak hold | — |
| CPU ≤70% | not proved | no measured soak hold | — |
| RAM ≥25% free | not proved | no measured soak hold | — |
| steal p95 <10% | not proved | no measured soak hold | — |
| disk free ≥30% + 2× largest DB through the 15 min | not proved | no measured soak hold | — |
| Control cell killed and back ≤10 min after the Fence | not proved | stale or unverified evidence | — |
| Witness crashed after every move step | not proved | stale or unverified evidence | — |
| Witness crashed after every failover step | not proved | the container drill kills fleet.py only after `down`; per-step resume is test_failover pytest | — |
| a front Box killed through the public hostname | not proved | stale or unverified evidence | — |
| dead Box paged at 2 min with the exact command, again at 15 min | not proved | stale or unverified evidence | — |
| N/N+1 smoke after each step | not proved | stale or unverified evidence | — |

## Timings: kill → page → operator start → Fence confirmed → ready → first good backup

**busiest Box (failover drill)**

| stage | at (s after kill) | since previous stage (s) | label | note |
|---|---|---|---|---|
| kill | — | — | not proved |  |
| page | — | — | not proved | no witness evidence |
| operator start | — | — | not proved | the drill starts `fleet.py failover` at once: no human, no wait for the page |
| Fence confirmed | — | — | not proved | Hostinger stub |
| ready | — | — | not proved |  |
| first good backup | — | — | not proved | drills run no backup after ready; Cells cron backs up every 5 min (inferred ≤5 min + one run) |

**Control cell (control drill)**

| stage | at (s after kill) | since previous stage (s) | label | note |
|---|---|---|---|---|
| kill | — | — | not proved |  |
| page | — | — | not proved | no witness evidence |
| operator start | — | — | not proved | the drill starts `fleet.py failover` at once: no human, no wait for the page |
| Fence confirmed | — | — | not proved | Hostinger stub |
| ready | — | — | not proved |  |
| first good backup | — | — | not proved | drills run no backup after ready; Cells cron backs up every 5 min (inferred ≤5 min + one run) |

## Data lost per class

| class | moves | busiest Box failover | Control failover |
|---|---|---|---|
| Own data | not proved | not proved | not proved |
| sessions | not proved | not proved | not proved |
| media | not proved | not proved | not proved |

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
