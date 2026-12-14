from __future__ import annotations

from contextvars import ContextVar

_agency: ContextVar[str | None] = ContextVar("training_agency", default=None)


def use(agency_user_id: str | None) -> None:
    _agency.set(agency_user_id or None)


def current() -> str | None:
    return _agency.get()
