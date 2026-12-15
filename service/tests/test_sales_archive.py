#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import csv  # noqa: E402
import gzip  # noqa: E402
import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

import sales_archive  # noqa: E402
from db import account_purge  # noqa: E402
from db.engine import engine  # noqa: E402

AID = "archivePurge"
BID = "archiveBuild"
NOW = datetime(2026, 12, 15, 12, 0)
LEFT_AT = datetime(2026, 12, 15, 12, 30)
TXS = [
    ("2026-10-03 10:00:00", "ppv_message", 1000, 800, 200, "cleared", 9101, '{"secret": 1}'),
    ("2026-10-03 18:00:00", "subscription", 500, 400, 100, "cleared", None, None),
    ("2026-10-20 09:00:00", "tip", 300, None, None, "pending", 9102, None),
    ("2026-10-21 09:00:00", "ppv_message", 2000, 1600, 400, "refunded", 9101, None),
    ("2026-11-05 09:00:00", "rebill", 500, 400, 100, "cleared", None, None),
    ("2026-11-30 23:59:00", "tip_post", 700, 560, 140, "cleared", 9102, None),
    ("2026-11-10 09:00:00", "ppv_post", 900, 720, 180, "chargedback", 9102, None),
    ("2026-12-01 00:00:00", "custom", 1500, 1200, 300, "pending", 9101, None),
    ("2026-12-02 09:00:00", "referral", 100, 80, 20, "cleared", None, None),
]
OF_ROWS = [
    ("2026-10-03", "total", 1000, 1250, 2),
    ("2026-10-03", "subscriptions", 400, 500, 1),
    ("2026-11-05", "total", 400, 500, 1),
    ("2026-11-05", "tips", 400, 500, 1),
]
COUNTED = ("transactions", "of_earnings_daily", "employees", "accounts", "creator_sales_archive")


def _db() -> sqlite3.Connection:
    return sqlite3.connect(str(_harness.DB_PATH), timeout=30, isolation_level=None)


async def case_purge_keeps_archive():
    with contextlib.closing(_db()) as db:
        db.execute("INSERT INTO accounts (id, nickname, is_active_default) VALUES (?, 'gone', 0)", (AID,))
        db.execute(
            "INSERT INTO creator_sales_archive (account_id, left_at, platform, agency_user_id, name, tx_count,"
            " gross_cents, net_cents, summary_json, csv_gz) VALUES (?, '2026-12-15 10:00:00', 'onlyfans', 'u1',"
            " 'Gone Girl', 3, 3000, 2400, '{}', ?)",
            (AID, b"\x1f\x8b"),
        )
    await account_purge.mark(AID)
    await account_purge.purge_account(AID, final_sweep_delay=0)
    with contextlib.closing(_db()) as db:
        assert db.execute("SELECT COUNT(*) FROM accounts WHERE id = ?", (AID,)).fetchone()[0] == 0
        row = db.execute("SELECT name, gross_cents, net_cents, csv_gz FROM creator_sales_archive WHERE account_id = ?",
                         (AID,)).fetchone()
    assert row == ("Gone Girl", 3000, 2400, b"\x1f\x8b"), row


def _seed_account(aid: str, nickname: str, txs: list, of_rows: list) -> None:
    with contextlib.closing(_db()) as db:
        if db.execute("SELECT 1 FROM accounts WHERE id = ?", (aid,)).fetchone():
            return
        db.execute("INSERT INTO accounts (id, nickname, is_active_default) VALUES (?, ?, 0)", (aid, nickname))
        for occ, kind, amt, net, fee, status, emp, raw in txs:
            db.execute(
                "INSERT INTO transactions (account_id, fan_id, kind, amount_cents, currency, occurred_at, status,"
                " net_cents, fee_cents, raw_json) VALUES (?, 77, ?, ?, 'USD', ?, ?, ?, ?, ?)",
                (aid, kind, amt, occ, status, net, fee, raw))
            db.execute("UPDATE transactions SET credit_employee_id = ? WHERE id = last_insert_rowid()", (emp,))
        for day, cat, net, gross, sales in of_rows:
            db.execute("INSERT INTO of_earnings_daily (account_id, day, category, net_cents, gross_cents, sales)"
                       " VALUES (?, ?, ?, ?, ?, ?)", (aid, day, cat, net, gross, sales))


def _seed() -> None:
    with contextlib.closing(_db()) as db:
        db.execute("INSERT OR IGNORE INTO employees (id, display_name, is_active) VALUES (9101, 'Ana', 1), (9102, 'Ben', 1)")
    _seed_account(BID, "Lola", TXS, OF_ROWS)


async def _build(now: datetime = NOW, aid: str = BID) -> dict:
    _seed()
    async with engine.connect() as conn:
        return await sales_archive.build(conn, aid, now=now)


def _money(row: dict) -> tuple:
    return (row["sales"], row["revenue_cents"], row["gross_cents"], row["net_cents"], row["fee_cents"],
            row["net_missing_count"])


async def case_build_months_count_tracked_credited_sales_and_flag_mtd():
    a = await _build()
    assert a["account_id"] == BID and a["name"] == "Lola", a
    months = {m["month"]: m for m in a["months"]}
    assert list(months) == ["2026-10", "2026-11", "2026-12"], list(months)
    assert _money(months["2026-10"]) == (3, 1800, 1800, 1200, 300, 1), months["2026-10"]
    assert _money(months["2026-11"]) == (2, 1200, 1200, 960, 240, 0), months["2026-11"]
    assert _money(months["2026-12"]) == (2, 1600, 1600, 1280, 320, 0), months["2026-12"]
    assert [m["mtd"] for m in a["months"]] == [False, False, True]
    assert _money(a["totals"]) == (7, 4600, 4600, 3440, 860, 1), a["totals"]


async def case_build_of_earnings_uses_total_rows_only():
    a = await _build()
    months = {m["month"]: m for m in a["months"]}
    got = {k: (m["of_net_cents"], m["of_gross_cents"], m["of_sales"]) for k, m in months.items()}
    assert got == {"2026-10": (1000, 1250, 2), "2026-11": (400, 500, 1), "2026-12": (0, 0, 0)}, got
    assert (a["totals"]["of_net_cents"], a["totals"]["of_gross_cents"], a["totals"]["of_sales"]) == (1400, 1750, 3)


async def case_build_days_bucket_by_utc_day():
    a = await _build()
    days = {d["day"]: d for d in a["days"]}
    assert _money(days["2026-10-03"]) == (2, 1500, 1500, 1200, 300, 0), days["2026-10-03"]
    assert days["2026-10-03"]["of_net_cents"] == 1000
    assert _money(days["2026-11-30"]) == (1, 700, 700, 560, 140, 0)
    assert "2026-10-21" not in days and "2026-11-10" not in days, sorted(days)


async def case_build_chatters_credited_by_month_with_unassigned():
    a = await _build()
    got = {(c["month"], c["employee_id"]): (c["employee_name"], c["sales"], c["gross_cents"], c["net_cents"], c["mtd"])
           for c in a["chatters"]}
    assert got == {
        ("2026-10", 9101): ("Ana", 1, 1000, 800, False),
        ("2026-10", 9102): ("Ben", 1, 300, 0, False),
        ("2026-10", None): ("Unassigned", 1, 500, 400, False),
        ("2026-11", 9102): ("Ben", 1, 700, 560, False),
        ("2026-11", None): ("Unassigned", 1, 500, 400, False),
        ("2026-12", 9101): ("Ana", 1, 1500, 1200, True),
        ("2026-12", None): ("Unassigned", 1, 100, 80, True),
    }, got


async def case_build_adds_empty_current_month_as_mtd():
    a = await _build(datetime(2027, 1, 3))
    assert [(m["month"], m["mtd"]) for m in a["months"]] == [
        ("2026-10", False), ("2026-11", False), ("2026-12", False), ("2027-01", True)]
    assert _money(a["months"][-1]) == (0, 0, 0, 0, 0, 0)


def _frozen(a: dict) -> list[dict]:
    return list(csv.DictReader(io.StringIO(gzip.decompress(a["csv_gz"]).decode())))


async def case_build_csv_gz_holds_ppv_and_tip_rows_only():
    a = await _build()
    rows = _frozen(a)
    assert "raw_json" not in rows[0] and "status" in rows[0], list(rows[0])
    assert sorted((r["kind"], r["status"]) for r in rows) == [
        ("ppv_message", "cleared"), ("ppv_message", "refunded"), ("ppv_post", "chargedback"),
        ("tip", "pending"), ("tip_post", "cleared")], rows
    assert b"secret" not in gzip.decompress(a["csv_gz"])


def _counts() -> dict:
    with contextlib.closing(_db()) as db:
        return {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in COUNTED}


async def case_build_writes_nothing():
    _seed()
    before = _counts()
    await _build()
    assert _counts() == before


async def case_store_twice_keeps_one_row():
    a = await _build()
    for _ in range(2):
        async with engine.begin() as conn:
            await sales_archive.store(conn, a, "onlyfans", "u1", LEFT_AT)
    with contextlib.closing(_db()) as db:
        rows = db.execute("SELECT platform, agency_user_id, name, tx_count, gross_cents, net_cents, summary_json, csv_gz"
                          " FROM creator_sales_archive WHERE account_id = ?", (BID,)).fetchall()
    assert len(rows) == 1, rows
    platform, agency, name, tx_count, gross, net, summary, csv_gz = rows[0]
    assert (platform, agency, name, tx_count, gross, net) == ("onlyfans", "u1", "Lola", 7, 4600, 3440), rows[0]
    assert csv_gz == a["csv_gz"]
    assert [m["month"] for m in json.loads(summary)["months"]] == ["2026-10", "2026-11", "2026-12"]


PREFIX = ["account_id", "name", "platform", "state", "left_at"]


async def case_csv_writers_share_prefix_and_shape():
    a = await _build()
    archives = [dict(a, platform="onlyfans", state="left", left_at=LEFT_AT),
                dict(a, platform="fansly", state="live", left_at=None)]
    creator = sales_archive.csv_creator_months(archives)
    chatter = sales_archive.csv_chatter_months(archives)
    sales = sales_archive.csv_sales(archives)
    assert iter(sales) is sales
    sales = list(sales)
    for table in (creator, chatter, sales):
        assert table[0][:5] == PREFIX, table[0]
    assert len(creator) == 1 + 6 and len(chatter) == 1 + 14 and len(sales) == 1 + 10
    row = dict(zip(creator[0], creator[3]))
    assert (row["account_id"], row["name"], row["platform"], row["state"], row["month"], row["mtd"]) == (
        BID, "Lola", "onlyfans", "left", "2026-12", True), row
    assert row["left_at"] == LEFT_AT.isoformat() and row["gross_cents"] == 1600
    live = dict(zip(sales[0], sales[-1]))
    assert live["state"] == "live" and live["left_at"] == "" and live["platform"] == "fansly", live
    assert "raw_json" not in sales[0] and "status" in sales[0]
    assert "secret" not in sales_archive.to_csv(sales)
    assert sales_archive.to_csv(creator).splitlines()[0] == ",".join(creator[0])


EID = "archiveEdge"
EDGE_TXS = [
    ("2026-12-01 09:00:00", "ppv_message", 1000, 800, None, "cleared", 0, None),
    ("2026-12-02 09:00:00", "tip", 500, 400, 100, "cleared", None, None),
    ("2026-12-20 09:00:00", "tip", 700, 560, 140, "cleared", 9101, None),
    ("2027-02-01 09:00:00", "tip", 900, 720, 180, "cleared", 9101, None),
]
EDGE_OF = [("2026-12-14", "total", 800, 1000, 1), ("2026-12-20", "total", 560, 700, 1)]


async def _edge() -> dict:
    _seed()
    _seed_account(EID, "Edge", EDGE_TXS, EDGE_OF)
    return await _build(aid=EID)


async def case_build_credit_zero_is_unassigned():
    a = await _edge()
    got = [(c["month"], c["employee_id"], c["employee_name"], c["sales"]) for c in a["chatters"]]
    assert got == [("2026-12", None, "Unassigned", 2)], got


async def case_build_tracks_missing_fee_with_net_present():
    m = (await _edge())["months"][-1]
    assert (m["fee_cents"], m["fee_missing_count"], m["net_missing_count"]) == (100, 1, 0), m


async def case_build_cuts_off_rows_after_snapshot():
    a = await _edge()
    assert [(m["month"], m["mtd"], m["sales"], m["of_net_cents"]) for m in a["months"]] == [
        ("2026-12", True, 2, 800)], a["months"]
    assert max(d["day"] for d in a["days"]) <= "2026-12-15", a["days"]
    assert [(r["kind"], r["occurred_at"][:10]) for r in _frozen(a)] == [
        ("ppv_message", "2026-12-01"), ("tip", "2026-12-02")], _frozen(a)


async def case_build_outside_begin_leaves_conn_reusable():
    _seed()
    async with engine.connect() as conn:
        await sales_archive.build(conn, BID, now=NOW)
        assert not conn.in_transaction()
        async with conn.begin():
            assert (await conn.exec_driver_sql("SELECT 1")).scalar() == 1


async def case_build_inside_begin_then_store_commits():
    _seed()
    _seed_account(EID, "Edge", EDGE_TXS, EDGE_OF)
    async with engine.begin() as conn:
        a = await sales_archive.build(conn, EID, now=NOW)
        assert (await conn.get_raw_connection()).driver_connection.in_transaction
        await sales_archive.store(conn, a, "onlyfans", "u1", LEFT_AT)
    with contextlib.closing(_db()) as db:
        row = db.execute("SELECT tx_count, csv_gz FROM creator_sales_archive WHERE account_id = ?", (EID,)).fetchone()
    assert row == (2, a["csv_gz"]), row


SID = "archiveSnap"


class _RefundAfterCount:
    def __init__(self, conn):
        self.conn, self.done = conn, False

    def __getattr__(self, k):
        return getattr(self.conn, k)

    async def execute(self, stmt, *a, **kw):
        r = await self.conn.execute(stmt, *a, **kw)
        if not self.done and "count(" in str(stmt).lower():
            self.done = True
            with contextlib.closing(_db()) as db:
                db.execute("UPDATE transactions SET status = 'refunded' WHERE account_id = ?", (SID,))
        return r


async def case_build_reads_one_snapshot():
    _seed_account(SID, "Snap", [("2026-12-01 09:00:00", "ppv_message", 1000, 800, 200, "cleared", None, None)], [])
    async with engine.connect() as conn:
        proxy = _RefundAfterCount(conn)
        a = await sales_archive.build(proxy, SID, now=NOW)
    assert proxy.done
    assert a["totals"]["sales"] == 1 and [r["status"] for r in _frozen(a)] == ["cleared"], _frozen(a)


_API_SEEDED = False
API_LEFT_AT = datetime(2026, 12, 15, 13, 0)


def _seed_api_actors() -> tuple[str, str]:
    global _API_SEEDED
    import asyncio
    import uuid
    from db.engine import get_session
    from db.models import Chatter, ChatterUser, User

    async def _setup():
        async with get_session() as s:
            from sqlalchemy import select
            ua = (await s.execute(select(User).where(User.username == "arc_owner_a"))).scalar_one_or_none()
            ub = (await s.execute(select(User).where(User.username == "arc_owner_b"))).scalar_one_or_none()
            if ua is None:
                ua = User(id="arc_u_a", username="arc_owner_a", password="pw")
                s.add(ua)
            if ub is None:
                ub = User(id="arc_u_b", username="arc_owner_b", password="pw")
                s.add(ub)
            ch = (await s.execute(select(Chatter).where(Chatter.username == "arc_chat_a"))).scalar_one_or_none()
            if ch is None:
                cid = uuid.uuid4().hex
                s.add(Chatter(id=cid, username="arc_chat_a", password="pw", display_name="ArcChat",
                              created_at=NOW, last_seen_at=NOW))
                await s.flush()
                s.add(ChatterUser(chatter_id=cid, user_id=ua.id, created_at=NOW))
        _seed()
        _seed_account(EID, "Edge", EDGE_TXS, EDGE_OF)
        async with engine.begin() as conn:
            a1 = await sales_archive.build(conn, BID, now=NOW)
            await sales_archive.store(conn, a1, "onlyfans", "arc_u_a", API_LEFT_AT)
            a2 = await sales_archive.build(conn, EID, now=NOW)
            await sales_archive.store(conn, a2, "fansly", "arc_u_b", API_LEFT_AT)
        return a1["csv_gz"], a2["csv_gz"]

    if not _API_SEEDED:
        asyncio.run(_setup())
        _API_SEEDED = True
    return "arc_u_a", "arc_u_b"


def _api_client(login_path: str | None = None, username: str | None = None):
    c = _harness.make_client()
    if login_path and username:
        r = c.post(login_path, json={"username": username, "password": "pw"})
        assert r.status_code == 200, (username, r.status_code, r.text)
    return c


def case_api_left_sales_returns_404_when_flag_off():
    _seed_api_actors()
    left_iso = API_LEFT_AT.isoformat()
    os.environ.pop("LEFT_CREATOR_SALES", None)
    owner_a = _api_client("/auth/login", "arc_owner_a")
    assert owner_a.get("/admin/left-creators/sales").status_code == 404
    assert owner_a.get(f"/admin/left-creators/{BID}/sales.csv", params={"left_at": left_iso}).status_code == 404


def case_api_left_sales_auth_and_isolation():
    _seed_api_actors()
    left_iso = API_LEFT_AT.isoformat()

    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        anon = _api_client()
        assert anon.get("/admin/left-creators/sales").status_code == 401
        assert anon.get(f"/admin/left-creators/{BID}/sales.csv", params={"left_at": left_iso}).status_code == 401

        chatter = _api_client("/chatter/login", "arc_chat_a")
        assert chatter.get("/admin/left-creators/sales").status_code == 403
        assert chatter.get(f"/admin/left-creators/{BID}/sales.csv", params={"left_at": left_iso}).status_code == 403

        owner_a = _api_client("/auth/login", "arc_owner_a")
        r = owner_a.get("/admin/left-creators/sales")
        assert r.status_code == 200, (r.status_code, r.text)
        body = r.json()
        assert [c["account_id"] for c in body["creators"]] == [BID], body
        item = body["creators"][0]
        assert item["name"] == "Lola" and item["platform"] == "onlyfans" and item["left_at"] == left_iso, item
        assert _money(item["totals"]) == (7, 4600, 4600, 3440, 860, 1), item["totals"]
        assert item["totals"]["of_net_cents"] == 1400, item["totals"]
        assert [(m["month"], m["mtd"], m["revenue_cents"], m["of_net_cents"]) for m in item["months"]] == [
            ("2026-10", False, 1800, 1000), ("2026-11", False, 1200, 400), ("2026-12", True, 1600, 0)], item["months"]
        assert any(c["month"] == "2026-12" and c["mtd"] and c["employee_name"] == "Ana" and c["gross_cents"] == 1500
                   for c in item["chatters"]), item["chatters"]

        assert owner_a.get(f"/admin/left-creators/{EID}/sales.csv", params={"left_at": left_iso}).status_code == 404
        assert owner_a.get(f"/admin/left-creators/{BID}/sales.csv", params={"left_at": "2025-01-01T00:00:00"}).status_code == 404
        assert owner_a.get(f"/admin/left-creators/{BID}/sales.csv", params={"left_at": "not-a-date"}).status_code == 422


def case_api_left_sales_csv_download():
    _seed_api_actors()
    left_iso = API_LEFT_AT.isoformat()
    owner_a = _api_client("/auth/login", "arc_owner_a")
    with patch.dict(os.environ, {"LEFT_CREATOR_SALES": "1"}):
        r = owner_a.get(f"/admin/left-creators/{BID}/sales.csv", params={"left_at": left_iso})
    assert r.status_code == 200, (r.status_code, r.text)
    assert r.headers["content-type"].startswith("text/csv"), r.headers
    disp = r.headers.get("content-disposition", "")
    assert "attachment;" in disp and "filename=" in disp and ".csv" in disp, disp
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert sorted((row["kind"], row["status"]) for row in rows) == [
        ("ppv_message", "cleared"), ("ppv_message", "refunded"), ("ppv_post", "chargedback"),
        ("tip", "pending"), ("tip_post", "cleared")], rows
    assert "raw_json" not in rows[0] and "secret" not in r.text


async def case_build_preserves_native_currency_and_separates_mixed_currencies():
    eur_id = "archiveEur"
    mix_id = "archiveMix"
    with contextlib.closing(_db()) as db:
        db.execute("INSERT OR IGNORE INTO accounts (id, nickname, is_active_default) VALUES (?, 'Euro', 0), (?, 'Mix', 0)",
                   (eur_id, mix_id))
        db.execute(
            "INSERT INTO transactions (account_id, fan_id, kind, amount_cents, currency, occurred_at, status,"
            " net_cents, fee_cents, credit_employee_id) VALUES (?, 88, 'tip', 1200, 'EUR', '2026-12-02 10:00:00',"
            " 'pending', NULL, NULL, 9101)", (eur_id,))
        db.execute(
            "INSERT INTO transactions (account_id, fan_id, kind, amount_cents, currency, occurred_at, status,"
            " net_cents, fee_cents, credit_employee_id) VALUES (?, 88, 'tip', 1000, 'EUR', '2026-12-02 10:00:00',"
            " 'cleared', 800, 200, 9101), (?, 89, 'tip', 500, 'USD', '2026-12-02 11:00:00', 'cleared', 400, 100, 9101)",
            (mix_id, mix_id))
    async with engine.connect() as conn:
        eur = await sales_archive.build(conn, eur_id, now=NOW)
        mix = await sales_archive.build(conn, mix_id, now=NOW)
    assert eur["currency"] == "EUR"
    assert eur["months"][0]["currency"] == "EUR" and eur["months"][0]["gross_cents"] == 1200
    assert eur["chatters"][0]["currency"] == "EUR" and eur["chatters"][0]["net_missing_count"] == 1
    assert mix["currency"] is None
    assert mix["totals"]["gross_cents"] == 0, "mixed currencies must not be summed together"
    assert {(r["currency"], r["gross_cents"]) for r in mix["by_currency"]} == {("EUR", 1000), ("USD", 500)}
    ch_csv = sales_archive.csv_chatter_months([dict(eur, platform="fanvue", state="live", left_at=None)])
    ch_row = dict(zip(ch_csv[0], ch_csv[1]))
    assert ch_row["currency"] == "EUR" and ch_row["net_missing_count"] == 1, ch_row


async def case_build_uses_agency_sales_attribution_shift_splits():
    from pathlib import Path
    sh_id = "archiveShift"
    with contextlib.closing(_db()) as db:
        db.execute("INSERT OR IGNORE INTO users (id, username, password, is_admin) VALUES ('arc_shift_u', 'arc_shift_u', 'pw', 0)")
        db.execute("INSERT OR IGNORE INTO accounts (id, nickname, is_active_default) VALUES (?, 'ShiftModel', 0)", (sh_id,))
        db.execute("INSERT OR IGNORE INTO user_accounts (user_id, account_id) VALUES ('arc_shift_u', ?)", (sh_id,))
        db.execute("INSERT OR IGNORE INTO employees (id, user_id, display_name, is_active) VALUES (9111, 'arc_shift_u', 'C1', 1), (9112, 'arc_shift_u', 'C2', 1)")
        db.execute(
            "INSERT INTO settings_versions (user_id, tab, effective_from, config_json, created_at) VALUES"
            " ('arc_shift_u', 'time-tracking', '1970-01-01 00:00:00', '{\"enabled\": true}', '2026-01-01 00:00:00'),"
            " ('arc_shift_u', 'sales', '1970-01-01 00:00:00', '{\"attribution\": {\"messages\": \"shift\", \"posts_tips\": \"shift\"}}', '2026-01-01 00:00:00')"
        )
        db.execute(
            "INSERT INTO clock_events (agency_user_id, account_id, employee_id, in_utc, out_utc) VALUES"
            " ('arc_shift_u', ?, 9111, '2026-12-05 08:00:00', '2026-12-05 16:00:00'),"
            " ('arc_shift_u', ?, 9112, '2026-12-05 08:00:00', '2026-12-05 16:00:00')",
            (sh_id, sh_id),
        )
        db.execute(
            "INSERT INTO transactions (account_id, fan_id, kind, message_id, amount_cents, currency, occurred_at,"
            " status, net_cents, fee_cents, credit_employee_id) VALUES"
            " (?, 99, 'ppv_message', 555, 1001, 'USD', '2026-12-05 10:00:00', 'cleared', 801, 200, 9111)",
            (sh_id,),
        )
    async with engine.connect() as conn:
        a = await sales_archive.build(conn, sh_id, now=NOW)
    got = {(c["employee_id"], c["gross_cents"], c["net_cents"], c["net_missing_count"]) for c in a["chatters"]}
    assert got == {(9111, 501, 401, 0), (9112, 500, 400, 0)}, got
    compose = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text(encoding="utf-8")
    assert 'LEFT_CREATOR_SALES: "${LEFT_CREATOR_SALES:-}"' in compose


def case_csv_formula_injection_strips_leading_whitespace_and_ctrl():
    from csv_export import safe_cell
    for dangerous in ("=SUM(A1)", " =SUM(A1)", "\t=1+1", "\r\n+cmd", "\x0b@SUM(1)", "  -1+2"):
        assert safe_cell(dangerous).startswith("'"), repr(dangerous)
    for benign in ("-5", "+12.34", "100", "-", "Alice", "  hello"):
        assert safe_cell(benign) == benign, repr(benign)


if __name__ == "__main__":
    _harness.run()
