from __future__ import annotations

import _harness

import contextlib  # noqa: E402
import json  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

from s4s_cells import IDLE_TICK_S, TICK_S, UNPLACED, next_sleep  # noqa: E402

DRILL_TICK_S = 0.5
from test_cell_notices_relays import KEYS, NOVA_A, NOVA_B, Fleet, _ask, _cookie, _log, _q, _save, _wait, shared_fleet  # noqa: E402

NOVA_C = "900539700124344322"
CELL = {NOVA_A: "s02", NOVA_B: "s03", NOVA_C: "s02"}
ORDERS = "SELECT id, request_id, poster_account_id, status, reason FROM s4s_schedule ORDER BY id"


class S4SFleet(Fleet):
    def __init__(self, root: Path, cells: bool = True):
        super().__init__(root, cells)
        self.app = "cells_s4s_app:app"
        doc = json.loads(self.placement.read_text())
        doc["accounts"] = {f"onlyfans:{a}": c for a, c in CELL.items()}
        for sid, cell in doc["cells"].items():
            cell["relay"] = f"127.0.0.1:{self.port[sid]}"
        self.placement.write_text(json.dumps(doc))
        self.initial_placement = self.placement.read_text()
        for sid in ("s02", "s03"):
            self.extra[sid]["OI_ACCOUNTS"] = ",".join(f"onlyfans:{a}" for a, c in CELL.items() if c == sid)

    def _env(self, sid: str) -> dict:
        return {**super()._env(sid), "DRILL_POSTS": str(self.root / sid / "posts.jsonl"),
                "DRILL_S4S_TICK_S": str(DRILL_TICK_S)}

    def posts(self, sid: str) -> list[dict]:
        p = self.root / sid / "posts.jsonl"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


@contextlib.contextmanager
def _fleet(*sids: str, cells: bool = True):
    with tempfile.TemporaryDirectory() as t:
        f = S4SFleet(Path(t), cells)
        try:
            f.start(*sids)
            yield f
        finally:
            f.stop_all()


_S4S_TABLES = (
    "s4s_schedule", "s4s_requests", "s4s_media", "s4s_posts", "s4s_profiles",
    "s4s_blocks", "scheduled_jobs", "posts", "send_ops", "automation_runs", "actions",
)


def _reset_s4s(f: S4SFleet) -> None:
    if f.extra["s01"].pop("S4S_LIVE_POSTING", None) is not None:
        f.stop("s01")
    f.ensure_running("s01", "s02", "s03")
    for sid in ("s02", "s03"):
        st, _h, raw = _ask(f.port[sid], "GET", "/_drive/pause")
        assert st == 200, (sid, st, raw[:300])
    f.restore_placement()
    for sid in ("s01", "s02", "s03"):
        work = f.root / sid
        for name in ("posts.jsonl", "pause.hold", "media-pause.hold", "media-malformed.hold", "sync.hold", "cut.name"):
            (work / name).unlink(missing_ok=True)
        for mark in work.glob("cut-*.done"):
            mark.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(f.db[sid], timeout=30)) as c, c:
            for tbl in _S4S_TABLES:
                c.execute(f"DELETE FROM {tbl}")
    f.mark_logs()
    for sid in ("s02", "s03"):
        st, _h, raw = _ask(f.port[sid], "GET", "/_drive/resume")
        assert st == 200, (sid, st, raw[:300])


def _shared_fleet():
    return shared_fleet(S4SFleet, ("s01", "s02", "s03"), _reset_s4s, _S4S_TABLES, frozenset({
        "accounts", "users", "user_accounts", "user_settings", "employees"}))


def _call(port: int, method: str, path: str, who: dict, body: dict | None = None, want: int = 200) -> dict:
    st, _h, raw = _ask(port, method, path, who, body)
    assert st == want, (method, path, st, raw[:400])
    return json.loads(raw) if raw else {}


def _signed_in(f: S4SFleet) -> dict:
    ctl = f.port["s01"]
    if f.owner is None:
        st, h, raw = _ask(ctl, "POST", "/auth/register", body={"username": "acmeowner", "password": "Owner-Pw-77"})
        assert st == 200, (st, raw[:300])
        f.owner = (json.loads(raw)["user_id"], {"Cookie": _cookie(h)})
    owner, who = f.owner
    with contextlib.closing(sqlite3.connect(f.db["s01"], timeout=30)) as c, c:
        for aid in CELL:
            c.execute("INSERT OR IGNORE INTO accounts (id, is_active_default) VALUES (?, 1)", (aid,))
            c.execute("INSERT OR IGNORE INTO user_accounts (user_id, account_id, created_at) VALUES (?, ?, '2026')",
                      (owner, aid))
    for sid in ("s02", "s03"):
        _wait(lambda sid=sid: _q(f.db[sid], "SELECT COUNT(*) FROM user_accounts WHERE user_id = ?",
                                 (owner,)) == [(len(CELL),)], 60)
    st, h, raw = _ask(ctl, "POST", "/auth/actor", who)
    assert st == 200, (st, raw[:300])
    return {"Cookie": f"{who['Cookie']}; {_cookie(h)}"}


def _opt_in(f: S4SFleet, who: dict, *aids: str) -> dict[str, int]:
    for aid in aids:
        port = f.port[CELL[aid]]
        _call(port, "PUT", f"/admin/s4s/profiles/{aid}", who, {"opted_in": True, "daily_limit": 3})
        _call(port, "POST", f"/admin/s4s/profiles/{aid}/posts", who, {"caption": f"Go follow {aid[-4:]}"})
    _wait(lambda: _q(f.db["s01"], f"SELECT COUNT(*) FROM s4s_profiles WHERE opted_in = 1 AND account_id IN"
                                  f" ({','.join('?' * len(aids))})", aids) == [(len(aids),)], 20)
    by_user: dict = {}

    def listed() -> bool:
        by_user.update({p["username"]: p["profile_id"] for p in _call(f.port["s01"], "GET", "/admin/s4s/discover", who)})
        return all(f"c{aid[-4:]}" in by_user for aid in aids)
    _wait(listed, 20)
    return {aid: by_user[f"c{aid[-4:]}"] for aid in aids}


def _accepted(f: S4SFleet, who: dict, pids: dict, frm: str, to: str, days: int = 1) -> list[int]:
    ctl = f.port["s01"]
    at = (datetime.utcnow() + timedelta(days=days)).replace(microsecond=0).isoformat() + "Z"
    req = _call(ctl, "POST", "/admin/s4s/requests", who,
                {"from_account_id": frm, "to_profile_id": pids[to], "slot_at": at}, want=201)
    _call(ctl, "POST", f"/admin/s4s/requests/{req['id']}/accept", who)
    ids = [r[0] for r in _q(f.db["s01"], "SELECT id FROM s4s_schedule WHERE request_id = ? ORDER BY id", (req["id"],))]
    assert len(ids) == 2, ids
    return ids


def _local(f: S4SFleet, sid: str, slot: int) -> tuple | None:
    rows = _q(f.db[sid], "SELECT status, reason FROM s4s_schedule WHERE id = ?", (slot,))
    return rows[0] if rows else None


def _poster(f: S4SFleet, slot: int) -> str:
    return _q(f.db["s01"], "SELECT poster_account_id FROM s4s_schedule WHERE id = ?", (slot,))[0][0]


def _due(f: S4SFleet, sid: str, slot: int) -> None:
    with contextlib.closing(sqlite3.connect(f.db[sid], timeout=30)) as c, c:
        c.execute("UPDATE scheduled_jobs SET run_at = datetime('now', '-1 minute'), status = 'pending'"
                  " WHERE kind = 's4s_post' AND json_extract(payload_json, '$.slot_id') = ?"
                  " AND status IN ('pending', 'running')", (slot,))


def _run(f: S4SFleet, aid: str) -> list[dict]:
    st, _h, raw = _ask(f.port[CELL[aid]], "GET", f"/_drive/run/{aid}")
    assert st == 200, (st, raw[:300])
    return json.loads(raw)["runs"]


def _control(f: S4SFleet, slot: int) -> str:
    return _q(f.db["s01"], "SELECT status FROM s4s_schedule WHERE id = ?", (slot,))[0][0]


def _materialized(f: S4SFleet, slots: list[int]) -> None:
    for slot in slots:
        sid = CELL[_poster(f, slot)]
        _wait(lambda sid=sid, slot=slot: _local(f, sid, slot) == ("scheduled", None), 20)


@_harness.fleet_only
def case_cross_cell_pair_posts_once_on_each_cell() -> None:
    with _shared_fleet() as f:
        who = _signed_in(f)
        pids = _opt_in(f, who, NOVA_A, NOVA_B)
        profiles = _call(f.port["s01"], "GET", "/admin/s4s/profiles", who)["profiles"]
        mirrored = next(profile for profile in profiles if profile["account_id"] == NOVA_A)["posts"]
        assert len(mirrored) == 1 and mirrored[0]["id"] is None, mirrored
        assert mirrored[0]["caption"] == f"Go follow {NOVA_A[-4:]}", mirrored
        owned = _call(f.port["s02"], "PUT", f"/admin/s4s/profiles/{NOVA_A}", who, {"daily_limit": 3})
        assert isinstance(owned["posts"][0]["id"], int), owned
        slots = _accepted(f, who, pids, NOVA_A, NOVA_B)
        headers = {"Authorization": f"Bearer {KEYS['s02']}"}
        foreign_slot = next(slot for slot in slots if _poster(f, slot) == NOVA_B)
        status, _headers, raw = _ask(f.port["s01"], "POST", "/fleet/s4s/claim", headers,
                                     {"account_id": NOVA_B, "slot_id": foreign_slot})
        refused = _call(f.port["s01"], "POST", "/fleet/s4s/sync", headers,
                        {"profiles": [{"account_id": NOVA_B}]})
        assert (status, json.loads(raw), refused["refused"]) == (
            404, {"claimed": False, "reason": "not_placed"}, 1
        ), (status, raw, refused)
        assert _control(f, foreign_slot) == "scheduled"
        _materialized(f, slots)
        for sid in ("s02", "s03"):
            assert len(_q(f.db[sid], ORDERS)) == 1, (sid, _q(f.db[sid], ORDERS))
        assert _q(f.db["s02"], "SELECT COUNT(*) FROM s4s_requests") == [(1,)]
        f.stop("s01")
        f.extra["s01"]["S4S_LIVE_POSTING"] = "0"
        f.start("s01")
        mine = next(s for s in slots if _poster(f, s) == NOVA_A)
        paused = _call(f.port["s01"], "POST", "/fleet/s4s/claim", headers,
                       {"account_id": NOVA_A, "slot_id": mine, "platform": "onlyfans"})
        assert paused == {"claimed": False, "reason": "writes_paused"}, paused
        assert _control(f, mine) == "scheduled"
        _due(f, "s02", mine)
        run = _run(f, NOVA_A)
        assert [r.get("reason") for r in run] == ["writes_paused"], run
        assert _local(f, "s02", mine) == ("scheduled", None) and not f.posts("s02")
        assert _q(f.db["s02"], "SELECT status FROM scheduled_jobs WHERE kind = 's4s_post'") == [("pending",)]
        f.stop("s01")
        del f.extra["s01"]["S4S_LIVE_POSTING"]
        f.start("s01")
        for slot in slots:
            _due(f, CELL[_poster(f, slot)], slot)
        pause = f.root / "s02" / "pause.hold"
        pause.touch()
        run = _run(f, NOVA_A)
        assert run and all(r.get("reason") == "writes_paused" for r in run), run
        assert _local(f, "s02", mine)[0] == "scheduled" and not f.posts("s02")
        assert _q(f.db["s02"], "SELECT status FROM scheduled_jobs WHERE kind = 's4s_post'") == [("pending",)]
        pause.unlink()
        _due(f, "s02", mine)
        for aid in (NOVA_A, NOVA_B):
            runs = _run(f, aid)
            assert [r["status"] for r in runs] == ["ok"], runs
            assert _run(f, aid) == []
        a, b = f.posts("s02"), f.posts("s03")
        assert [p["account"] for p in a] == [NOVA_A] and [p["account"] for p in b] == [NOVA_B], (a, b)
        assert a[0]["text"].startswith(f"Go follow {NOVA_B[-4:]}\n@c{NOVA_B[-4:]}"), a
        for slot in slots:
            _wait(lambda slot=slot: _control(f, slot) == "posted", 20)
        day = datetime.utcnow().date()
        sched = _call(f.port["s01"], "GET", f"/admin/s4s/schedule?from={day}T00:00:00Z"
                      f"&to={day + timedelta(days=30)}T00:00:00Z", who)
        assert sorted(s["display_status"] for s in sched) == ["In progress", "In progress"], sched
        mine = next(s for s in slots if _poster(f, s) == NOVA_A)
        for sid in ("s01", "s02"):
            with contextlib.closing(sqlite3.connect(f.db[sid], timeout=30)) as c, c:
                c.execute("UPDATE s4s_schedule SET remove_at = datetime('now', '-1 hour') WHERE id = ?", (mine,))
        path = f"/admin/s4s/schedule?from={day}T00:00:00Z&to={day + timedelta(days=30)}T00:00:00Z"
        def display():
            return next(s["display_status"] for s in _call(f.port["s01"], "GET", path, who) if s["id"] == mine)
        assert display() == "In progress"
        with contextlib.closing(sqlite3.connect(f.db["s02"], timeout=30)) as c, c:
            c.execute("UPDATE posts SET status = 'deleted' WHERE id = (SELECT post_id FROM s4s_schedule WHERE id = ?)",
                      (mine,))
        _wait(lambda: display() == "Completed", 20)
        _save("137-01-schedule.json", sched)
        for sid in ("s02", "s03"):
            st, _h, raw = _ask(f.port[sid], "POST", "/admin/s4s/requests", who,
                               {"from_account_id": NOVA_A, "to_profile_id": pids[NOVA_B], "slot_at": "2030-01-01T06:00:00Z"})
            assert st == 403 and b"agency_write_on_data_cell" in raw, (st, raw)
        print(f"box1: s02 + s03 each posted once (FakeOF {len(a)} + {len(b)}); Control orders posted")


@_harness.fleet_only
def case_cancel_before_slot_and_control_down() -> None:
    with _shared_fleet() as f:
        who = _signed_in(f)
        pids = _opt_in(f, who, NOVA_A, NOVA_B)
        slots = _accepted(f, who, pids, NOVA_A, NOVA_B)
        _materialized(f, slots)
        for slot in slots:
            _call(f.port["s01"], "POST", f"/admin/s4s/slots/{slot}/cancel", who)
        for slot in slots:
            sid = CELL[_poster(f, slot)]
            _wait(lambda sid=sid, slot=slot: _local(f, sid, slot) == ("canceled", "owner_canceled"), 20)
            _due(f, sid, slot)
        for aid in (NOVA_A, NOVA_B):
            assert [r.get("reason") for r in _run(f, aid)] == ["canceled"]
        assert f.posts("s02") == f.posts("s03") == []
        print("box2a: both slots canceled on Control before the slot; both Cells dropped their order, 0 posts")

        raced = _accepted(f, who, pids, NOVA_A, NOVA_B, days=2)
        _materialized(f, raced)
        mine = next(s for s in raced if _poster(f, s) == NOVA_A)
        hold = f.root / "s02" / "sync.hold"
        hold.write_text("1")
        time.sleep(DRILL_TICK_S + 1)
        _call(f.port["s01"], "POST", f"/admin/s4s/slots/{mine}/cancel", who)
        _due(f, "s02", mine)
        assert _local(f, "s02", mine) == ("scheduled", None)
        runs = _run(f, NOVA_A)
        assert [r.get("reason") for r in runs] == ["owner_canceled"], runs
        assert f.posts("s02") == [] and _local(f, "s02", mine) == ("canceled", "owner_canceled")
        hold.unlink()
        print("box2b: cancel on Control not yet synced to s02; the due post's Control claim is refused, 0 posts")

        other = next(s for s in raced if s != mine)
        original = f.placement.read_text()
        moved = json.loads(original)
        del moved["accounts"][f"onlyfans:{NOVA_B}"]
        f.placement.write_text(json.dumps(moved))
        try:
            _due(f, "s03", other)
            runs = _run(f, NOVA_B)
            assert [r.get("reason") for r in runs] == ["control_unreachable"], runs
            assert _local(f, "s03", other) == ("scheduled", None)
        finally:
            f.placement.write_text(original)
        f.stop("s01")
        _due(f, "s03", other)
        runs = _run(f, NOVA_B)
        assert [r.get("reason") for r in runs] == ["control_unreachable"], runs
        assert f.posts("s03") == [] and _local(f, "s03", other) == ("scheduled", None)
        st, _h, raw = _ask(f.port["s02"], "POST", "/admin/s4s/requests", who,
                           {"from_account_id": NOVA_A, "to_profile_id": pids[NOVA_B], "slot_at": "2030-01-01T06:00:00Z"})
        assert st == 403, (st, raw)
        assert _q(f.db["s02"], "SELECT COUNT(*) FROM s4s_requests") == [(2,)]
        f.start("s01")
        _due(f, "s03", other)
        runs = _run(f, NOVA_B)
        assert [r["status"] for r in runs] == ["ok"], runs
        assert len(f.posts("s03")) == 1
        _wait(lambda: _control(f, other) == "posted", 20)
        print("box2c: Control down: request refused, due post waits (0 posts); Control back: posts once")


@_harness.fleet_only
def case_cut_points_never_post_twice() -> None:
    want = {"after_control_claim": 1, "before_wire": 0, "after_wire": 1}
    with _shared_fleet() as f:
        for idx, (cut, posts) in enumerate(want.items()):
            if idx:
                _reset_s4s(f)
            (f.root / "s02" / "cut.name").write_text(cut)
            who = _signed_in(f)
            pids = _opt_in(f, who, NOVA_A, NOVA_B)
            slots = _accepted(f, who, pids, NOVA_A, NOVA_B)
            _materialized(f, slots)
            mine = next(s for s in slots if _poster(f, s) == NOVA_A)
            _due(f, "s02", mine)
            with contextlib.suppress(Exception):
                _ask(f.port["s02"], "GET", f"/_drive/run/{NOVA_A}")
            _wait(lambda: f.procs["s02"][0].poll() is not None, 20)
            f.procs.pop("s02")[1].close()
            f.start("s02")
            _due(f, "s02", mine)
            _run(f, NOVA_A)
            _run(f, NOVA_A)
            got = f.posts("s02")
            assert len(got) == posts, (cut, got)
            end = {"after_control_claim": "posted", "before_wire": "failed", "after_wire": "posting"}[cut]
            _wait(lambda: _control(f, mine) == end, 20)
            assert _local(f, "s02", mine)[0] == end
            if cut == "after_wire":
                _wait(lambda: _local(f, "s01", mine) == ("posting", "uncertain"), 20)
                claim = _call(f.port["s01"], "POST", "/fleet/s4s/claim",
                              {"Authorization": f"Bearer {KEYS['s02']}"},
                              {"account_id": NOVA_A, "slot_id": mine, "platform": "onlyfans"})
                assert claim == {"claimed": False, "reason": "uncertain"}, claim
            print(f"cut {cut}: s02 killed, restarted, rerun -> {len(got)} FakeOF post(s), Control order {end}")


def _media_on_cell(f: S4SFleet, aid: str, vault: int) -> int:
    with contextlib.closing(sqlite3.connect(f.db[CELL[aid]], timeout=30)) as c, c:
        post = c.execute("SELECT id FROM s4s_posts WHERE account_id = ?", (aid,)).fetchone()[0]
        mid = c.execute("INSERT INTO s4s_media (account_id, post_id, vault_media_id, media_type, file_name,"
                        " size_bytes, created_at) VALUES (?, ?, ?, 'photo', '', 0, '2026-12-01') RETURNING id",
                        (aid, post, vault)).fetchone()[0]
    _wait(lambda: _q(f.db["s01"], "SELECT COUNT(*) FROM s4s_media WHERE account_id = ? AND vault_media_id = ?"
                                  " AND post_id IS NOT NULL", (aid, vault)) == [(1,)], 20)
    return mid


@_harness.fleet_only
def case_same_cell_pair_posts_once_and_keeps_media() -> None:
    with _shared_fleet() as f:
        who = _signed_in(f)
        pids = _opt_in(f, who, NOVA_A, NOVA_C)
        local = _media_on_cell(f, NOVA_C, 55)
        hold = f.root / "s02" / "sync.hold"
        hold.write_text("1")
        slots = _accepted(f, who, pids, NOVA_C, NOVA_A)
        with contextlib.closing(sqlite3.connect(f.db["s02"], timeout=30)) as c, c:
            c.execute("DELETE FROM s4s_media WHERE id = ?", (local,))
        hold.unlink()
        _materialized(f, slots)
        assert len(_q(f.db["s02"], ORDERS)) == 2 and _q(f.db["s03"], ORDERS) == []
        (from_media,), = _q(f.db["s02"], "SELECT from_media_json FROM s4s_requests")
        (restored,) = [m["id"] for m in json.loads(from_media)]
        assert _q(f.db["s02"], "SELECT vault_media_id FROM s4s_media WHERE id = ?", (restored,)) == [(55,)]
        c_slot = next(s for s in slots if _poster(f, s) == NOVA_C)
        _due(f, "s02", c_slot)
        assert [r["status"] for r in _run(f, NOVA_C)] == ["ok"]
        assert [p["account"] for p in f.posts("s02")] == [NOVA_C]
        a_slot = next(s for s in slots if s != c_slot)
        pause = f.root / "s02" / "media-pause.hold"
        pause.touch()
        _due(f, "s02", a_slot)
        runs = _run(f, NOVA_A)
        assert [r.get("reason") for r in runs] == ["writes_paused"], runs
        assert _local(f, "s02", a_slot)[0] == "scheduled"
        pause.unlink()
        hold.touch()
        with contextlib.closing(sqlite3.connect(f.db["s02"], timeout=30)) as c, c:
            c.execute("UPDATE s4s_profiles SET opted_in = 0 WHERE account_id = ?", (NOVA_C,))
        _due(f, "s02", a_slot)
        runs = _run(f, NOVA_A)
        assert [r.get("reason") for r in runs] == ["partner_opted_out"], runs
        assert _local(f, "s02", a_slot) == ("canceled", "partner_opted_out")
        assert [p["account"] for p in f.posts("s02")] == [NOVA_C]
        print("box3: same-Cell pair on s02: 2 orders on s02, partner media maps to the Cell's own row, post once")


@_harness.fleet_only
def case_unexpected_media_copy_failure_propagates() -> None:
    with _shared_fleet() as f:
        who = _signed_in(f)
        pids = _opt_in(f, who, NOVA_A, NOVA_C)
        _media_on_cell(f, NOVA_C, 55)
        slots = _accepted(f, who, pids, NOVA_C, NOVA_A)
        _materialized(f, slots)
        slot = next(s for s in slots if _poster(f, s) == NOVA_A)
        (f.root / "s02" / "media-malformed.hold").touch()
        _due(f, "s02", slot)
        runs = _run(f, NOVA_A)
        assert [r["status"] for r in runs] == ["error"], runs
        assert _local(f, "s02", slot) == ("posting", None) and not f.posts("s02")


@_harness.fleet_only
def case_cross_cell_media_posts_through_control() -> None:
    with _shared_fleet() as f:
        who = _signed_in(f)
        pids = _opt_in(f, who, NOVA_A, NOVA_B)
        _media_on_cell(f, NOVA_B, 77)
        slots = _accepted(f, who, pids, NOVA_A, NOVA_B)
        _materialized(f, slots)
        mine = next(s for s in slots if _poster(f, s) == NOVA_A)
        _due(f, "s02", mine)
        runs = _run(f, NOVA_A)
        assert [r["status"] for r in runs] == ["ok"], runs
        posts = f.posts("s02")
        assert [(p["account"], p["media"]) for p in posts] == [(NOVA_A, [{"processId": "77.jpg:fixture"}])], posts
        doc = json.loads(f.placement.read_text())
        del doc["accounts"][f"onlyfans:{NOVA_B}"]
        tmp = f.placement.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc))
        tmp.replace(f.placement)
        at = (datetime.utcnow() + timedelta(days=2)).replace(microsecond=0).isoformat() + "Z"
        st, _h, raw = _ask(f.port["s01"], "POST", "/admin/s4s/requests", who,
                           {"from_account_id": NOVA_A, "to_profile_id": pids[NOVA_B], "slot_at": at})
        assert (st, json.loads(raw)["detail"]) == (409, UNPLACED), (st, raw)
        print("media: cross-Cell partner media streamed s03 -> Control -> s02, uploaded and posted once;"
              " unplaced partner refused 409")


@_harness.fleet_only
def case_env_unset_has_no_s4s_channel() -> None:
    with _fleet("s01", cells=False) as f:
        assert _ask(f.port["s01"], "POST", "/fleet/s4s/sync", body={})[0] == 404
        assert _ask(f.port["s01"], "POST", "/fleet/s4s/claim", body={})[0] == 404
        assert "S4S sync" not in _log(f, "s01")
        print("env unset: no /fleet/s4s routes, no S4S sync loop")



def case_sync_backs_off_when_idle() -> None:
    for got, want in (({"added": 1}, TICK_S), ({"canceled": 2}, TICK_S), ({"error": 1, "kept": 3}, TICK_S),
                      ({}, IDLE_TICK_S), ({"kept": 4}, IDLE_TICK_S), ({"skipped": 1}, IDLE_TICK_S),
                      ({"added": 0}, IDLE_TICK_S)):
        assert next_sleep(got) == want, (got, want)
    assert (TICK_S, IDLE_TICK_S) == (3.0, 30.0)


if __name__ == "__main__":
    _harness.run()
