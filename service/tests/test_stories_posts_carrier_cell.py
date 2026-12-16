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


async def _run_carrier_batch(http: _CarrierHttp):
    _vault_spool()
    of_write._write_gates.pop(cell.AID, None)
    c = cell.client(http)
    c.upload_claim = lambda path: of_client.UploadClaim(
        media={"processId": f"p-{Path(path).name}"}, dedupe_key=Path(path).name, size=16)
    req = cell.request({})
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
    return out["run_id"], (vault_upload.latest_run(cell.AID) or {}).get("items", [{}])[0]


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
        op = send_ops.op_id("onlyfans", cell.AID, "feed_post", "feed", run_id, 0)
        assert item["status"] == "done" and item["vault_id"] == 901 and item["carrier_deleted"] is True, item
        assert len(h_retry.accepts) == 1 and len(h_retry.deletes) == 1
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op)) == [("sent",)]

        h_to = _CarrierHttp(cell.raises(curl.exceptions.Timeout("lost carrier", CurlECode.OPERATION_TIMEDOUT)))
        run_to, item_to = await _run_carrier_batch(h_to)
        op_to = send_ops.op_id("onlyfans", cell.AID, "feed_post", "feed", run_to, 0)
        posts = [c for c in h_to.calls if c[0] == "POST"]
        assert len(posts) == 1 and item_to["status"] == "uncertain" and item_to.get("carrier_intent"), (posts, item_to)
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_to)) == [("uncertain",)]

        h_500 = _CarrierHttp(cell.status(500))
        run_500, item_500 = await _run_carrier_batch(h_500)
        op_500 = send_ops.op_id("onlyfans", cell.AID, "feed_post", "feed", run_500, 0)
        assert len([c for c in h_500.calls if c[0] == "POST"]) == 1 and item_500["status"] == "uncertain", item_500
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_500)) == [("uncertain",)]

        h_replay = _CarrierHttp(delete_status=404)
        c_rep = cell.client(h_replay)
        res = c_rep.materialize_to_vault(
            [{"processId": "p-carrier.jpg"}],
            create_gate=lambda thunk: send_ops.dispatch(
                "onlyfans", cell.AID, op, "feed_post", "feed",
                send_ops.digest({"run_id": run_id, "part": 0, "media": ["carrier.jpg"]}),
                thunk, manual=True).result,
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
        op_c = send_ops.op_id("onlyfans", cell.AID, "feed_post", "feed", run_id, 0)
        assert item["status"] == "uncertain" and len([c for c in h_car.calls if c[0] == "POST"]) == 1, item
        assert _rows("SELECT state FROM send_ops WHERE account=? AND op_id=?", (cell.AID, op_c)) == [("uncertain",)]


_harness.run()
