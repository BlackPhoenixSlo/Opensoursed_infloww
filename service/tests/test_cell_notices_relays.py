from __future__ import annotations

import _harness
import _relay_boot

import atexit  # noqa: E402
import contextlib  # noqa: E402
import dataclasses  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from pathlib import Path  # noqa: E402
from datetime import UTC, datetime, timedelta

SERVICE = Path(__file__).resolve().parents[1]
DRIVER = SERVICE.parent / "deploy/fleet/tests"
NOVA_A, NOVA_B = "900539700124344320", "900539700124344321"
KEYS = {"s02": "cell-s02-copy-credential-0123456789abcdef", "s03": "cell-s03-copy-credential-0123456789abcdef"}
TICK_S = 0.25
WAIT_S = 10.0
EVIDENCE = os.environ.get("CELL_NOTICES_EVIDENCE")


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _ask(port: int, method: str, path: str, headers: dict | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={**({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _q(path: str, sql: str, args=()):
    with contextlib.closing(sqlite3.connect(path, timeout=30)) as db:
        return db.execute(sql, args).fetchall()


def _wait(pred, limit: float = 20.0) -> float:
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < limit, "timed out"
        time.sleep(0.05)
    return time.monotonic() - t0


class Fleet:
    def __init__(self, root: Path, cells: bool = True):
        self.root, self.cells, self.app = root, cells, "cells_notice_app:app"
        self.placement = root / "placement.json"
        self.placement.write_text(json.dumps({
            "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-11-28T10:00:00Z", "by": "fleet.py",
            "min_cell_proto": 1,
            "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "x", "role": "control", "state": "live"},
                      "s02": {"box": "b1", "epoch": 1, "relay": "y", "role": "data", "state": "live"},
                      "s03": {"box": "b1", "epoch": 1, "relay": "z", "role": "data", "state": "live"}},
            "accounts": {f"onlyfans:{NOVA_A}": "s02", f"onlyfans:{NOVA_B}": "s03"}}))
        self.initial_placement = self.placement.read_text()
        self.log_pos: dict[str, int] = {}
        self.owner: tuple[str, dict] | None = None
        self.port = {sid: _port() for sid in ("s01", "s02", "s03")}
        self.db = {sid: str(root / sid / "relay.db") for sid in self.port}
        self.log = {sid: root / sid / "relay.log" for sid in self.port}
        self.procs: dict[str, tuple[subprocess.Popen, object]] = {}
        ctl = f"http://127.0.0.1:{self.port['s01']}"
        self.extra = {
            "s01": {"OI_CELL_ROLE": "control", "OI_ACCOUNTS": "", "OI_CELL_COPY_KEYS": ",".join(
                f"{c}:{hashlib.sha256(k.encode()).hexdigest()}" for c, k in KEYS.items())},
            "s02": {"OI_CELL_ROLE": "data", "OI_ACCOUNTS": f"onlyfans:{NOVA_A}", "OI_CELL_COPY_KEY": KEYS["s02"],
                    "OI_CELL_CONTROL_URL": ctl},
            "s03": {"OI_CELL_ROLE": "data", "OI_ACCOUNTS": f"onlyfans:{NOVA_B}", "OI_CELL_COPY_KEY": KEYS["s03"],
                    "OI_CELL_CONTROL_URL": ctl}}
        import actor_token
        pub = actor_token.new_key(root / "actor")
        self.extra["s01"]["OI_CELL_ACTOR_KEY_FILE"] = str(root / "actor/actor_ed25519.pem")
        for sid in ("s02", "s03"):
            self.extra[sid]["OI_CELL_ACTOR_PUBKEY"] = pub
        for sid in self.port:
            (root / sid / "home").mkdir(parents=True)

    def _env(self, sid: str) -> dict:
        work, db = self.root / sid, self.db[sid]
        env = _relay_boot.inherit_env({
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work / "home"), "TMPDIR": str(work),
            "CHATTERLY_TEST_MODE": "1", "SHARE_TOKEN": "", "ALLOW_ANONYMOUS_ADMIN": "0",
            "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
            "SESSION_SECRET": "cell-notices-session", "CHATTER_SESSION_SECRET": "cell-notices-chatter",
            "ADMIN_PASSWORD": "cell-notices-admin", "VAPID_KEY_FILE": str(work / "vapid.pem"),
            "PYTHONPATH": str(DRIVER), "DRILL_NOTICE_TICK_S": str(TICK_S),
        })
        if self.cells:
            env |= {"OI_CELL_MAP": str(self.placement), "OI_CELL_ID": sid, "OI_EPOCH": "1", **self.extra[sid]}
        return env

    def start(self, *sids: str) -> None:
        for sid in sids:
            _relay_boot.seed_db(self.db[sid])
            log = open(self.log[sid], "ab")
            self.procs[sid] = (subprocess.Popen(
                ["nice", "-n", "10", sys.executable, "-m", "uvicorn", self.app, "--host", "127.0.0.1",
                 "--port", str(self.port[sid]), "--timeout-graceful-shutdown", "1"], cwd=SERVICE, env=self._env(sid),
                stdout=log, stderr=subprocess.STDOUT), log)
        deadline = time.monotonic() + 240
        for sid in sids:
            p = self.procs[sid][0]
            while True:
                assert p.poll() is None, self.log[sid].read_text()[-3000:]
                with contextlib.suppress(OSError):
                    if _ask(self.port[sid], "GET", "/livez")[0] == 200:
                        break
                assert time.monotonic() < deadline, f"{sid} never answered /livez"
                time.sleep(0.03)

    def stop(self, *sids: str) -> None:
        items = [self.procs.pop(sid) for sid in sids if sid in self.procs]
        for p, _log in items:
            p.terminate()
        for p, log in items:
            try:
                p.wait(30)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            log.close()

    def stop_all(self) -> None:
        items = list(self.procs.values())
        self.procs.clear()
        for p, _log in items:
            p.kill()
        for p, log in items:
            p.wait()
            log.close()

    def mark_logs(self) -> None:
        for sid, path in self.log.items():
            self.log_pos[sid] = path.stat().st_size if path.exists() else 0

    def restore_placement(self) -> None:
        if self.placement.read_text() != self.initial_placement:
            tmp = self.placement.with_suffix(".tmp")
            tmp.write_text(self.initial_placement)
            tmp.replace(self.placement)

    def ensure_running(self, *sids: str) -> None:
        dead = []
        for sid in sids:
            entry = self.procs.get(sid)
            if entry is None:
                dead.append(sid)
            elif entry[0].poll() is not None:
                self.procs.pop(sid)[1].close()
                dead.append(sid)
        if dead:
            self.start(*dead)


@contextlib.contextmanager
def _fleet(*sids: str, cells: bool = True):
    with tempfile.TemporaryDirectory() as t:
        f = Fleet(Path(t), cells)
        try:
            f.start(*sids)
            yield f
        finally:
            f.stop_all()


def _cookie(h: dict) -> str:
    return h["set-cookie"].split(";", 1)[0]


def _owner(port: int, db: str) -> tuple[str, dict]:
    st, h, raw = _ask(port, "POST", "/auth/register", body={"username": "acmeowner", "password": "Owner-Pw-77"})
    assert st == 200, (st, raw[:300])
    owner = json.loads(raw)["user_id"]
    with contextlib.closing(sqlite3.connect(db, timeout=30)) as c, c:
        c.execute("INSERT INTO accounts (id, is_active_default) VALUES (?, 1), (?, 1)", (NOVA_A, NOVA_B))
        c.execute("INSERT INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, '2026'),"
                  " (?, ?, '2026')", (owner, NOVA_A, owner, NOVA_B))
    return owner, {"Cookie": _cookie(h)}


def _feed(port: int, who: dict) -> dict:
    st, _h, raw = _ask(port, "GET", "/admin/agency-notifications?limit=50", who)
    assert st == 200, (st, raw[:300])
    return json.loads(raw)


def _drive(port: int, act: str, aid: str) -> dict:
    st, _h, raw = _ask(port, "GET", f"/_drive/{act}/{aid}")
    assert st == 200, (act, st, raw[:300])
    return json.loads(raw)


class Stream:
    def __init__(self, port: int, who: dict):
        self.got: list[tuple[float, str]] = []
        req = urllib.request.Request(f"http://127.0.0.1:{port}/events?scope=all", headers=who)
        self.resp = urllib.request.urlopen(req, timeout=120)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        with contextlib.suppress(Exception):
            for line in self.resp:
                if b"agency_notifications" in line:
                    self.got.append((time.monotonic(), line.decode(errors="replace").strip()))

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.resp.close()


def _log(f: Fleet, sid: str) -> str:
    data = f.log[sid].read_bytes() if f.log[sid].exists() else b""
    return data[f.log_pos.get(sid, 0):].decode(errors="replace")


@dataclasses.dataclass
class _Shared:
    tmp: tempfile.TemporaryDirectory
    fleet: Fleet
    base: dict | None = None
    setup_base: dict | None = None


_SHARED: dict[type, _Shared] = {}


def _cleanup_shared() -> None:
    while _SHARED:
        _cls, s = _SHARED.popitem()
        s.fleet.stop_all()
        s.tmp.cleanup()


def _fleet_state(f: Fleet, sids: tuple[str, ...]) -> dict:
    out = {}
    for sid in sids:
        with contextlib.closing(sqlite3.connect(f.db[sid], timeout=30)) as c:
            names = [r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")]
            out[sid] = {n: c.execute(f'SELECT COUNT(*) FROM "{n}" WHERE {_COUNTED.get(n, "1")}').fetchone()[0]
                        for n in names}
        out[sid]["<files>"] = sorted(p.name for p in (f.root / sid).iterdir()
                                     if not p.name.endswith(("-wal", "-shm", "-journal")))
    return out


_LOG_TABLES = frozenset({"actions", "relay_events", "request_failures", "employee_activity_reports",
                         "throughput_minutes", "error_groups"})
_SYNC_TABLES = frozenset({"agency_copy_sections", "agency_copy_repair", "activity_snapshot_cells"})
_COUNTED = {"actions": "action NOT LIKE 'POST /fleet/%'"}


def _settled(f: Fleet, sids: tuple[str, ...]) -> dict:
    last, same, deadline = _fleet_state(f, sids), 0, time.monotonic() + 60
    while same < 2 and time.monotonic() < deadline:
        time.sleep(1)
        now = _fleet_state(f, sids)
        same = same + 1 if now == last else 0
        last = now
    assert same >= 2, f"shared fleet never settled in 60s: {last}"
    return last


def _drift(base: dict, now: dict, tables) -> dict:
    return {sid: {k: (base[sid].get(k), now[sid].get(k)) for k in tables(now[sid])
                  if base[sid].get(k) != now[sid].get(k)} for sid in now}


@contextlib.contextmanager
def shared_fleet(cls: type, sids: tuple[str, ...], reset, cleared: tuple[str, ...] = (),
                 carries: frozenset[str] = frozenset()):
    if cls not in _SHARED:
        if not _SHARED:
            atexit.register(_cleanup_shared)
        tmp = tempfile.TemporaryDirectory()
        _SHARED[cls] = _Shared(tmp, cls(Path(tmp.name), True))
        _SHARED[cls].fleet.start(*sids)
    s = _SHARED[cls]
    f = s.fleet
    reset(f)
    now = _fleet_state(f, sids) if s.base is not None else _settled(f, sids)
    skip = (_LOG_TABLES | _SYNC_TABLES) - set(cleared)
    if s.base is None:
        s.base = now
    else:
        drift = _drift(s.base, now, lambda t: [k for k in t if k not in skip | carries])
        assert not any(drift.values()), f"shared fleet reset left state behind: {drift}"
    if f.owner is not None:
        if s.setup_base is None:
            s.setup_base = now
        drift = _drift(s.setup_base, now, lambda t: [k for k in t if k in carries and k not in skip])
        assert not any(drift.values()), f"shared fleet setup tables drifted: {drift}"
    yield f


def _ensure_owner(f: Fleet) -> tuple[str, dict]:
    if f.owner is None:
        f.owner = _owner(f.port["s01"], f.db["s01"])
    else:
        owner, _ = f.owner
        with contextlib.closing(sqlite3.connect(f.db["s01"], timeout=30)) as c, c:
            c.execute("INSERT OR IGNORE INTO accounts (id, is_active_default) VALUES (?, 1), (?, 1)", (NOVA_A, NOVA_B))
            c.execute("INSERT OR IGNORE INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, '2026'),"
                      " (?, ?, '2026')", (owner, NOVA_A, owner, NOVA_B))
    owner, _ = f.owner
    for sid in f.procs:
        if sid != "s01":
            _wait(lambda sid=sid: _q(f.db[sid], "SELECT COUNT(*) FROM user_accounts WHERE user_id = ?",
                                     (owner,)) == [(2,)], 60)
    return f.owner


def _reset_notices(f: Fleet) -> None:
    f.ensure_running("s01", "s02", "s03")
    for sid in ("s02", "s03"):
        _drive(f.port[sid], "pause", "0")
    f.restore_placement()
    for sid in ("s01", "s02", "s03"):
        with contextlib.closing(sqlite3.connect(f.db[sid], timeout=30)) as c, c:
            c.execute("DELETE FROM agency_notifications")
            c.execute("DELETE FROM account_health")
    _ensure_owner(f)
    f.mark_logs()
    for sid in ("s02", "s03"):
        _drive(f.port[sid], "resume", "0")


def _shared_fleet():
    return shared_fleet(Fleet, ("s01", "s02", "s03"), _reset_notices)


def _save(name: str, doc: object) -> None:
    if EVIDENCE:
        Path(EVIDENCE).mkdir(parents=True, exist_ok=True)
        (Path(EVIDENCE) / name).write_text(json.dumps(doc, indent=2, default=str))


@_harness.fleet_only
def case_data_cell_notices_reach_control_bell() -> None:
    with _shared_fleet() as f:
        ctl, s02, s03 = f.port["s01"], f.port["s02"], f.port["s03"]
        owner, who = _ensure_owner(f)
        for sid in ("s02", "s03"):
            _wait(lambda sid=sid: _q(f.db[sid], "SELECT COUNT(*) FROM user_accounts WHERE user_id = ?",
                                     (owner,)) == [(2,)], 60)
        st, h, raw = _ask(ctl, "POST", "/auth/actor", who)
        assert st == 200, (st, raw[:300])
        who = {"Cookie": f"{who['Cookie']}; {_cookie(h)}"}
        assert _feed(ctl, who) == {"notifications": [], "unread": 0, "pinned": []}
        sse = Stream(ctl, who)
        time.sleep(0.5)

        t0 = time.monotonic()
        a, b = _drive(s02, "dead", NOVA_A), _drive(s03, "dead", NOVA_B)
        assert a["result"] is True and b["result"] is True, (a, b)
        took = _wait(lambda: _feed(ctl, who)["unread"] == 2, WAIT_S)
        feed = _feed(ctl, who)
        print(f"box1: two Cells' session_dead in Control bell after {took:.2f} s (tick {TICK_S} s); "
              f"SSE pushes {len(sse.got)}")
        _save("01-control-feed-after-session-dead.json", feed)
        assert sorted(n["account_id"] for n in feed["notifications"]) == [NOVA_A, NOVA_B], feed
        assert {n["kind"] for n in feed["notifications"]} == {"session_dead"}, feed
        _wait(lambda: any(t >= t0 for t, _ in sse.got), WAIT_S)
        _save("01-control-sse.json", sse.got)

        ids = {n["account_id"]: n["id"] for n in feed["notifications"]}
        st, _h, raw = _ask(ctl, "POST", f"/admin/agency-notifications/{ids[NOVA_A]}/read", who)
        assert st == 200 and json.loads(raw) == {"unread": 1}, (st, raw)
        st, _h, raw = _ask(ctl, "POST", f"/admin/agency-notifications/{ids[NOVA_B]}/dismiss", who)
        assert st == 200 and json.loads(raw) == {"unread": 0}, (st, raw)
        assert [n["account_id"] for n in _feed(ctl, who)["notifications"]] == [NOVA_A]
        st, _h, raw = _ask(ctl, "POST", "/admin/agency-notifications/dismiss-all", who, {"up_to_id": ids[NOVA_A]})
        assert st == 200, (st, raw)
        assert _feed(ctl, who) == {"notifications": [], "unread": 0, "pinned": []}

        f.stop("s02")
        f.start("s02")
        time.sleep(max(1.0, 3 * TICK_S))
        rows = _q(f.db["s01"], "SELECT account_id, dismissed_at IS NOT NULL FROM agency_notifications ORDER BY 1")
        assert rows == [(NOVA_A, 1), (NOVA_B, 1)], ("replay after a data Cell restart duplicated or revived", rows)
        assert _feed(ctl, who)["unread"] == 0
        print("box2/4: read, dismiss, dismiss-all stick on Control; s02 restart replay filed no duplicate")

        flag = _drive(s02, "flag", NOVA_A)
        assert flag["result"] == 1, flag
        _wait(lambda: len(_feed(ctl, who)["pinned"]) == 1, WAIT_S)
        feed = _feed(ctl, who)
        _save("02-control-feed-pinned.json", feed)
        assert feed["unread"] == 1 and feed["pinned"][0]["account_id"] == NOVA_A, feed
        pin = feed["pinned"][0]["id"]
        st, _h, raw = _ask(ctl, "POST", f"/admin/agency-notifications/{pin}/read", who)
        assert st == 409, (st, raw)
        st, _h, raw = _ask(ctl, "POST", "/admin/agency-notifications/read-all", who)
        assert st == 200 and json.loads(raw) == {"unread": 1}, (st, raw)
        clear = _drive(s02, "clear", NOVA_A)
        assert clear["result"] == 1, clear
        took = _wait(lambda: _feed(ctl, who)["pinned"] == [], WAIT_S)
        assert _feed(ctl, who)["unread"] == 0
        print(f"box2: pinned consent filed on s02 shows on Control, refuses read; cleared on s02 -> gone on "
              f"Control after {took:.2f} s")

        f.stop("s01")
        down = _drive(s03, "flag", NOVA_B)
        assert down["result"] == 1 and down["ms"] < 1000, ("producer blocked by a Control outage", down)
        _wait(lambda: "bell notices not delivered to Control" in _log(f, "s03"), WAIT_S)
        f.start("s01")
        took = _wait(lambda: len(_feed(ctl, who)["pinned"]) == 1, max(15.0, 6 * TICK_S))
        feed = _feed(ctl, who)
        _save("03-control-feed-after-outage.json", feed)
        assert feed["pinned"][0]["account_id"] == NOVA_B, feed
        _wait(lambda: "bell notices reach Control again" in _log(f, "s03"), WAIT_S)
        print(f"box3: Control down, s03 producer returned in {down['ms']} ms; notice reached Control "
              f"{took:.2f} s after it came back")

        dupes = _q(f.db["s01"], "SELECT agency_user_id, dedupe_key, COUNT(*) FROM agency_notifications"
                                " GROUP BY 1, 2 HAVING COUNT(*) > 1")
        assert dupes == [], dupes
        assert _q(f.db["s01"], "SELECT COUNT(*) FROM agency_notifications") == [(3,)]
        sse.close()


@_harness.fleet_only
def case_control_refuses_strangers_and_foreign_creators() -> None:
    with _shared_fleet() as f:
        ctl = f.port["s01"]
        owner, _who = _ensure_owner(f)
        row = {"id": 1, "agency_user_id": owner, "kind": "session_dead", "text": "x", "platform": "onlyfans",
               "account_id": NOVA_B, "created_at": "2026-11-28T10:00:00"}
        st, _h, _raw = _ask(ctl, "POST", "/fleet/notices", {"Authorization": "Bearer nope"}, {"rows": [row]})
        assert st == 403
        s02 = {"Authorization": f"Bearer {KEYS['s02']}"}
        st, _h, raw = _ask(ctl, "POST", "/fleet/notices", s02,
                           {"rows": [row, {**row, "id": 2, "account_id": NOVA_A, "platform": "fansly"},
                                     {**row, "id": 3, "agency_user_id": "ghost", "account_id": NOVA_A}, "junk"],
                            "pinned": []})
        assert st == 503 and json.loads(raw) == {"filed": 0, "dropped": 0, "skipped": 2, "deferred": 2}, (st, raw)
        st, _h, raw = _ask(ctl, "POST", "/fleet/notices", s02, {"rows": [{**row, "account_id": NOVA_A}]})
        assert st == 200 and json.loads(raw)["filed"] == 1, (st, raw)
        assert _q(f.db["s01"], "SELECT account_id FROM agency_notifications") == [(NOVA_A,)]


@_harness.fleet_only
def case_control_checks_current_notice_recipient_grants() -> None:
    with _shared_fleet() as f:
        ctl, db = f.port["s01"], f.db["s01"]
        owner, _ = _ensure_owner(f)
        with sqlite3.connect(db) as c:
            c.execute("DELETE FROM user_accounts WHERE user_id = ? AND account_id = ?", (owner, NOVA_A))
        row = {"id": 1, "agency_user_id": owner, "kind": "session_dead", "text": "Session expired",
               "platform": "onlyfans", "account_id": NOVA_A, "created_at": "2026-11-28T10:00:00"}
        auth = {"Authorization": f"Bearer {KEYS['s02']}"}
        st, _, raw = _ask(ctl, "POST", "/fleet/notices", auth,
                          {"rows": [row, {**row, "id": 2, "account_id": None, "platform": None}]})
        assert st == 200 and json.loads(raw)["skipped"] == 2, (st, raw)
        assert _q(db, "SELECT COUNT(*) FROM agency_notifications") == [(0,)]


@_harness.fleet_only
def case_notice_retries_when_control_placement_lags() -> None:
    with _shared_fleet() as f:
        data = f.port["s02"]
        owner, _ = _ensure_owner(f)
        _wait(lambda: _q(f.db["s02"], "SELECT COUNT(*) FROM user_accounts WHERE user_id = ?", (owner,)) == [(2,)],
              60)
        original = f.placement.read_text()
        stale = json.loads(original)
        stale["accounts"][f"onlyfans:{NOVA_A}"] = "s03"

        def install(text):
            tmp = f.placement.with_suffix(".tmp")
            tmp.write_text(text)
            tmp.replace(f.placement)

        install(json.dumps(stale))
        assert _drive(data, "dead", NOVA_A)["result"] is True
        _wait(lambda: "bell notice(s) from s02" in _log(f, "s01"), WAIT_S)
        assert _q(f.db["s01"], "SELECT COUNT(*) FROM agency_notifications") == [(0,)]
        install(original)
        _wait(lambda: _q(f.db["s01"], "SELECT account_id FROM agency_notifications") == [(NOVA_A,)], WAIT_S)


@_harness.fleet_only
def case_permanent_placement_lag_releases_later_batch() -> None:
    with _fleet("s01") as f:
        owner, _ = _owner(f.port["s01"], f.db["s01"])
        f.extra["s02"]["DRILL_NOTICE_SHORT_BATCH"] = "1"
        f.extra["s02"]["OI_ACCOUNTS"] += f",onlyfans:{NOVA_B}"
        f.start("s02")
        _wait(lambda: _q(f.db["s02"], "SELECT COUNT(*) FROM user_accounts WHERE user_id = ?", (owner,)) == [(2,)],
              60)
        assert _drive(f.port["s02"], "dead", NOVA_B)["result"] is True
        assert _drive(f.port["s02"], "dead", NOVA_A)["result"] is True
        _wait(lambda: _q(f.db["s01"], "SELECT account_id FROM agency_notifications") == [(NOVA_A,)], 10)
        assert _log(f, "s02").count("advancing past bell notice rows [1]") == 1


async def case_deferral_bound_survives_control_timeouts() -> None:
    import asyncio
    from types import SimpleNamespace

    import httpx

    import cell_mode
    import cell_notices

    at = datetime.now(UTC).replace(tzinfo=None)
    rows = [SimpleNamespace(id=i, agency_user_id="u", kind="session_dead", text="x", account_id=NOVA_A,
                            employee_id=None, data_json=None, dedupe_key=None, created_at=at) for i in (1, 2)]
    posts: list[list[int]] = []

    def control(request: httpx.Request) -> httpx.Response:
        ids = [r["id"] for r in json.loads(request.content)["rows"]]
        posts.append(ids)
        if ids != [1]:
            return httpx.Response(200, json={})
        if len(posts) % 2:
            return httpx.Response(503, headers={cell_notices.DEFERRED_HEADER: "1"})
        raise httpx.ConnectTimeout("control slow", request=request)

    async def outbox(after, _anchor):
        return after, [r for r in rows if r.id > after][:1], [], None

    client = httpx.AsyncClient
    saved = cell_notices._outbox, cell_mode._owned_platforms, cell_notices.TICK_S, cell_notices.MAX_DEFERRAL_S
    cell_notices._outbox, cell_mode._owned_platforms = outbox, lambda: {NOVA_A: "onlyfans"}
    cell_notices.TICK_S, cell_notices.MAX_DEFERRAL_S = 0.01, 0.3
    httpx.AsyncClient = lambda **kw: client(transport=httpx.MockTransport(control), **kw)
    os.environ["OI_CELL_CONTROL_URL"] = "http://control.invalid"
    task = asyncio.create_task(cell_notices.forward_forever())
    try:
        deadline = time.monotonic() + 5
        while [2] not in posts and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert [2] in posts and posts.count([1]) >= 4, posts[-6:]
    finally:
        task.cancel()
        httpx.AsyncClient = client
        cell_notices._outbox, cell_mode._owned_platforms, cell_notices.TICK_S, cell_notices.MAX_DEFERRAL_S = saved
        del os.environ["OI_CELL_CONTROL_URL"]


async def case_placement_unavailable_keeps_notice_cursor() -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch

    import httpx
    from fastapi import FastAPI

    import cell_mode
    import cell_notices

    app = FastAPI()
    app.include_router(cell_notices.router)
    row = SimpleNamespace(id=1, agency_user_id="u", kind="session_dead", text="x", account_id=NOVA_A,
                          employee_id=None, data_json=None, dedupe_key=None, created_at=datetime.now(UTC))
    cursors = []
    responses = []
    now = 0

    async def outbox(after, _anchor):
        cursors.append(after)
        return after, [] if after else [row], [], None

    async def sleep(_delay):
        nonlocal now
        if len(cursors) == 3:
            raise asyncio.CancelledError
        now += cell_notices.MAX_DEFERRAL_S + 1

    async def capture(response):
        responses.append((response.status_code, response.headers.get(cell_notices.DEFERRED_HEADER)))

    client = httpx.AsyncClient
    key = KEYS["s02"]
    env = {"OI_CELL_CONTROL_URL": "http://control.invalid", "OI_CELL_COPY_KEY": key,
           "OI_CELL_COPY_KEYS": f"s02:{hashlib.sha256(key.encode()).hexdigest()}"}
    with (patch.dict(os.environ, env),
          patch.object(cell_mode, "read_placement", side_effect=OSError("Placement unavailable")),
          patch.object(cell_mode, "_owned_platforms", return_value={NOVA_A: "onlyfans"}),
          patch.object(cell_notices, "_outbox", outbox),
          patch.object(cell_notices, "time", SimpleNamespace(monotonic=lambda: now)),
          patch.object(cell_notices, "asyncio", SimpleNamespace(sleep=sleep, CancelledError=asyncio.CancelledError)),
          patch.object(httpx, "AsyncClient", side_effect=lambda **kw: client(
              transport=httpx.ASGITransport(app=app), event_hooks={"response": [capture]}, **kw)),
          contextlib.suppress(asyncio.CancelledError)):
        await cell_notices.forward_forever()

    assert (responses, cursors) == ([(503, None)] * 3, [0, 0, 0]), (responses, cursors)


@_harness.fleet_only
def case_accountless_notice_stays_on_cell() -> None:
    with _shared_fleet() as f:
        owner, _ = _ensure_owner(f)
        _wait(lambda: _q(f.db["s02"], "SELECT COUNT(*) FROM user_accounts WHERE user_id = ?", (owner,)) == [(2,)],
              60)
        with sqlite3.connect(f.db["s02"]) as db:
            db.executemany("INSERT INTO agency_notifications (agency_user_id, kind, text, account_id, created_at)"
                           " VALUES (?, 'session_dead', 'test', ?, ?)",
                           [(owner, aid, datetime.now(UTC).replace(tzinfo=None).isoformat(" ")) for aid in (None, NOVA_A)])
        assert _drive(f.port["s02"], "pause", NOVA_A)["result"] is True
        assert _drive(f.port["s02"], "resume", NOVA_A)["result"] is True
        _wait(lambda: _q(f.db["s01"], "SELECT account_id FROM agency_notifications") == [(NOVA_A,)], WAIT_S)
        assert "bell notice(s) from s02 refused" not in _log(f, "s01")
        assert _q(f.db["s02"], "SELECT COUNT(*) FROM agency_notifications WHERE account_id IS NULL") == [(1,)]


async def case_outbox_replays_anchor_reused_during_batch_read() -> None:
    from sqlalchemy import event

    from cell_notices import _outbox
    from db.engine import engine

    path = _harness.DB_PATH
    new = datetime.now(UTC).replace(tzinfo=None)
    old = new - timedelta(minutes=1)
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE agency_notifications (id INTEGER PRIMARY KEY, agency_user_id, kind, text,"
                   "account_id, employee_id, data_json, dedupe_key, created_at, read_at, dismissed_at)")
        db.execute("INSERT INTO agency_notifications (kind, account_id, created_at) VALUES ('consent_required', ?, ?)",
                   (NOVA_A, old.isoformat(" ")))

    changed = False

    def replace_anchor(conn, cursor, statement, parameters, context, executemany):
        nonlocal changed
        if changed or "ORDER BY agency_notifications.id" not in statement:
            return
        changed = True
        with sqlite3.connect(path, timeout=1) as db:
            db.execute("DELETE FROM agency_notifications")
            db.executemany("INSERT INTO agency_notifications (kind, account_id, created_at) VALUES ('session_dead', ?, ?)",
                           [(NOVA_A, new.isoformat(" "))] * 2)

    event.listen(engine.sync_engine, "before_cursor_execute", replace_anchor)
    try:
        after, rows, _, next_anchor = await _outbox(1, (1, old.isoformat(" ")))
        assert changed and after == 0 and [r.id for r in rows] == [1, 2], (after, [r.id for r in rows])
        assert next_anchor == (2, new.isoformat(" "))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", replace_anchor)
        await engine.dispose()
        path.unlink()


@_harness.fleet_only
def case_notice_replay_after_carve_dedupes() -> None:
    with _shared_fleet() as f:
        ctl, db = f.port["s01"], f.db["s01"]
        owner, _ = _ensure_owner(f)
        row = {"id": 1, "agency_user_id": owner, "kind": "session_dead", "text": "Session expired",
               "platform": "onlyfans", "account_id": NOVA_A, "created_at": "2026-11-28T10:00:00"}
        placement = json.loads(f.placement.read_text())
        for cell, expected in (("s02", 1), ("s03", 0)):
            placement["accounts"][f"onlyfans:{NOVA_A}"] = cell
            f.placement.write_text(json.dumps(placement))
            st, _, raw = _ask(ctl, "POST", "/fleet/notices", {"Authorization": f"Bearer {KEYS[cell]}"},
                              {"rows": [row]})
            assert st == 200 and json.loads(raw)["filed"] == expected, (st, raw)
        assert _q(db, "SELECT COUNT(*) FROM agency_notifications") == [(1,)]


@_harness.fleet_only
def case_env_unset_bell_stays_local() -> None:
    with _fleet("s01", cells=False) as f:
        port = f.port["s01"]
        _owner_id, who = _owner(port, f.db["s01"])
        assert _ask(port, "POST", "/fleet/notices", body={"rows": []})[0] == 404
        assert _drive(port, "dead", NOVA_A)["result"] is True
        feed = _feed(port, who)
        assert feed["unread"] == 1 and feed["notifications"][0]["kind"] == "session_dead", feed
        assert "bell notices" not in _log(f, "s01")


if __name__ == "__main__":
    _harness.run()
