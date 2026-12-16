#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import _harness  # noqa: E402
import events_decide as ed  # noqa: E402
import fanvue_revenue_decide as frd  # noqa: E402
import of_pacing  # noqa: E402
import read_flip  # noqa: E402
import relay_cache  # noqa: E402
import script_fill_decide as sfd  # noqa: E402
import toolbox_decide as tbd  # noqa: E402
import ultra_decide as ud  # noqa: E402
from automations import wcfi_bot, wcfi_settings  # noqa: E402
from of_client import OFAPIError  # noqa: E402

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


def case_ea9a8a9a69_toast_rows_dedupes_ids_and_passes_keyless_items():
    @given(
        aid=_SAFE_ID,
        ids=st.lists(st.integers(min_value=1, max_value=100), min_size=1, max_size=6),
    )
    def prop(aid, ids):
        items = [{"id": i, "type": "tip"} for i in ids] + [{"id": ids[0], "type": "tip"}, {"type": "other"}]
        rows = ed.toast_rows(aid, {"toasts": items})
        keyed_rows = [r for r in rows if r["provider_event_id"] is not None]
        unique_ids = set(ids)
        assert len(keyed_rows) == len(unique_ids)
        assert {r["provider_event_id"] for r in keyed_rows} == {f"toasts:{aid}:{i}" for i in unique_ids}
        keyless = [r for r in rows if r["provider_event_id"] is None]
        assert len(keyless) == 1
        assert keyless[0]["payload"]["toasts"] == [{"type": "other"}]

    prop()


def case_552f7f0529_bump_frame_propagates_is_tip_flag_iff_truthy():
    @given(
        aid=st.integers(min_value=1, max_value=10**7),
        fan_id=st.integers(min_value=10**7 + 1, max_value=10**8),
        msg_id=st.integers(min_value=1, max_value=10**9),
        is_tip=st.booleans(),
    )
    def prop(aid, fan_id, msg_id, is_tip):
        ev = {
            "__account_id": str(aid),
            "api2_chat_message": {
                "id": msg_id,
                "fromUser": {"id": fan_id},
                "isTip": is_tip,
                "createdAt": "2026-12-11T10:00:00Z",
            },
        }
        bf = ed.bump_frame(str(aid), ev, None)
        assert bf is not None
        assert bf["chat_bumped"].get("is_tip", False) is is_tip

    prop()


def case_1026c80ece_fanvue_reversed_by_chargeback_dominates_in_any_order():
    @given(
        n_refunds=st.integers(min_value=0, max_value=4),
        cb_pos=st.integers(min_value=0, max_value=4),
    )
    def prop(n_refunds, cb_pos):
        refunds = [(f"r{i}", 100, frd.REVERSED["refund"]) for i in range(n_refunds)]
        assert frd._reversed_by(tuple(refunds)) == frd.REVERSED["refund"]
        pos = min(cb_pos, len(refunds))
        mixed = refunds[:pos] + [("cb", 100, frd.REVERSED["chargeback"])] + refunds[pos:]
        assert frd._reversed_by(tuple(mixed)) == frd.REVERSED["chargeback"]

    prop()


def case_ace65ffbb3_script_fill_set_prices_ignores_out_of_range_bounds_and_flags_template_only_when_used():
    @given(
        oob_prior=st.integers(min_value=sfd.MAX_PRICE_CENTS + 100, max_value=sfd.MAX_PRICE_CENTS + 5000),
        hint=st.integers(min_value=sfd.MIN_PRICE_CENTS, max_value=sfd.MAX_PRICE_CENTS),
    )
    def prop(oob_prior, hint):
        opt0 = {"id": 1, "step": 1, "role": sfd.PAID, "price_cents": oob_prior, "bound": None, "hint": None, "flags": []}
        opt1 = {"id": 2, "step": 2, "role": sfd.PAID, "price_cents": 0, "bound": None, "hint": hint, "flags": []}
        out = sfd._set_prices([opt0, opt1], {2: sfd.MIN_PRICE_CENTS})
        assert out[2] == hint
        assert "template_price" in opt1["flags"]

        opt_hi = {"id": 3, "step": 1, "role": sfd.PAID, "price_cents": sfd.MAX_PRICE_CENTS, "bound": None, "hint": None, "flags": []}
        opt_low_hint = {"id": 4, "step": 2, "role": sfd.PAID, "price_cents": 0, "bound": None, "hint": sfd.MIN_PRICE_CENTS, "flags": []}
        sfd._set_prices([opt_hi, opt_low_hint], {4: sfd.MIN_PRICE_CENTS})
        assert "template_price" not in opt_low_hint["flags"]

    prop()


def case_bb1b60957b_relay_cache_holds_only_in_cells_mode():
    @given(
        aid=_SAFE_ID,
        cells_on=st.booleans(),
    )
    def prop(aid, cells_on):
        key = ("list_chats", aid, ("all", 0))
        now = time.monotonic()
        with patch.object(relay_cache, "_held_for", {("list_chats", ("all", 0)): 600.0}), patch.object(
            relay_cache, "_cells_hold", lambda: cells_on
        ):
            assert relay_cache._holds(key) is cells_on
            expired_at = now - 10.0
            assert relay_cache._held_dead(key, expired_at, now) is (not cells_on)

    prop()


def case_58d862e627_toolbox_shape_result_emits_older_before_even_when_at_is_none():
    @given(
        base_id=st.integers(min_value=1, max_value=10_000),
        n_rows=st.integers(min_value=60, max_value=80),
    )
    def prop(base_id, n_rows):
        tool = tbd.Tool(
            "chat_read",
            "desc",
            "GET",
            "/t",
            tbd.Args,
            "read",
            shape=tbd.Shape(rows="messages", max_rows=n_rows, keep_tail=True),
        )
        big_text = "x" * 600
        msgs = [{"id": base_id + i, "at": None, "text": big_text} for i in range(n_rows)]
        shaped = tbd.shape_result(tool, 200, {"messages": msgs})
        assert shaped.get("hasMore") is True
        assert shaped.get("messages")
        first_id = shaped["messages"][0]["id"]
        assert shaped.get("older_before") == f"|{first_id}"

    prop()


def case_d80f42b6c1_ultra_outcome_marks_cell_outcome_uncertain_write_as_uncertain():
    @given(
        status=st.integers(min_value=400, max_value=599),
        other_err=st.sampled_from(["bad_request", "not_found", "forbidden", "timeout"]),
    )
    def prop(status, other_err):
        res_unc = {"error": {"status": status, "detail": {"error": "cell_outcome_uncertain"}}}
        assert ud.outcome("write", res_unc) == "uncertain"

        res_fail = {"error": {"status": status, "detail": {"error": other_err}}}
        assert ud.outcome("write", res_fail) == "failed"

    prop()


def case_5603d2a993_wcfi_settings_bot_opener_pct_defaults_to_zero():
    @given(
        fan_id=st.integers(min_value=1, max_value=10**9),
        tuning=st.dictionaries(
            keys=st.sampled_from(["max_bubbles", "delay_s", "cooldown_m", "custom_flag"]),
            values=st.integers(min_value=0, max_value=100),
            max_size=4,
        ),
    )
    def prop(fan_id, tuning):
        pct = wcfi_settings.Settings.from_steps({"tuning": tuning}).bot_opener_pct
        assert pct == 0
        assert wcfi_bot.arm_for(fan_id, pct) == wcfi_bot.NORMAL

    prop()


def case_b5342b15c0_of_pacing_read_budget_once_flag_sets_and_resets_cleanly():
    @given(
        secs=st.floats(min_value=5.0, max_value=60.0, allow_nan=False, allow_infinity=False),
        prio=st.sampled_from([of_pacing.USER_READ, of_pacing.BACKGROUND]),
        aid=_SAFE_ID,
    )
    def prop(secs, prio, aid):
        err429 = OFAPIError("429", response=SimpleNamespace(status_code=429, headers={"retry-after": "1"}, text=""))

        def run_attempt(send_deadline):
            now = [1000.0]
            calls = [0]

            def fake_clock():
                return now[0]

            def fake_sleep(d):
                now[0] += max(float(d), 0.05)

            def fake_call():
                calls[0] += 1
                raise err429

            with of_pacing._gates_lock:
                of_pacing._gates.pop(aid, None)
            try:
                with of_pacing.read_budget(secs, once=True):
                    of_pacing.absorb_429(
                        aid,
                        fake_call,
                        sleep=fake_sleep,
                        clock=fake_clock,
                        prio=prio,
                        send_deadline=send_deadline,
                    )
            except (OFAPIError, of_pacing.ReadPacingExpired, of_pacing.SendDispatchExpired):
                pass
            finally:
                with of_pacing._gates_lock:
                    of_pacing._gates.pop(aid, None)
            return calls[0]

        assert run_attempt(send_deadline=None) == 1
        assert run_attempt(send_deadline=1000.0 + secs) > 1

    prop()


def case_cd070f880d_bust_chat_list_and_badges_invalidates_without_keep_held():
    @given(
        aid=_SAFE_ID,
        chat_id=st.one_of(st.none(), st.integers(min_value=1, max_value=10**8)),
    )
    def prop(aid, chat_id):
        calls = []

        def fake_invalidate(ns, account_id, **kwargs):
            calls.append((ns, account_id, kwargs))

        with patch.object(read_flip.relay_cache, "invalidate", fake_invalidate):
            read_flip.bust_chat_list_and_badges(aid, chat_id)

        list_calls = [c for c in calls if c[0] == "list_chats"]
        assert len(list_calls) == 1
        assert list_calls[0][1] == aid
        assert not list_calls[0][2].get("keep_held", False)

    prop()


if __name__ == "__main__":
    _harness.run()
