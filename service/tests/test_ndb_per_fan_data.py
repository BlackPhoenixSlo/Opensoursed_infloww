#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import event  # noqa: E402

import fan_data  # noqa: E402
from db.engine import engine, get_session, init_db  # noqa: E402
from db.models import Account, Base, Fan, FanProfile  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV = "0200_ndb_ai_replies_index"
REV = "0201_ndb_fans_spend_order_index"
INDEX = "ix_fans_acct_spend_fan"
AID = "ndb_pfd_a"


def _seed() -> None:
    async def go():
        async with get_session() as s:
            s.add(Account(id=AID, nickname="PFD A"))
            for i in range(1, 35):
                spend = 5000 - (i // 3) * 500 if i <= 20 else 0
                if i != 30:
                    s.add(Fan(
                        account_id=AID, fan_id=1000 + i, of_display_name=f"F{i}",
                        of_username=f"u{i}", lifetime_spend_cents=spend,
                    ))
                s.add(FanProfile(account_id=AID, fan_id=1000 + i, original_name=f"Orig{i}", short_bio=f"bio{i}"))
            for i in range(50, 70):
                s.add(Fan(
                    account_id=AID, fan_id=1000 + i, of_display_name=f"NoProf{i}",
                    of_username=f"np{i}", lifetime_spend_cents=99999,
                ))
            await s.commit()

    asyncio.run(go())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute("PRAGMA analysis_limit=400")
        c.execute("PRAGMA optimize=0x10002")
        c.commit()
    finally:
        c.close()


_seed()


def _plan(sql: str, params) -> list[str]:
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        p = tuple(params) if isinstance(params, (list, tuple)) else ()
        return [r[3] for r in c.execute(f"EXPLAIN QUERY PLAN {sql}", p).fetchall()]
    finally:
        c.close()


def case_per_fan_data_uses_spend_order_index_and_preserves_pagination_parity():
    captured: list[tuple[str, object]] = []

    def _cap(_conn, _cur, stmt, params, _ctx, _em):
        if "FROM fans" in stmt or "FROM fan_profiles" in stmt:
            captured.append((stmt, params))

    event.listen(engine.sync_engine, "before_cursor_execute", _cap)
    try:
        profs, _ = asyncio.run(fan_data._load_profiles(AID, limit=10, offset=0))
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", _cap)

    assert len(profs) == 10
    assert len(captured) == 1, f"expected single spend-ordered query when positive spend fills page: {captured}"
    plan = _plan(captured[0][0], captured[0][1])
    assert any(INDEX in line for line in plan), plan
    assert not any("TEMP B-TREE FOR ORDER BY" in line for line in plan), plan

    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        expected_ids = [
            r[0] for r in c.execute(
                "SELECT fp.fan_id FROM fan_profiles fp "
                "LEFT OUTER JOIN fans f ON f.account_id = fp.account_id AND f.fan_id = fp.fan_id "
                "WHERE fp.account_id = ? "
                "ORDER BY COALESCE(f.lifetime_spend_cents, 0) DESC, fp.fan_id ASC",
                (AID,),
            ).fetchall()
        ]
    finally:
        c.close()

    for page_size in (7, 10, 20, 50):
        got: list[int] = []
        off = 0
        while True:
            page, _ = asyncio.run(fan_data._load_profiles(AID, limit=page_size, offset=off))
            if not page:
                break
            got.extend(int(p.fan_id) for p in page)
            off += len(page)
        assert got == expected_ids, (page_size, got, expected_ids)


def case_boot_adds_index_and_migration_roundtrip():
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        c.execute(f"DROP INDEX IF EXISTS {INDEX}")
        c.commit()
    finally:
        c.close()
    asyncio.run(init_db())
    c = sqlite3.connect(str(_harness.DB_PATH))
    try:
        ix = {r[1] for r in c.execute("PRAGMA index_list(fans)")}
    finally:
        c.close()
    assert INDEX in ix, ix

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads

    with tempfile.TemporaryDirectory(prefix="ndb_pfd_mig_") as td:
        url = f"sqlite:///{Path(td) / 'old.db'}"
        e = sa.create_engine(url)
        Base.metadata.create_all(e)
        with e.begin() as conn:
            conn.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX}"))

        prev_url = os.environ.get("CHATTERLY_DB_URL")
        os.environ["CHATTERLY_DB_URL"] = url
        try:
            command.stamp(cfg, PREV)
            command.upgrade(cfg, REV)
            assert INDEX in {i["name"] for i in sa.inspect(e).get_indexes("fans")}
            command.downgrade(cfg, PREV)
            assert INDEX not in {i["name"] for i in sa.inspect(e).get_indexes("fans")}
            command.upgrade(cfg, REV)
            assert INDEX in {i["name"] for i in sa.inspect(e).get_indexes("fans")}
        finally:
            if prev_url is None:
                os.environ.pop("CHATTERLY_DB_URL", None)
            else:
                os.environ["CHATTERLY_DB_URL"] = prev_url
        e.dispose()


_harness.run(
    case_per_fan_data_uses_spend_order_index_and_preserves_pagination_parity,
    case_boot_adds_index_and_migration_roundtrip,
)
