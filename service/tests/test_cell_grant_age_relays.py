from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import http.client  # noqa: E402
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
from datetime import datetime, timezone  # noqa: E402
from pathlib import Path  # noqa: E402

import actor_token  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
NOVA_A, NOVA_B = "900539700124344320", "900539700124344321"
KEY = "cell-s02-copy-credential-grant-age-0123456789"
MAX_AGE = 8
AGED = b'{"detail":{"error":"grant_age_exceeded"}}'


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _q(path: str, sql: str, args=()):
    with contextlib.closing(sqlite3.connect(path, timeout=30)) as db, db:
        return db.execute(sql, args).fetchall()


def _wait(pred, limit: float) -> float:
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < limit, "timed out"
        time.sleep(0.02)
    return time.monotonic() - t0


def _ask(port: int, method: str, path: str, headers: dict | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={**({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _jar(**c: str) -> dict:
    return {"Cookie": "; ".join(f"{k}={v}" for k, v in c.items() if v)}


def _set_cookies(h) -> dict[str, str]:
    out = {}
    for v in h.get_all("set-cookie") or []:
        name, _, rest = v.partition("=")
        out[name] = rest.split(";", 1)[0]
    return out


class _Relay:
    def __init__(self, root: Path, sid: str, role: str, placement: Path, extra: dict):
        self.work, self.port = root / sid, _port()
        (self.work / "home").mkdir(parents=True)
        self.db = str(self.work / "relay.db")
        self.env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.work / "home"),
                    "TMPDIR": str(self.work), "CHATTERLY_TEST_MODE": "1", "SHARE_TOKEN": "",
                    "ALLOW_ANONYMOUS_ADMIN": "0", "DATABASE_URL": f"sqlite+aiosqlite:///{self.db}",
                    "CHATTERLY_DB_URL": f"sqlite:///{self.db}", "SESSION_SECRET": "cell-age-session",
                    "CHATTER_SESSION_SECRET": "cell-age-chatter", "ADMIN_PASSWORD": "cell-age-admin",
                    "VAPID_KEY_FILE": str(self.work / "vapid.pem"), "OI_CELL_MAP": str(placement),
                    "OI_CELL_ID": sid, "OI_CELL_ROLE": role, "OI_EPOCH": "1", "OI_CELL_MAX_GRANT_AGE_S": str(MAX_AGE),
                    **extra}
        self.proc = self.log = None

    def start(self) -> None:
        self.log = open(self.work / "relay.log", "ab")
        self.proc = subprocess.Popen(["nice", "-n", "10", sys.executable, "-m", "uvicorn", "server:app", "--host",
                                      "127.0.0.1", "--port", str(self.port), "--timeout-graceful-shutdown", "1"], cwd=SERVICE, env=self.env,
                                     stdout=self.log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 240
        while True:
            assert self.proc.poll() is None, self.text()[-3000:]
            with contextlib.suppress(OSError):
                if _ask(self.port, "GET", "/livez")[0] == 200:
                    return
            assert time.monotonic() < deadline, f"{self.work.name} never answered /livez"
            time.sleep(0.03)

    def stop(self) -> None:
        if self.proc is None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(30)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.log.close()
        self.proc = None

    def text(self) -> str:
        return (self.work / "relay.log").read_text(errors="replace")


class _Link:
    def __init__(self, target: int):
        self.target, self.port = target, _port()
        self.lock, self.socks, self.srv, self.closed = threading.Lock(), [], None, True

    def heal(self) -> None:
        self.srv = socket.create_server(("127.0.0.1", self.port), reuse_port=False)
        self.closed = False
        threading.Thread(target=self._accept, args=(self.srv,), daemon=True).start()

    def cut(self) -> None:
        with self.lock:
            self.closed = True
            with contextlib.suppress(OSError):
                self.srv.shutdown(socket.SHUT_RDWR)
            self.srv.close()
            for s in self.socks:
                with contextlib.suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)
                s.close()
            self.socks.clear()

    def _accept(self, srv) -> None:
        while True:
            try:
                a, _ = srv.accept()
            except OSError:
                return
            try:
                b = socket.create_connection(("127.0.0.1", self.target))
            except OSError:
                a.close()
                continue
            with self.lock:
                if self.closed:
                    a.close()
                    b.close()
                    continue
                self.socks += [a, b]
            for x, y in ((a, b), (b, a)):
                threading.Thread(target=self._pipe, args=(x, y), daemon=True).start()

    @staticmethod
    def _pipe(x, y) -> None:
        with contextlib.suppress(OSError):
            while chunk := x.recv(65536):
                y.sendall(chunk)
        with contextlib.suppress(OSError):
            y.shutdown(socket.SHUT_WR)


class _Stream:
    def __init__(self, port: int, tok: str):
        self.status, self.ended_at = None, None
        self.conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        self.conn.request("GET", "/events?scope=all&lease=1", headers=_jar(oi_actor=tok))
        r = self.conn.getresponse()
        self.status = r.status
        threading.Thread(target=self._drain, args=(r,), daemon=True).start()

    def _drain(self, r) -> None:
        with contextlib.suppress(OSError, http.client.HTTPException):
            while r.readline():
                pass
        self.ended_at = time.monotonic()


@contextlib.contextmanager
def _fleet(cell_env: dict | None = None):
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        placement = root / "placement.json"
        placement.write_text(json.dumps({
            "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-11-26T10:00:00Z", "by": "fleet.py",
            "min_cell_proto": 1,
            "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "x", "role": "control", "state": "live"},
                      "s02": {"box": "b1", "epoch": 1, "relay": "y", "role": "data", "state": "live"}},
            "accounts": {f"onlyfans:{NOVA_A}": "s02", f"onlyfans:{NOVA_B}": "s02"}}))
        pub = actor_token.new_key(root / "keys")
        ctl = _Relay(root, "s01", "control", placement, {
            "OI_ACCOUNTS": "", "OI_CELL_COPY_KEYS": f"s02:{hashlib.sha256(KEY.encode()).hexdigest()}",
            "OI_CELL_ACTOR_KEY_FILE": str(root / "keys/actor_ed25519.pem")})
        link = _Link(ctl.port)
        cell = _Relay(root, "s02", "data", placement, {
            "OI_ACCOUNTS": f"onlyfans:{NOVA_A},onlyfans:{NOVA_B}", "OI_CELL_COPY_KEY": KEY,
            "OI_CELL_CONTROL_URL": f"http://127.0.0.1:{link.port}", "OI_CELL_ACTOR_PUBKEY": pub,
            **{k: v.format(root=root) for k, v in (cell_env or {}).items()}})
        try:
            yield ctl, cell, link, root
        finally:
            cell.stop()
            ctl.stop()
            with contextlib.suppress(Exception):
                link.cut()


def _forge(root: Path, claims: dict) -> str:
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key((root / "keys/actor_ed25519.pem").read_bytes(), password=None)
    payload = json.dumps(claims, separators=(",", ":"), sort_keys=True).encode()
    return f"{actor_token._b64(payload)}.{actor_token._b64(key.sign(payload))}"


def _read(cell: _Relay, tok: str, account: str = NOVA_A):
    st, _h, raw = _ask(cell.port, "GET", f"/admin/chats/recent?account_id={account}&limit=5", _jar(oi_actor=tok))
    return st, raw


def _key_read(cell: _Relay, key: str):
    st, _h, raw = _ask(cell.port, "GET", "/admin/accounts", {"Authorization": f"Bearer {key}"})
    return st, raw


def _synced(ctl: _Relay, cell: _Relay, limit: float = 10) -> float:
    gen = _q(ctl.db, "SELECT grant_gen FROM agency_copy_version")[0][0]
    return _wait(lambda: _q(cell.db, "SELECT grant_gen FROM cell_meta")[0][0] == gen, limit)


def _renew(ctl: _Relay, session: str) -> str:
    st, h, raw = _ask(ctl.port, "POST", "/auth/actor", _jar(chatterly_session=session))
    assert st == 200, (st, raw[:300])
    return _set_cookies(h)["oi_actor"]


def case_grant_age_cold_boot_revoke_partition_and_outage() -> None:
    with _fleet() as (ctl, cell, link, root):
        cell.start()
        now = int(time.time())
        cold = _forge(root, {"v": 1, "kind": "user", "id": 1, "eff_id": 1, "ro": False, "agency": "acme",
                             "iat": now, "exp": now + 600, "ggen": 0})
        assert _read(cell, cold) == (503, AGED), ("fresh Cell with no confirmed copy", _read(cell, cold))
        assert _key_read(cell, "oi_owner_unknown") == (503, AGED), "owner key on a fresh Cell"
        assert _ask(cell.port, "GET", "/livez")[0] == 200
        st, _h, raw = _ask(cell.port, "GET", f"/admin/chats/recent?account_id={NOVA_A}&limit=5")
        assert st == 401, ("no credential still meets the sign-in gate, not the age gate", st, raw[:120])

        ctl.start()
        link.heal()
        st, h, raw = _ask(ctl.port, "POST", "/auth/register", body={"username": "acmeowner", "password": "Owner-Pw-77"})
        assert st == 200, (st, raw[:300])
        owner, session = json.loads(raw)["user_id"], _set_cookies(h)["chatterly_session"]
        st, h, raw = _ask(ctl.port, "POST", "/auth/register", body={"username": "acmemaster", "password": "Master-Pw-77"})
        assert st == 200, (st, raw[:300])
        master_id, master_session = json.loads(raw)["user_id"], _set_cookies(h)["chatterly_session"]
        _q(ctl.db, "UPDATE users SET is_admin = 1 WHERE id = ?", (master_id,))
        _q(ctl.db, "INSERT INTO accounts (id, is_active_default) VALUES (?, 1), (?, 1)", (NOVA_A, NOVA_B))
        _q(ctl.db, "INSERT INTO user_accounts (user_id, account_id) VALUES (?, ?), (?, ?)",
           (owner, NOVA_A, owner, NOVA_B))
        st, _h, raw = _ask(ctl.port, "POST", "/admin/owner-tokens", _jar(chatterly_session=session),
                           {"name": "outage probe", "days": 365})
        assert st == 200, (st, raw[:300])
        key = json.loads(raw)["token"]
        _synced(ctl, cell)
        _wait(lambda: _read(cell, cold)[0] != 503, 10)
        tok = _renew(ctl, session)
        assert _read(cell, tok)[0] == 200 and _read(cell, tok, NOVA_B)[0] == 200, _read(cell, tok)
        assert _key_read(cell, key)[0] == 200, _key_read(cell, key)
        cl = json.loads(actor_token._unb64(tok.split(".")[0]))
        expired = _forge(root, {**cl, "iat_ms": (now - 2000) * 1000, "iat": now - 2000, "exp": now - 1100})
        st, raw = _read(cell, expired)
        assert (st, json.loads(raw)["detail"]["error"]) == (401, "actor_expired"), "expiry with a current copy: renew"

        path = f"/admin/users/{owner}/accounts/{NOVA_B}"
        body = {"admin_password": "cell-age-admin"}
        st, _h, raw = _ask(cell.port, "DELETE", path, _jar(oi_actor=tok), body)
        assert st == 403 and json.loads(raw)["detail"]["error"] == "agency_write_on_data_cell", (st, raw)
        st, _h, raw = _ask(ctl.port, "DELETE", path, {
            **_jar(chatterly_session=session), "X-Cell-Expect": "s02.1",
        }, body)
        assert st == 409 and json.loads(raw)["detail"]["error"] == "not_owner", (st, raw)
        streams = [_Stream(cell.port, tok) for _ in range(3)]
        assert all(s.status == 200 for s in streams), [s.status for s in streams]
        stop = threading.Event()
        late: list[_Stream] = []

        def _register_during_apply() -> None:
            while not stop.is_set():
                with contextlib.suppress(OSError, http.client.HTTPException):
                    late.append(_Stream(cell.port, tok))
                time.sleep(0.02)
        racers = [threading.Thread(target=_register_during_apply, daemon=True) for _ in range(4)]
        for r in racers:
            r.start()
        time.sleep(0.3)
        t0 = time.monotonic()
        st, _h, raw = _ask(ctl.port, "DELETE", path, _jar(chatterly_session=master_session), body)
        assert st == 200, (st, raw)
        assert _q(ctl.db, "SELECT 1 FROM user_accounts WHERE account_id = ?", (NOVA_B,)) == []
        _wait(lambda: _read(cell, tok)[0] == 401, 5)
        refused = time.monotonic() - t0
        assert refused <= 1.0, f"connected Cell refused the revoked token after {refused:.2f} s"
        _wait(lambda: all(s.ended_at for s in streams), 5)
        ended = max(s.ended_at for s in streams) - t0
        assert ended <= 1.0, f"open streams ended {ended:.2f} s after the revoke"
        time.sleep(0.5)
        stop.set()
        for r in racers:
            r.join(10)
        assert late, "no stream registered during the apply"
        _wait(lambda: all(s.ended_at or s.status != 200 for s in late), 5)
        print(f"[measured] revoke refused {refused:.2f} s, streams ended {ended:.2f} s, "
              f"{len(late)} racing registrations all ended or refused", flush=True)
        tok = _renew(ctl, session)
        assert _read(cell, tok, NOVA_B)[0] == 403, "revoked grant still readable"

        link.cut()
        t0 = time.monotonic()
        _q(ctl.db, "DELETE FROM user_accounts WHERE account_id = ?", (NOVA_A,))
        time.sleep(MAX_AGE / 4)
        assert _read(cell, tok)[0] == 200, ("partitioned Cell before its Grant age", _read(cell, tok))
        _wait(lambda: _read(cell, tok) == (503, AGED), MAX_AGE + 3)
        print(f"[measured] partitioned Cell refused after {time.monotonic() - t0:.1f} s (max {MAX_AGE})", flush=True)
        link.heal()
        _wait(lambda: _read(cell, tok)[0] == 401, MAX_AGE)
        _q(ctl.db, "INSERT INTO user_accounts (user_id, account_id) VALUES (?, ?)", (owner, NOVA_A))
        _synced(ctl, cell)
        tok = _renew(ctl, session)
        assert _read(cell, tok)[0] == 200

        stream = _Stream(cell.port, tok)
        assert stream.status == 200
        ctl.stop()
        t0 = time.monotonic()
        time.sleep(MAX_AGE / 4)
        assert _read(cell, tok)[0] == 200 and _key_read(cell, key)[0] == 200, "control down briefly: chatting goes on"
        assert stream.ended_at is None, "stream ended while the copy was still young"
        _wait(lambda: _key_read(cell, key) == (503, AGED), MAX_AGE + 3)
        _wait(lambda: stream.ended_at is not None, 3)
        assert _read(cell, tok) == (503, AGED) and _ask(cell.port, "GET", "/livez")[0] == 200
        assert "GRANT AGE EXCEEDED" in cell.text()
        print(f"[measured] control down: owner key 503 after {time.monotonic() - t0:.1f} s", flush=True)

        cell.stop()
        cell.start()
        assert _key_read(cell, key) == (503, AGED), "restart must count the age from the saved confirm, not boot"
        cell.stop()
        young = 40
        stamp = time.time() - 20
        _q(cell.db, "UPDATE cell_meta SET confirmed_at = ?",
           (datetime.fromtimestamp(stamp, timezone.utc).replace(tzinfo=None).isoformat(),))
        cell.env["OI_CELL_MAX_GRANT_AGE_S"] = str(young)
        cell.start()
        assert _key_read(cell, key)[0] == 200, "restart with a young saved confirm serves while control is down"
        _wait(lambda: _key_read(cell, key) == (503, AGED), young)
        off = time.time() - (stamp + young)
        assert -1.5 <= off <= 2.5, f"aged {off:+.1f} s from saved confirm + max, not from boot"
        print(f"[measured] restarted Cell aged {off:+.1f} s from saved confirmed_at + max", flush=True)
        ctl.start()
        _wait(lambda: _key_read(cell, key)[0] == 200, 20)
        assert _read(cell, tok)[0] == 200, "token with a current copy reads again"
        assert "control confirmed the Agency copy again" in cell.text()


def case_lapsed_send_permit_reads_go_on_writes_paused() -> None:
    with _fleet({"OI_CELL_SEND_PERMIT": "{root}/run/send_permit", "OI_CELL_INSTANCE": "b1:2"}) as (ctl, cell, link, root):
        ctl.start()
        link.heal()
        cell.start()
        st, h, raw = _ask(ctl.port, "POST", "/auth/register", body={"username": "acmeowner", "password": "Owner-Pw-77"})
        assert st == 200, (st, raw[:300])
        owner, session = json.loads(raw)["user_id"], _set_cookies(h)["chatterly_session"]
        _q(ctl.db, "INSERT INTO accounts (id, is_active_default) VALUES (?, 1)", (NOVA_A,))
        _q(ctl.db, "INSERT INTO user_accounts (user_id, account_id) VALUES (?, ?)", (owner, NOVA_A))
        _synced(ctl, cell)
        tok = _renew(ctl, session)
        _wait(lambda: _read(cell, tok)[0] == 200, 10)
        stream = _Stream(cell.port, tok)
        cl = json.loads(actor_token._unb64(tok.split(".")[0]))
        now = int(time.time())
        expired = _forge(root, {**cl, "iat_ms": (now - 2000) * 1000, "iat": now - 2000, "exp": now - 1100})
        like = lambda: _ask(cell.port, "POST", "/api/of/v2/messages/7/like",  # noqa: E731
                            {**_jar(oi_actor=tok), "X-Account-Id": NOVA_A})
        st, _h, raw = like()
        assert stream.status == 200 and (st, json.loads(raw)["detail"]["error"]) == (503, "writes_paused"), (st, raw)
        assert json.loads(_read(cell, expired)[1])["detail"]["error"] == "actor_expired", "expired Grant still refused"
        assert stream.ended_at is None, "lapsed permit ended the live stream"
        permit = root / "run/send_permit"
        permit.parent.mkdir()
        permit.write_text(json.dumps({"lease_id": 1, "box": "b1", "until": time.time() + 600}))
        st, _h, raw = like()
        assert b"writes_paused" not in raw, ("fresh permit still paused", st, raw[:200])
        print(f"[measured] lapsed permit: read 200, stream 200, like 503 writes_paused; fresh permit like {st}",
              flush=True)


def case_grant_check_in_process() -> None:
    import agency_copy
    saved = agency_copy._held
    try:
        actor_token.DATA = True
        claims = type("C", (), {"ggen": 5})()
        agency_copy._held = (time.time(), 5)
        assert actor_token.stream_refusal(claims) is None and not agency_copy.aged()
        agency_copy._held = (time.time(), 6)
        st = actor_token.stream_refusal(claims)
        assert st is not None and st.status_code == 401 and b"actor_stale" in st.body, "stream older than the copy"
        agency_copy._held = (time.time() - 10_000, 5)
        assert agency_copy.aged(), "aged copy"
        agency_copy._held = (None, None)
        assert agency_copy.aged(), "no confirmed copy is past the max"
    finally:
        agency_copy._held = saved
        actor_token.DATA = False



def case_aged_copy_refuses_health_to_a_presented_pass() -> None:
    import agency_copy
    from starlette.requests import Request
    saved = agency_copy._held

    def ask(path: str, cookie: str | None, bearer: str | None = None):
        headers = [(b"cookie", f"{actor_token.COOKIE}={cookie}".encode())] if cookie else []
        headers += [(b"authorization", f"Bearer {bearer}".encode())] if bearer else []
        qs = path.partition("?")[2].encode()
        return actor_token.aged_refusal(Request({"type": "http", "method": "GET", "path": path.partition("?")[0],
                                                 "query_string": qs, "headers": headers}))
    try:
        actor_token.DATA = True
        agency_copy._held = (time.time() - 10_000, 5)
        assert agency_copy.aged()
        assert ask("/health", None) is None, "a cookie-less probe stays open"
        assert ask("/livez", "x.y") is None
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        key = Ed25519PrivateKey.generate()
        actor_token._private, actor_token._public = key, key.public_key()
        assert ask("/health?all_accounts=1", None, actor_token.mint_call("health")) is None, \
            "Control's signed /health call refused on an aged copy"
        for bearer in ("oi_owner_unknown", "a.b.c"):
            got = ask("/health?all_accounts=1", None, bearer)
            assert got is not None and got.status_code == 503, (bearer, "a non-Control Bearer skipped the aged gate")
        got = ask("/health?all_accounts=1&cell=s02", "x.y")
        assert got is not None and got.status_code == 503 and b"grant_age_exceeded" in got.body, \
            "a pass on /health skipped the aged gate"
    finally:
        agency_copy._held = saved
        actor_token.DATA = False
        actor_token._private = actor_token._public = None


def case_control_gen_rides_out_a_lock_fails_closed_after_n_s_and_recovers() -> None:
    import agency_copy
    saved = agency_copy._control, agency_copy.CONTROL_GEN_FAIL_S, actor_token.ROLE, actor_token.DATA
    with tempfile.TemporaryDirectory() as d:
        path = f"{d}/control.db"
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE agency_copy_version (epoch INTEGER, version INTEGER, grant_gen INTEGER)")
            db.execute("INSERT INTO agency_copy_version VALUES (1, 1, 5)")

        def lock(seconds: float) -> None:
            with contextlib.closing(sqlite3.connect(path, isolation_level=None)) as db:
                db.execute("BEGIN EXCLUSIVE")
                time.sleep(seconds)
                db.execute("ROLLBACK")

        async def run() -> None:
            task = asyncio.create_task(agency_copy.watch_control_gen(path, tick_s=0.1))
            try:
                await asyncio.sleep(0.3)
                assert agency_copy.control_grant_gen() == 5 and not actor_token.moved(5)
                holder = threading.Thread(target=lock, args=(5.0,))
                holder.start()
                worst, closed, end = 0.0, False, time.monotonic() + 4.8
                while time.monotonic() < end:
                    t = time.perf_counter()
                    closed |= actor_token.moved(5)
                    worst = max(worst, time.perf_counter() - t)
                    await asyncio.sleep(0.05)
                assert time.monotonic() - agency_copy._control[0] > 4, "the lock never failed a read"
                holder.join()
                assert not closed, "a 5 s lock closed a stream"
                assert worst < 0.05, ("a stream tick waited on the lock", worst)
                agency_copy.CONTROL_GEN_FAIL_S = 1.0
                holder = threading.Thread(target=lock, args=(2.0,))
                holder.start()
                await asyncio.sleep(1.8)
                assert agency_copy.control_grant_gen() is None and actor_token.moved(5), "failure past N s stays open"
                holder.join()
                await asyncio.sleep(0.8)
                assert agency_copy.control_grant_gen() == 5 and not actor_token.moved(5), "no recovery"
            finally:
                task.cancel()
        try:
            actor_token.ROLE, actor_token.DATA = "control", False
            asyncio.run(run())
        finally:
            agency_copy._control, agency_copy.CONTROL_GEN_FAIL_S, actor_token.ROLE, actor_token.DATA = saved



def case_control_gen_reader_survives_an_unexpected_error() -> None:
    import agency_copy
    saved = agency_copy._control, agency_copy._read_grant_gen, actor_token.ROLE, actor_token.DATA
    calls = []

    def flaky(path: str) -> int:
        calls.append(path)
        if len(calls) == 2:
            raise RuntimeError("unexpected")
        return 5

    async def run() -> None:
        task = asyncio.create_task(agency_copy.watch_control_gen("x", tick_s=0.05))
        try:
            await asyncio.sleep(0.5)
            assert len(calls) > 3 and not task.done(), ("the reader died on an unexpected error", len(calls))
            assert agency_copy.control_grant_gen() == 5 and not actor_token.moved(5)
        finally:
            task.cancel()
    try:
        actor_token.ROLE, actor_token.DATA = "control", False
        agency_copy._read_grant_gen = flaky
        asyncio.run(run())
    finally:
        agency_copy._control, agency_copy._read_grant_gen, actor_token.ROLE, actor_token.DATA = saved


def case_control_gen_reader_logs_only_state_changes() -> None:
    import logging

    import agency_copy
    saved = agency_copy._control, agency_copy._read_grant_gen, agency_copy._control_failing
    lines: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda r: lines.append(r.getMessage())
    reads = iter([sqlite3.OperationalError("locked")] * 5 + [5, 5])

    def read(path: str) -> int:
        v = next(reads)
        if isinstance(v, Exception):
            raise v
        return v
    agency_copy.log.addHandler(handler)
    try:
        agency_copy._read_grant_gen = read
        for _ in range(5):
            agency_copy.read_control_gen("x")
        assert len(lines) == 1 and "unreadable" in lines[0], lines
        agency_copy.read_control_gen("x")
        agency_copy.read_control_gen("x")
        assert len(lines) == 2 and "readable again" in lines[1], lines
    finally:
        agency_copy.log.removeHandler(handler)
        agency_copy._control, agency_copy._read_grant_gen, agency_copy._control_failing = saved


def case_grant_gen_moves_on_split_default_and_restore_not_on_shift_edits() -> None:
    import agency_copy
    import actor_token
    saved = agency_copy._control, actor_token.ROLE, actor_token.DATA
    with tempfile.TemporaryDirectory() as t:
        path = f"{t}/c.db"
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE user_settings (user_id TEXT, tab TEXT, config_json TEXT, updated_at TEXT,"
                       " PRIMARY KEY (user_id, tab))")
            db.execute("CREATE TABLE shift_assignments (shift_id INTEGER, employee_id INTEGER, account_id TEXT)")
            db.execute("CREATE TABLE employees (id INTEGER PRIMARY KEY, display_name TEXT, is_active INTEGER,"
                       " user_id TEXT)")
        agency_copy.install(f"sqlite:///{path}", "control")

        def gen() -> int:
            with contextlib.closing(sqlite3.connect(path)) as db:
                return db.execute("SELECT grant_gen FROM agency_copy_version").fetchone()[0]

        def run(sql: str) -> int:
            g = gen()
            with contextlib.closing(sqlite3.connect(path)) as db, db:
                db.execute(sql)
            return gen() - g
        assert run("INSERT INTO user_settings VALUES ('u1', 'layout', '{}', '')") == 0
        assert run("INSERT INTO user_settings VALUES ('u1', 'split_inbox_default', '{}', '')") == 1
        assert run("UPDATE user_settings SET config_json = '{\"group_count\": 2}' WHERE tab = 'split_inbox_default'") == 1
        assert run("INSERT INTO user_settings VALUES ('u1', 'roles', '{}', '')") == 1
        assert run("INSERT INTO shift_assignments VALUES (1, 1, 'a1')") == 0, "a shift edit ended every pass"

        live = gen()
        with contextlib.closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE agency_copy_version SET grant_gen = 1")
        agency_copy.bump_epoch(path)
        try:
            actor_token.ROLE, actor_token.DATA = "control", False
            agency_copy.read_control_gen(path)
            for ggen in range(1, live + 1):
                assert actor_token.moved(ggen), f"pass from before the restore (ggen {ggen}) outlived it"
        finally:
            agency_copy._control, actor_token.ROLE, actor_token.DATA = saved

def case_cookie_stream_gen_is_taken_before_the_identity_load() -> None:
    import agency_copy
    import auth
    import chatter_identity_cache as ic
    import chatters
    from starlette.requests import Request
    from starlette.responses import Response
    saved = agency_copy._control, actor_token.ROLE, actor_token.DATA, auth._ACTOR, chatters.load_identity

    async def load(chatter_id: str):
        agency_copy._control = (time.monotonic(), 6)
        ident = chatters.ChatterIdentity(chatter_id, "ann", None, None, frozenset({"o1"}), frozenset({"a1"}))
        return ic.CachedIdentity(ident, None, None, datetime.utcnow(), frozenset())

    seen: dict = {}

    async def call_next(request):
        seen["gen"], seen["chatter"] = request.state.chatter_gen, chatters.get_request_chatter()
        return Response("ok")
    try:
        actor_token.ROLE, actor_token.DATA, auth._ACTOR = "control", False, actor_token
        agency_copy._control = (time.monotonic(), 5)
        chatters.load_identity = load
        ic.invalidate()
        cookie = f"{chatters.COOKIE_NAME}={chatters._make_cookie('c1')}".encode()
        def run(held: int | None, committed: int) -> None:
            agency_copy._control = (time.monotonic(), held)
            with _patched_grant_gen(committed):
                asyncio.run(chatters.chatter_session_middleware(Request({
                    "type": "http", "method": "GET", "path": "/events", "query_string": b"",
                    "headers": [(b"cookie", cookie)]}), call_next))

        run(5, 5)
        assert seen["chatter"] is not None and seen["gen"] == 5, seen
        assert actor_token.moved(seen["gen"]), "a removal during the identity load left the stream current"
        run(5, 6)
        agency_copy._control = (time.monotonic(), 6)
        assert not actor_token.moved(seen["gen"]), ("the poll reaching the gen the session was read at closed the stream", seen)
        agency_copy._control = (time.monotonic(), 7)
        assert actor_token.moved(seen["gen"]), "a change after the session was read left the stream current"
        run(None, 6)
        assert seen["gen"] is None, "Control session stream opened with its gen unreadable"
    finally:
        agency_copy._control, actor_token.ROLE, actor_token.DATA, auth._ACTOR, chatters.load_identity = saved
        ic.invalidate()


def case_pass_stream_ends_on_the_cells_held_gen_not_the_passes() -> None:
    import agency_copy
    import events
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from starlette.requests import Request
    saved = (agency_copy._held, agency_copy._control, actor_token.ROLE, actor_token.DATA, actor_token._private,
             actor_token._public, actor_token._agency)

    def request(tok: str) -> Request:
        return Request({"type": "http", "method": "GET", "path": "/events", "query_string": b"",
                        "headers": [(b"cookie", f"{actor_token.COOKIE}={tok}".encode())]})
    try:
        key = Ed25519PrivateKey.generate()
        actor_token._private, actor_token._public, actor_token._agency = key, key.public_key(), "acme"
        tok = actor_token.mint("chatter", "c1", ggen=5)
        actor_token.ROLE, actor_token.DATA = "data", True
        agency_copy._held = (time.time(), 3)
        req = request(tok)
        assert asyncio.run(actor_token.resolve(req)) is None
        assert req.state.grant_gen == 3, "pass stream keyed to the pass's gen, not the gen its reads were taken at"
        agency_copy._held = (time.time(), 4)
        stream = events.sse_stream(req, "all", actor=req.state.oi_actor, since_gen=req.state.grant_gen)
        try:
            asyncio.run(stream.__anext__())
            raise AssertionError("a revoke the lagging Cell applied after the stream opened left it open")
        except StopAsyncIteration:
            pass
        actor_token.ROLE, actor_token.DATA = "control", False
        agency_copy._control = (0.0, None)
        req = request(tok)
        with _patched_grant_gen(5):
            assert asyncio.run(actor_token.resolve(req)) is None
        assert req.state.grant_gen is None, "Control pass stream opened with its gen unreadable"
    finally:
        (agency_copy._held, agency_copy._control, actor_token.ROLE, actor_token.DATA, actor_token._private,
         actor_token._public, actor_token._agency) = saved


def _control_stream_frames(after_open_gen: int | None) -> tuple[list[bytes], float | None]:
    import agency_copy
    import events
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from starlette.requests import Request
    saved = (agency_copy._control, actor_token.ROLE, actor_token.DATA, actor_token._private, actor_token._public,
             actor_token._agency)

    async def receive():
        await asyncio.sleep(3600)

    async def run() -> tuple[list[bytes], float | None]:
        tok = actor_token.mint("chatter", "c1", ggen=5)
        req = Request({"type": "http", "method": "GET", "path": "/events", "query_string": b"",
                       "headers": [(b"cookie", f"{actor_token.COOKIE}={tok}".encode())]}, receive)
        agency_copy._control = (time.monotonic(), 4)
        assert await actor_token.resolve(req) is None
        agency_copy._control = (time.monotonic(), 5)
        stream = events.sse_stream(req, "all", accounts=frozenset(), agencies=frozenset({"o1"}),
                                   actor=req.state.oi_actor, since_gen=req.state.grant_gen)
        frames: list[bytes] = []
        try:
            for _ in range(2):
                frames.append(await anext(stream))
            if after_open_gen is None:
                return frames, None
            agency_copy._control = (time.monotonic(), after_open_gen)
            t0 = time.monotonic()
            with contextlib.suppress(StopAsyncIteration):
                while time.monotonic() - t0 < 5:
                    await asyncio.wait_for(anext(stream), 5)
            return frames, time.monotonic() - t0
        except StopAsyncIteration:
            return frames, None
        finally:
            await stream.aclose()
    try:
        key = Ed25519PrivateKey.generate()
        actor_token._private, actor_token._public, actor_token._agency = key, key.public_key(), "acme"
        actor_token.ROLE, actor_token.DATA = "control", False
        with _patched_grant_gen(5):
            return asyncio.run(run())
    finally:
        (agency_copy._control, actor_token.ROLE, actor_token.DATA, actor_token._private, actor_token._public,
         actor_token._agency) = saved


def case_control_pass_stream_survives_the_poll_catching_up() -> None:
    frames, _ = _control_stream_frames(None)
    assert len(frames) == 2, ("the poll reaching the gen the pass was checked at closed the new stream", frames)


def case_control_pass_stream_ends_on_a_change_after_it_opened() -> None:
    frames, took = _control_stream_frames(6)
    assert len(frames) == 2 and took is not None, frames
    assert took < 2.5, f"Control stream outlived a grant change by {took:.1f} s"


@contextlib.contextmanager
def _patched_grant_gen(gen: int):
    async def read(_s):
        return gen
    saved = actor_token.grant_gen
    actor_token.grant_gen = read
    try:
        yield
    finally:
        actor_token.grant_gen = saved

_harness.run()
