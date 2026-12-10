# Phase 02 — Cross-Cell holds at pick time

**Objective.** When `PROXY_HOLDS_DIR` is set, a Cell relay treats a Pool proxy whose hold key (its Pool label identity) another Cell relay on the same Box holds for any bound Creator as excluded: a fresh attach binds one only when no unheld candidate is left (the picker's existing all-bad fallback, ADR 0030), a Quality move and the rebalance never target one, and an outage failover targets one only on its fail-open retry when nothing unheld answers (Phase 01's retry, which demotes holds with dead marks to `avoid`); unset leaves every pick and the rebalance loop exactly as today.

## Problem Statement

All Cells of one Agency on a Box (AE: 5 Cells, one 77-proxy pool) bind Creators from the same `INFLOWW_PROXIES` list, but each Relay only sees its own `proxies.json`. Its picker ranks candidates by its own load (`_loads` in the proxy registry) and has no idea that Cell s03 already holds an endpoint, so two Cells put two Creators on one exit IP. Today only the nightly `proxy_collisions` job (scripts/proxy-health) finds that, after the fact, by SSH-reading every stack. The owner asked for pick-time avoidance with the smallest reliable mechanism, and whether a Creator disabled in the CRM still counts as a holder (plan, scope add item 4; decisions 15–16).

## Solution

Each Cell relay publishes what it holds in a Box-shared directory, and reads what the others publish whenever it picks.

- A new small module, the **proxy holds** module, writes `<OI_CELL_ID or hostname>.json` into `PROXY_HOLDS_DIR`: the sorted, de-duplicated hold keys (first 16 hex of sha256 of `scheme://user@host:port`, the identity string the Pool label hashes, `service/proxies.py:587-588`; never the password) of every held entry: any bound Creator, deactivated and dead-session included (decision 16 amended), plus legacy session-bound entries. No hosts, ports, users or passwords in the file.
- It is rewritten atomically on every proxies.json egress switch (an `on_switch` listener, so external edits picked up by `poll_external` count too), when the rebalance loop starts and on every holds tick (every 600 s while the directory is set). A change to a legacy session-only binding fires no switch (the switch diff keys on account ids), so it is published on the next holds tick only.
- At pick time proxy health reads every other relay's file in the directory whose mtime is under 24 h, maps the keys back to local Pool proxy labels, and feeds them into Phase 01's exclusion seam: attach and failover get them in `bad` (through `excluded_labels()`), the Quality move in its own `bad` (`proxy_quality`), rebalance in `avoid` (rebalance bails when any pool label is in `bad`); the outage failover's empty-plan retry demotes them to `avoid` with dead marks.
- deploy/fleet renders the mount (`/opt/oi/proxy-holds` on the Box, read-write) and `PROXY_HOLDS_DIR` for every Cell relay, Control and data. Shadow Cells blank it.
- Unset or unusable directory = inert: nothing written, nothing excluded.
- Accepted limits, fixed by the nightly `proxy_collisions` job as today: two Cells that pick the same free proxy before either file is rewritten can still collide (seconds for attach; up to the length of a failover's probe loop, since failover snapshots holds once before probing); two entries that share one exit IP are different keys when their user or endpoint differs (the nightly job still catches a shared host:port); an all-held fresh attach binds a held proxy rather than none, and an outage failover with only held targets answering lands on a held one rather than staying on a down proxy; an existing binding that already collides stays until it is due for failover.

Code judo: the picker (`assign_pool`, `failover_pool`, `rebalance_step`) does not change at all; this Phase only adds labels to sets it already takes.

## User Stories

1. As a chatter on an AE Cell, I want a Creator who logs in or re-attaches without a usable binding to land on a proxy no other Cell uses whenever an unheld candidate answers, so that OnlyFans does not see two of our Creators on one IP.
2. As a chatter, I want a Creator whose proxy goes down, or is moved off a slow or rotating proxy by a Quality move, to land on a proxy no other Cell holds (for an outage failover, whenever an unheld target answers; otherwise a held one rather than the down proxy), so that the fix does not create a collision.
3. As an operator, I want the rebalance never to spread a stacked Creator onto a proxy another Cell holds, so that spreading load does not trade one problem for another.
4. As an operator, I want the rebalance to keep working when some pool proxies are held elsewhere, so that foreign holds never freeze it (they go to `avoid`, not `bad`).
5. As an operator, I want each Cell to publish its holdings when an account binding changes, so that other Cells see a new hold within seconds, not at the next tick.
6. As an operator, I want each Cell to republish every 600 s while the directory is set, so that a hold stays fresh and legacy session-only changes appear within one tick.
7. As an operator, I want a Cell to publish once when its rebalance loop starts, so that a freshly booted or moved Cell is visible without waiting ten minutes.
8. As an operator, I want a Cell whose rebalance is off (`PROXY_REBALANCE_INTERVAL_S=0`) or slower than 600 s to keep publishing every 600 s when `PROXY_HOLDS_DIR` is set, so that its holdings never go stale; with the directory unset the loop behaves exactly as today (returns at once at 0).
9. As an operator, I want external edits to proxies.json (admin tools, the collision job's re-binds) that change an account binding to republish the file, so that the holds follow the registry whoever wrote it.
10. As the owner, I want a Creator disabled in the CRM to still count as holding its IP, because it keeps making OF reads through that proxy (`of_client.py:597`, reads stay open), so another Cell putting a live Creator on the same IP is still a shared IP to OnlyFans (decision 16, amended).
11. As the owner, I want a re-enabled Creator that now collides to be left to the nightly job, so that pick-time avoidance stays simple.
12. As an operator, I want custom (non-pool) and legacy session-bound proxies to count as holdings too, so that a pool pick on Cell B never lands on an endpoint an operator set by hand on Cell A.
13. As the owner, I want the holds file to carry only hashed keys (scheme, user, host and port; never the password), so that no proxy host, port or credential is written outside proxies.json.
14. As an operator, I want a Cell to ignore its own file, so that its own Creators never block its own picks (local load ranking already handles that).
15. As an operator, I want files older than 24 h ignored, so that a Cell that moved to another Box or was removed stops blocking proxies within a day.
16. As an operator, I want a malformed, unreadable or wrong-version file ignored, so that one broken Cell cannot block the whole pool or crash a pick.
17. As an operator, I want an unwritable or missing directory to log a warning and leave picks as today, so that a Box misconfiguration never stops attaches or failovers.
18. As an operator, I want the write to be atomic, so that a reader never sees half a file.
19. As an operator, I want an older snapshot never to overwrite a newer one in the same process, so that a tick racing a bind does not drop the new hold.
20. As an operator, I want a write failure never to raise into a save, a switch listener or a pick, so that holds can never break binding.
21. As an operator, I want an attach to still bind some proxy when every alternative is held elsewhere, so that a Creator is never left without a proxy (the picker's existing fallback ladder).
22. As an operator, I want a Quality move with no unheld, healthy target to move nobody, and an outage failover with no unheld target to take Phase 01's one retry with holds demoted to `avoid`, so that a hold never strands a Creator on a down proxy.
23. As the owner, I want the feature on by itself wherever the directory is configured and inert elsewhere, so that no switch has to be flipped (house rule: needs host config, turns on once configured).
24. As an operator of public, Twin or the legacy AE relay, I want nothing to change on my stack, so that non-fleet relays keep relying on the nightly job.
25. As an operator, I want deploy/fleet to render the mount and env for every Cell relay (Control and data) and never for the app container or non-Cell shards, so that the setting appears only where it works.
26. As an operator, I want shadow Cells to blank `PROXY_HOLDS_DIR`, so that a shadow copy (same `OI_CELL_ID`, same Creators, same Box) never overwrites or adds to the live Cells' holds.
27. As an operator, I want the new Box directory recorded in Cell scope, so that `cell_scope_check` stays green and the next reader knows what the directory is.
28. As the owner, I want the quality-mark kill switch (`PROXY_QUALITY_MARK=0`) to leave holds alone and `PROXY_HOLDS_DIR` unset to be the only off switch for holds, so that each control does one thing (decision 17).
29. As a reviewer, I want the accepted limits (the seconds-wide race, a shared exit IP under different users or endpoints, the all-held attach and outage-failover fallbacks, existing collided bindings) stated, so that nobody mistakes them for bugs.
30. As an operator of a gateway-style provider (one host:port, many users or sessions), I want each user to be its own hold key, so that one Cell's Creator on that gateway does not exclude the whole pool on every other Cell.

## Implementation Decisions

- **Owns.**
  - New service module **proxy holds**: hold key, write, read of foreign keys, mapping keys to local labels. Its only service import is the proxy registry, and it reuses the registry's identity helper and `_ids_on`, so it never reads host or credential fields itself.
  - **Proxy registry**: the `scheme://user@host:port` string `parse_pool` hashes for a Pool label moves into one helper that the label and the hold key both use; labels unchanged.
  - **Proxy health**: a `write_holds` entry point; the foreign-held labels added to `excluded_labels()` (attach and failover get them in `bad`, rebalance in `avoid`, the outage failover's retry demotes them with dead marks) and to the Quality move's `bad` in `proxy_quality`; `marks_live()` gates only the marks part of `excluded_labels()`, never the holds; the rebalance loop's holds cadence.
  - **Server**: registers proxy health's `write_holds` with the registry's `on_switch`, next to the existing `_on_proxy_switched` registration.
  - **deploy/fleet**: fleet's `render_override` (Cell relays only) plus two constants for the Box and in-container directories; shadow's `render_extra` blanks the env.
  - **Cell scope**: the scanner's FILES table and `cell_scope.json` row for the directory, if `cell_scope_check` reports it.
  - Not touched: the proxy registry's picker functions and `sync_pool`, `proxy_collisions`, the sweep digest, the app.
- **Interfaces.**
  - Proxy holds: `hold_key(entry) -> str` (first 16 lowercase hex of sha256 of the registry helper's `scheme://user@host:port`, never the password; none for an entry without host; the same on every Cell for the same entry); `write(data) -> None` (data = a proxies.json dict; reads the dir from env; never raises); `foreign_keys() -> frozenset[str]`; `foreign_labels() -> frozenset[str]` (labels of this relay's pool entries whose key another relay holds; reads the registry only when a foreign key exists).
  - Proxy health: `write_holds(_switched=None) -> None` calls proxy holds' write with the registry's current data (no write-gate lookup: every bound Creator holds). Usable as an `on_switch` listener (takes the switched list, ignores it).
- **Schema.** One file per relay, `<name>.json`, written as a temp file in the same directory then renamed over (a directory mount, unlike the single-file proxies.json mount, allows rename):

  ```json
  {"v": 1, "keys": ["0123456789abcdef", "…"]}
  ```

  `name` = `OI_CELL_ID` when it matches `[A-Za-z0-9_-]{1,64}`, else the container hostname sanitised to that set. Freshness is the file's mtime; no timestamp field.
- **Contracts.**
  - Env read is the literal `os.environ.get("PROXY_HOLDS_DIR")` so the Cell scope scanner sees it.
  - Unset, empty, missing or unwritable directory: write does nothing (warning logged once per process for a failing write); `foreign_keys` is empty when the dir is unreadable (warning logged once). An unwritable but readable dir still yields the other relays' keys.
  - Reader ignores its own file, anything not `*.json`, files with mtime ≥ 24 h, and whole files that cannot be read, fail to parse, are not an object with `v == 1` and a list `keys`, or carry a key that is not 16 hex.
  - A holder is any entry with a bound account id (deactivated and dead-session Creators included) or a legacy `assigned_session` entry with no ids. Pool, custom and legacy entries all count. No account-health lookup.
  - Identity is the Pool label's (`scheme://user@host:port`), not the exit IP: one gateway host:port with many users gives one key per user (a `host:port` key would let one hold exclude the whole gateway pool), and two entries sharing an exit IP under different users or endpoints are not matched (the nightly job's host:port check still catches a shared host:port).
  - One in-process lock covers snapshot + write, so the tick (in a worker thread) and the switch listener (under the registry lock) cannot reorder. The listener runs under the registry's `_lock`; write only calls the lock-free registry read, never a registry writer. The relay runs one uvicorn worker, so an in-process lock is enough.
  - Labels appear in logs only; keys never map back to hosts in any log.
  - Attach keeps its fallback ladder: if every non-bad candidate is gone, it may still bind a foreign-held proxy rather than none (a Cell never reaches the platform direct). A Creator whose current binding is foreign-held keeps it until it is due (ADR 0030); attach never moves a working binding because of holds.
  - The Quality move with no unheld healthy target moves nobody (existing "no target" path). An outage failover with no unheld target takes Phase 01's one retry with `excluded_labels()` (holds included) demoted to `avoid`; targets still pass `verify_pick`.
  - Rebalance gets foreign labels in `avoid` only, so it never bails because of them and never targets one.
  - Holds ignore `PROXY_QUALITY_MARK`; `PROXY_HOLDS_DIR` unset is the only off switch. No `flags_off` entry: a path read is not a truthy knob.
  - Startup: holds do not read the write gate, so the gate's load order and failures do not change what is published.
  - `sync_pool`'s startup orphan rebinds (a pool proxy removed from `INFLOWW_PROXIES`) pick outside the health seam and ignore holds; the nightly job covers them.
  - Mixed-version Box: a relay without this Phase publishes nothing and honours nothing; the others still honour each other.
- **Rebalance loop.** Directory unset: unchanged (returns at once at period 0; sleeps `period` between rebalance passes). Directory set: writes holds before the first sleep, then wakes every 600 s (`HOLDS_TICK_S`), writes holds, and runs the rebalance step and Phase 01's speed pass only when the rebalance period is non-zero and has elapsed since the last pass. Period 0 therefore means holds writes only (no rebalance, no speed pass, per decision 5).
- **Disabled Creators.** Every bound Creator counts, deactivated or dead-session included (coordinator decision 2026-12-09, amending plan decision 16; rung 1: `of_client.py:597` keeps OF GETs open for a deactivated Creator, through its proxy). This is stricter than the nightly job's `OFF_SQL`, which drops off Creators; a stricter pick-time rule only avoids more.
- **fleet render.** In Cell mode, each relay gets `PROXY_HOLDS_DIR: /oi/proxy-holds` in its environment and `- /opt/oi/proxy-holds:/oi/proxy-holds` (read-write) in its volumes, for both roles. Literal values, no `.env` interpolation (no per-Cell value). Docker creates the Box directory on first `up` (compose short-syntax bind; the relay runs as root, so no `install -d` step is needed). Shadow's extra file sets `PROXY_HOLDS_DIR: ""`, as it already blanks the leak settings; it is the later compose file, so the blank wins and the mount stays inert.
- **Cell scope.** Row: `$PROXY_HOLDS_DIR/`, scope `cell_local`, moves false, secret false, why "Box-shared: this Relay writes its own holds file and reads the other Cells' (hashed keys only)".

ASSUMPTION: counting deactivated Creators as holders costs at most one idle IP per deactivated Creator; AE's pool has spare (77 proxies, ≥6 dead, measured 12-09). Overturned if a Box runs out of unheld free proxies because of deactivated holders.

ASSUMPTION: with the directory set, holds are written on a fixed 600 s tick independent of the rebalance period (rung 4: without it a Cell at period 0 or above 24 h lets its live holds expire; rung 5: one constant, same loop). Plan decision 15 says "every rebalance tick"; at the default 600 s period the two coincide. Overturned if the owner wants holds to follow the rebalance period exactly.

ASSUMPTION: proxy health's `write_holds` is registered in server.py, not at module import (rung 3: server.py holds the only `on_switch` registration). The test registers the same function on the listener list, as `test_proxy_failover` does. Overturned if review prefers self-registration.

ASSUMPTION: Control cells get the mount too (rung 2 reading of "every Cell relay"; Control can hold Creators). Overturned if Control must stay read-only on the Box.

ASSUMPTION: legacy session-only binding changes publish on the next holds tick, not at once (rung 5: no change to the registry's switch diff, which Phase 02 does not own). Overturned if a seconds-wide window for legacy entries matters.

## Testing Decisions

Behaviour through public interfaces. Fixtures use `.invalid` hostnames (house `_proxy_health_fixtures._pool`), never real hosts.

- **Proxy holds module**: new plain-script `service/tests/test_proxy_holds.py` (house `_harness` style, run per file), on a temp dir:
  - unset env: no file, empty foreign set.
  - The written file lists the keys of every bound entry, deactivated and dead-session Creators included, keeps legacy session entries, is sorted and unique, and contains none of the fixture hosts, ports, users or passwords.
  - Own file is ignored; a 25 h-old file (`os.utime`) is ignored; malformed JSON, `v: 2`, a parseable object whose `keys` is not a list, an unreadable file (mode 000), and a bad key each void their whole file without voiding the others; no temp files are left behind.
  - Name falls back to the hostname when `OI_CELL_ID` is unset or invalid.
  - Key: one host:port with two users gives two keys; two entries differing only in password give one key; a fixed fixture entry gives a fixed hex (same in any process); existing Pool labels unchanged (`test_proxy_pool`).
  - An unwritable dir logs and does not raise; the same dir, readable and holding a fresh foreign file, still yields that file's keys.
- **Proxy health seam** (same file, reusing `_pool`, `_Watch`, `_fail` from `_proxy_health_fixtures`). Each case first shows b is the pick with no foreign file (baseline), then adds another relay's file holding b and asserts the changed outcome; held labels are never probed (the `_Watch` probe log):
  - `proxy_health.assign_pool` binds c, never b; with c also held and nothing else left, a fresh attach still binds a held proxy; a Creator already bound to b (not due) keeps b.
  - A failed-over a moves its Creators to c, not b; with b the only answering target (every other label held or down, `_Watch` answering), the retry moves them onto b rather than leaving them on down a.
  - The Quality move (Phase 01's entry point, with b answering and probing `ok`) moves onto c, not b; with b the only answering target it moves nobody (no retry); with `PROXY_QUALITY_MARK=0`, holds still exclude b from attach.
  - A hold published from a custom entry on relay A matches the differently labelled pool entry with the same scheme, user, host and port on relay B.
  - `proxy_health.rebalance` still moves a stacked Creator, never onto b, and does not return None just because b is held.
  - With the env unset, b is reachable again.
  - With `write_holds` on the switch listener list, `proxies.assign_account` updates the own file.
  - The rebalance loop, with sleep patched to stop after its third call: writes the file on entry and on each 600 s tick with moves on and with `PROXY_REBALANCE_INTERVAL_S=0` (at 0: no rebalance step and no speed pass called); a Creator unbound between ticks (binding removed) is gone from the file after the next tick. With the env unset and period 0 the loop still returns at once (existing `case_rebalance_loop_off_at_zero`).
  - Merged loop (Phase 01's speed pass + this Phase's holds tick, after both land), sleep patched, `rebalance` and `speed_pass` replaced by recorders, directory set: at `PROXY_REBALANCE_INTERVAL_S=600` every 600 s tick writes holds, then calls `rebalance` with the previous tick's start as `since`, then `speed_pass` (which keeps its own `PROXY_SLOW_INTERVAL_S` gate), in that order; at `PROXY_REBALANCE_INTERVAL_S=0` every tick writes holds and calls neither. With the directory unset at 600 the loop calls `rebalance` then `speed_pass` each period exactly as Phase 01 alone does.
  - Mutation check before PR: with `foreign_labels` stubbed empty, the held-b cases fail.
- **Regression**: existing `test_proxy_failover`, `test_proxy_pool`, `test_proxy_health*` and `test_proxy_live_swap` stay green unchanged (env unset = inert).
- **deploy/fleet** (pytest):
  - `test_placement.py`: `test_cell_env_render_per_role` asserts both lines sit in the relay section of the Control and data overrides and not in the app section.
  - `test_placement.py`: `test_cells_only_add_lines_to_the_no_agency_override_and_env` adds the holds markers to `CELL_KEYS`, so the no-cell render stays byte-identical.
  - `test_shadow.py`: each shadow relay blanks `PROXY_HOLDS_DIR` (prior art: `test_all_shadow_relays_blank_interpolated_leak_settings`).
- **Cell scope**: `scripts/cell_scope_check.py` green.

Prior art: `service/tests/test_proxy_failover.py` (listener capture via the registry's listener list, rebalance cases), `deploy/fleet/tests/test_placement.py`, `deploy/fleet/tests/test_shadow.py`.

## Acceptance

```sh
set -e
cd repo
venv/bin/python scripts/run_tests_parallel.py service/tests test_proxy_holds -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests test_proxy_failover -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests test_proxy_pool -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests test_proxy_health -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests test_proxy_live_swap -j 8
venv/bin/python scripts/run_tests_parallel.py service/tests test_proxy_quality_mark -j 8
venv/bin/python -m pytest -q deploy/fleet/tests/test_placement.py deploy/fleet/tests/test_shadow.py deploy/fleet/tests/test_parallel_seed.py
venv/bin/python scripts/run_tests_parallel.py --pytest scripts/proxy-health -j 8
venv/bin/python scripts/cell_scope_check.py
venv/bin/python scripts/comment_budget.py --check
grep -qE '^proxy_registry\.on_switch\(proxy_health\.write_holds\)$' service/server.py
test -f service/proxy_holds.py
grep -q 'os.environ.get("PROXY_HOLDS_DIR")' service/proxy_holds.py
if grep -nE '"(host|port|username|password)"' service/proxy_holds.py; then exit 1; fi
# manual: on founder (never the Mac, never prod), start two local relays sharing one temp dir as PROXY_HOLDS_DIR with distinct OI_CELL_ID and a 2-proxy pool; baseline with B's PROXY_HOLDS_DIR unset: an attach on B can pick A's proxy; then with it set: bind a Creator on relay A; within seconds B's dir listing shows A's file with one 16-hex key and no host; an attach on B picks the other proxy (relay B log + proxies.json binding).
```

## Depends on

- **Phase 01 — quality mark end to end** (docs/spec/phase-01-speed-slow-mark.md): the shared exclusion seam in proxy health (`excluded_labels()` / `avoid_labels()`, attach/failover `bad`, rebalance `avoid`) that this Phase feeds one more input into (`excluded_labels()`, which the outage failover's retry reads too, plus the Quality move's own `bad` in `proxy_quality`). Integration constraint, not a seam: both Phases edit the rebalance loop; Phase 02 lands second and keeps the speed pass gated on the rebalance period.
- Already shipped: PR #1874 (`poll_external` live proxies.json poll, which makes external edits of account bindings fire `on_switch`).

## Out of Scope

- Moving a Creator already on a collided IP. The nightly `proxy_collisions` job owns it (plan, Out of scope).
- Cross-host or cross-Box holds (Cells on different Boxes, public vs AE). Needs a network channel; the plan rules it out, and the nightly job covers it.
- Non-fleet stacks (public, Twin, legacy AE relay). No shared Box directory; the nightly job stays their mechanism (decision 15).
- A Box-wide reservation that makes concurrent picks exclusive. Decision 15 fixes the snapshot mechanism; the seconds-wide race is accepted.
- Exit-IP identity (two entries with one exit IP). Decision 15 (amended by Fable F1) keys by the Pool label identity; the nightly job still checks host:port.
- Holds in `sync_pool`'s startup orphan rebinds. Rare (pool edits only); the nightly job covers them.
- Freeing a dead-session Creator's IP. See the ASSUMPTION; more avoidance is safer.
- Per-account identity in the file, so a Creator mid-move on two Cells is not a collision. The keys-only file over-excludes only the moving Creator's own endpoint, which its re-pick already skips; it is harmless and keeps account ids off the Box directory.
- HMAC or salted keys. proxies.json with credentials sits in clear on the same Box, and the plan fixes plain sha256 (rung 2); the hash only keeps hosts out of an accidental copy or log.
- Deleting stale files. The 24 h mtime rule ignores them (YAGNI).
- A configurable staleness window or holds tick (YAGNI).
- A deactivation-driven rewrite: deactivation no longer changes the holds (every bound Creator counts).
- Per-tick holds telemetry, showing holds in the 4-hourly sweep digest or any UI. The plan asks for none; a separate agent owns `summarize.py`.
- An ADR. Decision 15 is reversible by unsetting one env value. The plan records it, and it amends no accepted ADR's stance.
- AE deploy. AE stays out of deploy-all; AE Cells get holds when the owner ships AE and fleet re-renders their overrides.

## Further Notes

- No live proof in this ship: both owner examples are AE, and AE (the only fleet Box with Cells) stays out of deploy-all, so public and Twin run this Phase inert. Proof before AE is the tests plus the manual two-relay check on founder; the live read (each Cell's file in `/opt/oi/proxy-holds`, no new collision in the next nightly `proxy_collisions` run) belongs to the AE window that ships it.
- The Box directory exists only after the next fleet render + deploy of a Cell Box. Until then every Cell is inert (house rule: feature needing host config turns on once configured).
- CONTEXT.md defines **Cross-Cell hold**; its key identity was amended with Fable F1.
- Hold key vs exit IP: two entries sharing one exit IP but differing in user are different keys and are not caught at pick time; the nightly job's host:port check still catches them. Keying by the label identity removes F1's gateway-collapse risk, so no prod host:port uniqueness read gates this Phase (post-deploy read listed in the plan review).

ASSUMPTION: no ADR for decision 15 (rung 4: unsetting one env value undoes it). Overturned if the domain-model step finds it amends ADR 0030/0078/0098's stance on pick inputs.

## Review

codex (gpt-6.2-sol, effort high) · 2026-12-09. Blind call: workspace without docs/spec/ in the tree; note the workspace's git objects hold HEAD, which contains this spec, so the blind call was blind by checkout, not by construction (its output cites no spec line). Draft call: this spec as committed at HEAD.

Blind call:
- **partial** — Endpoint keys cannot guarantee "never share one IP" (race; `host:port` ≠ exit IP, measured `endpoint_equal False egress_equal True`): endpoint identity is plan decision 15 (rung 2) and matches the nightly job (`proxy_collisions.py:35`), so kept; the limit is now stated in Solution, Contracts and Out of Scope, and the glossary overclaim is flagged in Further Notes (CONTEXT.md is not this file).
- **reject** — Alternatives (Box-wide reservation, partitioned per-Cell lists): decision 15 fixes the snapshot mechanism and accepts nightly cleanup (rung 2); recorded in Out of Scope.
- **accept** — `bad` is insufficient for attach (all-held fresh attach still binds; existing binding kept; ADR 0030:5): Objective, Story 1 and Contracts rewritten to the fallback ladder and keep-until-due rule; tests added.
- **resolved (coordinator 2026-12-09)** — Holder rule: decision 16 named the write gate and `live_holders` (which disagree); codex showed a CRM-disabled Creator still reads OF through its proxy (`of_client.py:597`). Coordinator (delegated the call by the owner's brief: "decide whether that counts") decided every bound Creator counts; spec rewritten (stories 6/10, Implementation, tests).
- **accept** — Publication gaps: entry write after `load_write_gate` now a Contract (superseded: holds no longer read the gate); legacy session-only changes fire no switch, now tick-only (ASSUMPTION); `sync_pool` orphan rebinds explicitly out of scope; mixed-version rollout stated.
- **partial** — Fleet activation: shadow blank, Box dir creation and Cell scope row (moves false) were already specified; mixed-version line added; nothing else changed.
- **partial** — Test seam: added baselines, never-probed assertion, Quality-move case, `PROXY_QUALITY_MARK=0` case and a mutation check; rejected two isolated in-process relays (module globals in proxies/proxy_health make it a fake), the manual founder two-relay check covers it.
- **reject** — Falsify by replaying retained collision incidents: needs prod data (floor 2) and the plan already accepts best-effort plus nightly repair; the synchronized-pick race is already an accepted limit.

Draft call:
- **accept** — Objective/Story 1 contradict the preserved picker (all-held bind, kept existing binding): rewritten (same as blind finding 3).
- **accept** — `on_switch` misses legacy session-only changes (measured `[]` listener calls; `_egress_by_account` keys on `_ids_on`, proxies.py:228–234): Stories 5, 6, 9 and Solution now say account-binding changes publish at once, legacy session-only on the next tick.
- **resolved** — Decision 16 cites two holder rules; parity claim false: merged with the holder-rule line above; resolved there.
- **accept** — Quality move bypasses holds (Phase 01 spec builds its own `bad` for `failover_pool`, phase-01 spec "Quality move" decision): Owns, Solution, Story 2 and Depends on now extend the Quality move's `bad`; test with a held target that answers and probes `ok`; holds with `PROXY_QUALITY_MARK=0` tested.
- **accept** — Heartbeat changes the `0` setting and intervals > 600 s/24 h break freshness: loop now unchanged when the dir is unset (keeps `case_rebalance_loop_off_at_zero`, test_proxy_health.py:590, green, which the old wording would have broken); with the dir set a fixed 600 s holds tick runs, rebalance on its own period (ASSUMPTION, plan says "every rebalance tick").
- **accept** — Startup-only publisher passes: loop test now runs three ticks, checks per-tick writes, no rebalance/speed pass at 0, and an unbound Creator dropping out after the next tick.
- **accept** — Picker cases lack baseline and exhausted targets: baseline-first cases, all-held attach, held-only failover leaves binding, custom-on-A vs pool-on-B endpoint match added; manual check gets an unset baseline.
- **partial** — File failure modes: added unreadable file, parseable wrong schema, unwritable-but-readable dir still honoured; rejected a threaded snapshot-ordering race test (non-deterministic) — the in-process lock contract stays the guarantee.
- **accept** — Shell checks can false-green: `set -e`, anchored grep on the top-level registration line, `test -f` before the negative grep, negative grep now fails the block; the Quality-mark suite added. Rejected automating the two-relay check (needs an app stack; stays manual on founder).
- **accept** — Depends on overstates: #1870/#1895 dropped (no input to endpoint holds); Phase 01 dependency is the seam plus the Quality move's `bad`, the loop edit is an integration constraint.
- **accept** — First publication's startup dependency: Contract added (gate loaded before loop start; failed load over-excludes). Superseded: holds no longer read the gate.
- **accept** — Story 28 telemetry not in plan; glossary already exists: story dropped (moved to Out of Scope), Further Notes now points at the existing CONTEXT.md entry and drops the term ASSUMPTION.

Counts: accept 12, partial 4, reject 2, needs-human 0 (the holder rule, raised in both calls, resolved by the coordinator).

### Six hats
six-hats agent on the plan + both specs, 2026-12-09; reconciled by the coordinator's positions. Set-level bullets are in `docs/spec/plan-review-speed-slow-mark.md`.
- White 2 **partial** — owner examples are AE, AE out, so no live proof until an AE window: stated in Further Notes; no design change (AE stays out, repo CLAUDE.md, rung 2); the manual founder check stays the pre-AE proof.
- Red 2 **accept** — small and sound, no picker change, inert until configured: no change.
- Yellow 3 **accept** — one shared directory, hashed keys, 24 h freshness, inert when unset: no change.
- Black 3 (loop part) / Blue 3 (test part) **accept** — both Phases edit `rebalance_loop`: merged-loop case added at interval 600 and 0 (Testing, proxy health seam). Landing order is set-level.
- Green 3 **reject** (this Phase's items) — Control-cell mount kept (Control can hold Creators; one compose line); custom and legacy entries kept as holds (an operator's hand-set endpoint on Cell A is still an IP OF sees; the registry already gives them); 600 s holds tick kept (without it a Cell at interval 0 or above 24 h lets its holds expire, ASSUMPTION above).

Six-hats counts (this spec, by bullet): accept 4, partial 1, reject 1, needs-human 0.

### Codex diff review (ticket 06)
- codex diff review 2026-12-10, coordinator call: **accept** 1 (exclusive `mkstemp` temp + rename, no symlink/FIFO follow under the registry lock), 2 (reader: regular files only via non-blocking no-follow open, 256 KiB cap, any decode error voids that file, `v` must be int 1), 5 (test unsets `PROXY_HOLDS_DIR` for its final bind); **reject** 3 (spec snapshots holds per pick; the residual cross-Cell race in the probe loop is bounded and caught by the nightly collision job #1581) and 4 (duplicate-entry external edits are republished by ticket 07's 600 s tick).
- codex re-review 2026-12-10: **accept** surrogate-safe key hashing, strict JSON (`NaN` voids the file), reader cap raised to 1 MiB (~50k keys, far above any Pool); **reject** failover recheck before bind (same as 3; limit wording now states the probe-loop window).
- ASSUMPTION: the holds file is written mode 0644 (mkstemp's 0600 forced back to the old default-umask result); overturned if Cells need a stricter umask on purpose.

### Codex diff review (ticket 07)
- codex R1 2026-12-10: **accept** all — holds on monotonic deadlines, due pass checked on every wake (`since` = previous pass's wall-clock start), legacy session-only change tested through the tick.
- codex R2 / reviewer R2: **accept** one grid per deadline and `since` = wall clock read at wake before publication; **accept** harness pops `PROXY_HOLDS_DIR`; **reject** "keep holds runnable during a pass": the spec chose one merged loop, so a pass delays at most one holds write by its own length (speed pass capped at `SPEED_CAP_S` 120 s, rebalance probes bounded), far inside the 24 h mtime window.
- codex R3: **reject** all three — (1) a late wake followed by an on-grid pass 595 s later is the grid R2 asked for, and `speed_pass` keeps its own `PROXY_SLOW_INTERVAL_S` gate; (2) a pass longer than 600 s cannot happen at today's caps; (3) a period that is not a multiple of 600 (e.g. 900) runs its pass on its own deadline rather than waiting for the next holds tick, which is closer to the configured period.
- ASSUMPTION: passes stay well under 600 s and the staleness window stays at 24 h; overturned if either changes (then holds need their own task).

### Codex diff review (ticket 08)
- codex 2026-12-10, reviewer APPROVE R1: **reject** all three — (1) shadow relays keep the read-write bind: the spec blanks only the env, the shadow runs the same image with the holds code inert, and a compose overlay cannot drop a list entry without `!reset`; (2) an unmountable bind source: Docker creates `/opt/oi/proxy-holds` on first `up` and the path is fleet-owned, so the symlink-loop case is contrived; (3) failover retry ranks held proxies with `dead`-marked ones in `avoid`: ticket 07 scope and the F1 decision (empty-plan retry demotes all of `excluded_labels()` to `avoid`); a dead-marked proxy is no better a target than a held one.

### Fable plan gate
Fable F1, 2026-12-09: **redirect**; the coordinator accepted every objection.
- F1 **accept** — holds in failover `bad` fail closed (`failover_pool` has no fallback, `proxies.py:819-831`), so a failover with only held targets left Creators on a down proxy: Phase 01's empty-plan retry demotes `excluded_labels()`, holds included, to `avoid`; the accepted limit "held-only failover moves nobody" replaced (Objective, Solution, story 22, Contracts, Testing); the Quality move stays strict.
- F1 **accept** — one seam: the Quality move's private `bad` is gone; this Phase extends `excluded_labels()` only (Owns, Solution, Depends on).
- F1 **accept** — a `host:port` key collapses gateway providers (one host:port, many users) into one key and excludes the whole pool: key = first 16 hex of sha256 of the Pool label's `scheme://user@host:port`, never the password, deterministic across Cells (Solution, story 30, Interfaces, Contracts, Testing, Further Notes).
- F1 **accept** — 06 never merges without 07 (07 writes on start and every 600 s; a quiet Cell's file ages past 24 h): stated in tickets 06/07 and the plan review; Phase 02 ships as one PR with 06–08.
- F1 **accept** — labels: ticket 08 Checks → codex (AE activation switch, shared rw mount across Cells, a missed shadow blank overwrites a live Cell's file); ticket 06 Checks reason → file I/O in a listener under the registry lock (`proxies.py:220`) plus the leak boundary.
