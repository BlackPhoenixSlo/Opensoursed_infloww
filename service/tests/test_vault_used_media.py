#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

from datetime import datetime  # noqa: E402

from fastapi import HTTPException  # noqa: E402

from db.engine import get_session  # noqa: E402
from db.models import Account, MassRun, Message, VaultSend  # noqa: E402
from vault import vault_used_media  # noqa: E402

T0 = datetime(2026, 10, 1, 12, 0, 0)


async def case_bought_free_and_fresh():
    aid = "acc_used"
    async with get_session() as s:
        s.add(Account(id=aid))
    async with get_session() as s:
        s.add(MassRun(id=99, account_id=aid, status="ok"))
        s.add_all([
            VaultSend(account_id=aid, fan_id=1, media_id=10, price_cents=1500, was_purchased=True, sent_at=T0),
            VaultSend(account_id=aid, fan_id=2, media_id=10, price_cents=0, sent_at=T0),
            VaultSend(account_id=aid, fan_id=1, media_id=20, price_cents=0, sent_at=T0),
            VaultSend(account_id=aid, fan_id=1, media_id=30, price_cents=1500, was_purchased=False, sent_at=T0),
            VaultSend(account_id="acc_other", fan_id=1, media_id=40, price_cents=0, sent_at=T0),
        ])
        for mid, ids, price, paid, unsent, direction in (
            (1, "[50]", 0, None, False, "out"),
            (2, "[60, 61]", 900, True, False, "out"),
            (3, "[70]", 900, False, False, "out"),
            (4, "[80]", 0, None, True, "out"),
            (5, "[90]", 0, None, False, "in"),
        ):
            s.add(Message(account_id=aid, fan_id=7, message_id=mid, direction=direction, media_ids=ids,
                          media_count=1, price_cents=price, is_paid=paid, is_unsent=unsent,
                          mass_run_id=99, created_at=T0))
    async with get_session() as s:
        s.add(VaultSend(account_id=aid, fan_id=7, media_id=80, message_id=4, price_cents=0, sent_at=T0))
    os.environ.pop("VAULT_FRESH_FILTER", None)
    try:
        await vault_used_media(account_id=aid)
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("used-media was available with the flag off")
    os.environ["VAULT_FRESH_FILTER"] = "1"
    try:
        got = await vault_used_media(account_id=aid)
    finally:
        os.environ.pop("VAULT_FRESH_FILTER", None)
    assert got == {"bought": [10, 60, 61], "sent_free": [20, 50]}, got


_harness.run()
