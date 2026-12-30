from __future__ import annotations

import _harness
import _relay_boot

import contextlib  # noqa: E402
import hashlib  # noqa: E402
import http.server  # noqa: E402
import json  # noqa: E402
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

SERVICE = Path(__file__).resolve().parents[1]
DRIVER = SERVICE.parent / "deploy/fleet/tests"
NOVA, LUNA, WATCH, ELSEWHERE = "900839700124344330", "900839700124344331", "900839700124344332", "900839700124344333"
MOVING = "900839700124344334"
KEY = "cell-s02-copy-credential-0123456789abcdef"
ROUTE = "/fleet/creator-names"
ROUND_S = 0.5
RESYNC_S = 3.0
OLD_CONTROL_LOG = "has no /fleet/creator-names"
REFUSED_LOG = "not placed on this Cell"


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


def _wait(pred, limit: float) -> float:
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < limit, "timed out"
        time.sleep(0.1)
    return time.monotonic() - t0


class _OldControl:
    def __init__(self, control_port: int):
        self.old, self.hits = True, 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _go(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                if self.path.split("?", 1)[0] == ROUTE:
                    outer.hits += 1
                    if outer.old:
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                hdrs = {k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length",
                                                                                   "connection")}
                req = urllib.request.Request(f"http://127.0.0.1:{control_port}{self.path}", data=body,
                                             method=self.command, headers=hdrs)
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        st, rh, raw = r.status, r.headers, r.read()
                except urllib.error.HTTPError as e:
                    st, rh, raw = e.code, e.headers, e.read()
                except OSError:
                    st, rh, raw = 502, {}, b""
                self.send_response(st)
                for k, v in rh.items():
                    if k.lower() not in ("content-length", "transfer-encoding", "connection", "date", "server"):
                        self.send_header(k, v)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PUT = do_DELETE = _go

        self.port = _port()
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def _placement(path: Path, accounts: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({
        "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-12-15T10:00:00Z", "by": "fleet.py",
        "min_cell_proto": 1,
        "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "x", "role": "control", "state": "live"},
                  "s02": {"box": "b1", "epoch": 1, "relay": "y", "role": "data", "state": "live"},
                  "s03": {"box": "b1", "epoch": 1, "relay": "z", "role": "data", "state": "live"}},
        "accounts": accounts}))
    tmp.replace(path)


PLACED = {f"onlyfans:{NOVA}": "s02", f"onlyfans:{LUNA}": "s02", f"onlyfans:{WATCH}": "s02",
          f"onlyfans:{ELSEWHERE}": "s03"}


def _meta(root: Path, aid: str, nickname: str, role: str | None = None) -> None:
    d = root / "accounts" / aid
    d.mkdir(parents=True, exist_ok=True)
    meta = {"id": aid, "nickname": nickname, "platform": "onlyfans"} | ({"role": role} if role else {})
    tmp = d / "meta.json.tmp"
    tmp.write_text(json.dumps(meta))
    tmp.replace(d / "meta.json")


@contextlib.contextmanager
def _fleet():
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        placement = root / "placement.json"
        _placement(placement, PLACED)
        ports = {"s01": _port(), "s02": _port()}
        proxy = _OldControl(ports["s01"])
        import actor_token
        pub = actor_token.new_key(root / "actor")
        extra = {
            "s01": {"OI_CELL_ROLE": "control", "OI_ACCOUNTS": "",
                    "OI_CELL_COPY_KEYS": f"s02:{hashlib.sha256(KEY.encode()).hexdigest()}",
                    "OI_CELL_ACTOR_KEY_FILE": str(root / "actor/actor_ed25519.pem")},
            "s02": {"OI_CELL_ROLE": "data",
                    "OI_ACCOUNTS": ",".join(f"onlyfans:{a}" for a in (NOVA, LUNA, WATCH, MOVING)),
                    "OI_CELL_COPY_KEY": KEY, "OI_CELL_CONTROL_URL": f"http://127.0.0.1:{proxy.port}",
                    "OI_CELL_ACTOR_PUBKEY": pub}}
        _meta(root / "s02" / "sessions", NOVA, "Nova")
        _meta(root / "s02" / "sessions", LUNA, "Luna")
        _meta(root / "s02" / "sessions", WATCH, "Watcher W", role="watcher")
        _meta(root / "s02" / "sessions", MOVING, "Mover")
        procs, logs = {}, {}
        try:
            for sid in ("s01", "s02"):
                work = root / sid
                (work / "home").mkdir(parents=True, exist_ok=True)
                db = work / "relay.db"
                _relay_boot.seed_db(db)
                env = _relay_boot.inherit_env({
                    "PATH": "/usr/bin:/bin", "HOME": str(work / "home"), "TMPDIR": str(work),
                    "CHATTERLY_TEST_MODE": "1", "SHARE_TOKEN": "", "ALLOW_ANONYMOUS_ADMIN": "0",
                    "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
                    "SESSION_SECRET": "cell-names-session", "CHATTER_SESSION_SECRET": "cell-names-chatter",
                    "ADMIN_PASSWORD": "cell-names-admin", "VAPID_KEY_FILE": str(work / "vapid.pem"),
                    "PYTHONPATH": str(DRIVER), "DRILL_SESSIONS_DIR": str(work / "sessions"),
                    "DRILL_NAMES_TICK_S": str(ROUND_S), "DRILL_NAMES_RESYNC_S": str(RESYNC_S),
                    "OI_CELL_MAP": str(placement), "OI_CELL_ID": sid, "OI_EPOCH": "1", **extra[sid],
                })
                logs[sid] = work / "relay.log"
                fh = open(logs[sid], "ab")
                procs[sid] = (subprocess.Popen(
                    ["nice", "-n", "10", sys.executable, "-m", "uvicorn", "cells_names_app:app", "--host",
                     "127.0.0.1", "--port", str(ports[sid]), "--timeout-graceful-shutdown", "1"],
                    cwd=SERVICE, env=env, stdout=fh, stderr=subprocess.STDOUT), fh)
            deadline = time.monotonic() + 240
            for sid, (p, _fh) in procs.items():
                while True:
                    assert p.poll() is None, logs[sid].read_text()[-3000:]
                    with contextlib.suppress(OSError):
                        if _ask(ports[sid], "GET", "/livez")[0] == 200:
                            break
                    assert time.monotonic() < deadline, f"{sid} never answered /livez"
                    time.sleep(0.05)
            yield root, ports, proxy, procs, logs
        finally:
            for p, fh in procs.values():
                p.kill()
                p.wait()
                fh.close()
            proxy.close()


def _owner(port: int, db: str) -> tuple[str, dict]:
    st, h, raw = _ask(port, "POST", "/auth/register", body={"username": "acmeowner", "password": "Owner-Pw-77"})
    assert st == 200, (st, raw[:300])
    owner = json.loads(raw)["user_id"]
    with contextlib.closing(sqlite3.connect(db, timeout=30)) as c, c:
        for aid in (NOVA, LUNA, WATCH, ELSEWHERE, MOVING):
            c.execute("INSERT INTO accounts (id, is_active_default) SELECT ?, 0"
                      " WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE id = ?)", (aid, aid))
        for aid in (NOVA, LUNA, WATCH):
            c.execute("INSERT INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, '2026')",
                      (owner, aid))
        emp = c.execute("INSERT INTO employees (display_name, is_active, user_id) VALUES ('Ana', 1, ?)",
                        (owner,)).lastrowid
        sid = c.execute("INSERT INTO shifts (agency_user_id, start_utc, end_utc, tz, status, created_by)"
                        " VALUES (?, '2026-12-12 10:00:00', '2026-12-12 18:00:00', 'UTC', 'scheduled', ?)",
                        (owner, owner)).lastrowid
        c.execute("INSERT INTO shift_assignments (shift_id, employee_id, account_id) VALUES (?, ?, ?)",
                  (sid, emp, NOVA))
    return owner, {"Cookie": h["set-cookie"].split(";", 1)[0]}


def _nicks(db: str) -> dict:
    return dict(_q(db, "SELECT id, nickname FROM accounts WHERE id IN (?, ?, ?, ?)", (NOVA, LUNA, WATCH, ELSEWHERE)))


def _roles(db: str) -> dict:
    return dict(_q(db, "SELECT account_id, role FROM cell_creator_roles"))


@_harness.fleet_only
def case_names_and_watcher_reach_control() -> None:
    with _fleet() as (root, ports, proxy, procs, logs):
        ctl, cdb = ports["s01"], str(root / "s01" / "relay.db")
        _owner_id, who = _owner(ctl, cdb)

        _wait(lambda: proxy.hits >= 3, max(15.0, 6 * ROUND_S))
        assert procs["s02"][0].poll() is None, logs["s02"].read_text()[-3000:]
        assert logs["s02"].read_text().count(OLD_CONTROL_LOG) == 1, logs["s02"].read_text()[-3000:]
        assert set(_nicks(cdb).values()) == {None}, _nicks(cdb)

        proxy.old = False
        _wait(lambda: _nicks(cdb)[NOVA] == "Nova", max(15.0, 3 * ROUND_S))
        assert _nicks(cdb) == {NOVA: "Nova", LUNA: "Luna", WATCH: "Watcher W", ELSEWHERE: None}, _nicks(cdb)

        mover = lambda: _q(cdb, "SELECT nickname FROM accounts WHERE id = ?", (MOVING,))[0][0]  # noqa: E731
        refusals = lambda: logs["s02"].read_text().count(REFUSED_LOG)  # noqa: E731
        _wait(lambda: refusals() >= 1, max(15.0, RESYNC_S + 2 * ROUND_S))
        time.sleep(2 * ROUND_S)
        assert refusals() == 1, logs["s02"].read_text()[-3000:]
        assert mover() is None
        _placement(root / "placement.json", PLACED | {f"onlyfans:{MOVING}": "s02"})
        took = _wait(lambda: mover() == "Mover", max(15.0, RESYNC_S + 2 * ROUND_S))
        assert took <= ROUND_S + 2, took

        st, _, raw = _ask(ctl, "GET", "/admin/shifts?from=2026-12-10T00:00:00Z&to=2026-12-15T23:59:59Z", who)
        assert st == 200, (st, raw[:300])
        occ = json.loads(raw)["occurrences"]
        assert [o["accounts"] for o in occ] == [[{"id": NOVA, "display_name": "Nova"}]], occ

        assert _roles(cdb) == {WATCH: "watcher"}, _roles(cdb)
        with contextlib.closing(sqlite3.connect(cdb, timeout=30)) as c, c:
            c.execute("UPDATE accounts SET nickname = NULL WHERE id = ?", (NOVA,))
            c.execute("DELETE FROM cell_creator_roles WHERE account_id = ?", (WATCH,))
        _wait(lambda: _nicks(cdb)[NOVA] == "Nova" and _roles(cdb) == {WATCH: "watcher"}, max(15.0, RESYNC_S + 2 * ROUND_S))

        _meta(root / "s02" / "sessions", LUNA, "Luna Two")
        _meta(root / "s02" / "sessions", WATCH, "Watcher W")
        took = _wait(lambda: _nicks(cdb)[LUNA] == "Luna Two", max(10.0, 2 * ROUND_S + 2))
        assert took <= 2 * ROUND_S + 2, took

        auth = {"Authorization": f"Bearer {KEY}"}
        again = {"creators": [{"platform": "onlyfans", "account_id": NOVA, "nickname": "Nova", "role": None},
                              {"platform": "onlyfans", "account_id": ELSEWHERE, "nickname": "Stolen", "role": None}]}
        st, _, raw = _ask(ctl, "POST", ROUTE, auth, again)
        assert st == 200 and json.loads(raw) == {"named": 0, "refused": 1}, (st, raw)
        assert _nicks(cdb)[ELSEWHERE] is None
        assert _ask(ctl, "POST", ROUTE, {"Authorization": "Bearer nope"}, again)[0] == 403

        blank = {"creators": [{"platform": "onlyfans", "account_id": NOVA, "nickname": "", "role": None},
                              {"platform": "onlyfans", "account_id": LUNA, "role": None}]}
        st, _, raw = _ask(ctl, "POST", ROUTE, auth, blank)
        assert st == 200 and json.loads(raw) == {"named": 0, "refused": 0}, (st, raw)
        assert (_nicks(cdb)[NOVA], _nicks(cdb)[LUNA]) == ("Nova", "Luna Two"), _nicks(cdb)


def case_local_role_and_nickname_come_from_one_meta_read() -> None:
    import accounts
    import cell_creator_names
    import cell_mode
    reads = iter([{"nickname": "Watcher W", "role": "watcher"}, None])
    old = accounts.load_meta, cell_mode._owned_platforms
    accounts.load_meta = lambda aid, **kw: next(reads)
    cell_mode._owned_platforms = lambda: {WATCH: "onlyfans"}
    try:
        assert cell_creator_names._local() == [{"platform": "onlyfans", "account_id": WATCH,
                                                "nickname": "Watcher W", "role": "watcher"}]
    finally:
        accounts.load_meta, cell_mode._owned_platforms = old


if __name__ == "__main__":
    _harness.run()
