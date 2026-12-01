#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

import accounts  # noqa: E402
import automation_executor as ax  # noqa: E402
import automations.auto_posts  # noqa: E402,F401
import send_ops  # noqa: E402
import _send_kill as sk  # noqa: E402
import _send_kill_cell as cell  # noqa: E402

accounts.get_platform = lambda aid: "onlyfans"
KIND = "auto_posts"


class Posting:
    def __init__(self, fail: Exception | None = None):
        self.calls: list[str] = []
        self.made = 0
        self.fail = fail
        self._next = 880_000
        self.vault_items = []
        self.vault_reads = 0

    def vault_media(self, **_kw):
        self.vault_reads += 1
        return {"list": self.vault_items}

    def create_post(self, text, **_kw):
        self.calls.append(text)
        if self.fail is not None:
            raise self.fail
        self._next += 1
        return {"id": self._next, "rawText": text, "text": f"<p>{text}</p>", "media": []}


def _client(fake: Posting):
    def make(_aid):
        fake.made += 1
        return fake
    ax._make_client = make


def _rows(sql: str, args: tuple) -> list[tuple]:
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        return c.execute(sql, args).fetchall()


def _jobs(aid: str) -> list[tuple]:
    return _rows("SELECT id, status, run_at, json_extract(payload_json, '$.send_anchor') FROM scheduled_jobs"
                 " WHERE account_id=? AND kind=? ORDER BY id", (aid, KIND))


def _repend(job: int) -> None:
    with sqlite3.connect(str(_harness.DB_PATH)) as c:
        c.execute("UPDATE scheduled_jobs SET status='pending', run_at=datetime('now','-1 minute') WHERE id=?", (job,))


async def _enqueue(aid: str, posts: list[dict]) -> int:
    await sk.seed_account(aid)
    return await ax.enqueue_job(aid, KIND, payload={"posts": posts}, run_at=datetime.utcnow() - timedelta(seconds=5))


async def case_held_feed_releases_job_before_any_of_call():
    aid = "apc_held"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, [{"text": "later"}])
        platform, op, target, dig = send_ops._automated_op(aid, "feed_post", "feed", "other-run", 0, None)
        claim = send_ops.begin(platform, aid, op, "feed_post", target, dig)
        assert isinstance(claim, send_ops.Claim)
        cell.restart()
        fake = Posting()
        _client(fake)
        with patch.object(ax, "_CELLS", True):
            out = await ax.run_once(aid, KIND)
    assert out["status"] == "skipped" and out["reason"] == "fan_held", out
    (jid, status, run_at, anchor), = _jobs(aid)
    assert jid == job and status == "pending" and anchor, _jobs(aid)
    assert datetime.fromisoformat(run_at) > datetime.utcnow() + timedelta(seconds=50), run_at
    assert fake.made == 0 and fake.calls == [], (fake.made, fake.calls)


async def case_replay_keeps_one_post_row_and_one_drip():
    aid = "apc_replay"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, [{"text": "first"}, {"text": "second", "delay_minutes": 60}])
        fake = Posting()
        _client(fake)
        first = await ax.run_once(aid, KIND)
        drip = [j for j in _jobs(aid) if j[0] != job]
        _repend(job)
        again = await ax.run_once(aid, KIND)
    assert first["status"] == "ok" and again["status"] == "ok", (first, again)
    assert fake.calls == ["first"], fake.calls
    assert again["of_post_id"] == first["of_post_id"] and again["local_post_id"] == first["local_post_id"]
    posts = _rows("SELECT of_post_id, text FROM posts WHERE account_id=?", (aid,))
    assert posts == [(first["of_post_id"], "first")], posts
    assert len(drip) == 1 and [j for j in _jobs(aid) if j[0] != job] == drip, (drip, _jobs(aid))
    assert [r[2] for r in send_ops.uncertain(aid)] == [] and _rows(
        "SELECT state FROM send_ops WHERE account=?", (aid,)) == [("sent",)]


async def case_replay_records_the_stored_post_not_a_new_pick():
    aid = "apc_repick"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, [{"texts": ["one", "two", "three", "four"], "hours_to_live": 2}])
        fake = Posting()
        _client(fake)
        await ax.run_once(aid, KIND)
        with sqlite3.connect(str(_harness.DB_PATH)) as c:
            c.execute("DELETE FROM posts WHERE account_id=?", (aid,))
            c.execute("DELETE FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
        outs = []
        for _ in range(4):
            _repend(job)
            outs.append(await ax.run_once(aid, KIND))
    assert all(o["status"] == "ok" for o in outs), outs
    assert outs[0]["delete_job_id"] and [o["delete_job_id"] for o in outs[1:]] == [None] * 3, outs
    assert len(fake.calls) == 1, fake.calls
    posts = _rows("SELECT text FROM posts WHERE account_id=?", (aid,))
    assert posts == [(fake.calls[0],)], (posts, fake.calls)
    deletes = _rows("SELECT payload_json FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
    assert len(deletes) == 1, deletes


async def case_media_replay_survives_empty_folder():
    aid = "apc_media_replay"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, [{"media_folder_id": 17, "hours_to_live": 2}])
        fake = Posting()
        _client(fake)
        fake.vault_items = [{"id": 42, "files": {"full": {"url": "https://local-fixture.invalid/42"}}}]
        assert (await ax.run_once(aid, KIND))["status"] == "ok"
        fake.vault_items = []
        with sqlite3.connect(str(_harness.DB_PATH)) as c:
            c.execute("DELETE FROM posts WHERE account_id=?", (aid,))
            c.execute("DELETE FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,))
        _repend(job)
        out = await ax.run_once(aid, KIND)
        assert out["status"] == "ok" and out["delete_job_id"] and fake.vault_reads == 1, out
        assert _rows("SELECT of_post_id FROM posts WHERE account_id=?", (aid,)) == [(out["of_post_id"],)]
        assert len(fake.calls) == 1


async def case_missing_post_id_holds_feed():
    aid = "apc_no_id"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, [{"text": "first"}, {"text": "second", "delay_minutes": 60}])
        fake = Posting()
        _client(fake)
        with patch.object(fake, "create_post", return_value={"text": "accepted?"}) as send:
            await ax.run_once(aid, KIND)
            assert [r["kind"] for r in send_ops.uncertain(aid)] == ["feed_post"]
            _repend(job)
            await ax.run_once(aid, KIND)
            assert send.call_count == 1 and len(_jobs(aid)) == 1


async def case_restore_parks_due_standalone_post():
    aid = "apc_restore"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, [{"text": "already sent after snapshot"}])
        later = await ax.enqueue_job(aid, KIND, payload={"posts": [{"text": "future"}]},
                                     run_at=datetime.utcnow() + timedelta(days=1))
        assert await ax.park_restore([aid], datetime.utcnow()) == 1
        assert [(jid, state) for jid, state, *_ in _jobs(aid)] == [(job, "error"), (later, "pending")]


async def case_anchor_refusal_precedes_media_read():
    aid = "apc_no_anchor"
    with cell.cells(accounts=f"onlyfans:{aid}"):
        fake = Posting()
        fake.vault_items = [{"id": 42, "files": {"full": {"url": "https://local-fixture.invalid/42"}}}]
        _client(fake)
        try:
            await automations.auto_posts.run(aid, {"posts": [{"media_folder_id": 17}]}, run_id=0)
        except send_ops.SendRefused as e:
            assert e.detail["error"] == "no_anchor", e.detail
        else:
            assert False, "post without anchor"
        assert fake.vault_reads == 0 and fake.made == 0


async def case_marked_sent_continues_the_list_without_a_post_row():
    aid = "apc_marked"
    cell.restart()
    with cell.cells(accounts=f"onlyfans:{aid}"):
        job = await _enqueue(aid, [{"text": "maybe", "hours_to_live": 2}, {"text": "next", "delay_minutes": 60}])
        fake = Posting(fail=TimeoutError("reply lost"))
        _client(fake)
        await ax.run_once(aid, KIND)
        (row,) = send_ops.uncertain(aid)
        assert row["kind"] == "feed_post" and row["target"] == "feed", row
        import httpx
        from fastapi import FastAPI

        import auth
        import unconfirmed_sends_api as usa
        assert [r["link"] for r in usa._op_rows(aid)] == ["post"], usa._op_rows(aid)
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
    assert out["status"] == "ok" and out.get("reconciled") is True and out["remaining"] == 1, out
    assert out.get("delete_skipped") == "post_id_unknown", out
    assert fake.calls == ["maybe"], fake.calls
    assert _rows("SELECT 1 FROM posts WHERE account_id=?", (aid,)) == []
    assert _rows("SELECT 1 FROM scheduled_jobs WHERE account_id=? AND kind='unsend_messages'", (aid,)) == []
    drip = [json.loads(p) for (p,) in _rows("SELECT payload_json FROM scheduled_jobs WHERE account_id=? AND kind=?"
                                            " AND id != ?", (aid, KIND, job))]
    assert [d["posts"] for d in drip] == [[{"text": "next", "delay_minutes": 60}]], drip


_harness.run()
