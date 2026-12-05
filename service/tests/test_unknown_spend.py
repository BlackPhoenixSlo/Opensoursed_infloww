#!/usr/bin/env python3
import _harness

_harness.bootstrap()

from dataclasses import replace  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import accounts  # noqa: E402
from automations import _skiplist, autoreply, full_ai_owner_io  # noqa: E402
from automations.full_ai_owner import OwnerFacts, who_owns  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, Message  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="unknown_spend_")
accounts.SESSIONS_DIR = Path(_TMP.name)
accounts.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"

U, P = "5710001", "5710002"
FAN = 7_810_001
for aid in (U, P):
    accounts.save_meta(aid, {"id": aid, "nickname": aid, "platform": "onlyfans" if aid == U else "privacy"})


async def _seed_promo_peer():
    async with get_session() as s:
        for n, aid in enumerate((U, P)):
            s.add(Account(id=aid, nickname=aid, color="#aaaaaa"))
            s.add(Fan(account_id=aid, fan_id=FAN, source="creator_we_follow", lifetime_spend_cents=0))
            s.add(Message(account_id=aid, fan_id=FAN, message_id=100 + n, direction="in",
                          body="sub to me onlyfans.com/x", created_at=datetime.utcnow()))


async def case_skiplist_never_reads_a_non_usd_payer_as_promo_spam():
    await _seed_promo_peer()
    assert await _skiplist.load_promo_spam_ids(U) == {FAN}
    assert await _skiplist.load_promo_spam_ids(P) == set()


async def case_autoreply_spend_caps_never_pass_unknown_spend():
    now = datetime.utcnow()
    cfg = {"new_fans_enabled": True, "new_fan_hours": 24, "new_fan_max_spend_cents": 1_000}
    for aid, kept in ((U, 1), (P, 0)):
        fan = Fan(account_id=aid, fan_id=FAN + 1, lifetime_spend_cents=0, subscribed_at=now - timedelta(hours=1))
        out, stats, _client, _refused = await autoreply._audience(aid, cfg, [(fan, now)], now)
        assert (len(out), stats["skipped_audience"]) == (kept, 1 - kept), (aid, out, stats)


def case_full_ai_reads_non_usd_spend_as_unknown_never_top_spend():
    fan = Fan(account_id=P, fan_id=FAN, lifetime_spend_cents=150000)
    assert full_ai_owner_io.spend_of(U, fan) == 150000 and full_ai_owner_io.spend_of(P, fan) is None
    facts = OwnerFacts(off=None, listed=True, hard_skip=False, audience_ok=True, human=None, human_at=None,
                       walk_advancing=False, spend_cents=None, top_spend_cents=1)
    assert who_owns(facts) is None
    assert who_owns(replace(facts, spend_cents=1)).reason == "top_spend"


_harness.run()
