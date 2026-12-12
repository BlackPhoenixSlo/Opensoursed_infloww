#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from datetime import datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import _send_kill_cell as kc  # noqa: E402
import accounts  # noqa: E402
import of_consent  # noqa: E402
import platforms  # noqa: E402
import send_ops  # noqa: E402
import server  # noqa: E402
import side_effect_gate  # noqa: E402
from db.engine import get_session  # noqa: E402

AID = kc.AID
accounts.get_account = lambda aid: {"id": aid, "nickname": aid}
accounts.get_platform = lambda aid: "onlyfans"
_fans = iter(range(76001, 77000))
CONSENT_400 = {"error": {"code": 0, "message": "Consent not accepted"}}


async def _seed() -> None:
    await kc._seed()
    async with get_session() as s:
        await of_consent.record(s, AID, False, user_id="u1", username="owner1", employee_id=None,
                                at=datetime(2026, 12, 1, 10))

asyncio.run(_seed())
send_ops.install(kc.SYNC_URL)


def _consent_400(fake, url, body):
    return kc.Resp(400, CONSENT_400, url)


async def _post(of, fan: int, op: str | None = None, **fields):
    req = kc.request({"x-op-id": op} if op else {})
    with kc.route(req, of):
        try:
            return 200, await _harness.call_route(server.send_message, req, fan, server.SendMessageBody(text="set", **fields))
        except HTTPException as e:
            return e.status_code, e.detail


def _posts(http: kc.FakeHttp) -> list[dict]:
    return [body for method, _path, body in http.calls if method == "POST"]


class _Fallback:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send_message(self, chat_id, **fields):
        self.sent.append(fields)
        return {"id": 8_900_000 + len(self.sent), "text": fields["text"], "createdAt": "2026-12-01T10:00:00+00:00"}


async def case_consent_400_is_refused_and_the_accept_retry_on_the_same_op_sends_once():
    fan, http = next(_fans), kc.FakeHttp(_consent_400)
    with kc.cells():
        st, body = await _post(kc.client(http), fan, op="consent", media_files=[11], price=5)
        first = kc.row(fan, "consent")
        st2, body2 = await _post(kc.client(http), fan, op="consent", media_files=[11], price=5, accept_consent=True)
    assert st == 502 and first and first["state"] == "refused", (st, body, first)
    assert st2 == 200 and len(http.accepts) == 1 and kc.row(fan, "consent")["state"] == "sent", (st2, body2)
    sent = _posts(http)
    assert len(sent) == 2 and "isConsentAccepted" not in sent[0] and sent[1]["isConsentAccepted"] is True, sent
    assert of_consent.auto_accept(AID) is False


async def case_consent_refusal_reports_whether_retry_can_help():
    for fields, retryable in (
        ({"media_files": [11]}, True),
        ({"media_files": [11], "accept_consent": True}, False),
        ({}, False),
    ):
        http = kc.FakeHttp(_consent_400)
        with kc.cells(on=False):
            st, detail = await _post(kc.client(http), next(_fans), **fields)
        assert st == 502 and detail["error"] == "consent_required", (st, detail)
        assert detail["consent_retryable"] is retryable, detail


async def case_accept_consent_is_left_out_of_the_op_digest():
    fan, http = next(_fans), kc.FakeHttp()
    with kc.cells():
        s1, first = await _post(kc.client(http), fan, op="same", media_files=[11])
        s2, again = await _post(kc.client(http), fan, op="same", media_files=[11], accept_consent=True)
    assert s1 == s2 == 200 and first == again and len(http.calls) == 1, (s1, s2, http.calls)


async def case_accept_consent_on_text_only_adds_nothing():
    fan, http = next(_fans), kc.FakeHttp()
    with kc.cells(on=False):
        st, _ = await _post(kc.client(http), fan, accept_consent=True)
    assert st == 200 and "isConsentAccepted" not in _posts(http)[0], _posts(http)


async def case_onlyfans_fallback_does_not_receive_accept_consent():
    fan, shim = next(_fans), _Fallback()
    with kc.cells(on=False):
        st, _ = await _post(shim, fan, media_files=[11], accept_consent=True)
    assert st == 200 and len(shim.sent) == 1 and "accept_consent" not in shim.sent[0], shim.sent

def case_non_of_send_gate_refuses_only_a_true_consent_override():
    for platform in (platforms.FANSLY, platforms.PRIVACY):
        assert side_effect_gate.send_refusal(platform, {"accept_consent": True}) == "platform_lacks:accept_consent"
        assert side_effect_gate.send_refusal(platform, {"accept_consent": False}) is None


async def case_non_of_platform_refuses_forced_consent_before_sending():
    for platform in (platforms.FANSLY, platforms.PRIVACY):
        fan, shim = next(_fans), _Fallback()
        with kc.cells(), patch.object(platforms, "for_account", return_value=platform):
            st, detail = await _post(shim, fan, op="unsupported", accept_consent=True)
        assert (st, detail) == (501, "platform_lacks:accept_consent"), (st, detail)
        assert not shim.sent and kc.row(fan, "unsupported") is None


if __name__ == "__main__":
    _harness.run()
