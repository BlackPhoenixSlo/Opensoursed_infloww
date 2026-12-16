#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import _harness  # noqa: E402
import cdn_resign  # noqa: E402
import event_transcode_decide as etd  # noqa: E402
import events_decide as ed  # noqa: E402
import of_chat_vault_slim as slim  # noqa: E402
import proxy_health_decide as phd  # noqa: E402
from bio_pages import decide as bio_decide  # noqa: E402

settings.register_profile(
    "npt_ci",
    max_examples=50,
    derandomize=True,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile(
    "deep",
    max_examples=500,
    derandomize=False,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "npt_ci"))

_SAFE_ID = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=16)


def case_256a57caa5_echo_row_stores_direct_creator_echo_skips_queue_copies():
    @given(
        aid=_SAFE_ID,
        fan_id=st.integers(min_value=1, max_value=10**8),
        msg_id=st.integers(min_value=1, max_value=10**9),
        price=st.integers(min_value=0, max_value=200),
        text=st.text(alphabet="abcdefghijklmnopqrstuvwxyz !?", min_size=0, max_size=30),
        mids=st.lists(st.integers(min_value=1, max_value=10**7), max_size=4),
    )
    def prop(aid, fan_id, msg_id, price, text, mids):
        now = datetime(2026, 11, 23, 12, 0, 0)
        echo = etd.Echo(message_id=msg_id, fan_id=fan_id)
        m_direct = {
            "id": msg_id,
            "text": text,
            "price": price,
            "media": [{"id": mid} for mid in mids],
            "mediaCount": len(mids),
            "isFromQueue": False,
        }
        row = etd.echo_row(aid, m_direct, echo, now)
        assert row is not None
        assert row["account_id"] == aid
        assert row["fan_id"] == fan_id
        assert row["message_id"] == msg_id
        assert row["direction"] == "out"
        assert row["price_cents"] == price * 100
        assert json.loads(row["media_ids"]) == mids

        m_queue = {**m_direct, "isFromQueue": True}
        assert etd.echo_row(aid, m_queue, echo, now) is None

    prop()


def case_c615456f7d_is_inbound_dm_distinguishes_fan_dms_from_outbound_and_non_dms():
    @given(
        aid=st.integers(min_value=1, max_value=10**7),
        fan_id=st.integers(min_value=10**7 + 1, max_value=10**8),
        msg_id=st.integers(min_value=1, max_value=10**9),
    )
    def prop(aid, fan_id, msg_id):
        ev_in = {
            "__account_id": str(aid),
            "api2_chat_message": {"id": msg_id, "fromUser": {"id": fan_id}, "text": "hey"},
        }
        assert etd.is_inbound_dm(ev_in) is True

        ev_out = {
            "__account_id": str(aid),
            "api2_chat_message": {"id": msg_id, "fromUser": {"id": aid}, "text": "hi"},
        }
        assert etd.is_inbound_dm(ev_out) is False

        ev_echo = {
            "__account_id": str(aid),
            "api2_chat_message": {"id": msg_id, "chatUserId": fan_id, "text": "hi"},
        }
        assert etd.is_inbound_dm(ev_echo) is False

        ev_other = {"__account_id": str(aid), "chat_typing": {"userId": fan_id}}
        assert etd.is_inbound_dm(ev_other) is False

    prop()


def case_ba7467350f_slim_chat_row_preserves_tips_enabled_drops_junk():
    @given(
        uid=st.integers(min_value=1, max_value=10**8),
        tips_enabled=st.booleans(),
        junk_val=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=20),
    )
    def prop(uid, tips_enabled, junk_val):
        row = {
            "withUser": {
                "id": uid,
                "name": "Fan",
                "tipsEnabled": tips_enabled,
                "hugeUnusedBlob": junk_val,
            }
        }
        out = slim.slim_chat_row(row)
        assert out["withUser"]["tipsEnabled"] is tips_enabled
        assert "hugeUnusedBlob" not in out["withUser"]

    prop()


def case_560683925b_toast_key_strict_ids_reject_bools_zero_negatives_blanks():
    @given(
        aid=_SAFE_ID,
        pos_id=st.integers(min_value=1, max_value=10**9),
        str_id=_SAFE_ID,
        bad_id=st.sampled_from([True, False, 0, -1, -99, "", "   ", None, {}, []]),
    )
    def prop(aid, pos_id, str_id, bad_id):
        assert ed.toast_key(aid, {"id": pos_id}) == f"toasts:{aid}:{pos_id}"
        assert ed.toast_key(aid, {"id": f" {str_id} "}) == f"toasts:{aid}:{str_id}"
        assert ed.toast_key(aid, {"id": bad_id}) is None
        assert ed.toast_key("", {"id": pos_id}) is None

    prop()


def case_9b11768fbc_is_idle_money_covers_tips_bumps_purchases_and_subscriber_toasts():
    @given(
        aid=st.integers(min_value=1, max_value=10**7),
        fan_id=st.integers(min_value=10**7 + 1, max_value=10**8),
        msg_id=st.integers(min_value=1, max_value=10**9),
        sub_toast=st.sampled_from(["subscribed", "subscriber", "subscription"]),
    )
    def prop(aid, fan_id, msg_id, sub_toast):
        ev_tip_dm = {
            "__account_id": str(aid),
            "api2_chat_message": {"id": msg_id, "fromUser": {"id": fan_id}, "isTip": True},
        }
        assert ed.is_idle_money(ev_tip_dm) is True

        ev_plain_dm = {
            "__account_id": str(aid),
            "api2_chat_message": {"id": msg_id, "fromUser": {"id": fan_id}, "isTip": False},
        }
        assert ed.is_idle_money(ev_plain_dm) is False

        ev_bump_tip = {"__account_id": str(aid), "chat_bumped": {"fan_id": fan_id, "is_tip": True}}
        assert ed.is_idle_money(ev_bump_tip) is True

        ev_bump_plain = {"__account_id": str(aid), "chat_bumped": {"fan_id": fan_id, "is_tip": False}}
        assert ed.is_idle_money(ev_bump_plain) is False

        ev_purchase = {"__account_id": str(aid), "purchase_notified": {"fan_id": fan_id}}
        assert ed.is_idle_money(ev_purchase) is True

        ev_sub = {"__account_id": str(aid), "toasts": [{"type": sub_toast}]}
        assert ed.is_idle_money(ev_sub) is True

    prop()


def case_9777ba5f97_sees_money_scope_respects_any_scope_and_account_set():
    @given(
        aid=_SAFE_ID,
        other=st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1, max_size=10),
    )
    def prop(aid, other):
        assert ed.sees("money", frozenset({aid}), aid, any_scope=True) is True
        assert ed.sees("money", frozenset({other}), aid, any_scope=True) is False
        assert ed.sees("money", None, aid, any_scope=True) is True
        assert ed.sees("money", frozenset({aid}), aid, any_scope=False) is False

    prop()


def case_48e95bd950_bio_reveal_rejects_unsafe_schemes_allows_http_https():
    @given(
        bad_scheme=st.sampled_from(["javascript:", "data:", "vbscript:", "ftp:", "file:"]),
        slug=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=2, max_size=12),
        digits=st.text(alphabet="0123456789", min_size=1, max_size=8),
    )
    def prop(bad_scheme, slug, digits):
        loc = {"country": "US", "region": "CA"}
        assert bio_decide.reveal({"destination": f"{bad_scheme}{slug}"}, digits, loc) == (None, "")
        url, code = bio_decide.reveal({"destination": f"https://onlyfans.com/{slug}"}, digits, loc)
        assert url == f"https://onlyfans.com/{slug}/c{digits}"
        assert code == digits

    prop()


def case_776acc2bfc_bio_unknown_key_sanitizes_lone_surrogates_for_utf8():
    @given(
        codepoint=st.integers(min_value=0xD800, max_value=0xDFFF),
        prefix=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=0, max_size=6),
    )
    def prop(codepoint, prefix):
        bad_key = prefix + chr(codepoint)
        inv = bio_decide._unknown({bad_key: 1}, ("title",))
        assert inv is not None
        inv.field.encode("utf-8")
        inv.msg.encode("utf-8")

    prop()


def case_692ae695c3_proxy_health_resume_never_leaves_bad_or_threshold_unwatched():
    @given(
        down=st.booleans(),
        errors=st.integers(min_value=0, max_value=phd.DOWN_AFTER + 5),
    )
    def prop(down, errors):
        st_cur = {**phd.blank(), "down": down, "errors": errors}
        effects, nxt = phd._resume(st_cur)
        if down:
            assert not any(isinstance(e, phd.Unwatch) for e in effects)
            assert isinstance(nxt, phd.ArmRecheck)
        elif errors >= phd.DOWN_AFTER:
            assert not any(isinstance(e, phd.Unwatch) for e in effects)
            assert isinstance(nxt, phd.Wait) and nxt.then is phd.ConfirmDue
        else:
            assert any(isinstance(e, phd.Unwatch) for e in effects)
            assert nxt is None

    prop()


def case_d582eb01b8_cdn_resign_skips_resolve_when_url_already_refreshed():
    @given(
        aid=_SAFE_ID,
        media_id=st.integers(min_value=1, max_value=10**7),
        path_id=st.integers(min_value=1, max_value=10**6),
    )
    def prop(aid, media_id, path_id):
        old_u = f"https://cdn.example.com/m/{path_id}.jpg?Policy=old"
        fresh_u = f"https://cdn.example.com/m/{path_id}.jpg?Policy=new"
        resolve_calls = 0

        async def fake_via_page(account_id, mid, client, force=False):
            with cdn_resign._lock:
                cdn_resign._fresh[(account_id, cdn_resign._base(old_u))] = (fresh_u, time.monotonic() + 60.0)
            return "miss"

        async def fake_resolve(account_id, mid, client):
            nonlocal resolve_calls
            resolve_calls += 1
            return cdn_resign.vault_stills.Fresh(media=None, reason="unexpected")

        with cdn_resign._lock:
            cdn_resign._fresh.clear()
            cdn_resign._failed.clear()
        try:
            with patch.object(cdn_resign, "_via_page", fake_via_page), patch.object(
                cdn_resign, "_resolve", fake_resolve
            ):
                got = asyncio.run(cdn_resign._resign(aid, media_id, old_u, object()))
            assert got == fresh_u
            assert resolve_calls == 0
        finally:
            with cdn_resign._lock:
                cdn_resign._fresh.clear()
                cdn_resign._failed.clear()

    prop()


if __name__ == "__main__":
    _harness.run()
