from __future__ import annotations

import _harness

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


def _boot(root: Path, sid: str, extra: dict, port: int):
    work = root / sid
    (work / "home").mkdir(parents=True, exist_ok=True)
    db = work / "relay.db"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work / "home"), "TMPDIR": str(work),
           "CHATTERLY_TEST_MODE": "1", "SHARE_TOKEN": "", "ALLOW_ANONYMOUS_ADMIN": "0",
           "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
           "SESSION_SECRET": "cell-legacy-session", "CHATTER_SESSION_SECRET": "cell-legacy-chatter",
           "ADMIN_PASSWORD": "cell-legacy-admin", "VAPID_KEY_FILE": str(work / "vapid.pem"), **extra}
    log = open(work / "relay.log", "ab")
    return subprocess.Popen(["nice", "-n", "10", sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=SERVICE, env={k: v for k, v in env.items() if v != ""} | {"SHARE_TOKEN": env["SHARE_TOKEN"]},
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
        time.sleep(0.5)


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
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        placement = _placement(root)
        pub = actor_token.new_key(root / "keys")
        ports = {"s00": _port(), "s01": _port()}
        procs = {}
        try:
            procs["s00"] = _boot(root, "s00", _legacy_env(pub), ports["s00"])
            _live(procs["s00"][0], ports["s00"], root / "s00/relay.log")
            seed = _seed(ports["s00"], str(root / "s00/relay.db"))
            (root / "s01").mkdir()
            _backup(str(root / "s00/relay.db"), str(root / "s01/relay.db"))
            procs["s01"] = _boot(root, "s01", {
                "OI_CELL_MAP": str(placement), "OI_CELL_ID": "s01", "OI_CELL_ROLE": "control", "OI_EPOCH": "1", "OI_CELL_ACTOR_KEY_FILE": str(root / "keys/actor_ed25519.pem"),
                "OI_CELL_COPY_KEYS": f"s02:{hashlib.sha256(b'unused-copy-key-0123456789').hexdigest()}"}, ports["s01"])
            _live(procs["s01"][0], ports["s01"], root / "s01/relay.log")
            yield ports, root, seed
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


def case_old_relay_answers_as_legacy_cell_only_through_the_front_door() -> None:
    with _pair() as (port, root, seed):
        old, ctl = port["s00"], port["s01"]
        session = _jar(chatterly_session=seed["session"])
        assert _recent(old, NOVA_A, session)[0] == 200, "direct agency-site session read must stay as main"
        assert _recent(old, CANARY, session)[0] == 200, "direct reads are not narrowed to OI_ACCOUNTS"

        tok = _renew(ctl, {"chatterly_session": seed["session"]})
        assert _recent(old, NOVA_A, {**FRONT, **session}) == (401, "actor_missing"), \
            "front door must not honour the Control host's session cookie on the old relay"
        st, got = _recent(old, NOVA_A, {**FRONT, **_jar(oi_actor=tok)})
        assert st == 200, (st, got)
        assert _recent(old, CANARY, {**FRONT, **_jar(oi_actor=tok)}) == (409, "not_owner")
        assert _recent(old, NOVA_A, {"X-Cell-Expect": "s00.2", **_jar(oi_actor=tok)}) == (409, "not_owner")
        st, got = _recent(old, None, {**FRONT, **_jar(oi_actor=tok)})
        assert st == 200 and got["partial"] == sorted([f"onlyfans:{NOVA_A}", f"onlyfans:{NOVA_B}"]), got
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
        assert _recent(old, NOVA_A, _jar(chatterly_chatter_session=seed["chatter"]))[0] == 200, "direct chatter as main"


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
