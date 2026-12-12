# Proxies

The relay routes each OnlyFans account through at most one proxy from the registry
(`service/proxies.py`, `service/proxies.json`); one proxy may serve many accounts.
Creators › Add creator › Proxy selection offers three choices:

| choice | what the account egresses through |
| --- | --- |
| **Inflowwww proxy** (default when the relay has a pool) | one proxy from the relay's env pool, the least-used, kept |
| **No proxy (server IP)** (default without a pool) | the relay's own server IP |
| **Custom proxy** | one of your proxies from Creators › Custom proxy |

Accounts are linked with the Chatterly Login Capture extension and the **Paste cURL**
card (`POST /admin/session/bootstrap {mode:"paste-curl"}`), or with **Try Browserbase
login** (below). The relay image ships no browser.

## Browserbase login

Add creator › sign-in › **Try Browserbase login**: the creator's OnlyFans email and
password; the proxy is the flow's Proxy selection (the card has no picker of its own).
It needs no extension, so on a phone it is the sign-in step's only form (Paste cURL is
desktop-only). `POST /admin/login/remote/start {backend:"browserbase", proxy,
proxy_label}` (`service/remote_login.py`) creates a Browserbase session with no proxy
(no `proxies` key: it runs on Browserbase's own network), drives it over CDP with Playwright's
`connect_over_cdp`, and fills in OnlyFans' login form. Any Cloudflare / captcha / 2FA
check is solved by a person in Browserbase's live view, shown in the card while the job
runs; `solveCaptchas` is always false. Once logged in, the login extension's own
`interceptor.js` (added as an init script) supplies the signed headers and
`x-relay-static-param`, the chosen proxy is bound to the account, and the session is
saved by `session_bootstrap.from_request` and `server.post_bootstrap_hooks`, the
paste-curl path.

- `platform`: the Platform key (default OnlyFans). The bulk login queue supports OnlyFans only.
  Each Platform's driver (`Platform.login`: `service/remote_login_onlyfans.py`,
  `service/remote_login_fansly.py`) opens and fills its site's form, spots its 2FA prompt, says when
  it is logged in and captures the session; `remote_login.py` runs the shared loop (live view, OTP,
  OnlyFans proxy binding, scrubbing). Fansly logs in at fansly.com (Login tab, Sign In) and reads the session
  from localStorage (the `fansly/fansly_client.py` `BROWSER_CONSOLE_SNIPPET` fields + the page UA); it is proven and saved by
  `fansly_backend.prove` / `save`, the same calls as `POST /admin/session/fansly`, and the token is
  scrubbed like the password. Later Fansly traffic uses the server IP.

- `proxy` (OnlyFans): `"infloww"` binds with `proxy_health.assign_pool` and `"custom"` (+ `proxy_label`)
  with `proxies.assign_account`, the registry calls behind `POST /admin/proxy-pool/assign`
  and `/admin/proxies/assign` that Paste cURL's attach step makes; `"none"` binds nothing
  (a row's re-login sends it, so the account keeps its proxy). Omitted: `"custom"` when
  `proxy_label` is given, else the flow's default (`"infloww"` with a pool, else
  `"none"`). `"infloww"` without a pool is a 409 before any session; a custom label gets
  the same visibility check as binding one (another user's is a 404).

- Needs `BROWSERBASE_API_KEY` and `BROWSERBASE_PROJECT_ID` in the relay's env (503
  without them).
- The login itself runs on Browserbase's own network with no proxy (owner 2026-11-27: OnlyFans'
  login form loaded the same without Browserbase's managed proxies, which billed ~$12/GB, 4 MB for
  one form load; a submitted login without them was untested; proxy-health `watch:bb_login_failed`
  flags blocked logins); our proxy is never sent to
  Browserbase (the owner's call). For OnlyFans it is attached to the account before the session is
  saved, so all later traffic for the account egresses through it, as with an
  extension-captured login. (Sending our proxy as Browserbase's external proxy was dropped: IPRoyal ISP
  proxies that work from the relay answer Browserbase's connect with 403.)
- A session that can't be created, or an OnlyFans page that won't load, fails the job
  at once with the error.
- The password is never stored, logged or audited (`/admin/login` is audit-skipped)
  and is scrubbed from every job message. `/admin/login` is owner-only for chatters.
- `backend` defaults to `"local"`, which this build refuses (501): no local browser.
- The session lives about 5 minutes (Browserbase's default); the login, the human's
  part included, must land within about 3¾ minutes; the rest is kept for the capture.
- `service/scripts/browserbase_of_smoketest.py` creates the same no-proxy session,
  prints its egress IP and checks that OnlyFans' login form renders (exit 0 on PASS, 2
  when the session is refused, 1 otherwise);
  `service/scripts/browserbase_of_login_attended.py` (env `OF_EMAIL`, `OF_PASSWORD`)
  is one attended login on the same session that saves and binds nothing.

## Inflowwww proxy pool

Set on the relay (for the local stack: `your local env file`; for the repo's
`docker-compose.yml`: the compose-level `.env`):

```
INFLOWW_PROXIES=host1:port1:user1:pass1,user2:pass2@host2:port2,socks5://host3:port3
```

Any number of proxy lines in any format below, separated by commas or newlines; all
are synced. Read at relay startup (also with `CHATTERLY_TEST_MODE=1`), before anything
loads an OnlyFans client. Blank and `#` lines are skipped. A line that doesn't parse is
logged (password redacted) and blocks the sync (below).

- Commas separate proxies, so a password can't contain one; put each proxy on its own
  line instead (newline-separated value).
- Failover tiers (optional): an item that is just `|` starts the next tier, e.g.
  `INFLOWW_PROXIES=isp1,isp2,isp3,|,dc1,dc2`. When a proxy is confirmed down
  (docs/adr/0030) its accounts move to the least-used answering proxy of the dead proxy's own
  tier, else of the first other tier that has one (an account bound to tier 2 by hand stays on
  tier 2 while a tier-2 standby answers; a tier-0 one as before). No `|`: one
  tier, as before. A `|` inside an item (`a:1:u:p|b:2:u:p`, `a:1:u:p |`) is a bad line:
  the sync fails closed (so no password may contain `|`). New logins (`/admin/proxy-pool/assign`) go through the same check: the
  first tier with an answering proxy within their two probes, else an untried proxy of the best
  tier. A relay older than this reads `|` as a bad line (the sync fails closed): deploy the code
  before the env.
- If a password contains `$`, single-quote the value (`INFLOWW_PROXIES='host:port:user:pa$s'`)
  so the shell or compose doesn't expand it.
- At startup the lines are seeded into the registry as system entries labelled
  `infloww-<hash of scheme/user/host/port>` with `pool: true` and no owner. A password
  change keeps the label and its accounts; changing the scheme, user, host or port makes a
  new label, so that proxy counts as removed and its accounts are re-picked.
- A proxy removed from a valid env is dropped, and each account that was on it is
  re-bound to the least-used remaining pool proxy of its tier (else the first tier), same
  country first.
- Among equally-used candidates, speed breaks the tie: a pick (attach, failover, rebalance)
  takes a random one of those within 1.5× the fastest fresh ttfb (or under 400 ms), from
  probes the relay already ran in the last 6 h; no data means random as before. A lone fast
  one shares the draw with the untested ties (never a lone pick), and one over 600 ms is
  drawn only when no fast or untested tie is left. Never moves
  a healthy assignment and never overrides tier, country, spread or shared-IP rules.
- Cross-Cell holds (`PROXY_HOLDS_DIR`, set for Cell relays only, shadow Cells blank it; unset
  = off): each relay publishes hashed keys of the proxies its Creators hold; a proxy another
  Cell holds (pool or custom) is skipped on attach, failover and Quality moves and never a rebalance target. An
  outage failover with no unheld target retries onto a held one (pool only; custom never takes a held proxy); files over 24 h old are ignored.
- Fails closed: while pool entries exist, an unset or empty `INFLOWW_PROXIES`, or one
  with any line that doesn't parse, leaves the pool and every binding untouched and logs a WARNING.
  Only `INFLOWW_PROXIES=none` clears the pool (its accounts are left with no proxy).
- A `proxies.json` that exists but does not parse is never rewritten by the sync (an
  ERROR is logged). Registry writes truncate and rewrite the file in place (then fsync),
  never a rename: Docker bind-mounts `proxies.json` as a single file, where a rename
  fails.
- A NEW user proxy can't take a label of the generated form `infloww-<8 hex digits>`
  (400 from `POST /admin/proxies`, a per-line error from `/bulk`). Any other label is
  fine, and an existing non-pool entry keeps and edits whatever label it has. The sync
  never adopts a non-pool entry that already holds a pool label.
- Pool entries never appear in `GET /admin/proxies` (not even as shared defaults), and
  the generic routes (`POST /admin/proxies`, `DELETE`, `/assign`, `/{label}/unbind`,
  `/{label}/test`, `/bulk`) treat them as absent or read-only. `GET /health` (single and
  `?all_accounts=1`) reports an account on one as `proxy: {pool: true}`: no label, url or
  egress IP. Network errors for such an account (502/504 `upstream_body`, the health
  rows' `error`) read "Inflowwww proxy unreachable"; the real text is logged on the relay.
- `proxies.scrub_pool_secrets` replaces each pool proxy's host, `host:port`, username and
  password (tokens of 4+ characters) with `[inflowwww-proxy]` in text the relay stores or
  serves: other network-error bodies, `/admin/errors` rows (`POST /admin/errors` and the
  unhandled-error middleware), and automation run/job records (`stats_json`,
  `error_text`, `last_error`). It is cached on the registry file's mtime and returns the
  text unchanged when there is no pool.
- Pool entries are not mirrored into the SQL `proxies` table (`db/import_legacy.py`);
  rows mirrored earlier are deleted on the next import.
- `GET /admin/proxies` → `pool: {size, account_ids, bad}`: how many pool proxies the
  relay holds, which of the viewer's accounts are on one, and how many pool proxies are
  held bad right now (below; which accounts sit on one: `proxy_down` on
  `GET /admin/accounts`). With `size: 0` the UI shows the Inflowwww proxy option disabled.

```
POST /admin/proxy-pool/assign  {account_id}  → {ok, kept}   # 409: pool empty (below)
POST /admin/proxy-pool/unbind  {account_id}  → {ok, removed}
```

`assign` keeps the account's current pool proxy (`kept: true`); otherwise it picks the
least-used one, the pool proxy whose egress (the IP a probe verified for its host:port,
on this entry or a custom one with the same host:port, else host:port) the fewest other
accounts leave from (bindings on any proxy count; deactivated Creators break ties, so a
proxy nobody holds beats one held only by a deactivated Creator), ties at random, and binds it (moving
the account off any custom proxy). A new account so gets an IP of its own while the pool
has one free. The app
calls it, then `POST /admin/reload-session`, in Paste cURL's attach step (Add creator:
after the IP-change confirm and the capture, before onboarding is queued and the flow
moves on) or on Save (Change proxy, enabled once `GET /admin/proxies` has answered).
The linked step then reads the account's proxy back from `GET /admin/proxies` (an error
line if that read fails).

Every registry write that changes an account's egress (these two routes, `/assign`,
`/{label}/unbind`, a proxy edit, the startup pool sync) applies at once: `proxies.save`
calls the relay's `on_switch` hook, which evicts that account's pooled client and, when
its chat WebSocket pump is running, restarts it, so the socket reconnects on the new
route (`ws-pump[<id>]: proxy changed, reconnecting on the new route`) together with the
REST calls. Before, the socket stayed on the old route until the relay restarted.

Deactivated Creators never hold a fast pool proxy (owner 2026-12-11). Deactivate, the hourly
vault-sweep pass (and boot), `assign` and an outage failover park a pool-bound or unbound
deactivated Creator on a `slow`-marked pool proxy (Quality mark, below) that is not down,
preferring one no other Cell holds, then the least held; no usable slow proxy = no proxy (its
reads and carrier cleanup are refused until one appears, never sent direct). A custom or legacy
session proxy is left alone. Activate first moves a parked Creator (on a `slow` proxy, or
unbound on a pool relay) to a fresh pool proxy the way `assign` picks one, then lifts the flag.

## Health, failover and recheck

ADR-0030. `service/proxy_health.py` keeps one state per proxy label, in memory (a restart
starts clean), fed by proxied OF calls (`of_client._proxy_retry`: a final `ProxyError`
after the full 5-try policy, or a refused connect (curl 7), counts one error; a read
someone waits on, 2 tries in ~1 s, never counts: three of them fit in any blip; any
answer resets the count; a timeout counts nothing) and by probes (`proxy_probe.probe_of`:
one GET of OnlyFans' API host (`robots.txt`) through the proxy, no cookies, no session, Chrome
TLS; the confirm and recheck below, every new binding or move (`verify_pick`), and the
periodic pass, on by default every 600 s (`PROXY_HEALTH_INTERVAL_S`, floor 600 s, ≤0 = off), over
every custom proxy (bound or not, incl. legacy session-bound) and every bound pool proxy, 4 at
a time, capped at 120 s a pass: a probe starts only with its full 15 s left, one past the cap
counts nothing and goes first next pass, a result for an edited endpoint, or one older than the
proxy's last mark-down or recovery, is dropped, and an
answering proxy of unknown region gets one trace in the same probe; a failed probe counts one
error and never feeds the refusal window, so a background probe alone never moves anyone; a
proxy nobody is on goes bad after 3 failed passes with no confirm or recheck (nobody to move)
and comes back on its next answer). Cloudflare's `https://1.1.1.1/cdn-cgi/trace` (egress ip, country) is display and
region only, never counted, kept apart from the health probe (`health.trace` vs
`health.probe`): the Test button, and once when a binding or move meets a proxy of unknown
country; a proxy can answer it yet refuse CONNECT to OF (2026-11-06). The Test button
(`POST /admin/proxies/{label}/test`) runs both at once: its `ok`/`error` (and `verified_ip` kept or
cleared) are `probe_of`'s, so it never says ok where health says bad; `ip`/`geo`/`colo` are
the trace's, shown beside (a failed trace with `ok`: the last verified ip/geo, kept and returned); neither is counted,
so a click never brings a bad proxy back.

| state | meaning |
| --- | --- |
| `healthy` | no consecutive errors |
| `suspect` | 1..2 consecutive errors, or 3 and the confirm probe not yet run; nothing happens |
| `bad` | 3 consecutive errors and a failed confirm probe; announced, never picked for a new Creator, rechecked |
| `rechecking` | bad, a recheck probe in flight |

The confirm probe runs no sooner than `CONFIRM_GAP_S` (30 s) after the streak's first
error, and not at all if an answer through the proxy reset the count meanwhile. A bad
proxy is rechecked with one probe after `PROXY_RECHECK_S` (default 20 s, floor 1 s), then
twice that, doubling up to 600 s (six probes an hour for a proxy that stays dead);
`PROXY_RECHECK_S` scales the confirm's wait with it. After the first failed recheck, and
again after every later one while Creators are still on it, the Creators on a bad
**pool** proxy are moved to the least-used pool proxies that answer a probe right then,
same country first when both countries are known (a Creator is never moved onto a proxy
that does not answer), in ONE registry write, so `on_switch` evicts their clients and
reconnects their chat sockets together. A dead custom proxy's Creators (probe-confirmed, or flapping
with its outage rechecks all failed; a stall or refusal trip alone never moves them) move the same way,
but only onto the same owner's other custom proxies (`user_id`; shared proxies with no owner
only onto each other), never onto the pool or another agency's proxy, and never onto a
proxy bound by a legacy session file (`proxy_group.failover_group`); none answers within 120 s of
probing → they stay put. A move is dropped if the dead proxy's endpoint was edited meanwhile. Quality moves stay pool-only. A recheck that answers, or any call that gets through, brings the proxy
back as the least-used standby; nobody is moved back (a second IP change is a second
OnlyFans security risk). With no answering pool proxy nobody moves and everyone on the bad
ones is surfaced. `assign` (the attach step, Browserbase's bind) follows the same rule:
it keeps a Creator on its pool proxy until that proxy's failover is due, skips bad and
herd-guarded proxies (below), prefers the first tier as the failover does, and probes its pick first (at most `ATTACH_PROBES`, 2, picks, 5 s each, as the
login waits on them), so a login during an outage lands on a proxy that works. When none
answers, a Creator already on a pool proxy stays there (a move is an IP change: never onto
a proxy that failed its probe), and one that is not is bound anyway, to the least-used
proxy not bad (an unprobed one first): a finished login is never thrown away over a probe
blip. When every pool proxy is bad or herd-guarded, a Creator on none is bound to the least-used
of them not down for an outage (a flapping one answers most calls; a dead one, emptied by its
failover, would be least-used), a dead one only when all are (surfaced as `proxy_down`): a
login is never lost. Only an empty pool is a 409, nothing
bound. The bind is a compare-and-set under the registry lock: when a failover
moved the Creator meanwhile, that binding is kept (one IP change, not two).

Prod timeline for a pool proxy that dies (from the constants and prod's measured ~0.33 s
per refused try): the first full-policy call fails ~7.7 s in (5 tries, 0.4 + 0.8 + 1.6 +
3.2 s of pauses); the confirm runs 30 s after it, ~38 s (bad, surfaced); rechecks at +20 s
(~58 s) and +40 s (~98 s); the move about 100 s after the death. Prod's CONNECT-403
blips (0 to 32 s, both proxies, every chain ending in a success;
`slop/evidence/20261028T111800Z-scale-vs-load-7cc9bbd67`) end before the confirm runs
(at least 7.7 + 30 s after a blip starts), so they mark nothing bad and move nobody.

What the operator sees: `GET /admin/proxies` carries `health` per custom proxy
(`state`, `down`, `errors`, `last_error`, `last_error_at`, `bad_since`, `next_recheck_at`,
`probe`, `probed_at`, `trace`, `failed_over`, `failed_over_at`, `last_failover`, `bad_reason`, `refusals`, `inflight`,
`inflight_peak`), `pool.bad`
and `pool.proxies` (`[{slot, health: {state, down, refusals, inflight?, inflight_peak?}, ttfb_ms, creators, account_ids}]`
for the pool proxies the viewer is on; `slot` is the place in the pool, never the label or host; `ttfb_ms` is the
fresh speed (`fresh_ttfb`, null when older than 6 h), `creators` counts live Creators on the slot (no Watchers, no
bindings left by deleted accounts; the site owner sees all, an Agency only its own), `account_ids` the viewer's own).
Slot numbers are per Cell: in Cell mode the UI tags each row with its `cell` and keeps every Cell's rows
(`cellMerges.mergeProxies`: every Cell's rows kept, sorted by Cell then slot; size and bad are the largest Cell's, since every Cell sees the same pool).
`last_failover` = `{at, moved: [{account_id, to}]}` from the latest failover that moved someone (the `FailedOver`
event only, `to` = the label the registry committed; quality and rebalance moves never write it; in memory, gone on
restart or when the proxy is deleted, `proxy_health.forget`). `moved` lists only the viewer's own Creators (no own
Creator moved: no `last_failover`), and `to` is null for an Agency unless it is one of the proxies that Agency sees.
The counts are every Agency's traffic through a proxy, so only the site owner (`is_admin`) sees
`inflight`, `inflight_peak`, `refusals.refused`/`calls` and, on shared proxies, `failed_over`/`failed_over_at`;
anyone else gets `refusals = {window_s, pct}` (`proxies_admin_api._health_view`, both lists). Custom rows also carry
`ttfb_ms` (`fresh_ttfb`, same as pool slots), always `user_id` (null = shared), and `quality: "ok"` when
the speed pass measured the proxy and left no mark (never measured: no `quality`);
`GET /admin/accounts` carries `proxy_down`. The Proxies table reads "unreachable since
<time> (<n> refused) — recheck at <time>" (no recheck part when nothing rechecks it, e.g. a proxy nobody
uses that failed its background probes) and the Accounts table badges the Creator
"proxy unreachable". Down and up changes publish the `proxy_switched` account-state event
with `down`, so open tabs refetch both lists. The relay log carries `proxy <label> is DOWN
(confirmed by probe)`, `<n> Creator(s) moved to healthy proxies`, `nobody moved (no
proxy in its group answers)`, `proxy_probe label=<label> ok=<bool>` (every probe), `is back up
(recheck)`, `proxy rebalance: moved <account> <from> -> <to>`.

Unknown country: a proxy no probe has traced yet (an idle one) counts as same-country for a failover
or a binding; once its probe traces another country it is passed over while a same or unknown one is
left in its tier. Rebalance (ADR 0078; `proxy_health.rebalance_loop`, its own loop, independent of the
probe pass): every `PROXY_REBALANCE_INTERVAL_S` (default 600 s, floor 600 s, `0` turns it off), when no
proxy is down or failover-due and no failover ran since the last pass, at most ONE Creator moves, the
last bound one on the most-loaded pool proxy of a tier (2+ active Creators by egress IP, deactivated
ones not counted), onto an idle proxy of the same tier and country (or unknown) that answers a probe
(at most 2 probed). A tier with any herd-guarded proxy is left alone; tiers never mix.
`PROXY_REBALANCE_TIERS` (comma list, default `0`) picks the tiers.

Refusals: `health.refusals = {window_s, refused, calls, pct}` counts every `_proxy_retry`
attempt and probe through the proxy over the last `PROXY_FLAP_WINDOW_S` seconds (default
300): a refused CONNECT (ProxyError) is refused, an answer is a call, a stall (below) is a
call, other failures are left out. `inflight` is OF calls through it right now, `inflight_peak` the most at once
since the relay started (counting only, no cap). The chat WebSocket and /img's raw CDN gets
skip `_proxy_retry` and are not in either. The Proxies table adds "refusing 32% (5 min)"
after the health text while the share is above 0.

Flap knob, ON by default: `PROXY_FLAP_BAD_PCT` = X, default 10 (`PROXY_FLAP_BAD_PCT=0` turns it off; 20 % / 600 s until 2026-12-02,
lowered on the owner's "more aggressive with proxy swaps": clean AE proxies measured under 1 % failed attempts).
The owner accepted the IP change on 2026-11-05 ("switching IPs is fine"), so a flapping proxy leaves
rotation on its own and its Creators move once. Measured on prod 2026-11, per attempt on user
requests: 30 % refused on 52339bd6, 17 % on 8ce1b29a; inferred similar for background traffic. An
offline replay of the defaults over that record (ADR 0030 Consequences) flags those two, 2273023d
only briefly, the four clean proxies never. With the knob on:

- Goes bad (log `proxy <label> is DOWN (refusing <n>% of <m> calls)`, no confirm probe) when
  at least 10 attempts are in the window, at least X % were refused, and the refusals fall in
  at least 4 different tenths of the window (by default: 4 different 30 s slots of the last
  5 min, so more than 60 s apart, past prod's longest blip, 32 s). A short full outage is not flapping: it takes the 30 s confirm path. A proxy
  already down, or with a refused-calls streak awaiting its confirm, is left to that path.
- Stays bad while at least 10 attempts are in the window and at least X/2 % of them were
  refused, however long ago (no recency rule: a burst minutes ago that is still in the window
  holds it, so it never reads clean and goes bad again on its next refusal, each time moving
  Creators): a passing recheck still counts as failed, so the failover goes ahead. It comes back
  (standby) once the window drains: the share under X/2 % or fewer than 10 attempts. Its
  Creators moved away, only rechecks reach it, so that is up to one window (5 min) after the
  move plus the next recheck, by design.
- Neither the failover nor a new login (`assign`) moves anyone onto a proxy not marked bad that
  is herd-guarded: the stay rule holds AND its refusals fall in at least 4 tenths of the window
  (`flap_guards`; one blip on a clean proxy sits in 1-3 and does not take it out of rotation),
  even when its probe answers; none left: the failover moves nobody (retried at the next failed
  recheck), a login is still bound (least-used, not a dead one while another is left).

`health.bad_reason` is `"flapping"` (or `"down"` from the confirm path) and `/admin/accounts`
carries `proxy_bad_reason`: the Proxies table reads "refusing 27% (5 min) since <time> —
recheck at <time>" ("was refusing — recheck at <time>" once nothing refused is left in the
window), the Accounts badge "proxy refusing" instead of "proxy unreachable". A window under a
minute reads in seconds ("(45 s)"). `inflight`/`inflight_peak` are shown to the site owner
only; an Agency's pool rows carry `state`, `down`, `refusals`. To stop the automatic moves
(each one changes the IP OnlyFans sees), set `PROXY_FLAP_BAD_PCT=0` and restart the relay; the
rate stays visible either way.

Stall knob, ON by default: `PROXY_STALL_FAILOVER` (`=0` turns it off). A proxy that tunnels and
then black-holes (AE 2026-12-02: 30 s timeouts and resets between successes for 2 h, the
Creator's sends 16-30 s) refuses nothing and rarely strings 3 errors together, so neither rule
above sees it. A stall is a `_proxy_retry` attempt through a proxy that ends in curl 28
"Operation timed out" at the default 30 s (up to 60 s; uploads' longer timeouts are not judged)
or curl 56 (reset); a connect timeout is the confirm path's. One stall can be OnlyFans, so:

- Goes bad (log `proxy <label> is DOWN (<n> timeouts/resets in <m> calls)`, `bad_reason`
  `"flapping"`, then the same rechecks and failover) when at least 10 attempts are in the window,
  at least 3 stalled, in at least 3 different tenths of it (30 s slots at the default window), and,
  when 2+ active Creators are bound to it (deactivated ones do not count) or called through it in
  the window, stalls from at least 2 of them (one Creator's stalls can be its own OnlyFans side,
  even when it is the only one calling). Judged on every counted attempt, so a success completing
  the 10 trips too. Replayed on the AE log 2026-12-01 21Z to 2026-12-02 19Z: the bad proxy trips
  9 min after its first stalls, no other proxy ever had more than 1 stall in a window.
- Or spread-out bursts: 3 stall bursts within 30 min (a burst = a stall 60 s or more after that
  proxy's previous one; `STALL_BURST_*`), with 10+ attempts in the window and, on a shared proxy
  (same bound/called rule), bursts from 2+ Creators. Catches a proxy that stalls once every
  10-15 min, which never puts 3 stalls in one 5-min window. A burst is judged once 60 s old; one
  that 3 or more proxies share within 60 s is not counted (herd). Replayed on the AE log
  2026-12-02 15-20Z (measured): only the bad proxy trips, 11 min after its first stall; no other
  proxy had more than 2 bursts in 30 min. Log `proxy X is DOWN (3 stall bursts in 30 min)`.
- Not when 3 or more proxies each have 2+ stalls in the window at once (OnlyFans or our host:
  log `... proxies stall at once ...; not marked bad`, at most once per fresh set of stalls), and
  at most once per 20 min per proxy (`STALL_MOVE_GAP_S`; each trip moves its Creators: a new IP).
  Stalls seen during a herd never count later, even when no proxy in it could trip: once the herd
  clears, a proxy trips only on stalls after it.
- Stays bad for those 20 min (a passing recheck counts as failed), so a trip reaches its failover
  and the emptied proxy is never a placement target while it could not trip again; back as
  standby at the first recheck after. A herd forming meanwhile releases it at the next recheck,
  and while the herd lasts a failed recheck moves nobody (log `... proxies stall at once ...; not
  moving`), re-checked inside the registry write itself, so a herd forming while the failover
  probes targets (or a re-login probes its pick) still moves nobody off a stall trip. This hold
  applies only to a stall trip; a refusal trip keeps the refusal hold. A new login never lands on
  a held proxy unless every proxy not marked dead is held. A proxy also stays bad while the move
  brake keeps any of its Creators on it, so the next failed recheck retries their move.
- Off (`=0`, compose forwards it to the relay): stall-only attempts are not counted at all, so
  refusal rates read as before.

Move brake, ON by default (`proxy_health_decide.move_held`): every automatic move (failover, rebalance,
a binding that leaves a failover-due proxy) is stamped per Creator in memory (lost on a relay restart).
A Creator moved less than `PROXY_MOVE_COOLDOWN_S` ago (default 1200), or already moved
`PROXY_MOVES_PER_HOUR` times in the last hour (default 2) or `PROXY_MOVES_PER_DAY` times in the last
24 h (default 6), stays where it is: the failover moves the others and retries it at a later failed
recheck (log `proxy <label>: <n> Creator(s) stay, moved too recently`), the rebalance picks another
mover, a binding keeps it. On a proxy confirmed dead (`bad_reason` `"down"`) only the two caps apply.
`0` turns each off. Off a source that is refusing now (down, latest probe failed or its refusal window
still flaps; not a stall trip) the cooldown is waived and the caps give one extra move per rolling hour,
up to twice the daily cap, so a bad pick is corrected instead of pinned until a restart.

Recently bad avoid, ON by default (`PROXY_AVOID_RECENT_BAD_S`, default 21600, `0` off): a proxy that is
back up within that window is tried last within its tier by failover and attach picks and skipped by the
rebalance. Failover and attach can still select it, and rebalance can still move to other eligible
proxies. Recovery timestamps are in memory and reset on restart. Measured on AE 2026-11-12..12-02
(hourly assignment snapshots + `session_dead` notifications): 18 moves over 15 Creators, at most 1 per hour and 2 in 14 h for one Creator, and no
logout within 72 h of any move; the caps sit just past that envelope, so the line where swaps start
costing sessions is not measured (guess: OnlyFans does not tie a session to its IP within that rate).

Quality mark, ON by default (`PROXY_QUALITY_MARK`, `=0` off; compose forwards it to the relay): a
proxy entry in `proxies.json` (Pool or custom) may carry `quality` (`dead`, `rotating` or `slow`) and `quality_since` (UTC,
set when the mark appears or changes kind). Speed pass: inside the rebalance loop, right after the
rebalance step, at most every `PROXY_SLOW_INTERVAL_S` (default 1800 s, floor 600 s; unset, bad or `<= 0`
reads as 1800), the relay runs the sweep's Speed probe (`service/speed_probe.py`: 2× Cloudflare
`__down?bytes=100` + 1× 1 MB) through every Pool proxy holding Creators, every marked one (the recheck)
and up to 12 idle ones (least recently probed first), and through every custom proxy holding Creators or
marked plus up to 12 idle custom ones (small probes only, no 1 MB, so no Mbit/s check; each stops 45 s
before the deadline, leaving time for the Pool's quality moves); down proxies are skipped; 4 workers, one
120 s deadline. A result is dropped when the proxy was deleted or its endpoint edited meanwhile, and an
endpoint edit clears the proxy's mark and health history. Per proxy, worst first: a transport or proxy error (connect, CONNECT/auth
refusal, timeout) marks `dead`; an exit IP that changed within the probe or since this relay's previous
probe of it (same family only, kept hashed in memory) marks `rotating`; under 8 Mbit/s or over 1500 ms
marks `slow`; a clean probe clears the mark. An HTTP status from Cloudflare (429, 403, 5xx) or a probe cut
by the deadline sets and clears nothing. When 4+ probes of one group (the Pool, or one owner's custom
proxies) finished and more than half read `dead`, that group gets no `dead` mark (the probe's own path is
down, `shared_failure=1`); when the same holds over the whole pass, groups with fewer than 4 finished probes
get none either (a small Agency is not marked dead during a Cell-wide outage). `proxies.json` is written once per
pass and only when a mark changed; a mark write reconnects nobody. Picks: failover and attach skip
`dead`-marked proxies (attach's never-lose-a-login fallback may still bind one; an outage failover with
no other target retries once with them tried last, log `proxy <label>: no target outside excluded
labels, retrying with them avoided`) and try `rotating`/`slow` ones last within their tier, beside the
recently bad ones; the rebalance never moves anyone onto any marked proxy. Quality move: a bound Pool
proxy read `rotating`, `slow` or sluggish (clean but under 20 Mbit/s or over 600 ms; never marked, never
counts toward `herd`) on two passes in a row (this one included) has its Creators moved through
the failover path, same move brake, deactivated Creators left, only onto a proxy that answers the
reachability probe and then probes at least 20 Mbit/s, at most 600 ms, same exit (at most 3 target
probes per source; a proxy read sluggish this pass is never a target). No such target, more than half the pass's finished probes rotating or slow (`herd=1`),
or 3 sources already moved this pass: nobody moves, the next pass retries. A `dead` mark never moves
anyone by this path (outages stay the failover's). Streaks and previous exits live in memory only (a
restart costs one pass). Off, or `PROXY_REBALANCE_INTERVAL_S=0`: no passes, every pick ignores marks,
marks already in the file stay. Relay log (labels only, never host, credentials or exit IP): `proxy speed
pass: probed=<n> dead=<d> rotating=<r> slow=<s> capped=<c> mb=<m>[ shared_failure=1][ herd=1]` (`mb` =
megabytes the pass downloaded), `proxy quality: <label> marked <kind> (<mbit>Mbit/<ms>ms | <error class>
| exit_changed)`, `proxy quality: <label> mark cleared`, `proxy quality move: moved <account> <from> ->
<to> (<slow|rotating|watch>)` (the sweep files it as info beside rebalance moves and `proxy_swaps` counts it),
`proxy quality move: <label> nobody moved (<reason>)`. The Proxy-health digest's `proxy_speed` line adds
` marked=<N>`: probed rows (bound plus the 12-row idle sample) whose proxy carries any mark.

Not done, on purpose: no fail-back, no per-call rotation, no automatic replacement of a
proxy that stays dead (replace its env entry; the sync rebinds its Creators).

## Paste many at once

```
POST /admin/proxies/bulk
  {text, scheme?="http"}            # one proxy per line; blank lines and lines starting with # are skipped
  → {added:[{label, host, port, scheme, username?}], errors:[{line, text_redacted, reason}]}
```

Accepted line formats (whitespace-trimmed; a trailing `label` after a space or tab is optional):

| line | parsed as |
| --- | --- |
| `scheme://user:pass@host:port` | scheme from the line |
| `user:pass@host:port` | body `scheme` |
| `host:port:user:pass` | body `scheme` (the common provider export) |
| `host:port@user:pass` | body `scheme` |
| `host:port` | no auth |

Label defaults to `host:port`; an existing label is upserted (same as `POST /admin/proxies`).
Each line is tested before it is saved (the OnlyFans reachability probe decides; the 1.1.1.1 trace only
fills the egress IP and country): a failing line is not saved (an existing label keeps its old creds); a
new label whose probe did not finish within 30 s is saved untested, an existing one is kept. A save
re-checks ownership under the registry lock. When two
lines share a label the later wins and the earlier gets an error.

### Web UI

- `ProxiesTable` (`/creators/proxy`) has a **Paste proxies** box: textarea + scheme select
  (http default) + **Add all** → `POST /admin/proxies/bulk {text, scheme}`. It shows
  "Added N: labels" and one `Line n: reason` row per error, then invalidates `proxies`.
  The textarea is kept when any line failed, cleared otherwise.
- `PasteCurlCard`'s proxy select ends with **Paste a new proxy…**, which reveals one
  input. The card first posts `{text: line, scheme:"http"}` to `/admin/proxies/bulk` and
  uses `added[0].label` for its usual assign step; a bulk error (or no `added`) is shown
  as the card's error and the bootstrap is not sent. When the Add creator flow picked
  Inflowwww proxy, the select is hidden and the card's `attach` prop does the pool bind in
  the same attach step. A failed attach (custom or pool) is shown in the card with
  **Retry** (re-runs bind + reload; a bind that worked but a reload that failed says so)
  and **Continue** (goes on without the proxy, still queueing "Onboard recent" if ticked).
- The pasted text can hold proxy passwords: it lives only in component state and POST
  bodies, never in a query key, mutation variable or URL.
