from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

PROFILE = "flat_agency"
UI = False
OF_WIRE = True
PUMP_UP_S = 30.0
LAND_S = 6.0
MSG_BASE = 9_710_000_000_000
CHATS = "GET /api2/v2/chats"

C_FIRST = "first socket open: a fan DM OF holds but never pushed lands as its messages row within 6 s of the open"
C_FIRST_BUMP = "first socket open: that DM sends exactly one chat_bumped per Creator; an older unsaved one none"
C_RECON = "reconnect: a DM sent while the socket was down lands within 6 s of the new open"
C_RECON_BUMP = "reconnect: exactly one chat_bumped per Creator for it"
C_LATE_WS = "the same DM arriving late as a WS frame sends no second chat_bumped"
C_ONE_READ = "each socket open costs one OF chat-list read per Creator"


def _iso(at: datetime) -> str:
    return at.isoformat(timespec="milliseconds")


async def run(ctx) -> None:
    w, fake, owner = ctx.world, ctx.of_wire, ctx.owner
    w.data["flat_creators"] = int(ctx.param("creators", 3))
    await ctx.build(PROFILE)
    ids = [c["id"] for c in w.data["creators"]]
    fans = {aid: w.data["fans"][aid][:3] for aid in ids}
    seq = iter(range(MSG_BASE, MSG_BASE + 10**6))
    now = datetime.now(timezone.utc)

    async def until(pred, timeout_s: float) -> bool:
        t_end = time.time() + timeout_s
        while not pred():
            if time.time() > t_end:
                return False
            await asyncio.sleep(0.1)
        return True

    def gap_dm(aid: str, fan: dict, at: datetime, text: str) -> int:
        mid = next(seq)
        msg = {"id": mid, "text": text, "fromUser": {"id": fan["id"]}, "isFree": True, "price": 0,
               "createdAt": _iso(at)}
        with fake.lock:
            fake.head_chat(aid, fan["id"], msg)
            fake.chats[aid][0]["unreadMessagesCount"] = 1
        return mid

    def landed(mids) -> set[int]:
        con = w.sql()
        try:
            return {r[0] for r in con.execute(
                f"SELECT message_id FROM messages WHERE direction='in' AND message_id IN ({','.join('?' * len(mids))})",
                list(mids)).fetchall()}
        finally:
            con.close()

    def first_connect(after: float) -> dict[str, float]:
        out: dict[str, float] = {}
        with fake.lock:
            for c in fake.ws_connects:
                if c["t"] > after:
                    out.setdefault(c["account"], c["t"])
        return out

    def list_reads(after: float, before: float) -> dict[str, int]:
        with fake.lock:
            calls = [c for c in fake.calls if c["route"] == CHATS and after < c["t"] <= before]
        return {aid: sum(1 for c in calls if c["account"] == aid) for aid in ids}

    def bumps_since(offset: int) -> dict[str, int]:
        text = (ctx.out / "relay.log").read_bytes()[offset:].decode(errors="replace")
        return {aid: text.count(f"chat_bumped account={aid} ") for aid in ids}

    async def watch(mids: dict[str, int], after: float) -> dict[str, float | None]:
        got: dict[int, float] = {}
        t_end = time.time() + PUMP_UP_S
        while time.time() < t_end and set(mids.values()) - got.keys():
            for m in landed(set(mids.values()) - got.keys()):
                got[m] = time.time()
            await asyncio.sleep(0.1)
        opens = first_connect(after)
        return {aid: (round(got[m] - opens[aid], 2) if m in got and aid in opens else None) for aid, m in mids.items()}

    con = w.sql()
    with con:
        stamp = (now - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        con.executemany(
            "INSERT INTO messages(account_id, fan_id, message_id, direction, sender_name, body, media_ids, media_count, "
            "price_cents, is_paid, is_tip, is_unsent, is_promise, created_at, ingested_at) "
            "VALUES (?,?,?,'in','',?,'[]',0,0,NULL,0,0,0,?,?)",
            [(aid, fans[aid][0]["id"], next(seq), "earlier", stamp, stamp) for aid in ids])
    con.close()

    ctx.rec.stage = "first-open"
    old = {aid: gap_dm(aid, fans[aid][2], now - timedelta(hours=3), "old, never saved") for aid in ids}
    gap = {aid: gap_dm(aid, fans[aid][1], now - timedelta(minutes=2), "sent while the relay was down")
           for aid in ids}
    log_at = (ctx.out / "relay.log").stat().st_size
    t_up = time.time()
    await owner.post("/__slop/pump-supervise")
    await until(lambda: set(first_connect(t_up)) >= set(ids), PUMP_UP_S)
    lag = await watch(gap, t_up)
    await asyncio.sleep(1.0)
    reads1 = list_reads(t_up, time.time())
    bumps1 = bumps_since(log_at)
    ctx.check(C_FIRST, all(v is not None and v <= LAND_S for v in lag.values()) and landed(set(old.values())) ==
              set(old.values()), lag_s=lag, old_saved=len(landed(set(old.values()))))
    ctx.check(C_FIRST_BUMP, all(n == 1 for n in bumps1.values()), bumps=bumps1)

    ctx.rec.stage = "reconnect"
    gap2 = {aid: gap_dm(aid, fans[aid][2], datetime.now(timezone.utc), "sent during the drop") for aid in ids}
    log_at = (ctx.out / "relay.log").stat().st_size
    t_drop = time.time()
    dropped = await asyncio.to_thread(fake.drop_ws, ids)
    await until(lambda: set(first_connect(t_drop)) >= set(ids), PUMP_UP_S)
    lag2 = await watch(gap2, t_drop)
    await asyncio.sleep(1.0)
    reads2 = list_reads(t_drop, time.time())
    bumps2 = bumps_since(log_at)
    ctx.check(C_RECON, all(v is not None and v <= LAND_S for v in lag2.values()), dropped=dropped, lag_s=lag2)
    ctx.check(C_RECON_BUMP, all(n == 1 for n in bumps2.values()), bumps=bumps2)

    ctx.rec.stage = "late-ws"
    log_at = (ctx.out / "relay.log").stat().st_size
    for aid in ids:
        f = fans[aid][2]
        await asyncio.to_thread(fake.push_ws, aid, {"api2_chat_message": {
            "id": gap2[aid], "text": "sent during the drop", "fromUser": {"id": f["id"]}, "isFree": True,
            "price": 0, "mediaCount": 0, "media": [], "createdAt": _iso(datetime.now(timezone.utc))}})
    await asyncio.sleep(3.0)
    bumps3 = bumps_since(log_at)
    ctx.check(C_LATE_WS, all(n == 0 for n in bumps3.values()), bumps=bumps3)
    ctx.check(C_ONE_READ, all(n == 1 for n in reads1.values()) and all(n == 1 for n in reads2.values()),
              first=reads1, reconnect=reads2)
    ctx.rec.stage = None
    ctx.metric("ws_open_catchup", {"creators": len(ids), "first_lag_s": lag, "reconnect_lag_s": lag2,
                                   "list_reads_first": reads1, "list_reads_reconnect": reads2,
                                   "bumps_first": bumps1, "bumps_reconnect": bumps2, "bumps_late_ws": bumps3})
