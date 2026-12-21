from __future__ import annotations

from contextvars import ContextVar
from typing import Any

CUT_SHORT: ContextVar[dict | None] = ContextVar("vault_download_cut_short", default=None)


def mark_cut(headers: Any) -> None:
    if "Content-Length" not in headers and (mark := CUT_SHORT.get()) is not None:
        mark["cut"] = True
