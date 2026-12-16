#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()
client = _harness.make_client()

import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest.mock import patch  # noqa: E402

import send_ops  # noqa: E402

send_ops.install(f"sqlite:///{_harness.DB_PATH}")
MARK = Path(tempfile.mkdtemp(prefix="livez_ready_")) / "owner-epoch.json"
CELL = {"OI_CELL_MAP": "/nonexistent/placement.json", "OI_CELL_ID": "s05", "OI_EPOCH": "3",
        "OI_CELL_OWNER_MARK": str(MARK), "OI_CELL_INSTANCE": "b2:1"}


def _mark(epoch: int = 3, age: float | None = None) -> None:
    MARK.write_text(json.dumps({"epoch": epoch, "instance": "b2:1", "at": "2026-12-10T00:00:00Z"}) + "\n")
    if age is not None:
        t = time.time() - age
        os.utime(MARK, (t, t))


def _livez(query: str = "", env: dict | None = None) -> dict:
    with patch.dict(os.environ, env or {}):
        r = client.get(f"/livez{query}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body.pop("leader"), bool), body
    return body


def case_plain_livez_unchanged():
    _mark()
    assert _livez() == {"ok": True}
    assert _livez(env=CELL) == {"ok": True}


def case_ready_when_gate_opened_after_boot():
    _mark()
    assert _livez("?cell=s05", CELL) == {"ok": True, "cell": "s05", "ready": True, "ledger": "on"}


def case_not_ready_when_egress_shut():
    MARK.unlink(missing_ok=True)
    body = _livez("?cell=s05", CELL)
    assert body["ready"] is False and body["cell"] == "s05" and body["ledger"] == "on", body


def case_not_ready_when_epoch_not_owned():
    _mark(epoch=2)
    assert _livez("?cell=s05", CELL)["ready"] is False
    _mark()
    assert _livez("?cell=s05", {**CELL, "OI_EPOCH": "0"})["ready"] is False
    assert _livez("?cell=s05", {**CELL, "OI_CELL_INSTANCE": "b9:1"})["ready"] is False


def case_stale_mark_from_before_restart_is_not_ready():
    _mark(age=3600)
    assert _livez("?cell=s05", CELL)["ready"] is False
    _mark()
    assert _livez("?cell=s05", CELL)["ready"] is True


def case_ungated_relay_without_owner_mark_is_ready():
    MARK.unlink(missing_ok=True)
    assert _livez("?cell=s05", {**CELL, "OI_CELL_OWNER_MARK": ""})["ready"] is True
    assert _livez("?cell=s09", {**CELL, "OI_CELL_OWNER_MARK": ""})["ready"] is False


def case_other_cell_named_is_not_ready():
    _mark()
    body = _livez("?cell=s09", CELL)
    assert body["ready"] is False and body["cell"] == "s05", body


def case_ledger_follows_the_send_path_predicate():
    _mark()
    plain = {k: "" for k in CELL}
    assert _livez("?cell=", plain)["ledger"] == "off"
    request = SimpleNamespace(headers={"x-op-id": "op-1"})
    assert send_ops.anchor(request, "send_message") is None
    with patch.object(send_ops, "ledger_on", lambda: True):
        assert _livez("?cell=", plain)["ledger"] == "on"
        assert send_ops.anchor(request, "send_message") == "op-1"


def case_not_ready_when_db_init_failed():
    _mark()
    try:
        send_ops.mark_db_failed()
        body = _livez("?cell=s05", CELL)
    finally:
        send_ops._db_failed = False
    assert body["ready"] is False and body["cell"] == "s05", body
    assert _livez("?cell=s05", CELL)["ready"] is True


def case_not_ready_when_ledger_failed_to_install():
    _mark()
    path, send_ops._path = send_ops._path, None
    try:
        body = _livez("?cell=s05", CELL)
        off = _livez("?cell=", {k: "" for k in CELL})
    finally:
        send_ops._path = path
    assert body == {"ok": True, "cell": "s05", "ready": False, "ledger": "failed"}, body
    assert off["ledger"] == "off", off


def case_not_ready_while_shutting_down():
    _mark()
    send_ops.stop_admitting()
    try:
        body = _livez("?cell=s05", CELL)
    finally:
        send_ops._terminating = False
    assert body["ready"] is False and body["ledger"] == "on", body


def case_not_ready_while_send_permit_paused():
    _mark()
    permit = MARK.parent / "send_permit"
    env = {**CELL, "OI_CELL_SEND_PERMIT": str(permit)}
    permit.unlink(missing_ok=True)
    assert _livez("?cell=s05", env)["ready"] is False
    permit.write_text(json.dumps({"until": time.time() - 1, "box": "b2"}))
    assert _livez("?cell=s05", env)["ready"] is False
    permit.write_text(json.dumps({"until": time.time() + 60, "box": "b2"}))
    assert _livez("?cell=s05", env)["ready"] is True


if __name__ == "__main__":
    _harness.run()
