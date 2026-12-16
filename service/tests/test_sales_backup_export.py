#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import atexit  # noqa: E402
import contextlib  # noqa: E402
import csv  # noqa: E402
import io  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import account_health  # noqa: E402
import accounts as account_registry  # noqa: E402
import platforms  # noqa: E402
import sales_archive  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import Chatter, ChatterAccountAccess, ChatterUser, Message, User, UserAccount  # noqa: E402
from sqlalchemy import select  # noqa: E402

LIVE_A = "bk_live_a"
DEAD_A = "bk_dead_a"
OFF_A = "bk_off_a"
LIVE_B = "bk_live_b"
LEFT_A = "bk_left_a"
LEFT_B = "bk_left_b"
NOW = datetime(2026, 12, 15, 12, 0)
LEFT_AT = datetime(2026, 12, 15, 13, 0)
KINDS = ("creator_months", "chatter_months", "sales")
COUNTED = ("transactions", "of_earnings_daily", "employees", "accounts", "creator_sales_archive", "messages")

TXS_A = [
    ("2026-10-03 10:00:00", "ppv_message", 1000, 800, 200, "cleared", 9201, '{"secret": "live_secret_a"}'),
    ("2026-10-03 18:00:00", "subscription", 500, 400, 100, "cleared", None, None),
    ("2026-11-20 09:00:00", "tip", 300, 240, 60, "pending", 9202, None),
    ("2026-11-21 09:00:00", "ppv_message", 2000, 1600, 400, "refunded", 9201, None),
]
TXS_B = [
    ("2026-11-05 09:00:00", "tip_post", 700, 560, 140, "cleared", 9202, '{"secret": "live_secret_b"}'),
]
OF_A = [
    ("2026-10-03", "total", 1000, 1250, 2),
    ("2026-10-03", "subscriptions", 400, 500, 1),
]
OF_B = [("2026-11-05", "total", 560, 700, 1)]

_SEEDED = False


def _sandbox_sessions_tree() -> Path:
    root = Path(tempfile.mkdtemp(prefix="sales_backup_sessions_"))
    atexit.register(shutil.rmtree, root, True)
    account_registry.SESSIONS_DIR = root
    account_registry.ACCOUNTS_DIR = root / "accounts"
    account_registry.ACTIVE_FILE = root / "active.json"
    account_registry.MIGRATED_MARKER = root / ".migrated"
    account_registry.ACCOUNTS_DIR.mkdir(parents=True)
    return root


def _db() -> sqlite3.Connection:
    return sqlite3.connect(str(_harness.DB_PATH), timeout=30, isolation_level=None)


def _seed_account(aid: str, nickname: str, txs: list, of_rows: list, *, register: bool, platform: str = "onlyfans") -> None:
    if register:
        account_registry.save_meta(aid, {"id": aid, "platform": platform})
        (account_registry.ACCOUNTS_DIR / aid / platforms.SESSION_FILES[0]).write_text("{}")
    with contextlib.closing(_db()) as db:
        if db.execute("SELECT 1 FROM accounts WHERE id = ?", (aid,)).fetchone():
            return
        db.execute("INSERT INTO accounts (id, nickname, is_active_default) VALUES (?, ?, 0)", (aid, nickname))
        for occ, kind, amt, net, fee, status, emp, raw in txs:
            db.execute(
                "INSERT INTO transactions (account_id, fan_id, kind, amount_cents, currency, occurred_at, status,"
                " net_cents, fee_cents, raw_json) VALUES (?, 77, ?, ?, 'USD', ?, ?, ?, ?, ?)",
                (aid, kind, amt, occ, status, net, fee, raw),
            )
            db.execute("UPDATE transactions SET credit_employee_id = ?, credit_rule = ? WHERE id = last_insert_rowid()",
                       (emp, "manual" if emp is not None else None))
        for day, cat, net, gross, sales in of_rows:
            db.execute(
                "INSERT INTO of_earnings_daily (account_id, day, category, net_cents, gross_cents, sales)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (aid, day, cat, net, gross, sales),
            )


def _seed() -> None:
    global _SEEDED
    if _SEEDED:
        return
    _sandbox_sessions_tree()

    with contextlib.closing(_db()) as db:
        db.execute("INSERT OR IGNORE INTO employees (id, display_name, is_active) VALUES (9201, 'Ana', 1), (9202, 'Ben', 1)")

    _seed_account(LIVE_A, "Mila", TXS_A, OF_A, register=True, platform="onlyfans")
    _seed_account(DEAD_A, "DeadMila", TXS_A, OF_A, register=True, platform="onlyfans")
    _seed_account(OFF_A, "OffMila", TXS_A, OF_A, register=True, platform="onlyfans")
    _seed_account(LIVE_B, "Other", TXS_B, OF_B, register=True, platform="fansly")
    _seed_account(LEFT_A, "GoneA", TXS_A, OF_A, register=False, platform="onlyfans")
    _seed_account(LEFT_B, "GoneB", TXS_B, OF_B, register=False, platform="fansly")

    async def _setup():
        async with get_session() as s:
            ua = (await s.execute(select(User).where(User.username == "bk_owner_a"))).scalar_one_or_none()
            ub = (await s.execute(select(User).where(User.username == "bk_owner_b"))).scalar_one_or_none()
            if ua is None:
                ua = User(id="bk_u_a", username="bk_owner_a", password="pw")
                s.add(ua)
            if ub is None:
                ub = User(id="bk_u_b", username="bk_owner_b", password="pw")
                s.add(ub)
            await s.flush()
            for aid in (LIVE_A, DEAD_A, OFF_A):
                s.add(UserAccount(user_id=ua.id, account_id=aid))
            s.add(UserAccount(user_id=ub.id, account_id=LIVE_B))
            for aid in (LIVE_A, DEAD_A, OFF_A, LIVE_B, LEFT_A, LEFT_B):
                s.add(Message(account_id=aid, fan_id=77, message_id=9901, direction="out", body="private_chat_text",
                              price_cents=1000, is_paid=True, created_at=NOW, ingested_at=NOW))
            ch = (await s.execute(select(Chatter).where(Chatter.username == "bk_chat_a"))).scalar_one_or_none()
            if ch is None:
                cid = uuid.uuid4().hex
                s.add(Chatter(id=cid, username="bk_chat_a", password="pw", display_name="BkChat",
                              created_at=NOW, last_seen_at=NOW))
                await s.flush()
                s.add(ChatterUser(chatter_id=cid, user_id=ua.id, created_at=NOW))
                s.add(ChatterAccountAccess(chatter_id=cid, user_id=ua.id, account_id=LIVE_A))

        await account_health.mark_session_dead(DEAD_A, "test")
        await account_health.deactivate(OFF_A)

        async with engine.begin() as conn:
            a1 = await sales_archive.build(conn, LEFT_A, now=NOW)
            await sales_archive.store(conn, a1, "onlyfans", "bk_u_a", LEFT_AT)
            a2 = await sales_archive.build(conn, LEFT_B, now=NOW)
            await sales_archive.store(conn, a2, "fansly", "bk_u_b", LEFT_AT)

    asyncio.run(_setup())
    _SEEDED = True


def _client(login_path: str | None = None, username: str | None = None):
    c = _harness.make_client()
    if login_path and username:
        r = c.post(login_path, json={"username": username, "password": "pw"})
        assert r.status_code == 200, (username, r.status_code, r.text)
    return c


def _parse_csv(text: str) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    assert rows, "empty CSV"
    header = rows[0]
    return header, [dict(zip(header, row)) for row in rows[1:]]


def _counts() -> dict[str, int]:
    with contextlib.closing(_db()) as db:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in COUNTED}


def case_backup_endpoints_return_404_when_flag_off():
    _seed()
    os.environ.pop("LEFT_CREATOR_SALES", None)
    owner_a = _client("/auth/login", "bk_owner_a")
    for kind in KINDS:
        for path in (f"/admin/backup/sales/{kind}.csv", f"/admin/left-creators/backup/{kind}.csv"):
            assert owner_a.get(path).status_code == 404, path


def case_auth_and_chatter_rejected():
    _seed()
    anon = _client()
    chatter = _client("/chatter/login", "bk_chat_a")
    owner_a = _client("/auth/login", "bk_owner_a")

    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        for kind in KINDS:
            for path in (f"/admin/backup/sales/{kind}.csv", f"/admin/left-creators/backup/{kind}.csv"):
                assert anon.get(path).status_code == 401, path
                assert chatter.get(path).status_code == 403, path

        assert anon.get("/admin/backup/sales/messages.csv").status_code == 401
        assert chatter.get("/admin/backup/sales/messages.csv").status_code == 403
        assert owner_a.get("/admin/backup/sales/messages.csv").status_code == 404
        assert owner_a.get("/admin/left-creators/backup/messages.csv").status_code == 404


def case_live_backup_each_kind_and_isolation():
    _seed()
    owner_a = _client("/auth/login", "bk_owner_a")

    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        r = owner_a.get("/admin/backup/sales/creator_months.csv")
        assert r.status_code == 200, (r.status_code, r.text)
        assert r.headers["content-type"].startswith("text/csv"), r.headers
        assert "attachment;" in r.headers.get("content-disposition", ""), r.headers
        assert r.headers.get("cache-control") == "no-store", r.headers
        _, rows = _parse_csv(r.text)
        assert {row["account_id"] for row in rows} == {LIVE_A, DEAD_A, OFF_A}, rows
        assert {(row["account_id"], row["state"]) for row in rows} == {
            (LIVE_A, "live"), (DEAD_A, "disconnected"), (OFF_A, "deactivated")}, rows
        rows = [row for row in rows if row["account_id"] == LIVE_A]
        assert all(row["state"] == "live" and row["left_at"] == "" and row["platform"] == "onlyfans" for row in rows), rows
        by_month = {row["month"]: row for row in rows}
        assert by_month["2026-10"]["gross_cents"] == "1500" and by_month["2026-10"]["of_net_cents"] == "1000", by_month

        r = owner_a.get("/admin/backup/sales/chatter_months.csv")
        assert r.status_code == 200, (r.status_code, r.text)
        _, rows = _parse_csv(r.text)
        assert {row["account_id"] for row in rows} == {LIVE_A, DEAD_A, OFF_A}, rows
        assert any(row["employee_name"] == "Ana" and row["month"] == "2026-10" and row["gross_cents"] == "1000"
                   for row in rows), rows

        r = owner_a.get("/admin/backup/sales/sales.csv")
        assert r.status_code == 200, (r.status_code, r.text)
        header, rows = _parse_csv(r.text)
        assert "raw_json" not in header and "status" in header, header
        assert "live_secret_a" not in r.text and "private_chat_text" not in r.text
        assert {(row["account_id"], row["state"]) for row in rows} == {
            (LIVE_A, "live"), (DEAD_A, "disconnected"), (OFF_A, "deactivated")}, rows
        rows = [row for row in rows if row["account_id"] == LIVE_A]
        assert sorted((row["kind"], row["status"]) for row in rows) == [
            ("ppv_message", "cleared"), ("ppv_message", "refunded"), ("tip", "pending")], rows


def case_live_backup_account_id_filter():
    _seed()
    owner_a = _client("/auth/login", "bk_owner_a")

    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        r = owner_a.get("/admin/backup/sales/sales.csv", params={"account_id": LIVE_A})
        assert r.status_code == 200, (r.status_code, r.text)
        _, rows = _parse_csv(r.text)
        assert rows and {row["account_id"] for row in rows} == {LIVE_A}, rows

        assert owner_a.get("/admin/backup/sales/sales.csv", params={"account_id": LIVE_B}).status_code == 403

        r = owner_a.get("/admin/backup/sales/sales.csv", params={"account_id": DEAD_A})
        assert r.status_code == 200, (r.status_code, r.text)
        _, rows = _parse_csv(r.text)
        assert rows and {(row["account_id"], row["state"]) for row in rows} == {(DEAD_A, "disconnected")}, rows


def case_disconnected_list_shows_dead_and_deactivated_only():
    _seed()
    anon = _client()
    chatter = _client("/chatter/login", "bk_chat_a")
    owner_a = _client("/auth/login", "bk_owner_a")
    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        assert anon.get("/admin/backup/sales/disconnected").status_code == 401
        assert chatter.get("/admin/backup/sales/disconnected").status_code == 403
        r = owner_a.get("/admin/backup/sales/disconnected")
        assert r.status_code == 200, (r.status_code, r.text)
        got = {c["account_id"]: c for c in r.json()["creators"]}
        assert set(got) == {DEAD_A, OFF_A}, got
        assert got[DEAD_A]["state"] == "disconnected" and got[OFF_A]["state"] == "deactivated", got
        dead = got[DEAD_A]
        assert dead["left_at"] is None and dead["platform"] == "onlyfans" and dead["name"] == "DeadMila", dead
        assert dead["tx_count"] == 3 and dead["months"] and "days" not in dead and "csv_gz" not in dead, dead


def case_live_backup_is_read_only():
    _seed()
    owner_a = _client("/auth/login", "bk_owner_a")
    before = _counts()
    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        for kind in KINDS:
            assert owner_a.get(f"/admin/backup/sales/{kind}.csv").status_code == 200
    assert _counts() == before


def case_left_backup_each_kind_and_isolation():
    _seed()
    owner_a = _client("/auth/login", "bk_owner_a")
    left_iso = LEFT_AT.isoformat()

    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        r = owner_a.get("/admin/left-creators/backup/creator_months.csv")
        assert r.status_code == 200, (r.status_code, r.text)
        assert r.headers["content-type"].startswith("text/csv"), r.headers
        assert "attachment;" in r.headers.get("content-disposition", ""), r.headers
        assert r.headers.get("cache-control") == "no-store", r.headers
        _, rows = _parse_csv(r.text)
        assert rows and {row["account_id"] for row in rows} == {LEFT_A}, rows
        assert all(row["state"] == "left" and row["left_at"] == left_iso and row["platform"] == "onlyfans" for row in rows), rows

        r = owner_a.get("/admin/left-creators/backup/chatter_months.csv")
        assert r.status_code == 200, (r.status_code, r.text)
        _, rows = _parse_csv(r.text)
        assert rows and {row["account_id"] for row in rows} == {LEFT_A}, rows
        assert any(row["employee_name"] == "Ana" and row["gross_cents"] == "1000" for row in rows), rows

        r = owner_a.get("/admin/left-creators/backup/sales.csv")
        assert r.status_code == 200, (r.status_code, r.text)
        header, rows = _parse_csv(r.text)
        assert "raw_json" not in header and "status" in header, header
        assert "live_secret_a" not in r.text and "private_chat_text" not in r.text
        assert rows and {row["account_id"] for row in rows} == {LEFT_A}, rows
        assert sorted((row["kind"], row["status"]) for row in rows) == [
            ("ppv_message", "cleared"), ("ppv_message", "refunded"), ("tip", "pending")], rows


def case_live_and_left_headers_identical():
    _seed()
    owner_a = _client("/auth/login", "bk_owner_a")
    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        for kind in KINDS:
            live = owner_a.get(f"/admin/backup/sales/{kind}.csv")
            left = owner_a.get(f"/admin/left-creators/backup/{kind}.csv")
            assert live.status_code == 200 and left.status_code == 200, (kind, live.status_code, left.status_code)
            live_header, _ = _parse_csv(live.text)
            left_header, _ = _parse_csv(left.text)
            assert live_header == left_header, (kind, live_header, left_header)


def case_live_monthly_backup_skips_csv_gz():
    _seed()
    owner_a = _client("/auth/login", "bk_owner_a")

    async def _check_build():
        async with engine.connect() as conn:
            a = await sales_archive.build(conn, LIVE_A, now=NOW, include_csv=False)
            assert "csv_gz" not in a and a["months"], a

    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}), \
            patch.object(sales_archive, "_sales_csv_gz", side_effect=AssertionError("csv_gz should not be built")):
        asyncio.run(_check_build())
        for kind in ("creator_months", "chatter_months"):
            r = owner_a.get(f"/admin/backup/sales/{kind}.csv")
            assert r.status_code == 200, (kind, r.status_code, r.text)
            _, rows = _parse_csv(r.text)
            assert rows and {row["account_id"] for row in rows} == {LIVE_A, DEAD_A, OFF_A}, (kind, rows)


def case_backup_csv_escapes_formula_cells():
    _seed()
    formula_live = "bk_formula_live"
    formula_left = "bk_formula_left"
    formula_name = "=SUM(A1:A2)"
    formula_desc = "=CMD|'/C calc'!A0"
    _seed_account(formula_live, formula_name, TXS_B, OF_B, register=True, platform="onlyfans")
    _seed_account(formula_left, formula_name, TXS_B, OF_B, register=False, platform="onlyfans")
    with contextlib.closing(_db()) as db:
        db.execute("UPDATE transactions SET description = ? WHERE account_id IN (?, ?)",
                   (formula_desc, formula_live, formula_left))

    async def _setup_formula():
        async with get_session() as s:
            uc = (await s.execute(select(User).where(User.username == "bk_owner_c"))).scalar_one_or_none()
            if uc is None:
                uc = User(id="bk_u_c", username="bk_owner_c", password="pw")
                s.add(uc)
                await s.flush()
                s.add(UserAccount(user_id=uc.id, account_id=formula_live))
        async with engine.begin() as conn:
            a = await sales_archive.build(conn, formula_left, now=NOW)
            await sales_archive.store(conn, a, "onlyfans", "bk_u_c", LEFT_AT)

    asyncio.run(_setup_formula())
    owner_c = _client("/auth/login", "bk_owner_c")

    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        for path in (
            "/admin/backup/sales/creator_months.csv",
            "/admin/backup/sales/chatter_months.csv",
            "/admin/left-creators/backup/creator_months.csv",
            "/admin/left-creators/backup/chatter_months.csv",
        ):
            r = owner_c.get(path)
            assert r.status_code == 200, (path, r.status_code, r.text)
            _, rows = _parse_csv(r.text)
            assert rows and all(row["name"] == f"'{formula_name}" for row in rows), (path, rows)

        for path in ("/admin/backup/sales/sales.csv", "/admin/left-creators/backup/sales.csv"):
            r = owner_c.get(path)
            assert r.status_code == 200, (path, r.status_code, r.text)
            _, rows = _parse_csv(r.text)
            assert rows and rows[0]["name"] == f"'{formula_name}" and rows[0]["description"] == f"'{formula_desc}", (path, rows)

        r = owner_c.get(f"/admin/left-creators/{formula_left}/sales.csv", params={"left_at": LEFT_AT.isoformat()})
        assert r.status_code == 200, (r.status_code, r.text)
        _, rows = _parse_csv(r.text)
        assert rows and rows[0]["description"] == f"'{formula_desc}", rows

    escaped_csv = sales_archive.to_csv([["name"], [formula_name]])
    assert escaped_csv.splitlines()[1] == f"'{formula_name}", escaped_csv


def case_master_live_backup_excludes_other_agencies_and_respects_as_of():
    _seed()
    master_acct = "bk_master_live"
    _seed_account(master_acct, "MasterModel", TXS_B, OF_B, register=True, platform="onlyfans")

    async def _seed_master():
        async with get_session() as s:
            m = (await s.execute(select(User).where(User.username == "bk_master"))).scalar_one_or_none()
            if m is None:
                m = User(id="bk_u_master", username="bk_master", password="pw", is_admin=True)
                s.add(m)
                await s.flush()
                s.add(UserAccount(user_id=m.id, account_id=master_acct))

    asyncio.run(_seed_master())
    master = _client("/auth/login", "bk_master")
    owner_a = _client("/auth/login", "bk_owner_a")
    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}), \
            patch.object(sales_archive, "_sales_csv_gz", side_effect=AssertionError("live sales must stream without gzip")):
        r = master.get("/admin/backup/sales/sales.csv")
        assert r.status_code == 200, (r.status_code, r.text)
        _, rows = _parse_csv(r.text)
        assert {row["account_id"] for row in rows} == {master_acct}, rows

        before_nov = "2026-10-31T23:59:59Z"
        r_live = owner_a.get("/admin/backup/sales/sales.csv", params={"as_of": before_nov})
        assert r_live.status_code == 200, r_live.text
        _, live_rows = _parse_csv(r_live.text)
        assert all(row["occurred_at"] <= "2026-10-31 23:59:59" for row in live_rows), live_rows

        r_left = owner_a.get("/admin/left-creators/backup/sales.csv", params={"as_of": before_nov})
        assert r_left.status_code == 200, r_left.text
        _, left_rows = _parse_csv(r_left.text)
        assert left_rows == [], "left_at after as_of must be excluded"
        assert r_live.headers.get("x-backup-owner") == r_left.headers.get("x-backup-owner") and r_live.headers.get("x-backup-owner")


def case_legacy_stored_archive_direct_download_is_resanitized():
    import gzip
    from db.models import CreatorSalesArchive

    _seed()
    legacy_aid = "bk_legacy_formula"
    legacy_left = datetime(2026, 12, 14, 10, 0)
    raw_csv = "id,description\n1, =SUM(A1:A2)\n".encode("utf-8")

    async def _seed_legacy():
        async with get_session() as s:
            s.add(CreatorSalesArchive(
                account_id=legacy_aid, left_at=legacy_left, platform="onlyfans",
                agency_user_id="bk_u_a", name="Legacy", tx_count=1, gross_cents=100,
                net_cents=80, summary_json="{}", csv_gz=gzip.compress(raw_csv, mtime=0),
            ))

    asyncio.run(_seed_legacy())
    owner_a = _client("/auth/login", "bk_owner_a")
    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        r = owner_a.get(f"/admin/left-creators/{legacy_aid}/sales.csv", params={"left_at": legacy_left.isoformat()})
        assert r.status_code == 200, r.text
        _, rows = _parse_csv(r.text)
        assert rows == [{"id": "1", "description": "' =SUM(A1:A2)"}], rows


if __name__ == "__main__":
    _harness.run()
