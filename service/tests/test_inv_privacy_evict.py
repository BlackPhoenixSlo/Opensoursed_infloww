#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import base64
import json
from unittest.mock import MagicMock

import client_pool
import privacy_backend
from privacy_client import PrivacySession
from privacy_shim import PrivacyShimClient


def _token(uid: str) -> str:
    def _b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    header = _b64(b'{"alg":"HS256","typ":"JWT"}')
    payload = _b64(json.dumps({"uid": int(uid), "iat": 1_800_000_000, "exp": 1_800_021_600, "jti": "inv"}).encode())
    return f"{header}.{payload}.{_b64(b'sig')}"


def _make_shim(aid: str) -> PrivacyShimClient:
    client = PrivacyShimClient(PrivacySession({"token": _token(aid)}), check_send_route=lambda: None)
    client.retire_http = MagicMock()
    return client


def case_evict_privacy_only_matching_and_stale() -> None:
    aid = "10000091"
    privacy_backend.drop()
    try:
        first = _make_shim(aid)
        stale = _make_shim(aid)
        with privacy_backend._lock:
            privacy_backend._pool[aid] = first

        assert client_pool.evict(aid, only=stale) is False
        assert privacy_backend._pool.get(aid) is first
        assert first.retire_http.call_count == 0

        assert client_pool.evict(aid, only=first) is True
        assert aid not in privacy_backend._pool
        assert first.retire_http.call_count == 1

        assert client_pool.evict(aid, only=stale) is True
    finally:
        privacy_backend.drop()


if __name__ == "__main__":
    _harness.run()
