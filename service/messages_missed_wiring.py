from __future__ import annotations

from fastapi import FastAPI

import relay_hooks


def _missed(account_id: str) -> None:
    import events
    import read_flip
    import relay_coalesce
    read_flip.bust_chat_list_and_badges(account_id)
    for namespace in ("get_messages", "list_chats"):
        relay_coalesce.forget(account_id, namespace)
    events.publish({"resync": {}, "accounts": [account_id], "__account_id": account_id})


relay_hooks.messages_missed.append(_missed)


def wire(app: FastAPI) -> None:
    """Nothing to route; the hook is registered at import."""
