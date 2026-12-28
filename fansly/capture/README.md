# Fansly CDP capture rig

Records what a `.har` structurally cannot: **WebSocket frames**. The HAR spec
carries the WS handshake and stops there, and DevTools' "Save all as HAR" drops
the frames silently — so `PARITY_SPEC §5` (Fansly's realtime channel) was never
capturable as a HAR no matter how carefully anyone clicked.

## Use

```bash
./start_chrome.sh                      # real Chrome, throwaway profile, CDP on :9222
                                       # log into fansly.com in THAT window (once — profile persists)
../../venv/bin/python -u record.py --name <run> --verbose &
PORT=<rig port> ../../venv/bin/python drive.py nav https://fansly.com/messages
PORT=<rig port> ../../venv/bin/python drive.py shot /tmp/p.png     # look at the page
PORT=<rig port> ../../venv/bin/python drive.py links               # every clickable + its routerLink
touch out/<run>/STOP                   # stop; prints a summary
```

`drive.py` has no default port and refuses `PORT=9222` (the unrelated Chrome), so it
drives a rig Chrome on its own port (the creator rig is :9223 in RECIPES).

## Second site (Fanvue)

Site hosts live in `sites.py` (`FANSLY`, `FANVUE`); `CAPTURE_SITE` picks one, unset = `fansly`,
and every script and child process reads it. Per site: mirror plan (`mirror_plan.json` /
`mirror_plan.fanvue.json`) and its required list, capture port (:9231 / :9261), user-media hosts kept out of `assets` (`cdn3`/`mediav2` / `media`), telemetry fakes (exact
path, plus per-host path prefixes for Fanvue's Pusher/OneSignal/Firebase), and the chat rule (Fanvue
opens a chat as `/messages?chat=<id>`). Every drive verb on a reserved capture port requires
the matching site and its armed gate. Fanvue routes and telemetry labels: `docs/fanvue-mirror-routes.md`.
Fanvue has no default port (`start_chrome.sh` and `record.py` need one, 9222 refused), its own root
`~/Downloads/fanvue-live-capture` and its own profile `~/.cache/capture-rig/fanvue-chrome-profile`:

```bash
export CAPTURE_SITE=fanvue
PORT=9261 ./start_chrome.sh            # log into fanvue.com in THAT window
../../venv/bin/python -u record.py --port 9261 --name <run> --verbose &
PORT=9261 ../../venv/bin/python drive.py nav /                 # https://www.fanvue.com only under a gate
../../venv/bin/python gate.py selftest --port 9261             # then run / watch / stop / audit as below
```

The On-open fakes and the unread/identity readers are still Fansly API paths; Fanvue needs its own
once logged-in traffic is seen, so until then a Fanvue chat (`?chat=`) and `{username}` pages are refused.

MYM (`CAPTURE_SITE=mym`): creator Chrome `PORT=9263` (web origin `https://creators.mym.fans`, profile
`~/.cache/capture-rig/mym-chrome-profile`), fan Chrome `PORT=9264 PROFILE=~/.cache/capture-rig/mym-fan-chrome-profile`;
own root `~/Downloads/mym-live-capture`; Sentry, RudderStack, GA4 and CookieFirst beacons are faked (`sites.MYM`).
`drive.py` loads MYM's `mirror_plan.mym.json` through `SITE.plan_path`. See `docs/mym-mirror-routes.md`.
Live capture still needs On-open fakes, identity and unread readers, and plan coverage requirements.
Thread navigation is refused until the gate can verify zero unread.

## LoyalFans

`CAPTURE_SITE=loyalfans` (`sites.LOYALFANS`): creator Chrome `PORT=9273`, fan Chrome
`PORT=9274 PROFILE=~/.cache/capture-rig/loyalfans-fan-chrome-profile`; web and API share
`https://www.loyalfans.com`; root `~/Downloads/loyalfans-live-capture`. GA4, player-log and Firebase beacons are
faked. LoyalFans marks chats read and answers friend requests over GET, so `session_paths` refuses those.
Its inbox, counters and earnings are POST reads; a POST halts the gate unless `read_posts` lists it (each entry
needs a `read` row under "Read-POST evidence"). Routes and evidence: `docs/loyalfans-mirror-routes.md`.

- `gate.py run --port 9273 --accounts <file>`: your own 0600 JSON file outside any git checkout,
  `{"expect": {"role": "creator", "uid": "..."}, "own_fan": {"uid": "...", "slug": "..."}}` (`own_fan` optional).
  Another account signed in stops the session; `save` is refused until the session proved exactly one identity.
- A thread GET marks the chat read, so only `own_fan`'s exact uid passes (`own_thread` in the log); mark-read and gallery
  calls stay refused for everyone.
- The two profile tabs that put the handle in the path (`profile_reads`) load only for our own creator's exact handle (`own_profile` in the
  log). The handle is never typed: it is the creator identity whose uid the session expected, proved in this session or an earlier one under
  the same root (`proved_creator`; a fan session needs the earlier one). No proof, or two that differ, halts those POSTs like any
  unlisted one. An `own_profile` key left in an old accounts file is ignored.
- Unread comes from the inbox POST. An answer to a filtered or paged request, or one with an unreadable row, is stored `partial`: it can show that a chat
  was read, but not that a missing chat is gone, and it never opens a chat page.
- Chat pages open only by `nav '/messages/w/{slug}'` (typed as is; the rig fills in `own_fan`'s slug) at zero unread, once `thread_verifiable` is `True`. A click on a chat
  link, inside a chat list, or anywhere under `/messages` while `inbox_list` is unset is refused.
- `drive.py theme dark|light` sets the theme in the page only; a dark plan row saves dark only, every other row light only.

## Third site (privacy.com.br)

`CAPTURE_SITE=privacy` (`sites.PRIVACY`): creator rig :9265, fan rig :9266, no default port, root
`~/Downloads/privacy-live-capture`, profile `~/.cache/capture-rig/privacy-chrome-profile` (fan:
`PROFILE=~/.cache/capture-rig/privacy-fan-chrome-profile`). `api_origin` is
`https://service.privacy.com.br` (pass A). Telemetry fakes (Zaraz, `/api/log-exception`, Google/DoubleClick
`ccm` collect, `/api/track`) and the on-open `mediavideotoken/generate` fake are from pass A; every other write, `/api/theme` included, halts. Plan:
`mirror_plan.privacy.json`; routes and labels: `docs/privacy-mirror-routes.md`. `gate.py plan --check`
checks the active site's plan. Selectors pierce open shadow roots (Privacy's UI is web components).

```bash
export CAPTURE_SITE=privacy
PORT=9265 ./start_chrome.sh            # owner signs in to privacy.com.br in THAT window
../../venv/bin/python gate.py selftest --port 9265
```

`record.py` and `drive.py` run side by side — driving the page is itself
recorded.

## Mirror capture

A read-only copy of every page and State in `mirror_plan.json`, taken from the owner's
signed-in creator Chrome with the Capture gate (`gate.py`, ADR-0065) armed throughout.
The live run is the coordinator's alone, never an implementer's. Creator Chrome CDP
:9231 only — never :9222 or :9232. Every process at `nice -n 10`.

**Never (re)launch the creator Chrome with `start_chrome.sh` during a capture; it opens
Fansly ungated.** If that Chrome dies mid-capture, stop, relaunch it with no Fansly tab,
and start again from `blank`.

Every blank (`blank`, halt, watchdog trip, `stop`) stops service workers, crashes every iframe and
each web tab's renderer, then loads about:blank. A brief "Aw, Snap!" is expected. Crashing is what keeps
pagehide beacons and keepalive fetches from leaving. A crash that is still unconfirmed after one
retry, or a web tab still open after the last pass, is logged as `blank_unconfirmed`: the audit fails,
and `blank` / `stop` exit 3. On a halt, the gate waits for the blank to finish before it exits.

Live run order (`R=~/Downloads/fansly-live-capture`, outside the repo):

1. `gate.py blank --port 9231` — no Fansly page is live before the gate arms.
2. `gate.py selftest --port 9231 --root $R` — five cases on localhost; refuses while a Fansly tab is open.
3. `gate.py run --port 9231 --root $R --fan-account-id <id> &` and `gate.py watch --port 9231 --root $R &`;
   `run` refuses while any Fansly target is open (re-run step 1); wait for `ports/9231.json` `armed: true`.
4. Check the shown theme is light; if not, under the armed gate `nav /settings/display` and
   `tclick '[class*=setting] [class*=btn]'` (client-side, zero writes; `save` refuses non-light). Flip it
   back the same way before `stop`.
5. Tracer: `PORT=9231 drive.py nav /messages` (baseline unread observation), then for each `tracer` plan
   entry `nav` / `tclick` / `wait` / `save`, then `nav /messages` again → `gate.py stop --port 9231` →
   `gate.py audit --root $R --session <id>` must pass.
6. Spot-check the tracer metas (`canvases`, `shadow_roots`, `iframes`) and screenshots against the saved
   html, and the page named by any unverified-fake warning; write "Tracer facts" into RECIPES (names
   only). Phase 3 and 4 code starts only after this.
7. Later: the remaining plan entries, in as many gate sessions as needed, same pattern, each audited. A
   failed entry is re-run alone under a new session; a re-save replaces the earlier one.
8. `gate.py manifest --root $R` → `"complete": true` and `audit.passed: true` before the real generator run.
   `complete` also needs `identity_conflicts: 0` (count of creator or fan identities that disagree across
   passed sessions; never the values), and a skip counts only when its session passed its audit.
   A session passes only with an `audit.json` written under the current `CAPTURE_SITE` (older ones: re-audit).
9. One CAPTURE_LOG entry per session: counts, audit verdict, new On-open writes; no identity values.

Drive verbs under the gate (`PORT=9231 drive.py <verb> --root $R`): on :9231 every verb needs a fresh armed
gate, and while any gate session is open only `nav`, `list`, `shot`, `links`, `text`, `probe` (each match: visible, tag, class, text) and the mirror verbs
run (`eval`, `click`, `focus`, `type`, `insert` are refused). The mirror verbs: `tclick <sel>`
(trusted click, opens CDK menus), `key <Escape|Tab|Arrow*>`, `wait [--gone] <sel> [--timeout s]`,
`save <id> --state <page|name> --opener <sel> --settled <sel> [--reset-key K | --reset-click <sel>] [--reset-gone <sel>] [--settle-cap s] [--no-settle]`
(a State needs one reset (Fansly dropdowns ignore Escape, so use `--reset-click` on the opener) plus `--reset-gone`; files are kept only once the State closed;
after `--settled` the page must settle before the snapshot: no new resource entry over ~1 s, no visible element matching the site's `skeleton_selector`
(open shadow roots included), composed text length + hash equal across two reads (digit runs folded, so countdowns and clocks settle); past `--settle-cap` (default 20 s) nothing is written, one
`{id, session, reason, waited_s, at}` line goes to `unsettled.jsonl` and the save is refused; `--no-settle` is for tests and debugging only;
a tab on a login page or one of the site's out routes, even after a same-host redirect, is refused; the document is read in ordered 1 MiB slices after an
in-page UTF-8 length and sha256, and nothing is written unless the reassembled bytes match both), `assets` (CSS, fonts, SVG
from the resource tree into `static/`, never the site's user-media hosts; stylesheet `url()` fonts `.woff2`, `.woff`, `.ttf`, `.otf`;
exits 1 when any wanted asset failed), `skip <id> --reason <text> --tried <sel>...`
(optional entries only). Every verb acts on the capture tab the gate recorded; `nav` goes to
`https://fansly.com` only, and any `/messages/<id>` path is refused unless the gate's latest
`/messaging/groups` observation shows that thread at zero unread.

`gate.py plan --check` validates the site's plan (unique ids, a State's parent is a page, at most 5
tracer pages and a tracer State, every ticket 01 route and State except the deferred nested States).

Capture folder: `selftest.json`, `ports/<port>.json`, `sessions/<id>/` (gate log, heartbeats, markers,
unread, identities, audit), `pages/<id>.{html,meta.json,png}`, `static/`, `assets.json`,
`skipped.json`, `unsettled.jsonl`, `manifest.json`.

**Refresh after a Fansly release:** no automation. Re-run the capture into a fresh root, tracer first
(the bundle hash changes), then the remaining entries and `gate.py manifest`, then the generator, by hand.

## Output (`out/<run>/`, gitignored — contains a live session token)

| file | what |
|---|---|
| `ws.jsonl` | every WS frame both directions + handshake headers |
| `http.jsonl` | request/response pairs with bodies for the API hosts; cookie, auth/token headers and URL-header query values masked; secret-named URL, form and JSON values, and every value kept in `credentials.jsonl`, masked in all three `.jsonl` files (again at stop) |
| `credentials.jsonl` | 0600, raw `Authorization` request headers (for `privacy/bootstrap_from_capture.py`) and the first raw URL that carried each secret parameter |
| `events.jsonl` | raw CDP target events, as a backstop |
| `summary.txt` | sockets, frame counts, endpoints touched |

## Two design choices that are load-bearing

**Browser-level `Target.setAutoAttach(flatten=True)`, not a per-page session.**
It catches pages, iframes, workers AND service workers, and re-arms on every new
target. Fansly runs `ngsw-worker.js` (Angular's service worker) — a per-page CDP
session, which is what `playwright.new_cdp_session` hands you, cannot see it.
`waitForDebuggerOnStart` is on so a worker cannot run a line before Network is
enabled; that is the difference between catching a socket's opening frames and
joining it midway.

**One reader task owns `ws.recv()`.** `await cdp.send(...)` parks on a future
that only the reader can resolve. The first version awaited its own reply with
nothing draining the socket and deadlocked on the very first command.

## Fansly realtime protocol (captured 2026-09-01)

```
wss://wsv3.fansly.com/?v=3        Origin: https://fansly.com, no auth headers
OUT  {"t":1,"d":"{\"token\":\"<session token>\",\"v\":3}"}    ← d is DOUBLE-encoded JSON
IN   {"t":1,"d":"{\"session\":{...,\"websocketSessionId\":\"...\"}}"}
OUT  p                                                        ← keepalive, a bare literal
IN   {"t":2,"d":"{\"lastPing\":<ms>}"}
```

Auth is **in-band** and uses the same `token` the login extension already writes
to `fansly_session.json` — no new credential is needed to open this socket.
`t` is the message type; 1 = auth, 2 = ping/pong. Event type codes for inbound
message / typing / notification are NOT yet captured (they need a real event to
fire while recording).
