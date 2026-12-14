from __future__ import annotations

from fastapi import FastAPI

import relay_hooks


def _start() -> None:
    import boot_defer
    import relay_host
    from automations import auto_mute_never_buyers as amn
    relay_host.spawn_bg(boot_defer.after_ready(relay_host.periodic, "auto mute cadence", amn.TICK_S, amn.tick,
                                               first_after_s=amn.FIRST_AFTER_S), "auto-mute-cadence")


def _mute(account_id: str, chat_id: int, muted: bool) -> None:
    from automations import auto_mute_never_buyers as amn
    amn.on_mute(account_id, chat_id, muted)


relay_hooks.mute.append(_mute)
relay_hooks.background_loops.append(_start)


def wire(app: FastAPI) -> None:
    pass
