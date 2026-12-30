from __future__ import annotations

import _harness
import _relay_boot

import asyncio  # noqa: E402
import atexit  # noqa: E402
import contextlib  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import urllib.request  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

_harness.bootstrap()

import agency_copy as ac  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
DRIVER = SERVICE.parent / "deploy/fleet/tests"
NOVA = "900839700124344320"
KEY = "cell-s02-copy-credential-0123456789abcdef"
SALE_CENTS = 5000
IN, OUT = "2026-12-12 08:00:00", "2026-12-12 16:00:00"
WINDOW = "from=2026-12-10&to=2026-12-15"
TT = json.dumps({"enabled": True, "clock_in_reminder": False, "auto_clock_out_minutes": 10,
                 "role_ids": ["owner", "chatter"]})
SHIFT_SALES = json.dumps({"attribution": {"messages": "shift"}})
_TMP = Path(tempfile.mkdtemp(prefix="cell-shift-"))
atexit.register(shutil.rmtree, _TMP, True)


def _fresh(name: str, role: str) -> str:
    path = str(_TMP / f"{name}.db")
    with contextlib.closing(sqlite3.connect(_harness.DB_PATH)) as src, contextlib.closing(sqlite3.connect(path)) as dst:
        src.backup(dst)
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS cell_meta (data_gen INTEGER NOT NULL DEFAULT 1, copy_epoch INTEGER,"
                   " copy_version INTEGER, section_sha TEXT, applied_at TEXT, confirmed_at TEXT, grant_gen INTEGER)")
        db.execute("INSERT INTO cell_meta (data_gen) VALUES (1)")
    ac.install(f"sqlite:///{path}", role)
    return path


def _db(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None, timeout=30)
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _q(path: str, sql: str, args=()):
    with contextlib.closing(sqlite3.connect(path, timeout=30)) as db:
        return db.execute(sql, args).fetchall()


@contextlib.contextmanager
def _new():
    yield


@contextlib.contextmanager
def _old():
    fields = {t: c for t, c in ac.FIELDS.items() if t != "clock_events"}
    with patch.object(ac, "FIELDS", fields), patch.object(ac, "COPIED", tuple(fields)), \
            patch.object(ac, "COPY_POLICY", 2):
        yield


def _seed_control(path: str) -> None:
    with contextlib.closing(_db(path)) as db:
        db.execute("INSERT INTO users (id, username, password, created_at, last_seen_at, is_admin) VALUES"
                   " ('u1', 'owner', 'x', '2026-01-01', '2026-01-01', 0)")
        db.execute("INSERT INTO accounts (id, is_active_default) VALUES (?, 1)", (NOVA,))
        db.execute("INSERT INTO user_accounts VALUES ('u1', ?, '2026-01-01')", (NOVA,))
        db.execute("INSERT INTO employees (id, display_name, is_active, created_at, user_id) VALUES"
                   " (7, 'Ana', 1, '2026-01-01', 'u1')")
        db.execute("INSERT INTO settings_versions (user_id, tab, effective_from, config_json, created_at) VALUES"
                   " ('u1', 'time-tracking', '1970-01-01 00:00:00', ?, '2026-01-01')", (TT,))
        db.execute("INSERT INTO settings_versions (user_id, tab, effective_from, config_json, created_at) VALUES"
                   " ('u1', 'sales', '1970-01-01 00:00:00', ?, '2026-01-01')", (SHIFT_SALES,))


def _clock(path: str, n: int) -> None:
    with contextlib.closing(_db(path)) as db:
        db.execute("INSERT INTO clock_events (agency_user_id, employee_id, account_id, in_utc, out_utc,"
                   " close_reason, last_seen_utc) VALUES ('u1', 7, ?, ?, ?, 'manual', ?)",
                   (NOVA, f"2026-12-1{n} 08:00:00", f"2026-12-1{n} 16:00:00", f"2026-12-1{n} 16:00:00"))
        db.execute("UPDATE employees SET display_name = ? WHERE id = 7", (f"Ana {n}",))


def _round(ctl: str, cell: str, ctl_view, cell_view, fmt: int, prev: dict | None) -> dict:
    with ctl_view():
        snap = ac.read_snapshot(ctl)
    with cell_view():
        mine = ac.meta_at(cell)
        have = ",".join(f"{t}:{s}" for t, s in sorted(mine["section_sha"].items())
                        if t in ac.FIELDS and t not in mine["pending"])
    with ctl_view():
        doc = json.loads(ac.answer(snap, ac._parse_have(have)) if fmt == 1 else ac.answer2(snap, prev))
    with cell_view():
        res = ac.apply(cell, doc)
        assert res["applied"] and res["root_ok"], res
        assert ac.confirm(cell, doc), "copy not confirmed"
        after = ac.meta_at(cell)
        assert not after["repair_needed"] and not after["pending"], after
        assert _q(cell, "SELECT 1 FROM agency_copy_repair") == []
        if fmt == 2:
            with contextlib.closing(_db(cell)) as db:
                assert ac.root_ok(db, doc["root_sha"]), "root differs from control"
    return snap["shas2"]


def _credit(path: str) -> list:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    import sales_attribution

    async def go():
        engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        try:
            async with AsyncSession(engine) as s:
                ctx = await sales_attribution.credit_context(s, [NOVA], None, None)
            return sales_attribution.credit(ctx, NOVA, "ppv", True, None, None, None, SALE_CENTS, SALE_CENTS,
                                            datetime(2026, 12, 12, 9, 0))
        finally:
            await engine.dispose()
    return asyncio.run(go())


def case_mixed_versions_copy_clean_both_ways() -> None:
    for fmt in (1, 2):
        for name, ctl_view, cell_view in (("old-ctl", _old, _new), ("old-cell", _new, _old)):
            with ctl_view():
                ctl = _fresh(f"ctl-{name}-{fmt}", "control")
            with cell_view():
                cell = _fresh(f"cell-{name}-{fmt}", "data")
            _seed_control(ctl)
            prev = None
            for n in range(3):
                _clock(ctl, n)
                prev = _round(ctl, cell, ctl_view, cell_view, fmt, prev)
            assert _q(cell, "SELECT display_name FROM employees") == [("Ana 2",)]
            assert _q(cell, "SELECT COUNT(*) FROM clock_events") == [(0,)], (name, fmt)
            assert _credit(cell) == [(None, SALE_CENTS, "unassigned")], (name, fmt)
            ac.install(f"sqlite:///{cell}", "data")
            ac.install(f"sqlite:///{ctl}", "control")
            snap = ac.read_snapshot(ctl)
            mine = ac.meta_at(cell)
            doc2 = lambda p: json.loads(ac.answer2(snap, p))  # noqa: E731
            moved = (snap["epoch"], snap["version"]) != (mine["epoch"], mine["version"])
            if name == "old-ctl":
                assert moved and not mine["pending"], (mine, fmt)
                _round(ctl, cell, _new, _new, fmt, prev)
            else:
                assert not moved and mine["pending"] == ({"clock_events"} if fmt == 2 else set()), (mine, fmt)
                assert ("clock_events" in mine["section_sha"]) == (fmt == 2), (mine, fmt)
                assert not ac.confirm(cell, doc2(snap["shas2"])), fmt
                assert ac.meta_at(cell)["repair_needed"], fmt
                assert ac.apply(cell, doc2(None), repair=True)["root_ok"], fmt
                assert ac.confirm(cell, doc2(snap["shas2"])), fmt
            assert not ac.meta_at(cell)["pending"] and not ac.meta_at(cell)["repair_needed"]
            assert _q(cell, "SELECT COUNT(*), MAX(last_seen_utc) FROM clock_events") == [(3, None)], (name, fmt)
            assert _credit(cell) == [(7, SALE_CENTS, "shift")], (name, fmt)
            with _old():
                ac.install(f"sqlite:///{ctl}", "control")
                _clock(ctl, 3)
            _round(ctl, cell, _old, _new, fmt, snap["shas2"])
            assert _q(cell, "SELECT COUNT(*) FROM clock_events") == [(0,)], (name, fmt)
            assert _credit(cell) == [(None, SALE_CENTS, "unassigned")], (name, fmt)


def case_format1_rollback_clock_only_bumps_version_and_clears_open_shift() -> None:
    ctl, cell = _fresh("ctl-rb1", "control"), _fresh("cell-rb1", "data")
    with _old():
        ac.install(f"sqlite:///{ctl}", "control")
    _seed_control(ctl)
    with contextlib.closing(_db(ctl)) as db:
        db.execute("INSERT INTO clock_events (agency_user_id, employee_id, account_id, in_utc) VALUES ('u1', 7, ?, ?)",
                   (NOVA, IN))
    ac.install(f"sqlite:///{ctl}", "control")
    _round(ctl, cell, _new, _new, 1, None)
    assert _credit(cell) == [(7, SALE_CENTS, "shift")]
    before = ac.meta_at(cell)
    with _old():
        ac.install(f"sqlite:///{ctl}", "control")
        with contextlib.closing(_db(ctl)) as db:
            db.execute("UPDATE clock_events SET out_utc = ?, close_reason = 'manual'", ("2026-12-10 10:00:00",))
            after_ver = ac._current(db)[:2]
    assert after_ver != (before["epoch"], before["version"]), (after_ver, before)
    _round(ctl, cell, _old, _new, 1, None)
    assert _q(cell, "SELECT COUNT(*) FROM clock_events") == [(0,)]
    assert _credit(cell) == [(None, SALE_CENTS, "unassigned")]


def case_format1_data_cell_upgrade_forces_repair_on_same_version() -> None:
    ctl, cell = _fresh("ctl-up1", "control"), _fresh("cell-up1", "data")
    _seed_control(ctl)
    with contextlib.closing(_db(ctl)) as db:
        db.execute("INSERT INTO clock_events (agency_user_id, employee_id, account_id, in_utc) VALUES ('u1', 7, ?, ?)",
                   (NOVA, IN))
    with _old():
        ac.install(f"sqlite:///{cell}", "data")
    _round(ctl, cell, _new, _old, 1, None)
    assert _q(cell, "SELECT COUNT(*) FROM clock_events") == [(0,)]
    ac.install(f"sqlite:///{cell}", "data")
    assert ac.meta_at(cell)["repair_needed"], "policy upgrade on data Cell must trigger repair"
    snap = ac.read_snapshot(ctl)
    empty_fmt1 = {"format": 1, "epoch": snap["epoch"], "version": snap["version"],
                  "grant_gen": snap["grant_gen"], "sections": {}}
    assert not ac.confirm(cell, empty_fmt1), "same-version format-1 confirmation must not clear pending repair"
    res = ac.apply(cell, json.loads(ac.answer(snap, {})), repair=True)
    assert res["applied"] and not ac.meta_at(cell)["repair_needed"]
    assert _credit(cell) == [(7, SALE_CENTS, "shift")]


def case_reused_ids_swap_open_events() -> None:
    for fmt in (1, 2):
        ctl, cell = _fresh(f"ctl-swap-{fmt}", "control"), _fresh(f"cell-swap-{fmt}", "data")
        _seed_control(ctl)
        with contextlib.closing(_db(ctl)) as db:
            db.execute("INSERT INTO employees (id, display_name, is_active, created_at, user_id) VALUES"
                       " (8, 'Bo', 1, '2026-01-01', 'u1')")
            for emp in (7, 8):
                db.execute("INSERT INTO clock_events (agency_user_id, employee_id, account_id, in_utc)"
                           " VALUES ('u1', ?, ?, ?)", (emp, NOVA, IN))
        prev = _round(ctl, cell, _new, _new, fmt, None)
        with contextlib.closing(_db(ctl)) as db:
            db.execute("DELETE FROM clock_events")
            for emp in (8, 7):
                db.execute("INSERT INTO clock_events (agency_user_id, employee_id, account_id, in_utc)"
                           " VALUES ('u1', ?, ?, ?)", (emp, NOVA, IN))
        _round(ctl, cell, _new, _new, fmt, prev)
        assert _q(cell, "SELECT id, employee_id FROM clock_events ORDER BY id") == [(1, 8), (2, 7)], fmt


def case_last_seen_is_local_not_wire() -> None:
    assert "last_seen_utc" not in ac.FIELDS["clock_events"]
    ctl, cell = _fresh("ctl-heartbeat", "control"), _fresh("cell-heartbeat", "data")
    _seed_control(ctl)
    _clock(ctl, 1)
    ac.apply(cell, json.loads(ac.answer2(ac.read_snapshot(ctl), None)))
    with contextlib.closing(_db(ctl)) as db:
        before = ac._current(db)
        db.execute("UPDATE clock_events SET last_seen_utc = '2026-12-11 17:00:00'")
        assert ac._current(db) == before, "a heartbeat bumped the agency copy"
    with contextlib.closing(_db(cell)) as db:
        try:
            db.execute("UPDATE clock_events SET out_utc = NULL")
        except sqlite3.IntegrityError as e:
            assert "agency_copy_read_only:clock_events" in str(e), e
        else:
            raise AssertionError("data Cell wrote a copied clock event")


async def case_data_cell_purge_keeps_copied_clock_events() -> None:
    from db import account_purge
    from db.engine import sync_database_url

    aid = "900839700124344399"
    with contextlib.closing(_db(str(_harness.DB_PATH))) as db:
        db.execute("INSERT INTO users (id, username, password) VALUES ('purge-owner', 'purge-owner', 'x')")
        db.execute("INSERT INTO accounts (id, is_active_default) VALUES (?, 1)", (aid,))
        db.execute("INSERT INTO clock_events (agency_user_id, account_id, in_utc) VALUES ('purge-owner', ?, ?)",
                   (aid, IN))
    ac.install(sync_database_url(), "data")
    try:
        await account_purge.mark(aid)
        await account_purge.purge_account(aid, final_sweep_delay=0)
        assert _q(str(_harness.DB_PATH), "SELECT account_id FROM clock_events WHERE agency_user_id = 'purge-owner'") \
            == [(aid,)]
        assert _q(str(_harness.DB_PATH), "SELECT is_active_default FROM accounts WHERE id = ?", (aid,)) == [(0,)]
    finally:
        with contextlib.closing(ac._connect(str(_harness.DB_PATH))) as db:
            ac._sync(db, ac._RO, {})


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


def _wait(pred, limit: float) -> None:
    t0 = time.monotonic()
    while not pred():
        assert time.monotonic() - t0 < limit, "timed out"
        time.sleep(0.1)


@contextlib.contextmanager
def _fleet():
    with tempfile.TemporaryDirectory() as t:
        root = Path(t)
        placement = root / "placement.json"
        placement.write_text(json.dumps({
            "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-12-15T10:00:00Z", "by": "fleet.py",
            "min_cell_proto": 1,
            "cells": {"s01": {"box": "b1", "epoch": 1, "relay": "x", "role": "control", "state": "live"},
                      "s02": {"box": "b1", "epoch": 1, "relay": "y", "role": "data", "state": "live"}},
            "accounts": {f"onlyfans:{NOVA}": "s02"}}))
        ports = {"s01": _port(), "s02": _port()}
        import actor_token
        pub = actor_token.new_key(root / "actor")
        extra = {
            "s01": {"OI_CELL_ROLE": "control", "OI_ACCOUNTS": "",
                    "OI_CELL_COPY_KEYS": f"s02:{hashlib.sha256(KEY.encode()).hexdigest()}",
                    "OI_CELL_ACTOR_KEY_FILE": str(root / "actor/actor_ed25519.pem")},
            "s02": {"OI_CELL_ROLE": "data", "OI_ACCOUNTS": f"onlyfans:{NOVA}", "OI_CELL_COPY_KEY": KEY,
                    "OI_CELL_CONTROL_URL": f"http://127.0.0.1:{ports['s01']}", "OI_CELL_ACTOR_PUBKEY": pub}}
        acct = root / "s02" / "sessions" / "accounts" / NOVA
        acct.mkdir(parents=True)
        (acct / "meta.json").write_text(json.dumps({"id": NOVA, "nickname": "Nova", "platform": "onlyfans"}))
        import platforms
        (acct / platforms.SESSION_FILES[0]).write_text("{}")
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
                    "SESSION_SECRET": "cell-shift-session", "CHATTER_SESSION_SECRET": "cell-shift-chatter",
                    "ADMIN_PASSWORD": "cell-shift-admin", "VAPID_KEY_FILE": str(work / "vapid.pem"),
                    "PYTHONPATH": str(DRIVER), "DRILL_SESSIONS_DIR": str(work / "sessions"),
                    "OI_CELL_MAP": str(placement), "OI_CELL_ID": sid, "OI_EPOCH": "1", "LEFT_CREATOR_SALES": "1",
                    **extra[sid],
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
            yield root, ports, logs
        finally:
            for p, fh in procs.values():
                p.kill()
                p.wait()
                fh.close()


def _actor(root: Path, owner: str) -> dict:
    import actor_token
    saved = {k: os.environ.get(k) for k in ("OI_CELL_ROLE", "OI_CELL_ACTOR_KEY_FILE", "OI_CELL_ACTOR_PUBKEY")}
    os.environ.update({"OI_CELL_ROLE": "control", "OI_CELL_ACTOR_KEY_FILE": str(root / "actor/actor_ed25519.pem")})
    os.environ.pop("OI_CELL_ACTOR_PUBKEY", None)
    try:
        actor_token.configure("acme")
        token = actor_token.mint("user", owner, ggen=10 ** 9)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return {"Cookie": f"{actor_token.COOKIE}={token}"}


@_harness.fleet_only
def case_shift_sale_on_data_cell_credits_clocked_in_chatter() -> None:
    with _fleet() as (root, ports, logs):
        ctl, cell = ports["s01"], ports["s02"]
        cdb, ddb = str(root / "s01" / "relay.db"), str(root / "s02" / "relay.db")
        st, _h, raw = _ask(ctl, "POST", "/auth/register", body={"username": "acmeowner", "password": "Owner-Pw-77"})
        assert st == 200, (st, raw[:300])
        owner = json.loads(raw)["user_id"]
        with contextlib.closing(sqlite3.connect(cdb, timeout=30)) as c, c:
            c.execute("INSERT INTO accounts (id, is_active_default) VALUES (?, 1)", (NOVA,))
            c.execute("INSERT INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, '2026')",
                      (owner, NOVA))
            emp = c.execute("INSERT INTO employees (display_name, is_active, user_id, created_at)"
                            " VALUES ('Ana', 1, ?, '2026-01-01')", (owner,)).lastrowid
            c.execute("INSERT INTO user_settings (user_id, tab, config_json, updated_at)"
                      " VALUES (?, 'time-tracking', ?, '2026-01-01')", (owner, TT))
            for tab, cfg in (("time-tracking", TT), ("sales", json.dumps({"exclude_of_fee": False, "attribution": {"messages": "shift"}}))):
                c.execute("INSERT INTO settings_versions (user_id, tab, effective_from, config_json, created_at)"
                          " VALUES (?, ?, '1970-01-01 00:00:00', ?, '2026-01-01')", (owner, tab, cfg))
            ev = c.execute("INSERT INTO clock_events (agency_user_id, employee_id, account_id, in_utc, out_utc,"
                           " close_reason, last_seen_utc) VALUES (?, ?, ?, ?, ?, 'manual', ?)",
                           (owner, emp, NOVA, IN, OUT, OUT)).lastrowid
        _wait(lambda: _q(ddb, "SELECT 1 FROM employees WHERE id = ?", (emp,))
              and _q(ddb, "SELECT 1 FROM user_settings WHERE tab = 'time-tracking'"), 30)
        with contextlib.closing(sqlite3.connect(ddb, timeout=30)) as c, c:
            tx = c.execute("INSERT INTO transactions (account_id, fan_id, kind, amount_cents, net_cents, currency,"
                           " occurred_at, status, source) VALUES (?, 4242, 'tip', ?, ?, 'USD',"
                           " '2026-12-12 09:30:00', 'cleared', 'ledger')", (NOVA, SALE_CENTS, 4000)).lastrowid
        _wait(lambda: _q(ddb, "SELECT 1 FROM clock_events WHERE id = ?", (ev,)), 30)
        who = _actor(root, owner)

        st, _h, raw = _ask(cell, "GET", f"/admin/stats/sales-records?{WINDOW}&limit=50", who)
        assert st == 200, (st, raw[:300], logs["s02"].read_text()[-3000:])
        rows = [(r["tx_id"], r["employee_id"], r["rule"], r["earnings_cents"]) for r in json.loads(raw)["rows"]]
        assert rows == [(tx, emp, "shift", SALE_CENTS)], rows

        st, _h, raw = _ask(cell, "GET", f"/admin/stats/per-employee?{WINDOW}", who)
        assert st == 200, (st, raw[:300])
        per = {e["employee_id"]: e["revenue_cents"] for e in json.loads(raw)["employees"]}
        assert per.get(emp) == SALE_CENTS and not per.get(None), per

        st, _h, raw = _ask(cell, "GET", "/admin/backup/sales/chatter_months.csv?as_of=2026-12-15", who)
        assert st == 200, (st, raw[:300])
        lines = raw.decode().splitlines()
        assert any(f",{emp},Ana," in ln for ln in lines) and not any("Unassigned" in ln for ln in lines), lines

        body = {"events": [{"clock_event_id": ev, "employee_id": emp, "account_id": NOVA,
                            "in_utc": "2026-12-12T08:00:00Z", "out_utc": "2026-12-12T16:00:00Z"}]}
        st, _h, raw = _ask(cell, "POST", "/admin/stats/shift-sales", who, body)
        assert st == 200, (st, raw[:300])
        shares = json.loads(raw)["shares"]
        assert [(s["clock_event_id"], s["employee_id"], s["cents"]) for s in shares] == [(ev, emp, SALE_CENTS)], \
            shares

        st, _h, raw = _ask(cell, "DELETE", f"/admin/accounts/{NOVA}", who)
        assert (st, json.loads(raw)) == (200, {"ok": True}), (st, raw[:300], logs["s02"].read_text()[-3000:])
        got = _q(cdb, "SELECT summary_json FROM creator_sales_archive WHERE account_id = ?", (NOVA,))
        assert got, logs["s01"].read_text()[-3000:]
        archived = [(c["employee_id"], c["employee_name"], c["gross_cents"]) for c in json.loads(got[0][0])["chatters"]]
        assert archived == [(emp, "Ana", SALE_CENTS)], archived


if __name__ == "__main__":
    _harness.run()
