import _harness

import json

from fastapi import HTTPException
from starlette.requests import Request

import cell_mode


def _req(path: str, content_type: str | None, body: bytes, *, content_length: int | None = None) -> Request:
    headers = []
    if content_type is not None:
        headers.append((b"content-type", content_type.encode()))
    if content_length is not None:
        headers.append((b"content-length", str(content_length).encode()))
    sent = {"done": False}

    async def receive():
        if sent["done"]:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": headers,
        "query_string": b"",
    }
    return Request(scope, receive)


async def case_body_account_inspects_json_under_text_plain_and_missing_ct():
    payload = json.dumps({"account_id": "acc_foreign"}).encode()
    for ct in ("text/plain", "text/plain; charset=utf-8", "", None, "application/merge-patch+json"):
        req = _req("/admin/translate", ct, payload)
        got = await cell_mode._body_account(req)
        assert got == "acc_foreign", (ct, got)
        assert await req.json() == {"account_id": "acc_foreign"}


async def case_body_account_inspects_bom_prefixed_json():
    payload = b"\xef\xbb\xbf" + json.dumps({"account_id": "acc_bom"}).encode()
    for ct in ("application/json", "text/plain"):
        req = _req("/admin/translate", ct, payload)
        assert await cell_mode._body_account(req) == "acc_bom", ct


async def case_body_account_rejects_oversized_body_with_413():
    over = cell_mode._BODY_INSPECT_MAX_BYTES + 1
    req_cl = _req("/admin/translate", "text/plain", b"{}", content_length=over)
    try:
        await cell_mode._body_account(req_cl)
        raise AssertionError("expected 413 on oversized Content-Length")
    except HTTPException as exc:
        assert exc.status_code == 413, exc

    req_raw = _req("/admin/translate", "text/plain", b"x" * over)
    try:
        await cell_mode._body_account(req_raw)
        raise AssertionError("expected 413 on oversized body")
    except HTTPException as exc:
        assert exc.status_code == 413, exc


async def case_body_account_skips_multipart_and_non_json():
    payload = json.dumps({"account_id": "acc_foreign"}).encode()
    req_mp = _req("/admin/translate", "multipart/form-data; boundary=abc", payload)
    assert await cell_mode._body_account(req_mp) is None
    for ct in ("application/octet-stream", "image/png"):
        req = _req("/admin/translate", ct, payload)
        assert await cell_mode._body_account(req) == "acc_foreign", ct
    req_form = _req("/admin/translate", "application/x-www-form-urlencoded", b"account_id=acc_foreign")
    assert await cell_mode._body_account(req_form) is None


async def case_body_account_skips_form_already_parsed_by_endpoint():
    req = _req("/admin/translate", "application/x-www-form-urlencoded", b"account_id=acc_foreign")
    assert (await req.form())["account_id"] == "acc_foreign"
    assert await cell_mode._body_account(req) is None


async def case_body_account_stops_reading_chunked_body_past_cap():
    pulls = []

    async def receive():
        pulls.append(1)
        return {"type": "http.request", "body": b"x" * 1024, "more_body": len(pulls) < 64}

    req = Request({"type": "http", "method": "POST", "path": "/admin/translate", "headers": [], "query_string": b""}, receive)
    cap, cell_mode._BODY_INSPECT_MAX_BYTES = cell_mode._BODY_INSPECT_MAX_BYTES, 4 * 1024
    try:
        await cell_mode._body_account(req)
        raise AssertionError("expected 413 on chunked body past the cap")
    except HTTPException as exc:
        assert exc.status_code == 413, exc
    finally:
        cell_mode._BODY_INSPECT_MAX_BYTES = cap
    assert len(pulls) <= 5, len(pulls)


async def case_body_account_ignores_deeply_nested_json_and_keeps_body():
    payload = b"[" * 100_000 + b"]" * 100_000
    req = _req("/admin/translate", "application/json", payload)
    assert await cell_mode._body_account(req) is None
    assert await req.body() == payload


_harness.run()
