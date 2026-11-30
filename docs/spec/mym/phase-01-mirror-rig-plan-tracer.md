# Phase 01 — Mirror rig, plan and tracer

**Objective.** `CAPTURE_SITE=mym` drives MYM's own Mirror plan behind a Capture gate that knows MYM's On-open writes, thread paths, out-of-scope routes and identity/unread reads, and one audited tracer session on the creator rig Chrome :9263 has passed the Gate audit with every tracer row saved (Mirror recipe steps 0-2).

## Problem Statement

The coordinator wants to copy MYM's creator UI the way Fansly and Fanvue are copied, but the capture rig only half knows MYM. `sites.MYM` exists with its telemetry fakes and a 168-row plan (`mirror_plan.mym.json`, chunk 1), yet under `CAPTURE_SITE=mym`:

- `drive.py` and `gate.py plan` still load Fansly's `mirror_plan.json`, and `gate.py plan --check` checks Fansly's ticket 01 list (measured: `CAPTURE_SITE=mym gate.py plan --check --plan mirror_plan.mym.json` fails with 90 errors, every one a Fansly route or State);
- `drive.CAPTURE_PORT` is 9231 (`fansly/capture/drive.py:58`), so :9263 gets none of the creator port's strict guard: with no gate session, `guard(9263, "nav", …)` returns no refusal (measured by the adversary);
- `nav /app/chat/<id>` is not refused, so a nav could open an unread thread and fire MYM's read receipt (`POST styx /v1/chats/{fan}/ack`), which the gate would halt only after the fact;
- every GET continues (`gate.decide`, `fansly/capture/gate.py:157-158`), including `GET /app/login?logout=true`, MYM's logout route (`docs/mym-mirror-routes.md:112`); a sign-out revokes the refresh token the Relay holds (ADR-0082);
- the On-open fakes and the identity/unread readers are Fansly API paths on one host, while MYM splits identity (`api.mym.fans/creators/me`) from chats (`styx.mym.fans /v1`), so the Gate audit can never pass (it needs two unread observations);
- `redact_path` redacts only known usernames and 9+ digit runs (`gate.py:182-193`), and the creator's `/creators/me` id is a 36-char uuid (ticket 08 item 1, measured), so MYM ids would reach `gate.jsonl` in clear;
- the snapshot's bundle hash regex misses MYM's SPA entry, so tracer metas carry an empty hash.

Ticket 08 (`.scratch/mym-relay/issues/08-first-logged-in-sitting.md`) has already run its first sitting: items 1-3, 6 and 7 are measured (creator signs in with no captcha or MFA; Amplify Cognito cookies; Bearer access token works from Python; refresh rotation off). Items 4-5 are parked: an uncertified creator's profile shows "under construction" to the fan, so the fan cannot follow or message it, and the creator's `/v1/chats` is `{data: []}`.

## Solution

Two tiers of work. Before login: adopt the Fanvue thread's per-site Site fields for MYM once they land on main, and the three fields MYM needs that the Fanvue thread owns (plan.md:13); guard MYM thread paths and out-of-scope routes; redact non-digit ids; record MYM's bundle hash; set the plan's tracer marks to the plan's tracer list; keep the self-test's fake case site-independent. After login: rig probes (response shapes and open-time writes, names only) run under an armed gate; MYM readers and On-open fakes are built on those shapes; the gate self-test and a dry run pass on :9263; then the tracer session runs and its audit passes. Every audited step needs at least one chat on the creator inbox, which needs MYM certification first (ticket 08 item 4), so the dry run and tracer wait for it.

## User Stories

1. [pre-login] As the coordinator, I want `CAPTURE_SITE=mym` to make `drive.py`, `gate.py plan` and `gate.py manifest` load `mirror_plan.mym.json` by default through the adopted `load_plan` default, so that a MYM sitting never drives Fansly's plan. Running the manifest is Phase 02's.
2. [pre-login] As the coordinator, I want `gate.py plan --check` under MYM to check against MYM's own required list, frozen as literal tuples in the Site, so that the check stops failing on Fansly's ticket 01 routes and a later plan edit that drops a row fails.
3. [pre-login] As the coordinator, I want MYM's `capture_port` to be 9263, so that :9263 gets the creator port's strict guard (every verb needs an armed gate); `PORT` stays explicit (`PORT=9263` creator, `PORT=9264` fan), as `drive.guard` refuses an unset `PORT` today.
4. [pre-login] As the coordinator, I want `drive.py assets` to skip MYM's user-media host label (`media`, `media.prod-v2.mym.fans`) and keep the build CDN (`cdn.mym.fans`), so that no creator media lands in the Mirror's static assets.
5. [pre-login] As the coordinator, I want MYM's out-of-scope routes (auth and flow paths) and link-harvest pages (`settings`, `studio`) set on the MYM Site, so that the manifest's audited-route harvest follows the SPA hubs that link to the legacy pages.
6. [pre-login] As the coordinator, I want MYM to keep the plan's existing placeholder labels (`groupId`, `postId`, `albumId`, `listId`, `coperformerId`), so that the 168-row plan stays valid without a rewrite.
7. [pre-login] As the Fansly and Fanvue owners, I want every existing Fansly and Fanvue table row to pass unchanged, so that MYM's fields cost the other sites nothing.
8. [pre-login] As the coordinator, I want `nav` to any `/app/chat/<id>` path (and every deeper path under it) refused unless the gate's latest unread observation shows that chat at zero unread, so that a nav never opens an unread thread.
9. [pre-login] As the coordinator, I want every MYM thread nav refused while no MYM unread reader exists, so that the guard is safe before the reader lands.
10. [pre-login] As the coordinator, I want `nav /app/chat` (the inbox) allowed, so that the baseline and closing unread observations can be taken.
11. [pre-login] As the coordinator, I want each saved page's meta to carry a non-empty bundle hash on both MYM SPA pages (`korben-creators/<hex>/assets/index-<hex>.js`) and legacy pages (`main.<hex>.js`), so that a MYM release is visible in the metas.
12. [pre-login] As the coordinator, I want the plan's tracer marks to be the plan's tracer list (home = `profile`, `chat/thread` at zero unread with its `state-action-menu`, `push/configuration`, `cloud`, `settings`), with the chat list visited and saved in the same session as a plain row, so that the tracer covers what the plan names within the five-tracer-page rule.
13. [pre-login] As the coordinator, I want a table row that pins MYM's tracer marks, so that a later plan edit cannot drop one silently.
14. [pre-login] As the coordinator, I want the rig README's MYM paragraph and LAUNCH's status and run order (its "run `/app/incomes` (tracer) first" line) to say which per-site fields are in, which wait for login, and that `legacy/incomes` is Phase 02's first legacy row, not the tracer, so that the next sitting starts from the truth.
15. [logged-in] As the owner, I want to start the creator Chrome with `CAPTURE_SITE=mym PORT=9263 ./start_chrome.sh`, sign in at `/app/login` (measured 2026-11-30: no captcha, no MFA prompt; handle any that appears by hand), deny optional cookies, close every MYM tab and leave Chrome running, so that the gate arms on a signed-in Chrome with no MYM page live.
16. [certified] As the owner, I want the Sandbox creator populated before any audited session (Phase 02 story 1's seed list: profile posts, MYM Cloud media, one Push), and the fan Chrome on :9264 (its own `PROFILE`, opened on `mym.fans/app` by hand) to seed at least two chats: one read by the creator before the gate arms (zero unread, the tracer thread) and one left unread and never opened (the positive control), so that a tracer thread exists and the audit's unread rules have something to catch.
17. [logged-in] As the owner, I want to check in DevTools that `GET api.mym.fans/creators/me` shows the capture creator, and stop on a wrong user, so that one account is captured (rule 7).
18. [logged-in] As the coordinator, I want ticket 08's measured answers (items 1-3, 6, 7) read before any logged-in build ticket, and items 4-5 read once certification lands, so that readers and fakes are built on observed shapes, not guesses. Phase 03 story 29 owns ticket 08 and its `## Answer`; Phase 01 does not re-run it.
19. [logged-in] As the coordinator, I want the rig's own probes: the value shapes (types and key names only) of `/creators/me`, `GET styx /v1/chats` (unfiltered) and `/v1/chats/status_counts`, which chat field holds the fan id and whether a chat id equals it, and the names of writes that fire when each tracer page opens, so that the reader and fake tickets have their inputs. The open-time-write probe runs only under an armed gate after blank and selftest; each page is opened by plain `nav`, each halt names one write, and a halt-named write counts as open-time only when it fires on that plain nav with no click. The chat-row half (which field holds the fan id, chat id == fan id) needs a first chat and runs at `[certified]`; the inbox is `{data: []}` until then (ticket 08 item 5).
20. [logged-in] As the coordinator, I want the rig probe answers written as names and types only under a `### Rig probe answers` heading in the "Only learnable logged in" section of `docs/mym-mirror-routes.md`, each line naming its tracer row or endpoint, so that later Phases read them without touching the capture root.
21. [logged-in] As the coordinator, I want each tracer row sorted into logged-in or certified from ticket 08 item 7 (measured: the uncertified creator reaches chat (empty), Studio, new post, new Push, Cloud, settings), so that rows that open now are probed now.
22. [certified] As the coordinator, I want the Capture gate to record the creator identity from `GET api.mym.fans/creators/me` and the fan identity from the chat row whose fan id equals `--fan-account-id` (the fan's JWT `sub` read on the fan rig, since fan `styx /v1/users/me` answers 403, ticket 08), into the session's `identities.json` with role, username, display name and account id, so that log redaction and the Mirror guard know the values to hide.
23. [certified] As the coordinator, I want the Capture gate to turn each unfiltered `GET styx /v1/chats` response (no `query` or `status` parameter) into one unread observation `{chat id: unread count}` in `unread.jsonl`, so that the Gate audit's unchanged-unread rule and the thread guard work for MYM unchanged and never compare filtered subsets.
24. [logged-in] As the coordinator, I want the gate's response-stage interception to cover reader paths on more than one host, so that identity on `api.mym.fans` and chats on `styx.mym.fans` are both read.
25. [logged-in] As the Fansly owner, I want Fansly's three readers to behave exactly as today behind the same seam, so that a Fansly sitting is unaffected.
26. [logged-in] As the coordinator, I want On-open fakes keyed by origin and path template, so that `POST styx /v1/chats/{fan}/ack`, `/v1/seen-items/{key}`, `/v1/chats/{fan}/typing` and legacy `POST creators.mym.fans /api/story/{id}/display` are answered locally and never reach MYM.
27. [logged-in] As the coordinator, I want a write added to MYM's fake table only when story 19's probe or a gated halt shows it fires on a plain page open (ADR-0065's known On-open write), and Fansly's On-open paths not faked under MYM, so that MYM's table holds MYM's open-time writes only; any other halted write stays halting and its row is skipped with the reason.
28. [logged-in] As the coordinator, I want each MYM fake marked unverified until its real response shape is recorded, so that the Gate audit warns and names the page whose screenshot must be checked.
29. [logged-in] As the coordinator, I want every method outside GET, HEAD and OPTIONS that is not a listed fake (for example `POST /v2/chats/messages`, `/v2/pushes`, `/app/ajax/*`) to keep halting the session, so that nothing new is let through by the fakes.
30. [logged-in] As the coordinator, I want `gate.py selftest --port 9263` to pass its five cases under `CAPTURE_SITE=mym`, with its fake case served by a self-test-only On-open entry on the loopback origin, so that the gate is proven on this Chrome before any MYM page loads.
31. [certified] As the coordinator, I want a dry run (blank, `run` + `watch`, `nav /app/chat` twice, `stop`, `audit`) to pass with zero continued writes, so that nothing reaches MYM with the gate armed (recipe step 1).
32. [certified] As the coordinator, I want the tracer session in the README's live order (blank, selftest, `run` + `watch`, `nav /app/chat` baseline, each tracer row by `nav`/`tclick`/`wait`/`save`, the chat list saved, `nav /app/chat` again, `stop`, `audit`), so that the tracer is audited like Fansly's.
33. [certified] As the coordinator, I want the long-lived SSE stream (`GET styx /v1/messaging/events`) to stay open without halting the gate or stalling `wait`/`save`, shown by the tracer session's `gate.jsonl` holding a `continued` line for that path before the last tracer save, so that MYM's realtime does not break the sitting.
34. [certified] As the coordinator, I want the tracer metas (`canvases`, `shadow_roots`, `iframes`, `bundle_hash`) and screenshots spot-checked against the saved html, and any page named by an unverified-fake warning checked, so that Phase 02 starts from a tracer that rendered.
35. [certified] As the coordinator, I want "Tracer facts" (names only) added to `docs/mym-mirror-routes.md` and one MYM CAPTURE_LOG entry per gate session (counts, audit verdict, new On-open writes), so that the sitting is recorded with no identity values.
36. [logged-in] As the owner, I want only the coordinator to run the live sitting, agents never reading the capture root, and no identity value in a commit or log, so that live tokens and identities stay on my machine (rule 15).
37. [logged-in] As the owner, I want no click on `settings-logout` and no confirm in a `*-confirm` dialog (cancel only), so that the creator session and account stay intact (rule 14, Capture login).
38. [certified] As the coordinator, I want any tracer row that stays locked after the first audited session run in its own audited gate session once it opens, so that the tracer completes without re-running the rest.
39. [pre-login] As the owner, I want `nav` refused, and any request halted, whose path is one of MYM's out-of-scope routes (`/app/login`, `/app/login?logout=true`, `/app/connect/authorize`, …), so that no nav, click or redirect signs the Capture login out or reaches a consent flow.
40. [pre-login] As the owner, I want the gate's log and `drive.py` output to redact every known identity's account id (uuid or digits) as well as its username, so that MYM's non-digit ids never reach `gate.jsonl` or the terminal.

## Implementation Decisions

- **Owns.**
  - `sites` (the Site registry): MYM's values for the Fanvue thread's per-site fields, and MYM's values for the three new fields below once the Fanvue thread lands them.
  - `gate`: `decide`'s On-open and out-route branches, the response-stage reader dispatch, MYM's readers, and `redact_path`'s account-id rule.
  - `selftest`: its fake case reads a self-test-only On-open entry on the loopback origin, set only in self-test mode.
  - `drive`: `nav_refusal`'s thread and out-route guard, and the snapshot's bundle hash.
  - `mirror`: unchanged in code; it reads the plan path, placeholders and required list from the Site once the Fanvue rig lands.
  - `mirror_plan.mym.json`: tracer marks only.
  - The table-test scripts `fansly/test_capture_gate.py` and `fansly/test_capture_drive.py`.
  - The docs `docs/mym-mirror-routes.md` (Rig probe answers, Tracer facts), the MYM paragraph of the rig README, `.scratch/mym-manager-mirror/LAUNCH.md` status and run order, and MYM entries in the rig CAPTURE_LOG.
- **Adopted per-site fields (Fanvue thread, branch `feat/fanvue-mirror-prep` today, adopted only once on main).** MYM's values:
  - `capture_port=9263`; `plan="mirror_plan.mym.json"`.
  - `required_routes` and `required_states`: literal tuples in `sites.py`, equal today to every page url (68) and State id (100) in the MYM plan. Fanvue's lists are literal tuples equal to its plan (rung 3), so a dropped plan row fails the check; deriving them at runtime would make it circular.
  - `placeholders` = the five labels the plan already uses.
  - `out_routes` = the auth/flow paths the routes doc puts out of scope.
  - `link_pages=("settings", "studio")`; `user_media_labels={"media"}`; `telemetry_prefixes=frozenset()`; `thread_query=None`.
  - No MYM work starts on these before the Fanvue rig merges. MYM never ships a parallel version of them.
- **Three new Site fields: the Fanvue thread owns them (plan.md:13).** The thread path, On-open table and reader table below are the field shapes MYM needs; the coordinator hands them to the Fanvue thread, and MYM fills its values only once they land on main. Until then, the logged-in build stories (22-30) wait.
  ASSUMPTION: overturned if the owner lets the MYM thread add them after the Fanvue merge.
- **Thread path.** The leading path segments before a thread id: Fansly and Fanvue `("messages",)`, MYM `("app", "chat")`. `nav_refusal` refuses any path with those leading segments plus at least one more, unless that segment is a chat at zero unread in the latest observation. Fanvue's `thread_query`, when set, still wins. With no observation, every thread nav is refused.
- **Out-route guard.** `nav_refusal` refuses a path (and query) that matches an `out_routes` entry, and `decide` fails and halts any request, GET included, to the Site's web origin whose path matches one. It uses the adopted `out_routes` field, not a new one. A session-expiry redirect to `/app/login` halts too, which is correct: the session is dead.
- **On-open table.** It maps (origin, path template) to (reply factory, provenance). A template's `{name}` matches exactly one segment, the plan's own rule.
  - Fansly's five entries move into FANSLY unchanged.
  - FANVUE keeps today's behaviour: the same five on its own API origin. The Fanvue thread may change that; MYM does not.
  - MYM's entries: the four writes in story 26, each with a minimal success reply and provenance `unverified`, plus any write story 27 admits.
  - Self-test mode adds one entry, `POST /api/v1/message/ack` on the loopback origin, so `selftest`'s fake case (`fansly/capture/selftest.py:327-332`) passes for every site. It is never present in `gate.py run`.
  - A fake matches only POST to its own origin. Everything else follows `decide` as today: GET, HEAD and OPTIONS continue unless out-routed; every other method halts.
- **Reader table.** Each entry is (origin, path, role, parser): role `creator`, `fan` or `unread`. The parser takes a decoded JSON body and the request URL, and returns an identity dict or an unread map, or None.
  - The gate builds its response-stage `Fetch` patterns from this table instead of from `api_origin` plus Fansly's paths.
  - Fansly's three readers become FANSLY's entries.
  - MYM's parsers are written only after the rig probes give the shapes (no MYM-shaped parser before capture).
  - The MYM unread parser returns None for a `/v1/chats` URL with a `query` or `status` parameter, so observations are comparable.
  - Unread keys are the chat-path segment (story 8 compares them to the nav path). A chat with no integer count but a read flag maps to 0 when read and 1 when unread.
- **Redaction.** `redact_path` also replaces any segment equal to a known identity's `accountId` with `{id}`. The creator id is a uuid (ticket 08 item 1), so the digit rule alone misses it.
- **Bundle hash.** One snapshot pattern matches both `main[.-]<hex>` and `korben-creators/<hex>`. It is held as a drive-level constant and interpolated into the snapshot script, so a Python table can run it. Legacy and SPA pages carry different hashes; making that fit the manifest's one-build rule is Phase 02's.
- **Tracer marks.** `profile`, `chat/thread`, `chat/thread/state-action-menu`, `push/configuration`, `cloud`, `settings`. That is 5 pages and 1 State, so `check_plan` still passes. `chat` and `legacy/incomes` lose their marks. `chat` is still visited for the baseline and closing observations and saved as a plain row in the tracer session. LAUNCH's run order changes with them; Phase 02's spec still calls `/app/incomes` "the tracer" (Phase 02 story 7) and is flagged to the coordinator.
- **Ticket 08.** Owned by Phase 03 (story 29) and already run for items 1-3, 6, 7. Phase 01 reads its answers and adds only story 19's rig probes. The Relay items (refresh, header omission, SSE delivery, MCP) are not Phase 01's.
- **Certification gate.** The Gate audit fails with "no thread was seen in two observations" on an empty inbox (`fansly/capture/audit.py:111-112`), and the creator's inbox stays empty until MYM certifies it (ticket 08 item 4). So the dry run, the tracer and their audits are `[certified]`; the audit rule is not relaxed for MYM.
  ASSUMPTION: overturned if the owner wants pre-certification tracer rows under an audit that waives the unread rule on an inbox measured empty in both observations.
- **Live sitting rules.** Coordinator only; nice 10; only :9263 (and :9264 for the fan); never relaunch Chrome with `start_chrome.sh` mid-sitting. MYM has no dark theme, so the README's theme step is skipped. The capture root is `~/Downloads/mym-live-capture`.
- **Schema.** None: no database, no migration.
- **Contracts.** These cross from the gate to the audit and Phase 02, and stay as they are:
  - `unread.jsonl` lines `{"ts": float, "groups": {str: int}}`;
  - `identities.json` as a list of `{role, username, displayName, accountId}` strings. MYM account ids are not digits (creator uuid, measured); the generator's digits-only check is Phase 02's to adapt;
  - `selftest.json` `pass`;
  - `audit.json` `passed`;
  - page metas with `bundle_hash` and `session`.

  New Site fields default so that FANSLY and FANVUE rows pass unchanged.

## Testing Decisions

- **Seam 1 (pre-login and logged-in builds): the rig's table scripts.**
  - `fansly/test_capture_gate.py`. `mym_table` gains rows for: the site's default plan path and `plan --check` passing with no `--plan`; `plan --check` failing on a synthetic plan with one required State removed; `CAPTURE_SITE=mym` wiring of capture port and plan name; MYM On-open fakes fulfilled with `unverified`; Fansly paths halting under MYM; HEAD and OPTIONS continuing; a GET to `/app/login?logout=true` halting; `redact_path` turning a synthetic uuid account id into `{id}`; the self-test entry present only in self-test mode. Reader rows run on planted synthetic bodies built from the probe shapes and cover both hosts, fan selection by `--fan-account-id`, a filtered `/v1/chats` URL ignored, and an absent or malformed count. `plan_table` pins MYM's tracer marks.
  - `fansly/test_capture_drive.py`. `nav_table` gains MYM rows: thread refused with no observation, refused when the chat is unread, allowed at zero, inbox allowed, deeper `/app/chat/<id>/user-info` guarded, `/app/login?logout=true` refused. `guard(9263, "nav", …)` refused with no gate session under MYM. An asset table covers `media.prod-v2.mym.fans` (svg included) refused and `cdn.mym.fans` kept. A bundle-pattern table covers Fansly `main-<hex>`, MYM SPA and MYM legacy script URLs.
  - Every existing Fansly and Fanvue row stays green (measured 2026-11-30: both scripts pass on this branch).
  - Tests check external behaviour only: `decide` verdicts, `nav_refusal` and `guard` answers, `check_plan` errors, reader outputs, `redact_path` output.
- **Seam 2 (live sitting): the gate's own verdicts and the saved tracer.** `gate.py selftest` exit 0 (`selftest.json` `pass`), then `gate.py audit` exit 0 on the dry-run and tracer sessions named by id (`audit.json` `passed`, zero `continued_writes`), the tracer session's metas cover every tracer row with a non-empty `bundle_hash`, and its `identities.json` holds a `creator` and a `fan` entry. The positive-control chat keeps its unread count from baseline to close. These are the only live proofs; their numbers are read by the coordinator, counts only.
- **Prior art.**
  - The tables in `fansly/test_capture_gate.py`: `fanvue_table` and `mym_table` for site rows, `unread_parse_table` for reader parsing, `plan_table` for the Fansly tracer-marks assertion.
  - Fanvue's thread-query `nav_table` rows on `feat/fanvue-mirror-prep`.
  - The live run order in `fansly/capture/README.md`.
  - The tracer and audit spec for Fansly, `docs/spec/phase-02-fansly-mirror-capture.md`.

## Acceptance

```sh
cd "$(git rev-parse --show-toplevel)"
nice -n 10 venv/bin/python fansly/test_capture_gate.py   # [pre-login]
nice -n 10 venv/bin/python fansly/test_capture_drive.py  # [pre-login]
(cd fansly/capture && CAPTURE_SITE=mym nice -n 10 ../../venv/bin/python gate.py plan --check)  # [pre-login]
(cd fansly/capture && for s in fansly fanvue; do CAPTURE_SITE=$s nice -n 10 ../../venv/bin/python gate.py plan --check || exit 1; done)  # [pre-login]
(cd fansly/capture && CAPTURE_SITE=mym ../../venv/bin/python -c "
import tempfile, pathlib, drive, gate, mirror, sites
assert sites.current().plan_path.name == 'mirror_plan.mym.json' and drive.CAPTURE_PORT == 9263
assert drive.guard(9263, 'nav', pathlib.Path(tempfile.mkdtemp()), 0)[0]
assert drive.nav_refusal('https://creators.mym.fans/app/chat/123', [])
assert drive.nav_refusal('https://creators.mym.fans/app/chat/123/user-info', [{'groups': {'123': 1}}])
assert drive.nav_refusal('https://creators.mym.fans/app/chat/123', [{'groups': {'123': 0}}]) is None
assert drive.nav_refusal('https://creators.mym.fans/app/chat', []) is None
assert drive.nav_refusal('https://creators.mym.fans/app/login?logout=true', [])
u = '0b7c3f2e-1111-2222-3333-444455556666'
assert u not in gate.redact_path(f'/v1/chats/{u}/ack', [{'accountId': u, 'username': 'x'}])")  # [pre-login]
venv/bin/python -c "
import json
t = sorted(r['id'] for r in json.load(open('fansly/capture/mirror_plan.mym.json')) if r.get('tracer'))
assert t == ['chat/thread', 'chat/thread/state-action-menu', 'cloud', 'profile', 'push/configuration', 'settings'], t"  # [pre-login]
! grep -q "run \`/app/incomes\` (tracer) first" .scratch/mym-manager-mirror/LAUNCH.md  # [pre-login]
# manual: [logged-in] owner starts creator Chrome (CAPTURE_SITE=mym PORT=9263 ./start_chrome.sh), signs in, denies optional cookies, closes MYM tabs
# manual: [logged-in] owner checks GET api.mym.fans/creators/me in DevTools shows the capture creator; wrong user stops the Phase
R="$HOME/Downloads/mym-live-capture"
(cd fansly/capture && CAPTURE_SITE=mym nice -n 10 ../../venv/bin/python gate.py blank --port 9263)  # [logged-in]
(cd fansly/capture && CAPTURE_SITE=mym nice -n 10 ../../venv/bin/python gate.py selftest --port 9263 --root "$R")  # [logged-in]
grep -A3 "^### Rig probe answers" docs/mym-mirror-routes.md | grep -q "/creators/me"  # [logged-in]
# manual: [certified] owner populates the creator; fan Chrome :9264 seeds two chats: one read by the creator (tracer thread), one left unread (positive control)
# manual: [certified] coordinator runs the dry run and the tracer session in the README live order, noting each session id as DRY and TRACER
(cd fansly/capture && test -n "$DRY" && test -n "$TRACER" && test "$DRY" != "$TRACER" && for s in "$DRY" "$TRACER"; do CAPTURE_SITE=mym nice -n 10 ../../venv/bin/python gate.py audit --root "$R" --session "$s" || exit 1; done)  # [certified] both audits pass
venv/bin/python - "$R" "$TRACER" <<'EOF'  # [certified] tracer saved, hashed, identities found (prints ids only)
import json, sys, pathlib
root, sess = pathlib.Path(sys.argv[1]), sys.argv[2]
metas = [json.loads(p.read_text()) for p in (root / "pages").rglob("*.meta.json")]
metas = [m for m in metas if m.get("session") == sess]
want = {"profile", "chat", "chat/thread", "chat/thread/state-action-menu", "push/configuration", "cloud", "settings"}
got = {m.get("id") for m in metas}
assert want <= got, sorted(want - got)
assert all(m.get("bundle_hash") for m in metas if m.get("id") in want)
roles = {i["role"] for i in json.loads((root / "sessions" / sess / "identities.json").read_text())}
assert {"creator", "fan"} <= roles, sorted(roles)
EOF
grep -A3 "Tracer facts" docs/mym-mirror-routes.md | grep -q "bundle"  # [certified]
# manual: [certified] any tracer row that stayed locked runs in its own gate session once it opens, and its audit passes
```

## Depends on

None among the MYM Phases for pre-login work; Phase 02 depends on this one. Outside the Phases:
- the Fanvue thread's per-site rig merged to main (blocks stories 1-7, 39 and every adopted field);
- the Fanvue thread landing the thread-path, On-open and reader-table fields (plan.md:13; blocks stories 8-9 and 22-30);
- the owner's step 0: sandbox creator and fan accounts signed in on :9263/:9264 (done 2026-11-30, ticket 08; blocks stories 15, 17, 19-30);
- ticket 08's measured answers, owned by Phase 03 story 29 (stories 18-22 read them);
- MYM certification of the creator (only ID / Passport is left, owner-only; personal info, selfie with ID and 3 posts are done, measured 2026-11-30; MYM review up to 48 h): blocks stories 16, 19's chat-row half, 22-23, 31-35 and 38, since the fan cannot message an uncertified creator, the readers need a chat row's shape and the audit needs a chat.

## Out of Scope

- Fan-side Mirror, a second site key or a per-run origin override for `mym.fans`: owner question 6 is open and the plan's Mirror is creator-only.
- The remaining plan rows, running `gate.py manifest`, the generator, the control list and the app route: Phase 02.
- Fitting two bundle hashes (SPA plus legacy) and non-digit account ids into the generator's checks: Phase 02's generator.
- Learning the legacy Symfony pages' open-time writes (`legacy/incomes` first): Phase 02's first legacy row, in its own gate session.
- Serializing canvas, shadow-root or iframe contents: Phase 02's generator decides; Phase 01 only counts them.
- Dark-theme rows and the theme step: MYM has no dark theme (measured, routes doc). Phone rows are optional plan rows for Phase 02.
- Faking Hotjar: the owner denies optional cookies. Telemetry prefixes: exact pairs cover MYM's beacons. WAF allowlist entries: none measured for MYM.
- `record.py` changes: only if the tracer shows the SSE body breaks it, then as their own ticket.
- Ticket 08's Relay items (Cognito refresh, header omission, SSE delivery, id widths, MCP discovery): Phases 03-04.
- Font and icon licences (Font Awesome Free, Roboto, NN Nouvelle Grotesk): owner question 4, Phase 02's generator.
- Any login automation (captcha, MFA): the owner signs in; `remote_login_mym` is Phase 05.

## Further Notes

- Phase 01 reads ticket 08 rather than hosting it: Phase 03 story 29 owns it and items 1-3, 6, 7 are measured in `.scratch/mym-relay/issues/08-first-logged-in-sitting.md` (rung 1).
- The thread path, On-open table and reader table are field shapes handed to the Fanvue thread, which owns new per-site rig fields (rung 2, plan.md:13).
  ASSUMPTION: overturned if the owner lets the MYM thread add them after the Fanvue merge.
- MYM's required list is a literal tuple equal to today's plan rows (rung 3, Fanvue's literal lists).
  ASSUMPTION: overturned by an owner-given required list.
- MYM keeps the plan's Fansly placeholder labels (rung 5).
  ASSUMPTION: overturned if Phase 02's generator needs MYM-named placeholders.
- The plan's five tracer surfaces plus the thread menu fit the five-tracer-page cap by leaving the chat list unmarked as the baseline nav, the way Fanvue's plan does, and by dropping `legacy/incomes`, which the plan does not list (rungs 2, 3).
  ASSUMPTION: overturned if the owner wants a legacy page in the tracer.
- `link_pages` is `settings` and `studio`, the SPA hubs the routes doc measures linking to legacy pages (rungs 1, 3).
  ASSUMPTION: overturned if the tracer's link harvest shows another hub.
- The bundle hash is one snapshot regex alternation, not a Site field (rung 5).
  ASSUMPTION: overturned if a third site needs a pattern the alternation cannot hold.
- MYM On-open fakes reply minimal success with provenance `unverified` until a real response is recorded (rung 3, Fansly's unverified fakes).
  ASSUMPTION: overturned by a recorded response shape, or a screenshot showing the SPA breaks on the minimal reply.
- The reader-table seam and MYM's parsers ship together post-login rather than as a pre-login refactor (rung 5, YAGNI).
  ASSUMPTION: overturned if the Fanvue thread needs the seam earlier.
- A MYM chat without an integer unread count maps read to 0 and unread to 1 (rung 5). A count drop that leaves the flag unread is invisible under this map; an ack flips the flag, which is caught.
  ASSUMPTION: overturned by the rig probe's `/v1/chats` shape showing a count field.
- Out-of-scope routes halt at the gate as well as at `nav`, reusing the adopted `out_routes` field (rung 4: a halt is cheaper to undo than a revoked refresh token).
- The fan's account id comes from its JWT `sub` on the fan rig (rung 1: ticket 08 fan findings; fan `/v1/users/me` is 403).
  ASSUMPTION: overturned if the rig probe shows the creator's chat row names the fan by another id.
- The dry run and tracer wait for certification rather than relaxing the audit for an empty inbox (rung 4).
  ASSUMPTION: overturned by an owner decision to capture non-chat tracer rows before certification.
- Rig probe answers and Tracer facts go to `docs/mym-mirror-routes.md`, and MYM CAPTURE_LOG entries go under a MYM heading in the rig's CAPTURE_LOG (rungs 3, 5).
  ASSUMPTION: overturned if Phase 02 adopts a per-site RECIPES or LOG file.
- Fanvue keeps today's On-open behaviour, Fansly's five paths on its own API origin (rung 4: not MYM's to change).
  ASSUMPTION: overturned by the Fanvue thread's own On-open table.

## Review

Reviewer: codex (gpt, `codex exec --sandbox read-only`, reasoning high), 2026-11-30. Two calls: blind (B) and draft (D). Workspace leak noted: the draft call read `docs/spec/mym/` and `.scratch/` through `git show` on the sparse worktree's HEAD objects; the blind call did not cite them.

- B1 **partial**: the measured gaps (Fansly plan loaded, 90 errors, unguarded thread nav) confirm the Problem Statement; the new fact, `guard` refusing nothing on :9263 because `CAPTURE_PORT` is 9231 (`drive.py:58,72-80`), is added to the Problem Statement and Seam 1.
- B2 **reject**: a fail-closed proxy or offline replay instead of the CDP gate; ADR-0065 and the plan (gate selftest, On-open fakes) make the default-deny gate the house route, and nothing shows CDP missing egress.
- B3 **reject**: keep `legacy/incomes` in the tracer; plan.md:27's tracer list has no legacy page, and legacy pages get their own gate session in Phase 02.
- B4a **accept**: the gate continues `GET /app/login?logout=true`; stories 39 and the Out-route guard decision now refuse it at `nav` and halt it at the gate.
- B4b **partial**: `start_chrome.sh` opens the creator origin even with a fan `PROFILE`; no code change (fan Mirror out of scope, fan rig measured working), story 16 now says the fan Chrome is opened on `mym.fans/app` by hand with its own `PROFILE`.
- B4c **reject**: the launcher trusting any listener; `selftest_binds` ties the gate to the self-tested browser id (`gate.py:196-203`) and story 17 checks the user.
- B5 **accept**: the audit passes with one zero-to-zero thread (`audit.py:91-118`); story 16 seeds an untouched unread chat as a positive control and Seam 2 checks it.
- B6 **partial**: signed media-host SVG added to the asset table; the manifest's two-identity rule stays Phase 02's; the fan id source is now named (story 22, JWT `sub`).
- B7 **partial**: CDP-boundary testing; the self-test's fake case is made site-independent (D4), but a synthetic MYM inbox in the loopback self-test is not added: reader and fake behaviour are proven in Seam 1 tables and the live audit.
- B8 **partial**: a GET that marks read server-side is caught by the positive-control chat (B5); serializing canvas/shadow contents moves to Out of Scope as Phase 02's.
- B9 **reject**: `.scratch` inputs absent from the workspace by construction, not a spec defect.
- D1 **accept**: the audit loop exits 0 with no sessions (`ls` on a missing dir, measured); Acceptance now audits two named, distinct session ids.
- D2 **accept**: `audit()` passes with no saves and no identities (measured); Acceptance now checks tracer metas, non-empty `bundle_hash` and `creator` + `fan` identities, and the doc greps check content, not a bare heading.
- D3 **accept**: a required list derived from the plan under test is circular; it is now a literal tuple (Fanvue's lists are literal, `feat/fanvue-mirror-prep:fansly/capture/sites.py:23-24`), with a dropped-State row in Seam 1.
- D4 **accept**: the On-open table would break the self-test's loopback `/api/v1/message/ack` fake (`selftest.py:327-332`); a self-test-only loopback entry is added (story 30, On-open decision, Owns).
- D5 **accept**: story 29 said "every other non-GET" while HEAD/OPTIONS continue (`decide('OPTIONS', …)` → `continued`, measured); reworded. Halt-named writes now become fakes only when shown open-time on a plain nav (story 27, ADR-0065).
- D6 **partial**: filtered `/v1/chats` responses are now ignored (story 23, Reader table) and reader rows cover both hosts, fan selection and a malformed count; the read-flag map stays, its blind spot written into its ASSUMPTION, since no count field is measured yet (inbox empty).
- D7 **accept**: `redact_path` leaves a uuid id in clear (measured), and the creator id is a uuid (ticket 08); story 40 and the Redaction decision add account-id redaction.
- D8 **accept**: story 3 promised a default `PORT` that `guard` refuses; reworded to `capture_port` as the strict-guard port with `PORT` explicit; asset and guard rows added.
- D9 **partial**: SSE proof had no seam; story 33 now checks a `continued` events line before the last tracer save; `record.py` stays out of the run order, as the README's gated live order does not need it.
- D10 **accept**: the plan gives the Fanvue thread every new per-site rig field (plan.md:13); the three new fields are now handed to it, with a Depends on line.
- D11 **accept**: story 1 vs Out of Scope on `manifest`; story 1 keeps only the inherited default plan, running the manifest stays Phase 02's.
- D12 **accept**: hosting ticket 08 duplicated Phase 03 story 29 and pulled Relay items in; ticket 08 items 1-3, 6, 7 are already measured, so Phase 01 now reads it and runs only rig probes, written under `### Rig probe answers`.
- D13 **accept**: open-time writes were to be learned before a safe method; story 19 now runs them under an armed gate after blank + selftest. Certification gating chat is measured (ticket 08 item 4: fan cannot see the uncertified creator; inbox `{data: []}`), so stories 16 and 31-35 are `[certified]` and Depends on says so.
- D14 **partial**: LAUNCH's "run `/app/incomes` (tracer) first" now changes with the marks (story 14, Acceptance grep); Phase 02 story 7 still calls it the tracer and is outside this file, flagged to the coordinator.
- D15 **accept**: the populated-creator prerequisite was missing; story 16 adds Phase 02 story 1's seed list. The creator reCAPTCHA claim is replaced by ticket 08's measured "no captcha, no MFA".
- D16 **reject**: an existing Fansly WAF row failing; measured 2026-11-30, both `fansly/test_capture_gate.py` and `fansly/test_capture_drive.py` pass on this branch (the reviewer's sandbox could not run them).

### Six hats
Six-hats over the whole set, 2026-11-30; coordinator decisions 1-11 of the same day are rung 2. Labels: W White, Y Yellow.
- W1 only this Phase is written with certification as the gate: **accept** — kept, and tightened: story 19's chat-row half and stories 22-23 (fan identity from a chat row, the unread parser on a chat row's shape) are `[certified]`, since the inbox is empty until certification (ticket 08 item 5).
- W2 little pre-login work can start; 1-7 and 39 wait on the Fanvue rig merge, 8-9 and 22-30 on its three new fields: **accept** — "now" for this Phase is 10-14 and 40 (`plan-review.md`), each keeping story 7's rule that Fansly and Fanvue rows pass unchanged.
- Y2 the out-route guard and uuid redaction protect the refresh token and stop uuids leaking: **accept** — story 40 is "now"; story 39 still waits for the adopted `out_routes` field (Fanvue rig merge). Until then the Capture login rule (stories 36-37) and the coordinator-only sitting stand in for it.
