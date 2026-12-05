#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from tempfile import TemporaryDirectory  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Transaction  # noqa: E402
from fans import fan_ppv_history  # noqa: E402

_AID = "990"
_FID = 55501


async def _seed() -> None:
    async with get_session() as s:
        if await s.get(Account, _AID) is None:
            s.add(Account(id=_AID))
        now = datetime.utcnow()
        rows = [
            ("c-cleared",  "ppv_message", 5000, "cleared",     10),
            ("c-pending",  "ppv_message", 2400, "pending",      0),
            ("c-charged",  "ppv_message", 9900, "chargedback",  2),
            ("c-refunded", "ppv_message", 4000, "refunded",     3),
            ("c-tip",      "tip",         1500, "pending",       1),
        ]
        for prov, kind, cents, status, age in rows:
            s.add(Transaction(
                account_id=_AID,
                fan_id=_FID,
                kind=kind,
                amount_cents=cents,
                currency="USD",
                occurred_at=now - timedelta(days=age),
                status=status,
                provider_transaction_id=prov,
                source="ledger",
            ))


async def case_pending_ppv_shows_and_refunds_excluded():
    await _seed()
    resp = await fan_ppv_history(_AID, _FID, limit=12)

    prices = sorted(it["price_cents"] for it in resp["items"])
    assert prices == [2400, 5000], f"expected [2400, 5000], got {prices}"

    summary = resp["summary"]
    assert summary["count"] == 2, summary
    assert summary["max_cents"] == 5000, summary
    assert summary["messages_cents"] == 7400, summary
    assert summary["tips_cents"] == 1500, summary
    assert summary["posts_cents"] == 0, summary
    assert summary["tips_count"] == 1, summary
    assert summary["last"]["kind"] == "ppv_message" and summary["last"]["cents"] == 2400, summary
    assert summary["highest"]["kind"] == "ppv_message" and summary["highest"]["cents"] == 5000, summary


async def case_summary_covers_whole_ledger_not_page():
    fid = 55502
    now = datetime.utcnow()
    async with get_session() as s:
        if await s.get(Account, _AID) is None:
            s.add(Account(id=_AID))
        for i, cents in enumerate([1000, 3000, 2000, 9000]):
            s.add(Transaction(
                account_id=_AID, fan_id=fid, kind="ppv_message", amount_cents=cents,
                currency="USD", occurred_at=now - timedelta(days=10 + i), status="cleared",
                provider_transaction_id=f"w-ppv-{i}", source="ledger",
            ))
        for i, cents in enumerate([500, 1500]):
            s.add(Transaction(
                account_id=_AID, fan_id=fid, kind="tip", amount_cents=cents,
                currency="USD", occurred_at=now - timedelta(days=i), status="cleared",
                provider_transaction_id=f"w-tip-{i}", source="ledger",
            ))
        s.add(Transaction(
            account_id=_AID, fan_id=fid, kind="tip", amount_cents=20000,
            currency="USD", occurred_at=now - timedelta(hours=1), status="refunded",
            provider_transaction_id="w-tip-refunded", source="ledger",
        ))
    resp = await fan_ppv_history(_AID, fid, limit=2)

    assert [it["price_cents"] for it in resp["items"]] == [3000, 1000], resp["items"]
    summary = resp["summary"]
    assert summary["count"] == 4, summary
    assert summary["max_cents"] == 9000, summary
    assert summary["avg_cents"] == 3750, summary
    assert summary["tips_count"] == 2 and summary["tips_cents"] == 2000, summary
    assert summary["last"]["kind"] == "tip" and summary["last"]["cents"] == 500, summary
    assert summary["highest"]["kind"] == "ppv_message" and summary["highest"]["cents"] == 9000, summary
    assert summary["highest"]["at"], summary


async def case_empty_ledger_has_no_last_or_highest():
    resp = await fan_ppv_history(_AID, 55599, limit=12)
    summary = resp["summary"]
    assert resp["items"] == [], resp
    assert summary["count"] == 0 and summary["avg_cents"] == 0 and summary["tips_count"] == 0, summary
    assert summary["last"] is None and summary["highest"] is None, summary


async def case_mixed_currency_has_no_aggregate_or_extrema():
    aid = "991"
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid))
        for currency, cents in (("EUR", 1500), ("USD", 2000)):
            s.add(Transaction(
                account_id=aid, fan_id=_FID, kind="ppv_message", currency=currency,
                amount_cents=cents, status="cleared", occurred_at=datetime.utcnow(),
                provider_transaction_id=f"mixed-{currency}", source="ledger",
            ))
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        with patch.multiple(accounts, SESSIONS_DIR=root, ACCOUNTS_DIR=root / "accounts"):
            accounts.upsert_account(aid, platform="privacy")
            resp = await fan_ppv_history(aid, _FID, limit=12)
    assert resp["currency"] is None, resp
    assert resp["items"] == [], resp
    assert resp["summary"]["total_cents"] == 0, resp
    assert resp["summary"]["last"] is None and resp["summary"]["highest"] is None, resp


_harness.run(
    case_pending_ppv_shows_and_refunds_excluded,
    case_summary_covers_whole_ledger_not_page,
    case_empty_ledger_has_no_last_or_highest,
    case_mixed_currency_has_no_aggregate_or_extrema,
)
