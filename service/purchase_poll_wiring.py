from __future__ import annotations

from fastapi import FastAPI

import relay_hooks


def _reconnected(account_id: str) -> None:
    import purchase_poll
    purchase_poll.socket_reconnected(account_id)


relay_hooks.socket_reconnected.append(_reconnected)
relay_hooks.socket_replaced.append(_reconnected)


def wire(app: FastAPI) -> None:
    """Nothing to route; the hook is registered at import."""
