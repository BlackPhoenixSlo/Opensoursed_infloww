#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from curl_cffi.const import CurlOpt  # noqa: E402
from curl_cffi.requests.session import Session  # noqa: E402
from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import messages_unsent  # noqa: E402
import of_managed_session  # noqa: E402
import promo_keep_decide as pkd  # noqa: E402
import run_decide  # noqa: E402
import send_ops  # noqa: E402
import webhook_dispatch_decide as wdd  # noqa: E402
from automations._wordfilter import OutboundWordsBlocked  # noqa: E402
from of_session_registry import Slot  # noqa: E402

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

_BASE_DT = datetime(2026, 12, 1, 12, 0, 0)
_SAFE_TEXT = st.text(alphabet=st.characters(min_codepoint=33, max_codepoint=126), min_size=1, max_size=24)


def case_59eed11e60_writes_fresh_connect_no_redirects():
    class _FakeCurl:
        def __init__(self):
            self.opts: list[tuple[object, object]] = []

        def setopt(self, opt, val):
            self.opts.append((opt, val))

    @given(
        method=st.sampled_from(["POST", "PUT", "PATCH", "DELETE", "post", "Put", "Patch", "delete", "GET", "HEAD", "get", "head"]),
        path=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789/_-", min_size=1, max_size=20),
        allow_redirects=st.booleans(),
        idle_s=st.one_of(st.none(), st.floats(min_value=0.0, max_value=120.0, allow_nan=False, allow_infinity=False)),
    )
    def prop(method, path, allow_redirects, idle_s):
        sess = object.__new__(of_managed_session.ManagedSession)
        sess.base_url = "https://onlyfans.com"
        sess.curl_infos = ()
        sess.curl_options = {}
        sess._managed_local = SimpleNamespace()
        curl = _FakeCurl()
        slot = Slot(SimpleNamespace(id=1))
        slot.transfer_end = None if idle_s is None else (1000.0 - idle_s)
        captured: dict = {}

        @contextlib.contextmanager
        def _fake_lease():
            yield slot, curl

        @contextlib.contextmanager
        def _fake_mp(_mp):
            yield

        sess._lease = _fake_lease
        sess._multipart_owner = _fake_mp

        def _fake_super(self_arg, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(status_code=200)

        with patch.object(Session, "_request_once", _fake_super):
            sess._request_once(method, f"/api2/v2/{path}", allow_redirects=allow_redirects)

        is_write = method.upper() not in ("GET", "HEAD")
        if is_write:
            assert (CurlOpt.FRESH_CONNECT, 1) in curl.opts
            assert captured["allow_redirects"] is False
        else:
            assert all(opt != CurlOpt.FRESH_CONNECT for opt, _ in curl.opts)
            assert captured["allow_redirects"] is allow_redirects

    prop()


def case_9097f909ab_one_shot_wrote_never_retries():
    @given(
        kind=st.sampled_from(["cancelled", "exception"]),
        wrote=st.sampled_from(["none", "unanswered", "accepted"]),
        once=st.booleans(),
        err=st.text(max_size=40),
    )
    def prop(kind, wrote, once, err):
        run_status, job_status, text = run_decide.outcome(kind, None, err, once=once, wrote=wrote)
        assert run_status == "error"
        if once and wrote in ("accepted", "unanswered"):
            assert job_status == "error"
            assert text is not None and run_decide.MAY_HAVE_SENT in text
        else:
            assert job_status == run_decide.JOB_RETRY
            assert text == err

    prop()


def case_db7fb7b176_park_backoff_and_defers_only_unwritten():
    @given(
        attempts=st.integers(min_value=0, max_value=20),
        extra=st.integers(min_value=1, max_value=20),
        backoff_s=st.floats(min_value=0.1, max_value=86400.0, allow_nan=False, allow_infinity=False),
        rule_live=st.sampled_from([True, False, None]),
        kind=st.sampled_from(["mass_premade", "send_mass_message", "scheduled_send", "autoreply", "send_welcome"]),
        refused=st.booleans(),
        wrote=st.sampled_from(["none", "unanswered", "accepted"]),
    )
    def prop(attempts, extra, backoff_s, rule_live, kind, refused, wrote):
        max_attempts = attempts + extra
        verdict = run_decide.park(attempts, rule_live, max_attempts, backoff_s)
        if rule_live is False:
            assert verdict == run_decide.Cancelled()
        else:
            assert verdict == run_decide.Retry(backoff_s)
        exhausted = run_decide.park(max_attempts, rule_live, max_attempts, backoff_s)
        if rule_live is False:
            assert exhausted == run_decide.Cancelled()
        else:
            assert exhausted == run_decide.Error()
        deferred = run_decide.defers_refusal(kind, refused, wrote)
        if wrote != "none" or not refused:
            assert deferred is False
        else:
            assert deferred == (kind in run_decide.PROXY_DEFER_KINDS)

    prop()


def case_133dffb82f_held_reason_always_skips_any_status():
    @given(
        kind=st.sampled_from(["ok", "words_blocked"]),
        guard_status=st.sampled_from([None, "ok", "partial"]),
        plugin_status=st.sampled_from([None, "ok", "partial", "error", "skipped"]),
        reason=st.sampled_from(["promo_hold", "cooldown_hold", "fan_cap_hold", "custom_hold"]),
        extra_reasons=st.frozensets(st.sampled_from(["a_hold", "b_hold", "promo_hold"]), max_size=3),
    )
    def prop(kind, guard_status, plugin_status, reason, extra_reasons):
        held = extra_reasons | {reason}
        res = run_decide.outcome(
            kind,
            guard_status,
            None,
            plugin_reason=reason,
            plugin_status=plugin_status,
            held_reasons=held,
        )
        assert res == ("skipped", "done", reason)

    prop()


def case_ef0daa78e6_webhook_dedup_serialises_same_fan_burst():
    @given(
        kind=st.sampled_from(["autoreply", "reply_mass_funnel", "send_welcome"]),
        rule_id=st.one_of(st.none(), st.integers(min_value=1, max_value=9999)),
        fan_id=st.integers(min_value=1, max_value=10**9),
        pause_delta=st.one_of(st.none(), st.integers(min_value=-60, max_value=600)),
        delay_s=st.floats(min_value=0.0, max_value=120.0, allow_nan=False, allow_infinity=False),
        dup=st.booleans(),
        now_mono=st.floats(min_value=100.0, max_value=10_000.0, allow_nan=False, allow_infinity=False),
        dedup_s=st.floats(min_value=0.5, max_value=60.0, allow_nan=False, allow_infinity=False),
        gap_frac=st.floats(min_value=0.0, max_value=0.99, allow_nan=False, allow_infinity=False),
    )
    def prop(kind, rule_id, fan_id, pause_delta, delay_s, dup, now_mono, dedup_s, gap_frac):
        paused_until = None if pause_delta is None else _BASE_DT + timedelta(seconds=pause_delta)
        run_at, wait_s, deferred = wdd.when(paused_until, delay_s, _BASE_DT)
        assert wdd.dedup_within_s(paused_until, delay_s, _BASE_DT) >= wait_s + wdd.DEDUP_WINDOW_S - 1e-9
        act = wdd.plan(kind, rule_id, fan_id, paused_until, delay_s, dup, _BASE_DT)
        if deferred and pause_delta is not None and pause_delta > wdd.MAX_DEFER_S:
            assert act == wdd.Skip("cooldown_far")
        elif dup:
            assert act == wdd.WakeOnly()
        else:
            assert isinstance(act, wdd.Enqueue)
            assert act.run_at == run_at
            assert wdd.targets_fan(act.payload, fan_id)
        ok1, claims1 = wdd.blast_claim({}, ("acc", fan_id), now_mono, dedup_s, 10)
        assert ok1 is True
        ok2, _ = wdd.blast_claim(claims1, ("acc", fan_id), now_mono + gap_frac * dedup_s, dedup_s, 10)
        assert ok2 is False
        ok3, _ = wdd.blast_claim(claims1, ("acc", fan_id), now_mono + dedup_s + 0.001, dedup_s, 10)
        assert ok3 is True

    prop()


def case_4d38deb3eb_unsent_targets_requires_recipient_and_exact_media():
    @given(
        queue_id=st.integers(min_value=1, max_value=999_999),
        recorded_fan=st.integers(min_value=1, max_value=100_000),
        other_fan=st.integers(min_value=100_001, max_value=200_000),
        msg_id=st.integers(min_value=1, max_value=10**9),
        offset_s=st.integers(min_value=-30, max_value=30),
        media_ids=st.frozensets(st.integers(min_value=1, max_value=5000), min_size=1, max_size=4),
        extra_media=st.integers(min_value=5001, max_value=9999),
        body_text=st.one_of(st.just(""), st.text(alphabet="abcdefghij ", min_size=2, max_size=20).filter(lambda s: s.strip() != "")),
    )
    def prop(queue_id, recorded_fan, other_fan, msg_id, offset_s, media_ids, extra_media, body_text):
        created = _BASE_DT + timedelta(seconds=offset_s)
        raw = json.dumps({"isFromQueue": True})
        rec = send_ops.MassRecord(
            recipients=frozenset({str(recorded_fan)}),
            media=media_ids,
        )
        proof = messages_unsent.QueueProof(record=rec, runs=[(queue_id, _BASE_DT)])
        unrecorded_row = (other_fan, msg_id, body_text, created, raw, None, None, json.dumps(sorted(media_ids)))
        assert messages_unsent.unsent_targets(queue_id, [unrecorded_row], body=body_text, sent_at=_BASE_DT, proof=proof) == []

        if body_text == "":
            exact_row = (recorded_fan, msg_id, "", created, raw, None, None, json.dumps(sorted(media_ids)))
            wrong_media_row = (recorded_fan, msg_id + 1, "", created, raw, None, None, json.dumps(sorted(media_ids | {extra_media})))
            hits = messages_unsent.unsent_targets(queue_id, [exact_row, wrong_media_row], body="", sent_at=_BASE_DT, proof=proof)
            assert hits == [(recorded_fan, msg_id)]
        else:
            exact_row = (recorded_fan, msg_id, body_text, created, raw, None, None, json.dumps(sorted(media_ids)))
            hits = messages_unsent.unsent_targets(queue_id, [exact_row], body=body_text, sent_at=_BASE_DT, proof=proof)
            assert hits == [(recorded_fan, msg_id)]

    prop()


def case_c7fd363c71_readiness_gates_only_with_owner_mark():
    @given(
        own=_SAFE_TEXT,
        queried=_SAFE_TEXT,
        owner_mark=st.one_of(st.just(""), _SAFE_TEXT),
        gate_open=st.booleans(),
    )
    def prop(own, queried, owner_mark, gate_open):
        env = {"OI_CELL_ID": own, "OI_CELL_OWNER_MARK": owner_mark}
        with patch.dict(os.environ, env, clear=False), \
                patch.object(send_ops, "cells", return_value=True), \
                patch.object(send_ops, "_path", "/tmp/fake.db"), \
                patch.object(send_ops, "_db_failed", False), \
                patch.object(send_ops, "_terminating", False), \
                patch.object(send_ops, "paused", return_value=False), \
                patch.object(send_ops, "_gate_opened_since_boot", return_value=gate_open):
            same = send_ops.readiness(own)
            other = send_ops.readiness(queried)
            expected_same = gate_open if owner_mark else True
            assert same["ready"] is expected_same
            if queried != own:
                assert other["ready"] is False

    prop()


def case_b8c0890dac_observe_untrusts_non_monotonic_claims():
    @given(
        promo_id=st.integers(min_value=1, max_value=10**7),
        first_claims=st.integers(min_value=0, max_value=100),
        last_claims=st.integers(min_value=1, max_value=100),
        drop=st.integers(min_value=1, max_value=100),
        is_finished=st.booleans(),
        in_kept=st.booleans(),
    )
    def prop(promo_id, first_claims, last_claims, drop, is_finished, in_kept):
        lower = max(0, last_claims - drop)
        if lower >= last_claims:
            return
        memo = pkd.Memo(
            kept_of_promo_id=promo_id,
            first_claims=first_claims,
            last_claims=last_claims,
            read_at=_BASE_DT,
        )
        promos = [{
            "of_promo_id": promo_id,
            "claims_present": True,
            "subscriber_count": lower,
            "is_finished": is_finished,
            "finished_at": None,
        }]
        kept_ids = {promo_id} if in_kept else set()
        nxt = pkd.observe(memo, promos, kept_ids, _BASE_DT + timedelta(minutes=1))
        assert nxt.first_claims is None
        assert nxt.last_claims == lower
        assert nxt.kept_of_promo_id == promo_id

    prop()


def case_70d8c6de74_legacy_front_requires_anchor_for_manual_sends():
    @given(
        kind=st.sampled_from(sorted(send_ops.MANUAL)),
        op_id=st.one_of(st.none(), st.just(""), _SAFE_TEXT),
    )
    def prop(kind, op_id):
        headers = {} if op_id is None else {"x-op-id": op_id}
        req = SimpleNamespace(headers=headers)
        with patch.object(send_ops, "legacy_front", return_value=True), \
                patch.object(send_ops, "cells", return_value=False):
            if not op_id:
                try:
                    send_ops.anchor(req, kind)
                except send_ops.SendRefused as exc:
                    assert exc.status_code == 409
                    assert exc.detail["error"] == "no_anchor"
                else:
                    raise AssertionError("expected SendRefused 409 no_anchor")
            else:
                assert send_ops.anchor(req, kind) == op_id

    prop()


def case_ab09e05974_pre_wire_words_blocked_is_unsent():
    @given(
        hits=st.lists(_SAFE_TEXT, min_size=1, max_size=5),
        wrap_depth=st.integers(min_value=0, max_value=4),
    )
    def prop(hits, wrap_depth):
        exc: BaseException = OutboundWordsBlocked(hits)
        for i in range(wrap_depth):
            outer = RuntimeError(f"wrap-{i}")
            outer.__cause__ = exc
            exc = outer
        assert send_ops.pre_wire(exc) is True
        assert send_ops.surely_unsent(exc) is True

    prop()


_harness.run()
