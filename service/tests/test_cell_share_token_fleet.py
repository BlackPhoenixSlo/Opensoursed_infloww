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

SERVICE = Path(__file__).resolve().parents[1]
NOVA_A = "900539700124344320"
KEY = "cell-s02-copy-credential-0123456789abcdef"
HANDOFF_KEY = "fleet-operator-handoff-credential-0123456789"
SHARE = "control-share-token-xyz"
OWNER_PW = "Plaintext-Owner-Pw-77"

FLEET_ROUTES = {
    "GET /fleet/agency-copy": "caller(authorization)",
    "POST /fleet/notices": "caller(authorization)",
    "POST /fleet/reservations": "caller(authorization)",
    "POST /fleet/reservations/takeover": "caller(authorization)",
    "POST /fleet/accounts/left": "caller(authorization)",
    "POST /fleet/leak-watches/drop": "caller(authorization)",
    "POST /fleet/proxy-bindings": "caller(authorization)",
    "POST /fleet/public-keys": "_asker(body, authorization)",
    "POST /fleet/public-keys/release": "_asker(body, authorization)",
    "POST /fleet/s4s/sync": "_cell_or_403(authorization)",
    "POST /fleet/s4s/claim": "_cell_or_403(authorization)",
    "GET /fleet/s4s/slots/{slot_id}/media/{vault_media_id}": "_cell_or_403(authorization)",
    "POST /fleet/creator-names": "caller(authorization)",
    "POST /fleet/push/prune": "caller(authorization)",
    "GET /fleet/public-keys/held": "actor_token.call_ok(authorization, AUD)",
    "GET /fleet/vault-stills/{account_id}/{media_id}": "actor_token.call_ok(authorization, VAULT_AUD)",
    "GET /fleet/s4s/stills/{account_id}/{vault_media_id}": "actor_token.call_ok(authorization, STILL_AUD)",
    "GET /fleet/s4s/media/{account_id}/{vault_media_id}": "actor_token.call_ok(authorization, MEDIA_AUD)",
    "GET /fleet/leak-creators": "_caller_ok(authorization)",
    "GET /fleet/leak-creators/{account_id}": "_caller_ok(authorization)",
    "GET /fleet/system-diagnostics": "actor_token.call_ok(request.headers.get(\"authorization\"), audience)",
}
DATA_CELL_ROUTES = {"GET /fleet/public-keys/held", "GET /fleet/vault-stills/{account_id}/{media_id}",
                    "GET /fleet/s4s/stills/{account_id}/{vault_media_id}",
                    "GET /fleet/s4s/media/{account_id}/{vault_media_id}",
                    "GET /fleet/leak-creators", "GET /fleet/leak-creators/{account_id}",
                    "GET /fleet/system-diagnostics"}
_ROUTES = r"""
import inspect, json, sys
from starlette.routing import Mount
import server

def walk(routes, prefix=""):
    for r in routes:
        if isinstance(r, Mount):
            yield from walk(r.routes, prefix + r.path)
        elif getattr(r, "methods", None) and (prefix + r.path).startswith("/fleet/"):
            src = "\n".join(inspect.getsource(r.endpoint).splitlines()[:10])
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                yield f"{m} {prefix + r.path}", src

server.app.ensure_all_loaded()
assert not server.app.pending_lazy_modules(), server.app.pending_lazy_modules()
print("\n" + json.dumps(dict(walk(server.app.routes))))
"""


def _registered() -> dict[str, str]:
    found = {}
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        placement, _ports, extra = _layout(root)
        for sid, role in (("s01", "control"), ("s02", "data")):
            work = root / sid
            (work / "home").mkdir(parents=True)
            out = subprocess.run(["nice", "-n", "10", sys.executable, "-c", _ROUTES], cwd=SERVICE,
                                 capture_output=True, text=True, timeout=240,
                                 env=_env(work, sid, role, placement, extra[sid]))
            assert out.returncode == 0, out.stderr[-3000:]
            found.update(json.loads(out.stdout.strip().splitlines()[-1]))
    return found


def case_every_fleet_route_is_listed_with_its_own_guard() -> None:
    found = _registered()
    assert set(found) == set(FLEET_ROUTES), ("unlisted /fleet/* routes (add with their guard)",
                                             sorted(set(found) ^ set(FLEET_ROUTES)))
    for route, guard in FLEET_ROUTES.items():
        assert guard in found[route], (route, "handler lacks its own bearer guard", found[route])


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _ask(port: int, method: str, path: str, headers: dict | None = None, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={**({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def _env(work: Path, sid: str, role: str, placement: Path, extra: dict) -> dict:
    db = work / "relay.db"
    return _relay_boot.inherit_env({
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(work / "home"), "TMPDIR": str(work),
        "CHATTERLY_TEST_MODE": "1", "SHARE_TOKEN": "", "ALLOW_ANONYMOUS_ADMIN": "1",
        "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
        "SESSION_SECRET": "cell-share-session", "CHATTER_SESSION_SECRET": "cell-share-chatter",
        "ADMIN_PASSWORD": "cell-share-admin", "VAPID_KEY_FILE": str(work / "vapid.pem"),
        "OI_CELL_MAP": str(placement), "OI_CELL_ID": sid, "OI_CELL_ROLE": role, "OI_EPOCH": "1", **extra,
    })


def _layout(root: Path) -> tuple[Path, dict, dict]:
    placement = root / "placement.json"
    placement.write_text(json.dumps({
        "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-11-26T10:00:00Z", "by": "fleet.py",
        "min_cell_proto": 1,
        "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "x", "role": "control", "state": "live"},
                  "s02": {"box": "b1", "epoch": 1, "relay": "y", "role": "data", "state": "live"}},
        "accounts": {f"onlyfans:{NOVA_A}": "s02"}}))
    ports = {"s01": _port(), "s02": _port()}
    extra = {
        "s01": {"OI_ACCOUNTS": "", "SHARE_TOKEN": SHARE,
                "OI_CELL_COPY_KEYS": f"s02:{hashlib.sha256(KEY.encode()).hexdigest()}",
                "OI_CELL_HANDOFF_KEYS": hashlib.sha256(HANDOFF_KEY.encode()).hexdigest()},
        "s02": {"OI_ACCOUNTS": f"onlyfans:{NOVA_A}", "OI_CELL_COPY_KEY": KEY,
                "OI_CELL_CONTROL_URL": f"http://127.0.0.1:{ports['s01']}"}}
    return placement, ports, extra


@contextlib.contextmanager
def _control_and_cell():
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        placement, ports, extra = _layout(root)
        procs = []
        try:
            for sid, role in (("s01", "control"), ("s02", "data")):
                work = root / sid
                (work / "home").mkdir(parents=True)
                _relay_boot.seed_db(work / "relay.db")
                log = open(work / "relay.log", "wb")
                procs.append((subprocess.Popen(
                    ["nice", "-n", "10", sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1",
                     "--port", str(ports[sid])], cwd=SERVICE, env=_env(work, sid, role, placement, extra[sid]),
                    stdout=log, stderr=subprocess.STDOUT), log, work))
            deadline = time.monotonic() + 240
            for (p, _log, work), port in zip(procs, ports.values()):
                while True:
                    assert p.poll() is None, (work / "relay.log").read_text()[-3000:]
                    with contextlib.suppress(OSError):
                        if _ask(port, "GET", "/livez")[0] == 200:
                            break
                    assert time.monotonic() < deadline, "relay never answered /livez"
                    time.sleep(0.03)
            yield ports, {sid: str(root / sid / "relay.db") for sid in ports}
        finally:
            for p, _log, _work in procs:
                p.terminate()
            for p, log, _work in procs:
                try:
                    p.wait(30)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
                log.close()


def _q(path: str, sql: str, args=()):
    with contextlib.closing(sqlite3.connect(path, timeout=30)) as db:
        return db.execute(sql, args).fetchall()


def _wait(pred, limit: float = 15.0) -> None:
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < limit, "timed out"
        time.sleep(0.05)


def _concrete(route: str) -> tuple[str, str]:
    method, path = route.split(" ", 1)
    path = path.replace("{account_id}", NOVA_A).replace("{media_id}", "1").replace("{vault_media_id}", "1")
    return method, path + ("?platform=onlyfans" if path.startswith("/fleet/leak-creators/") else "")


def case_share_token_on_control_spares_cell_bearers_only() -> None:
    with _control_and_cell() as (port, db):
        ctl, cell = port["s01"], port["s02"]
        bearer = {"Authorization": f"Bearer {KEY}"}
        share = {"Cookie": f"share_token={SHARE}"}

        assert _ask(ctl, "GET", "/admin/employees")[0] == 401, "browser path lost its share-token gate"
        st, h, raw = _ask(ctl, "POST", "/auth/register", body={"username": "acmeowner", "password": OWNER_PW})
        assert st == 200, (st, raw[:300])
        cookie = {"Cookie": h["set-cookie"].split(";", 1)[0]}
        st, _h, raw = _ask(ctl, "POST", "/admin/employees", cookie, {"display_name": "Ann"})
        assert st == 200, (st, raw[:300])
        emp = json.loads(raw)["id"]
        _wait(lambda: _q(db["s02"], "SELECT 1 FROM employees WHERE id = ?", (emp,)))

        st, _h, raw = _ask(ctl, "GET", "/fleet/agency-copy?since=0.0&hold=0", bearer)
        assert st == 200, (st, raw[:200])
        st, _h, raw = _ask(ctl, "POST", "/fleet/s4s/sync", bearer, {"profiles": [], "slots": []})
        assert st == 200 and "orders" in json.loads(raw), (st, raw[:200])
        st, _h, raw = _ask(ctl, "POST", "/fleet/notices", bearer, {"rows": []})
        assert st == 200 and json.loads(raw) == {"filed": 0, "dropped": 0, "skipped": 0, "deferred": 0}, (
            st, raw[:200])

        st, _h, _raw = _ask(ctl, "GET", "/?t=" + SHARE)
        assert st != 401, st
        for method, path, body in (("GET", "/fleet/agency-copy?since=0.0&hold=0", None),
                                   ("POST", "/fleet/s4s/sync", {"profiles": [], "slots": []}),
                                   ("POST", "/fleet/notices", {"rows": []})):
            st, _h, raw = _ask(ctl, method, path, share, body)
            assert st == 403, ("share cookie without a Cell bearer must hit the handler's 403", path, st, raw[:200])

        for route in FLEET_ROUTES:
            method, path = _concrete(route)
            for creds in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": f"Bearer {KEY}x"}):
                st, _h, raw = _ask(ctl, method, path, creds)
                want = 404 if route == "GET /fleet/system-diagnostics" else 401
                assert st == want, (route, creds, st, raw[:200])
            if route in DATA_CELL_ROUTES:
                st, _h, raw = _ask(cell, method, path, {})
                assert st == 403, (route, "data cell handler must refuse a caller without a Control call", st,
                                   raw[:200])

        handoff = {"op": "carve-probe", "from_cell": "s02", "to_cell": "s02", "accounts": [],
                   "expect_placement_gen": 0}
        st, _h, raw = _ask(ctl, "POST", "/api/cell/reservations/handoff",
                           {"Authorization": f"Bearer {HANDOFF_KEY}"}, handoff)
        assert st == 422, ("fleet operator hand-off probe", st, raw[:200])
        for creds in ({}, bearer, {"Authorization": "Bearer wrong"}):
            st, _h, raw = _ask(ctl, "POST", "/api/cell/reservations/handoff", creds, handoff)
            assert st == 401, ("hand-off without the operator key", creds, st, raw[:200])
        st, _h, raw = _ask(ctl, "POST", "/api/cell/reservations/handoff", share, handoff)
        assert st == 403, st


_harness.run()
