#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

from curl_cffi import requests as curl  # noqa: E402
from curl_cffi.const import CurlECode  # noqa: E402
from fastapi import HTTPException  # noqa: E402

import fanvue_backend  # noqa: E402
import of_pacing  # noqa: E402
import of_upload  # noqa: E402
import of_write  # noqa: E402
import platforms  # noqa: E402
import proxies  # noqa: E402
import relay_shim  # noqa: E402
import server  # noqa: E402
from of_client import OFAPIError, OFClient, OFDeniedError, OFDeactivatedError  # noqa: E402

_BODY = '{"error":{"code":0,"message":"Please allow 10 seconds"}}'


def _of(status: int | None, body: str = _BODY) -> OFAPIError:
    resp = None if status is None else SimpleNamespace(status_code=status, text=body)
    return OFAPIError(f"{status} for https://onlyfans.com/api2/v2/chats/1/messages\n{body}", response=resp)


def _via_proxy(inner: Exception) -> HTTPException:
    def call():
        raise inner
    try:
        server._proxy(call)
    except HTTPException as e:
        return e
    raise AssertionError("_proxy answered")


# OF's "Please allow N seconds" is a refusal only on a 4xx; a 5xx or lost answer may be a created message, never resend.
def case_is_rate_limited_table():
    rows = [
        (_of(400), True),
        (_of(429), True),
        (_of(500), False),
        (_of(502), False),
        (_of(None), False),
        (Exception("400 ... Please Allow 10 seconds before"), False),
        (_of(400, '{"error":{"message":"Cannot send message to this user"}}'), False),
        (curl.exceptions.ReadTimeout("Operation timed out after 30000 ms"), False),
        (_via_proxy(_of(400)), True),
        (_via_proxy(_of(502)), False),
        (_via_proxy(_of(None)), False),
    ]
    for e, want in rows:
        assert of_write.is_rate_limited(e) is want, (repr(e), want)


def case_may_have_sent_table():
    rows = [
        (_of(502), True),
        (_of(None), True),
        (_of(400), False),
        (_via_proxy(_of(400, "rejected")), False),
        (_via_proxy(_of(502, "unknown")), True),
        (_via_proxy(curl.exceptions.ProxyError("CONNECT refused")), False),
        (_via_proxy(curl.exceptions.ReadTimeout("timed out")), True),
        (_via_proxy(curl.exceptions.ConnectionError("connection dropped")), True),
        (_via_proxy(OFDeniedError("refused locally")), False),
        (_via_proxy(OFDeactivatedError("deactivated")), False),
        (_via_proxy(curl.exceptions.ConnectionError("couldn't connect", code=CurlECode.COULDNT_CONNECT)), False),
        (curl.exceptions.ConnectionError("couldn't connect", code=CurlECode.COULDNT_CONNECT), False),
        (curl.exceptions.Timeout("curl 28 in any phase"), True),
        (fanvue_backend.FanvueMediaNotReady("GET", "/v1/media/{uuid}", 200, "media_processing"), False),
        (fanvue_backend.FanvueRateLimited("POST", "/v1/chats/messages/mass", None, "admission"), False),
        (fanvue_backend.FanvueRefused("message_price"), False),
        (relay_shim.BroadcastPreparationFailed("audience check failed"), True),
        (of_pacing.SendDispatchExpired(), True),
        (proxies.NoProxyRefused("1", "send"), True),
        (proxies.EgressRefused("no route"), True),
        (relay_shim.LiveCheckRefused("platform_lacks:send_message"), False),
        (relay_shim.LiveCheckRefused("live_check:send_media_message"), False),
        (fanvue_backend.FanvueUnavailable("POST", "/v1/chats/{uuid}/message", 503), True),
    ]
    for e, want in rows:
        assert of_write._may_have_sent(e) is want, (repr(e), want)


def case_pre_wire_consults_the_backend_refusal_registry():
    class LocalRefusal(Exception):
        pass

    with patch.object(platforms, "PRE_SEND_REFUSALS", (LocalRefusal,)):
        assert of_write._may_have_sent(LocalRefusal()) is False


async def case_a_tracked_write_keeps_mains_disposition_for_of_proxy_refusals():
    from run_decide import RunWrites

    rows = [(proxies.NoProxyRefused("1", "send"), "unanswered"), (proxies.EgressRefused("no route"), "unanswered"),
            (fanvue_backend.FanvueRateLimited("POST", "/v1/chats/messages/mass", None, "admission"), "none")]
    for err, want in rows:
        cell = RunWrites()

        def fail(err=err):
            raise err
        try:
            await of_write._tracked(fail, cell)()
        except type(err):
            pass
        assert cell.state == want, (repr(err), cell.state)


def _raised(make):
    try:
        make()
    except Exception as e:  # noqa: BLE001 — the one we want
        return e
    raise AssertionError("no raise")


def _refused():
    raise curl.exceptions.ProxyError(_CONNECT_403)


def _after_refusal():
    try:
        _refused()
    except curl.exceptions.ProxyError:
        raise curl.exceptions.ReadTimeout("Operation timed out after 30000 ms")


def _from_refusal():
    try:
        _refused()
    except curl.exceptions.ProxyError as e:
        raise RuntimeError("send failed") from e


_CONNECT_403 = "Failed to perform, curl: (56) CONNECT tunnel failed, response 403"


def case_proxy_refused_table():
    from of_client import proxy_refused
    rows = [
        (curl.exceptions.ProxyError(_CONNECT_403), True),
        (_raised(_refused), True),
        (curl.exceptions.ProxyError("curl: (5) Could not resolve proxy: px"), True),
        (curl.exceptions.ProxyError("curl: (56) Proxy CONNECT aborted"), True),
        (curl.exceptions.ProxyError("curl: (97) Can't complete SOCKS5 connection"), True),
        (_raised(_after_refusal), False),
        (_raised(_from_refusal), True),
        (RuntimeError(_CONNECT_403), False),
    ]
    for e, unreached in rows:
        assert proxy_refused(e) is unreached, (repr(e), repr(e.__context__), unreached)
        assert of_write._may_have_sent(e) is (not unreached), (repr(e), repr(e.__context__))


def _carrier(fails):
    c = OFClient.__new__(OFClient)
    c.creates, fails = 0, list(fails)

    def create_post(*a, **kw):
        c.creates += 1
        if fails:
            raise fails.pop(0)
        return {"id": None}
    c.create_post = create_post
    return c


def case_carrier_retry_table():
    gap = of_upload._CARRIER_MIN_GAP_S
    of_upload._CARRIER_MIN_GAP_S = 0
    try:
        rows = [
            ([_of(502)], 1, "502 for"),
            ([_of(400)], 2, "returned no id"),
        ]
        for fails, creates, raised in rows:
            c = _carrier(fails)
            try:
                c.materialize_to_vault([{"processId": "x"}])
            except OFAPIError as e:
                got = str(e)
            else:
                got = ""
            assert c.creates == creates and raised in got, (fails, c.creates, got)
    finally:
        of_upload._CARRIER_MIN_GAP_S = gap


_harness.run()
