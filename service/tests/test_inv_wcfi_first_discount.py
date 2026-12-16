#!/usr/bin/env python3
from __future__ import annotations

import _harness

from types import SimpleNamespace

from automations import wcfi_rate


def _settings(pct: int = 20):
    return SimpleNamespace(
        rate_discount_pct=pct,
        rate_discount_headline="",
        rate_discount_caption="special {pct}% off",
        rich_rate_on=False,
    )


def case_first_discount_rejects_negative_and_sub_floor_quotes() -> None:
    close = {"price_cents": 2000, "media_ids": [101]}
    s = _settings()
    for bad in (-500, 100, 299):
        res = wcfi_rate.first_discount_of(close, {"quoted_cents": bad}, s)
        assert res is not None
        assert res[1] >= wcfi_rate.PRICE_FLOOR_CENTS, (bad, res)
        assert 0 < res[3] < 100, (bad, res)


def case_first_discount_rejects_zero_percent_rounding() -> None:
    close = {"price_cents": 20000, "media_ids": [101]}
    res = wcfi_rate.first_discount_of(close, {"quoted_cents": 19950}, _settings(0))
    assert res is None, res


if __name__ == "__main__":
    _harness.run()
