#!/usr/bin/env python3
from __future__ import annotations

import _harness

import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

from fastapi import HTTPException
from starlette.requests import Request

OWNED = "1000001"
STRAY = "9999999"

_DIR = tempfile.TemporaryDirectory()
_MAP = Path(_DIR.name) / "placement.json"
_MAP.write_text(json.dumps({
    "schema": 1,
    "min_cell_proto": 1,
    "agency": "ag1",
    "cells": {"s02": {"role": "data"}},
    "accounts": {f"onlyfans:{OWNED}": "s02", f"onlyfans:{STRAY}": "s03"},
}))
os.environ["OI_CELL_MAP"] = str(_MAP)
os.environ["OI_CELL_ID"] = "s02"
os.environ["OI_CELL_ROLE"] = "data"
os.environ["OI_EPOCH"] = "1"
os.environ["OI_ACCOUNTS"] = f"onlyfans:{OWNED}"

import cell_mode


def _make_request(method: str, path: str, query: str = "", headers: list[tuple[bytes, bytes]] | None = None,
                  body: bytes = b"") -> Request:
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode(),
        "headers": [(k.lower(), v) for k, v in (headers or [])],
        "path_params": {},
        "route": SimpleNamespace(path=path),
    }
    sent = False

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


async def case_mixed_case_content_type_extracts_body_account() -> None:
    req = _make_request(
        "POST",
        "/admin/automation/rules",
        headers=[(b"content-type", b"Application/JSON; charset=utf-8")],
        body=json.dumps({"account_id": STRAY}).encode(),
    )
    assert await cell_mode._body_account(req) == STRAY


async def case_structured_plus_json_content_type_extracts_body_account() -> None:
    for ct in (b"application/problem+json", b"application/vnd.api+json; charset=utf-8", b"APPLICATION/MERGE-PATCH+JSON"):
        req = _make_request(
            "POST",
            "/admin/automation/rules",
            headers=[(b"content-type", ct)],
            body=json.dumps({"account_id": STRAY}).encode(),
        )
        assert await cell_mode._body_account(req) == STRAY, ct


async def case_repeated_account_id_query_is_refused() -> None:
    req = _make_request(
        "GET",
        "/admin/accounts",
        query=f"account_id={STRAY}&account_id={OWNED}",
    )
    raised = None
    try:
        await cell_mode.route_guard(req)
    except HTTPException as exc:
        raised = exc
    assert raised is not None and raised.status_code == 400, raised
    assert raised.detail["error"] == "account_conflict", raised.detail


async def case_repeated_accounts_query_checks_all_values() -> None:
    req = _make_request(
        "GET",
        "/admin/accounts",
        query=f"accounts={STRAY}&accounts={OWNED}",
    )
    raised = None
    try:
        await cell_mode.route_guard(req)
    except HTTPException as exc:
        raised = exc
    assert raised is not None and raised.status_code == 409, raised
    assert raised.detail["error"] == "not_owner", raised.detail


if __name__ == "__main__":
    _harness.run()
