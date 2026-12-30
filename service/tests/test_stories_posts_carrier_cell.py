#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()
_harness.make_client()

import io  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from curl_cffi import requests as curl  # noqa: E402
from curl_cffi.const import CurlECode  # noqa: E402
from fastapi import FastAPI, HTTPException  # noqa: E402
import httpx  # noqa: E402
from starlette.datastructures import Headers, UploadFile  # noqa: E402

import accounts  # noqa: E402
import auth  # noqa: E402
import automation_executor as ax  # noqa: E402
import automations.auto_stories  # noqa: E402,F401
import cell_hold  # noqa: E402
import of_client  # noqa: E402
import of_write  # noqa: E402
import send_ops  # noqa: E402
import send_tripwire  # noqa: E402
import server  # noqa: E402
import unconfirmed_sends_api as usa  # noqa: E402
import vault_import_api  # noqa: E402
import vault_upload  # noqa: E402
import _send_kill as sk  # noqa: E402
import _send_kill_cell as cell  # noqa: E402
from _send_kill_http import _vault_spool  # noqa: E402

accounts.get_account = lambda aid: {"id": aid, "nickname": aid}
accounts.get_platform = lambda aid: "onlyfans"
_harness.unpace_of_writes(of_write.of_write_paced)
KIND = "auto_stories"


class StoryClient:
    def __init__(self, fail: Exception | None = None, *, pre_fail: Exception | None = None):
        self.calls: list[str] = []
        self.made = 0
        self.fail = fail
        self.pre_fail = pre_fail
        self._next = 910_000
        self.vault_reads = 0
        self.results: list[dict] = []

    def vault_media_by_id(self, media_id: int) -> dict:
        self.vault_reads += 1
        return {"id": int(media_id), "files": {"full": {"url": f"https://cdn.invalid/{media_id}.jpg"}}}

    def post_story_from_url(self, url: str, *, return_upload: bool = False, gate=None, **_kw) -> dict:
        if self.pre_fail is not None:
            raise self.pre_fail
        run = gate or (lambda thunk: thunk())

        def emit():
            self.calls.append(url)
            if self.fail is not None:
                raise self.fail
            if self.results:
                story = self.results.pop(0)
            else:
                self._next += 1
                story = {"id": self._next, "mediaFiles": [], "createdAt": "2026-12-15T10:00:00+00:00"}
            if return_upload:
                return {"story": story, "upload": {"md5": "a" * 32, "size": 16}}
            return story

        return run(emit)


def _client(fake: StoryClient):
    def make(_aid):
        fake.made += 1
        return fake
    ax._make_client = make


def _rows(sql: str, args: tuple) -> list[tuple]:
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        return c.execute(sql, args).fetchall()


def _jobs(aid: str, kind: str = KIND) -> list[tuple]:
    return _rows("SELECT id, status, run_at, json_extract(payload_json, '$.send_anchor') FROM scheduled_jobs"
                 " WHERE account_id=? AND kind=? ORDER BY id", (aid, kind))


def _repend(job: int) -> None:
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        c.execute("UPDATE scheduled_jobs SET status='pending', run_at=datetime('now','-1 minute') WHERE id=?", (job,))


async def _enqueue(aid: str, payload: dict) -> int:
    await sk.seed_account(aid)
    return await ax.enqueue_job(aid, KIND, payload=payload, run_at=datetime.utcnow() - timedelta(seconds=5))


async def case_story_held_target_releases_job_before_of_call():
    aid = "spc_story_held"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, {"media_files": [11], "per_run": 1})
        platform, op, target, dig = send_ops._automated_op(aid, "story", "story", "other-run", 0, None)
        claim = send_ops.begin(platform, aid, op, "story", target, dig)
        assert isinstance(claim, send_ops.Claim)
        cell.restart()
        fake = StoryClient()
        _client(fake)
        with patch.object(ax, "_CELLS", True):
            out = await ax.run_once(aid, KIND)
    assert out["status"] == "skipped" and out["reason"] == "fan_held", out
    (jid, status, run_at, anchor), = _jobs(aid)
    assert jid == job and status == "pending" and anchor, _jobs(aid)
    assert datetime.fromisoformat(run_at) > datetime.utcnow() + timedelta(seconds=50), run_at
    assert fake.made == 0 and fake.calls == [], (fake.made, fake.calls)


async def case_story_anchor_refusal_precedes_of_call():
    aid = "spc_no_anchor"
    with cell.cells(accounts=f"onlyfans:{aid}"):
        fake = StoryClient()
        _client(fake)
        try:
            await automations.auto_stories.run(aid, {"media_files": [11], "per_run": 1}, run_id=0)
        except send_ops.SendRefused as e:
            assert e.detail["error"] == "no_anchor", e.detail
        else:
            raise AssertionError("story without anchor succeeded")
        assert fake.made == 0 and fake.vault_reads == 0 and fake.calls == []


async def case_story_replay_keeps_one_send_and_one_cleanup_job():
    aid = "spc_story_replay"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, {"media_files": [11], "per_run": 1, "hours_to_live": 4})
        fake = StoryClient()
        _client(fake)
        first = await ax.run_once(aid, KIND)
        cleanups = _jobs(aid, "unsend_messages")
        assert first["status"] == "ok" and len(cleanups) == 1 and len(fake.calls) == 1, (first, cleanups)
        for _ in range(3):
            _repend(job)
            again = await ax.run_once(aid, KIND)
            assert again["status"] == "ok", again
        assert len(fake.calls) == 1 and len(_jobs(aid, "unsend_messages")) == 1
        with sqlite3.connect(str(_harness.DB_PATH)) as c:
            c.execute("DELETE FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
        _repend(job)
        recreated = await ax.run_once(aid, KIND)
        assert recreated["status"] == "ok" and len(fake.calls) == 1 and len(_jobs(aid, "unsend_messages")) == 1
        assert _rows("SELECT kind, state FROM send_ops WHERE account=?", (aid,)) == [("story", "sent")]


async def case_story_missing_id_holds_story_and_never_retries():
    aid = "spc_story_no_id"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, {"media_files": [11], "per_run": 1})
        fake = StoryClient()
        fake.results = [{"ok": True}]
        _client(fake)
        await ax.run_once(aid, KIND)
        assert [r["kind"] for r in send_ops.uncertain(aid)] == ["story"]
        _repend(job)
        await ax.run_once(aid, KIND)
        assert len(fake.calls) == 1


async def case_story_marked_sent_replays_reconciled():
    aid = "spc_story_reconcile"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, {"media_files": [11], "per_run": 1, "hours_to_live": 4})
        fake = StoryClient(fail=TimeoutError("reply lost"))
        _client(fake)
        await ax.run_once(aid, KIND)
        (row,) = send_ops.uncertain(aid)
        assert row["kind"] == "story" and row["target"] == "story", row
        assert [r["link"] for r in usa._op_rows(aid)] == ["story"], usa._op_rows(aid)
        app = FastAPI()
        app.include_router(usa.router)
        token = auth._request_user.set(auth.AuthedUser("test", "owner", frozenset({aid})))
        try:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                resolved = await client.post("/admin/unconfirmed-sends/resolve", params={"account_id": aid},
                                             json={"op_id": row["op_id"], "updated_at": row["updated_at"],
                                                   "outcome": "was_sent"})
            assert (resolved.status_code, resolved.json()) == (200, {"status": "was_sent"})
        finally:
            auth._request_user.reset(token)
        fake.fail = None
        _repend(job)
        out = await ax.run_once(aid, KIND)
    assert out["status"] == "ok" and out.get("reconciled") is True, out
    assert out["stories"][0].get("delete_skipped") == "story_id_unknown", out
    assert len(fake.calls) == 1 and _jobs(aid, "unsend_messages") == []


async def case_story_upload_failure_leaves_no_uncertain_row():
    aid = "spc_story_pre_fail"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        await _enqueue(aid, {"media_files": [11], "per_run": 1})
        fake = StoryClient(pre_fail=of_client.OFAPIError("download failed: 404"))
        _client(fake)
        out = await ax.run_once(aid, KIND)
    assert out["status"] == "error" and out["failed"] == 1 and not fake.calls, out
    assert _rows("SELECT state FROM send_ops WHERE account=?", (aid,)) == []


async def case_story_restore_parks_due_standalone_job():
    aid = "spc_story_restore"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        due = await _enqueue(aid, {"media_files": [11], "per_run": 1})
        later = await ax.enqueue_job(aid, KIND, payload={"media_files": [12], "per_run": 1},
                                     run_at=datetime.utcnow() + timedelta(days=1))
        assert await ax.park_restore([aid], datetime.utcnow()) == 1
        assert [(jid, st) for jid, st, *_ in _jobs(aid)] == [(due, "error"), (later, "pending")]


async def case_story_multi_part_stops_on_uncertain():
    aid = "spc_story_multi"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, {"media_files": [11, 12], "per_run": 2, "remove_vault_dupe": False})
        fake = StoryClient()
        real_post = fake.post_story_from_url

        def second_times_out(url, **kw):
            if len(fake.calls) == 1:
                fake.fail = TimeoutError("lost second story")
            return real_post(url, **kw)

        fake.post_story_from_url = second_times_out
        _client(fake)
        await ax.run_once(aid, KIND)
        states = _rows("SELECT state FROM send_ops WHERE account=? ORDER BY created_at, op_id", (aid,))
        assert states == [("sent",), ("uncertain",)], states
        fake.fail = None
        _repend(job)
        await ax.run_once(aid, KIND)
        assert len(fake.calls) == 2


async def case_manual_post_replay_conflict_holds_and_env_unset():
    await cell._seed()
    cell.restart()
    body = server._CreatePostBody(text="manual post one")

    async def call(http, op: str | None, b=body):
        req = cell.request({"x-op-id": op} if op else {})
        with cell.route(req, cell.client(http)):
            try:
                return 200, await server.of_create_post(req, b)
            except HTTPException as e:
                return e.status_code, e.detail

    with cell.cells():
        http = cell.FakeHttp()
        st, first = await call(http, "mp-clean")
        st2, replay = await call(http, "mp-clean")
        st3, conflict = await call(http, "mp-clean", server._CreatePostBody(text="different"))
        assert (st, st2, st3) == (200, 200, 409) and replay == first and len(http.accepts) == 1
        assert cell.err(conflict) == "op_conflict"

        http2 = cell.FakeHttp()
        st_u, body_u = await call(http2, None)
        assert (st_u, cell.err(body_u)) == (409, "unclaimed_send") and not http2.calls

        timeout = cell.FakeHttp(cell.raises(curl.exceptions.Timeout("timed out", CurlECode.OPERATION_TIMEDOUT)))
        st_t, body_t = await call(timeout, "mp-timeout")
        st_t2, body_t2 = await call(timeout, "mp-timeout")
        assert st_t == 504 and body_t.get("op_state") == "uncertain" and len(timeout.calls) == 1, (st_t, body_t)
        assert (st_t2, cell.err(body_t2)) == (409, "op_uncertain") and len(timeout.calls) == 1

        fresh = cell.FakeHttp()
        st_f, _ = await call(fresh, "mp-after-held")
        assert st_f == 200 and len(fresh.accepts) == 1

        with sqlite3.connect(str(_harness.DB_PATH)) as db:
            db.execute(cell_hold.DDL)
            db.execute("INSERT INTO cell_holds (scope, platform, account, why, blocks, set_by, set_at)"
                       " VALUES ('creator', 'onlyfans', ?, 'restore', 'automations', 'test', '2026-12-15')",
                       (cell.AID,))
        with patch.object(cell_hold, "_path", str(_harness.DB_PATH)):
            http_r = cell.FakeHttp()
            st_r, _ = await call(http_r, "mp-restore")
            assert st_r == 200 and len(http_r.accepts) == 1

            with sqlite3.connect(str(_harness.DB_PATH)) as db:
                db.execute("INSERT INTO cell_holds (scope, platform, account, why, blocks, set_by, set_at)"
                           " VALUES ('cell', NULL, NULL, 'move', 'writes', 'test', '2026-12-15')")
            http_w = cell.FakeHttp()
            try:
                await call(http_w, "mp-write-hold")
            except send_tripwire.CellHeld:
                pass
            else:
                raise AssertionError("manual post bypassed writes hold")
            assert not http_w.calls
        with sqlite3.connect(str(_harness.DB_PATH)) as db:
            db.execute("DELETE FROM cell_holds")

    before_rows = _rows("SELECT COUNT(*) FROM send_ops WHERE account=?", (cell.AID,))[0][0]
    with cell.cells(on=False):
        plain = cell.FakeHttp()
        st_p, _ = await call(plain, None)
        assert st_p == 200 and len(plain.accepts) == 1
    assert _rows("SELECT COUNT(*) FROM send_ops WHERE account=?", (cell.AID,))[0][0] == before_rows


class _StoryHttp(cell.FakeHttp):
    def __init__(self, *steps, cdn_ok: bool = True):
        super().__init__(*steps)
        self.cdn_ok = cdn_ok
        self.downloads = 0
        self.prep_posts = 0

    def get(self, url, headers=None, timeout=None):
        self.downloads += 1
        r = cell.Resp(200 if self.cdn_ok else 404, None, url, {"content-type": "image/jpeg"})
        r.content = b"\xff\xd8\xff\xd9" if self.cdn_ok else b""
        return r

    def request(self, method, url, json=None, headers=None, timeout=None):
        if "/upload" in url:
            self.prep_posts += 1
            return cell.Resp(200, {"ok": True}, url)
        return super().request(method, url, json=json, headers=headers, timeout=timeout)


def _story_client(http: _StoryHttp, *, upload_fail: Exception | None = None):
    c = cell.client(http)
    c.upload_calls = 0

    def upload_media(path, **_kw):
        c.upload_calls += 1
        c.post_json("https://onlyfans.com/api2/v2/upload/signed/create", json_body={"file": str(path)})
        if upload_fail is not None:
            raise upload_fail
        return {"ready": True, "send_with": [{"processId": "p-up"}], "md5": "b" * 32, "size": 4}

    c.upload_media = upload_media
    return c


async def case_manual_story_url_and_upload_preparing_and_conflict():
    await cell._seed()
    cell.restart()

    async def call_url(http, op: str | None, url: str = "https://cdn.invalid/s.jpg", *, upload_fail=None):
        req = cell.request({"x-op-id": op} if op else {})
        c = _story_client(http, upload_fail=upload_fail)
        with cell.route(req, c):
            try:
                return 200, await server.of_create_story(server._CreateStoryBody(media_url=url)), c.upload_calls
            except HTTPException as e:
                return e.status_code, e.detail, c.upload_calls

    async def call_upload(http, op: str | None, data: bytes, name: str = "s.jpg", *, upload_fail=None):
        req = cell.request({"x-op-id": op} if op else {})
        c = _story_client(http, upload_fail=upload_fail)
        f = UploadFile(file=io.BytesIO(data), filename=name, headers=Headers({"content-type": "image/jpeg"}))
        with cell.route(req, c):
            try:
                return 200, await server.of_create_story_upload(f), c.upload_calls
            except HTTPException as e:
                return e.status_code, e.detail, c.upload_calls

    with cell.cells():
        h_no = _StoryHttp()
        st, body, ups = await call_url(h_no, None)
        assert (st, cell.err(body)) == (409, "unclaimed_send") and h_no.downloads == 0 and ups == 0 and not h_no.calls

        h_ok = _StoryHttp()
        st, first, ups = await call_url(h_ok, "ms-url-1")
        assert st == 200 and h_ok.downloads == 1 and h_ok.prep_posts == 1 and ups == 1 and len(h_ok.accepts) == 1
        h_rep = _StoryHttp()
        st2, replay, ups2 = await call_url(h_rep, "ms-url-1")
        assert st2 == 200 and replay == first and h_rep.downloads == 0 and ups2 == 0 and not h_rep.calls

        h_pre = _StoryHttp()
        st_f, _, _ = await call_url(h_pre, "ms-url-fail", upload_fail=of_client.OFAPIError("transcode failed"))
        assert st_f == 502 and not h_pre.accepts
        h_pre2 = _StoryHttp()
        st_f2, _, _ = await call_url(h_pre2, "ms-url-fail")
        assert st_f2 == 200 and len(h_pre2.accepts) == 1

        h_to = _StoryHttp(cell.raises(curl.exceptions.Timeout("lost story", CurlECode.OPERATION_TIMEDOUT)))
        st_t, body_t, _ = await call_url(h_to, "ms-url-timeout")
        st_t2, body_t2, ups_t2 = await call_url(h_to, "ms-url-timeout")
        assert st_t == 502 and body_t.get("op_state") == "uncertain" and len(h_to.calls) == 1
        assert (st_t2, cell.err(body_t2)) == (409, "op_uncertain") and ups_t2 == 0 and len(h_to.calls) == 1

        h_up = _StoryHttp()
        st_u, first_u, ups_u = await call_upload(h_up, "ms-up-1", b"\xff\xd8\x01\xd9")
        assert st_u == 200 and ups_u == 1 and h_up.prep_posts == 1 and len(h_up.accepts) == 1
        h_up2 = _StoryHttp()
        st_u2, replay_u, ups_u2 = await call_upload(h_up2, "ms-up-1", b"\xff\xd8\x01\xd9")
        assert st_u2 == 200 and replay_u == first_u and ups_u2 == 0 and not h_up2.calls
        h_up3 = _StoryHttp()
        st_u3, body_u3, ups_u3 = await call_upload(h_up3, "ms-up-1", b"\xff\xd8\x02\xd9")
        assert (st_u3, cell.err(body_u3)) == (409, "op_conflict") and ups_u3 == 0 and not h_up3.calls

    before_rows = _rows("SELECT COUNT(*) FROM send_ops WHERE account=?", (cell.AID,))[0][0]
    with cell.cells(on=False):
        h_box = _StoryHttp()
        st_b, _, _ = await call_upload(h_box, None, b"\xff\xd8\x03\xd9")
        assert st_b == 200 and len(h_box.accepts) == 1
    assert _rows("SELECT COUNT(*) FROM send_ops WHERE account=?", (cell.AID,))[0][0] == before_rows


class _CarrierHttp(cell.FakeHttp):
    def __init__(self, *steps, delete_status: int = 200):
        super().__init__(*steps)
        self.delete_status = delete_status
        self.deletes: list[str] = []

    def get(self, url, headers=None, timeout=None):
        tail = url.split("/api2/v2")[-1]
        self.calls.append(("GET", tail, None))
        return cell.Resp(200, {"id": 1, "media": [{"id": 901, "isReady": True}]} if "/posts/" in tail else {"list": []}, url)

    def request(self, method, url, json=None, headers=None, timeout=None):
        tail = url.split("/api2/v2")[-1]
        if method == "DELETE":
            self.calls.append((method, tail, json))
            self.deletes.append(tail)
            return cell.Resp(self.delete_status, {"success": self.delete_status == 200}, url)
        return super().request(method, url, json=json, headers=headers, timeout=timeout)


_carrier_seq = iter(range(1, 1000))


async def _run_carrier_batch(http: _CarrierHttp, *, op_id: str | None = None):
    _vault_spool()
    of_write._write_gates.pop(cell.AID, None)
    c = cell.client(http)
    c.upload_claim = lambda path: of_client.UploadClaim(
        media={"processId": f"p-{Path(path).name}"}, dedupe_key=Path(path).name, size=16)
    anchor = op_id if op_id is not None else (f"cb-{next(_carrier_seq)}" if send_ops.cells() else None)
    req = cell.request({"x-op-id": anchor} if anchor else {})
    spawned: list = []
    f = UploadFile(file=io.BytesIO(b"x" * 16), filename="carrier.jpg",
                   headers=Headers({"content-type": "image/jpeg"}))
    tok = auth._request_user.set(auth.AuthedUser("u_spc", "owner", frozenset({cell.AID})))
    try:
        with cell.route(req, c), patch.object(server, "_spawn_bg", lambda coro, name: spawned.append(coro)):
            out = await vault_import_api.of_vault_upload_batch(
                req, files=[f], drive_links="", list_id="", meta="",
                fan_username="", fan_id="", keep_open=False)
            for coro in spawned:
                await coro
    finally:
        auth._request_user.reset(tok)
    return (anchor or out["run_id"]), (vault_upload.latest_of(vault_upload.account_runs(cell.AID)) or {}).get("items", [{}])[0]


async def case_vault_carrier_throttle_retry_and_uncertain_stop():
    await cell._seed()
    cell.restart()

    def ten_s(fake, url, body):
        return cell.Resp(400, {"error": {"code": 0, "message": "Please allow 10 seconds"}}, url)

    async def quick_retry(fn, *, tries=2, pause_s=0):
        return await of_write.of_write_with_retry(fn, tries=tries, pause_s=0)

    with cell.cells(), patch.object(of_client, "_CARRIER_MIN_GAP_S", 0), patch.object(ax, "of_write_with_retry", quick_retry):
        h_retry = _CarrierHttp(ten_s, cell.accept)
        run_id, item = await _run_carrier_batch(h_retry)
        op = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", run_id, 0)
        assert item["status"] == "done" and item["vault_id"] == 901 and item["carrier_deleted"] is True, item
        assert len(h_retry.accepts) == 1 and len(h_retry.deletes) == 1
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op)) == [("sent",)]

        h_to = _CarrierHttp(cell.raises(curl.exceptions.Timeout("lost carrier", CurlECode.OPERATION_TIMEDOUT)))
        run_to, item_to = await _run_carrier_batch(h_to)
        op_to = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", run_to, 0)
        posts = [c for c in h_to.calls if c[0] == "POST"]
        assert len(posts) == 1 and item_to["status"] == "uncertain" and item_to.get("carrier_intent"), (posts, item_to)
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_to)) == [("uncertain",)]

        h_500 = _CarrierHttp(cell.status(500))
        run_500, item_500 = await _run_carrier_batch(h_500)
        op_500 = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", run_500, 0)
        assert len([c for c in h_500.calls if c[0] == "POST"]) == 1 and item_500["status"] == "uncertain", item_500
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_500)) == [("uncertain",)]

        h_replay = _CarrierHttp(delete_status=404)
        c_rep = cell.client(h_replay)
        res = c_rep.materialize_to_vault(
            [{"processId": "p-carrier.jpg"}],
            create_gate=lambda thunk: send_ops.dispatch(
                "onlyfans", cell.AID, op, "vault_carrier", "vault_carrier",
                send_ops.digest({"anchor": run_id, "part": 0}),
                thunk).result,
        )
        assert res["carrier_post_id"] == h_retry.accepts[0]["id"] and res["carrier_deleted"] is True
        assert not [c for c in h_replay.calls if c[0] == "POST"] and len(h_replay.deletes) == 1

    before_rows = _rows("SELECT COUNT(*) FROM send_ops WHERE account=?", (cell.AID,))[0][0]
    with cell.cells(on=False):
        h_box = _CarrierHttp()
        _, item_box = await _run_carrier_batch(h_box)
        assert item_box["status"] == "done" and len(h_box.accepts) == 1 and len(h_box.deletes) == 1
    assert _rows("SELECT COUNT(*) FROM send_ops WHERE account=?", (cell.AID,))[0][0] == before_rows


async def case_story_partial_replay_reversed_picks_never_duplicates():
    aid = "spc_story_partial_rev"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, {"media_files": [11, 12], "per_run": 2, "remove_vault_dupe": False})
        fake = StoryClient()
        real_post = fake.post_story_from_url

        def fail_second_pre(url, **kw):
            if len(fake.calls) == 1:
                raise of_client.OFAPIError("download failed: 500")
            return real_post(url, **kw)

        fake.post_story_from_url = fail_second_pre
        _client(fake)
        with patch.object(automations.auto_stories, "pick_media_with_urls", return_value=([11, 12], {})):
            r1 = await ax.run_once(aid, KIND)
        assert r1["posted"] == 1 and r1["failed"] == 1 and fake.calls == ["https://cdn.invalid/11.jpg"], (r1, fake.calls)

        fake.post_story_from_url = real_post
        _repend(job)
        with patch.object(automations.auto_stories, "pick_media_with_urls", return_value=([12, 11], {})):
            r2 = await ax.run_once(aid, KIND)
        assert r2["status"] == "ok" and r2["posted"] == 2, r2
        assert fake.calls == ["https://cdn.invalid/11.jpg", "https://cdn.invalid/12.jpg"], fake.calls


async def case_story_replay_preserves_hide_upload_and_posted_at():
    aid = "spc_story_cleanup_meta"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, {"media_files": [11], "per_run": 1, "hours_to_live": 4, "remove_vault_dupe": True})
        fake = StoryClient()
        fake.results = [{"id": 915_001, "createdAt": "2026-12-15T08:00:00+00:00"}]
        _client(fake)
        first = await ax.run_once(aid, KIND)
        assert first["status"] == "ok" and len(fake.calls) == 1, first
        with sqlite3.connect(str(_harness.DB_PATH)) as c:
            c.execute("DELETE FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
        _repend(job)
        again = await ax.run_once(aid, KIND)
        assert again["status"] == "ok" and len(fake.calls) == 1 and again["stories"][0]["vault_id"] == 11, again
        (payload_raw, run_at), = _rows(
            "SELECT payload_json, run_at FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
        targets = json.loads(payload_raw)["targets"]
        assert {"story_id": 915_001} in targets, targets
        assert any(t.get("hide_upload", {}).get("exclude_ids") == [11] and t["hide_upload"].get("md5") == "a" * 32
                   for t in targets), targets
        assert run_at.startswith("2026-12-15 12:00:00"), run_at


async def case_story_restore_hold_stops_before_media_prep():
    import restore_reconcile

    aid = "spc_story_restore_hold"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        await _enqueue(aid, {"media_files": [11], "per_run": 1})
        fake = StoryClient()
        _client(fake)
        with sqlite3.connect(str(_harness.DB_PATH)) as db:
            db.execute(cell_hold.DDL)
            db.execute("INSERT INTO cell_holds (scope, platform, account, why, blocks, set_by, set_at)"
                       " VALUES ('creator', 'onlyfans', ?, 'restore', 'automations', 'test', '2026-12-15')", (aid,))
        with patch.object(cell_hold, "_path", str(_harness.DB_PATH)):
            out = await ax.run_once(aid, KIND)
        assert out["status"] == "skipped" and out["reason"] == "cell_held" and fake.made == 0, (out, fake.made)
        with sqlite3.connect(str(_harness.DB_PATH)) as db:
            db.execute("DELETE FROM cell_holds")

        with patch.object(restore_reconcile, "refuse_queue",
                          side_effect=send_tripwire.CellHeld(restore_reconcile.QueueHold("restore_gap_unconfirmed", "g"))):
            out2 = await ax.run_once(aid, KIND)
        assert out2["status"] == "skipped" and out2["reason"] == "cell_held" and fake.made == 0, (out2, fake.made)


async def case_story_large_count_capped_and_single_query():
    aid = "spc_story_cap"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        await _enqueue(aid, {"media_files": [11], "media_count": 5000, "remove_vault_dupe": False})
        fake = StoryClient()
        _client(fake)
        calls = []
        real = send_ops.completed_automated_parts

        def spy(a, k, t, anc, count, *, body=None):
            calls.append(count)
            return real(a, k, t, anc, count, body=body)

        with patch.object(send_ops, "completed_automated_parts", spy):
            out = await ax.run_once(aid, KIND)
        assert out["status"] == "ok" and out["posted"] == 1, out
        assert calls == [automations.auto_stories._MAX_STORIES_PER_RUN], calls


async def case_missing_upstream_id_marks_uncertain_on_manual_post_story_and_carrier():
    await cell._seed()
    cell.restart()
    empty = lambda fake, url, body: cell.Resp(200, {"ok": True}, url)

    with cell.cells():
        h_post = cell.FakeHttp(empty)
        req_p = cell.request({"x-op-id": "no-id-post"})
        with cell.route(req_p, cell.client(h_post)):
            try:
                await server.of_create_post(req_p, server._CreatePostBody(text="missing id"))
            except HTTPException as e:
                assert e.status_code == 502 and e.detail.get("op_state") == "uncertain", e.detail
            else:
                raise AssertionError("missing post id succeeded")
        op_p = send_ops.op_id("onlyfans", cell.AID, "feed_post", "feed", "no-id-post")
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_p)) == [("uncertain",)]

        h_story = _StoryHttp(empty)
        req_s = cell.request({"x-op-id": "no-id-story"})
        with cell.route(req_s, _story_client(h_story)):
            try:
                await server.of_create_story(server._CreateStoryBody(media_files=[{"processId": "p1"}]))
            except HTTPException as e:
                assert e.status_code == 502 and e.detail.get("op_state") == "uncertain", e.detail
            else:
                raise AssertionError("missing story id succeeded")
        op_s = send_ops.op_id("onlyfans", cell.AID, "story", "story", "no-id-story")
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_s)) == [("uncertain",)]

        h_car = _CarrierHttp(empty)
        run_id, item = await _run_carrier_batch(h_car)
        op_c = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", run_id, 0)
        assert item["status"] == "uncertain" and len([c for c in h_car.calls if c[0] == "POST"]) == 1, item
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_c)) == [("uncertain",)]


async def case_carrier_survives_empty_spool_and_never_holds_feed():
    import shutil
    await cell._seed()
    cell.restart()
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        c.execute("DELETE FROM send_ops WHERE account=?", (cell.AID,))
    with cell.cells():
        h_to = _CarrierHttp(cell.raises(curl.exceptions.Timeout("lost carrier", CurlECode.OPERATION_TIMEDOUT)))
        run_to, item_to = await _run_carrier_batch(h_to)
        op_to = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", run_to, 0)
        assert item_to["status"] == "uncertain"
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_to)) == [("uncertain",)]

        send_ops.preflight_automated(cell.AID, "feed_post", "feed")

        shutil.rmtree(vault_upload.SPOOL_ROOT, ignore_errors=True)
        class _OrphanHttp(_CarrierHttp):
            def get(self, url, headers=None, timeout=None):
                tail = url.split("/api2/v2")[-1]
                self.calls.append(("GET", tail, None))
                return cell.Resp(200, {"list": [{
                    "id": 99, "type": "post",
                    "entity": {"id": 8881, "text": f"tmp {of_client.VAULT_MARKER}"},
                }], "hasMore": False}, url)
        h_sweep = _OrphanHttp()
        out = vault_upload.sweep(lambda _aid: cell.client(h_sweep))
        assert out["carriers_deleted"] == 1 and out["carriers_failed"] == 0, out
        assert "/posts/8881" in h_sweep.deletes, h_sweep.deletes
        assert _rows("SELECT state, resolved_by FROM send_ops WHERE account=? AND op_id=?",
                     (cell.AID, op_to)) == [("resolved_not_sent", "vault-sweep")]

        op_live = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", "unretired-1", 0)
        dig = send_ops.digest({"anchor": "unretired-1", "part": 0, "media": ["a.jpg"]})
        send_ops.dispatch("onlyfans", cell.AID, op_live, "vault_carrier", "vault_carrier", dig,
                          lambda: {"id": 7772})
        assert _rows("SELECT state, resolved_at, resolved_by FROM send_ops WHERE account=? AND op_id=?",
                     (cell.AID, op_live)) == [("sent", None, None)]
        shutil.rmtree(vault_upload.SPOOL_ROOT, ignore_errors=True)
        h_live = _CarrierHttp()
        out2 = vault_upload.sweep(lambda _aid: cell.client(h_live))
        assert out2["carriers_deleted"] == 1 and "/posts/7772" in h_live.deletes, (out2, h_live.deletes)
        got = _rows("SELECT state, json_extract(result, '$.carrier_deleted'), resolved_by FROM send_ops WHERE account=? AND op_id=?",
                    (cell.AID, op_live))
        assert got == [("sent", 1, None)], got

        op_rs = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", "resolved-sent-1", 0)
        dig_rs = send_ops.digest({"anchor": "resolved-sent-1", "part": 0})
        claim_rs = send_ops.begin("onlyfans", cell.AID, op_rs, "vault_carrier", "vault_carrier", dig_rs)
        assert isinstance(claim_rs, send_ops.Claim)
        claim_rs._finish("uncertain")
        assert send_ops.resolve(cell.AID, op_rs, True, "owner") is True
        h_rs = _OrphanHttp()
        out3 = vault_upload.sweep(lambda _aid: cell.client(h_rs))
        assert out3["carriers_deleted"] == 1 and "/posts/8881" in h_rs.deletes, (out3, h_rs.deletes)
        assert _rows("SELECT json_extract(result, '$.carrier_deleted') FROM send_ops WHERE account=? AND op_id=?",
                     (cell.AID, op_rs)) == [(1,)]

        op_rec = send_ops.op_id("onlyfans", cell.AID, "vault_carrier", "vault_carrier", "reclaim-1", 0)
        dig_rec = send_ops.digest({"anchor": "reclaim-1", "part": 0})
        c_rec = send_ops.begin("onlyfans", cell.AID, op_rec, "vault_carrier", "vault_carrier", dig_rec)
        c_rec._finish("uncertain")
        assert send_ops.resolve(cell.AID, op_rec, False, "owner") is True
        send_ops.dispatch("onlyfans", cell.AID, op_rec, "vault_carrier", "vault_carrier", dig_rec,
                          lambda: {"id": 7773})
        assert _rows("SELECT resolved_at, resolved_by FROM send_ops WHERE account=? AND op_id=?",
                     (cell.AID, op_rec)) == [(None, None)]
        h_rec = _CarrierHttp()
        out4 = vault_upload.sweep(lambda _aid: cell.client(h_rec))
        assert out4["carriers_deleted"] == 1 and "/posts/7773" in h_rec.deletes, (out4, h_rec.deletes)


async def case_vault_batch_op_id_dedupes_resubmission_and_conflicts():
    import shutil
    await cell._seed()
    cell.restart()
    _vault_spool()
    with cell.cells():
        h1 = _CarrierHttp(cell.accept)
        h2 = _CarrierHttp(cell.accept)
        of_write._write_gates.pop(cell.AID, None)

        async def submit(http, op_id, filename, payload: bytes = b"x" * 16):
            c = cell.client(http)
            c.upload_claim = lambda path: of_client.UploadClaim(
                media={"processId": f"p-{Path(path).name}"}, dedupe_key=Path(path).name, size=len(payload))
            req = cell.request({"x-op-id": op_id})
            spawned: list = []
            f = UploadFile(file=io.BytesIO(payload), filename=filename,
                           headers=Headers({"content-type": "image/jpeg"}))
            tok = auth._request_user.set(auth.AuthedUser("u_spc", "owner", frozenset({cell.AID})))
            try:
                with cell.route(req, c), patch.object(server, "_spawn_bg", lambda coro, name: spawned.append(coro)):
                    out = await vault_import_api.of_vault_upload_batch(
                        req, files=[f], drive_links="", list_id="", meta="",
                        fan_username="", fan_id="", keep_open=False)
                    for coro in spawned:
                        await coro
                    return out
            finally:
                auth._request_user.reset(tok)

        first = await submit(h1, "batch-op-1", "a.jpg")
        again = await submit(h2, "batch-op-1", "a.jpg")
        assert again["run_id"] == first["run_id"] and not h2.accepts, (first, again, h2.calls)
        for label, fn, data in (("diff_name", "b.jpg", b"x" * 16), ("diff_bytes", "a.jpg", b"y" * 16)):
            try:
                await submit(h2, "batch-op-1", fn, data)
            except HTTPException as e:
                assert e.status_code == 409 and e.detail.get("error") == "op_conflict", (label, e.detail)
            else:
                raise AssertionError(f"{label} with same X-Op-Id must 409")

        shutil.rmtree(vault_upload.SPOOL_ROOT, ignore_errors=True)
        h3 = _CarrierHttp(cell.accept)
        await submit(h3, "batch-op-1", "a.jpg")
        assert not [c for c in h3.calls if c[0] == "POST"], h3.calls


async def case_auto_stories_reconciled_preserves_vault_id_and_empty_folder_schedules_cleanup():
    aid = "acc_story_f678"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"), patch.object(ax, "_CELLS", True):
        jid = await _enqueue(aid, {"media_files": [11, 22], "per_run": 2, "hours_to_live": 4, "remove_vault_dupe": False})
        c1 = StoryClient(fail=curl.exceptions.Timeout("lost ack", CurlECode.OPERATION_TIMEDOUT))
        _client(c1)
        await ax.run_once(aid, KIND)
        anchor = _jobs(aid)[-1][3]
        assert anchor, _jobs(aid)
        op0 = send_ops.automated_op_id(aid, "story", "story", anchor, part=0)
        assert send_ops.resolve(aid, op0, True, "owner") is True
        _repend(jid)
        c2 = StoryClient()
        _client(c2)
        await ax.run_once(aid, KIND)
        assert len(c2.calls) == 1 and c2.calls[0] != c1.calls[0] and set(c1.calls + c2.calls) == {
            "https://cdn.invalid/11.jpg", "https://cdn.invalid/22.jpg"
        }, (c1.calls, c2.calls)

        jid2 = await _enqueue(aid, {"media_files": [31, 32], "per_run": 2, "hours_to_live": 3, "remove_vault_dupe": False})
        payload2 = {"media_files": [31, 32], "per_run": 2, "hours_to_live": 3, "remove_vault_dupe": False,
                    "send_anchor": f"job:{jid2}"}
        with sqlite3.connect(str(_harness.DB_PATH)) as c:
            c.execute("UPDATE scheduled_jobs SET payload_json=? WHERE id=?", (json.dumps(payload2), jid2))
        op_p0 = send_ops.automated_op_id(aid, "story", "story", f"job:{jid2}", part=0)
        send_ops.dispatch(
            "onlyfans", aid, op_p0, "story", "story", send_ops.digest(payload2),
            lambda: {"story": {"id": 55501, "createdAt": "2026-12-16T07:00:00Z"}, "vault_id": 31},
        )
        c3 = StoryClient()
        _client(c3)
        with patch.object(automations.auto_stories, "pick_media_with_urls", return_value=([], {})):
            await ax.run_once(aid, KIND)
        jobs = _rows("SELECT payload_json FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
        sids = [t.get("story_id") for (raw,) in jobs for t in (json.loads(raw).get("targets") or [])]
        assert 55501 in sids, sids


async def case_auto_stories_old_hide_upload_does_not_suppress_new_story_delete():
    aid = "acc_story_f8"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"), patch.object(ax, "_CELLS", True):
        await _enqueue(aid, {"media_files": [11], "per_run": 1, "hours_to_live": 4, "remove_vault_dupe": True})
        c1 = StoryClient()
        _client(c1)
        await ax.run_once(aid, KIND)
        jid2 = await _enqueue(aid, {"media_files": [11], "per_run": 1, "hours_to_live": 4, "remove_vault_dupe": True})
        anchor2 = f"job:{jid2}"
        payload2 = {"media_files": [11], "per_run": 1, "hours_to_live": 4, "remove_vault_dupe": True,
                    "send_anchor": anchor2}
        with sqlite3.connect(str(_harness.DB_PATH)) as c:
            c.execute("UPDATE scheduled_jobs SET payload_json=? WHERE id=?", (json.dumps(payload2), jid2))
        op2 = send_ops.automated_op_id(aid, "story", "story", anchor2, part=0)
        send_ops.dispatch(
            "onlyfans", aid, op2, "story", "story", send_ops.digest(payload2),
            lambda: {"story": {"id": 999888, "createdAt": "2026-12-16T08:00:00Z"},
                     "upload": {"md5": "abc", "size": 123}, "vault_id": 11},
        )
        c2 = StoryClient()
        _client(c2)
        await ax.run_once(aid, KIND)
        jobs = _rows("SELECT payload_json FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
        sids = [t.get("story_id") for (raw,) in jobs for t in (json.loads(raw).get("targets") or []) if "story_id" in t]
        assert 999888 in sids and len(sids) == 2, sids


async def case_fansly_create_post_schedule_refusals_and_deliveries():
    import fansly_client
    import fansly_shim
    import platforms

    fid = "fansly_f2_post"
    assert "/post" in fansly_client.DELIVERIES
    await cell._seed()
    cell.restart()
    sent_bodies: list[dict] = []

    class _FakeFanslyHttp:
        def __init__(self, status_code: int = 200):
            self._status = status_code

        def request(self, method, url, *, params=None, json=None, headers=None, timeout=None):
            path = url.split("/api/v1")[-1]
            sent_bodies.append({"method": method, "path": path, "body": json})
            if self._status >= 400:
                return cell.Resp(self._status, {"success": False, "error": {"code": 99, "details": "bad"}}, url)
            resp = {} if (json or {}).get("scheduledFor") else {"id": "7001"}
            return cell.Resp(200, {"success": True, "response": resp}, url)

    def _make_fansly(status_code: int = 200):
        import types
        c = object.__new__(fansly_shim.FanslyShimClient)
        c.session = types.SimpleNamespace(account_id=fid)
        c._wall_id = "w1"
        c.timeout = 5
        c.dry_run = False
        c.http = _FakeFanslyHttp(status_code)
        c._headers = lambda *_a, **_k: {}
        return c

    orig_platform = accounts.get_platform
    orig_reg_platform = server.account_registry.get_platform
    accounts.get_platform = lambda aid: "fansly" if aid == fid else orig_platform(aid)
    server.account_registry.get_platform = lambda aid: "fansly" if aid == fid else orig_reg_platform(aid)
    try:
        with cell.cells(accounts=f"fansly:{fid}"):
            req_sched = cell.request({"x-account-id": fid, "x-op-id": "f-sched-1"})
            with cell.route(req_sched, _make_fansly()):
                out = await server.of_create_post(
                    req_sched, server._CreatePostBody(text="later", posted_at="2099-01-01T10:00:00Z"))
            assert out["scheduled"] is True and out["id"] is None, out
            assert sent_bodies[-1]["body"]["scheduledFor"] > 0, sent_bodies[-1]
            op_s = send_ops.op_id("fansly", fid, "feed_post", "feed", "f-sched-1")
            assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (fid, op_s)) == [("sent",)]

            for label, body_kw in (
                ("media", {"text": "pic", "media_files": [1]}),
                ("save_for_later", {"text": "draft", "save_for_later": True}),
                ("expire_days", {"text": "temp", "expire_days": 7}),
            ):
                req_b = cell.request({"x-account-id": fid, "x-op-id": f"f-blk-{label}"})
                with cell.route(req_b, _make_fansly()):
                    try:
                        await server.of_create_post(req_b, server._CreatePostBody(**body_kw))
                    except HTTPException as e:
                        assert e.status_code == 501, (label, e.status_code, e.detail)
                    else:
                        raise AssertionError(f"{label} must 501 before claim")
                op_b = send_ops.op_id("fansly", fid, "feed_post", "feed", f"f-blk-{label}")
                assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (fid, op_b)) == []

            for label, bad_at in (("bad_iso", "not-a-date"), ("past", "2020-01-01T00:00:00Z")):
                req_bad = cell.request({"x-account-id": fid, "x-op-id": f"f-bad-{label}"})
                with cell.route(req_bad, _make_fansly()):
                    try:
                        await server.of_create_post(req_bad, server._CreatePostBody(text="nope", posted_at=bad_at))
                    except HTTPException as e:
                        assert e.status_code == 400, (label, e.status_code, e.detail)
                    else:
                        raise AssertionError(f"{label} must 400 before claim")
                op_bad = send_ops.op_id("fansly", fid, "feed_post", "feed", f"f-bad-{label}")
                assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (fid, op_bad)) == []

            req_422 = cell.request({"x-account-id": fid, "x-op-id": "f-422-1"})
            with cell.route(req_422, _make_fansly(422)):
                try:
                    await server.of_create_post(req_422, server._CreatePostBody(text="nope"))
                except (HTTPException, fansly_client.FanslyAPIError) as e:
                    assert not send_ops.is_uncertain(e), e
                else:
                    raise AssertionError("422 must fail")
            op_422 = send_ops.op_id("fansly", fid, "feed_post", "feed", "f-422-1")
            assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (fid, op_422)) == [("refused",)]
    finally:
        accounts.get_platform = orig_platform
        server.account_registry.get_platform = orig_reg_platform


async def case_legacy_front_validates_id_and_lists_resolves_uncertain():
    await cell._seed()
    cell.restart()
    empty = lambda fake, url, body: cell.Resp(200, {"ok": True}, url)
    with cell.cells(on=False), patch.object(send_ops, "legacy_front", return_value=True), \
            patch.object(usa, "legacy_front", return_value=True):
        h_post = cell.FakeHttp(empty)
        req_p = cell.request({"x-op-id": "leg-post-1"})
        with cell.route(req_p, cell.client(h_post)):
            try:
                await server.of_create_post(req_p, server._CreatePostBody(text="no id"))
            except HTTPException as e:
                assert e.status_code == 502 and e.detail.get("op_state") == "uncertain", e.detail
            else:
                raise AssertionError("legacy front missing id must be uncertain")
        op_p = send_ops.op_id("onlyfans", cell.AID, "feed_post", "feed", "leg-post-1")
        tok = auth._request_user.set(auth.AuthedUser("u_leg", "owner", frozenset({cell.AID})))
        try:
            listed = await usa.list_unconfirmed_sends(cell.AID)
            hit = next((r for r in listed["rows"] if r.get("op_id") == op_p), None)
            assert hit is not None and hit["link"] == "post", listed
            res = await usa.resolve_unconfirmed_send(
                cell.AID, usa.ResolveBody(op_id=op_p, updated_at=hit["updated_at"], outcome="not_sent"))
            assert res == {"status": "not_sent"}, res
        finally:
            auth._request_user.reset(tok)
        import permissions
        assert permissions.route_pages(permissions.UNCONFIRMED_SENDS, "GET") == (permissions.COMPOSER_PAGE, "/growth/auto-funnel")
        assert permissions.route_pages(permissions.RESOLVE_SEND, "POST") == (permissions.COMPOSER_PAGE,)

        req_car = cell.request({})
        f_leg = UploadFile(file=io.BytesIO(b"x" * 16), filename="leg.jpg",
                           headers=Headers({"content-type": "image/jpeg"}))
        tok2 = auth._request_user.set(auth.AuthedUser("u_leg", "owner", frozenset({cell.AID})))
        try:
            with cell.route(req_car, cell.client(_CarrierHttp())):
                try:
                    await vault_import_api.of_vault_upload_batch(
                        req_car, files=[f_leg], drive_links="", list_id="", meta="",
                        fan_username="", fan_id="", keep_open=False)
                except HTTPException as e:
                    assert e.status_code == 409 and e.detail.get("error") == "no_anchor", e.detail
                else:
                    raise AssertionError("keyless legacy carrier batch must 409 no_anchor")
        finally:
            auth._request_user.reset(tok2)

    with cell.cells():
        h_s = _StoryHttp(cell.accept)
        req_s1 = cell.request({"x-op-id": "sig-rot-1"})
        with cell.route(req_s1, _story_client(h_s)):
            r1 = await server.of_create_story(server._CreateStoryBody(
                media_url="https://cdn.example/photo-9.jpg?Policy=old&Signature=aaa"))
        req_s2 = cell.request({"x-op-id": "sig-rot-1"})
        with cell.route(req_s2, _story_client(h_s)):
            r2 = await server.of_create_story(server._CreateStoryBody(
                media_url="https://cdn.example/photo-9.jpg?Policy=new&Signature=bbb"))
        assert r2 == r1 and len(h_s.accepts) == 1, (r1, r2, h_s.calls)


_harness.run()
