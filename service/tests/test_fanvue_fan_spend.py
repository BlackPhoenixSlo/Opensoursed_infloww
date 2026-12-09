#!/usr/bin/env python3
import os
import tempfile
from pathlib import Path

import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

from datetime import datetime, timedelta  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_fan_spend_")
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"

from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Transaction  # noqa: E402
from fan_insights_api import fan_insights  # noqa: E402
from fans import fans_spend_batch  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

FV, OF, FANSLY = "fvs-creator", "fvs-of", "fvs-fansly"
for _aid, _key in ((FV, "fanvue"), (OF, "onlyfans"), (FANSLY, "fansly")):
    account_registry.save_meta(_aid, {"id": _aid, "platform": _key})


async def _seed(aid: str, fans: dict[int, dict], txs: list[tuple[int, int, str]]) -> None:
    at = datetime.utcnow() - timedelta(days=1)
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        for fid, cols in fans.items():
            s.add(Fan(account_id=aid, fan_id=fid, **cols))
        for i, (fid, cents, status) in enumerate(txs):
            s.add(Transaction(account_id=aid, fan_id=fid, kind="ppv_message", amount_cents=cents, net_cents=cents * 8 // 10,
                              occurred_at=at, status=status, provider_transaction_id=f"{aid}-{fid}-{i}", source="ledger"))


async def _spend(aid: str, *fids: int) -> dict:
    return (await fans_spend_batch(aid, ids=",".join(map(str, fids))))["spend"]


async def case_a_fanvue_fan_with_no_banked_sale_and_no_platform_total_is_null_not_zero():
    await _seed(FV, {101: {}, 102: {"lifetime_spend_cents": 0}}, [])
    out = await _spend(FV, 101, 102)
    assert out["101"]["spend_cents"] is None, out
    assert out["102"]["spend_cents"] is None, out
    assert (await fan_insights(FV, 101))["total_spend_cents"] is None


async def case_banked_pending_and_cleared_sales_sum_and_reversed_or_failed_ones_do_not():
    await _seed(FV, {201: {"lifetime_spend_cents": 2000}},
                [(201, 1500, "pending"), (201, 500, "cleared"), (201, 900, "refunded"), (201, 700, "chargedback"),
                 (201, 300, "failed")])
    out = await _spend(FV, 201)
    assert out["201"]["spend_cents"] == 2000, out
    assert out["201"]["last_purchase_at"] is not None, out
    ins = await fan_insights(FV, 201)
    assert ins["total_spend_cents"] == 2000, ins
    assert ins["spending_power"]["spend_30d_cents"] == 2000, ins


async def case_a_banked_sale_for_a_fan_with_no_fan_row_still_reads_the_banked_sum():
    await _seed(FV, {}, [(301, 1999, "pending")])
    assert (await _spend(FV, 301))["301"]["spend_cents"] == 1999


async def case_only_reversed_rows_banked_reads_null():
    await _seed(FV, {401: {}}, [(401, 800, "refunded")])
    assert (await _spend(FV, 401))["401"]["spend_cents"] is None


async def case_onlyfans_and_fansly_keep_zero_and_the_lifetime_counter_and_no_insights_field():
    for aid in (OF, FANSLY):
        await _seed(aid, {601: {}, 602: {"lifetime_spend_cents": 700}}, [(602, 9999, "cleared")])
        out = await _spend(aid, 601, 602)
        assert out["601"]["spend_cents"] == 0, (aid, out)
        assert out["602"]["spend_cents"] == 700, (aid, out)
        assert "total_spend_cents" not in await fan_insights(aid, 602), aid


async def case_a_partial_refund_marker_lowers_30d_spend_only_on_fanvue():
    fans = {FV: 701, OF: 702, FANSLY: 703}
    for aid, fid in fans.items():
        await _seed(aid, {fid: {}}, [])
        async with get_session() as s:
            s.add(Transaction(account_id=aid, fan_id=fid, kind="ppv_message", amount_cents=1000, net_cents=800,
                              occurred_at=datetime.utcnow() - timedelta(days=1), status="cleared",
                              provider_transaction_id=f"{aid}-{fid}-partial", source="ledger",
                              raw_json='{"partialRefunds": [400]}'))
            await s.commit()
    got = {aid: (await fan_insights(aid, fid))["spending_power"]["spend_30d_cents"] for aid, fid in fans.items()}
    assert got == {FV: 600, OF: 1000, FANSLY: 1000}, got


async def case_one_fan_id_on_fanvue_and_onlyfans_adjusts_only_the_fanvue_row_whichever_account_asks():
    for aid in (FV, OF):
        await _seed(aid, {711: {}}, [])
        async with get_session() as s:
            s.add(Transaction(account_id=aid, fan_id=711, kind="ppv_message", amount_cents=1000, net_cents=800,
                              occurred_at=datetime.utcnow() - timedelta(days=1), status="cleared",
                              provider_transaction_id=f"{aid}-711-shared", source="ledger",
                              raw_json='{"partialRefunds": [400]}'))
    got = {aid: (await fan_insights(aid, 711))["spending_power"]["spend_30d_cents"] for aid in (FV, OF)}
    assert got == {FV: 1600, OF: 1600}, got

if __name__ == "__main__":
    _harness.run()
