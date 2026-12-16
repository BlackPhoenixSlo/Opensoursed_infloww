from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import json  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

import _cell_cross_reads as x  # noqa: E402
from _cell_cross_reads import A, B, C, OWNER, _cell, _env, _get  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Transaction  # noqa: E402
import fan_insights_api  # noqa: E402
from fan_insights_api import chargeback_label, chargeback_pct, spending_power_label  # noqa: E402

SHARED, A_ONLY, B_ONLY = 1001, 1002, 1003
ROUTE = "GET /admin/fan-insights/{fan_id}"
PART = ROUTE.split(" ")[1]
LABELS = Path(__file__).resolve().parents[2] / "app" / "lib" / "__fixtures__" / "fan-insight-labels.json"


def _tx(rows) -> None:
    async def go():
        async with get_session() as s:
            for aid, fan, cents, status in rows:
                s.add(Transaction(account_id=aid, fan_id=fan, kind="tip", amount_cents=cents, status=status,
                                  occurred_at=datetime.utcnow() - timedelta(days=2), currency="USD", source="ledger"))
    asyncio.run(go())
    fan_insights_api.reset_spend_cache()


_tx([(A, SHARED, 5000, "cleared"), (A, SHARED, 1000, "cleared"), (B, SHARED, 8000, "cleared"),
     (B, SHARED, 500, "chargedback"), (C, SHARED, 4000, "cleared"),
     (A, A_ONLY, 3500, "cleared"), (B, B_ONLY, 4500, "cleared"), (B, B_ONLY, 2000, "cleared")])


def _box(fan: int = SHARED) -> dict:
    with _env():
        return _get(f"/admin/fans/{A}/{fan}/insights", OWNER)


def _parts(fan: int = SHARED, currency: str = "USD") -> dict[str, dict]:
    out = {}
    for sid in x.CELLS:
        with _cell(sid):
            out[sid] = _get(f"{PART.format(fan_id=fan)}?currency={currency}", OWNER)
    return out


def _above(total: int, fan: int = SHARED) -> int:
    n = 0
    for sid in x.CELLS:
        with _cell(sid):
            n += _get(f"{PART.format(fan_id=fan)}?currency=USD&total={total}", OWNER)["above"]
    return n


def _merge(parts: dict[str, dict]) -> dict:
    ps = list(parts.values())
    total = sum(p["spend_30d_cents"] for p in ps)
    population = sum(p["population"] for p in ps) - max(0, sum(p["held"] for p in ps) - 1)
    return {"spend_30d_cents": total, "population": population, "has_history": any(p["has_history"] for p in ps),
            "paid_cents": sum(p["paid_cents"] for p in ps), "reversed_cents": sum(p["reversed_cents"] for p in ps)}


def case_each_cell_answers_only_its_own_creators_for_the_fan():
    parts = _parts()
    assert parts["s02"] == {"spend_30d_cents": 6000, "held": True, "population": 2, "has_history": True,
                            "paid_cents": 6000, "reversed_cents": 0}, parts
    assert parts["s03"] == {"spend_30d_cents": 8000, "held": True, "population": 2, "has_history": True,
                            "paid_cents": 8500, "reversed_cents": 500}, parts


def case_drawer_route_on_a_cell_reads_only_that_cell():
    with _cell("s02"):
        body = _get(f"/admin/fans/{A}/{SHARED}/insights", OWNER)
    assert body["spending_power"]["spend_30d_cents"] == 6000 and body["spending_power"]["population"] == 2, body
    assert body["chargeback_risk"]["paid_cents"] == 6000, body


def case_merged_parts_equal_the_box_for_the_sweep_fixture():
    box = _box()
    merged = _merge(_parts())
    assert box["spending_power"]["spend_30d_cents"] == merged["spend_30d_cents"] == 14000, (box, merged)
    assert box["spending_power"]["population"] == merged["population"] == 3, (box, merged)
    assert box["chargeback_risk"]["paid_cents"] == merged["paid_cents"] == 14500, (box, merged)
    assert box["chargeback_risk"]["reversed_cents"] == merged["reversed_cents"] == 500, (box, merged)
    assert box["chargeback_risk"]["pct"] == chargeback_pct(merged["paid_cents"], merged["reversed_cents"]), box
    assert _above(14000) == 0


def case_a_fan_on_one_cell_is_not_held_elsewhere():
    parts = _parts(A_ONLY)
    assert parts["s02"]["held"] and parts["s02"]["spend_30d_cents"] == 3500, parts
    assert not parts["s03"]["held"] and parts["s03"]["spend_30d_cents"] == 0, parts
    merged, box = _merge(parts)["population"], _box(A_ONLY)["spending_power"]["population"]
    shared_fan_counted_on_both_cells = 1
    assert merged == box + shared_fan_counted_on_both_cells, (merged, box)


def case_merged_rank_and_label_equal_the_box_with_a_real_population():
    _tx([(A if i % 2 else B, 3000 + i, 1000 + 1000 * i, "cleared") for i in range(24)])
    box = _box()["spending_power"]
    merged = _merge(_parts())
    rank = 1 + _above(merged["spend_30d_cents"])
    assert merged["population"] == box["population"] == 27, (merged, box)
    label = spending_power_label(merged["spend_30d_cents"], rank, merged["population"], merged["has_history"])
    assert label == box["label"] == "Top 50%", (label, rank, box)


def case_non_usd_currency_counts_no_spend():
    parts = _parts(currency="EUR")
    for p in parts.values():
        assert p["spend_30d_cents"] == 0 and not p["held"] and p["population"] == 0 and p["paid_cents"] == 0, parts


def case_shared_label_table_matches_python():
    table = json.loads(LABELS.read_text())
    for c in table["spending_power"]:
        assert spending_power_label(*c["args"]) == c["label"], c
    for c in table["chargeback"]:
        pct = chargeback_pct(*c["args"])
        assert pct == c["pct"] and chargeback_label(pct) == c["label"], (c, pct)


_harness.run()
