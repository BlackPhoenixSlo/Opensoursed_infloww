"""The owner's phone far from the host: what each everyday screen costs on a slow connection. The AE client works
from Tokyo (250 ms to the Düsseldorf host, measured 2026-11-05); the owner from Slovenia (25 ms) calls it instant.

The stack as a live deployment serves it: the app as a production build (`APP_MODE = "prod"`) behind a TLS +
HTTP/2 edge (lib/wan.py's nghttpx, as Traefik; its DelayProxy at 0 ms: the round trip is Chromium's, below).
OnlyFans is lib/of_wire.py (`OF_WIRE`), each call `of_ms` (300); its CDN is lib/img_relay.py's fake (chat photos,
vault thumbs), each asset `cdn_ms` (50).

The world: one Agency with `creators` (13) Creators, every one with a captured session, its seeded Fans and threads
(seed/threads.py) as OF's chat list (`fake.chats`) and threads (`fake.messages`: the seeded rows, photos included);
chat photos (seed/chat_media.py, `slow_conn_chat_assets`); the opened Fan's Creator has `slow_conn_vault_media`
photos in its OF vault (`fake.vault_media`). The opened Fan: a chat with photos, heading the Fan List.

Per lib/net.py profile (`--net=X`: X only; default si, jp, jp-mobile, jp-bad), one fresh browser context (390x844,
touch, iPhone UA; nothing cached), its page throttled (`net.emulate`; a wire profile, jp-lossy / jp-lossy-bad: by
dummynet on the edge's port instead, below), the flows in order, each timed by
`net.Meter` from its trigger to settled (its key on screen and the network 1.5 s quiet; the /events stream and the
perf log's 10 s beacon aside):
  dashboard  `/` typed (cold): Total earnings' figure
  creators   the drawer's Creators > Manage creators link (drawer opened, then the network quiet, untimed: Next
             prefetches a link once it shows): the table's first page rows
  fan-list   /messages-pro loaded in the page (the nav opens it as its own window, a phone's new tab: a new
             document, the HTTP cache warm): Fan List rows (All scope: every Creator's first page); judged at
             ready = the rows shown and the first page's reads answered (`FIRST_PAGE`: the chat list, since
             #260 one /admin/screens/inbox, OF's per Creator before; /admin/chats/recent, by-ids, spend-batch);
             settled adds useUnreadMessagesPrefetch's idle thread reads (seconds of them), recorded in the table
             and metrics, not judged
  thread     tap the first row (the opened Fan): its messages (its local reads: one /admin/screens/chat since the
             chat-open bundle; per route before)
  vault      the composer's Vault button: the picker's tiles (live OF path: /api/of/v2/vault/media, thumbs via /img)
  send       type a line, tap Send: the bubble, and OF's POST
  receive    `--users` Fans DM through `/__slop/of-ws-frame` (fan_dm.serial: per Creator one frame in flight), then
             the opened Fan: settled = its frames handed to the relay -> their bubbles on the page
  dashboard-again  `/` typed again: Total earnings and the original return request budget
  reports-first  after every original cold flow: Creator reports extras activated, every card's fan count saved
  reports-again  at least AGAIN_AFTER_S after those cards settled (relay OF cache expired), one Creator's OF fan
             count changed and the browser clock AGAIN_SHIFT_S ahead: extras activated again, C_AGAIN checks
             every count converges to OF's, including the changed count. Card timings start at activation;
             document-entry reads are retained as reports-entry-first / reports-entry-again flows.
Screenshots `screenshots/<profile>-<flow>-trigger.png` (the screen the user acts on; dashboard: just after the
navigation commits; receive: the open thread before the first frame) and `-settled.png`; every request per flow
(path, status, bytes, ms) in `net-<profile>.json`.

Checks: per profile x flow, ready (settled; fan-list above) <= BUDGET_MS (budget; receive: RECEIVE_LIMIT_MS per
profile, else RECEIVE_MS: the stream is not throttled) and requests <= REQ_MAX (receive's REQ_PER_DM per DM
delivered; bytes: metrics and the table); each profile's burst has exactly `--users` Fans (else INFRA); the creators
flow went by the drawer's link; the Fan List rows == the expected first page (sum over Creators of min(25, its
chats), capped at the 200 rows drawn); the thread's bubbles == OF's thread (seeded, then earlier profiles' lines),
oldest first; the picker's tiles, scrolled to the end, == the seeded vault; every /img 200; the send side effect (OF
got exactly one POST with that text); receive: every DM in the DB (`/admin/messages`), each thread's DMs in send
order, the opened Fan's DM visible, and frame -> SSE p95 (the manager's /events listener, harness side) <= SSE_P95_MS
(budget); the thread's reads: no route GET twice (`THREAD_ONCE`: attribution, fan-history were 3x / 2x; an older
page a short thread fills, #563, is one read per `before_id`, at most MAX_FILL_PAGES) and its
local reads (seed, Fan, attribution, fan-history, scheduled sends, saved replies, sensitive words) in one
/admin/screens/chat, none per route (`THREAD_BUNDLE`); its waves (request start clusters > WAVE_GAP_MS apart) and
duplicates in the table and metrics. After receive the open thread is left alone `idle_s` (`--set idle_s=0`: none;
untimed): OnlyFans re-signs the opened thread's photo URLs at its start (`_resign`: a REST refresh's new Policy /
Signature, same host + path) and the tab returns once half way (a `visibilitychange`); its requests per minute, in
total and /img, by route, in the table and metrics (`idle`). Each profile starts on a cold relay (`_cold_relay`), after one untimed warm-up load of `/` before the first
(`_warm_up`: the Next server's first render is not the phone's to pay); creators, thread, vault and send start once
the network went `DRAIN_MS` quiet (untimed: past the Fan List's idle prefetch and Next's link prefetch, so a flow
counts only its own requests). TARGET_MS (the post-fix aims) is recorded in the table and metrics; checked only where
a post-fix run met it with the budgets' jitter headroom (receive on jp, jp-mobile: RECEIVE_LIMIT_MS); the rest keep
BUDGET_MS, gaps there.

Before the profiles (`_pins_and_wall`, untimed, UI or not; each profile's cold relay drops the caches after it):
PINS_ONCE (fetch-diet 09: server's `chat_pinned` relay_cache, PINS_CACHE_TTL_S): the opened chat's `/api/of/v2/chats/{fan}/pinned`
read twice in a row (two tabs) and another chat of its Creator three at once make one OF `/pinned` read each
(`/chats/{fan}/messages?filter=pinned` on the wire), the answers 200 and the two alike. WALL_NO_ME: every Creator's
wall-media warm (`GET /admin/vault/wall-media`, the picker's read) answers 200, and the OF call counter's file
(service/of_call_counter.py, flushed every 1 s here: RELAY_ENV) holds no `/users/me` under that route's Caller kind
and one `/users/{}/posts` per warm (so the scan ran). Faults (slop/lib/faults.py): `pins-uncached` (TTL 0) targets
PINS_ONCE, `wall-calls-me` (the scan asks /users/me again) targets WALL_NO_ME; both run `--no-ui` too.

After the profiles (`_warm_reuse`, untimed, UI only; fetch-diet 16): Messages Pro at 1600x1000 through the edge,
unthrottled. Two Fans DM first (`dm`: OF's thread and chat list too), so they are the two newest unread chats and the
unread warm's first tier reads both. LATE_DM_S after X's warm landed X DMs again (SSE puts it in the cached thread).
WARM_REUSED: X's row clicked REUSE_OPEN_S (17.5) after its warm, inside UNREAD_WARM_REUSE_MS (20 s) but past the 15 s
every other open uses: X's head GETs, in the page and on OF's wire, stay one (the warm's). WARM_FRESH: X's open shows
the late DM, and Y's row clicked PAST_OPEN_S (23) after its warm reads the head page again (two). Screenshots
`warm-reuse-trigger.png` (the Fan List, X's row with the late DM), `warm-reuse-settled.png` (X's thread),
`warm-past-settled.png`. Fault `warm-not-reused` (slop/lib/faults.py, a client fault: the leg's context alone routes
the production build's JS through actors/ui.py `_patched`, from the app on loopback) drops the window from the inbox
Thread and the Fan List's press warm-up (the fix reverted): targets WARM_REUSED only. `warm-window-wide` widens both
to 60 s, so Y's open rides the warm too: targets WARM_FRESH only.

Raw Playwright behind lib/wan.py's edge, not actors/ui.py's owner_browser: that context routes every request
(`route("**/*")`: Chromium's HTTP cache off, so each flow would refetch every chunk a phone keeps) and holds
/api/of/, and it opens the app's own port, not the TLS + HTTP/2 edge a deployment serves. `_cold_relay` is not
shared with dashboard-load (its two-line crash + start keeps the /img disk cache and the CDN arm; this one wipes and
re-arms both).

`--no-ui`: the browser checks SKIP; the relay half of receive runs (`--users` Fans x `per_fan`, frame -> SSE p95).
Break-it-once: chat-bundle-drops-attribution (lib/chat_open_faults.py; `--fault=`, on jp): the bundle never reads
attribution, so only THREAD_ONCE and THREAD_BUNDLE go red. net-si-budget-forced (lib/net_faults.py): si's budgets applied to every profile; only the far
profiles' budgets measured at >= 2x si's go red (the rest, and receive's one budget, are not its targets). For a wire
profile: `slop/run slow-conn --net=jp-lossy --break --fault=net-lossy-si-budget-forced` (si's budgets on jp-lossy;
targets its flows measured >= 2x si's). Serve-stale: `--net=jp --break --fault=screen-bundle-stale-unmarked`
(lib/screens_faults.py: a last value served without `refreshing`, so no follow-up; targets C_AGAIN only). Inline
boot (C_INLINE: a document load of the Dashboard or Messages Pro fetches none of the reads its HTML carries,
app/lib/inlineBoot.server.ts; the Dashboard's card bundle, from its Per-model cards (#586), is the page's own, once: the
Dashboard boots none, lib/screenEntry.ts): `--net=jp --break --fault=inline-boot-relay-refuses-server` (the Next server's reads
answered 503: the page falls back to its own fetches; targets C_INLINE only).

Wire profiles (`--net=jp-lossy` / `--net=jp-lossy-bad`, never in the default set; the run stops at once, naming
`sudo slop/install-netloss`, without the helper; one wire run per machine, lib/netloss.py `wire_lock`): real TCP through
macOS dummynet on the edge's browser-facing port (lib/netloss.py `wired`, switched on after the profile's cold relay, off
when it ends): RTT, bandwidth and loss per packet each way, CDP emulation off. Every correctness check above runs;
budgets per flow from `WIRE_BUDGET_MS` (receive included: the /events stream rides the shaped line, so it has its
own budget per wire profile instead of RECEIVE_MS), request caps REQ_MAX (receive's per DM `REQ_PER_DM_WIRE`: loss
adds refetches). Recorded per profile x flow: request duration p50 / p95 / max (`req_ms`
metric and table; the question: do minute-long requests appear), and `net-wire-<profile>.txt` (the helper's status
and `calibrate`'s TCP connect times); check `<profile>: wire RTT calibrated` (median connect within
max(`CAL_TOL_MS`, `CAL_TOL` x RTT) of the profile's RTT). Default `--timeout_ms` 300 s for them (a 118 s request
must not hit the meter's timeout).

Bypasses, declared: the round trip and bandwidth are Chromium's CDP throttling (per request, no handshake or slow
start, no loss: lib/net.py); OnlyFans and its CDN are fakes at their wire (lib/of_wire.py, lib/img_relay.py: the
bytes are seeded noise in a 1x1 JPEG: a tile decodes one grey pixel, so a photo's decode cost is not measured); wire
profiles: loss is dummynet's per-packet coin at the loopback wire (no bypass inside service/ or the app; lo0's MTU
clamped to an MSS of 1460 on the shaped port; the edge -> app hop is unshaped); a
sent line and every injected DM join `fake.messages` and head `fake.chats` as OF's thread and chat list would; the
app is built from this checkout (no brand env); Next and the relay run unthrottled on the laptop; Fans enter at the
WS frame hook (`/__slop/of-ws-frame`), not OF's socket; Chromium, not WebKit. Service workers are blocked (CDP's
throttle does not reach a worker's own fetches, and app/public/sw-images.js fetches every /img: measured 25-45 ms
each under jp-bad), so /img rides the page's throttled line as a cold worker cache's fetches would. Receive's frame
-> bubble does not see the round trip: CDP holds only a response's headers, so events on the open /events stream
arrive unthrottled (measured ~120 ms on every profile); a real phone adds about half an RTT. The idle window's tab
return is a `visibilitychange` on a page that stays visible (a headless tab cannot be hidden); its re-sign is the
fake's (`fake.messages`), once. The phone's zone is `ZONE` (Tokyo for the far profiles, the Next server in the
laptop's; the session cookies are injected, not typed on the sign-in page). A document load's HTML: `html_ttfb_ms` its first byte, `html_end_ms` its
stream's end (net-<profile>.json, the table)."""
from __future__ import annotations

import asyncio
import itertools
import json
import re
import shutil
import time
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from playwright.async_api import async_playwright

from slop.actors import fan_dm, manager
from slop.actors.ui import LAUNCH_ARGS, _client_fault, _patched, track
from slop.lib import of_call_stats
from slop.lib.chat_open_faults import THREAD_BUNDLE, THREAD_ONCE
from slop.lib.faults import PINS_ONCE, WALL_NO_ME, WARM_FRESH, WARM_REUSED
from slop.lib.img_relay import arm_run, policy_exp, signed
from slop.lib.http_failure_evidence import HttpFailureEvidence
from slop.lib.net import DEFAULT_PROFILES, PROFILES, Meter, emulate, is_wire
from slop.lib.netloss import HELPER, INSTALL, calibrate, wired
from slop.lib.net_faults import LOSSY_SI_FORCED, SI_FORCED, budget_check
from slop.lib.procmon import pct
from slop.lib.slow_connections_metrics import idle as _idle, req_ms as _req_ms, reqs as _reqs, thread_reads as _thread_reads
from slop.lib.screens_faults import C_AGAIN, C_INLINE
from slop.lib.wan import WanEdge
from slop.seed import agency, chat_media, fans, of_sessions, threads
from slop.seed import creators as creators_seed

UI = True
APP_MODE = "prod"
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test",  # push on, as in prod (else GET /push/key 503)
             "OF_CALL_STATS_FLUSH_S": "1"}  # WALL_NO_ME reads the OF call counter's file (prod flushes every 30 s)
OF_WIRE = True
WIRE_NET = True  # this scenario drives the browser through a shaped edge port
FAULT = SI_FORCED
CREATORS = 13
OF_MS = 300      # a guess between the fake's 50 ms and prod's cold 0.9-1.3 s (dashboard-load's docstring)
CDN_MS = 50
PER_FAN = 2      # DMs per Fan in receive: two, so a thread's order can be wrong
FLOWS = ("dashboard", "creators", "fan-list", "thread", "vault", "send", "receive", "dashboard-again", "reports-first", "reports-again")
# reports-again: past the relay's OF caches (screens_api CACHE_TTL_S, users/me's 60 s) and the cards' staleTime.
AGAIN_AFTER_S = 65
AGAIN_SHIFT_S = 31 * 60
AGAIN_BUMP = 1_000       # the changed Creator's new count: + this (every seeded count is < 1000: none collides)
AGAIN_WAIT_MS = 20_000   # after settled, how long C_AGAIN waits for the counts to converge
FANLIST_PAGE, FANLIST_RENDER = 25, 200   # useChatList PAGE_SIZE, fanListPaging ROW_RENDER_STEP
# Before creators, thread, vault and send (untimed): network quiet this long, past Next's link prefetch and the
# Fan List's unread prefetch (useUnreadMessagesPrefetch: an idle tier starts 2.5 s after the last input, then
# within a 2 s idle deadline).
DRAIN_MS = 5_000
CREATORS_PAGE = 10                        # AccountsTable's default page size
THREAD_PAGE = 30                          # useChatMessages PAGE_SIZE: the thread's first page
# The Fan List's first page (All scope): the chat list (since #260 one /admin/screens/inbox bundle; before it OF's
# per Creator), its Fans' rows and spend; then the relay's recent-chat merge. Its rows show before the last of these
# lands (the spend column fills in).
FIRST_PAGE = tuple(re.compile(x) for x in (r"^/api/of/v2/chats(\?|$)", r"^/admin/screens/inbox",
                                           r"^/admin/chats/recent", r"^/admin/fans/\d+/by-ids",
                                           r"^/admin/fans/\d+/spend-batch"))
# The phone's zone per profile (the far ones are the AE client's Tokyo phone, si the owner's; the Next server runs in
# the laptop's): the browser context's timezone_id.
ZONE: dict[str, str] = {"si": "Europe/Ljubljana"}
ZONE_FAR = "Asia/Tokyo"
IPHONE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")
# Ready ms per profile x flow: the small run 20261105T184058Z-...-345a (cold relay per profile; its measured ready
# in the comment; red only on the two old jp-bad budgets this replaces, every other check green) + max(30 %, 2 RTT,
# 500 ms: the laptop's load jitter, ~400 ms measured with other runs going, 20261105T164833Z-...-5937 si dashboard
# 1341 vs 951), rounded up to 50 ms. The run starts with `_warm_up`, so si's dashboard is browser-cold only (no
# server first render). Since #237 the per-Creator background queue paces the badge / roster / chart reads after the
# paint, so on a capped line settled trails the key by seconds (jp-bad dashboard: 13 x users/me, count/all,
# subscribers/chart after the figure): settled stays the judged time (key + network idle); the table's key column
# and its paced-tail note show the paint.
# Post-fix (#236 #237 #250 #257 #260 on main 4a38e8da8), ready ms -> after the arrow: jp 20261106T084241Z-...-a70b,
# jp-mobile 20261106T084409Z-...-1ab7 (small, host load 2.0-2.5). A flow switches to TARGET_MS only when the post-fix
# value + the same headroom fits it; none of these does (the gap after "T"), so BUDGET_MS stays. fan-list's TARGET is
# a settled aim (si's 3250 = its prefetch tail), looser than its ready budget: kept. si, jp-bad limits untouched; post-
# fix (20261106T085336Z-...-0fa0, default set): si 890 / 449 / 569 / 444 / 1042 / 429, receive 112; jp-bad 6025 /
# 1612 / 3350 / 1333 / 9468 / 1290, receive 140 (dashboard / creators / fan-list / thread / vault / send).
# Bundle first (a document load sends the screen bundle, and the Dashboard its Applied settings read, with /auth/me:
# AuthGate, app/lib/screenEntry.ts): the second arrow, jp 20261106T092005Z-...-5370, jp-mobile
# 20261106T092123Z-...-bb1f; dashboard and fan-list budgets re-cut from them by the rule above. Still short of T with
# the headroom, so BUDGET_MS stays the check.
BUDGET_MS: dict[str, dict[str, int]] = {
    "si": {"dashboard": 1_550,        # 1002
           "creators": 1_000,         # 452
           "fan-list": 950,           # 402
           "thread": 1_200,           # 695
           "vault": 1_900,            # 1351
           "send": 950},              # 426
    "jp": {"dashboard": 1_800,        # 2246 -> 1815 -> 1258, +500 = 1758 > T 1500
           "creators": 1_450,         # 935 -> 889, +500 = 1400 > T 1000
           "fan-list": 1_450,         # 1101 -> 1165 -> 907 (settled 3725; T 3750)
           "thread": 1_350,           # 834 -> 888, +500 = 1400 > T 1200
           "vault": 1_800,            # 1285 -> 1237, +500 = 1750 > T 1700
           "send": 1_400},            # 878 -> 890, +500 = 1400 > T 1000
    "jp-mobile": {"dashboard": 4_600, # 4651 -> 4060 -> 3503, +1051 = 4554 > T 3750
                  "creators": 1_650,  # 1114 -> 1082, +500 = 1600 > T 1150
                  "fan-list": 2_400,  # 2033 -> 2128 -> 1820 (settled 4519; T 4600)
                  "thread": 1_600,    # 1064 -> 1207, +500 = 1750 > T 1550
                  "vault": 7_900,     # 6055 -> 5936, +1781 = 7750 > T 6600
                  "send": 1_450},     # 950 -> 917, +500 = 1450 > T 1000
    "jp-bad": {"dashboard": 13_000,   # 9973
               "creators": 2_500,     # 1699
               "fan-list": 5_600,     # 4292
               "thread": 2_150,       # 1330
               "vault": 12_300,       # 9429
               "send": 2_100},        # 1280
}
# Wire profiles (lib/net.py jp-lossy, jp-lossy-bad; never in DEFAULT_PROFILES: they need the root helper). Ready ms
# per flow from two small runs each (the measured pair in the comment: jp-lossy 20261106T005802Z-...-b548 and
# 20261106T010257Z-...-aa1e, jp-lossy-bad 20261106T005956Z-...-8ff4 and 20261106T010508Z-...-06d8; host 1-min load
# 6.1-8.4 at start, the machine gate running up to 6 slots), budget = max(2 x the worse run, the worse + 3 s), rounded
# up to 500 ms. Wider than the CDP rule (30 %): loss is a per-packet coin, and the same flow measured 1.4-4.6x apart
# between two runs (jp-lossy thread 1651 vs 7629: a lost SYN or tail segment costs a retransmit timeout of 1 s and
# more); the 3 s floor is a few such timeouts on a short flow.
WIRE_BUDGET_MS: dict[str, dict[str, int]] = {
    "jp-lossy": {"dashboard": 37_500,      # 16207, 18595
                 "creators": 5_500,        # 2469, 2483
                 "fan-list": 14_500,       # 3982, 7116
                 "thread": 15_500,         # 1651, 7629
                 "vault": 38_500,          # 14171, 19196
                 "send": 4_500,            # 1138, 1137
                 "receive": 3_500},        # 305, 255
    "jp-lossy-bad": {"dashboard": 60_000,  # 29967, 23795
                     "creators": 11_000,   # 5409, 4371
                     "fan-list": 14_000,   # 6850, 5569
                     "thread": 15_000,     # 5463, 7271
                     "vault": 93_000,      # 33308, 46282
                     "send": 6_500,        # 3082, 1599
                     "receive": 8_000},    # 3807, 443
}
REQ_PER_DM_WIRE = 2.0  # receive's requests per DM under loss (measured 23-57 for 42 DMs: 0.55-1.36)
WIRE_TIMEOUT_MS = 300_000  # a flow's wait under a wire profile (the phone saw a 118 s call)
CAL_TOL_MS, CAL_TOL = 40, 0.2  # wire RTT calibrated: median TCP connect within max(40 ms, 20 % of RTT)
RECEIVE_MS = 800  # frame -> bubble, any profile (CDP leaves the open /events stream alone): 20261105T184058Z-...-345a's
# max 251 + max(30 %, 500 ms) (no RTT to add; 500 ms the load-jitter floor). si, jp-bad (not rerun post-fix) still.
# Requests per flow at most (any profile): the small baselines' max x 1.3. dashboard, fan-list from the post-fix
# runs (a70b, 1ab7, jp-lossy 20261106T084549Z-...-63ef: 40 and 107 on each; was 79 and 119 on every profile,
# 20261106T061250Z-...-0266): #260's bundles replace 13 x users/me, count/all, subscribers/chart + stats/per-model
# with /admin/screens/dashboard, and 13 x OF's chat list with /admin/screens/inbox. Receive's per DM delivered (its
# refetches follow the DMs and where they land, so a fixed cap tracks --users and the scale; measured 27-34 for 42
# DMs at small, 40 at medium, 20261105T172951Z-...-dde2): one read per DM + 25 %.
REQ_MAX: dict[str, int] = {"dashboard": 52, "creators": 16, "fan-list": 140, "thread": 30, "vault": 73, "send": 6,
                           "dashboard-again": 52, "reports-first": 52, "reports-again": 52}   # again: 39-45 measured (20261106T112352Z-...-de4d)
REQ_PER_DM = 1.25
IDLE_S = 60  # the open thread left alone this long after receive (calls/min; `--set idle_s=0`: none)
WAVE_GAP_MS = 100  # a thread request starting this long after the previous start opens a new wave (dependent reads)
# A thread open's local (relay DB) reads: the chat bundle's, so none goes out on its own (GETs; mark-read is a POST).
THREAD_LOCAL = tuple(re.compile(x) for x in (
    r"^/admin/messages/\d+/\d+(\?|/attribution|$)", r"^/admin/fans/\d+/\d+(\?|$)", r"^/admin/vault/fan-history",
    r"^/api/of/v2/scheduled-sends\?", r"^/admin/saved-replies\?", r"^/admin/sensitive-words"))
# A short thread, still pinned, loads older pages at once once OF's head settled, at most this many
# (app/components/chat/threadPin.ts MAX_FILL_PAGES, #563): each its own read (THREAD_ONCE), not the open's local reads.
MAX_FILL_PAGES = 4
PACED_GAP_MS = 2_000  # judged time this far past the key: the table note names the flow (key = the paint)
# Where each flow should land after the fixes (recorded; checked only where met, RECEIVE_LIMIT_MS below): si as
# measured (the owner's "instant"); a far profile = si + 2 RTT (one for the request, one for its data, nothing serial
# beyond) + its bytes at the line's speed (jp-mobile 1.6, jp-bad 1 Mbit/s), from the same baselines.
TARGET_MS: dict[str, dict[str, int]] = {
    "si": {"dashboard": 1_000, "creators": 500, "fan-list": 3_250, "thread": 700, "vault": 1_200, "send": 500,
           "receive": 150},
    "jp": {"dashboard": 1_500, "creators": 1_000, "fan-list": 3_750, "thread": 1_200, "vault": 1_700, "send": 1_000,
           "receive": 650},
    "jp-mobile": {"dashboard": 3_750, "creators": 1_150, "fan-list": 4_600, "thread": 1_550, "vault": 6_600,
                  "send": 1_000, "receive": 700},
    "jp-bad": {"dashboard": 5_350, "creators": 1_550, "fan-list": 5_400, "thread": 1_850, "vault": 9_800,
               "send": 1_300, "receive": 1_050},
}
# Receive met its TARGET post-fix (with RECEIVE_MS's headroom, 500 ms): jp 129 + 500 = 650 <= 650 (a70b), jp-mobile
# 134 + 500 = 650 <= 700 (1ab7); max over every jp / jp-mobile run in slop/evidence/ 136. Others: RECEIVE_MS.
RECEIVE_LIMIT_MS: dict[str, int] = {p: TARGET_MS[p]["receive"] for p in ("jp", "jp-mobile")}
SSE_P95_MS = 500   # frame handed to the relay -> on the manager's /events (inbox-unread's E2E budget)
SSE_CHECK = "receive: frame -> /events p95 within budget"

C_ROWS = "fan-list: rows == the expected first page (every Creator's first 25, at most 200 drawn)"
C_CREATORS = "creators: the table's first page has a row per Creator (at most 10)"
C_CREATORS_LINK = "creators: reached by the drawer's link (client-side), not the URL"
C_RECEIVE = "receive: frame -> the opened Fan's bubbles within budget, every profile"
C_ORDER = "thread: the bubbles are OF's thread (seeded, then earlier profiles' lines), oldest first"
C_VAULT = "vault: the picker's tiles, scrolled to the end, == the seeded vault"
C_IMG = "every /img the page fetched answered 200"
C_SEND = "send: OF got exactly one POST with the typed text, and its bubble shows"
C_DB = "receive: every DM sent is in its thread (/admin/messages)"
C_THREAD_ORDER = "receive: each thread's DMs in send order"
C_VISIBLE = "receive: the opened Fan's DM shows in the open thread"
C_SSE_ALL = "receive: every DM reached the manager's /events"
C_NO_5XX = "no request the page sent was answered 5xx"
C_HTML_PRIVATE = ("a signed-in document load's HTML (it carries that user's inline answers) is never stored: Cache-Control "
                  "private and no-store")
UI_CHECKS = (WARM_REUSED, WARM_FRESH, C_HTML_PRIVATE, C_ROWS, C_CREATORS, C_CREATORS_LINK, C_ORDER, C_VAULT, C_IMG, C_SEND, C_VISIBLE, C_RECEIVE, C_AGAIN,
             C_INLINE, THREAD_ONCE, THREAD_BUNDLE)
# C_INLINE: per document-load flow, the reads its HTML carries (app/lib/inlineBoot.server.ts inlinePaths; a bundle's
# follow-up, `accounts=`, is the browser's own). The Dashboard's HTML carries no bundle (lib/screenEntry.ts): its
# Per-model cards (#586) read it once the Applied settings answer, one first-page GET per document load (DASH_BUNDLE).
_ME = (r"^/auth/me$", r"^/chatter/me$")
INLINE_READS: dict[str, tuple[re.Pattern, ...]] = {
    "dashboard": tuple(re.compile(x) for x in (*_ME, r"^/admin/settings/applied$")),
    "fan-list": tuple(re.compile(x) for x in (*_ME, r"^/admin/screens/inbox\?cursor=0$")),
}
INLINE_READS["dashboard-again"] = INLINE_READS["dashboard"]
DASH_BUNDLE = re.compile(r"^/admin/screens/dashboard(?!.*accounts=)")

ROWS_JS = "() => [...document.querySelectorAll('table tbody tr')].filter(r => r.cells.length > 1).length"
FANS_JS = ("() => [...document.querySelectorAll('dt')].filter(d => d.textContent.trim() === 'Fans')"
           ".map(d => ((d.nextElementSibling || {}).textContent || '').trim())")
CARDS_JS = f"() => {{ const f = ({FANS_JS})(); return f.length > 0 && f.every(t => /^[\\d,]+$/.test(t)); }}"
# reports-again: when a card first painted the changed Creator's new count (epoch ms), from the document's start.
CONV_JS = r"""(() => { const want = %d; const chk = () => { if (window.__conv) return;
  for (const d of document.querySelectorAll('dt')) if (d.textContent.trim() === 'Fans'
    && Number(((d.nextElementSibling || {}).textContent || '').replace(/,/g, '')) === want) {
    window.__conv = performance.timeOrigin + performance.now(); return; } };
  new MutationObserver(chk).observe(document, {subtree: true, childList: true, characterData: true}); })()"""
SEEN_JS = r"""() => { if (window.__seen) return; window.__seen = {};
  const mark = () => { for (const e of document.querySelectorAll('[data-msg-id]'))
    if (!(e.dataset.msgId in window.__seen)) window.__seen[e.dataset.msgId] = Date.now(); };
  mark(); new MutationObserver(mark).observe(document.body, {childList: true, subtree: true}); }"""


WALL = "route:GET /admin/vault/wall-media"   # the wall scan's Caller kind in the OF call counter's file
WALL_ME, WALL_POSTS = "GET /api2/v2/users/me", "GET /api2/v2/users/{}/posts"


def _pinned_calls(fake, since: int, aid: str, fan: int) -> int:
    """OF's /pinned reads (`/chats/{fan}/messages?filter=pinned`) of `aid` on the wire since call index `since`."""
    with fake.lock:
        calls = fake.calls[since:]
    return sum(1 for c in calls if c["account"] == aid and c["path"] == f"/api2/v2/chats/{fan}/messages"
               and "filter=pinned" in (c.get("query") or ""))


async def _pins_and_wall(ctx, cs: list[dict], opened: dict, by_creator: dict) -> dict:
    """Untimed, before the profiles (each restarts the relay: its caches go): PINS_ONCE and WALL_NO_ME on the real
    routes. Pins: the opened chat read twice in a row (two tabs), another chat of its Creator three at once; OF's
    /pinned reads on the wire. Wall: every Creator's wall-media warm (`GET /admin/vault/wall-media`, the picker's
    read), then the OF call counter's file (lib/of_call_stats.py: settled, flushed every 1 s via RELAY_ENV) under
    that route's Caller kind."""
    fake, aid, fan = ctx.of_wire, opened["account_id"], opened["id"]
    other = next(f["id"] for f in by_creator[aid] if f["id"] != fan)
    hdr = {"X-Account-Id": aid}
    with fake.lock:
        since = len(fake.calls)
    seq = [await ctx.owner.get(f"/api/of/v2/chats/{fan}/pinned", headers=hdr) for _ in range(2)]
    par = await asyncio.gather(*(ctx.owner.get(f"/api/of/v2/chats/{other}/pinned", headers=hdr) for _ in range(3)))
    pins = {"statuses": [r.status_code for r in (*seq, *par)], "seq_of_calls": _pinned_calls(fake, since, aid, fan),
            "par_of_calls": _pinned_calls(fake, since, aid, other),
            "same_body": seq[0].status_code == 200 and seq[0].json() == seq[1].json()}
    ctx.check(PINS_ONCE, all(x == 200 for x in pins["statuses"]) and pins["same_body"]
              and pins["seq_of_calls"] == 1 and pins["par_of_calls"] == 1, **pins)

    walls = await asyncio.gather(*(ctx.owner.get(f"/admin/vault/wall-media?account_id={c['id']}") for c in cs))
    raw, _all, _n = await of_call_stats.settled(fake, of_call_stats.path(ctx))
    rows: dict[str, int] = {}
    for (route, _creator, klass), n in of_call_stats.counts(raw, WALL).items():
        rows[f"{route} {klass}"] = rows.get(f"{route} {klass}", 0) + n
    me = sum(n for k, n in rows.items() if k.startswith(WALL_ME + " "))
    wall = {"warms": len(cs), "statuses": sorted({r.status_code for r in walls}), "me_calls": me,
            "posts_calls": rows.get(f"{WALL_POSTS} 2xx", 0), "rows": rows}
    ctx.check(WALL_NO_ME, wall["statuses"] == [200] and me == 0 and wall["posts_calls"] == len(cs), **wall)
    return {"pins": pins, "wall": wall}


# The warm leg (fetch-diet 16): app/hooks/useUnreadMessagesPrefetch.ts UNREAD_WARM_REUSE_MS, the inbox Thread's
# prefetch window; every other open's is useChatMessages' STALE_MS (15 s). Opens at these offsets from the warm's read
# landing: inside the window but past 15 s (only the window reuses), and past it.
WARM_REUSE_S, REUSE_OPEN_S, PAST_OPEN_S, LATE_DM_S = 20.0, 17.5, 23.0, 5.0
HEAD_RX = re.compile(r"^/api/of/v2/chats/(\d+)/messages$")


PEEK_ID = "9223372036854775807"


def _head_fan(path: str, query: str) -> int | None:
    """The Fan a thread's head-page GET names (`/api/of/v2/chats/{fan}/messages`, no `before_id` / `filter`)."""
    m = HEAD_RX.match(path)
    return int(m.group(1)) if m and not {"before_id", "id", "filter"} & set(parse_qs(query)) else None


def _wire_heads(fake, since: int, aid: str, fan: int) -> int:
    """OF's head reads of (`aid`, `fan`) on the wire since call index `since` (no cursor bar the peek, no filter)."""
    with fake.lock:
        calls = fake.calls[since:]
    def head(q: dict) -> bool:
        return "filter" not in q and all(i == PEEK_ID for i in q.get("id", []))
    return sum(1 for c in calls if c["account"] == aid and c["path"] == f"/api2/v2/chats/{fan}/messages"
               and head(parse_qs(c.get("query") or "")))


async def _warm_reuse(ctx, browser, edge, plan: dict, by_creator: dict) -> dict:
    """Untimed, after the profiles (it leaves the opened Fan's place alone): WARM_REUSED and WARM_FRESH in Messages
    Pro (1600x1000, the edge unthrottled). Fans X and Y DM (X last: the two newest unread chats, the unread warm's
    first tier), then the page loads and warms both. LATE_DM_S after X's warm landed X DMs again; at REUSE_OPEN_S
    X's row is clicked (its thread must show the late DM), at PAST_OPEN_S Y's. Head GETs per Fan from the page's
    requests and OF's wire. Under a client fault the page's JS comes patched from the app on loopback."""
    fake, shots = ctx.of_wire, ctx.out / "screenshots"
    rng = ctx.world.rng("slow-conn:warm")
    pool = [dict(f, account_id=c["id"]) for c in plan["creators"] for f in by_creator[c["id"]]
            if f["id"] != plan["opened"]["id"]]
    y, x = rng.sample(pool, 2)
    texts = {"x": f"slop warm x {ctx.seed}", "y": f"slop warm y {ctx.seed}", "late": f"slop late x {ctx.seed}"}
    out: dict = {"x": {"account_id": x["account_id"], "fan": x["id"]}, "y": {"account_id": y["account_id"],
                                                                              "fan": y["id"]}}

    async def dm(f: dict, text: str) -> int:
        mid = next(_IDS)
        fr = fan_dm.frame(mid, f, text)
        with fake.lock:
            fake.messages.setdefault(f["account_id"], {}).setdefault(f["id"], []).insert(0, fr["api2_chat_message"])
            fake.head_chat(f["account_id"], f["id"], fr["api2_chat_message"])
            head = fake.chats[f["account_id"]][0]  # unread on OF's list, as an inbound message leaves it
            head["unreadMessagesCount"] = (head.get("unreadMessagesCount") or 0) + 1
        (await fan_dm.inject(ctx.owner, f["account_id"], fr)).raise_for_status()
        await manager.quiesce(ctx.owner)
        return mid

    await dm(y, texts["y"])
    await asyncio.sleep(1.1)  # X newest by any stamp
    await dm(x, texts["x"])
    bctx = await browser.new_context(viewport={"width": 1600, "height": 1000}, service_workers="block")
    track(ctx, bctx)
    if patches := _client_fault(ctx):
        await bctx.route("**/_next/static/**/*.js", lambda r: _patched(r, ctx, patches, origin=ctx.app))
    await bctx.add_cookies([{"name": c.name, "value": c.value, "url": edge.url, "expires": time.time() + 86400}
                            for c in ctx.owner.c.cookies.jar])
    heads: dict[int, list[float]] = {}

    def finished(req) -> None:
        u = urlsplit(req.url)
        fan = _head_fan(u.path, u.query) if req.method == "GET" else None
        if fan is not None:
            heads.setdefault(fan, []).append(time.monotonic())
    try:
        with fake.lock:
            since = len(fake.calls)
        page = await bctx.new_page()
        page.on("requestfinished", finished)
        await page.goto(edge.url + "/messages-pro", wait_until="commit", timeout=plan["timeout_ms"])
        await page.locator("[data-chat-row]").first.wait_for(timeout=plan["timeout_ms"])
        end = time.monotonic() + 30
        while not (heads.get(x["id"]) and heads.get(y["id"])) and time.monotonic() < end:
            await asyncio.sleep(0.05)
        if not (heads.get(x["id"]) and heads.get(y["id"])):
            out["error"] = f"the unread warm did not read both threads within 30 s: {sorted(heads)}"
            return out
        t_x, t_y = heads[x["id"]][0], heads[y["id"]][0]
        await asyncio.sleep(max(0.0, t_x + LATE_DM_S - time.monotonic()))
        late = await dm(x, texts["late"])
        row_x = page.locator("[data-chat-row]", has_text=texts["late"]).first
        await row_x.wait_for(timeout=10_000)  # SSE moved the late DM into X's row (and its cached thread)
        await asyncio.sleep(max(0.0, t_x + REUSE_OPEN_S - time.monotonic()))
        await _shot(page, str(shots / "warm-reuse-trigger.png"))
        t0 = time.monotonic()
        await row_x.click()
        out["x"]["open_after_warm_s"] = round(t0 - t_x, 2)
        try:
            await page.locator(f'[data-msg-id="{late}"]').first.wait_for(timeout=10_000)
            out["x"]["late_dm_ms"] = round((time.monotonic() - t0) * 1000)
        except Exception:  # noqa: BLE001  judged by WARM_FRESH
            out["x"]["late_dm_ms"] = None
        await page.wait_for_timeout(2_000)  # a read the open sends would have landed by now
        await _shot(page, str(shots / "warm-reuse-settled.png"))
        out["x"].update(browser_heads=len(heads.get(x["id"], [])), wire_heads=_wire_heads(fake, since, x["account_id"],
                                                                                           x["id"]))
        await asyncio.sleep(max(0.0, t_y + PAST_OPEN_S - time.monotonic()))
        t0 = time.monotonic()
        await page.locator("[data-chat-row]", has_text=texts["y"]).first.click()
        out["y"]["open_after_warm_s"] = round(t0 - t_y, 2)
        await page.wait_for_timeout(2_500)
        await _shot(page, str(shots / "warm-past-settled.png"))
        out["y"].update(browser_heads=len(heads.get(y["id"], [])), wire_heads=_wire_heads(fake, since, y["account_id"],
                                                                                           y["id"]))
    finally:
        await bctx.close()
    return out






def _resign(url: str, gen: int) -> str:
    """`url` as OF re-signs it on a later page (a REST refresh): same host + path, its expiry, a new Signature."""
    u = urlsplit(url)
    if not signed(u.hostname or ""):
        return url
    exp = int(policy_exp(parse_qs(u.query)["Policy"][0]))
    return chat_media.sign(u.hostname, u.path, exp, gen=gen)


def _resign_thread(fake, opened: dict, gen: int) -> int:
    """Every photo URL in OF's opened thread re-signed (`fake.messages`, in place); answers how many."""
    n = 0
    with fake.lock:
        for m in fake.messages[opened["account_id"]][opened["id"]]:
            for med in m.get("media") or []:
                for f in (med.get("files") or {}).values():
                    if isinstance(f, dict) and f.get("url"):
                        new = _resign(f["url"], gen)
                        n += new != f["url"]
                        f["url"] = new
    return n


def _iso(db_ts: str) -> str:
    return datetime.strptime(db_ts[:19], "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _of_world(w, cs, opened: tuple[str, int]) -> tuple[dict, dict, dict]:
    """OF's chat list and threads from the seeded rows (newest first); the opened Fan heads its Creator's list,
    newest of all. Returns chats, messages, and the opened thread's seeded ids oldest first."""
    con = w.sql()
    rows = con.execute("SELECT account_id, fan_id, message_id, direction, body, created_at FROM messages "
                       "ORDER BY account_id, fan_id, created_at DESC, message_id DESC").fetchall()
    media = con.execute("SELECT account_id, fan_id, message_id, media_id, thumb_url, source_url FROM message_media "
                        "ORDER BY media_id").fetchall()
    unread = dict(((a, f), u) for a, f, u in con.execute("SELECT account_id, fan_id, unread_count FROM chats"))
    con.close()
    by_msg: dict[tuple, list[dict]] = {}
    for a, f, mid, med, th, src in media:
        by_msg.setdefault((a, f, mid), []).append({
            "id": med, "type": "photo", "canView": True, "isReady": True, "hasError": False,
            "files": {"thumb": {"url": th}, "source": {"url": src, "width": 960, "height": 1280},
                      "full": {"url": src, "width": 960, "height": 1280}}})
    msgs: dict[str, dict[int, list[dict]]] = {c["id"]: {} for c in cs}
    for a, f, mid, d, body, at in rows:
        m = by_msg.get((a, f, mid), [])
        msgs[a].setdefault(f, []).append({
            "id": mid, "text": body or "", "createdAt": _iso(at), "fromUser": {"id": f if d == "in" else int(a)},
            "isFree": True, "price": 0, "mediaCount": len(m), "media": m, "lockedText": False, "isOpened": True})
    chats = {}
    for a, by_fan in msgs.items():
        items = [{"withUser": {"id": f, "_view": "s"}, "unreadMessagesCount": unread.get((a, f), 0),
                  "lastMessage": {k: t[0][k] for k in ("id", "text", "fromUser", "isFree", "price", "createdAt")}}
                 for f, t in by_fan.items()]
        items.sort(key=lambda c: (c["withUser"]["id"] == opened[1] and a == opened[0], c["lastMessage"]["createdAt"]),
                   reverse=True)
        chats[a] = items
    head = chats[opened[0]][0]
    head["lastMessage"] = {**head["lastMessage"], "createdAt": w.now.strftime("%Y-%m-%dT%H:%M:%S+00:00")}
    seeded = [m["id"] for m in reversed(msgs[opened[0]][opened[1]])]
    return chats, msgs, seeded


def _vault(w, n: int) -> tuple[list[dict], dict]:
    """The picker Creator's OF vault page (newest first) and its thumbs as CDN assets."""
    rng, exp = w.rng("slow-conn:vault"), int(w.now.timestamp()) + 6 * 3600
    items, assets = [], {}
    for i in range(n):
        host = chat_media.SIGNED_HOSTS[i % 2]
        path = f"/files/v/{i:04d}/vault_{950_000_000 + i}_300x300.jpg"
        url = chat_media.sign(host, path, exp)
        assets[f"{host}{path}"] = {"host": host, "path": path, "size": rng.randint(*chat_media.THUMB), "url": url}
        f = {"url": url, "width": 300, "height": 300}
        items.append({"id": 950_000_000 + n - i, "type": "photo", "isReady": True, "canView": True, "hasError": False,
                      "createdAt": w.now.strftime("%Y-%m-%dT%H:%M:%S+00:00"),
                      "files": {"thumb": f, "preview": f, "squarePreview": f, "full": f}})
    return items, assets


async def _shot(page, path: str) -> None:
    """A screenshot; once more 200 ms later when Chromium has no frame yet (right after a navigation commits:
    "Unable to capture screenshot", 20261106T111729Z-2026-11-05-slow-connections-3e1c)."""
    try:
        await page.screenshot(path=path)
    except Exception as e:  # noqa: BLE001
        if "Unable to capture screenshot" not in str(e):
            raise
        await asyncio.sleep(0.2)
        await page.screenshot(path=path)


def _fans(texts: list[str]) -> list[int | None]:
    return [int(t.replace(",", "")) if re.fullmatch(r"[\d,]+", t) else None for t in texts]


def req_check(p: str, f: str) -> str:
    return f"{p}: {f} requests within cap"

def profile_checks(p: str):
    """Budget and request check names for one profile."""
    return ((f, budget_check(p, f) if f in BUDGET_MS.get(p, {}) or is_wire(p) else None,
             req_check(p, f)) for f in FLOWS)


def _budget(p: str, f: str) -> int | None:
    if is_wire(p):
        return WIRE_BUDGET_MS[p].get(f)
    if f == "receive":
        return RECEIVE_LIMIT_MS.get(p, RECEIVE_MS)
    return BUDGET_MS[p].get(f)


def cal_check(p: str) -> str:
    return f"{p}: wire RTT calibrated"


WIRE_SKIP = "wire profile: receive judged per wire profile (its budget check), not by RECEIVE_MS"


_IDS = itertools.count(fan_dm.INJECT_ID_BASE)  # one count for every burst of the run: no id twice




async def _burst(ctx, targets: list[dict], opened_fan: dict | None) -> dict:
    """`targets` DM `PER_FAN` each through the WS frame hook, then the opened Fan alone (so it is the newest chat
    again, heading the next profile's Fan List); OF's thread gets each DM too."""
    fake, tracked = ctx.of_wire, {}

    def make(mid, f, k):
        fr = fan_dm.frame(mid, f, f"slop net dm {k + 1}/{PER_FAN}")
        with fake.lock:
            fake.messages.setdefault(f["account_id"], {}).setdefault(f["id"], []).insert(0, fr["api2_chat_message"])
            fake.head_chat(f["account_id"], f["id"], fr["api2_chat_message"])
        if opened_fan and f["id"] == opened_fan["id"] and f["account_id"] == opened_fan["account_id"]:
            tracked[k] = mid
        return fr

    sse = manager.SseListener(ctx.owner.share())
    await sse.start()
    pool = ctx.owner.share(limits=max(10, len({t["account_id"] for t in targets})))
    recs = await fan_dm.serial(pool, targets, PER_FAN, ids=_IDS, make=make)
    if opened_fan:
        await asyncio.sleep(1.1)  # its DMs a clock second after every other: newest by any stamp
        recs += await fan_dm.serial(pool, [opened_fan], PER_FAN, ids=_IDS, make=make)
    stats = await manager.quiesce(ctx.owner)
    await asyncio.sleep(1.0)  # the SSE tail
    await sse.stop()
    await pool.aclose()
    sent = [r for r in recs if r["status"] < 300]
    e2e = [sse.received_at[r["message_id"]] - r["t0"] for r in sent if r["message_id"] in sse.received_at]
    return {"recs": recs, "sent": sent, "e2e": e2e, "missing_sse": len({r["message_id"] for r in sent}
                                                                       - set(sse.message_ids)),
            "stats": stats, "tracked": tracked}


async def _db_checks(ctx, sent: list[dict]) -> tuple[int, int]:
    """(DMs missing from their thread, threads out of send order), from /admin/messages."""
    by: dict[tuple, list[int]] = {}
    for r in sorted(sent, key=lambda r: r["t0"]):
        by.setdefault((r["account_id"], r["fan_id"]), []).append(r["message_id"])
    missing = disorder = 0
    for (a, f), ids in by.items():
        rows = await manager.thread_messages(ctx.owner, a, f)
        if len(rows) > 1 and str(rows[0].get("created_at")) > str(rows[-1].get("created_at")):
            rows = rows[::-1]
        got = [int(m["message_id"]) for m in rows if int(m["message_id"]) in set(ids)]
        missing += len(set(ids) - set(got))
        disorder += got != [i for i in ids if i in set(got)]
    return missing, disorder


async def _drawer(page, group: str) -> str | None:
    """Untimed: the phone's nav drawer open (TopBar's Toggle sidebar) and `group` expanded, its links on screen.
    Returns None, or why not (then _nav falls back to the URL and C_CREATORS_LINK fails with this reason)."""
    try:
        await page.get_by_role("button", name="Toggle sidebar").first.tap(timeout=10_000)
        await page.get_by_role("button", name=group, exact=True).first.tap(timeout=10_000)
        await page.wait_for_timeout(400)
    except Exception as e:  # noqa: BLE001  reported, judged by C_CREATORS_LINK
        return f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
    return None


async def _nav(page, href: str) -> str:
    """Tap the app's own nav link (client-side navigation, as a phone user does); the URL if there is none."""
    a = page.locator(f"a[href='{href}']:visible").first
    if await a.count():
        await a.tap()
        return "link"
    await page.goto(page.url.split("/", 3)[0] + "//" + page.url.split("/", 3)[2] + href, wait_until="commit",
                    timeout=120_000)
    return "url"


async def _cold_relay(ctx, assets: dict) -> dict:
    """Every profile meets the same relay: SIGKILL (its in-memory OF caches gone), its /img disk cache (the harness's
    temp dir, lib/img_relay.py) wiped, started again on the same DB and port, the CDN fake re-armed, and its frames
    quiesced, all untimed."""
    t0 = time.time()
    await asyncio.to_thread(ctx.stack.crash_relay)
    shutil.rmtree(ctx.stack.shard_svc[0] / "img-cache", ignore_errors=True)
    await asyncio.to_thread(ctx.stack.start_relay)
    armed = await arm_run(ctx.owner, ctx.stack.tmp, assets, ctx.param("cdn_ms", CDN_MS) / 1000)
    await manager.quiesce(ctx.owner)
    return {"restart_s": round(time.time() - t0, 1), "img_arm": armed}


async def _warm_up(ctx, browser, edge, timeout_ms: int) -> dict:
    """Untimed, once before the first profile: a throwaway context loads `/` through the edge until Total earnings'
    figure shows, so the Next server's first render (its server chunks loaded on the first request) lands here, not
    in si's dashboard: a phone never pays the server's cold start. The relay still starts cold per profile."""
    t0 = time.time()
    bctx = await browser.new_context(service_workers="block")
    track(ctx, bctx)
    try:
        await bctx.add_cookies([{"name": c.name, "value": c.value, "url": edge.url, "expires": time.time() + 86400}
                                for c in ctx.owner.c.cookies.jar])
        page = await bctx.new_page()
        await page.goto(edge.url + "/", wait_until="commit", timeout=timeout_ms)
        await page.locator('[data-control="total"] [data-figure]').first.wait_for(timeout=timeout_ms)
    finally:
        await bctx.close()
    return {"warm_up_s": round(time.time() - t0, 1)}


async def _profile(ctx, browser, edge, prof: str, plan: dict) -> dict:
    """One profile's flows on a fresh context; answers per flow the meter's verdict, its requests and findings."""
    shots = ctx.out / "screenshots"
    # Service workers blocked: CDP's throttle is the page's, and sw-images.js fetches every /img itself (measured
    # 25-45 ms each under jp-bad's 400 ms, 20261105T145426Z-...-b98f).
    zone = ZONE.get(prof, ZONE_FAR)
    bctx = await browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=3, is_mobile=True,
                                     has_touch=True, user_agent=IPHONE_UA, service_workers="block", timezone_id=zone)
    track(ctx, bctx)  # the pages for slop/map.json (--changed), as dashboard-load's own contexts
    await bctx.add_cookies([{"name": c.name, "value": c.value, "url": edge.url, "expires": time.time() + 86400}
                            for c in ctx.owner.c.cookies.jar])
    out: dict = {"flows": {}, "found": {}, "relay": plan["relay"]}
    failure_evidence = HttpFailureEvidence(bctx)
    try:
        page = await bctx.new_page()
        cdp = await bctx.new_cdp_session(page)
        if is_wire(prof):
            await cdp.send("Network.enable")
            out["conditions"] = {"wire": True}
        else:
            out["conditions"] = await emulate(cdp, prof)
        meter = Meter(cdp)

        async def flow(name: str, act, key: str, *, shot_before: bool = True, idle_ms: int = 1500,
                       drain: bool = False, first_page: tuple = ()) -> dict:
            if drain:  # untimed: earlier prefetches (Next's links, the Fan List's threads) run out, so the flow
                # counts only its own requests
                meter.mark()
                d = await meter.settled(page, "body", idle_ms=DRAIN_MS, timeout_ms=plan["timeout_ms"])
                drained = d["requests"]
            if shot_before:
                await _shot(page, str(shots / f"{prof}-{name}-trigger.png"))
            meter.mark()
            how = await act()
            if not shot_before:
                await _shot(page, str(shots / f"{prof}-{name}-trigger.png"))
            r = await meter.settled(page, key, idle_ms=idle_ms, timeout_ms=plan["timeout_ms"])
            await _shot(page, str(shots / f"{prof}-{name}-settled.png"))
            r["how"] = how
            r["ready_ms"] = r["settled_ms"]
            if first_page:  # ready: the key shown and the first page's reads answered (the prefetch tail aside)
                fp = [q for q in meter.window() if any(rx.match(q["path"]) for rx in first_page)]
                done = fp and r["key_ms"] is not None and all(q["end"] is not None for q in fp)
                r["ready_ms"] = max(r["key_ms"], *(q["end"] for q in fp)) if done else None
                r["first_page_requests"] = len(fp)
            if drain:
                r["drained_requests"] = drained
            html = next((q for q in meter.window() if q["kind"] == "html"), None)
            if html:  # a document load: its first byte (the shell) and its last (the stream's end)
                r["html_ttfb_ms"] = html["resp"]
                r["html_end_ms"] = html["end"]
                r["html_cache_control"] = html.get("cache_control")
            r["reqs"] = _reqs(meter)
            out["flows"][name] = r
            return r

        async def goto():
            await page.goto(edge.url + "/", wait_until="commit", timeout=plan["timeout_ms"])
            return "typed"
        await flow("dashboard", goto, '[data-control="total"] [data-figure]', shot_before=False)
        n_rows = min(CREATORS_PAGE, len(plan["creators"]))
        out["found"]["drawer_error"] = await _drawer(page, "Creators")
        # Observe the actual cold navigation response; never issue an extra
        # health/profile read (or warm reports) to collect identity evidence.
        async with page.expect_response(lambda r: "/health?all_accounts=1" in r.url) as health_response:
            await flow("creators", lambda: _nav(page, "/creators"), f"() => ({ROWS_JS})() >= {n_rows}", drain=True)
        health = await health_response.value
        out["found"]["creator_health"] = {"status": health.status, "body": await health.json()}
        with ctx.of_wire.lock:
            out["found"]["creator_upstream_me"] = [dict(c) for c in ctx.of_wire.calls
                if c["route"] == "GET /api2/v2/users/me" and c.get("t0", c["t"]) >= meter.t0]
        out["found"]["creator_images"] = await page.locator("table img").evaluate_all(
            "imgs => imgs.map(i => ({src:i.getAttribute('src'), complete:i.complete, width:i.naturalWidth}))")
        out["found"]["creator_rows"] = await page.evaluate(ROWS_JS)
        async def mp():  # nav.ts opens Messages Pro as its own window (a phone: a tab): a new document, cache warm
            await page.goto(edge.url + "/messages-pro", wait_until="commit", timeout=plan["timeout_ms"])
            return "new-tab"
        await flow("fan-list", mp, "[data-chat-row]", first_page=FIRST_PAGE)
        out["found"]["fan_rows"] = await page.locator("[data-chat-row]").count()

        with ctx.of_wire.lock:  # OF's thread now: the seeded rows, then what earlier profiles sent and received
            out["found"]["thread_want"] = [m["id"] for m in reversed(
                ctx.of_wire.messages[plan["opened"]["account_id"]][plan["opened"]["id"]])][-THREAD_PAGE:]

        async def tap_row():  # the opened Fan heads the list: its chat is the newest (seeded so, then _burst)
            await page.locator("[data-chat-row]").first.tap()
            return "tap"
        await flow("thread", tap_row, "[data-msg-id]", drain=True)
        out["found"]["thread_url"] = page.url
        out["found"]["thread_ids"] = [int(x) for x in await page.evaluate(
            "() => [...document.querySelectorAll('[data-msg-id]')].map(e => e.dataset.msgId)") if x.isdigit()]

        async def vault():
            await page.locator("[data-composer-area]").get_by_role("button", name="Vault", exact=True).click()
            return "tap"
        await flow("vault", vault, "[role=dialog] [data-tile-id]", drain=True)
        dlg = page.get_by_role("dialog", name="Vault picker")

        async def close_vault():
            await page.keyboard.press("Escape")
            await page.wait_for_timeout(300)
            if await dlg.count():
                await page.keyboard.press("Escape")
        await close_vault()

        text = f"slop net {prof} {ctx.seed}"
        box = page.locator("[data-composer-area] textarea")
        await box.fill(text)
        before = len(ctx.of_wire.sends.get(plan["opened"]["account_id"], []))

        async def send():
            await page.locator("[data-composer-area]").get_by_role("button", name="Send", exact=True).click()
            return "tap"
        await flow("send", send, f"() => [...document.querySelectorAll('[data-msg-id]')].some(e => "
                                 f"e.textContent.includes({json.dumps(text)}))", drain=True)
        with ctx.of_wire.lock:
            got = [s for s in ctx.of_wire.sends.get(plan["opened"]["account_id"], [])[before:]]
        out["found"]["send"] = {"text": text, "posts": [{"fan": s["fan_id"], "text": s["text"]} for s in got]}

        await page.evaluate(SEEN_JS)
        await page.screenshot(path=str(shots / f"{prof}-receive-trigger.png"))  # the open thread, before any frame
        meter.mark()
        b = await _burst(ctx, plan["chunks"][prof], plan["opened"])
        mids = list(b["tracked"].values())
        try:
            await page.wait_for_function("ids => ids.every(i => window.__seen[String(i)])", arg=mids,
                                         timeout=plan["timeout_ms"])
        except Exception:  # noqa: BLE001  judged below
            pass
        seen = await page.evaluate("ids => ids.map(i => window.__seen[String(i)] || null)", mids)
        t0 = {r["message_id"]: r["t0"] for r in b["recs"]}
        vis = [s - t0[m] for m, s in zip(mids, seen, strict=True) if s is not None]
        r = await meter.settled(page, "[data-msg-id]", timeout_ms=30_000)
        await page.screenshot(path=str(shots / f"{prof}-receive-settled.png"))
        settled = round(max(vis)) if vis and len(vis) == len(mids) else None
        r.update(settled_ms=settled, ready_ms=settled, how="ws-frame", key_ms=round(min(vis)) if vis else None,
                 reqs=_reqs(meter))
        out["flows"]["receive"] = r
        out["burst"] = b

        # The open thread left alone `idle_s` (untimed, every profile): what it calls by itself (polls, presence,
        # /img refetches); the /events stream and the beacon aside, as in every flow.
        if plan["idle_s"]:
            meter.mark()
            resigned = _resign_thread(ctx.of_wire, plan["opened"], gen=1 + plan["profiles"].index(prof))
            await page.wait_for_timeout(plan["idle_s"] * 500)
            await page.evaluate("() => document.dispatchEvent(new Event('visibilitychange'))")  # the tab returns
            await page.wait_for_timeout(plan["idle_s"] * 500)
            out["idle"] = {**_idle(meter.window(), plan["idle_s"]), "resigned_urls": resigned}

        # The picker scrolled to the end, untimed and last: on jp-bad it takes long enough (medium: 200 tiles at
        # 1 Mbit/s) that the timed flows after it would meet useChatList's 90 s poll (measured: 13 head reads in
        # receive, 20261105T160900Z-...-710f). A step waits for the network's quiet: the next page queues behind tiles.
        await vault()
        await dlg.locator("[data-tile-id]").first.wait_for(timeout=plan["timeout_ms"])
        last = -1
        for _ in range(60):
            n = await dlg.locator("[data-tile-id]").count()
            if n in (0, last):
                break
            last = n
            meter.mark()
            await dlg.locator("[data-tile-id]").last.scroll_into_view_if_needed(timeout=30_000)
            await meter.settled(page, "body", timeout_ms=plan["timeout_ms"])
        out["found"]["vault_tiles"] = await dlg.locator("[data-tile-id]").count()
        await close_vault()

        # Preserve the original Dashboard return and its request budget. Cards moved
        # to Creator reports extras in #374; do not warm them before Dashboard -> Creators.
        async def dashboard_again():
            await page.goto(edge.url + "/", wait_until="commit", timeout=plan["timeout_ms"])
            return "typed"
        await flow("dashboard-again", dashboard_again, '[data-control="total"] [data-figure]',
                   shot_before=False, drain=True)

        async def reports_document(name):
            async def navigate():
                await page.goto(edge.url + "/analytics/creator-reports", wait_until="commit", timeout=plan["timeout_ms"])
                await page.locator('[aria-controls="creator-reports-extras"]').wait_for(timeout=plan["timeout_ms"])
                return "typed"
            # Keep document reads in the same 5xx/image/private-HTML checks as every other flow.
            return await flow(name, navigate, "body", shot_before=False, drain=True)

        async def extras():
            await page.locator('[aria-controls="creator-reports-extras"]').click()
            return "extras-activation"

        await reports_document("reports-entry-first")
        await flow("reports-first", extras, CARDS_JS, drain=True)
        out["found"]["fans_first"] = await page.evaluate(FANS_JS)
        # Expire the relay's OF caches from this first card visit, then change one
        # actually painted Creator's count. Browser snapshots age by the same shift.
        await asyncio.sleep(AGAIN_AFTER_S)
        count = lambda aid: ctx.of_wire.fan_counts.get(aid, int(aid) % 900 + 100)  # noqa: E731
        first = set(_fans(out["found"]["fans_first"]))
        bumped = next((c["id"] for c in plan["creators"] if count(c["id"]) in first), None)
        if bumped is not None:
            with ctx.of_wire.lock:
                ctx.of_wire.fan_counts[bumped] = count(bumped) + AGAIN_BUMP
        await bctx.add_init_script(CONV_JS % (count(bumped) if bumped is not None else -1))
        await bctx.clock.set_system_time(time.time() + AGAIN_SHIFT_S)
        await reports_document("reports-entry-again")
        r = await flow("reports-again", extras, CARDS_JS, drain=True)
        want = sorted(count(c["id"]) for c in plan["creators"])
        conv = f"() => {{ const f = ({FANS_JS})(); " \
               f"return f.length === {len(plan['creators'])} && " \
               "JSON.stringify(f.map(t => Number(t.replace(/,/g, ''))).sort((a,b) => a-b)) === " \
               f"JSON.stringify({json.dumps(want)}); }}"
        try:  # every count OF's: then the changed one's first paint, from the trigger
            await page.wait_for_function(conv, timeout=AGAIN_WAIT_MS)
            at = await page.evaluate("() => window.__conv || null")
            r["converged_ms"] = round(at - AGAIN_SHIFT_S * 1000 - meter.t0 * 1000) if at else None  # the page's clock
        except Exception:  # noqa: BLE001  judged by C_AGAIN
            r["converged_ms"] = None
        await page.screenshot(path=str(shots / f"{prof}-reports-again-converged.png"))
        out["found"]["again"] = {"bumped": bumped, "new_count": count(bumped) if bumped is not None else None,
                                 "fans": await page.evaluate(FANS_JS), "converged_ms": r["converged_ms"]}
    finally:
        try:
            evidence = await failure_evidence.finish()
            (ctx.out / f"http-failures-{prof}.json").write_text(json.dumps(evidence, indent=2))
        finally:
            await bctx.close()
    return out


async def run(ctx) -> None:  # noqa: C901  one flow, its checks in order
    w = ctx.world
    await agency.seed(w)
    cs = creators_seed.seed(w, ctx.param("creators", CREATORS))
    by_creator = fans.seed(w, cs)
    threads.seed(w, by_creator)
    of_sessions.seed(w, cs)
    data = chat_media.seed(w, ctx.param("chat_assets", w.size["slow_conn_chat_assets"]))
    pick = next(c for c in data["chats"] if not c["stale"])
    opened = {"account_id": pick["account_id"], "id": pick["fan_id"]}
    fan_by_id = {f["id"]: f for f in by_creator[pick["account_id"]]}
    opened.update(username=fan_by_id[pick["fan_id"]]["username"], name=fan_by_id[pick["fan_id"]]["name"])
    fake = ctx.of_wire
    fake.latency_s = ctx.param("of_ms", OF_MS) / 1000
    chats, msgs, seeded = _of_world(w, cs, (pick["account_id"], pick["fan_id"]))
    fake.chats.update(chats)
    fake.messages.update(msgs)
    n_vault = ctx.param("vault_media", w.size["slow_conn_vault_media"])
    fake.vault_media[pick["account_id"]], vault_assets = _vault(w, n_vault)
    assets = {**data["assets"], **vault_assets}  # armed per profile by _cold_relay (--no-ui fetches no /img)
    profiles = [ctx.net] if ctx.net else list(DEFAULT_PROFILES)
    want_rows = min(FANLIST_RENDER, sum(min(FANLIST_PAGE, len(chats[c["id"]])) for c in cs))
    ctx.metric("world", {"creators": len(cs), "fans": sum(len(v) for v in by_creator.values()),
                         "chats": {c["id"]: len(chats[c["id"]]) for c in cs}, "opened": opened,
                         "opened_thread": len(seeded), "vault_media": n_vault,
                         "cdn_assets": len(data["assets"]) + n_vault,
                         "of_ms": round(fake.latency_s * 1000), "profiles": profiles,
                         "want_fan_rows": want_rows})

    # Receive's Fans: per profile its own `--users` (distinct across profiles, the opened Fan apart; --no-ui: one
    # burst), shuffled over the Creators; the opened Fan last. Fewer seeded Fans than that is the harness's fault.
    rng = w.rng("slow-conn:receive")
    pool = [dict(f, account_id=c["id"]) for c in cs for f in by_creator[c["id"]] if f["id"] != opened["id"]]
    rng.shuffle(pool)
    bursts = profiles if ctx.ui else profiles[:1]
    chunks = {p: pool[i * ctx.users:(i + 1) * ctx.users] for i, p in enumerate(bursts)}
    if ctx.users < 1 or any(len(v) != ctx.users for v in chunks.values()):
        raise RuntimeError(f"receive: {len(pool)} Fans seeded, {len(bursts)} bursts x --users={ctx.users} wanted")

    ctx.metric("pins_and_wall", await _pins_and_wall(ctx, cs, opened, by_creator))

    if not ctx.ui:
        b = await _burst(ctx, chunks[profiles[0]], None)
        missing, disorder = await _db_checks(ctx, b["sent"])
        ctx.metric("receive", {"sent": len(b["sent"]), "frame_to_sse_p50": pct(b["e2e"], 0.5),
                               "frame_to_sse_p95": pct(b["e2e"], 0.95), "relay": b["stats"]})
        ctx.check(C_DB, len(b["sent"]) == len(b["recs"]) and missing == 0, sent=len(b["sent"]),
                  recs=len(b["recs"]), missing=missing)
        ctx.check(C_THREAD_ORDER, disorder == 0, threads_out_of_order=disorder)
        ctx.check(C_SSE_ALL, b["missing_sse"] == 0, missing=b["missing_sse"])
        p95 = pct(b["e2e"], 0.95)
        ctx.check(SSE_CHECK, p95 is not None and p95 <= SSE_P95_MS, budget=True, p95=p95, n=len(b["e2e"]))
        for c in UI_CHECKS:
            ctx.skip(c, "--no-ui: no browser")
        for p in PROFILES:
            for _f, budget_name, request_name in profile_checks(p):
                if budget_name:
                    ctx.skip(budget_name, "--no-ui: no browser")
                ctx.skip(request_name, "--no-ui: no browser")
            if is_wire(p):
                ctx.skip(cal_check(p), "--no-ui: no browser")
        ctx.skip(C_NO_5XX, "--no-ui: no browser")
        return

    plan = {"creators": cs, "opened": opened, "chunks": chunks, "idle_s": ctx.param("idle_s", IDLE_S),
            "profiles": profiles,
            "timeout_ms": ctx.param("timeout_ms", WIRE_TIMEOUT_MS if any(map(is_wire, profiles)) else 120_000)}
    edge = await asyncio.to_thread(WanEdge, ctx.stack, 0)
    res: dict[str, dict] = {}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(args=[*LAUNCH_ARGS, *edge.chrome_args])
            try:
                ctx.metric("warm_up", await _warm_up(ctx, browser, edge, plan["timeout_ms"]))
                for p in profiles:
                    plan["relay"] = await _cold_relay(ctx, assets)
                    if not is_wire(p):
                        res[p] = await _profile(ctx, browser, edge, p, plan)
                    else:  # dummynet on the port the browser dials (the edge's), only for this profile's flows
                        with wired(p, [edge.wan.port]) as status:
                            cal = await calibrate(edge.wan.port)
                            (ctx.out / f"net-wire-{p}.txt").write_text(
                                f"{status}\ncalibrate (TCP connect ms, one RTT each): {json.dumps(cal)}\n")
                            res[p] = await _profile(ctx, browser, edge, p, plan)
                        res[p]["wire"] = {"status": status, "calibrate": cal}
                        ctx.metric(f"net_wire_{p}", {"profile": PROFILES[p], "status": status, "calibrate": cal})
                    burst = res[p].pop("burst")
                    res[p]["burst"] = {k: burst[k] for k in ("sent", "e2e", "missing_sse", "stats", "tracked")}
                    (ctx.out / f"net-{p}.json").write_text(json.dumps(res[p], indent=1, default=str))
                warm = await _warm_reuse(ctx, browser, edge, plan, by_creator)
            finally:
                await browser.close()
    finally:
        edge.close()

    # The table: profile x flow, ready (judged) / settled / key / requests / KB, budget and target.
    rows = []
    for p in profiles:
        for f in FLOWS:
            r = res[p]["flows"].get(f, {})
            rows.append(f"{p:10} {f:10} {str(r.get('ready_ms')):>7} {str(r.get('settled_ms')):>8} "
                        f"{str(r.get('key_ms')):>6} {str(r.get('requests')):>5} "
                        f"{round((r.get('bytes') or 0) / 1024, 1):>7} {str(_budget(p, f) or '-'):>7} "
                        f"{str(TARGET_MS.get(p, {}).get(f) or '-'):>7} "
                        f"{str(r.get('html_ttfb_ms', '-')):>5}/{str(r.get('html_end_ms', '-')):<5} "
                        f"{r.get('how')}")
    ctx.note("ms from the trigger: key = the key shown, settled = it + the network 1.5 s quiet, ready = what the "
             "budget judges (settled; fan-list: the rows + the first page's reads, its prefetch tail aside; receive: "
             "frame -> bubble, key the first DM's, ready = settled the last's), KB on the wire:",
             f"{'profile':10} {'flow':10} {'ready':>7} {'settled':>8} {'key':>6} {'reqs':>5} {'KB':>7} "
             f"{'budget':>7} {'target':>7} {'html ttfb/end':13}",
             *rows)
    # Where settled trails the paint by seconds (jp-bad dashboard: #237's per-Creator background queue paces the
    # badge / roster reads after the figure shows), the paint time a fix thread wants is the key column; named here.
    paced = [f"{p} {f}: key {r['key_ms']} ms, judged {r['ready_ms']} ms (reads after the paint: net-{p}.json)"
             for p in profiles for f, r in res[p]["flows"].items() if f in BUDGET_MS.get(p, {})
             and r.get("key_ms") is not None and r.get("ready_ms") is not None
             and r["ready_ms"] - r["key_ms"] > PACED_GAP_MS]
    if paced:
        ctx.note(f"judged (ready) > key + {PACED_GAP_MS} ms (the budget judges the key + network idle):", *paced)
    ctx.metric("flows", {p: {f: {k: res[p]["flows"].get(f, {}).get(k) for k in
                                 ("ready_ms", "settled_ms", "key_ms", "requests", "bytes", "by_kind", "pending",
                                  "how", "converged_ms", "html_ttfb_ms", "html_end_ms")}
                             for f in FLOWS} for p in profiles})
    ctx.metric("target_ms", TARGET_MS)
    reads = {p: _thread_reads(res[p]["flows"].get("thread", {}).get("reqs", []), WAVE_GAP_MS, THREAD_LOCAL) for p in profiles}
    ctx.metric("thread_reads", reads)
    ctx.note("thread open: waves, routes read twice, /admin/screens/chat calls, local reads per route:",
             *(f"{p:10} waves {d['waves']}  dupes {d['dupes'] or '-'}  bundle {d['bundle']}  local {len(d['local'])}"
               for p, d in reads.items()))
    idle = {p: res[p].get("idle") for p in profiles}
    ctx.metric("idle", idle)
    ctx.note("open thread left alone (idle_s): requests/min total, /img, top routes:",
             *(f"{p:10} {d['per_min']:>6} {d['img_per_min']:>6}  "
               + ", ".join(f"{k} {v}" for k, v in list(d["by_route"].items())[:8])
               for p, d in idle.items() if d))
    # Request durations per profile x flow (every profile; the wire profiles' question: minute-long requests?).
    req_ms = {p: {f: _req_ms(res[p]["flows"].get(f, {})) for f in FLOWS} for p in profiles}
    ctx.metric("req_ms", req_ms)
    ctx.note("request ms per flow (SSE and beacon aside): n p50 p95 max  >10s >60s unfinished failed  slowest",
             *(f"{p:12} {f:10} {d['n']:>4} {str(d['p50']):>7} {str(d['p95']):>7} {str(d['max']):>7}  "
               f"{d['over_10s']:>3} {d['over_60s']:>3} {d['unfinished']:>3} {d['failed']:>3}  {d['max_path']}"
               for p, by in req_ms.items() for f, d in by.items()))

    # The warm leg (fetch-diet 16): X opened inside the window rides the warm; Y past it reads again.
    ctx.metric("warm_reuse", warm)
    wx, wy = warm["x"], warm["y"]
    ctx.check(WARM_REUSED, "error" not in warm and wx.get("open_after_warm_s", 99) < WARM_REUSE_S
              and wx.get("browser_heads") == 1 and wx.get("wire_heads") == 1, **warm)
    ctx.check(WARM_FRESH, "error" not in warm and wx.get("late_dm_ms") is not None
              and wy.get("open_after_warm_s", 0) > WARM_REUSE_S and wy.get("browser_heads") == 2
              and wy.get("wire_heads") == 2, **warm)

    # Correctness, per profile.
    bad_rows = {p: res[p]["found"].get("fan_rows") for p in profiles if res[p]["found"].get("fan_rows") != want_rows}
    ctx.check(C_ROWS, not bad_rows, want=want_rows, got=bad_rows)
    bad_cr = {p: res[p]["found"].get("creator_rows") for p in profiles
              if res[p]["found"].get("creator_rows") != min(CREATORS_PAGE, len(cs))}
    ctx.check(C_CREATORS, not bad_cr, want=min(CREATORS_PAGE, len(cs)), got=bad_cr)
    ctx.check(C_CREATORS_LINK, all(res[p]["flows"]["creators"].get("how") == "link" for p in profiles),
              how={p: res[p]["flows"]["creators"].get("how") for p in profiles},
              drawer_error={p: res[p]["found"].get("drawer_error") for p in profiles})
    bad_order = {p: {"want": res[p]["found"]["thread_want"], "got": res[p]["found"].get("thread_ids")}
                 for p in profiles if res[p]["found"].get("thread_ids") != res[p]["found"]["thread_want"]}
    ctx.check(C_ORDER, not bad_order, wrong=bad_order, urls={p: res[p]["found"].get("thread_url") for p in profiles})
    ctx.check(THREAD_ONCE, not any(d["dupes"] or d["older"] > MAX_FILL_PAGES for d in reads.values()),
              dupes={p: d["dupes"] for p, d in reads.items() if d["dupes"]},
              older={p: d["older"] for p, d in reads.items()}, max_fill_pages=MAX_FILL_PAGES)
    ctx.check(THREAD_BUNDLE, all(d["bundle"] == 1 and not d["local"] for d in reads.values()),
              bundle={p: d["bundle"] for p, d in reads.items()}, local={p: d["local"] for p, d in reads.items()})
    bad_v = {p: res[p]["found"].get("vault_tiles") for p in profiles if res[p]["found"].get("vault_tiles") != n_vault}
    ctx.check(C_VAULT, not bad_v, want=n_vault, got=bad_v)
    # A tile the page itself cancelled (MediaTile aborts on unmount: ERR_ABORTED, no answer) is not an answer.
    imgs = [(p, f, q["status"], q["failed"]) for p in profiles for f, r in res[p]["flows"].items()
            for q in r.get("reqs", []) if q["kind"] == "img" and q["path"].startswith("/img")]
    answered = [x for x in imgs if x[3] != "net::ERR_ABORTED"]
    bad_img = [x for x in answered if x[2] != 200]
    ctx.check(C_IMG, bool(answered) and not bad_img, n=len(answered), cancelled=len(imgs) - len(answered),
              bad=bad_img[:10])
    bad_send = {p: res[p]["found"]["send"] for p in profiles
                if [re.sub(r"<[^>]+>", "", x["text"]) for x in res[p]["found"]["send"]["posts"]]
                != [res[p]["found"]["send"]["text"]]
                or res[p]["flows"]["send"].get("key_ms") is None}
    ctx.check(C_SEND, not bad_send, wrong=bad_send)
    five = [(p, f, q["status"], q["path"][:120]) for p in profiles for f, r in res[p]["flows"].items()
            for q in r.get("reqs", []) if (q["status"] or 0) >= 500]
    ctx.check(C_NO_5XX, not five, n=len(five), bad=five[:10])
    again = {p: res[p]["found"].get("again", {}) for p in profiles}
    ctx.check(C_AGAIN, all(a.get("bumped") is not None and a.get("converged_ms") is not None for a in again.values()),
              again=again, cards_ms={p: res[p]["flows"].get("reports-again", {}).get("key_ms") for p in profiles})

    fetched = {f"{p} {f}": paths for p in profiles for f, rxs in INLINE_READS.items()
               if (paths := [q["path"][:120] for q in res[p]["flows"].get(f, {}).get("reqs", [])
                             if q["method"] == "GET" and any(rx.match(q["path"]) for rx in rxs)])}
    # The Dashboard's document loads: its card bundle (first page, no `accounts=`) the page's own GET, exactly once.
    dash_bundle = {f"{p} {f}": [q["path"][:120] for q in res[p]["flows"].get(f, {}).get("reqs", [])
                                if q["method"] == "GET" and DASH_BUNDLE.match(q["path"])]
                   for p in profiles for f in ("dashboard", "dashboard-again")}
    ctx.check(C_INLINE, not fetched and all(len(x) == 1 for x in dash_bundle.values()), fetched=fetched,
              dash_bundle=dash_bundle,
              html={p: {f: [res[p]["flows"].get(f, {}).get(k) for k in ("html_ttfb_ms", "html_end_ms")]
                        for f in INLINE_READS} for p in profiles})

    cc = {f"{p} {f}": r.get("html_cache_control") for p in profiles for f, r in res[p]["flows"].items()
          if "html_ttfb_ms" in r}
    ctx.check(C_HTML_PRIVATE, bool(cc) and all(v and "private" in v and "no-store" in v for v in cc.values()),
              cache_control=cc)

    sent = [r for p in profiles for r in res[p]["burst"]["sent"]]
    recs_n = (ctx.users + 1) * PER_FAN * len(profiles)  # + the opened Fan, after each burst
    missing, disorder = await _db_checks(ctx, sent)
    ctx.check(C_DB, len(sent) == recs_n and missing == 0, sent=len(sent), want=recs_n, missing=missing)
    ctx.check(C_THREAD_ORDER, disorder == 0, threads_out_of_order=disorder)
    ctx.check(C_SSE_ALL, all(res[p]["burst"]["missing_sse"] == 0 for p in profiles),
              missing={p: res[p]["burst"]["missing_sse"] for p in profiles})
    ctx.check(C_VISIBLE, all(res[p]["flows"]["receive"].get("settled_ms") is not None for p in profiles),
              frame_to_visible={p: res[p]["flows"]["receive"].get("settled_ms") for p in profiles})
    e2e = [x for p in profiles for x in res[p]["burst"]["e2e"]]
    p95 = pct(e2e, 0.95)
    ctx.check(SSE_CHECK, p95 is not None and p95 <= SSE_P95_MS, budget=True, p95=p95, limit_ms=SSE_P95_MS,
              n=len(e2e))
    rcv = {p: res[p]["flows"]["receive"].get("ready_ms") for p in profiles if not is_wire(p)}
    if rcv:  # a wire profile's /events rides the shaped line: its own receive budget (below), not RECEIVE_MS
        lim = {p: RECEIVE_LIMIT_MS.get(p, RECEIVE_MS) for p in rcv}
        ctx.check(C_RECEIVE, all(v is not None and v <= lim[p] for p, v in rcv.items()), budget=True,
                  ready_ms=rcv, limit_ms=lim)
    else:
        ctx.skip(C_RECEIVE, WIRE_SKIP)

    # Budgets: ready per profile x flow (the fault: si's, everywhere), requests per flow.
    forced = ctx.fault == SI_FORCED
    lossy_forced = ctx.fault == LOSSY_SI_FORCED
    for p in PROFILES:
        if is_wire(p):  # budgets (WIRE_BUDGET_MS, receive included), request caps, the calibration
            if p not in res:
                not_run = f"wire profile: run alone with --net={p}" + (
                    "" if HELPER.exists() else f" (helper not installed: {INSTALL})")
                for _f, budget_name, request_name in profile_checks(p):
                    if budget_name:
                        ctx.skip(budget_name, not_run)
                    ctx.skip(request_name, not_run)
                ctx.skip(cal_check(p), not_run)
                continue
            for f, budget_name, request_name in profile_checks(p):
                r = res[p]["flows"].get(f, {})
                lim = _budget("si", f) if lossy_forced else WIRE_BUDGET_MS[p].get(f)
                v = r.get("ready_ms")
                if lim is not None:  # dashboard-again: no wire budget yet (recorded)
                    ctx.check(budget_name, v is not None and v <= lim, budget=True, key_ms=r.get("key_ms"),
                              ready_ms=v, limit_ms=lim, settled_ms=r.get("settled_ms"), pending=r.get("pending"),
                              req_max_ms=req_ms[p][f]["max"])
                cap = int(REQ_PER_DM_WIRE * len(res[p]["burst"]["sent"])) if f == "receive" else REQ_MAX[f]
                ctx.check(request_name, (r.get("requests") or 0) <= cap, requests=r.get("requests"), limit=cap,
                          by_kind=r.get("by_kind"))
            cal, rtt = res[p]["wire"]["calibrate"], PROFILES[p]["rtt_ms"]
            tol = max(CAL_TOL_MS, CAL_TOL * rtt)
            ctx.check(cal_check(p), cal["median_ms"] is not None and abs(cal["median_ms"] - rtt) <= tol,
                      median_ms=cal["median_ms"], rtt_ms=rtt, tolerance_ms=tol, failed=cal["failed"])
            continue
        for f, budget_name, request_name in profile_checks(p):
            if p not in res:
                if budget_name:
                    ctx.skip(budget_name, f"--net={ctx.net}: profile not run")
                ctx.skip(request_name, f"--net={ctx.net}: profile not run")
                continue
            r = res[p]["flows"].get(f, {})
            if f in BUDGET_MS[p]:
                lim = BUDGET_MS["si"][f] if forced else BUDGET_MS[p][f]
                v = r.get("ready_ms")
                ctx.check(budget_name, v is not None and v <= lim, budget=True, key_ms=r.get("key_ms"),
                          ready_ms=v, limit_ms=lim, settled_ms=r.get("settled_ms"), pending=r.get("pending"))
            cap = int(REQ_PER_DM * len(res[p]["burst"]["sent"])) if f == "receive" else REQ_MAX[f]
            ctx.check(request_name, (r.get("requests") or 0) <= cap, requests=r.get("requests"), limit=cap,
                      by_kind=r.get("by_kind"))
