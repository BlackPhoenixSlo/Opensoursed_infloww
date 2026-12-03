from __future__ import annotations

import asyncio
import itertools
import re
import sys
import time
from collections import Counter, defaultdict
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from pathlib import Path

from slop.actors import chatter
from slop.actors.manager import SseListener
from slop.lib.client import Recorder
from slop.lib.procmon import pct
from slop.lib import sweep_pacing_backfill
from slop.lib.sweep_pacing_evidence import TX_START as _TX_START, held, scan_one, tx_status as _tx_status
from slop.lib.sweep_pacing_faults import (BG_P95, COUNTS, GATED, GROWTH, GROWTH_ROUTE, NO_429_USER, NO_5XX,
                                          PAGES_SPACED, PREWARM_SCOPE, RETRY_ONCE, SKIPS, STARTDATE_ISO, TERMINAL, TX_BUDGET,
                                          TX_NEW_ROW, TX_WINDOW, USER_P95, WINDOW_IGNORED)
from slop.lib import sweep_pacing_promo_cap, sweep_pacing_proxy, sweep_pacing_watermark
from slop.lib.sweep_pacing_ledger import (CROWD_N, CROWD_ROWS, DEEP_BELOW, DEEP_FAIL_AFTER, DEEP_ROWS, LEDGER_ID,
                                          LEDGER_ID_STRIDE, REACT_BELOW, REACT_BLANK_AFTER, REACT_DISPUTED,
                                          REACT_FLIP_FROM, REACT_FLIPS, REACT_GAP_D, REACT_HELD, REACT_ROWS, TX_CYCLES,
                                          iso as _iso, pages as _pages, sale as _sale, tx_row as _tx_row)
from slop.lib.sweep_pacing_wire import TOO_MANY, TX_CAP, SweepWire
from slop.seed import creators, fans, of_sessions, ts

sys.path.append(str(Path(__file__).resolve().parents[2] / "service"))
from of_pacing import JITTER_S, PAGE_GAP_S, READ_BUDGET_S  # noqa: E402

PROFILE = "agency_inbox"
UI = False
OF_WIRE = True
FAULT = "sweep-unpaced"
KNOBS = {"PREWARM_SPREAD_S": 0.0}
IDLE_SLACK_S = 1.0
SPACE_SLACK_S = 0.1
RETRY_SLACK_S = 0.1
RETRY_WINDOW_S = 15.0
CLOSE_SLACK_S = 1.0
IN_FLIGHT_S = 0.5
COOL_ROUND_S = 0.5
LOOKUP_TIMEOUT_S = READ_BUDGET_S + 15.0
BURSTS, BURST_N, BURST_EVERY_S = 6, 8, 15.0
USER_AT_S = tuple(round(3.0 + 1.6 * k, 1) for k in range(5))
GROWTH_SETTLE_S = 2.5
EARNINGS_N, EARNINGS_EVERY_S, EARNINGS_MAX_MS = 24, 0.5, 2_000
NEW_ROW_AGO = (timedelta(hours=10), timedelta(days=3))
TX_TICK_S, TX_FULL_S, TX_RECENT_H = 900, 7200, 24
TX_HEADROOM = 1.5
LEDGER_FANS = 40
NEW_ROWS_STRIDE = 10
BLANK_ROWS, BLANK_OLD, BLANK_GAP_D = 900, 20, 6
GAP_ROWS, GAP_HELD, GAP_BELOW = 1_540, 200, 300
ADMIN_RUN_TIMEOUT_S = 120
GROWTH_PROMOS, GROWTH_CLAIMED, GROWTH_CLAIMS = 250, 5, 100
CLAIMER_PAGE = 20
LISTED_CLAIMS = 20
DISPLAY_PROMOS, DISPLAY_CLAIMED, DISPLAY_CLAIMS = 3, 2, 20
PROMO_LIST_ID = "910000001"
TERMINAL_SNAPSHOT = 120
RUN_TIMEOUT_S = 900
USER_READ_P95_MS = 1_000
# the name fill is user-triggered, never paced: paced it measured 11-13 s
BACKGROUND_LOOKUP_P95_MS = 3_000
P95_VS_LAST = (1.25, 50)
P95_VS_LAST_MIN_N = 10
EXPECTED_TRACEBACKS = tuple((m, '"code": 429') for m in (
    "OF fetch failed", "ingest_tx_scan failed", "ingest_tx_scan_failed", "ingest_tx_backfill failed",
    "link_metrics refresh failed", "link_prewarm failed"))
TX_COLS = ("account_id, fan_id, kind, message_id, amount_cents, currency, occurred_at, ingested_at, "
           "provider_transaction_id, status, net_cents, fee_cents, vat_cents, source, description")
WALK_ROUTES = ("campaigns", "trials", "promotions", "subscribers", "transactions")
PREWARM_ROUTES = ("campaigns", "trials", "promotions")
_SKIP = re.compile(r"bg_walk_skip account=(\S+) kind=link_prewarm")
_NO_LIST = re.compile(r"link_prewarm_skip account=(\S+) reason=no_list_sync")
_TX_FULL_OK = re.compile(r"ingest_tx_scan_end account=(\S+) mode=refresh ")
_TX_IGNORED = "ingest_tx_recent_window_ignored"
_TX_EMPTY = "ingest_tx_recent_walk_empty"
_CLOSED = re.compile(r"of_gate_closed account=(\S+) step=\d+ cooldown_s=(\d+)")


def _seed_of(sw: SweepWire, w, aids: list[str], n_promo: dict[str, int], n_sub: int, n_tx: int,
             growth: str) -> None:
    rng = w.rng("scenario:sweep-pacing:of")
    fans = w.data["fans"]
    for i, a in enumerate(aids):
        base = 10_000_000_000 + i * 1_000_000
        n = n_promo[a]
        sw.promos[a] = [{"id": base + k, "message": f"slop promo {k}", "price": 4.99, "type": "all",
                         "claimsCount": GROWTH_CLAIMS if a == growth and k < GROWTH_CLAIMED else 0,
                         "subscribeCounts": 10, "subscribeDays": 0,
                         "createdAt": _iso(w.now - timedelta(days=n - k)), "finishedAt": None,
                         "isFinished": True, "canClaim": False} for k in range(n)]
        ids = [f["id"] for f in fans[a]]
        ids += [base + 500_000 + k for k in range(max(0, n_sub - len(ids)))]
        sw.subs[a] = [{"id": fid, "name": f"Fan {fid}", "username": f"u{fid}",
                       "subscribedOnData": {"status": "Active" if rng.random() < 0.7 else "Cancelled",
                                            "subscribeAt": _iso(w.now - timedelta(days=rng.randint(1, 300))),
                                            "expiredAt": _iso(w.now + timedelta(days=rng.randint(1, 30))),
                                            "renewedAt": None}} for fid in ids[:n_sub]]
        if a == growth:
            for k in range(GROWTH_CLAIMED):
                sw.claims[(a, base + k)] = [
                    {"id": base + 700_000 + k * 1_000 + j, "name": f"Claimer {j}", "username": f"c{k}_{j}",
                     "subscribedOnData": {"subscribeAt": _iso(w.now - timedelta(days=j + 1))}}
                    for j in range(GROWTH_CLAIMS)]
        rows = []
        for k in range(n_tx):
            fan = rng.choice(ids)
            cents = rng.randint(5, 50) * 100
            rows.append(_tx_row(base + 900_000 + k, fan, cents, w.now - timedelta(minutes=1 + k * 6 * 24 * 60 // max(n_tx, 1))))
        sw.txs[a] = rows


def _ledger(rng, base: int, fan_ids: list[int], n: int, top, span: timedelta, *, ties: int = 1,
            loading_every: int = 0) -> list[dict]:
    step = span / max(n // ties, 1)
    return [_tx_row(base + k, rng.choice(fan_ids), rng.randint(5, 50) * 100, top - step * (k // ties),
                    "loading" if loading_every and k % loading_every == 0 else "done") for k in range(n)]


def _hold_by_sql(con, w, aid: str, rows: list[dict], status=lambda _k: "cleared") -> Counter:
    spend: Counter = Counter()
    tx = []
    for k, r in enumerate(rows):
        cents, fan = round(r["amount"] * 100), r["user"]["id"]
        st = status(k)
        spend[fan] += 0 if st == "chargedback" else cents
        tx.append((aid, fan, _sale(r)[0], None, cents, "USD", ts(datetime.fromisoformat(r["createdAt"]).replace(tzinfo=None)),
                   ts(w.now), str(r["id"]), st, round(r["net"] * 100), round(r["fee"] * 100), 0, "ledger", r["description"]))
    con.executemany(f"INSERT INTO transactions ({TX_COLS}) VALUES ({','.join('?' * 15)})", tx)
    con.executemany("UPDATE fans SET lifetime_spend_cents = ? WHERE account_id = ? AND fan_id = ?",
                    [(c, aid, f) for f, c in spend.items()])
    return spend


def _seed_ledger_creators(w, sw: SweepWire) -> tuple[str, str, str, str, list[str], dict[str, list[dict]], str, str]:
    extras = creators.extra(w, 4 + CROWD_N + sweep_pacing_proxy.PX_N + 2)
    keep = w.data["fans"]
    pool = fans.seed(w, extras, LEDGER_FANS)
    w.data["fans"] = keep
    of_sessions.seed(w, [*w.data["creators"], *extras])
    deep, react, blank, gap = (extras[k]["id"] for k in range(4))
    crowd = [c["id"] for c in extras[4:4 + CROWD_N]]
    px = [c["id"] for c in extras[4 + CROWD_N:-2]]
    cap, display = extras[-2]["id"], extras[-1]["id"]
    rng = w.rng("scenario:sweep-pacing:ledger")
    ids = {c["id"]: [f["id"] for f in pool[c["id"]]] for c in extras}
    sw.txs[deep] = [*_ledger(rng, LEDGER_ID["deep"], ids[deep], DEEP_ROWS, w.now - timedelta(hours=3), timedelta(days=80),
                             ties=3, loading_every=7),
                    *_ledger(rng, LEDGER_ID["deep_below"], ids[deep], DEEP_BELOW, w.now - timedelta(days=100), timedelta(days=20))]
    rows = _ledger(rng, LEDGER_ID["react"], ids[react], REACT_ROWS, w.now - timedelta(hours=2),
                   timedelta(days=REACT_GAP_D - 2))
    sw.txs[react] = [*rows, *_ledger(rng, LEDGER_ID["react_below"], ids[react], REACT_BELOW,
                                     w.now - timedelta(days=REACT_GAP_D + 3), timedelta(days=7))]
    blank_old = _ledger(rng, LEDGER_ID["blank_old"], ids[blank], BLANK_OLD, w.now - timedelta(days=BLANK_GAP_D + 3),
                        timedelta(days=7))
    sw.txs[blank] = [*_ledger(rng, LEDGER_ID["blank"], ids[blank], BLANK_ROWS, w.now - timedelta(hours=2),
                              timedelta(days=BLANK_GAP_D - 1)), *blank_old]
    day = timedelta(days=1) / 110
    gap_rows = _ledger(rng, LEDGER_ID["gap"], ids[gap], GAP_ROWS + GAP_HELD + GAP_BELOW, w.now - timedelta(hours=1),
                       day * (GAP_ROWS + GAP_HELD + GAP_BELOW))
    sw.txs[gap] = gap_rows
    gap_held = gap_rows[GAP_ROWS:GAP_ROWS + GAP_HELD]
    for k, a in enumerate(crowd):
        sw.txs[a] = _ledger(rng, LEDGER_ID["crowd"] + k * LEDGER_ID_STRIDE, ids[a], CROWD_ROWS, w.now - timedelta(hours=4), timedelta(days=30))
        sw.share[a] = "crowd-proxy"
    px_rows = {a: sweep_pacing_proxy.ledger_rows(rng, LEDGER_ID["px"] + k * LEDGER_ID_STRIDE, ids[a], w.now)
               for k, a in enumerate(px)}
    sw.honest |= {deep, react, blank, gap, *crowd, *px}
    sale = rows[REACT_DISPUTED]
    sw.disputes[react] = [{"id": 0, "createdAt": _iso(w.now - timedelta(days=1)), "paymentType": _sale(sale)[1],
                           "payment": sale | {"id": f"dispute-{sale['id']}", "status": "undo"}}]
    pending = {0, *range(REACT_FLIP_FROM, REACT_FLIP_FROM + REACT_FLIPS)}
    held = rows[:REACT_HELD]

    def at(r: dict) -> str:
        return ts(datetime.fromisoformat(r["createdAt"]).replace(tzinfo=None))

    con = w.sql()
    with con:
        con.execute(f"UPDATE fans SET lifetime_spend_cents = 0 WHERE account_id IN ({','.join('?' * len(extras))})",
                    [c["id"] for c in extras])
        _hold_by_sql(con, w, react, held,
                     lambda k: "chargedback" if k == REACT_DISPUTED else "pending" if k in pending else "cleared")
        _hold_by_sql(con, w, blank, blank_old)
        _hold_by_sql(con, w, gap, gap_held)
        scan = ("INSERT INTO transaction_scan_history (account_id, fully_backfilled, backfill_floor, oldest_seen_occurred_at, "
                "newest_seen_occurred_at, current_status, consecutive_failures, last_scan_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)")
        for a, done, floor, oldest, newest, st, streak in (
                (react, 1, ts(w.now - timedelta(days=90)), at(held[-1]), at(held[0]), "ok", 0),
                (blank, 1, ts(w.now - timedelta(days=90)), at(blank_old[-1]), at(blank_old[0]), "ok", 0),
                (gap, 0, ts(w.now - timedelta(days=40)), at(gap_held[-1]), at(gap_held[0]), "backfill_partial", 0),
                (deep, 0, None, None, None, "error", 2)):
            con.execute(scan, (a, done, floor, oldest, newest, st, streak, ts(w.now), ts(w.now)))
    con.close()
    return deep, react, blank, gap, crowd, px_rows, cap, display


def _seed_lists(w, sw: SweepWire, aids: list[str], listed: str, display: str) -> int:
    con = w.sql()
    with con:
        con.executemany("INSERT INTO promo_list_settings (account_id, enabled, list_id, list_name, updated_at)"
                        " VALUES (?, 1, ?, 'slop promo fans', ?)", [(a, PROMO_LIST_ID, ts(w.now)) for a in aids])
    lp = sw.promos[listed][0]
    lp["claimsCount"] = LISTED_CLAIMS
    sw.claims[(listed, lp["id"])] = [{"id": lp["id"] + 800_000 + j, "name": f"Listed {j}", "username": f"l{j}",
                                      "subscribedOnData": {"subscribeAt": _iso(w.now - timedelta(days=j + 1))}}
                                     for j in range(LISTED_CLAIMS)]
    base = 60_000_000_000
    sw.promos[display] = [{"id": base + k, "message": f"slop display promo {k}", "price": 4.99, "type": "all",
                           "claimsCount": DISPLAY_CLAIMS if k < DISPLAY_CLAIMED else 0, "subscribeCounts": 10,
                           "subscribeDays": 0, "createdAt": _iso(w.now - timedelta(days=k + 1)), "finishedAt": None,
                           "isFinished": False, "canClaim": True} for k in range(DISPLAY_PROMOS)]
    for k in range(DISPLAY_CLAIMED):
        sw.claims[(display, base + k)] = [{"id": base + 900_000 + k * 1_000 + j, "name": f"Shown {j}",
                                           "username": f"s{k}_{j}",
                                           "subscribedOnData": {"subscribeAt": _iso(w.now - timedelta(days=j + 1))}}
                                          for j in range(DISPLAY_CLAIMS)]
    cid = base + 500_000
    with sw.fake.lock:
        sw.fake.campaigns[display] = [{"id": cid, "campaignCode": 1, "campaignName": "slop IG", "countTransitions": 40,
                                       "countSubscribers": 5, "createdAt": _iso(w.now - timedelta(days=9)),
                                       "endDate": None}]
    con = w.sql()
    with con:
        con.execute("INSERT INTO link_meta (account_id, kind, of_id, source, updated_at) VALUES (?, 'campaign', ?, 'IG', ?)",
                    (display, cid, ts(w.now)))
    con.close()
    return lp["id"]


def _seed_mirror(w, aid: str, fans: list[dict]) -> str:
    seen = ts(w.now - timedelta(hours=2))
    con = w.sql()
    con.executemany(
        "INSERT INTO subscriber_snapshot (account_id, fan_id, subscribe_at, expired_at, renew_on, seen_at,"
        " resubscribed_at) VALUES (?, ?, ?, ?, ?, ?, NULL)",
        [(aid, int(f["id"]), ts(w.now - timedelta(days=30)), ts(w.now + timedelta(days=5)), 1, seen)
         for f in fans[:TERMINAL_SNAPSHOT]])
    con.commit()
    con.close()
    return seen


def _snapshot(w, aid: str) -> tuple[int, str | None]:
    con = w.sql()
    n, last = con.execute("SELECT COUNT(*), MAX(seen_at) FROM subscriber_snapshot WHERE account_id = ?",
                          (aid,)).fetchone()
    con.close()
    return n, last


async def run(ctx) -> None:
    with ExitStack() as wires:
        await _run(ctx, wires)


async def _run(ctx, wires: ExitStack) -> None:  # noqa: C901  one flow, its checks in order
    w = await ctx.build(PROFILE)
    aids = [c["id"] for c in w.data["creators"]]
    busy, idle = aids[::2], aids[1::2]
    growth, terminal = busy[-1], idle[-1]
    n_promo_all = int(ctx.param("promos", w.size["sweep_pacing_promos"]))
    n_promo = {a: GROWTH_PROMOS if a == growth else n_promo_all for a in aids}
    n_sub = int(ctx.param("subscribers", w.size["sweep_pacing_subscribers"]))
    n_tx = int(ctx.param("transactions", w.size["sweep_pacing_transactions"]))
    fake = ctx.of_wire
    sw = SweepWire(fake)
    sw.window = ctx.fault != WINDOW_IGNORED
    deep, react, blank, gap_a, crowd, px_rows, cap, display = _seed_ledger_creators(w, sw)
    px = list(px_rows)
    ledger_only = (deep, react, blank, gap_a, *crowd)
    _seed_of(sw, w, aids, n_promo, n_sub, n_tx, growth)
    listed = idle[0]
    listed_promo = _seed_lists(w, sw, aids, listed, display)
    for a in idle:
        sw.inject[(a, "promotions")] = {"offset": 100, "text": "Too many requests. Please allow 2 seconds"}
        sw.inject[(a, "subscribers")] = {"offset": 100, "text": TOO_MANY}
        sw.inject[(a, "transactions")] = {"offset": 100, "text": "Too many requests"}
    sw.inject[(terminal, "subscribers")] = {"offset": 100, "text": TOO_MANY, "times": 2}
    sw.inject[(busy[0], "users_list")] = {"offset": 0, "view": "x", "text": TOO_MANY}
    sw.inject[(deep, "transactions")] = {"offset": 0, "marker": True, "skip": DEEP_FAIL_AFTER - 1, "text": TOO_MANY,
                                         "times": 2}
    sw.inject[(react, "transactions")] = {"offset": 0, "marker": True, "skip": REACT_BLANK_AFTER, "empty": True}
    sw.inject[(blank, "transactions")] = {"offset": 0, "empty": True}
    sw.install()
    mirror_seen = _seed_mirror(w, terminal, sw.subs[terminal])
    mirror0 = _snapshot(w, terminal)
    con = w.sql()
    tx0 = dict(con.execute("SELECT account_id, COUNT(*) FROM transactions GROUP BY account_id").fetchall())
    con.close()
    ctx.metric("world", {"creators": len(aids), "busy": busy, "idle": idle, "growth": growth, "terminal": terminal,
                         "listed": listed, "display": display,
                         "promos": n_promo_all, "subscribers": n_sub, "transactions": n_tx, "users": ctx.users})

    r = await ctx.owner.post("/__slop/sweep-pacing/knobs", json=KNOBS)
    r.raise_for_status()
    knobs = r.json()
    gap, jitter = PAGE_GAP_S, JITTER_S
    rest = [*aids, deep, react, blank, gap_a]
    per = sweep_pacing_proxy.PER_PROXY
    bound = await sweep_pacing_proxy.bind(ctx, wires, [list(crowd), *(rest[k:k + per] for k in range(0, len(rest), per))])
    ctx.metric("proxies", {"bound": bound, "per_proxy": dict(Counter(bound.values()))})

    sse_http = ctx.owner.share()
    sse = SseListener(sse_http, states=("transaction_recorded",))
    await sse.start()
    for a, gap_d in ((react, REACT_GAP_D), (blank, BLANK_GAP_D)):
        (await ctx.owner.post(f"/admin/accounts/{a}/active", json={"active": False})).raise_for_status()
        con = w.sql()
        with con:
            con.execute("UPDATE account_health SET deactivated_at = ? WHERE account_id = ?",
                        (ts(w.now - timedelta(days=gap_d)), a))
        con.close()
        (await ctx.owner.post(f"/admin/accounts/{a}/active", json={"active": True})).raise_for_status()
    react0, blank0, gap0 = scan_one(w, react), scan_one(w, blank), scan_one(w, gap_a)

    ur, br = Recorder(), Recorder()
    users_http, bg_http = ctx.owner.share(rec=ur, limits=50), ctx.owner.share(rec=br, limits=100)
    look_ids = itertools.count(20_000_000_000)
    lookups: list[dict] = []

    async def lookup(a: str, background: bool) -> None:
        ids = [next(look_ids) for _ in range(10)]
        hdr = {"X-Account-Id": a, **({"X-Priority": "background"} if background else {})}
        q = "&".join(f"ids={i}" for i in ids) + f"&view={'x' if background else 'm'}"
        t0 = time.perf_counter()
        up = None
        try:
            resp = await (bg_http if background else users_http).get(f"/api/of/v2/users/list?{q}", headers=hdr,
                                                                     timeout=LOOKUP_TIMEOUT_S)
            st = resp.status_code
            if st >= 500:
                try:
                    up = resp.json()["detail"]["upstream_status"]
                except (ValueError, KeyError, TypeError):
                    up = "other"
        except Exception:  # noqa: BLE001  recorded as 599 by the client
            st = 599
        lookups.append({"account": a, "background": background, "status": st, "upstream": up, "t": time.time(),
                        "ms": (time.perf_counter() - t0) * 1000})

    await asyncio.gather(*(lookup(a, False) for a in busy))
    chat_http = ctx.owner.share(limits=max(10, ctx.users))
    chatters = chatter.Chatters({a: chat_http for a in busy}, {a: 1.0 for a in busy},
                                w.rng("scenario:sweep-pacing:chatters"))
    chatters.start(max(1, ctx.users))

    async def fan_list(a: str) -> None:
        for _ in range(BURSTS):
            t0 = time.monotonic()

            async def person(d: float) -> None:
                await asyncio.sleep(d)
                await lookup(a, False)

            await asyncio.gather(*(lookup(a, True) for _ in range(BURST_N)), *(person(d) for d in USER_AT_S))
            await asyncio.sleep(max(0.0, BURST_EVERY_S - (time.monotonic() - t0)))

    earn_http = ctx.owner.share(limits=4)
    earnings: list[dict] = []

    async def earnings_reads() -> None:
        for _ in range(EARNINGS_N):
            t0 = time.time()
            try:
                st = (await earn_http.get(f"/admin/of-tracking-links/earnings?account_id={growth}")).status_code
            except Exception:  # noqa: BLE001  recorded as 599 by the client
                st = 599
            t1 = time.time()
            earnings.append({"t0": t0, "t1": t1, "status": st, "ms": round((t1 - t0) * 1000, 1)})
            await asyncio.sleep(max(0.0, EARNINGS_EVERY_S - (t1 - t0)))

    ctx.rec.stage = "walks"
    t_walks = time.time()
    gr = await ctx.owner.get(f"/admin/promotions?account_id={growth}")
    t_growth = time.time()
    growth_page = {"status": gr.status_code, **({k: gr.json().get(k) for k in ("of_available", "metrics_refreshing")}
                                                if gr.status_code == 200 else {})}
    earn = asyncio.ensure_future(earnings_reads())
    await asyncio.sleep(GROWTH_SETTLE_S)
    bursts = asyncio.gather(*(fan_list(a) for a in busy))
    for job, extra in (("link_prewarm", {}), ("subscribers", {"account_ids": aids}),
                       ("tx_cycles", {"cycles": 1})):
        (await ctx.owner.post("/__slop/sweep-pacing/run", json={"job": job, **extra})).raise_for_status()
    deadline = time.monotonic() + RUN_TIMEOUT_S
    new_rows: dict[str, list[str]] = {}
    passed, admin = {}, {}
    fresh = _tx_row(LEDGER_ID["fresh"], sw.txs[deep][0]["user"]["id"], 1_700, datetime.now(timezone.utc) - timedelta(hours=1))

    async def runs_until(done) -> dict:
        while True:
            got = (await ctx.owner.get("/__slop/sweep-pacing/runs")).json()
            if done(got["runs"]) or time.monotonic() > deadline:
                return got
            await asyncio.sleep(0.5)

    async def tx_pass() -> bool:
        return (await sweep_pacing_watermark.tx_pass(ctx.owner, sw, max(0.0, deadline - time.monotonic())))["ended"]

    async def supervisor_passes() -> None:
        got = await runs_until(lambda runs: any(x["job"] == "tx_cycles" and x["t1"] for x in runs))
        if time.monotonic() > deadline:
            return
        passed[1] = {deep: scan_one(w, deep), react: scan_one(w, react), blank: scan_one(w, blank), gap_a: scan_one(w, gap_a),
                     "disputed": _tx_status(w, react, sw.txs[react][REACT_DISPUTED]["id"])}
        if not passed[1][react]["done"]:
            admin["t0"] = time.time()
            admin["status"] = (await ctx.owner.post(f"/admin/ingest/transactions/{react}/run",
                                                    json={"mode": "backfill"})).status_code
            until = time.monotonic() + ADMIN_RUN_TIMEOUT_S
            while not scan_one(w, react)["done"] and time.monotonic() < until:
                await asyncio.sleep(0.5)
            admin["t1"] = time.time()
        con = w.sql()
        with con:
            con.execute("UPDATE transaction_scan_history SET last_full_at = ? WHERE fully_backfilled = 1",
                        (ts(datetime.utcnow() - timedelta(seconds=got["full_every_s"])),))
        con.close()
        if not await tx_pass():
            return
        passed[2] = {deep: scan_one(w, deep)}
        sw.add_tx(deep, fresh)
        sw.startdate_iso = ctx.fault == STARTDATE_ISO
        at = datetime.now(timezone.utc)
        for i, a in enumerate(aids):
            fan = sw.txs[a][0]["user"]["id"]
            for j, ago in enumerate(NEW_ROW_AGO):
                pid = LEDGER_ID["new"] + i * NEW_ROWS_STRIDE + j
                sw.add_tx(a, _tx_row(pid, fan, 1_200, at - ago, description=f"Tip from u{fan}"))
                new_rows.setdefault(a, []).append(str(pid))
        if not await tx_pass():
            return
        passed[3] = {deep: scan_one(w, deep), "fresh_held": str(fresh["id"]) in held(w, deep)[0]}
        await tx_pass()

    await supervisor_passes()
    await runs_until(lambda runs: all(x["t1"] for x in runs))
    walls = time.time() - t_walks
    await bursts
    await earn
    await chatters.stop()
    lp = next(p for p in sw.promos[listed] if p["id"] == listed_promo)
    with sw._lock:
        sw.claims[(listed, listed_promo)] = [*sw.claims[(listed, listed_promo)], *(
            {"id": listed_promo + 850_000 + j, "name": f"Listed late {j}", "username": f"ll{j}",
             "subscribedOnData": {"subscribeAt": _iso(datetime.now(timezone.utc))}} for j in range(LISTED_CLAIMS))]
        lp["claimsCount"] = 2 * LISTED_CLAIMS
    await asyncio.sleep(knobs["USER_WINDOW_S"] + IDLE_SLACK_S)
    (await ctx.owner.post("/__slop/sweep-pacing/run", json={"job": "link_prewarm"})).raise_for_status()
    got = await runs_until(lambda runs: all(x["t1"] for x in runs))
    timed_out = time.monotonic() > deadline
    ctx.rec.stage = None
    await sse.stop()
    for h in (users_http, bg_http, chat_http, earn_http, sse_http):
        await h.aclose()
    runs, plog = got["runs"], got["log"]
    log = [e for e in sw.snapshot() if e["t"] >= t_walks - 5]

    def person_read(e) -> bool:
        if e["account"] != growth:
            return False
        if e["route"] == "promotions":
            return t_walks <= e["t"] <= t_growth
        return e["route"] == "campaigns" and any(x["t0"] <= e["t"] <= x["t1"] for x in earnings)

    def walk_get(e) -> bool:
        return e["route"] in WALK_ROUTES and not person_read(e)

    def bg(e) -> bool:
        return walk_get(e) or (e["route"] == "users_list" and e["view"] == "x")

    per: dict[str, list[dict]] = defaultdict(list)
    for e in log:
        if walk_get(e):
            per[e["account"]].append(e)
    floor = gap - SPACE_SLACK_S
    space = {}
    for a in (*aids, *ledger_only):
        ts_ = sorted(e["t"] for e in per[a])
        gaps = [b - x for x, b in zip(ts_, ts_[1:])]
        space[a] = {"gets": len(ts_), "min_gap_s": round(min(gaps), 3) if gaps else None,
                    "under": sum(1 for g in gaps if g < floor)}
    ctx.check(PAGES_SPACED, all(v["gets"] > 1 and v["under"] == 0 for v in space.values()),
              page_gap_s=gap, floor_s=round(floor, 3), relay_knobs=knobs, per_creator=space)

    pass_starts = sorted(c["t0"] for x in runs if x["job"] == "tx_cycles" for c in ((x.get("result") or {}).get("cycles") or []))
    same: dict[tuple, list[dict]] = defaultdict(list)
    for e in log:
        if bg(e):
            same[(e["account"], e["route"], e["query"])].append(e)
    closes: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for y in plog:
        if m := _CLOSED.search(y["msg"]):
            closes[m.group(1)].append((y["t"], float(m.group(2))))
    gated_of: dict[str, list[float]] = defaultdict(list)
    for e in log:
        if e["route"] != "list_add" and not person_read(e):
            gated_of[e["account"]].append(e["t"])
    bad_retry, n429, terminal_429s = [], 0, 0
    for e in log:
        if e["status"] != 429 or not bg(e):
            continue
        n429 += 1
        a = e["account"]
        c = min((x for x in closes[a] if abs(x[0] - e["t"]) <= CLOSE_SLACK_S), key=lambda x: abs(x[0] - e["t"]),
                default=None)
        early = [] if c is None else [round(t - c[0], 2) for t in gated_of[a]
                                      if c[0] + IN_FLIGHT_S < t < c[0] + c[1] - COOL_ROUND_S - RETRY_SLACK_S]
        ok = c is not None and not early
        nxt = []
        probe = min((t for t in gated_of[a] if c and t > c[0] + IN_FLIGHT_S), default=None)
        if e["route"] == "users_list":
            ok = ok and probe is not None and probe <= c[0] + c[1] + RETRY_WINDOW_S
        else:
            page = same[(a, e["route"], e["query"])]
            before = [x for x in page if x["t"] < e["t"]]
            cut = min((t for t in pass_starts if t > e["t"]), default=float("inf")) if e["route"] == "transactions" else float("inf")
            nxt = [x for x in page if e["t"] < x["t"] <= min(e["t"] + (c[1] if c else 0.0) + RETRY_WINDOW_S, cut)]
            if before and before[-1]["status"] == 429:
                terminal_429s += 1
                ok = ok and not nxt
            else:
                ok = ok and len(nxt) == 1
        if not ok:
            bad_retry.append({"account": a, "route": e["route"], "offset": e["offset"],
                              "cooldown_s": c[1] if c else None, "gate_closed": c is not None,
                              "sent_in_cooldown_s": early[:3],
                              "probe_s": None if probe is None or c is None else round(probe - c[0], 2),
                              "after": [(x["status"], round(x["t"] - e["t"], 2)) for x in nxt][:3]})
    unfired = [f"{a} {r_}" for (a, r_), v in sw.inject.items() if not v.get("done")]
    ctx.check(RETRY_ONCE, n429 > 0 and not bad_retry and not unfired, of_429s=n429, retry_429s=terminal_429s,
              wrong=len(bad_retry), e_g=bad_retry[:5], injected=len(sw.inject), unfired=unfired)

    user_of = [e for e in log if e["route"] == "users_list" and e["view"] == "m"]
    user_relay = [x for x in lookups if not x["background"]]
    page_of = [e for e in log if person_read(e) and e["route"] == "promotions"]
    of_bad = Counter((e["route"], e["status"]) for e in user_of + page_of if e["status"] != 200)
    relay_bad = sum(1 for x in user_relay if x["status"] != 200)
    why = [{"account": e["account"], "route": e["route"], "t": round(e["t"] - t_walks, 2), "tokens": e.get("tokens")}
           for e in user_of + page_of if e["status"] != 200]
    ctx.check(NO_429_USER, bool(user_of) and len(user_of) == len(user_relay) and bool(page_of) and not of_bad
              and relay_bad == 0 and growth_page.get("status") == 200,
              of_saw=len(user_of), asked=len(user_relay), page_reads=len(page_of),
              of_not_200={f"{r} {st}": n for (r, st), n in of_bad.items()}, relay_not_200=relay_bad, e_g=why[:4])

    passes = [x for x in runs if x["job"] == "link_prewarm"]
    def in_pass(t, x) -> bool:
        return x["t0"] <= t <= (x["t1"] or float("inf"))

    def skips(x) -> Counter:
        return Counter(m.group(1) for y in plog if in_pass(y["t"], x) and (m := _SKIP.search(y["msg"])))

    def prewarm_gets(x, a) -> int:
        return sum(1 for e in per[a] if e["route"] in PREWARM_ROUTES and in_pass(e["t"], x))
    sk = {}
    if len(passes) == 2:
        p1, p2 = passes
        s1, s2 = skips(p1), skips(p2)
        sk = {
            "pass1_busy_not_skipped_once": [a for a in busy if s1.get(a) != 1],
            "pass1_idle_skipped": sorted(a for a in s1 if a in idle),
            "pass1_busy_walked": {a: n for a in busy if (n := prewarm_gets(p1, a))},
            "pass1_idle_not_walked": [a for a in idle if not prewarm_gets(p1, a)],
            "pass2_skipped": sorted(s2),
            "pass2_busy_not_walked": [a for a in busy if not prewarm_gets(p2, a)],
        }
    ctx.check(SKIPS, len(passes) == 2 and bool(busy) and not any(sk.values()), passes=len(passes), **sk,
              pass_s=[round(x["t1"] - x["t0"], 1) if x["t1"] else None for x in passes])

    no_list = (display, *ledger_only, *px, cap)

    def growth_read(e) -> bool:
        return e["route"] in PREWARM_ROUTES or (e["route"] == "subscribers" and "filter" in (e["query"] or ""))
    scope: dict = {"passes": len(passes)}
    if len(passes) == 2:
        reads = {f"pass{i + 1}": dict(Counter(f"{'DISPLAY' if e['account'] == display else e['account']} {e['route']}"
                                              for e in log if e["account"] in no_list and growth_read(e)
                                              and in_pass(e["t"], x)))
                 for i, x in enumerate(passes)}
        no_skip = [i + 1 for i, x in enumerate(passes)
                   if not any(in_pass(y["t"], x) and (m := _NO_LIST.search(y["msg"])) and m.group(1) == display
                              for y in plog)]
        adds = [[e["count"] for e in log if e["route"] == "list_add" and e["account"] == listed
                 and e["link"] == listed_promo and in_pass(e["t"], x)] for x in passes]
        con = w.sql()
        lm_row = con.execute("SELECT list_id, list_added_count FROM link_meta WHERE account_id = ? AND kind = 'promo'"
                             " AND of_id = ?", (listed, listed_promo)).fetchone()
        con.close()
        scope |= {"no_list_reads": reads, "display_skip_missing_in_pass": no_skip,
                  "listed_adds_per_pass": adds, "listed_meta": list(lm_row) if lm_row else None,
                  "display_list_adds": sum(1 for e in log if e["route"] == "list_add" and e["account"] == display)}
        ok = (not any(reads.values()) and not no_skip and adds == [[LISTED_CLAIMS], [2 * LISTED_CLAIMS]]
              and scope["listed_meta"] == [PROMO_LIST_ID, 2 * LISTED_CLAIMS] and not scope["display_list_adds"])
    else:
        ok = False
    ctx.check(PREWARM_SCOPE, ok, display=display, listed=listed, listed_promo=listed_promo,
              no_list_creators=len(no_list), **scope)

    claimed = [p["id"] for p in sw.promos[growth] if p["claimsCount"]]
    claim_gets = Counter()
    for e in per[growth]:
        m = re.search(r"filter%5BpromoId%5D=(\d+)|filter\[promoId\]=(\d+)", e["query"])
        if e["route"] == "subscribers" and m:
            claim_gets[int(m.group(1) or m.group(2))] += 1
    con = w.sql()
    rows = dict(con.execute("SELECT of_id, COUNT(*) FROM link_claimers WHERE account_id = ? AND kind = 'promo'"
                            " GROUP BY of_id", (growth,)).fetchall())
    con.close()
    pages_each = -(-GROWTH_CLAIMS // CLAIMER_PAGE)
    gw = {p: {"of_gets": claim_gets.get(p, 0), "rows": rows.get(p, 0)} for p in claimed}
    ctx.check(GROWTH, growth_page.get("status") == 200 and growth_page.get("metrics_refreshing") is True
              and all(v["of_gets"] >= pages_each and v["rows"] == GROWTH_CLAIMS for v in gw.values()),
              page=growth_page, pages_each=pages_each, per_promo=gw)

    cts = sorted(e["t"] for e in per[growth] if e["route"] == "subscribers" and "filter" in e["query"])
    walk_span = (cts[0], cts[-1]) if cts else None
    during = [x for x in earnings if walk_span and x["t0"] < walk_span[1] and x["t1"] > walk_span[0]]
    slow_e = [x for x in earnings if x["status"] != 200 or x["ms"] > EARNINGS_MAX_MS]
    ctx.check(GROWTH_ROUTE, len(earnings) == EARNINGS_N and not slow_e and bool(during),
              reads=len(earnings), during_walk=len(during), claimer_pages=len(cts),
              walk_s=round(walk_span[1] - walk_span[0], 1) if walk_span else None, budget_ms=EARNINGS_MAX_MS,
              max_ms=max((x["ms"] for x in earnings), default=None),
              max_ms_during_walk=max((x["ms"] for x in during), default=None),
              p50_ms=pct([x["ms"] for x in earnings], 0.5) if earnings else None,
              not_ok=[(x["status"], x["ms"], round(x["t0"] - t_walks, 1)) for x in slow_e][:5])

    tpage = [e for e in log if e["account"] == terminal and e["route"] == "subscribers" and e["offset"] == 100
             and "filter" not in e["query"]]
    trun = [x for x in runs if x["job"] == "subscribers" and x["account"] == terminal]
    mirror1 = _snapshot(w, terminal)
    ctx.check(TERMINAL, [e["status"] for e in tpage] == [429, 429] and len(trun) == 1
              and bool(trun[0]["error"]) and "429" in (trun[0]["error"] or "") and mirror1 == mirror0,
              sends=[(e["status"], round(e["t"] - tpage[0]["t"], 2)) for e in tpage], run=trun[:1],
              mirror_before=mirror0, mirror_after=mirror1, seeded_seen_at=mirror_seen)

    con = w.sql()
    meta = dict(con.execute("SELECT account_id, COUNT(*) FROM link_meta WHERE kind='promo' GROUP BY account_id"))
    snap = dict(con.execute("SELECT account_id, COUNT(*) FROM subscriber_snapshot GROUP BY account_id"))
    added = [pid for ids in new_rows.values() for pid in ids]
    tx1 = dict(con.execute("SELECT account_id, COUNT(*) FROM transactions WHERE provider_transaction_id NOT IN "
                           f"({','.join('?' * len(added)) or 'NULL'}) GROUP BY account_id", added))
    landed = {str(r[0]) for r in con.execute(
        f"SELECT provider_transaction_id FROM transactions WHERE provider_transaction_id IN "
        f"({','.join('?' * len(added)) or 'NULL'})", added)}
    con.close()
    errs = [{k: x[k] for k in ("job", "account", "error")} for x in runs
            if (x["error"] and not (x["job"] == "subscribers" and x["account"] == terminal))
            or (x["job"] == "subscribers" and x["account"] != terminal
                and (x["result"] or {}).get("roster") != "crawled")]
    cnt_bad = {}
    for a in aids:
        got_ = {"promos": meta.get(a, 0), "subscribers": snap.get(a, 0), "transactions": tx1.get(a, 0) - tx0.get(a, 0)}
        want = {"promos": n_promo[a], "subscribers": mirror0[0] if a == terminal else n_sub,
                "transactions": n_tx}
        if got_ != want:
            cnt_bad[a] = {"got": got_, "want": want}
    ctx.check(COUNTS, not errs and not cnt_bad and not timed_out and len(runs) == 3 + TX_CYCLES - 1 + len(aids),
              runs=len(runs), failed=errs[:6], n_failed=len(errs), wrong=cnt_bad, timed_out=timed_out)

    hit = {e["account"] for e in log if e["status"] == 429}
    free = [x for x in lookups if x["account"] not in hit]
    gated = [x for x in lookups if x["account"] in hit]
    look5 = sum(1 for x in free if x["status"] >= 500)
    other5 = {k: v["5xx"] for rec in (ctx.rec,) for k, v in rec.summary().items() if v["5xx"]}
    ctx.check(NO_5XX, not other5 and not look5, other_5xx=other5, lookup_5xx=look5,
              lookups_on_429d_creators=len(gated), chatter_actions=chatters.actions)
    ctx.check(GATED, any(x["status"] == 200 for x in gated)
              and all(x["status"] == 200 or (x["status"] == 503 and x["upstream"] == "timeout") for x in gated),
              creators=sorted({x["account"] for x in gated}), lookups=len(gated), read_budget_s=READ_BUDGET_S,
              statuses=dict(Counter(f"{x['status']} {x['upstream']}" if x["upstream"] else str(x["status"])
                                    for x in gated)),
              max_ms=round(max((x["ms"] for x in gated), default=0)))

    lat = [x["ms"] for x in user_relay if x["status"] == 200]
    p95 = pct(lat)
    ctx.check(USER_P95, p95 is not None and p95 <= USER_READ_P95_MS, budget=True,
              p95_ms=p95, n=len(lat), budget_ms=USER_READ_P95_MS)
    bgl = [x["ms"] for x in free if x["background"]]
    bg95 = pct(bgl)
    ctx.check(BG_P95, bg95 is not None and bg95 <= BACKGROUND_LOOKUP_P95_MS, budget=True,
              p95_ms=bg95, n=len(bgl), budget_ms=BACKGROUND_LOOKUP_P95_MS, skipped_429d=sorted(hit & set(busy)),
              not_200=dict(Counter(x["status"] for x in free if x["background"] and x["status"] != 200)))
    ctx.metric("p95_vs_last_green", {"user lookup": p95, "background lookup": bg95})
    ctx.metric("p95_vs_last_green_n", {"user lookup": len(lat), "background lookup": len(bgl)})

    cycles = [c for x in runs if x["job"] == "tx_cycles" for c in ((x.get("result") or {}).get("cycles") or [])]
    sup, pass_pages, pass_modes = [], [], []
    for i, c in enumerate(cycles):
        pages = Counter(e["account"] for e in log if e["route"] == "transactions" and c["t0"] <= e["t"] <= c["t1"])
        modes = {m.group(1): m.group(2) for y in plog
                 if c["t0"] <= y["t"] <= c["t1"] and (m := _TX_START.search(y["msg"]))}
        pass_pages.append(pages)
        pass_modes.append(modes)
        sup.append({"pass": i + 1, "wall_s": round(c["t1"] - c["t0"], 1), "creators": len(pages),
                    "modes": dict(Counter(modes.values())),
                    "pages_per_creator": sorted(pages.values()), "pages": sum(pages.values())})
    ctx.metric("tx_supervisor", sup)
    full_ok = sorted({m.group(1) for c in cycles[:-1] for y in plog
                      if c["t0"] <= y["t"] <= c["t1"] and (m := _TX_FULL_OK.search(y["msg"]))} & set(aids))
    tick, full_s = got.get("tick_interval_s"), got.get("full_every_s")
    walk = {a: {md: max((p.get(a, 0) for p, ms in zip(pass_pages, pass_modes) if ms.get(a) == md), default=0)
                for md in ("recent", "refresh")} for a in full_ok}
    per_h = ({a: round(v["recent"] * 3600 / tick + v["refresh"] * 3600 / full_s, 1) for a, v in walk.items()}
             if tick and full_s else {})
    since = (w.now.replace(tzinfo=None) - timedelta(hours=TX_RECENT_H, days=1)).date().isoformat()
    budget_h = {}
    for a in full_ok:
        recent_rows = sum(1 for r in sw.txs[a] if r["createdAt"][:10] >= since)
        budget_h[a] = round((_pages(recent_rows) * 3600 / TX_TICK_S
                             + _pages(min(n_tx, TX_CAP)) * 3600 / TX_FULL_S) * TX_HEADROOM, 1)
    cb_on_recent = sum(1 for c, ms in zip(cycles, pass_modes) for e in log if e["route"] == "chargebacks"
                       and c["t0"] <= e["t"] <= c["t1"] and ms.get(e["account"]) == "recent")
    cb_on_full = Counter(e["account"] for c, ms in zip(cycles, pass_modes) for e in log if e["route"] == "chargebacks"
                         and c["t0"] <= e["t"] <= c["t1"] and ms.get(e["account"]) == "refresh" and e["account"] in full_ok)
    ctx.check(TX_BUDGET, len(cycles) == TX_CYCLES and bool(full_ok) and len(per_h) == len(full_ok)
              and all(v["recent"] and v["refresh"] for v in walk.values())
              and all(per_h[a] <= budget_h[a] for a in full_ok) and cb_on_recent == 0,
              creators=len(aids), full_ok=len(full_ok), tick_interval_s=tick, full_every_s=full_s, pages_per_walk=walk, calls_per_hour=per_h,
              budget_per_hour=budget_h, disputes_calls_on_recent_passes=cb_on_recent, disputes_calls_on_full_passes=dict(cb_on_full))
    ignored = [y["msg"] for y in plog if _TX_IGNORED in y["msg"]]
    recent_walks = sorted({a for ms in pass_modes for a, md in ms.items() if md == "recent"})
    ctx.check(TX_WINDOW, bool(full_ok) and set(full_ok) <= set(recent_walks) and not ignored,
              recent_walks=len(recent_walks), full_ok=len(full_ok), creators=len(aids), warnings=len(ignored), e_g=ignored[:3])
    empty = [y["msg"] for y in plog if _TX_EMPTY in y["msg"]]
    last_modes = pass_modes[-1] if pass_modes else {}
    missed = [a for a in full_ok if new_rows.get(a, [""])[0] not in landed or last_modes.get(a) != "recent"]
    ctx.check(TX_NEW_ROW, bool(full_ok) and not missed and not empty,
              full_ok=len(full_ok), missed=missed, empty_walk_warnings=len(empty), e_g=empty[:3],
              rows_3d_old_landed=sum(1 for a in full_ok if new_rows[a][1] in landed))
    sweep_pacing_backfill.check(
        ctx, w, sw, deep=deep, react=react, blank=blank, gap_a=gap_a, crowd=crowd, passed=passed, react0=react0,
        blank0=blank0, gap0=gap0, admin=admin, pass_modes=pass_modes, plog=plog, log=log, cycles=cycles, same=same,
        t_walks=t_walks, since=since, sse=sse)

    slow = sorted((x for x in user_relay if p95 is not None and x["ms"] >= p95), key=lambda x: x["t"])
    ctx.metric("user_lookups_at_or_over_p95", [{"s_into_walks": round(x["t"] - t_walks, 1), "ms": round(x["ms"]),
                                               "account": x["account"]} for x in slow])
    ctx.metric("walks", {"wall_s": round(walls, 1), "of_gets": len(log), "of_429": n429,
                         "background_lookup_p95_ms": bg95,
                         "runs": [{k: x[k] for k in ("job", "account", "error")} |
                                  {"s": round(x["t1"] - x["t0"], 1) if x["t1"] else None} for x in runs]})
    ctx.note(f"{len(aids)} Creators ({len(busy)} busy), walls {walls:.0f} s, {len(log)} list GETs at OF, "
             f"{n429} 429s, user lookup p95 {p95} ms over {len(lat)}, background lookup p95 {bg95} ms over "
             f"{len(bgl)}, {sum(chatters.actions.values())} chatter actions",
             *(f"ledger supervisor pass {s['pass']} {s['modes']}: {s['wall_s']} s, {s['pages']} pages over "
               f"{s['creators']} Creators ({s['pages_per_creator']})" for s in sup),
             f"ledger calls/h per Creator at {tick}/{full_s} s (inferred): {per_h} vs budget {budget_h}")

    await sweep_pacing_promo_cap.run(ctx, w, sw, cap)
    await sweep_pacing_watermark.run(ctx, w, sw, shared=set(crowd) | set(px) | {cap, display})
    await sweep_pacing_proxy.run(ctx, w, sw, px, px_rows, gap=gap, slack=SPACE_SLACK_S)
