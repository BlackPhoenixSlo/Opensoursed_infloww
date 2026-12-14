#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

from sqlalchemy import delete, func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import diag_api  # noqa: E402
import server  # noqa: E402,F401 — mounts the routes
from db.engine import get_session  # noqa: E402
from db.models import Action, PerfEventRow  # noqa: E402

IDS = fx.seed_two_agencies()
A = IDS["creator_a"]
B = IDS["creator_b"]
CHATTER_A = fx.login_chatter("chatter_a")
MASTER = fx.login_owner("agency_master")
TAB = "0f8e2a4c-1b3d-4e5f-8a9b-0c1d2e3f4a5b"
BANNED = ("query", "referrer", "fanId", "firstTileId", "before_id", "message")


def _reset() -> None:
    async def go():
        async with get_session() as s:
            await s.execute(delete(PerfEventRow))
            await s.execute(delete(Action))
    asyncio.run(go())


def _metas() -> list[dict]:
    async def go():
        async with get_session() as s:
            return list((await s.execute(select(PerfEventRow.meta_json).order_by(PerfEventRow.id))).scalars())
    return [json.loads(m) if m is not None else None for m in asyncio.run(go())]


def _ev(op: str, phase: str, meta: dict) -> dict:
    return {"opId": f"chat.list:{op[1:]}:a1b2", "kind": "chat.list", "phase": phase, "ts": 1, "meta": meta}


def _post(*events: dict, **body):
    return CHATTER_A.post("/admin/perflog/ingest", json={"tabId": TAB, "events": list(events), **body})


def _rows() -> list[tuple]:
    async def go():
        async with get_session() as s:
            return [tuple(r) for r in (await s.execute(select(
                PerfEventRow.tab_id, PerfEventRow.parent_tab_id, PerfEventRow.op_id, PerfEventRow.kind,
                PerfEventRow.phase).order_by(PerfEventRow.id))).all()]
    return asyncio.run(go())


def case_poisoned_meta_is_stored_without_banned_keys():
    _reset()
    r = _post(
        _ev("o1", "requested", {"accountId": A, "query": "my secret search", "fanId": 4242, "before_id": 99,
                                "limit": 30, "phase": "page"}),
        _ev("o2", "painted", {"firstTileId": 777}),
        _ev("o3", "error", {"message": "boom for fan 4242 'hi babe'", "aborted": False}),
        {"opId": TAB, "kind": "tab", "phase": "open", "ts": 1,
         "meta": {"route": "/messages-pro/800000260/80000112?q=hi+babe", "referrer": "https://x.test/?q=1",
                  "isRootTab": True}},
    )
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 4, "dup": 0}, r.text
    metas = _metas()
    blob = json.dumps(metas)
    for key in BANNED:
        assert all(key not in m for m in metas), (key, metas)
    for leak in ("secret search", "4242", "777", "hi babe", "80000112", "x.test"):
        assert leak not in blob, (leak, blob)
    assert metas[0] == {"limit": 30, "phase": "page"}, metas[0]
    assert metas[2] == {"errName": "other"}, metas[2]
    assert metas[3] == {"route": "/messages-pro/{id}/{id}", "isRootTab": True}, metas[3]


def case_err_name_maps_known_messages():
    table = [
        ("Unknown account_id 'acct-x'", "unknown_account"),
        ("404 unknown_account", "unknown_account"),
        ("Failed to fetch", "network"),
        ("Load failed", "network"),
        ("signal timed out", "timeout"),
        ("The operation was aborted.", "aborted"),
        ("upstream 429: slow down", "rate_limited"),
        ("HTTP 502", "server"),
        ("upstream 503: <html>", "server"),
        ("you said hi babe", "other"),
        ("", "other"),
        (None, "other"),
        (42, "other"),
    ]
    bad = [(m, diag_api.perflog_err_name(m), want) for m, want in table if diag_api.perflog_err_name(m) != want]
    assert not bad, bad


def case_unknown_account_error_keeps_err_name_through_the_route():
    _reset()
    r = _post(_ev("o1", "error", {"message": "Unknown account_id 'acct-x'"}),
              _ev("o2", "error", {"message": "free text the chatter typed"}),
              _ev("o3", "error", {"errName": "made up value"}), _ev("o4", "error", {"errName": ["x"]}),
              _ev("o5", "error", {"message": "Unknown account_id 'acct-x'", "errName": "other"}),
              _ev("o6", "error", {"message": "free text", "errName": "timeout"}))
    assert r.status_code == 200, r.text
    assert [m.get("errName") for m in _metas()] == [
        "unknown_account", "other", "other", "other", "unknown_account", "timeout"], _metas()


def case_nested_containers_and_id_or_secret_aliases_are_dropped():
    _reset()
    meta = {"accountId": A, "listId": "l1", "hasList": True, "count": 3, "password": "hunter2", "Password": "x", "fan_id": 5,
            "userId": 6, "chatId": "c9", "media_ids": [1, 2], "tabId": "zz", "q": "secret q", "search": "s",
            "nested": {"query": "secret nested", "fanId": 4242}, "arr": [{"message": "secret prose"}],
            "token": "tok", "text": "typed text"}
    assert _post(_ev("o1", "requested", meta)).status_code == 200
    assert _metas() == [{"hasList": True, "count": 3}], _metas()


def case_route_is_stored_as_a_template():
    table = [
        ("/messages-pro/1000001/u/sweetbabe?fanTab=Sweet", "/messages-pro/{id}/{id}/{id}"),
        ("/messages-pro/acct-x/sweetbabe", "/messages-pro/{id}/{id}"),
        ("/growth/scripts", "/growth/{id}"),
        ("/sample-user/chat", "/{id}/{id}"),
        ("/messages/1", "/{id}/{id}"),
        ("/", "/"),
        ("/Sweet Babe/x", "/{id}/{id}"),
        ("sweetbabe", None),
        (None, None),
    ]
    bad = [(r, diag_api.perflog_clean_meta("tab", {"route": r}).get("route"), want) for r, want in table
           if diag_api.perflog_clean_meta("tab", {"route": r}).get("route") != want]
    assert not bad, bad


def case_envelope_ids_and_event_names_are_validated():
    _reset()
    legacy_tab = "t-1733700000000-abc123"
    r = _post(
        _ev("o1", "requested", {}),
        {"opId": "free text secret", "kind": "chat.list", "phase": "error", "ts": 1},
        {"opId": "chat.list:2:zz", "kind": "Hi Babe", "phase": "error", "ts": 1},
        {"opId": "chat.list:3:zz", "kind": "chat.list", "phase": "x y", "ts": 1},
        {"opId": "chat.list:4:zz", "kind": "chat.list", "phase": "error", "ts": 1, "tabId": "alice-tab"},
        {"opId": legacy_tab, "kind": "tab", "phase": "open", "ts": 1, "tabId": legacy_tab},
        parentTabId="bob the fan",
    )
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 2, "dup": 0}, r.text
    assert _rows() == [(TAB, None, "chat.list:1:a1b2", "chat.list", "requested"),
                       (legacy_tab, None, legacy_tab, "tab", "open")], _rows()
    _reset()
    assert _post(_ev("o1", "requested", {}), parentTabId=legacy_tab).status_code == 200
    assert _rows() == [(TAB, legacy_tab, "chat.list:1:a1b2", "chat.list", "requested")], _rows()


def case_oversized_meta_keeps_err_name_and_stays_valid_json():
    _reset()
    assert diag_api.perflog_clean_meta("chat.list", {"count": float("nan"), "offset": float("-inf"), "limit": 30}) \
        == {"limit": 30}
    meta = {"message": "Unknown account_id 'acct-x'", "listId": "x" * 5000, "count": 10 ** 40, "offset": 7}
    assert _post(_ev("o1", "error", meta)).status_code == 200

    async def raw():
        async with get_session() as s:
            return (await s.execute(select(PerfEventRow.meta_json))).scalar_one()
    stored = asyncio.run(raw())
    assert len(stored.encode()) <= 4096, len(stored)
    got = json.loads(stored)
    assert got == {"errName": "unknown_account", "offset": 7}, got
    r = MASTER.get("/admin/perflog/recent")
    assert r.status_code == 200, r.text


def case_registry_drops_keys_not_declared_for_the_kind():
    _reset()
    assert _post(_ev("o1", "requested", {"limit": 30, "itemCount": 3, "docId": TAB, "seq": 4, "scope": "all"}),
                 _ev("o2", "requested", {"scope": "everyone", "filter": "unread"})).status_code == 200
    assert _metas() == [{"limit": 30, "docId": TAB, "seq": 4, "scope": "all"}, {"filter": "unread"}], _metas()


def case_field_types_reject_free_text():
    bad = {"count": "Sentinel_Q7 typed", "seq": "Sentinel_Q7", "offset": True, "limit": 1.5, "hasMore": "yes",
           "hasList": "Sentinel_Q7", "listId": "Sentinel_Q7", "docId": "Sentinel_Q7", "failed": 2 ** 60, "phase": 1}
    assert diag_api.perflog_clean_meta("chat.list", bad) == {}, diag_api.perflog_clean_meta("chat.list", bad)
    good = {"count": 3, "seq": 0, "hasMore": False, "hasList": True, "offset": None}
    assert diag_api.perflog_clean_meta("chat.list", good) == good
    assert diag_api.perflog_clean_meta("chat.send", {"totalMs": 12.5, "status": "500"}) == {"totalMs": 12.5}


def case_account_meta_kept_only_for_a_visible_creator():
    _reset()
    msgs = {"opId": "chat.messages:1:ab", "kind": "chat.messages", "phase": "requested", "ts": 1}
    assert _post({**msgs, "meta": {"accountId": A, "count": 1}}, {**msgs, "meta": {"accountId": B, "count": 2}},
                 {**msgs, "meta": {"accountId": "Sentinel_Q7", "count": 3}}).status_code == 200
    assert _metas() == [{"accountId": A, "count": 1}, {"count": 2}, {"count": 3}], _metas()
    assert diag_api.perflog_clean_meta("chat.messages", {"accountId": A}) == {}


def case_unregistered_kind_keeps_the_row_without_meta():
    _reset()
    r = _post({"opId": "old.kind:1:ab", "kind": "old.kind", "phase": "painted", "ts": 1,
               "meta": {"count": 3, "seq": 1, "note": "Sentinel_Q7", "message": "Sentinel_Q7"}})
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 1, "dup": 0}, r.text
    assert _rows() == [(TAB, None, "old.kind:1:ab", "old.kind", "painted")], _rows()
    assert _metas() == [{}], _metas()
    _reset()
    old = {"opId": "old.kind:1:ab", "kind": "old.kind", "phase": "painted", "ts": 1}
    assert _post(old, {**old, "meta": None}, _ev("o1", "requested", {})).status_code == 200
    assert _metas() == [None, None, {}], _metas()


def case_unregistered_phase_drops_the_event():
    _reset()
    r = _post(_ev("o1", "Sentinel_Q7", {"count": 1}), _ev("o2", "later_x", {}), _ev("o3", "waiting", {}))
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 1, "dup": 0}, r.text
    assert _rows() == [(TAB, None, "chat.list:3:a1b2", "chat.list", "waiting")], _rows()


def case_legacy_start_and_done_phases_keep_their_rows():
    _reset()
    r = _post({"opId": "old.kind:1:ab", "kind": "old.kind", "phase": "start", "ts": 1, "meta": {"count": 1}},
              {"opId": f"chat.open:1:{TAB[:4]}", "kind": "chat.open", "phase": "done", "ts": 1, "tabId": TAB,
               "meta": {"opens": 3}})
    assert r.status_code == 200 and r.json() == {"ok": True, "inserted": 2, "dup": 0}, r.text
    assert [row[3:] for row in _rows()] == [("old.kind", "start"), ("chat.open", "done")], _rows()
    assert _metas() == [{}, {}], _metas()


def case_slow_interaction_name_only_from_the_registry():
    clean = diag_api.perflog_clean_meta
    assert clean("interaction.slow", {"name": "Sentinel_Q7", "count": 2}) == {"count": 2}
    assert clean("interaction.slow", {"name": "button", "count": 1}) == {"name": "button", "count": 1}
    assert clean("interaction.slow", {"name": "send-next", "count": 1}) == {"name": "send-next", "count": 1}


def case_recent_survives_a_truncated_row_stored_before_the_fix():
    _reset()

    async def put():
        async with get_session() as s:
            s.add(PerfEventRow(tab_id=TAB, op_id="x", kind="chat.list", phase="error", client_ts_ms=1,
                               meta_json='{"message": "Unknown acc'))
            await s.commit()
    asyncio.run(put())
    r = MASTER.get("/admin/perflog/recent")
    assert r.status_code == 200 and r.json()["list"][0]["meta"] is None, r.text


def case_perflog_post_writes_no_actions_row():
    _reset()
    assert _post(_ev("o1", "requested", {"accountId": A})).status_code == 200

    async def go():
        async with get_session() as s:
            return (await s.execute(select(func.count()).select_from(Action).where(
                Action.action.like("POST /admin/perflog%")))).scalar_one()
    assert asyncio.run(go()) == 0


def case_db_write_failure_answers_503():
    _reset()
    saved_exec, saved, wrote, hit = AsyncSession.execute, AsyncSession.commit, set(), []

    async def tracking(self, stmt, *a, **kw):
        if getattr(getattr(stmt, "table", None), "name", None) == "perf_events":
            wrote.add(id(self))
        return await saved_exec(self, stmt, *a, **kw)

    async def failing(self):
        if id(self) in wrote:
            hit.append(1)
            raise RuntimeError("db down")
        return await saved(self)
    AsyncSession.execute, AsyncSession.commit = tracking, failing
    try:
        r = _post(_ev("o1", "requested", {"accountId": A}))
    finally:
        AsyncSession.execute, AsyncSession.commit = saved_exec, saved
    assert hit and r.status_code == 503 and r.json() == {"ok": False}, (hit, r.status_code, r.text)
    assert _rows() == [], _rows()


P_CHATTER = f"c:{IDS['chatter_a']}"
FRAME_SCRIPTS = {f"s{i}{k}": v for i in (1, 2, 3) for k, v in (
    ("File", f"chunk-{i}.js"), ("Fn", "flushSync"), ("Inv", "event-listener"), ("Ms", 12.5 * i))}
CONTRACT = {
    "tab.machine": {"browserMajor": 131, "shell": "desktop", "shellVer": 10203, "hwAccel": False, "cores": 8,
                    "memGb": 8.0, "benchMs": 41.5, "gpu": "software", "os": "windows", "arch": "x86", "bits": 64,
                    "screenW": 1920, "screenH": 1080, "dpr": 1.25, "idbRttMs": 3.5, "heapUsedMb": 120.5,
                    "heapLimitMb": 4096, "charging": True, "storageQuotaLeftMb": 19968},
    "net.probe": {"type": "wifi", "effectiveType": "4g", "downlinkMbps": 10.0, "rttMs": 50, "relayRttMs": 88.5,
                  "downKbps": 9200, "probeBytes": 65536, "saveData": True, "connectMs": 51.5, "tlsMs": 26, "dnsMs": 12.5,
                  "proto": "h3"},
    "net.sse": {"reconnects": 3, "windowS": 3600},
    "frame": {"blockingMs": 120, "durationMs": 170, "layoutMs": 33.5, **FRAME_SCRIPTS},
    "capture.stats": {"timerLateMs": 2400.5, "docsOpen": 3, "cpuPressure": "critical", "cpuPressureNow": "fair"},
    "cache.persist": {"bytes": 524288, "queries": 42, "writeMs": 18.5},
    "chat.list": {"status": 502, "serverMs": 1310},
    "chat.send": {"holdMs": 1.5, "queueMs": 2, "preIdbMs": 3.5, "netMs": 210, "postIdbMs": 4, "reconcileMs": 6.5,
                  "path": "replay", "inputDelayMs": 9.5, "heapUsedMb": 80, "heapLimitMb": 2048, "serverMs": 671},
    "chat.open": {"inputDelayMs": 14},
    "purchase.toast": {"accountId": A, "announceMs": 900, "ageMs": 61000, "tier": "slow", "source": "poll",
                       "idlePaused": False, "focused": True, "skewKnown": True, "outcome": "rail", "why": "inbox"},
    "input": {"name": "emoji", "durationMs": 230},
    "fu.generate": {"accountId": A, "surface": "fm_strip", "outcome": "error", "status": 504, "ms": 3100.5,
                    "options": 0},
    "fu.use": {"accountId": A, "surface": "suggest", "action": "regenerated"},
    "tab.alerts": {"enabled": True, "toastBuy": True, "toastTip": False, "saleSound": True, "osPing": False,
                   "perm": "granted", "push": False, "rail": True, "msgNotif": True},
}


def _v2(seq: int, kind: str, meta: dict) -> dict:
    return {"v": 2, "kind": kind, "opId": f"{kind}:{seq}:a1", "phase": "done", "ts": 1_765_000_000_000 + seq,
            "seq": seq, "meta": meta}


def _post_v2(*events: dict):
    diag_api._perflog_buckets.reset()
    return CHATTER_A.post("/admin/perflog/ingest", json={
        "tabId": TAB, "docId": str(uuid.uuid4()), "parentTabId": None, "principal": P_CHATTER,
        "sentAt": int(time.time() * 1000), "events": list(events)})


def case_chatter_facts_split_and_new_kinds_store_every_field():
    _reset()
    events = [_v2(i, k, m) for i, (k, m) in enumerate(CONTRACT.items())]
    r = _post_v2(*events, _v2(99, "chat.send", {"opId": "chat.send:1:ab", "netMs": 5}))
    assert r.status_code == 200 and r.json()["accepted"] == len(events) + 1, r.text
    metas = _metas()
    assert metas[:-1] == list(CONTRACT.values()), metas
    assert metas[-1] == {"netMs": 5}, metas[-1]


CLIENT_FACTS = Path(__file__).resolve().parents[2] / "app" / "lib" / "__fixtures__" / "perflog-chatter-facts.json"


def case_client_packed_chatter_facts_land_in_perf_events():
    _reset()
    events = json.loads(CLIENT_FACTS.read_text())
    r = _post_v2(*events)
    assert r.status_code == 200 and (r.json()["accepted"], r.json()["rejected"]) == (4, 0), r.text
    assert [row[3] for row in _rows()] == ["tab.machine", "net.probe", "frame", "capture.stats"], _rows()
    assert _metas() == [e["meta"] for e in events], _metas()


def case_free_gpu_text_unknown_shell_or_bad_script_rejects_the_row():
    _reset()
    machine, frame = CONTRACT["tab.machine"], CONTRACT["frame"]
    r = _post_v2(_v2(0, "tab.machine", {**machine, "gpu": "ANGLE (NVIDIA GeForce RTX 3060)"}),
                 _v2(1, "tab.machine", {**machine, "shell": "electron"}),
                 _v2(2, "frame", {**frame, "s1File": "static/chunks/app.js"}),
                 _v2(3, "frame", {**frame, "s2File": "app.js?v=1"}),
                 _v2(4, "frame", {**frame, "s3Fn": "x" * 65}),
                 _v2(5, "net.sse", {"reconnects": 1, "windowS": 60}))
    assert r.status_code == 200 and (r.json()["accepted"], r.json()["rejected"]) == (1, 5), r.text
    assert _metas() == [{"reconnects": 1, "windowS": 60}], _metas()


FRAME_REJECTS = ["67890", "1234567890", "fans.example.com", "a/b.js", "app.js?v=1", "x#y", "",
                 "user.name@example.com", "@some_handle", "x" * 62 + ".js", 5]


def case_frame_script_specs_keep_only_js_basenames_and_function_names():
    fits = diag_api._perflog_fits
    assert [v for v in FRAME_REJECTS if fits("jsfile", v, frozenset())] == []
    assert [v for v in FRAME_REJECTS if fits("fnname", v, frozenset())] == []
    assert [v for v in ("chunk-1.js", "ext-helper.js", "a.mjs", "b.cjs", "x" * 61 + ".js")
            if not fits("jsfile", v, frozenset())] == []
    assert [v for v in ("flushSync", "$onClick", "_a1", "x" * 64) if not fits("fnname", v, frozenset())] == []
    assert not fits("fnname", "x" * 65, frozenset()) and not fits("fnname", "flush.sync", frozenset())


def case_num_is_bounded_below_two_to_53():
    fits = diag_api._perflog_fits
    assert [v for v in (0, -1.5, 2**53 - 1, -(2**53 - 1), 1e15) if not fits("num", v, frozenset())] == []
    assert [v for v in (2**53, -(2**53), 1e16, float("inf"), float("nan"), True, "1")
            if fits("num", v, frozenset())] == []


def case_client_gone_mid_body_is_499_not_server_error():
    from starlette.requests import Request

    async def receive():
        return {"type": "http.disconnect"}
    req = Request({"type": "http", "method": "POST", "path": "/admin/perflog/ingest", "headers": [],
                   "query_string": b"", "state": {}}, receive)
    resp = asyncio.run(diag_api.admin_perflog_ingest(req))
    assert resp.status_code == 499 and req.state.client_gone is True


if __name__ == "__main__":
    _harness.run()
