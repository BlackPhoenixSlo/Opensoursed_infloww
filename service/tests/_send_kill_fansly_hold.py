from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from unittest.mock import patch

import _harness
from _send_kill_cell import SYNC_URL, Check, Resp, cells, restart

FID = "fansly-43001"
OID = "900000000000430001"
CREATOR = "700000000000430001"
OWNER = "fhold_owner"
KIND = "fansly_hold_probe"
_fans = iter(range(76001, 77000))
_ids = iter(range(8_430_000_000_001, 8_440_000_000_000))


class FanslyHttp:
    def __init__(self):
        self.calls: list[tuple] = []
        self.accepts: list[dict] = []

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append((method, url.split("/api/v1")[-1], json))
        msg = {"id": str(next(_ids)), "groupId": (json or {}).get("groupId"), "senderId": CREATOR,
               "content": (json or {}).get("content", ""), "createdAt": int(time.time())}
        self.accepts.append(msg)
        return Resp(200, {"success": True, "response": msg}, url)


def _client(http: FanslyHttp, fan: int):
    from fansly_backend import FanslySession, FanslyShimClient
    c = FanslyShimClient(FanslySession({"accountId": CREATOR, "token": "fixture", "check_key": "fixture",
                                        "device_id": "fixture", "user_agent": "fixture"}))
    c.http = http
    c._known_group_ids.add(str(fan))
    return c


_wire: dict = {}


def _fresh() -> tuple[FanslyHttp, int]:
    _wire.update(http=FanslyHttp(), fan=next(_fans))
    return _wire["http"], _wire["fan"]


def _probe():
    async def run(account_id, payload, run_id=None):
        import send_ops
        http, fan = _wire["http"], _wire["fan"]
        c = _client(http, fan)
        text = f"fansly probe {payload.get('n', 0)}"
        op = send_ops.op_id("fansly", account_id, "composer", str(fan), f"probe-{run_id}")
        await asyncio.to_thread(send_ops.dispatch, "fansly", account_id, op, "composer", str(fan),
                                send_ops.digest(text), lambda: c.send_message(fan, text))
        return {"sent": 1}
    return run


def _db(sql: str, args: tuple = ()):
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c, c:
        return c.execute(sql, args).fetchall()


def _open_holds(fid: str) -> list[tuple]:
    return _db("SELECT platform, account, why, op FROM cell_holds WHERE account IN (?, ?) AND released_at IS NULL"
               " ORDER BY id", (fid, OID))


async def _seed(fid: str) -> None:
    from db.engine import get_session
    from db.models import Account, User, UserAccount
    async with get_session() as s:
        for aid in (fid, OID):
            if await s.get(Account, aid) is None:
                s.add(Account(id=aid, nickname=aid))
        s.add(User(id="u_fhold", username=OWNER, password=OWNER, is_admin=True))
        await s.flush()
        s.add_all(UserAccount(user_id="u_fhold", account_id=aid) for aid in (fid, OID))


async def _boot() -> list:
    import cell_hold
    import cell_mode
    import restore_reconcile
    restart()
    cell_mode.install_meta(SYNC_URL)
    restore_reconcile.install(SYNC_URL)
    queued: list = []

    async def listed(owned):
        queued.append(owned)
    with patch.object(restore_reconcile, "boot_queue_check", listed):
        held = await cell_hold.boot(SYNC_URL)
        if cell_hold._queue_check is not None:
            await cell_hold._queue_check
            cell_hold._queue_check = None
    return held


@contextlib.contextmanager
def _executor(fid: str):
    import accounts
    import automation_executor as ax
    real, platform = ax.get_automation, accounts.get_platform
    with patch.object(ax, "_CELLS", True), \
            patch.object(ax, "get_automation", lambda k: _probe() if k == KIND else real(k)), \
            patch.object(accounts, "get_platform", lambda aid: "fansly" if aid == fid else platform(aid)):
        yield ax


def _lossy_copy(since: datetime) -> None:
    ts = since.strftime("%Y-%m-%d %H:%M:%S")
    _db("UPDATE cell_meta SET reconcile_since=?, restored_at=?, peek_until=NULL, data_gen=data_gen+1",
        (ts, datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")))


async def held_until_release(fid: str = FID, lossy: Callable[[datetime], None] = _lossy_copy) -> list[Check]:
    import actor_token
    import cell_hold
    import cell_mode
    import httpx
    import restore_reconcile
    import send_ops
    import server
    from db.engine import get_session
    from db.models import ScheduledJob

    out: list[Check] = []
    await _seed(fid)
    saved_path = restore_reconcile._path
    try:
        with cells(accounts=f"fansly:{fid},onlyfans:{OID}"), _executor(fid) as ax, \
                patch.object(server, "actor_token", actor_token, create=True):
            await _boot()
            gen = cell_mode.data_gen()
            out.append(("fansly: same Data generation on boot → no hold on either Creator", _open_holds(fid) == [],
                        {"holds": _open_holds(fid)}))

            now = datetime.utcnow()
            async with get_session() as session:
                session.add(ScheduledJob(account_id=fid, kind=KIND, payload_json="{}", run_at=now - timedelta(minutes=1)))
            before_hold = [(p[0], p[1]) for p in await ax._due_job_pairs()]
            out.append(("due Fansly job is eligible before restore", (fid, KIND) in before_hold, {"pairs": before_hold}))

            lossy(datetime.utcnow() - timedelta(hours=1))
            restored = await _boot()
            op = f"data_gen {gen}->{gen + 1}"
            w = restore_reconcile.window()
            out.append(("restored copy with peek armed: Fansly Creator held 'restore', OnlyFans Creator narrowed to "
                        "the peek (no hold row)",
                        restored == [("fansly", fid)] and _open_holds(fid) == [("fansly", fid, "restore", op)]
                        and restore_reconcile.peeking(w) and cell_hold.held(OID) is None,
                        {"restored": restored, "holds": _open_holds(fid), "window": w}))

            http, fan = _fresh()
            tick = await ax.run_once(fid, KIND, payload={"n": 1})
            pairs = await ax._due_job_pairs()
            out.append(("held Fansly Creator: automated tick refused cell_held via the real FanslyShimClient, 0 HTTP "
                        "calls, no claim",
                        (tick.get("status"), tick.get("reason"), tick.get("why")) == ("skipped", "cell_held", "restore")
                        and not http.calls and not [p for p in pairs if str(p[0]) == fid]
                        and not _db("SELECT 1 FROM send_ops WHERE account=?", (fid,)),
                        {"tick": tick, "calls": http.calls, "pairs": pairs}))

            restore_reconcile.before_send("fansly", fid, "composer", str(fan))
            out.append(("Phase 3 peek never consults or lifts a Fansly hold",
                        restore_reconcile.peeking(restore_reconcile.window())
                        and cell_hold.held(fid) is not None and _open_holds(fid) == [("fansly", fid, "restore", op)],
                        {"holds": _open_holds(fid)}))

            _db("UPDATE cell_meta SET peek_until=?",
                ((datetime.utcnow() - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M:%S"),))
            again = await _boot()
            http, _ = _fresh()
            tick = await ax.run_once(fid, KIND, payload={"n": 2})
            out.append(("peek window over + one more restart: Fansly hold still there, no duplicate row, tick still refused, 0 calls",
                        again == [] and _open_holds(fid) == [("fansly", fid, "restore", op)]
                        and tick.get("reason") == "cell_held" and not http.calls,
                        {"again": again, "holds": _open_holds(fid), "tick": tick, "calls": http.calls}))

            if not any(getattr(r, "path", None) == "/admin/cell-holds/release" for r in server.app.routes):
                server.app.include_router(cell_hold.router)
            before = _db("SELECT COUNT(*) FROM actions WHERE action='POST /admin/cell-holds/release'")[0][0]
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app), base_url="http://t") as c:
                anonymous = await c.post("/admin/cell-holds/release", params={"account_id": fid})
                login = await c.post("/auth/login", json={"username": OWNER, "password": OWNER})
                r = await c.post("/admin/cell-holds/release", params={"account_id": fid})
            audit = _db("SELECT account_id FROM actions WHERE action='POST /admin/cell-holds/release'")[before:]
            released = _db("SELECT released_by FROM cell_holds WHERE platform='fansly' AND account=?"
                           " AND released_at IS NOT NULL", (fid,))
            out.append(("person releases the Fansly Creator via the route: audited (actions row + released_by)",
                        anonymous.status_code in (401, 403) and login.status_code == r.status_code == 200
                        and r.json() == {"released": 1, "held": None} and audit[-1:] == [(fid,)]
                        and released == [(f"user:u_fhold:{OWNER}",)] and _open_holds(fid) == [],
                        {"status": r.status_code, "body": r.text, "audit": audit, "released": released}))

            after_release = [(p[0], p[1]) for p in await ax._due_job_pairs()]
            out.append(("due Fansly job is eligible after release", (fid, KIND) in after_release, {"pairs": after_release}))

            http, fan = _fresh()
            sent = await ax.run_once(fid, KIND, payload={"n": 3})
            op_id = send_ops.op_id("fansly", fid, "composer", str(fan), f"probe-{sent.get('run_id')}")
            row = _db("SELECT state, upstream_id FROM send_ops WHERE account=? AND op_id=?", (fid, op_id))
            out.append(("released Fansly Creator's next automation sends once: 1 POST /message + sent row",
                        sent.get("status") == "ok" and [c[:2] for c in http.calls] == [("POST", "/message")]
                        and row == [("sent", http.accepts[0]["id"])],
                        {"sent": sent, "calls": http.calls, "row": row}))
    finally:
        _db("DELETE FROM scheduled_jobs WHERE account_id=? AND kind=?", (fid, KIND))
        _db("UPDATE cell_meta SET last_data_gen=data_gen, reconcile_since=NULL, restored_at=NULL, peek_until=NULL")
        restore_reconcile._path = saved_path
    return out
