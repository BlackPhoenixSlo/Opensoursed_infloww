# Proxy sweep/ops gaps (12-09 audit leftovers)

> **Status (2026-12-12):** Shipped (`scripts/proxy-health/collisions_daily.py`, `proxy_billing.py`, and `proxy_speed.pool_signal` / `proxy_pool` are live). Retained for Codex/Fable review record.

Plan: brief from thread "CRM Lag and Direct OnlyFans Replies" (12-09). Not redone: #1870, #1895, #1874. Out of bounds: `service/proxies.py`, `service/proxy_health*.py`, picker/failover code (branch t3/speed-aware-proxy-failover owns it).

Hard rules: no proxy hosts/ports/creds written anywhere (labels only); no provider keys logged; no prod writes; launchd schedule unchanged; job stays on the Mac.

## Phase 1 — collision job launcher in the repo

Objective: the daily collision job (launchd `com.oi.proxy-collisions` 05:41 → `~/.local/bin/proxy-collisions-daily`) can no longer die silently. 12-03→12-09 it crashed every day because the launcher copied one file of three; the digest only noticed via the 26 h stale rule.

Design:
- `scripts/proxy-health/collisions_daily.py` (stdlib only, imports nothing from the folder): `git archive <ref> scripts/proxy-health` from `--repo` into a temp dir, run `proxy_collisions.py` from there (`--log`, passes `--dry-run`), delete the temp dir.
- Failure = archive fails, the child produces no JSON line on stdout (crash/import error/timeout). Then append `{"at", "applied": false, "launcher_failed": "<why>"}` to `--log` (not in dry-run: print only) and exit 2. `<why>` = step + exception class / rc only, never stderr text (could carry endpoints).
- Child JSON line present → child owns the log line; launcher returns the child rc.
- Thin shim (kept in repo as `scripts/proxy-health/collisions_shim.sh`, installed to `~/.local/bin/proxy-collisions-daily`): fetch origin/main, `git show origin/main:scripts/proxy-health/collisions_daily.py`, exec it at nice 10; fetch/show failure → writes the same `launcher_failed` line itself, exit 1. The main checkout is on an old branch (measured: it lacks `proxy_speed.py`), so the shim cannot run the launcher from its working tree.
- `summarize.collisions_signal`: `launcher_failed` → alert `launcher failed: <why>`.

Acceptance:
- pytest: launcher with a fake repo whose `proxy_collisions.py` raises ImportError → log gains `launcher_failed`, rc 2; archive failure → same; healthy child → its rc, no launcher line; dry-run writes nothing.
- pytest: `collisions_signal` on a `launcher_failed` line → alert naming it.
- Real path: shim + launcher `--dry-run` locally (read-only collect of every stack) prints a collisions JSON line, rc 0/1.

## Phase 2 — proxy provider expiry/bandwidth check

Objective: Webshare (ISP + datacenter) and IPRoyal ISP plan expiry and bandwidth show in the box digest; with no key the digest says `unchecked (no key)`.

Design:
- `scripts/proxy-health/proxy_billing.py`, run locally on the Mac by `collect.sh` for box runs only (provider accounts are shared; Cell runs skip), output appended to the summarize input as `@@BILLING` (same way `@@CELLLOCAL` is). Keys never cross ssh.
- Keys: `WEBSHARE_API_KEY`, `IPROYAL_API_KEY` from env, else from `~/.claude/secrets/proxy-providers.env` (`NAME=value` lines; path override `PH_PROVIDER_ENV`). More accounts: `WEBSHARE_API_KEY_2`… (`_N`, N≥2), reported as `webshare#N`.
- Per account: `days_left` to plan end, `bw_left_pct` when the plan has a bandwidth cap. Webshare: `GET /api/v2/subscription/` (end_date, plan id) + `/api/v2/subscription/plan/<id>/` (bandwidth_limit GB, 0 = unlimited) + `/api/v2/stats/aggregate/` since start (bandwidth_total bytes), header `Authorization: Token <key>`. IPRoyal: `GET https://apid.iproyal.com/v1/reseller/orders` header `X-Access-Token`, earliest `expire_date` of active orders; ISP bandwidth unlimited. Unproven against the live APIs (no keys): PR says so.
- Signal `proxy_billing`: no keys → `unavailable` with detail `unchecked (no key)`; any account `days_left < 5` or `bw_left_pct < 15` → alert; read error → watch; else ok `webshare#1 23d, iproyal#1 40d`. Always rendered as one digest line.

Acceptance:
- pytest with a fake http: no key → unchecked line; expiry 3 d → alert; 30 % bandwidth used of capped plan → ok, 90 % → alert; HTTP 401 → watch, key text absent from all output.
- collect.sh syntax check; real run with no key prints `{"unchecked": "no key"}`.

## Phase 3 — pool count line per stack

Objective: every sweep run (public box run and each AE Cell) shows `total / bound / free / dead / fast-free` for its proxy registry, alert when fast-free < `FREE_FAST_MIN`.

Design:
- `proxy_speed.py` probe prints one more JSON line before its rows: `{"pool": {"total", "bound", "free", "other"}}` from the registry it already loads (bound = has account ids, free = the `free_pool` filter before sampling, other = the rest: user-owned / legacy session).
- `proxy_speed.pool_signal(lines)`: dead = probed rows with an error (bound + sampled free), fast-free = sampled free rows at level ok, shown as `fast_free=F/S sampled`. State alert when fast-free < FREE_FAST_MIN; missing pool line (old probe, probe failed) → unavailable `pool counts unavailable`. Rendered as `- proxy_pool: ...` next to `proxy_speed`.
- Sample size stays 12 (#1870 decision); dead is a lower bound of what was probed, the line says `dead>=N probed`.

Acceptance:
- pytest: pool line + rows → counts; 2 fast of 12 → alert; old-format output (rows only) → unavailable; existing `signal` still parses with the extra line.
- Digest render from a fixture raw shows the line; render on a saved real run json shows `proxy_pool` absent → line `unavailable` (old runs had no counts).

## Review
Reviewer: codex exec (adversary, read-only), then Fable plan gate.
- C1 collisions log carries raw endpoints: reject (pre-existing, not added here; digest shows counts only).
- C2 stdout ok but log append failed: accept, launcher verifies the log's last line equals the printed line.
- C3 outer timeout could orphan a remote apply: accept, no outer timeout.
- C4 fetch skew: partial, shim pins one SHA for show + archive; fetch kept (job must run current main), its failure is now logged.
- C5 IPRoyal pages/status: accept (all pages, status confirmed). ASSUMPTION: no product filter; overturned by a mixed-product account.
- C6 Webshare end_date = renewal: partial, labelled "renews", alert < 3 d.
- C7 IPRoyal FUP: accept, IPRoyal bandwidth not reported.
- C8 secret leakage: accept (no redirects, allowlisted fields, key file parsed not sourced, sentinel tests).
- C9 digest lines repeat/trim: accept, reserved lines excluded from the generic list.
- C10 cap rows are not dead: accept, `cap` rows count as unprobed.
- C11 same sample escalated to alert: partial (see F1).
- F1 2026-12-09 plan-gate → continue. Main objection: sampled fast_free (fixed 12, seed 0) can't prove a shortage; per-Cell free overstates stack free. Response: alert only when confirmed (fast + unprobed free < FREE_FAST_MIN), sampled-only shortage = watch; free_fast moves out of proxy_speed into proxy_pool (one owner); `signal()` skips the pool dict; multi-account dropped (one key per provider); response-shape errors → watch. Labels T2 fable→codex, T3 reviewer→codex. ASSUMPTION: free is per-Cell registry free (cross-Cell union out of scope; picker branch owns cross-Cell avoidance).
- Six-hats: not run (3-ticket set).
