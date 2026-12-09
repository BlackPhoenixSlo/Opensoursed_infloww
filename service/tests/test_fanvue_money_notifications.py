#!/usr/bin/env python3
from __future__ import annotations

import base64
import dataclasses
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_money_notes_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_revenue  # noqa: E402
import platforms  # noqa: E402
from fanvue_revenue import Sale  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
from fake_fanvue import FakeFanvue, _uuid  # noqa: E402

A, B = _uuid(0xA, 1), _uuid(0xB, 1)
MSG = {"purchase_type": "message"}
account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_AMOUNT = re.compile(r"\$\s?([\d,]+(?:\.\d{1,2})?)")
_KIND = {9: {"ppv_message", "ppv_post"}, 11: {"tip", "tip_post"}}


def _amount_cents(text: str) -> int | None:
    m = _AMOUNT.search(text)
    return None if m is None else round(float(m[1].replace(",", "")) * 100)


def _strip(fake: FakeFanvue, aid: str = A) -> list[dict]:
    c = fake.client(aid)
    return [row for tab in ("purchases", "tip") for row in c.notifications(type=tab, limit=50)["list"]]


def _fresh() -> FakeFanvue:
    fake = FakeFanvue.seeded()
    fake.creators[A].notifications.clear()
    return fake


def _note(fake: FakeFanvue, n: int, code: int, fan: str | None, data: dict) -> None:
    fake.add_notification(A, _uuid(0x44, n), datetime(2026, 11, 30, 12, n, tzinfo=timezone.utc), code,
                          originator=fan, data=data)


def case_every_seeded_money_notification_is_one_seeded_sale_by_fan_kind_amount_and_time():
    fake = FakeFanvue.seeded()
    c = fake.creators[A]
    sales = [s for s in map(fanvue_revenue.parse_earning, c.earnings) if isinstance(s, Sale)]
    money = [n for n in c.notifications if n["eventType"] in _KIND]
    assert len(money) == 3, money
    matched = set()
    for n in money:
        when = datetime.fromisoformat(n["createdAt"].replace("Z", "+00:00")).replace(tzinfo=None)
        kinds = {"ppv_" + n["data"]["purchase_type"]} if n["eventType"] == 9 else _KIND[11]
        hits = [s for s in sales if s.buyer == n["originator"]["uuid"] and s.kind in kinds
                and s.gross == n["data"]["price"] and s.occurred_at == when]
        assert len(hits) == 1, (n, sales)
        matched.add(hits[0].order_id)
    assert len(matched) == 3, matched


def case_a_purchase_and_a_tip_show_the_notification_price():
    assert platforms.Lack.TIP_LEDGER not in platforms.get("fanvue").lacks
    rows = _strip(FakeFanvue.seeded())
    by_type = {t: [r["text"] for r in rows if r["type"] == t] for t in ("purchases", "tip")}
    assert by_type == {"purchases": ["Quartz Pilot purchased your content for $20.00"],
                       "tip": ["Quartz Pilot sent you a $5.00 tip", "Orchid Wanderer sent you a $3.00 tip"]}, by_type


def case_the_shown_amount_is_data_price_never_the_fan_paid_total():
    fake = _fresh()
    fan = _uuid(0xF, 1)
    _note(fake, 1, 9, fan, {"price": 300, "total": 433, "purchase_type": "message", "tax_behavior": "y"})
    [row] = _strip(fake)
    assert row["text"] == "Orchid Wanderer purchased your content for $3.00", row
    assert _amount_cents(row["text"]) == 300, row


def case_a_purchase_with_no_usable_price_is_label_only_never_zero():
    fake = _fresh()
    fan = _uuid(0xF, 1)
    for n, data in enumerate(({}, {"price": 0}, {"price": None}, {"price": "300"}, {"price": -5}, {"price": 2.5},
                                {"price": True})):
        _note(fake, n, 9, fan, MSG | data)
    rows = _strip(fake)
    assert [r["text"] for r in rows] == ["Orchid Wanderer purchased your content"] * 7, rows


def case_a_dollar_in_a_fan_name_or_message_never_reads_as_the_amount():
    fake = _fresh()
    fan = _uuid(0xF, 0x55)
    fake.add_fan(A, fan, "cash_fan", "$5 Dan")
    _note(fake, 1, 9, fan, MSG | {"price": 1500, "text": "worth $50"})
    _note(fake, 2, 11, fan, {"price": 700, "text": "here's $7, $ 8 and $,9"})
    _note(fake, 3, 9, fan, {"text": "$1"})
    rows = {r["type"] + str(i): r["text"] for i, r in enumerate(_strip(fake))}
    assert rows == {"purchases0": "5 Dan purchased your content: 1",
                    "purchases1": "5 Dan purchased your content for $15.00: worth 50",
                    "tip2": "5 Dan sent you a $7.00 tip: here's 7,  8 and ,9"}, rows
    assert _amount_cents(rows["purchases1"]) == 1500, rows


def case_a_comment_keeps_its_dollar_sign():
    fake = _fresh()
    _note(fake, 1, 6, _uuid(0xF, 1), {"text": "worth $50"})
    [row] = fake.client(A).notifications(limit=5)["list"]
    assert row["text"] == "Orchid Wanderer commented on your post: worth $50", row


def case_a_purchase_shows_its_price_only_for_a_proven_banked_kind():
    fake = _fresh()
    fan = _uuid(0xF, 1)
    for n, kind in enumerate(("post", "subscription", None, "message")):
        _note(fake, n, 9, fan, {"price": 1000, "purchase_type": kind})
    assert [r["text"] for r in _strip(fake)] == ["Orchid Wanderer purchased your content for $10.00",
                                                 *["Orchid Wanderer purchased your content"] * 2,
                                                 "Orchid Wanderer purchased your content for $10.00"]
    with patch.object(fanvue_revenue, "BANKING_SOURCES", frozenset({"tip"})):
        assert all("$" not in r["text"] for r in _strip(fake)), _strip(fake)


def case_a_non_string_message_on_a_money_row_is_dropped():
    fake = _fresh()
    fan = _uuid(0xF, 1)
    _note(fake, 1, 11, fan, {"price": 700, "text": ["$7"]})
    _note(fake, 2, 9, fan, {"text": {"a": "$7"}})
    assert sorted(r["text"] for r in _strip(fake)) == ["Orchid Wanderer purchased your content",
                                                       "Orchid Wanderer sent you a $7.00 tip"]


def case_cents_format_exactly_at_any_size():
    fake = _fresh()
    _note(fake, 1, 9, _uuid(0xF, 1), MSG | {"price": 10_000_000_000_000_001})
    _note(fake, 2, 9, _uuid(0xF, 1), MSG | {"price": 5})
    assert [r["text"] for r in _strip(fake)] == ["Orchid Wanderer purchased your content for $0.05",
                                                 "Orchid Wanderer purchased your content for $100000000000000.01"]


def case_tip_ledger_is_read_per_account_and_a_held_tip_shows_no_dollar():
    fake = FakeFanvue.seeded()
    fake.add_notification(B, _uuid(0x45, 1), datetime(2026, 11, 30, tzinfo=timezone.utc), 11, originator=_uuid(0xF, 3),
                          data={"price": 400})
    held = dataclasses.replace(platforms.FANVUE, lacks=platforms.FANVUE.lacks | {platforms.Lack.TIP_LEDGER})
    account_registry.save_meta(B, {"id": B, "platform": "fanvue_tip_held", "nickname": "Lumen"})
    with patch.dict(platforms._BY_KEY, {"fanvue_tip_held": held}):
        assert [r["text"] for r in _strip(fake, B)] == ["Cedar Echo sent a tip"]
        assert [r["text"] for r in _strip(fake) if r["type"] == "tip"] == ["Quartz Pilot sent you a $5.00 tip",
                                                                           "Orchid Wanderer sent you a $3.00 tip"]


_harness.run()
