import _harness

import os
import tempfile
from datetime import datetime

from sqlalchemy import create_engine, inspect, select, text

_TMP = tempfile.mkdtemp(prefix="inv_grok_house_")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP}/test.db"

import llm_client
from db import get_session, init_db
from db.models import Base, GrokDailyCost
from db.schema_catchup import catch_up_schema


async def case_house_account_daily_cap_enforced_without_duplicate_null_rows():
    await init_db()
    day = "2026-12-16"
    now = datetime(2026, 12, 16, 12, 0, 0)
    t1 = await llm_client._reserve(day, None, 600, 1000, now, "chat")
    assert t1 == 600
    try:
        await llm_client._reserve(day, None, 600, 1000, now, "chat")
        raise AssertionError("expected LLMCapExceeded on house-account second reserve")
    except llm_client.LLMCapExceeded:
        pass
    async with get_session() as s:
        rows = (await s.scalars(
            select(GrokDailyCost).where(
                GrokDailyCost.day == day,
                GrokDailyCost.account_id.is_(None),
                GrokDailyCost.provider == "chat",
            )
        )).all()
    assert len(rows) == 1, rows
    assert rows[0].cost_cents == 600
    assert rows[0].call_count == 1
    assert rows[0].is_capped is True


async def case_schema_catchup_dedupes_house_rows_and_builds_index():
    await init_db()
    day = "2026-12-17"
    now = datetime(2026, 12, 17, 12, 0, 0)
    sync_eng = create_engine(f"sqlite:///{_TMP}/test.db")
    try:
        with sync_eng.begin() as conn:
            conn.execute(text("DROP INDEX IF EXISTS uq_grok_daily_cost_house"))
            conn.execute(text("DELETE FROM grok_daily_cost WHERE day = :d"), {"d": day})
            conn.execute(text(
                "INSERT INTO grok_daily_cost (day, account_id, provider, cost_cents, call_count, is_capped, updated_at) "
                "VALUES (:d, NULL, 'chat', 300, 2, 0, '2026-12-17 10:00:00'), "
                "(:d, NULL, 'chat', 400, 3, 0, '2026-12-17 11:00:00')"
            ), {"d": day})
        catch_up_schema(sync_eng, perf=False)
        idx_names = {ix["name"] for ix in inspect(sync_eng).get_indexes("grok_daily_cost")}
        assert "uq_grok_daily_cost_house" in idx_names, idx_names
    finally:
        sync_eng.dispose()

    t = await llm_client._reserve(day, None, 200, 1000, now, "chat")
    assert t == 900, t
    try:
        await llm_client._reserve(day, None, 200, 1000, now, "chat")
        raise AssertionError("expected LLMCapExceeded after boot dedupe")
    except llm_client.LLMCapExceeded:
        pass
    async with get_session() as s:
        rows = (await s.scalars(
            select(GrokDailyCost).where(
                GrokDailyCost.day == day,
                GrokDailyCost.account_id.is_(None),
                GrokDailyCost.provider == "chat",
            )
        )).all()
    assert len(rows) == 1 and rows[0].cost_cents == 900 and rows[0].call_count == 6 and rows[0].is_capped is True, rows


async def case_house_index_survives_dup_insert_between_dedupe_and_index_loop():
    await init_db()
    day = "2026-12-18"
    sync_eng = create_engine(f"sqlite:///{_TMP}/test.db")
    try:
        with sync_eng.begin() as conn:
            conn.execute(text("DROP INDEX IF EXISTS uq_grok_daily_cost_house"))
            conn.execute(text("DELETE FROM grok_daily_cost WHERE day = :d"), {"d": day})
            conn.execute(text(
                "INSERT INTO grok_daily_cost (day, account_id, provider, cost_cents, call_count, is_capped, updated_at) "
                "VALUES (:d, NULL, 'chat', 100, 1, 0, '2026-12-18 10:00:00'), "
                "(:d, NULL, 'chat', 100, 1, 0, '2026-12-18 11:00:00')"
            ), {"d": day})

        def racing_writer(table, _schema):
            if table == "grok_daily_cost":
                with sync_eng.begin() as conn:
                    conn.execute(text(
                        "INSERT OR IGNORE INTO grok_daily_cost "
                        "(day, account_id, provider, cost_cents, call_count, is_capped, updated_at) "
                        "VALUES (:d, NULL, 'chat', 50, 1, 0, '2026-12-18 12:00:00')"
                    ), {"d": day})

        catch_up_schema(sync_eng, perf=False, before_index=racing_writer)
        idx_names = {ix["name"] for ix in inspect(sync_eng).get_indexes("grok_daily_cost")}
        assert "uq_grok_daily_cost_house" in idx_names, idx_names
        with sync_eng.connect() as conn:
            n = conn.execute(text(
                "SELECT COUNT(*) FROM grok_daily_cost WHERE day = :d AND account_id IS NULL AND provider = 'chat'"
            ), {"d": day}).scalar()
        assert n == 1, n
    finally:
        sync_eng.dispose()


_harness.run()
