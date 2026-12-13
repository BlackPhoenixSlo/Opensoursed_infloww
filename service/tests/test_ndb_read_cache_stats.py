#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import delete, event as sa_event, update  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
from _pre_enforcement import seed_pre_enforcement_install  # noqa: E402
import accounts as account_registry  # noqa: E402
import auth  # noqa: E402
import of_stats_daily  # noqa: E402
import read_cache  # noqa: E402
import stats_per_model as spm  # noqa: E402
import vault  # noqa: E402
from db.engine import engine, get_session  # noqa: E402
from db.models import (  # noqa: E402
    Account,
    Chatter,
    ChatterFolderAccess,
    ChatterUser,
    Employee,
    Fan,
    MassRun,
    Message,
    OfStatsDaily,
    SubscriberSnapshot,
    Transaction,
    UserSetting,
    VaultItem,
    VaultSend,
)

IDS = fx.seed_two_agencies()
OWNER_A_ID = IDS["agency_a_owner"]
OWNER_B_ID = IDS["agency_b_owner"]
AID_A = IDS["creator_a"]
AID_B = IDS["creator_b"]
account_registry.upsert_account(AID_A, nickname="Creator A")
account_registry.upsert_account(AID_B, nickname="Creator B")
account_registry.list_accounts = lambda: [
    {"id": AID_A, "nickname": "Creator A", "has_session": True},
    {"id": AID_B, "nickname": "Creator B", "has_session": True},
]

OWNER_A = fx.login_owner("agency_a_owner")
OWNER_B = fx.login_owner("agency_b_owner")

_sql: list[str] = []


@sa_event.listens_for(engine.sync_engine, "before_cursor_execute")
def _on_sql(_conn, _cur, statement, *_a):
    _sql.append(statement)


def _capture(fn):
    _sql.clear()
    res = fn()
    return res, list(_sql)


def _selects(stmts: list[str], substr: str | None = None) -> list[str]:
    out = [q for q in stmts if q.lstrip().upper().startswith("SELECT")]
    if substr is not None:
        sub = substr.lower()
        out = [q for q in out if sub in q.lower()]
    return out


_PM_TABLE_RE = re.compile(
    r"\b(?:transactions|tx_daily|tx_hourly|fans|messages|subscriber_snapshot|of_stats_daily|of_earnings_daily|accounts)\b",
    re.IGNORECASE,
)


def _per_model_selects(stmts: list[str]) -> list[str]:
    return [q for q in _selects(stmts) if _PM_TABLE_RE.search(q)]


def _vault_item(aid: str, mid: int, folders: list[int], at: datetime) -> VaultItem:
    raw = {
        "id": mid,
        "type": "photo",
        "listStates": [{"id": f, "type": "custom", "hasMedia": True, "name": f"f{f}"} for f in folders],
    }
    return VaultItem(
        account_id=aid,
        media_id=mid,
        kind="photo",
        raw_json=json.dumps(raw),
        of_folder_ids=json.dumps(folders),
        created_at=at,
    )


def _seed_chatter(owner_id: str, username: str, aid: str, folder_ids: list[int]):
    cid = uuid.uuid4().hex
    now = datetime.utcnow().replace(microsecond=0)

    async def _go():
        async with get_session() as s:
            s.add(Chatter(
                id=cid, username=username, password="secretpw", display_name=username,
                created_at=now, last_seen_at=now,
            ))
            s.add(ChatterUser(chatter_id=cid, user_id=owner_id, created_at=now))
            for fid in folder_ids:
                s.add(ChatterFolderAccess(
                    chatter_id=cid, account_id=aid, folder_id=fid, folder_name=f"f{fid}", created_at=now,
                ))
            await s.commit()

    asyncio.run(_go())
    c = _harness.make_client()
    r = c.post("/chatter/login", json={"username": username, "password": "secretpw"})
    assert r.status_code == 200, (r.status_code, r.text)
    return cid, c


def case_vault_media_stats_cache_hit_invalidation_and_isolation():
    read_cache.invalidate_all()
    t0 = datetime(2026, 12, 1, 12, 0, 0)

    async def _seed():
        async with get_session() as s:
            s.add_all([
                _vault_item(AID_A, 101, [12], t0),
                _vault_item(AID_A, 102, [99], t0),
                VaultSend(
                    account_id=AID_A, fan_id=1, media_id=101, message_id=9001,
                    price_cents=1000, was_purchased=True, sent_at=t0,
                ),
                VaultSend(
                    account_id=AID_A, fan_id=2, media_id=102, message_id=9002,
                    price_cents=1500, was_purchased=False, sent_at=t0,
                ),
                VaultSend(
                    account_id=AID_B, fan_id=3, media_id=201, message_id=9101,
                    price_cents=500, was_purchased=True, sent_at=t0,
                ),
            ])
            await s.commit()

    asyncio.run(_seed())

    _, ch12 = _seed_chatter(OWNER_A_ID, "rc_ch12", AID_A, [12])
    _, ch99 = _seed_chatter(OWNER_A_ID, "rc_ch99", AID_A, [99])
    asyncio.run(seed_pre_enforcement_install())

    url_a = f"/admin/vault/media-stats?account_id={AID_A}"
    url_b = f"/admin/vault/media-stats?account_id={AID_B}"

    r1, stmts1 = _capture(lambda: OWNER_A.get(url_a))
    assert r1.status_code == 200 and set(r1.json()["by_media"]) == {"101", "102"}, r1.json()
    assert _selects(stmts1, "vault_sends"), "first call must query vault_sends"

    r2, stmts2 = _capture(lambda: OWNER_A.get(url_a))
    assert r2.status_code == 200 and r2.json() == r1.json()
    assert not _selects(stmts2, "vault_sends"), f"repeat call re-queried SQLite: {stmts2}"

    tok = auth._request_user.set(auth.AuthedUser(OWNER_A_ID, "agency_a_owner", frozenset({AID_A})))
    try:
        d1, stmts_dir = _capture(lambda: asyncio.run(vault.vault_media_stats(account_id=AID_A)))
        assert not stmts_dir, f"warm direct call executed SQL: {stmts_dir}"
        d1["by_media"]["101"]["sent"] = 999
        d2 = asyncio.run(vault.vault_media_stats(account_id=AID_A))
        assert d2["by_media"]["101"]["sent"] == 1, "caller mutation corrupted cached vault_media_stats"
    finally:
        auth._request_user.reset(tok)

    rb1 = OWNER_B.get(url_b)
    assert rb1.status_code == 200 and set(rb1.json()["by_media"]) == {"201"}
    assert OWNER_B.get(url_a).status_code == 403, "cross-agency read must stay denied when cached"

    rc12_1 = ch12.get(url_a)
    assert rc12_1.status_code == 200 and set(rc12_1.json()["by_media"]) == {"101"}, rc12_1.json()
    rc12_2, stmts_ch = _capture(lambda: ch12.get(url_a))
    assert rc12_2.status_code == 200 and set(rc12_2.json()["by_media"]) == {"101"}
    assert not _selects(stmts_ch, "vault_sends"), f"repeat restricted chatter call re-queried vault_sends: {stmts_ch}"

    rc99 = ch99.get(url_a)
    assert rc99.status_code == 200 and set(rc99.json()["by_media"]) == {"102"}, rc99.json()

    async def _add_send_a():
        async with get_session() as s:
            s.add(VaultSend(
                account_id=AID_A, fan_id=4, media_id=101, message_id=9004,
                price_cents=1000, was_purchased=False, sent_at=t0 + timedelta(minutes=5),
            ))
            await s.commit()

    asyncio.run(_add_send_a())
    r3, stmts3 = _capture(lambda: OWNER_A.get(url_a))
    assert r3.json()["by_media"]["101"]["sent"] == 2, r3.json()
    assert _selects(stmts3, "vault_sends"), "vault_sends write must invalidate acct A"

    rb2, stmts_b = _capture(lambda: OWNER_B.get(url_b))
    assert rb2.status_code == 200 and set(rb2.json()["by_media"]) == {"201"}
    assert not _selects(stmts_b, "vault_sends"), f"acct A vault_sends write evicted acct B: {stmts_b}"

    async def _mark_mass_msg():
        async with get_session() as s:
            mr = MassRun(id=7701, account_id=AID_A, status="ok", started_at=t0)
            s.add(mr)
            await s.flush()
            s.add(Message(
                account_id=AID_A, fan_id=2, message_id=9002, direction="out",
                body="mass", created_at=t0, mass_run_id=7701,
            ))
            await s.commit()

    asyncio.run(_mark_mass_msg())
    r4 = OWNER_A.get(url_a)
    assert set(r4.json()["by_media"]) == {"101"}, f"mass message write did not invalidate: {r4.json()}"

    async def _drop_mass_run():
        async with get_session() as s:
            await s.execute(update(Message).where(Message.mass_run_id == 7701).values(mass_run_id=None))
            await s.execute(delete(MassRun).where(MassRun.id == 7701))
            await s.commit()

    asyncio.run(_drop_mass_run())
    assert set(OWNER_A.get(url_a).json()["by_media"]) == {"101", "102"}

    async def _move_vault_item():
        async with get_session() as s:
            await s.execute(
                update(VaultItem)
                .where(VaultItem.account_id == AID_A, VaultItem.media_id == 102)
                .values(of_folder_ids=json.dumps([12, 99]))
            )
            await s.commit()

    asyncio.run(_move_vault_item())
    assert set(ch12.get(url_a).json()["by_media"]) == {"101", "102"}, "vault_items update must invalidate restricted chatter"


def case_per_model_cache_hit_invalidation_isolation_and_default_window():
    read_cache.invalidate_all()
    t0 = datetime(2026, 11, 15, 12, 0, 0)

    async def _seed():
        async with get_session() as s:
            emp = Employee(display_name="CacheEmp", color="#112233", is_active=True, user_id=OWNER_A_ID)
            s.add(emp)
            await s.flush()
            s.add_all([
                Fan(
                    account_id=AID_A, fan_id=8001, of_username="f8001", of_display_name="F8001",
                    subscribed_at=t0 - timedelta(days=10), subscription_expires_at=t0 + timedelta(days=30),
                ),
                Transaction(
                    account_id=AID_A, fan_id=8001, kind="ppv", status="cleared",
                    amount_cents=2500, net_cents=2000, occurred_at=t0, currency="USD", source="ledger",
                ),
                Transaction(
                    account_id=AID_B, fan_id=9001, kind="ppv", status="cleared",
                    amount_cents=9900, net_cents=7920, occurred_at=t0, currency="USD", source="ledger",
                ),
                Message(
                    account_id=AID_A, fan_id=8001, message_id=88001, direction="out",
                    body="hi", price_cents=0, created_at=t0, sent_by_employee_id=emp.id,
                ),
            ])
            await s.commit()
            return emp.id

    emp_id = asyncio.run(_seed())
    win = "/admin/stats/per-model?from=2026-11-10&to=2026-11-20"

    r1, stmts1 = _capture(lambda: OWNER_A.get(win))
    assert r1.status_code == 200
    rows1 = {r["account_id"]: r for r in r1.json()["per_model"]}
    assert set(rows1) == {AID_A} and rows1[AID_A]["total_revenue_cents"] == 2500, rows1
    assert rows1[AID_A]["messages_sent"] == 1 and rows1[AID_A]["active_subs_count"] == 1, rows1
    assert _selects(stmts1), "first call must query SQLite"

    r2, stmts2 = _capture(lambda: OWNER_A.get(win))
    assert r2.status_code == 200 and r2.json() == r1.json()
    assert not _per_model_selects(stmts2), f"repeat per-model call re-queried SQLite: {stmts2}"

    rb, _ = _capture(lambda: OWNER_B.get(win))
    assert rb.status_code == 200
    rows_b = {r["account_id"]: r for r in rb.json()["per_model"]}
    assert set(rows_b) == {AID_B} and rows_b[AID_B]["total_revenue_cents"] == 9900, rows_b
    assert OWNER_B.get(f"{win}&account_id={AID_A}").status_code == 403

    re1 = OWNER_A.get(f"{win}&engagement=true").json()
    assert "ppvs_sent" in re1["per_model"][0] and "ppvs_sent" not in r1.json()["per_model"][0]
    re2, stmts_e = _capture(lambda: OWNER_A.get(f"{win}&engagement=true"))
    assert re2.json() == re1 and not _per_model_selects(stmts_e), stmts_e

    async def _write_tx():
        async with get_session() as s:
            s.add(Transaction(
                account_id=AID_A, fan_id=8001, kind="tip", status="cleared",
                amount_cents=700, net_cents=560, occurred_at=t0 + timedelta(hours=1),
                currency="USD", source="ledger",
            ))
            await s.commit()

    asyncio.run(_write_tx())
    assert OWNER_A.get(win).json()["per_model"][0]["total_revenue_cents"] == 3200

    async def _write_msg():
        async with get_session() as s:
            s.add(Message(
                account_id=AID_A, fan_id=8001, message_id=88002, direction="out",
                body="second", price_cents=0, created_at=t0 + timedelta(hours=2),
                sent_by_employee_id=emp_id,
            ))
            await s.commit()

    asyncio.run(_write_msg())
    assert OWNER_A.get(win).json()["per_model"][0]["messages_sent"] == 2

    async def _write_fan():
        async with get_session() as s:
            await s.execute(
                update(Fan).where(Fan.account_id == AID_A, Fan.fan_id == 8001)
                .values(subscription_expires_at=t0 - timedelta(days=1))
            )
            await s.commit()

    asyncio.run(_write_fan())
    assert OWNER_A.get(win).json()["per_model"][0]["active_subs_count"] is None

    async def _write_sub_snap():
        async with get_session() as s:
            s.add(SubscriberSnapshot(
                account_id=AID_A, fan_id=8002, seen_at=t0, subscribe_at=t0,
            ))
            await s.commit()

    asyncio.run(_write_sub_snap())
    assert OWNER_A.get(win).json()["per_model"][0]["new_subs_count"] == 1

    async def _write_of_stats():
        async with get_session() as s:
            for d in range(10, 21):
                s.add(OfStatsDaily(
                    account_id=AID_A, day=f"2026-11-{d:02d}", visitors=10, new_subs=1,
                    renewals=1, fetched_at=t0,
                ))
            await s.commit()

    asyncio.run(_write_of_stats())
    assert OWNER_A.get(win).json()["per_model"][0]["of_visitors"] == 110

    async def _write_of_earnings():
        await of_stats_daily._upsert_earnings(
            AID_A,
            {"2026-11-12": {"tips": (4000, 5000, 2), of_stats_daily.TOTAL: (4000, 5000, 2)}},
            t0,
        )

    asyncio.run(_write_of_earnings())
    assert OWNER_A.get(win).json()["per_model"][0]["total_revenue_cents"] == 8200

    async def _write_account():
        async with get_session() as s:
            await s.execute(update(Account).where(Account.id == AID_A).values(nickname="Renamed A"))
            await s.commit()

    asyncio.run(_write_account())
    assert OWNER_A.get(win).json()["per_model"][0]["display_name"] == "Renamed A"

    async def _set_tz(tz_name: str):
        async with get_session() as s:
            s.add(UserSetting(
                user_id=OWNER_A_ID, tab="preferences",
                config_json=json.dumps({"report_tz": tz_name}),
            ))
            await s.commit()

    async def _add_edge_tx():
        async with get_session() as s:
            s.add(Transaction(
                account_id=AID_A, fan_id=8001, kind="tip", status="cleared",
                amount_cents=1111, net_cents=888,
                occurred_at=datetime(2026, 11, 21, 2, 0, 0),
                currency="USD", source="ledger",
            ))
            await s.commit()

    asyncio.run(_add_edge_tx())
    utc_rev = OWNER_A.get("/admin/stats/per-model?from=2026-11-20&to=2026-11-20").json()["per_model"][0]["total_revenue_cents"]
    asyncio.run(_set_tz("America/New_York"))
    ny_rev = OWNER_A.get("/admin/stats/per-model?from=2026-11-20&to=2026-11-20").json()["per_model"][0]["total_revenue_cents"]
    assert utc_rev == 0 and ny_rev == 1111, (utc_rev, ny_rev)

    class _FakeDT(datetime):
        cur = datetime(2026, 11, 20, 12, 0, 10)

        @classmethod
        def utcnow(cls):
            return cls.cur

    with patch.object(spm, "datetime", _FakeDT):
        d1, stmts_d1 = _capture(lambda: OWNER_A.get("/admin/stats/per-model"))
        assert d1.status_code == 200 and _per_model_selects(stmts_d1)
        _FakeDT.cur = datetime(2026, 11, 20, 12, 0, 45)
        d2, stmts_d2 = _capture(lambda: OWNER_A.get("/admin/stats/per-model"))
        assert d2.json() == d1.json() and not _per_model_selects(stmts_d2), f"same-minute default window missed cache: {stmts_d2}"
        _FakeDT.cur = datetime(2026, 11, 20, 12, 1, 5)
        d3, stmts_d3 = _capture(lambda: OWNER_A.get("/admin/stats/per-model"))
        assert d3.status_code == 200 and _per_model_selects(stmts_d3), "next-minute default window must refresh"

        async def _write_live_tx():
            async with get_session() as s:
                s.add(Transaction(
                    account_id=AID_A, fan_id=8001, kind="tip", status="cleared",
                    amount_cents=333, net_cents=266, occurred_at=datetime(2026, 11, 20, 12, 1, 6),
                    currency="USD", source="ledger",
                ))
                await s.commit()

        asyncio.run(_write_live_tx())
        _FakeDT.cur = datetime(2026, 11, 20, 12, 1, 10)
        d4 = OWNER_A.get("/admin/stats/per-model")
        assert d4.json()["per_model"][0]["total_revenue_cents"] == d3.json()["per_model"][0]["total_revenue_cents"] + 333

    tok = auth._request_user.set(auth.AuthedUser(OWNER_A_ID, "agency_a_owner", frozenset({AID_A})))
    try:
        pm_a = asyncio.run(spm.per_model(from_="2026-11-10", to="2026-11-20", account_id=None, engagement=False))
        pm_b, stmts_pm_dir = _capture(
            lambda: asyncio.run(spm.per_model(from_="2026-11-10", to="2026-11-20", account_id=None, engagement=False))
        )
        assert not stmts_pm_dir, f"warm direct per_model call executed SQL: {stmts_pm_dir}"
        pm_a["per_model"][0]["total_revenue_cents"] = -1
        pm_c = asyncio.run(spm.per_model(from_="2026-11-10", to="2026-11-20", account_id=None, engagement=False))
        assert pm_c["per_model"][0]["total_revenue_cents"] == pm_b["per_model"][0]["total_revenue_cents"]
    finally:
        auth._request_user.reset(tok)


def case_with_cte_select_preserves_cache_and_with_dml_invalidates():
    from sqlalchemy import text
    read_cache.invalidate_all()
    st = read_cache.stamp(("saved_replies",))
    read_cache.store(("saved_replies",), ("cte_keep",), "alive", st)

    async def _cte_select():
        async with get_session() as s:
            return (await s.execute(text("WITH x AS (SELECT 1 AS n) SELECT n FROM x"))).scalar()

    assert asyncio.run(_cte_select()) == 1
    assert read_cache.get(("saved_replies",), ("cte_keep",)) == (True, "alive"), (
        "read-only WITH ... SELECT CTE must not wipe read_cache"
    )

    async def _cte_delete():
        async with get_session() as s:
            await s.execute(text("WITH d AS (SELECT -1 AS id) DELETE FROM saved_replies WHERE id IN (SELECT id FROM d)"))
            await s.commit()

    asyncio.run(_cte_delete())
    assert read_cache.get(("saved_replies",), ("cte_keep",))[0] is False, (
        "WITH ... DELETE must still invalidate target table"
    )


_harness.run(
    case_vault_media_stats_cache_hit_invalidation_and_isolation,
    case_per_model_cache_hit_invalidation_isolation_and_default_window,
    case_with_cte_select_preserves_cache_and_with_dml_invalidates,
)
