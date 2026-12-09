from __future__ import annotations

from typing import Any

from fake_fanvue_base import _Response, q_size

ORDER_IDS_MAX = 100


class EarningsFakeMixin:
    rejected_cursors: frozenset[str] = frozenset()


    def _earnings(self, c: Any, q: dict[str, Any]) -> _Response:
        wanted = None if q.get("transactionOrderIds") is None else set(str(q["transactionOrderIds"]).split(","))
        if wanted is not None and not 1 <= len(wanted) <= ORDER_IDS_MAX:
            return _Response(400, {"error": "invalid_transaction_order_ids"})
        if not str(q.get("cursor") or 0).isdigit() or q.get("cursor") in self.rejected_cursors:
            return _Response(400, {"error": "invalid_cursor"})
        rows = sorted((r for r in self._dated(c.earnings, q) if q.get("source") in (None, r["source"])
                       and (wanted is None or r["transactionOrderId"] in wanted)),
                      key=lambda r: (r["date"], r["transactionOrderId"]), reverse=True)
        return self._offset_page(rows, q_size(q), q)
