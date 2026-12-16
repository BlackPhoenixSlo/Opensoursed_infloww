#!/usr/bin/env python3
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVICE = ROOT / "service"
FLEET_TESTS = ROOT / "deploy/fleet/tests"
for p in (ROOT, FLEET_TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import _harness  # noqa: E402
from cells_read_only import LoopProxy, _port, bind_proxy, relay_env, seed_session, wait_http  # noqa: E402
from slop.lib.of_wire import FakeOF  # noqa: E402

AID = "900539700124344801"
FAN = 77001
JPEG_A = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
JPEG_B = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x02\x00\x02\x00\x00\xff\xd9"

WRAPPER = """
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
import accounts
import proxies
from slop.lib import upload_relay

state = Path(os.environ["RELAY_STATE_DIR"])
accounts.SESSIONS_DIR = state / "sessions"
accounts.ACCOUNTS_DIR = accounts.SESSIONS_DIR / "accounts"
accounts.ACTIVE_FILE = accounts.SESSIONS_DIR / "active.json"
accounts.MIGRATED_MARKER = accounts.SESSIONS_DIR / ".migrated"
proxies.REGISTRY_PATH = state / "proxies.json"
upload_relay.wire(None, None, None)

import automation_executor as ax
import automations.auto_stories
from server import app as relay


async def app(scope, receive, send):
    if scope["type"] == "http" and scope["path"].startswith("/_drive/"):
        parts = scope["path"].strip("/").split("/")
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                break
        if parts[1] == "enqueue":
            from db.engine import get_session
            from db.models import Account
            async with get_session() as s:
                if await s.get(Account, parts[2]) is None:
                    s.add(Account(id=parts[2], nickname="Nova"))
            jid = await ax.enqueue_job(
                parts[2], parts[3], payload=json.loads(body or b"{}"),
                run_at=datetime.utcnow() - timedelta(seconds=5),
            )
            out = json.dumps({"job_id": jid}).encode()
        else:
            out = json.dumps(await ax.run_once(parts[2], parts[3]), default=str).encode()
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(out)).encode())]})
        await send({"type": "http.response.body", "body": out})
        return
    await relay(scope, receive, send)
"""


def _http(port: int, method: str, path: str, headers: dict | None = None,
          body: dict | None = None, raw_body: bytes | None = None) -> tuple[int, dict]:
    data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else None)
    hdrs = {**({"Content-Type": "application/json"} if body is not None else {}), **(headers or {})}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, {"raw": raw.decode(errors="replace")}


def _multipart(field: str, filename: str, content_type: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----oi142boundary"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def _q(db: Path, sql: str, args: tuple = ()) -> list[tuple]:
    with contextlib.closing(sqlite3.connect(db, timeout=30)) as c:
        return c.execute(sql, args).fetchall()


@contextlib.contextmanager
def _relay(fake: FakeOF, *, cells: bool):
    with tempfile.TemporaryDirectory(prefix="oi142-relay-") as td:
        work = Path(td)
        state = work / "state"
        state.mkdir()
        (work / "home").mkdir()
        (work / "spool").mkdir()
        (work / "_wire_app.py").write_text(WRAPPER)
        px = LoopProxy()
        seed_session(state, AID)
        bind_proxy(state, px, AID)
        port = _port()
        extra = {
            "OF_API_ORIGIN": fake.origin,
            "RELAY_STATE_DIR": str(state),
            "VAULT_SPOOL_DIR": str(work / "spool"),
            "PYTHONPATH": os.pathsep.join([str(work), str(ROOT), str(ROOT / "slop/lib"), str(SERVICE)]),
        }
        if cells:
            placement = work / "placement.json"
            placement.write_text(json.dumps({
                "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-12-15T00:00:00Z",
                "by": "test", "min_cell_proto": 1,
                "cells": {"s02": {"box": "b1", "epoch": 1, "relay": f"http://127.0.0.1:{port}",
                                  "role": "data", "state": "live"}},
                "accounts": {f"onlyfans:{AID}": "s02"},
            }))
            extra.update({
                "OI_CELL_MAP": str(placement),
                "OI_CELL_ID": "s02",
                "OI_CELL_ROLE": "data",
                "OI_EPOCH": "1",
                "OI_ACCOUNTS": f"onlyfans:{AID}",
            })
        env = relay_env(work, extra)
        log = work / "relay.log"
        with open(log, "wb") as lf:
            proc = subprocess.Popen(
                ["nice", "-n", "10", sys.executable, "-m", "uvicorn", "_wire_app:app",
                 "--host", "127.0.0.1", "--port", str(port), "--timeout-graceful-shutdown", "1"],
                cwd=SERVICE, env=env, stdout=lf, stderr=subprocess.STDOUT,
            )
            try:
                wait_http(f"http://127.0.0.1:{port}/livez", proc, log)
                yield port, work / "relay.db", log
            finally:
                proc.terminate()
                try:
                    proc.wait(15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                px.close()


def _install_cdn(fake: FakeOF) -> None:
    def cdn(h, method, u, uid, route, raw):
        if method == "GET" and u.path.startswith("/cdn/"):
            h._record(uid, route, 200, JPEG_A, "image/jpeg")
            return True
        return False

    fake.extra_routes.append(cdn)
    fake.vault.setdefault(AID, {})[77] = {
        "id": 77, "type": "photo", "isReady": True,
        "files": {"full": {"url": f"{fake.origin}/cdn/vault77.jpg"}},
    }


def _ops(db: Path, kind: str) -> list[tuple]:
    return _q(db, "SELECT op_id, state, attempts FROM send_ops WHERE account=? AND kind=? ORDER BY created_at",
              (AID, kind))


def _upload_and_wait(port: int, filename: str, data: bytes, *, fan_id: str = "", op_id: str | None = None) -> dict:
    raw, ctype = _multipart("files", filename, "image/jpeg", data)
    q = f"?fan_id={fan_id}" if fan_id else ""
    headers = {"X-Account-Id": AID, "Content-Type": ctype}
    if op_id is not None:
        headers["X-Op-Id"] = op_id
    st, started = _http(port, "POST", f"/api/of/v2/vault/upload/batch{q}", headers, raw_body=raw)
    assert st == 200, (st, started)
    run_id = started["run_id"]
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        st, status = _http(port, "GET", f"/api/of/v2/vault/upload/status?run_id={run_id}", {"X-Account-Id": AID})
        assert st == 200, (st, status)
        if status.get("status") != "running":
            return status
        time.sleep(0.05)
    raise AssertionError(f"vault upload did not finish: {status}")


def case_cell_manual_post_story_auto_story_and_carrier_on_fakeof():
    with FakeOF(latency_s=0.0) as fake:
        _install_cdn(fake)
        with _relay(fake, cells=True) as (port, db, _log):
            h = {"X-Account-Id": AID}

            st, body = _http(port, "POST", "/api/of/v2/posts", h, {"text": "no op"})
            assert st == 409 and body.get("detail", {}).get("error") == "unclaimed_send", (st, body)
            assert len(fake.posts.get(AID, ())) == 0

            st, p1 = _http(port, "POST", "/api/of/v2/posts", {**h, "X-Op-Id": "mp-1"}, {"text": "hello feed"})
            st2, p2 = _http(port, "POST", "/api/of/v2/posts", {**h, "X-Op-Id": "mp-1"}, {"text": "hello feed"})
            st3, p3 = _http(port, "POST", "/api/of/v2/posts", {**h, "X-Op-Id": "mp-1"}, {"text": "other text"})
            assert (st, st2, st3) == (200, 200, 409) and p2 == p1, (st, p1, st2, p2, st3, p3)
            assert p3.get("detail", {}).get("error") == "op_conflict", p3
            assert len(fake.posts.get(AID, ())) == 1
            assert [(s, a) for _, s, a in _ops(db, "feed_post")] == [("sent", 1)]

            fake.drop_ack[(AID, "POST /api2/v2/posts")] = ["close"]
            st_u, body_u = _http(port, "POST", "/api/of/v2/posts", {**h, "X-Op-Id": "mp-drop"}, {"text": "dropped"})
            st_u2, body_u2 = _http(port, "POST", "/api/of/v2/posts", {**h, "X-Op-Id": "mp-drop"}, {"text": "dropped"})
            assert st_u == 502 and body_u.get("detail", {}).get("op_state") == "uncertain", (st_u, body_u)
            assert st_u2 == 409 and body_u2.get("detail", {}).get("error") == "op_uncertain", (st_u2, body_u2)
            assert len(fake.posts.get(AID, ())) == 2

            st, body = _http(port, "POST", "/api/of/v2/stories", h, {"media_url": f"{fake.origin}/cdn/s1.jpg"})
            assert st == 409 and body.get("detail", {}).get("error") == "unclaimed_send", (st, body)
            assert len(fake.stories.get(AID, ())) == 0 and len(fake.upload.uploads.get(AID, ())) == 0

            st, s1 = _http(port, "POST", "/api/of/v2/stories", {**h, "X-Op-Id": "ms-url"},
                           {"media_url": f"{fake.origin}/cdn/s1.jpg"})
            st2, s2 = _http(port, "POST", "/api/of/v2/stories", {**h, "X-Op-Id": "ms-url"},
                            {"media_url": f"{fake.origin}/cdn/s1.jpg"})
            assert (st, st2) == (200, 200) and s2 == s1, (st, s1, st2, s2)
            assert len(fake.stories.get(AID, ())) == 1 and len(fake.upload.uploads.get(AID, ())) == 1

            raw_a, ctype_a = _multipart("file", "story.jpg", "image/jpeg", JPEG_A)
            raw_b, ctype_b = _multipart("file", "story.jpg", "image/jpeg", JPEG_B)
            st, _ = _http(port, "POST", "/api/of/v2/stories/upload", {**h, "Content-Type": ctype_a}, raw_body=raw_a)
            assert st == 409 and len(fake.stories.get(AID, ())) == 1
            st, u1 = _http(port, "POST", "/api/of/v2/stories/upload",
                           {**h, "X-Op-Id": "ms-up", "Content-Type": ctype_a}, raw_body=raw_a)
            st2, u2 = _http(port, "POST", "/api/of/v2/stories/upload",
                            {**h, "X-Op-Id": "ms-up", "Content-Type": ctype_a}, raw_body=raw_a)
            st3, u3 = _http(port, "POST", "/api/of/v2/stories/upload",
                            {**h, "X-Op-Id": "ms-up", "Content-Type": ctype_b}, raw_body=raw_b)
            assert (st, st2, st3) == (200, 200, 409) and u2 == u1, (st, u1, st2, u2, st3, u3)
            assert u3.get("detail", {}).get("error") == "op_conflict", u3
            assert len(fake.stories.get(AID, ())) == 2 and len(fake.upload.uploads.get(AID, ())) == 2

            st, enq = _http(port, "POST", f"/_drive/enqueue/{AID}/auto_stories", {},
                            {"media_files": [77], "per_run": 1, "hours_to_live": 6, "remove_vault_dupe": False})
            assert st == 200 and enq.get("job_id"), (st, enq, _log.read_text()[-1500:])
            jid = enq["job_id"]
            st, r1 = _http(port, "POST", f"/_drive/run/{AID}/auto_stories")
            assert st == 200 and r1.get("status") == "ok" and r1.get("posted") == 1, (st, r1, _log.read_text()[-1500:])
            assert len(fake.stories.get(AID, ())) == 3
            with contextlib.closing(sqlite3.connect(db, timeout=30)) as c, c:
                c.execute("UPDATE scheduled_jobs SET status='pending', run_at=datetime('now','-1 minute') WHERE id=?",
                          (jid,))
            st, r2 = _http(port, "POST", f"/_drive/run/{AID}/auto_stories")
            assert st == 200 and r2.get("status") == "ok" and len(fake.stories.get(AID, ())) == 3, (st, r2)
            assert len(_q(db, "SELECT id FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (AID,))) == 1

            fake.drop_ack[(AID, "POST /api2/v2/stories")] = ["close"]
            st_sd, body_sd = _http(port, "POST", "/api/of/v2/stories", {**h, "X-Op-Id": "ms-drop"},
                                   {"media_url": f"{fake.origin}/cdn/s1.jpg"})
            st_sd2, body_sd2 = _http(port, "POST", "/api/of/v2/stories", {**h, "X-Op-Id": "ms-drop"},
                                     {"media_url": f"{fake.origin}/cdn/s1.jpg"})
            assert st_sd == 502 and body_sd.get("detail", {}).get("op_state") == "uncertain", (st_sd, body_sd)
            assert st_sd2 == 409 and body_sd2.get("detail", {}).get("error") == "op_uncertain", (st_sd2, body_sd2)
            assert len(fake.stories.get(AID, ())) == 4

            posts_before = len(fake.posts.get(AID, ()))
            carriers_before = len(fake.upload.carriers.get(AID, ()))
            raw_no_op, ctype_no_op = _multipart("files", "no_op.jpg", "image/jpeg", JPEG_A)
            st_no, body_no = _http(port, "POST", "/api/of/v2/vault/upload/batch",
                                   {"X-Account-Id": AID, "Content-Type": ctype_no_op}, raw_body=raw_no_op)
            assert st_no == 409 and body_no.get("detail", {}).get("error") == "no_anchor", (st_no, body_no)
            run_ok = _upload_and_wait(port, "vault_pic.jpg", JPEG_A, op_id="carrier-op-1")
            item = run_ok["items"][0]
            vault_id = item["vault_id"]
            assert item["status"] == "done" and vault_id and item["carrier_deleted"] is True, run_ok
            assert len(fake.posts.get(AID, ())) - posts_before == 1
            assert len(fake.upload.carriers.get(AID, ())) - carriers_before == 1

            st, m1 = _http(port, "POST", f"/api/of/v2/chats/{FAN}/messages", {**h, "X-Op-Id": "dm-vault-1"},
                           {"text": "here u go", "media_files": [vault_id]})
            st2, m2 = _http(port, "POST", f"/api/of/v2/chats/{FAN}/messages", {**h, "X-Op-Id": "dm-vault-1"},
                            {"text": "here u go", "media_files": [vault_id]})
            assert (st, st2) == (200, 200) and m2 == m1, (st, m1, st2, m2)
            assert len(fake.sends.get(AID, ())) == 1
            assert fake.sends[AID][0]["body"]["mediaFiles"] == [vault_id]
            assert [(s, a) for _, s, a in _ops(db, "composer")] == [("sent", 1)]

            posts_before_drop = len(fake.posts.get(AID, ()))
            fake.drop_ack[(AID, "POST /api2/v2/posts")] = ["close"]
            run_unc = _upload_and_wait(port, "vault_drop.jpg", JPEG_B, op_id="carrier-op-2")
            item_unc = run_unc["items"][0]
            assert item_unc["status"] == "uncertain" and item_unc.get("carrier_intent"), run_unc
            assert len(fake.posts.get(AID, ())) - posts_before_drop == 1
            states = [s for _, s, _ in _ops(db, "feed_post")]
            assert states == ["sent", "uncertain"], states
            carrier_states = [s for _, s, _ in _ops(db, "vault_carrier")]
            assert carrier_states == ["sent", "uncertain"], carrier_states


def case_env_unset_box_mode_unchanged_on_fakeof():
    with FakeOF(latency_s=0.0) as fake:
        _install_cdn(fake)
        with _relay(fake, cells=False) as (port, db, _log):
            h = {"X-Account-Id": AID}
            st, p = _http(port, "POST", "/api/of/v2/posts", h, {"text": "box post"})
            assert st == 200 and p.get("id") and len(fake.posts.get(AID, ())) == 1, (st, p)

            raw, ctype = _multipart("file", "box_story.jpg", "image/jpeg", JPEG_A)
            st, s = _http(port, "POST", "/api/of/v2/stories/upload", {**h, "Content-Type": ctype}, raw_body=raw)
            assert st == 200 and s.get("id") and len(fake.stories.get(AID, ())) == 1, (st, s)

            run_box = _upload_and_wait(port, "box_vault.jpg", JPEG_B)
            item = run_box["items"][0]
            assert item["status"] == "done" and item["vault_id"] and item["carrier_deleted"] is True, run_box
            assert len(fake.posts.get(AID, ())) == 2 and len(fake.upload.carriers.get(AID, ())) == 1, (
                fake.posts.get(AID), fake.upload.carriers.get(AID))
            has_table = _q(db, "SELECT 1 FROM sqlite_master WHERE name='send_ops'")
            rows = _q(db, "SELECT COUNT(*) FROM send_ops") if has_table else [(0,)]
            assert rows == [(0,)], rows


_harness.run()
