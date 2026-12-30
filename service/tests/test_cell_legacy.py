from __future__ import annotations

import _harness
import _relay_boot

import contextlib  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from pathlib import Path  # noqa: E402

import actor_token  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]

NOVA_A, NOVA_B, CANARY = "900000000000001011", "900000000000001012", "900000000000001013"
SHARE = "legacy-share-token-0123456789"
FRONT = {"X-Cell-Expect": "s00.1"}


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _boot(root: Path, sid: str, extra: dict, port: int, service: Path = SERVICE):
    work = root / sid
    (work / "home").mkdir(parents=True, exist_ok=True)
    db = work / "relay.db"
    _relay_boot.seed_db(db)
    env = _relay_boot.inherit_env({
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work / "home"), "TMPDIR": str(work),
        "CHATTERLY_TEST_MODE": "1", "SHARE_TOKEN": "", "ALLOW_ANONYMOUS_ADMIN": "0",
        "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
        "SESSION_SECRET": "cell-legacy-session", "CHATTER_SESSION_SECRET": "cell-legacy-chatter",
        "ADMIN_PASSWORD": "cell-legacy-admin", "VAPID_KEY_FILE": str(work / "vapid.pem"), **extra,
    })
    log = open(work / "relay.log", "ab")
    return subprocess.Popen(["nice", "-n", "10", sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=service, env={k: v for k, v in env.items() if v != ""} | {"SHARE_TOKEN": env["SHARE_TOKEN"]},
                            stdout=log, stderr=subprocess.STDOUT), log


def _set_cookies(h) -> dict[str, str]:
    out = {}
    for v in h.get_all("set-cookie") or []:
        name, _, rest = v.partition("=")
        out[name] = rest.split(";", 1)[0]
    return out


def _jar(**c: str) -> dict:
    return {"Cookie": "; ".join(f"{k}={v}" for k, v in c.items() if v)}


def _ask_h(port: int, method: str, path: str, headers: dict | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={**({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _form(port: int, path: str, headers: dict, fields: dict):
    boundary = "cell-legacy-boundary"
    data = "".join(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                   for k, v in fields.items()) + f"--{boundary}--\r\n"
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data.encode(), method="POST",
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}", **headers})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def _err(raw: bytes):
    try:
        d = json.loads(raw).get("detail")
    except (ValueError, AttributeError):
        return raw[:120].decode(errors="replace")
    return d.get("error") if isinstance(d, dict) else d


def _renew(ctl: int, cookies: dict) -> str:
    st, h, raw = _ask_h(ctl, "POST", "/auth/actor", _jar(**cookies))
    assert st == 200, (st, raw[:300])
    return _set_cookies(h)["oi_actor"]


def _backup(src: str, dst: str) -> None:
    with contextlib.closing(sqlite3.connect(src, timeout=30)) as a, contextlib.closing(sqlite3.connect(dst)) as b:
        a.backup(b)


def _placement(root: Path) -> Path:
    p = root / "placement.json"
    p.write_text(json.dumps({
        "schema": 1, "agency": "acme", "generation": 2, "written_at": "2026-11-29T10:00:00Z", "by": "fleet.py",
        "min_cell_proto": 1,
        "cells": {"s00": {"box": "b01", "epoch": 1, "relay": "x", "role": "data", "state": "live", "legacy": True},
                  "s01": {"box": "b01", "epoch": 1, "relay": "y", "role": "control", "state": "live"},
                  "s02": {"box": "b01", "epoch": 1, "relay": "z", "role": "data", "state": "live"}},
        "accounts": {f"onlyfans:{NOVA_A}": "s00", f"onlyfans:{NOVA_B}": "s00", f"onlyfans:{CANARY}": "s02"}}))
    return p


def _legacy_env(pub: str, **over: str) -> dict:
    return {"OI_LEGACY_CELL": "acme", "OI_CELL_ID": "s00", "OI_EPOCH": "1",
            "OI_ACCOUNTS": f"onlyfans:{NOVA_A},onlyfans:{NOVA_B}", "OI_CELL_ACTOR_PUBKEY": pub,
            "SHARE_TOKEN": SHARE, **over}


def _live(proc, port: int, log: Path) -> None:
    deadline = time.monotonic() + 240
    while True:
        assert proc.poll() is None, log.read_text()[-3000:]
        with contextlib.suppress(OSError):
            if _ask_h(port, "GET", "/livez")[0] == 200:
                return
        assert time.monotonic() < deadline, "relay never answered /livez"
        time.sleep(0.03)


def _stop(proc, log) -> None:
    proc.terminate()
    try:
        proc.wait(30)
    except Exception:
        proc.kill()
        proc.wait()
    log.close()


@contextlib.contextmanager
def _pair():
    from deploy.fleet.tests.cells_read_only import LoopProxy, bind_proxy, seed_session
    from deploy.fleet.tests.env_unset_check import head_tree
    from slop.lib.of_wire import FakeOF

    with tempfile.TemporaryDirectory() as t, contextlib.ExitStack() as stack:
        root = Path(t)
        head_tree(root)
        service = root / "service"
        fake = stack.enter_context(FakeOF(latency_s=0.0))
        proxy = LoopProxy()
        stack.callback(proxy.close)
        bind_proxy(service, proxy, NOVA_A)
        seed_session(service, NOVA_A)
        placement = _placement(root)
        pub = actor_token.new_key(root / "keys")
        ports = {"s00": _port(), "s01": _port()}
        procs = {}
        try:
            procs["s00"] = _boot(root, "s00", _legacy_env(pub, OF_API_ORIGIN=fake.origin), ports["s00"], service)
            _live(procs["s00"][0], ports["s00"], root / "s00/relay.log")
            seed = _seed(ports["s00"], str(root / "s00/relay.db"))
            (root / "s01").mkdir()
            _backup(str(root / "s00/relay.db"), str(root / "s01/relay.db"))
            procs["s01"] = _boot(root, "s01", {
                "OI_CELL_MAP": str(placement), "OI_CELL_ID": "s01", "OI_CELL_ROLE": "control", "OI_EPOCH": "1", "OI_CELL_ACTOR_KEY_FILE": str(root / "keys/actor_ed25519.pem"),
                "OI_CELL_COPY_KEYS": f"s02:{hashlib.sha256(b'unused-copy-key-0123456789').hexdigest()}",
                "OF_API_ORIGIN": fake.origin}, ports["s01"], service)
            _live(procs["s01"][0], ports["s01"], root / "s01/relay.log")
            yield ports, root, seed, fake
        finally:
            for p, log in procs.values():
                _stop(p, log)


def _seed(port: int, db: str) -> dict:
    st, h, raw = _ask_h(port, "POST", "/auth/register", body={"username": "acmeowner", "password": "Owner-Pw-77"})
    assert st == 200, (st, raw[:300])
    owner, session = json.loads(raw)["user_id"], _set_cookies(h)["chatterly_session"]
    with contextlib.closing(sqlite3.connect(db, timeout=30)) as c, c:
        c.executemany("INSERT INTO accounts (id, is_active_default) VALUES (?, 1)", [(NOVA_A,), (NOVA_B,), (CANARY,)])
        c.executemany("INSERT INTO user_accounts (user_id, account_id) VALUES (?, ?)",
                      [(owner, NOVA_A), (owner, NOVA_B), (owner, CANARY)])
    st, _h, raw = _ask_h(port, "POST", "/admin/chatters/invite", _jar(chatterly_session=session))
    assert st == 200, (st, raw[:300])
    st, h, raw = _ask_h(port, "POST", f"/chatter/register?token={json.loads(raw)['token']}",
                        body={"username": "ann", "password": "Chatter-Pw-77"})
    assert st == 200, (st, raw[:300])
    chatter_id, chatter = json.loads(raw)["chatter_id"], _set_cookies(h)["chatterly_chatter_session"]
    st, _h, raw = _ask_h(port, "PUT", f"/admin/chatters/{chatter_id}/account-access",
                         _jar(chatterly_session=session), {"account_ids": [NOVA_A, CANARY]})
    assert st == 200, (st, raw[:300])
    return {"owner": owner, "session": session, "chatter_id": chatter_id, "chatter": chatter}


def _recent(port: int, account: str | None, headers: dict):
    q = f"account_id={account}&" if account else ""
    st, _h, raw = _ask_h(port, "GET", f"/admin/chats/recent?{q}limit=5", headers)
    return st, (_err(raw) if st != 200 else json.loads(raw))


@_harness.fleet_only
def case_old_relay_answers_as_legacy_cell_only_through_the_front_door() -> None:
    with _pair() as (port, root, seed, fake):
        old, ctl = port["s00"], port["s01"]
        session = _jar(chatterly_session=seed["session"])
        assert _recent(old, NOVA_A, session)[0] == 200, "direct agency-site session read must stay as main"
        assert _recent(old, CANARY, session)[0] == 200, "direct reads are not narrowed to OI_ACCOUNTS"

        st, _h, raw = _ask_h(old, "POST", "/admin/owner-tokens", session, {"name": "legacy-test"})
        assert st == 200, (st, raw[:300])
        bearer = {"Authorization": "Bearer " + json.loads(raw)["token"]}
        st, h, raw = _ask_h(old, "GET", f"/admin/chats/recent?account_id={NOVA_A}", {**FRONT, **bearer})
        assert (st, _err(raw), h["cache-control"]) == (401, "actor_missing", "no-store")
        tok = _renew(ctl, {"chatterly_session": seed["session"]})
        assert _recent(old, NOVA_A, {**FRONT, **session}) == (401, "actor_missing"), \
            "front door must not honour the Control host's session cookie on the old relay"
        st, got = _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=tok)})
        assert st == 200, (st, got)
        assert _recent(old, CANARY, {**FRONT, **_jar(oi_actor=tok)}) == (409, "not_owner")
        assert _recent(old, NOVA_A, {"X-Cell-Expect": "s00.2", **_jar(oi_actor=tok)}) == (409, "not_owner")
        st, got = _recent(old, None, {**FRONT, **_jar(oi_actor=tok)})
        assert st == 200 and got["partial"] == [f"onlyfans:{NOVA_B}"], got
        st, _h, raw = _ask_h(old, "GET", "/admin/accounts", {**FRONT, **_jar(oi_actor=tok)})
        assert st == 200, (st, raw[:300])
        assert {a["id"] for a in json.loads(raw)["accounts"]} <= {NOVA_A, NOVA_B}, raw[:400]
        assert _recent(old, NOVA_A, _jar(oi_actor=tok))[0] == 401, "oi_actor alone off the front door is no principal"
        assert _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor="junk.junk")})[0] == 401, "forged header + junk token"
        st, _h, raw = _ask_h(old, "PUT", f"/admin/chatters/{seed['chatter_id']}/account-access",
                             {**FRONT, **_jar(oi_actor=tok)}, {"account_ids": [NOVA_A]})
        assert (st, _err(raw)) == (403, "agency_write_on_data_cell"), (st, raw[:300])

        ctok = _renew(ctl, {"chatterly_chatter_session": seed["chatter"]})
        assert _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=ctok)})[0] == 200
        assert _recent(old, NOVA_B, {**FRONT, **_jar(oi_actor=ctok)})[0] == 403, "restricted chatter scope lost"
        got = _recent(old, CANARY, {**FRONT, **_jar(oi_actor=ctok)})
        assert got in ((409, "not_owner"), (403, "not your account")), got
        st, _h, raw = _ask_h(ctl, "GET", "/auth/cells", _jar(oi_actor=ctok))
        got = json.loads(raw)
        assert st == 200 and got["cells"] == ["s00", "s02"], (st, raw[:300])
        assert {(a["account_id"], a["cell"]) for a in got["accounts"]} == {(NOVA_A, "s00"), (CANARY, "s02")}, got
        assert _recent(old, CANARY, _jar(chatterly_chatter_session=seed["chatter"]))[0] == 200, "direct chatter as main"
        st, _h, raw = _ask_h(ctl, "PUT", f"/admin/chatters/{seed['chatter_id']}/account-access",
                             session, {"account_ids": [CANARY]})
        assert st == 200, (st, raw[:300])
        renewed = _renew(ctl, {"chatterly_chatter_session": seed["chatter"]})
        assert _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=renewed)}) == (401, "actor_stale"), "no legacy Creator left: refused"

        import send_ops
        for suffix, kind, body in (("", "composer", {"text": "test"}), (
                "/scheduled", "native_schedule", {"text": "test", "scheduled_date": "2030-01-01T00:00:00Z"})):
            path = f"/api/of/v2/chats/42/messages{suffix}?account_id={NOVA_A}"
            headers = {**FRONT, **_jar(oi_actor=tok)}
            st, _h, raw = _ask_h(old, "POST", path, headers, body)
            assert (st, _err(raw)) == (409, "no_anchor"), (kind, st, raw[:300])

            anchor = "legacy-retry"
            op = send_ops.op_id("onlyfans", NOVA_A, kind, "42", anchor)
            with contextlib.closing(sqlite3.connect(root / "s00/relay.db", timeout=30)) as db, db:
                db.execute(send_ops.DDL)
                db.execute("INSERT INTO send_ops (account, op_id, kind, target, digest, state, created_at, updated_at)"
                           " VALUES (?, ?, ?, '42', 'other-body', 'sent', 'now', 'now')", (NOVA_A, op, kind))
            st, _h, raw = _ask_h(old, "POST", path, {**headers, "X-Op-Id": anchor}, body)
            assert (st, _err(raw)) == (409, "op_conflict"), (kind, st, raw[:300])

        path = f"/api/of/v2/messages/queue?account_id={NOVA_A}"
        body = {"text": "test", "user_ids": [42]}
        st, _h, raw = _ask_h(old, "POST", path, headers, body)
        assert (st, _err(raw)) == (409, "no_anchor"), (st, raw[:300])

        mass_op = send_ops.op_id("onlyfans", NOVA_A, "manual_mass_send", "mass", anchor)
        headers = {**headers, "X-Op-Id": anchor}
        st, _h, first = _ask_h(old, "POST", path, headers, body)
        assert st == 200, (st, first[:300])
        st, _h, again = _ask_h(old, "POST", path, headers, body)
        assert st == 200 and again == first, (st, again[:300])
        with contextlib.closing(sqlite3.connect(root / "s00/relay.db", timeout=30)) as db:
            rows = db.execute("SELECT state, attempts FROM send_ops WHERE account=? AND op_id=?",
                              (NOVA_A, mass_op)).fetchall()
        assert rows == [("sent", 1)], rows
        assert sum(c["route"] == "POST /api2/v2/messages/queue" for c in fake.calls) == 1, fake.calls

        def publish(h, method, u, uid, route, raw):
            if method != "PUT" or not u.path.startswith("/api2/v2/schedules/"):
                return False
            h._record(uid, route, 200, {"success": True})
            return True
        fake.extra_routes.append(publish)
        path = f"/api/of/v2/schedules/43/publish?account_id={NOVA_A}"
        for _ in range(2):
            st, _h, raw = _ask_h(old, "PUT", path, {**FRONT, **_jar(oi_actor=tok)})
            assert st == 200 and json.loads(raw) == {"success": True}, (st, raw[:300])
        assert sum(c["path"] == "/api2/v2/schedules/43/publish" for c in fake.calls) == 1, fake.calls

        vault = f"/api/of/v2/vault/upload/batch?account_id={NOVA_A}"
        before = len(fake.calls)
        st, _h, raw = _form(old, vault, {**FRONT, **_jar(oi_actor=tok)}, {"fan_username": "u42", "fan_id": "42"})
        assert (st, _err(raw)) == (409, "no_anchor"), (st, raw[:300])
        assert len(fake.calls) == before, fake.calls[before:]
        st, _h, raw = _form(old, vault, {**FRONT, **_jar(oi_actor=tok)}, {})
        assert (st, _err(raw)) == (400, "no files and no drive links"), (st, raw[:300])
        for run_id, fan in ((f"{NOVA_A}-20261130T120000-aaaaaa", 42), (f"{NOVA_A}-20261130T120000-bbbbbb", None)):
            (root / "service/vault_spool" / run_id).mkdir(parents=True)
            (root / "service/vault_spool" / run_id / "run.json").write_text(
                json.dumps({"run_id": run_id, "account_id": NOVA_A, "status": "running", "fan_id": fan}))
            st, _h, raw = _form(old, f"/api/of/v2/vault/upload/batch/append?account_id={NOVA_A}",
                                {**FRONT, **_jar(oi_actor=tok)}, {"run_id": run_id, "last": "true"})
            got = (st, _err(raw)) if fan else (st, json.loads(raw)["closed"])
            assert got == ((409, "no_anchor") if fan else (200, False)), (fan, st, raw[:300])

        sched = f"/api/of/v2/scheduled-sends?account_id={NOVA_A}"
        for _ in range(2):
            st, _h, raw = _ask_h(old, "POST", sched, {**FRONT, **_jar(oi_actor=tok), "X-Op-Id": "near-1"},
                                 {"fan_id": 42, "run_at": "2030-01-01T00:00:00Z", "text": "test"})
            assert (st, _err(raw)) == (409, "no_anchor"), (st, raw[:300])
        with contextlib.closing(sqlite3.connect(root / "s00/relay.db", timeout=30)) as db:
            jobs = db.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE kind='scheduled_send'").fetchone()[0]
        assert jobs == 0, jobs

        publish_op = send_ops.op_id("onlyfans", NOVA_A, "publish_now", "42", "42")
        with contextlib.closing(sqlite3.connect(root / "s00/relay.db", timeout=30)) as db, db:
            db.execute("INSERT INTO send_ops (account, op_id, kind, target, digest, state, result, created_at, updated_at)"
                       " VALUES (?, ?, 'publish_now', '42', ?, 'sent', ?, 'now', 'now')",
                       (NOVA_A, publish_op, send_ops.digest({"schedule_id": "42"}), '{"success":true}'))
        path = f"/api/of/v2/schedules/42/publish?account_id={NOVA_A}"
        st, _h, raw = _ask_h(old, "PUT", path, {**FRONT, **_jar(oi_actor=tok)})
        assert st == 200 and json.loads(raw) == {"success": True}, (st, raw[:300])

        placement = root / "placement.json"
        missing = placement.with_suffix(".absent")
        placement.rename(missing)
        try:
            chatter_headers = _jar(chatterly_chatter_session=seed["chatter"])
            for invalid in (None, "[]", '{"accounts":{"onlyfans:42":[]},"cells":{}}'):
                if invalid is not None:
                    placement.write_text(invalid)
                for method, path in (("POST", "/auth/actor"), ("GET", "/auth/cells")):
                    st, _h, raw = _ask_h(ctl, method, path, chatter_headers)
                    assert (st, _err(raw)) == (503, "placement_unreadable"), (invalid, path, st, raw[:300])
        finally:
            missing.replace(placement)

        with contextlib.closing(sqlite3.connect(root / "s01/relay.db", timeout=30)) as db, db:
            db.execute("DELETE FROM user_accounts WHERE user_id=? AND account_id=?", (seed["owner"], NOVA_B))
        cut = _renew(ctl, {"chatterly_session": seed["session"]})
        assert _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=cut)})[0] == 200
        assert _recent(old, NOVA_B, {**FRONT, **_jar(oi_actor=cut)})[0] == 403, "grant revoked on Control stays live"

        key = root / "keys/actor_ed25519.pem"
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        from unittest.mock import patch
        with patch.object(actor_token, "_agency", "acme"), patch.object(
                actor_token, "_private", load_pem_private_key(key.read_bytes(), password=None)):
            expires = int(time.time()) + 5
            short = actor_token.mint("user", seed["owner"], ggen=0, until=expires, accounts=frozenset({NOVA_A}))
        req = urllib.request.Request(f"http://127.0.0.1:{old}/events?lease=1",
                                     headers={**FRONT, **_jar(oi_actor=short)})
        with urllib.request.urlopen(req, timeout=10) as stream:
            assert stream.status == 200
            assert b"connected" in stream.read()
        assert time.time() >= expires


@_harness.fleet_only
def case_removed_chatter_loses_a_legacy_cell_within_the_short_pass() -> None:
    with _pair() as (port, root, seed, fake):
        old, ctl = port["s00"], port["s01"]
        session = _jar(chatterly_session=seed["session"])
        ctok = _renew(ctl, {"chatterly_chatter_session": seed["chatter"]})
        cl = json.loads(actor_token._unb64(ctok.split(".")[0]))
        assert cl["accounts"] == [NOVA_A], cl
        assert cl["exp"] - cl["iat"] <= actor_token.LEGACY_TTL_S == 900, \
            ("a legacy Cell never sees Control's grant_gen, so its pass must stay short", cl["exp"] - cl["iat"])
        owner = json.loads(actor_token._unb64(_renew(ctl, {"chatterly_session": seed["session"]}).split(".")[0]))
        assert owner["exp"] - owner["iat"] <= actor_token.LEGACY_TTL_S, owner
        got = _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=ctok)})
        assert got[0] == 200, ("live pass", got)

        emp = [r[0] for r in sqlite3.connect(root / "s01/relay.db").execute(
            "SELECT id FROM employees WHERE chatter_id = ? AND user_id = ?", (seed["chatter_id"], seed["owner"]))]
        assert len(emp) == 1, emp
        st, _h, raw = _ask_h(ctl, "DELETE", f"/admin/employees/{emp[0]}?remove=true", session)
        assert st == 200, (st, raw[:300])
        st, _h, raw = _ask_h(ctl, "POST", "/auth/actor", _jar(chatterly_chatter_session=seed["chatter"]))
        assert st == 401, ("removed chatter renewed a pass", st, raw[:200])

        key = root / "keys/actor_ed25519.pem"
        from cryptography.hazmat.primitives.serialization import load_pem_private_key
        from unittest.mock import patch
        with patch.object(actor_token, "_agency", "acme"), patch.object(
                actor_token, "_private", load_pem_private_key(key.read_bytes(), password=None)):
            short = actor_token.mint("chatter", seed["chatter_id"], ggen=0, until=int(time.time()) + 2,
                                     accounts=frozenset({NOVA_A}))
            day = actor_token.mint("chatter", seed["chatter_id"], ggen=0, accounts=frozenset())
        assert json.loads(actor_token._unb64(day.split(".")[0]))["exp"] - int(time.time()) > 3600, \
            "a pass with no legacy Creator keeps the full day"
        seen = {}
        for path in ("/admin/accounts", "/admin/chatters", "/admin/chats/recent?limit=5", "/admin/vault/categories", "/events"):
            st, _h, raw = _ask_h(old, "GET", path, {**FRONT, **_jar(oi_actor=day)})
            seen[path] = (st, raw)
        assert all(st == 401 and str(_err(raw)).startswith("actor_") for st, raw in seen.values()), \
            ("a day pass with no legacy Creator answered on the legacy Cell", seen)
        got = _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=short)})
        assert got[0] == 200, ("short pass", got)
        time.sleep(3)
        got = _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=short)})
        assert got[0] == 401 and str(got[1]).startswith("actor_"), ("expired legacy pass still read", got)


def _refuses(env: dict, why: str) -> None:
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        p, log = _boot(root, "s00", env, _port())
        try:
            assert p.wait(120) != 0
        finally:
            log.close()
        assert why in (root / "s00/relay.log").read_text(), (root / "s00/relay.log").read_text()[-1500:]


def case_legacy_cell_refuses_an_incomplete_or_mixed_env() -> None:
    pub = actor_token.new_key(Path(tempfile.mkdtemp()) / "keys")
    _refuses(_legacy_env(pub, OI_ACCOUNTS=""), "OI_LEGACY_CELL needs OI_ACCOUNTS")
    _refuses(_legacy_env(pub, OI_CELL_ACTOR_PUBKEY=""), "OI_LEGACY_CELL needs OI_CELL_ACTOR_PUBKEY")
    with tempfile.TemporaryDirectory() as t:
        _refuses({**_legacy_env(pub), "OI_CELL_ROLE": "data", "OI_CELL_MAP": str(_placement(Path(t)))},
                 "OI_LEGACY_CELL and OI_CELL_MAP are exclusive")
    _refuses({**_legacy_env(pub), "OI_CELL_ROLE": "data"}, "a legacy Cell takes no OI_CELL_ROLE")


_harness.run()
