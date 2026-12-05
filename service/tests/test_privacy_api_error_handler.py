#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401 — MUST be first (binds temp DB)

import sys  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "privacy"))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import platforms  # noqa: E402
import privacy_client  # noqa: E402
import privacy_shim  # noqa: E402
import server  # noqa: E402
from test_client import TOKEN, FakeHttp, Resp  # noqa: E402

PRIVACY = platforms.PRIVACY

app = FastAPI()
app.add_exception_handler(PRIVACY.backend.APIError, server._backend_api_error_handler(PRIVACY.key))


def _shim(answer) -> privacy_shim.PrivacyShimClient:
    return privacy_shim.PrivacyShimClient(privacy_client.PrivacySession({"token": TOKEN}),
                                          http=FakeHttp({"GET /profile/Users": [answer]}))


@app.get("/me/{kind}")
def _me(kind: str):
    if kind == "blocked":
        return _shim(None).send_message("10000002", "hi")
    return _shim({"401": Resp(401, {"message": "unauthorized"}), "network": ConnectionError("down")}[kind]).me()


http = TestClient(app)


def case_upstream_401_is_forwarded():
    r = http.get("/me/401")
    assert r.status_code == 401, (r.status_code, r.text)
    assert r.json() == {"ok": False, "error": "privacy", "detail": "GET /profile/Users: HTTP 401"}, r.json()


def case_no_response_answers_502():
    r = http.get("/me/network")
    assert r.status_code == 502, (r.status_code, r.text)
    assert r.json()["error"] == "privacy" and "ConnectionError" in r.json()["detail"], r.json()


def case_blocked_answers_501():
    r = http.get("/me/blocked")
    assert r.status_code == 501, (r.status_code, r.text)
    assert r.json() == {"ok": False, "error": "privacy",
                        "detail": f"send_message: {privacy_shim.UNBUILT['send_message']}"}, r.json()


if __name__ == "__main__":
    _harness.run()
