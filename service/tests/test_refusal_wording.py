#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

_harness.bootstrap()

import contextlib  # noqa: E402
import os  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts  # noqa: E402
import platforms  # noqa: E402
import side_effect_gate as gate  # noqa: E402
from relay_shim import LiveCheckRefused  # noqa: E402
from side_effect_gate import ListAudience  # noqa: E402

AID, FAN = "acc_held", "7001"
SHIM = platforms.FANVUE.backend.Shim
HELD = {"delete_list", "send_mass_message", "send_media_message", "unsend_mass_message", "unsend_message"}
CLOSED_KINDS = {"auto_follow": "platform_lacks:follow_user", "s4s_check": "not_built:get_post",
                "nudge_online": "not_built:iter_online_subscribers"}


@contextlib.contextmanager
def _on(platform: str = "fanvue"):
    env = {k: v for k, v in os.environ.items() if k != gate.LIVE_CHECK_ENV}
    with patch.dict(os.environ, env, clear=True), patch.object(accounts, "get_platform", lambda _aid: platform):
        yield


def _verdicts() -> dict[str, str]:
    return {n: gate.classify(SHIM, n)[0] for n in dir(SHIM) if not n.startswith("_")}


def case_every_held_back_fanvue_method_answers_not_built():
    held = {n for n, v in _verdicts().items() if v == "live_check"}
    assert held == HELD, held ^ HELD
    with _on():
        for name in sorted(held):
            want = f"not_built:{name}"
            got = {"method_reason": gate.method_reason(SHIM, name),
                   "lacks_reason": platforms.lacks_reason(AID, name),
                   "ungranted": gate.live_check_ungranted(AID, name),
                   "fan_refusal": gate.fan_refusal(AID, name, FAN),
                   "fan_refusal without a fan": gate.fan_refusal(AID, name, None),
                   "live_check fan": gate.live_check(AID, name, frozenset({FAN})),
                   "live_check list": gate.live_check(AID, name, ListAudience("L1", frozenset({FAN}), True)),
                   "live_check half-read list": gate.live_check(AID, name, ListAudience("L1", frozenset({FAN}), False)),
                   "live_check unknown audience": gate.live_check(AID, name, [FAN])}
            assert got == dict.fromkeys(got, want), (name, got)
        assert gate.mass_unsend_refusal(AID, "no-such-send") == "not_built:unsend_mass_message"


def case_a_held_back_call_is_still_refused_before_the_client_loads():
    def load():
        raise AssertionError("the client loaded")

    with _on():
        client = gate.gated_client(AID, load)
        for name in sorted(HELD):
            try:
                getattr(client, name)(FAN)
            except LiveCheckRefused as e:
                assert str(e) == f"not_built:{name}", (name, str(e))
            else:
                raise AssertionError(f"{name} ran")


def case_every_true_fanvue_lack_still_answers_platform_lacks():
    unsupported = {n for n, v in _verdicts().items() if v == "unsupported"}
    assert unsupported
    for name in sorted(unsupported | {"create_post", "delete_post", "made_up_method"}):
        assert gate.method_reason(SHIM, name).startswith("platform_lacks:"), (name, gate.method_reason(SHIM, name))
    with _on():
        assert gate.broadcast_branch_refusal({"unsend_after_hours": 1, "user_lists": ["1"]}, None,
                                             method="send_mass_message").startswith("platform_lacks:")


def case_kinds_that_can_never_run_on_fanvue_are_closed_and_still_refused():
    assert not set(CLOSED_KINDS) & platforms.FANVUE.open_kinds, set(CLOSED_KINDS) & platforms.FANVUE.open_kinds
    with _on():
        got = {k: platforms.kind_refusal(AID, k) for k in CLOSED_KINDS}
    assert got == CLOSED_KINDS, got


def case_a_held_back_media_part_is_still_droppable():
    assert gate.part_droppable(platforms.FANVUE, "not_built:send_media_message")


if __name__ == "__main__":
    _harness.run()
