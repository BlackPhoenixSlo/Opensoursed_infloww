import json
from pathlib import Path

import pytest

from slop.lib.journey_checks import (_valid, allowed_keys, budget, discriminates, dm_match, flips, held_reads,
                                     median_diff, outage_row, required_missing, row_match, stream_drop, superseded,
                                     warm_open)

CHATTER, CREATOR, CLICK, OP = "7", "301", 1_000_000, "chat.open:1:ab"


def _rows(fg=520, *, chatter=CHATTER, account=CREATOR, phase="done", ts=CLICK + 5, op=OP, empty=False):
    meta = {"accountId": account, "fgMs": fg, **({"empty": empty} if phase == "done" else {"errName": "aborted"})}
    return [
        {"op_id": op, "kind": "chat.open", "phase": "start", "chatter_id": chatter, "account_id": account,
         "client_ts_ms": ts, "meta": {"accountId": account}},
        {"op_id": op, "kind": "chat.open", "phase": phase, "chatter_id": chatter, "account_id": account,
         "client_ts_ms": ts + fg, "meta": meta},
    ]


def _match(rows, seen=500, ops=(OP,)):
    return row_match(rows, click_ops=list(ops), chatter_id=CHATTER, account_id=CREATOR, seen_ms=seen, click_ms=CLICK)


def test_row_matches_what_playwright_saw():
    ok, detail = _match(_rows(520))
    assert ok, detail
    assert detail["fg_ms"] == 520


@pytest.mark.parametrize("rows, why", [
    ([], "missing"),
    (_rows(520, op="chat.open:0:zz"), "missing"),
    (_rows(520, ts=CLICK - 1), "before click"),
    (_rows(900), "late"),
    (_rows(200), "late"),
    (_rows(520, chatter="8"), "foreign chatter"),
    (_rows(520, chatter=None), "foreign chatter"),
    (_rows(520, account="302"), "creator"),
    (_rows(520, phase="error"), "terminal"),
    (_rows(520, empty=True), "terminal"),
    (_rows(520)[:1], "terminal"),
])
def test_row_check_fails(rows, why):
    ok, detail = _match(rows)
    assert not ok
    assert detail["why"] == why, detail


def test_an_earlier_op_beside_the_click_op_is_ignored():
    ok, detail = _match(_rows(520, ts=CLICK - 900, op="chat.open:0:zz") + _rows(520))
    assert ok, detail


@pytest.mark.parametrize("click, ok", [(CLICK + 0.6, True), (CLICK + 1.2, False)])
def test_stored_ts_is_truncated_to_whole_ms(click, ok):
    rows = _rows(520, ts=CLICK)
    assert row_match(rows, click_ops=[OP], chatter_id=CHATTER, account_id=CREATOR, seen_ms=500, click_ms=click)[0] is ok


@pytest.mark.parametrize("ops", [(), (OP, "chat.open:2:cd")])
def test_the_click_must_name_exactly_one_op(ops):
    ok, detail = _match(_rows(520) + _rows(510, op="chat.open:2:cd"), ops=ops)
    assert not ok and detail["why"] == "click ops", detail


@pytest.mark.parametrize("seen, click", [(None, CLICK), (500, None)])
def test_no_open_seen_fails(seen, click):
    ok, detail = row_match(_rows(520), click_ops=[OP], chatter_id=CHATTER, account_id=CREATOR, seen_ms=seen,
                           click_ms=click)
    assert not ok and detail["why"] == "no open seen", detail


@pytest.mark.parametrize("seen, fg, ok", [
    (500, 649, True), (500, 651, False), (2_000, 2_399, True), (2_000, 2_401, False), (2_000, 1_601, True),
])
def test_row_tolerance_is_max_20pct_or_150ms(seen, fg, ok):
    assert _match(_rows(fg), seen=seen)[0] is ok


@pytest.mark.parametrize("seen, hold, ok", [
    ({"loading_ms": 40, "usable_ms": 2_900}, 2_000, True),
    ({"loading_ms": None, "usable_ms": 250}, 0, True),
    ({"loading_ms": 350, "usable_ms": 900}, 0, False),
    ({"loading_ms": 40, "usable_ms": 1_300}, 0, False),
    ({"loading_ms": 40, "usable_ms": None}, 2_000, False),
    ({"loading_ms": None, "usable_ms": None}, 0, False),
])
def test_budget(seen, hold, ok):
    assert budget(seen, hold)[0] is ok


CLEAN = [{"loading_ms": 30, "usable_ms": u} for u in (420, 480, 510)]
HELD = {"loading_ms": 35, "usable_ms": 2_480}


def test_planted_hold_flips_the_budget_check():
    assert budget(HELD, 2_000)[0] is True
    assert budget(HELD, 0)[0] is False
    ok, detail = discriminates(CLEAN, HELD, 1)
    assert ok, detail


@pytest.mark.parametrize("held_reads", [0, None])
def test_red_control_fails_when_the_hold_was_never_consumed(held_reads):
    ok, detail = discriminates(CLEAN, HELD, held_reads)
    assert not ok and detail["held_reads"] == held_reads


@pytest.mark.parametrize("baselines, held", [
    (CLEAN, {"loading_ms": 30, "usable_ms": 600}),
    (CLEAN[:2], HELD),
    (CLEAN[:2] + [{"loading_ms": 30, "usable_ms": 1_500}], HELD),
    (CLEAN[:2] + [{"loading_ms": None, "usable_ms": None}], HELD),
])
def test_discrimination_fails_without_three_green_baselines_and_a_red_hold(baselines, held):
    assert discriminates(baselines, held, 1)[0] is False


def test_required_skip_fails():
    checks = [{"name": "a", "ok": True}, {"name": "b", "ok": None}, {"name": "c", "ok": False}]
    assert required_missing(checks, ["a", "b", "c", "d"]) == ["b", "d"]
    assert required_missing(checks, ["a", "c"]) == []


def test_median_diff():
    assert median_diff([510, 500, 530], [495, 505, 490]) == 15
    assert median_diff([100, 100, 100], [200, 200, 200]) == -100
    assert median_diff([], [500]) is None


@pytest.mark.parametrize("on, off", [([510, None, 530], [495, 505, 490]), ([510, 530], [495, 505, 490]),
                                     ([510, 500, 530], [495, 505])], ids=["none", "short-on", "short-off"])
def test_median_diff_needs_every_sample(on, off):
    assert median_diff(on, off, 3) is None


THREAD = "GET /api2/v2/chats/{id}/messages"


def _call(fan, took, route=THREAD):
    return {"route": route, "path": f"/api2/v2/chats/{fan}/messages", "t0": 100.0, "t": 100.0 + took}


@pytest.mark.parametrize("calls, usable_id, want", [
    ([_call(200000003, 2.05)], 8_000_003, 1),
    ([_call(200000003, 0.05)], 8_000_003, 0),
    ([_call(200000004, 2.05)], 8_000_003, 0),
    ([_call(200000003, 2.05, route="GET /api2/v2/chats")], 8_000_003, 0),
    ([_call(200000003, 2.05)], None, 0),
    ([_call(200000003, 2.05), _call(200000003, 2.2)], 8_000_003, 2),
])
def test_held_reads_count_only_the_clicked_threads_held_reads(calls, usable_id, want):
    assert held_reads(calls, route=THREAD, usable_id=usable_id, hold_ms=2_000) == want


WAIT_OP, DOC = "chat.open:3:ef", "doc-a"


def _stored(phase="error", fg=4_100, *, chatter=CHATTER, account=CREATOR, op=WAIT_OP, seq=0, kind="chat.open", doc=DOC,
            ts=CLICK):
    start = {"op_id": op, "kind": kind, "phase": "start", "chatter_id": chatter, "account_id": account,
             "fg_ms": None, "meta": {"accountId": account}, "doc_id": doc, "seq": seq, "client_ts_ms": ts}
    if phase is None:
        return [start]
    return [start, {"op_id": op, "kind": kind, "phase": phase, "chatter_id": chatter, "account_id": account,
                    "fg_ms": fg, "meta": {"accountId": account}, "doc_id": doc, "seq": seq + 1,
                    "client_ts_ms": ts + max(fg or 0, 0)}]


def _end(rows, **kw):
    rows[1].update(kw)
    return rows


def _outage(rows, doc=DOC):
    return outage_row(rows, op_id=WAIT_OP, chatter_id=CHATTER, account_id=CREATOR, doc_id=doc)


@pytest.mark.parametrize("rows, end", [
    (_stored("done", 900), "done"),
    (_stored("error", 4_100), "error"),
    (_stored("error") + _stored("done", op="chat.open:9:zz"), "error"),
    (_stored("error") + _stored("done", kind="chat.warm"), "error"),
    (_stored("waiting", 60_000) + [{**_stored("done", 61_000)[1], "seq": 2}], "done"),
    (_stored("waiting", 60_000) + [{**_stored("error", 61_000)[1], "seq": 2}], "error"),
])
def test_outage_row_passes_on_one_stored_wait(rows, end):
    ok, detail = _outage(rows)
    assert ok, detail
    assert detail["end"] == end


def test_outage_row_reads_legacy_fg_from_meta():
    rows = _stored("error", None)
    rows[1]["meta"] = {"accountId": CREATOR, "fgMs": 3_000}
    ok, detail = _outage(rows)
    assert ok and detail["fg_ms"] == 3_000, detail


def test_outage_row_doc_is_optional():
    ok, detail = _outage(_stored(doc="doc-b"), doc=None)
    assert ok, detail


def test_outage_row_without_doc_still_needs_one_document():
    ok, detail = _outage(_stored()[:1] + _stored(doc="doc-b")[1:], doc=None)
    assert not ok and detail["why"] == "split wait", detail


@pytest.mark.parametrize("rows, why", [
    ([], "missing"),
    (_stored(op="chat.open:9:zz"), "missing"),
    (_stored(kind="chat.warm"), "missing"),
    (_stored() + _stored(seq=2), "stored twice"),
    (_stored() + _stored(None, seq=2), "stored twice"),
    (_stored() + [_stored("done", 5_000)[1]], "stored twice"),
    (_stored(None) + [_stored("waiting", 60_000)[1], _stored("waiting", 61_000)[1]], "stored twice"),
    (_stored("waiting", 60_000), "no end"),
    (_stored(None), "no end"),
    (_stored("error", None), "no fgMs"),
    (_stored("error", -1), "no wait"),
    (_stored("error", 0), "no wait"),
    (_end(_stored(), doc_id="doc-b"), "other document"),
    (_stored(doc="doc-b")[:1] + _stored()[1:], "split wait"),
    (_stored(doc=None), "other document"),
    (_end(_stored(seq=5), seq=4), "order"),
    (_end(_stored(seq=5), seq=5), "order"),
    (_end(_stored(), seq=None), "order"),
    (_end(_stored(), client_ts_ms=CLICK - 1), "order"),
    (_end(_stored(), client_ts_ms=None), "order"),
    (_stored(chatter="8"), "foreign chatter"),
    (_stored(chatter=None), "foreign chatter"),
    (_stored(account="302"), "creator"),
    (_stored(account=None), "creator"),
    (_stored()[1:], "no start"),
    (_stored(doc="doc-b"), "other document"),
])
def test_outage_row_fails(rows, why):
    ok, detail = _outage(rows)
    assert not ok
    assert detail["why"] == why, detail


def test_outage_row_detail_carries_no_ids():
    ok, detail = _outage(_stored(chatter="8"))
    assert not ok and detail == {"why": "foreign chatter", "rows": 2}


ALLOW = allowed_keys(json.loads((Path(__file__).resolve().parents[2] / "service/perf_kinds.json").read_text()))


def test_allowed_keys_add_the_global_keys():
    assert {"accountId", "trigger", "docId", "seq"} <= ALLOW["chat.warm"].keys()
    assert "paintMs" in ALLOW["dm.row"] and "paintMs" not in ALLOW["model.switch"]


@pytest.mark.parametrize("key, value", [
    ("excessMs", "fan said hi"), ("excessMs", True), ("excessMs", float("nan")), ("paintMs", "120"),
    ("outcome", "typed text"), ("accountId", "fan 12"), ("docId", "not-a-uuid"), ("seq", 1.5),
])
def test_allowlist_rejects_values_off_the_registry_type_and_never_echoes_them(key, value):
    ok, detail = _dcheck(_dm(extra={key: value}))
    assert not ok and detail["why"] == "allowlist", detail
    assert repr(value) not in repr(detail) or value is True


def test_allowlist_accepts_registry_typed_globals():
    assert _dcheck(_dm(extra={"docId": "0f8c2a1e-7b3d-4c5a-9e6f-112233445566", "seq": 3}))[0]


@pytest.mark.parametrize("spec, keep, reject", [
    ("jsfile", "chunk-1.js", "fans.example.com"),
    ("fnname", "flushSync", "@some_handle"),
])
def test_frame_script_specs(spec, keep, reject):
    assert ALLOW["frame"]["s1File" if spec == "jsfile" else "s1Fn"] == spec
    assert _valid(spec, keep) and not _valid(spec, reject)


def test_row_match_with_allow_rejects_a_key_outside_the_allowlist():
    rows = _rows(520)
    assert row_match(rows, click_ops=[OP], chatter_id=CHATTER, account_id=CREATOR, seen_ms=500, click_ms=CLICK,
                     allow=ALLOW)[0]
    rows[1]["meta"]["fanId"] = 9
    ok, detail = row_match(rows, click_ops=[OP], chatter_id=CHATTER, account_id=CREATOR, seen_ms=500, click_ms=CLICK,
                           allow=ALLOW)
    assert not ok and detail["why"] == "allowlist", detail


def test_row_match_reads_other_kinds():
    rows = [{**r, "kind": "model.switch", "op_id": "model.switch:1:ab",
             "meta": {k: v for k, v in r["meta"].items() if k != "empty"}} for r in _rows(700)]
    ok, detail = row_match(rows, click_ops=["model.switch:1:ab"], chatter_id=CHATTER, account_id=CREATOR,
                           seen_ms=690, click_ms=CLICK, kind="model.switch", allow=ALLOW)
    assert ok, detail
    assert not row_match(rows, click_ops=["model.switch:1:ab"], chatter_id=CHATTER, account_id=CREATOR, seen_ms=690,
                         click_ms=CLICK, allow=ALLOW)[0]


WARM_OP = "chat.warm:2:cd"


def _warm(trigger="hover", *, account=CREATOR, chatter=CHATTER, op=WARM_OP, extra=None):
    return [{"op_id": op, "kind": "chat.warm", "phase": "start", "chatter_id": chatter, "account_id": account,
             "client_ts_ms": CLICK - 800, "meta": {"accountId": account, "trigger": trigger, **(extra or {})}}]


def _warm_open(warm="hit", by="hover"):
    rows = _rows(300)
    for r in rows:
        r["meta"].update({"warm": warm, "warmedBy": by})
    return rows


def _wcheck(rows, warm_ops=(WARM_OP,)):
    return warm_open(rows, click_ops=[OP], warm_ops=list(warm_ops), chatter_id=CHATTER, account_id=CREATOR,
                     seen_ms=290, click_ms=CLICK, allow=ALLOW)


def test_warm_open_passes_on_a_hover_warmed_hit():
    ok, detail = _wcheck(_warm_open() + _warm())
    assert ok, detail
    assert detail["warm"] == "hit" and detail["warmedBy"] == "hover"


@pytest.mark.parametrize("rows, warm_ops, why", [
    (_warm_open("miss", "none") + _warm(), (WARM_OP,), "cold"),
    (_warm_open("partial", "hover") + _warm(), (WARM_OP,), "cold"),
    (_warm_open("hit", "prefetch") + _warm(), (WARM_OP,), "cold"),
    (_warm_open() + _warm("press"), (WARM_OP,), "no hover warm"),
    (_warm_open(), (), "no hover warm"),
    (_warm_open() + _warm(), ("chat.warm:9:zz",), "no hover warm"),
    (_warm_open() + _warm(chatter="8"), (WARM_OP,), "foreign chatter"),
    (_warm_open() + _warm(account="302"), (WARM_OP,), "creator"),
    (_warm_open() + _warm(extra={"fanId": 1}), (WARM_OP,), "allowlist"),
    (_rows(900), (WARM_OP,), "late"),
])
def test_warm_open_fails(rows, warm_ops, why):
    ok, detail = _wcheck(rows, warm_ops)
    assert not ok and detail["why"] == why, detail


DM_OP, FRAME = "dm.row:4:gh", 2_000_000.4


def _dm(paint=120, *, kind="dm.row", outcome="usable", ts=int(FRAME), chatter=CHATTER, account=CREATOR, op=DM_OP,
        extra=None, phase="done"):
    meta = {"accountId": account, "outcome": outcome, "excessMs": 4, **({"paintMs": paint} if paint is not None else {})}
    return [{"op_id": op, "kind": kind, "phase": phase, "chatter_id": chatter, "account_id": account,
             "client_ts_ms": ts, "meta": {**meta, **(extra or {})}}]


def _dcheck(rows, *, ops=(DM_OP,), kind="dm.row", frame=FRAME, seen=110):
    return dm_match(rows, ops=list(ops), kind=kind, chatter_id=CHATTER, account_id=CREATOR, frame_ms=frame,
                    seen_ms=seen, allow=ALLOW)


def test_dm_match_passes_when_paint_matches_the_outside_clock():
    ok, detail = _dcheck(_dm(120))
    assert ok, detail
    assert detail["paint_ms"] == 120


def test_dm_match_reads_the_bubble_span():
    assert _dcheck(_dm(120, kind="dm.bubble", op="dm.bubble:1:aa"), ops=("dm.bubble:1:aa",), kind="dm.bubble")[0]


@pytest.mark.parametrize("rows, kw, why", [
    (_dm(), {"frame": None}, "no frame"),
    (_dm(), {"seen": None}, "not painted"),
    (_dm(), {"ops": ()}, "ops"),
    (_dm() + _dm(op="dm.row:5:ij"), {"ops": (DM_OP, "dm.row:5:ij")}, "ops"),
    ([], {}, "missing"),
    (_dm(kind="dm.bubble"), {}, "missing"),
    (_dm(chatter="8"), {}, "foreign chatter"),
    (_dm(account="302"), {}, "creator"),
    (_dm(extra={"fanId": 3}), {}, "allowlist"),
    (_dm() + _dm(), {}, "terminal"),
    (_dm(phase="start"), {}, "terminal"),
    (_dm(None, outcome="na"), {}, "outcome"),
    (_dm(ts=int(FRAME) + 200), {}, "frame time"),
    (_dm(ts=int(FRAME) - 200), {}, "frame time"),
    (_dm(None), {}, "late"),
    (_dm(300), {}, "late"),
])
def test_dm_match_fails(rows, kw, why):
    ok, detail = _dcheck(rows, **kw)
    assert not ok and detail["why"] == why, detail


@pytest.mark.parametrize("seen, paint, ok", [(1_000, 1_199, True), (1_000, 1_201, False), (100, 249, True)])
def test_dm_tolerance_is_max_20pct_or_150ms(seen, paint, ok):
    assert _dcheck(_dm(paint), seen=seen)[0] is ok


SW_OP = "model.switch:7:kl"


def _sw(end="error", *, account=CREATOR, chatter=CHATTER, extra=None):
    start = {"op_id": SW_OP, "kind": "model.switch", "phase": "start", "chatter_id": chatter, "account_id": account,
             "client_ts_ms": CLICK, "meta": {"accountId": account}}
    if end is None:
        return [start]
    meta = {"accountId": account, "fgMs": 300, **({"errName": "aborted"} if end == "error" else {}), **(extra or {})}
    return [start, {**start, "phase": end, "client_ts_ms": CLICK + 300, "meta": meta}]


def test_superseded_switch_passes_when_it_ended_aborted():
    ok, detail = superseded(_sw(), op=SW_OP, chatter_id=CHATTER, account_id=CREATOR, allow=ALLOW)
    assert ok, detail


@pytest.mark.parametrize("rows, op, why", [
    ([], SW_OP, "missing"),
    (_sw(), "model.switch:0:zz", "missing"),
    (_sw("done"), SW_OP, "finished"),
    (_sw(None), SW_OP, "no end"),
    (_sw(chatter="8"), SW_OP, "foreign chatter"),
    (_sw(account="302"), SW_OP, "creator"),
    (_sw(extra={"rows": 4}), SW_OP, "allowlist"),
    (_sw(extra={"errName": "Error: typed text"}), SW_OP, "allowlist"),
    (_sw("done", extra={"errName": "aborted"}), SW_OP, "allowlist"),
    (_sw(extra={"errName": "timeout"}), SW_OP, "not aborted"),
])
def test_superseded_switch_fails(rows, op, why):
    ok, detail = superseded(rows, op=op, chatter_id=CHATTER, account_id=CREATOR, allow=ALLOW)
    assert not ok and detail["why"] == why, detail


CUT, LIFT = 10_000.0, 20_000.0


def _drop(**kw):
    args = {"cut_ms": CUT, "lift_ms": LIFT, "opens": [1_000.0, 21_500.0], "errors": [10_400.0, 13_000.0],
            "sent_ms": 12_000.0, "painted_ms": 21_900.0, **kw}
    return stream_drop(**args)


def test_stream_drop_passes_on_drop_reconnect_paint():
    ok, detail = _drop()
    assert ok, detail
    assert detail["reconnect_ms"] == 1_500 and detail["paint_after_reconnect_ms"] == 400 and detail["budget_ok"]


def test_stream_drop_budget_is_reconnect_plus_800():
    assert _drop(painted_ms=22_300.0)[1]["budget_ok"] is True
    ok, detail = _drop(painted_ms=22_301.0)
    assert ok and detail["budget_ok"] is False


@pytest.mark.parametrize("kw, why", [
    ({"errors": [9_000.0]}, "no drop"),
    ({"errors": []}, "no drop"),
    ({"opens": [1_000.0, 15_000.0, 21_500.0]}, "not blocked"),
    ({"opens": [1_000.0]}, "no reconnect"),
    ({"sent_ms": 9_000.0}, "not sent while down"),
    ({"sent_ms": None}, "not sent while down"),
    ({"painted_ms": None}, "not painted"),
    ({"painted_ms": 11_000.0}, "not painted"),
    ({"painted_ms": 13_000.0}, "painted before reconnect"),
    ({"painted_ms": 21_499.0}, "painted before reconnect"),
])
def test_stream_drop_fails(kw, why):
    ok, detail = _drop(**kw)
    assert not ok and detail["why"] == why, detail


@pytest.mark.parametrize("base, red, consumed, ok", [
    ([400, 500, 600], 2_400, 1, True),
    ([400, 500, 600], 2_400, 0, False),
    ([400, 500], 2_400, 1, False),
    ([400, 500, 1_000], 2_400, 1, False),
    ([400, 500, None], 2_400, 1, False),
    ([400, 500, 600], 900, 1, False),
    ([400, 500, 600], None, 1, True),
])
def test_flips_needs_three_green_baselines_and_a_red_past_the_limit(base, red, consumed, ok):
    assert flips(base, red, 950, consumed)[0] is ok


def test_outage_row_checks_the_named_kind():
    grey = _stored("done", 21_000, kind="wait.inbox.grey")
    assert outage_row(grey, op_id=WAIT_OP, chatter_id=CHATTER, account_id=CREATOR, doc_id=DOC,
                      kind="wait.inbox.grey")[0]
    assert outage_row(grey, op_id=WAIT_OP, chatter_id=CHATTER, account_id=CREATOR, doc_id=DOC)[1]["why"] == "missing"


def test_perf_rows_read_the_world_perf_file_next_to_relay_db(tmp_path):
    import sqlite3

    from slop.lib.journey import perf_rows
    from slop.seed import World

    sqlite3.connect(tmp_path / "relay.db").execute("CREATE TABLE accounts (id TEXT)").connection.commit()
    p = sqlite3.connect(tmp_path / "relay.perf_events.db")
    p.execute("CREATE TABLE perf_events (op_id TEXT, kind TEXT, phase TEXT, chatter_id TEXT, account_id TEXT,"
              " client_ts_ms INT, fg_ms INT, meta_json TEXT, doc_id TEXT, seq INT, v INT)")
    p.execute("INSERT INTO perf_events VALUES (?, 'chat.open', 'done', ?, ?, 1, 520, NULL, 'd1', 0, 2)",
              (OP, CHATTER, CREATOR))
    p.commit()
    w = World(db=tmp_path / "relay.db", sessions=tmp_path, seed=1, scale="small")
    assert [r["fg_ms"] for r in perf_rows(w, [OP])] == [520]
    (tmp_path / "relay.perf_events.db").unlink()
    w.sql().close()
    assert not (tmp_path / "relay.perf_events.db").exists()


from slop.lib.journey_checks import blocked_match, recovery_match, send_unconfirmed, update_budget  # noqa: E402


def _ep(kind, op, phase="done", *, chatter=CHATTER, account=CREATOR, **meta):
    return {"op_id": op, "kind": kind, "phase": phase, "chatter_id": chatter, "account_id": account,
            "client_ts_ms": CLICK, "meta": {"accountId": account, **meta}}


def _recovery(**kw):
    meta = {"blockedMs": 21_000, "sendsRefused": 1, "draftKept": True, "attachKept": True, "scriptPlaceKept": True,
            **kw}
    return _ep("update.recovery", "update.recovery:1:aa", **meta)


KEPT_ROWS = [_ep("wait.send.blocked", "wait.send.blocked:1:bb", fgMs=21_000, reason="updating"), _recovery()]
KEPT_SCREEN = {"refused": 1, "draft_kept": True, "attach_kept": True}


def test_recovery_matches_what_the_screen_kept():
    ok, detail = recovery_match(KEPT_ROWS, chatter_id=CHATTER, account_id=CREATOR, screen=KEPT_SCREEN)
    assert ok, detail
    assert detail["blocked_ms"] == 21_000


def test_recovery_matches_a_lost_draft_when_the_screen_lost_it():
    rows = [KEPT_ROWS[0], _recovery(draftKept=False)]
    assert recovery_match(rows, chatter_id=CHATTER, account_id=CREATOR,
                          screen={**KEPT_SCREEN, "draft_kept": False})[0]


@pytest.mark.parametrize("rows, screen, why", [
    ([KEPT_ROWS[0]], KEPT_SCREEN, "missing"),
    ([*KEPT_ROWS, {**_recovery(), "op_id": "update.recovery:2:cc"}], KEPT_SCREEN, "stored twice"),
    ([KEPT_ROWS[0], {**_recovery(), "chatter_id": "8"}], KEPT_SCREEN, "foreign chatter"),
    ([KEPT_ROWS[0], _ep("update.recovery", "u", account="302", blockedMs=1, sendsRefused=1, draftKept=True,
                        attachKept=True, scriptPlaceKept=True)], KEPT_SCREEN, "creator"),
    ([KEPT_ROWS[0], _recovery(draftKept=False)], KEPT_SCREEN, "draftKept"),
    ([KEPT_ROWS[0], _recovery(attachKept=False)], KEPT_SCREEN, "attachKept"),
    ([KEPT_ROWS[0], _recovery(scriptPlaceKept=False)], {**KEPT_SCREEN, "script_place_kept": True}, "scriptPlaceKept"),
    (KEPT_ROWS, {**KEPT_SCREEN, "draft_kept": False}, "draftKept"),
    ([KEPT_ROWS[0], _recovery(sendsRefused=0)], KEPT_SCREEN, "refused"),
    ([_recovery()], KEPT_SCREEN, "refused"),
    ([*KEPT_ROWS, {**KEPT_ROWS[0], "op_id": "wait.send.blocked:2:dd"}], KEPT_SCREEN, "refused"),
    ([{**KEPT_ROWS[0], "chatter_id": "8"}, _recovery()], KEPT_SCREEN, "foreign chatter"),
    ([KEPT_ROWS[0], KEPT_ROWS[0], _recovery()], KEPT_SCREEN, "stored twice"),
    ([KEPT_ROWS[0], _recovery(draftKept=None)], KEPT_SCREEN, "draftKept"),
])
def test_recovery_check_fails(rows, screen, why):
    ok, detail = recovery_match(rows, chatter_id=CHATTER, account_id=CREATOR, screen=screen)
    assert not ok
    assert detail["why"] == why, detail


def test_a_refused_script_step_counts_as_a_refusal():
    rows = [_ep("wait.script.blocked", "wait.script.blocked:1:ee", fgMs=9_000), _recovery()]
    assert recovery_match(rows, chatter_id=CHATTER, account_id=CREATOR, screen=KEPT_SCREEN)[0]


def test_a_blocked_row_for_another_reason_is_not_an_update_refusal():
    rows = [_ep("wait.send.blocked", "w", fgMs=9_000, reason="price"), _recovery()]
    ok, detail = recovery_match(rows, chatter_id=CHATTER, account_id=CREATOR, screen=KEPT_SCREEN)
    assert not ok and detail["why"] == "refused", detail


SEND_OP, AGAIN_OP = "chat.send:1:ff", "chat.send:2:gg"


def _send(op=SEND_OP, end="unconfirmed", *, retry=False, outcome="updating"):
    rows = [_ep("chat.send", op, "requested", retry=retry, hasMedia=False)]
    if end == "unconfirmed":
        rows.append(_ep("chat.send", op, "done", outcome=outcome, confirmed=False, totalMs=5_000))
    elif end == "error":
        rows.append(_ep("chat.send", op, "error", outcome=outcome, totalMs=5_000))
    elif end:
        rows.append(_ep("chat.send", op, end, confirmed=True, totalMs=900))
    return rows


SENDS = [*_send(), *_send(AGAIN_OP)]
UNCONF_SCREEN = {"unconfirmed": True, "retry_refused": True}


def test_unconfirmed_send_and_refused_resend_pass():
    ok, detail = send_unconfirmed(SENDS, chatter_id=CHATTER, account_id=CREATOR, screen=UNCONF_SCREEN)
    assert ok, detail
    assert detail["outcome"] == "updating"


def test_a_confirmed_send_passes_when_the_screen_confirmed_it():
    rows = [*_send(end="done"), *_send(AGAIN_OP)]
    assert send_unconfirmed(rows, chatter_id=CHATTER, account_id=CREATOR,
                            screen={"unconfirmed": False, "retry_refused": True})[0]


@pytest.mark.parametrize("rows, screen, why", [
    ([], UNCONF_SCREEN, "send ops"),
    (_send(), UNCONF_SCREEN, "send ops"),
    ([*SENDS, *_send("chat.send:3:hh")], UNCONF_SCREEN, "send ops"),
    ([*_send(end="done"), *_send(AGAIN_OP)], UNCONF_SCREEN, "confirmed"),
    ([*_send(end=None), *_send(AGAIN_OP)], UNCONF_SCREEN, "no end"),
    ([*_send(), *_send(AGAIN_OP, end=None)], UNCONF_SCREEN, "no end"),
    ([*SENDS, _send()[1]], UNCONF_SCREEN, "stored twice"),
    ([*SENDS, _send()[0]], UNCONF_SCREEN, "stored twice"),
    ([*SENDS, _send(end="error")[1]], UNCONF_SCREEN, "both ends"),
    ([*SENDS, _send(AGAIN_OP, end="error")[1]], UNCONF_SCREEN, "both ends"),
    ([*_send(outcome="rejected"), *_send(AGAIN_OP)], UNCONF_SCREEN, "outcome"),
    ([*_send(end="error"), *_send(AGAIN_OP)], UNCONF_SCREEN, "outcome"),
    ([{**r, "chatter_id": "8"} for r in SENDS], UNCONF_SCREEN, "foreign chatter"),
    ([{**r, "account_id": "302"} for r in SENDS], UNCONF_SCREEN, "creator"),
    (SENDS, {"unconfirmed": False, "retry_refused": True}, "unconfirmed"),
    ([*_send(), *_send(AGAIN_OP, "done")], UNCONF_SCREEN, "retry sent"),
    ([*_send(), *_send(AGAIN_OP, outcome="transport")], UNCONF_SCREEN, "retry sent"),
    (SENDS, {"unconfirmed": True, "retry_refused": False}, "retry refused"),
    ([*_send(), *_send(AGAIN_OP, retry=True)], UNCONF_SCREEN, "retry op"),
], ids=["none", "no-resend", "three-ops", "confirmed", "first-no-end", "resend-no-end", "end-twice",
        "requested-twice", "first-both-ends", "resend-both-ends", "bad-outcome", "error-not-unconfirmed", "foreign-chatter", "creator",
        "screen-confirmed", "resend-done", "resend-not-updating", "screen-resend-went", "retry-op"])
def test_unconfirmed_check_fails(rows, screen, why):
    ok, detail = send_unconfirmed(rows, chatter_id=CHATTER, account_id=CREATOR, screen=screen)
    assert not ok
    assert detail["why"] == why, detail


@pytest.mark.parametrize("outcome", ["typed text from the box", "rejectd", 7])
def test_an_unknown_outcome_is_not_echoed(outcome):
    ok, detail = send_unconfirmed([*_send(outcome=outcome), *_send(AGAIN_OP)], chatter_id=CHATTER,
                                  account_id=CREATOR, screen=UNCONF_SCREEN)
    assert not ok and detail == {"why": "outcome", "outcome": None}, detail


def test_recovery_detail_carries_only_checked_values():
    rows = [KEPT_ROWS[0], _recovery(scriptPlaceKept="typed text", blockedMs="x")]
    ok, detail = recovery_match(rows, chatter_id=CHATTER, account_id=CREATOR, screen=KEPT_SCREEN)
    assert ok, detail
    assert detail["scriptPlaceKept"] is None and detail["blocked_ms"] is None, detail


def _probe(ms):
    return [_ep("wait.send.blocked", "wait.send.blocked:3:ii", fgMs=ms, reason="updating"),
            _recovery(blockedMs=ms, sendsRefused=1)]


@pytest.mark.parametrize("stored, harness_ms", [(8_400, 8_400), (8_400, 6_400), (8_400, 10_400), (30_000, 36_000)],
                         ids=["same", "floor-low", "floor-high", "relative"])
def test_blocked_time_matches_the_attempted_sends(stored, harness_ms):
    ok, detail = blocked_match(_probe(stored), chatter_id=CHATTER, account_id=CREATOR, harness_ms=harness_ms)
    assert ok, detail
    assert detail["blocked_ms"] == stored and detail["harness_ms"] == harness_ms, detail


PROBE = _probe(8_400)


@pytest.mark.parametrize("rows, harness_ms, why", [
    (PROBE, 11_000, "blockedMs"),
    (PROBE, 5_000, "blockedMs"),
    (PROBE, None, "no harness"),
    ([PROBE[0]], 8_400, "rows"),
    ([PROBE[1]], 8_400, "rows"),
    ([*PROBE, {**PROBE[1], "op_id": "update.recovery:9:zz"}], 8_400, "rows"),
    ([PROBE[0], _recovery(blockedMs=8_400, sendsRefused=1), {**PROBE[0], "op_id": "w2"}], 8_400, "rows"),
    ([{**PROBE[0], "meta": {**PROBE[0]["meta"], "fgMs": 20_000}}, PROBE[1]], 8_400, "fgMs"),
    ([{**PROBE[0], "meta": {**PROBE[0]["meta"], "fgMs": None}}, PROBE[1]], 8_400, "fgMs"),
    ([PROBE[0], _recovery(blockedMs=None)], 8_400, "blockedMs"),
    ([{**r, "chatter_id": "8"} for r in PROBE], 8_400, "foreign chatter"),
    ([{**r, "account_id": "302"} for r in PROBE], 8_400, "creator"),
], ids=["stored-short", "stored-long", "no-harness", "no-recovery", "no-wait", "two-recoveries", "two-waits",
        "wait-off", "wait-missing-ms", "recovery-missing-ms", "foreign-chatter", "creator"])
def test_blocked_time_fails(rows, harness_ms, why):
    ok, detail = blocked_match(rows, chatter_id=CHATTER, account_id=CREATOR, harness_ms=harness_ms)
    assert not ok and detail["why"] == why, detail


BUDGET = {"banner_up_s": 0.4, "banner_gone_s": 4.0, "blocked_ms": 21_000, "refused": True, "of_posts": 1}


@pytest.mark.parametrize("kw, ok", [
    ({}, True),
    ({"banner_gone_s": 10.0, "blocked_ms": 300_000}, True),
    ({"banner_gone_s": 10.1}, False),
    ({"banner_gone_s": None}, False),
    ({"banner_up_s": None}, False),
    ({"refused": False}, False),
    ({"blocked_ms": 300_001}, False),
    ({"blocked_ms": None}, False),
    ({"of_posts": 0}, False),
    ({"of_posts": 2}, False),
], ids=["in", "at-limits", "banner-slow", "banner-stayed", "banner-never-shown", "no-block-seen", "blocked-long",
        "blocked-unmeasured", "no-post", "two-posts"])
def test_update_budget(kw, ok):
    assert update_budget(**{**BUDGET, **kw})[0] is ok


def test_perf_rows_since_an_id_keeps_order_and_kinds(tmp_path):
    import sqlite3
    from types import SimpleNamespace

    from slop.lib.journey import perf_rows
    db = tmp_path / "p.db"
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE perf_events (id INTEGER PRIMARY KEY, op_id, kind, phase, chatter_id, account_id,"
                    " client_ts_ms, fg_ms, meta_json, doc_id, seq)")
        con.executemany("INSERT INTO perf_events (op_id, kind, phase, doc_id) VALUES (?,?,?,?)",
                        [("a", "chat.send", "requested", "d1"), ("b", "chat.send", "requested", "d1"),
                         ("c", "chat.open", "done", "d1"), ("b", "chat.send", "error", "d2")])
    w = SimpleNamespace(sql=lambda: sqlite3.connect(db))
    got = perf_rows(w, None, ("chat.send",), since_id=1)
    assert [(r["op_id"], r["phase"], r["doc_id"]) for r in got] == [("b", "requested", "d1"), ("b", "error", "d2")]
    assert perf_rows(w, None) == [] and len(perf_rows(w, ["a", "c"], ("chat.send", "chat.open"))) == 2


from slop.lib.journey_checks import lost_ack_once, one_post, open_settled, send_match, span_match  # noqa: E402

SEND_OP, FAN = "chat.send:1:ab", 42


def _post(fan=FAN, account=CREATOR):
    return {"route": "POST /api2/v2/chats/{id}/messages", "path": f"/api2/v2/chats/{fan}/messages",
            "account": account, "status": 200}


@pytest.mark.parametrize("calls, ok, why", [
    ([_post()], True, None),
    ([_post(), _post(fan=43), _post(account="302"),
      {**_post(), "route": "GET /api2/v2/chats/{id}/messages"}], True, None),
    ([], False, "no post"),
    ([_post(fan=43)], False, "no post"),
    ([_post(), {**_post(), "dropped": True}], False, "posts"),
], ids=["one", "others-ignored", "none", "other-fan", "two"])
def test_one_post(calls, ok, why):
    got, detail = one_post(calls, fan=FAN, account=CREATOR)
    assert got is ok and detail.get("why") == why, detail


def _lost(dropped=1, nc=400, ok=None, posts=1):
    return {"dropped": dropped, "unconfirmed_ms": nc, "confirmed_ms": ok,
            "post": one_post([_post()] * posts, fan=FAN, account=CREATOR)}


@pytest.mark.parametrize("run, ok, why", [
    (_lost(), True, None),
    (_lost(ok=2500), True, None),
    (_lost(dropped=0), False, "no drop"),
    (_lost(nc=None, ok=300), False, "not unconfirmed"),
    (_lost(ok=300), False, "confirmed first"),
    (_lost(posts=2), False, "posts"),
    (_lost(posts=0), False, "no post"),
    ({"dropped": 1, "unconfirmed_ms": 400}, False, "no run"),
], ids=["one", "confirmed-after-refresh", "fault-never-ran", "replayed-confirmed", "confirmed-first", "two-posts",
        "no-post", "no-post-recorded"])
def test_lost_ack_once(run, ok, why):
    got, detail = lost_ack_once(run)
    assert got is ok and detail.get("why") == why, detail


def _one_send(phase="done", *, op=SEND_OP, ts=CLICK + 3, total=600, chatter=CHATTER, account=CREATOR, **meta):
    end = {"accountId": account, "hasMedia": False, "uploadWaitMs": 5, "totalMs": total}
    end |= {"postMs": total - 5, "confirmed": True} if phase == "done" else {"outcome": "rejected", "status": 400}
    req = {"op_id": op, "kind": "chat.send", "phase": "requested", "chatter_id": chatter, "account_id": account,
           "client_ts_ms": ts, "meta": {"accountId": account, "hasMedia": False, "retry": False}}
    return [req, {**req, "phase": phase, "client_ts_ms": ts + total, "meta": {**end, **meta}}]


def _send_ok(rows, ops=(SEND_OP,), seen=620, click=CLICK, **kw):
    return send_match(rows, ops=list(ops), chatter_id=CHATTER, account_id=CREATOR, click_ms=click, seen_ms=seen,
                      allow=ALLOW, **kw)


def test_send_match_confirmed():
    ok, detail = _send_ok(_one_send())
    assert ok and detail["total_ms"] == 600, detail


def test_send_match_not_confirmed_when_asked():
    rows = _one_send(confirmed=False, outcome="rejected", status=502)
    ok, detail = _send_ok(rows, confirmed=False)
    assert ok and detail["outcome"] == "rejected", detail


def test_send_match_media():
    rows = _one_send(hasMedia=True)
    assert _send_ok(rows, media=True)[0]
    assert _send_ok(_one_send(), media=True)[1]["why"] == "media"


@pytest.mark.parametrize("rows, kw, why", [
    (_one_send(), {"click": None}, "no click"),
    (_one_send(), {"seen": None}, "not seen"),
    (_one_send() + _one_send(op="chat.send:2:cd"), {"ops": (SEND_OP, "chat.send:2:cd")}, "send ops"),
    (_one_send(), {"ops": ("chat.send:9:zz",)}, "missing"),
    (_one_send(chatter="8"), {}, "foreign chatter"),
    (_one_send(account="302"), {}, "creator"),
    (_one_send(text="hi"), {}, "allowlist"),
    (_one_send() + _one_send()[1:], {}, "stored twice"),
    (_one_send()[1:], {}, "no request"),
    (_one_send(ts=CLICK - 5), {}, "before click"),
    ([{**_one_send()[0], "meta": {"accountId": CREATOR, "hasMedia": False, "retry": True}}, _one_send()[1]], {}, "retry op"),
    (_one_send()[:1], {}, "terminal"),
    (_one_send("error"), {}, "refused"),
    (_one_send(confirmed=False, outcome="rejected", status=502), {}, "not confirmed"),
    (_one_send(), {"confirmed": False}, "confirmed"),
    ([_one_send()[0], {**_one_send()[1], "meta": {k: v for k, v in _one_send()[1]["meta"].items() if k != "confirmed"}}],
     {"confirmed": False}, "no confirmed flag"),
    (_one_send(total=900), {}, "late"),
], ids=["no-click", "not-seen", "two-ops", "missing", "foreign", "creator", "allowlist", "twice", "no-request",
        "before-click", "retry", "no-end", "refused", "uncertain-when-confirmed-wanted", "confirmed-when-lost",
        "lost-without-flag", "late"])
def test_send_match_fails(rows, kw, why):
    ok, detail = _send_ok(rows, **kw)
    assert not ok and detail["why"] == why, detail


def _span(kind="scripts.open", *, op="scripts.open:1:ab", ts=CLICK + 2, ms=300, end="painted", chatter=CHATTER,
          account=CREATOR, **meta):
    req = {"op_id": op, "kind": kind, "phase": "requested", "chatter_id": chatter, "account_id": account,
           "client_ts_ms": ts, "meta": {"accountId": account}}
    return [req, {**req, "phase": end, "client_ts_ms": ts + ms, "meta": {"accountId": account, **meta}}]


def _span_ok(rows, ops=("scripts.open:1:ab",), kind="scripts.open", seen=320, click=CLICK):
    return span_match(rows, ops=list(ops), kind=kind, chatter_id=CHATTER, account_id=CREATOR, seen_ms=seen,
                      click_ms=click, allow=ALLOW)


def test_span_match_paint_matches_screen():
    ok, detail = _span_ok(_span(count=3, hadError=False))
    assert ok and detail["span_ms"] == 300, detail
    assert _span_ok(_span("scripts.step", op="s:1"), ops=("s:1",), kind="scripts.step")[0]
    vault = _span("vault.open", op="v:1", itemCount=4, hadError=False)
    vault.insert(1, {**vault[0], "phase": "delivered", "meta": {"accountId": CREATOR, "itemCount": 4}})
    assert _span_ok(vault, ops=("v:1",), kind="vault.open")[0]


@pytest.mark.parametrize("rows, kw, why", [
    (_span(), {"click": None}, "no click"),
    (_span(), {"seen": None}, "not seen"),
    (_span(), {"ops": ()}, "ops"),
    (_span(), {"ops": ("x",)}, "missing"),
    (_span(chatter="8"), {}, "foreign chatter"),
    (_span(text="hi"), {}, "allowlist"),
    (_span() + _span()[1:], {}, "stored twice"),
    (_span()[1:], {}, "no request"),
    (_span(ts=CLICK - 5), {}, "before click"),
    (_span()[:1], {}, "terminal"),
    (_span(end="error"), {}, "terminal"),
    (_span(hadError=True), {}, "had error"),
    (_span(ms=700), {}, "late"),
], ids=["no-click", "not-seen", "no-ops", "missing", "foreign", "allowlist", "twice", "no-request", "before-click",
        "no-paint", "error", "had-error", "late"])
def test_span_match_fails(rows, kw, why):
    ok, detail = _span_ok(rows, **kw)
    assert not ok and detail["why"] == why, detail


SETTLED = {"spinner": False, "named_error": True, "thread": False}


def _err_open(phase="error"):
    rows = _rows(phase=phase)
    if phase == "error":
        rows[1]["meta"] = {"accountId": CREATOR, "fgMs": 520, "errName": "rate_limited"}
    return rows


@pytest.mark.parametrize("rows, screen", [
    (_err_open(), SETTLED),
    (_rows(), {"spinner": False, "named_error": False, "thread": True}),
], ids=["named-error", "cached-thread"])
def test_open_settled(rows, screen):
    ok, detail = open_settled(rows, click_ops=[OP], chatter_id=CHATTER, account_id=CREATOR, screen=screen)
    assert ok, detail


@pytest.mark.parametrize("rows, ops, screen, why", [
    (_err_open(), [OP], {**SETTLED, "spinner": True}, "spinner"),
    (_err_open(), [OP], {**SETTLED, "named_error": False}, "blank"),
    (_err_open(), [], SETTLED, "click ops"),
    (_err_open(), ["x"], SETTLED, "missing"),
    (_rows(chatter="8"), [OP], SETTLED, "foreign chatter"),
    (_err_open()[:1], [OP], SETTLED, "terminal"),
], ids=["spinner", "blank", "no-op", "missing", "foreign", "no-end"])
def test_open_settled_fails(rows, ops, screen, why):
    ok, detail = open_settled(rows, click_ops=ops, chatter_id=CHATTER, account_id=CREATOR, screen=screen)
    assert not ok and detail["why"] == why, detail


def test_send_evidence_keeps_no_ids_or_text():
    import importlib
    send = importlib.import_module("slop.scenarios.2026-12-11-chatter-journeys-send")
    raw = {"j15-base": {"after": [{"id": 9000000011, "unconfirmed": False}], "why": "Timeout 9000000011 slop typed",
                        "msg_id": 9000000012, "fan_ids": [9000000013], "click_ops": ["chat.send:1:ab"],
                        "text": "slop typed hello", "error": "TimeoutError", "note": "slop typed hello",
                        "post": [True, {"why": "slop", "n": 1}]}}
    dumped = json.dumps(send._evidence(raw))
    assert '"id"' not in dumped and '"why"' not in dumped and '"text"' not in dumped
    assert "9000000011" not in dumped and "9000000012" not in dumped and "9000000013" not in dumped
    assert "slop" not in dumped and "chat.send:1:ab" not in dumped
    assert '"click_ops_n": 1' in dumped and '"TimeoutError"' in dumped


def _send_mod():
    import importlib
    return importlib.import_module("slop.scenarios.2026-12-11-chatter-journeys-send")


def _arm_runs(send, arms, n, ms):
    runs = {}
    for lb in send._labels(list(arms), n):
        arm, k = lb.rstrip("0123456789"), int(lb.lstrip("abcdefghijklmnopqrstuvwxyz"))
        v = ms[arm][k - 1]
        runs[lb] = {"j5": {"usable_ms": v}, "j8": {"echo_ms": v, "confirmed_ms": v}}
    return runs


def test_send_labels_rotate_arms():
    assert _send_mod()._labels(["on", "off", "ni"], 2) == ["on1", "off1", "ni1", "off2", "ni2", "on2"]


def test_send_overhead_within_and_missed():
    send = _send_mod()
    n = send.N
    order = send._labels(list(send.ARMS), n)
    runs = {lb: {"j5": {"usable_ms": {"on": 130, "off": 100, "ni": 110}[lb.rstrip("0123456789")]},
                 "j8": {"echo_ms": 20, "confirmed_ms": {"on": 200, "off": 190, "ni": 195}[lb.rstrip("0123456789")]},
                 "warm": {"j8_echo_ms": 21}} for lb in order}
    over = send._overhead(runs, order)
    assert over["j5_usable"]["median_diff_ms"] == 30 and not over["j5_usable"]["within"]
    assert over["j5_usable"]["ingest_cost_ms"] == 20 and over["j5_usable"]["observers_cost_ms"] == 10
    assert over["j8_confirmed"]["within"] and over["j8_echo"]["median_diff_ms"] == 0
    assert [i["label"] for i in over["j8_echo"]["iterations"]] == order
    assert over["j8_echo"]["iterations"][0]["warm_ms"] == 21
    runs[order[0]]["j8"]["echo_ms"] = None
    crashed = send._overhead(runs, order)["j8_echo"]
    assert crashed["median_diff_ms"] is None and not crashed["within"]


@pytest.mark.parametrize("ms,carrier,reason", [
    ({"onr": [200] * 4, "xin": [150] * 4, "xfr": [195] * 4, "xsc": [198] * 4}, "xin", "over"),
    ({"onr": [200] * 4, "xin": [190] * 4, "xfr": [195] * 4, "xsc": [184] * 4}, None, "noise"),
    ({"onr": [100] * 4, "xin": [120] * 4, "xfr": [130] * 4, "xsc": [140] * 4}, None, "noise"),
    ({"onr": [200] * 4, "xin": [150, None, 150, 150], "xfr": [170] * 4, "xsc": [198] * 4}, None, "partial"),
    ({"onr": [200, 200, None, 200], "xin": [150] * 4, "xfr": [170] * 4, "xsc": [198] * 4}, None, "partial"),
], ids=["over", "under-budget", "all-negative", "crashed-kind", "crashed-reference"])
def test_send_kind_costs_carrier(ms, carrier, reason):
    send = _send_mod()
    out = send._kind_costs(_arm_runs(send, send.KIND_ARMS, send.KIND_N, ms), ["j8_echo"])
    for name in send.METRICS:
        assert out[name]["carrier"] == carrier and out[name]["reason"] == reason, out[name]
    assert out["j8_echo"]["missed"] and not out["j5_usable"]["missed"]


def test_send_kind_fans_derived_from_arms():
    send = _send_mod()
    need = len(send.KIND_ARMS) * send.KIND_N
    assert send._kind_fans(list(range(need + 3))) == list(range(need))
    assert send._kind_fans(list(range(need - 1))) is None


def test_journey_report_and_usable_id():
    from slop.lib.journey import report, usable_id

    class Ctx:
        def __init__(self):
            self.metrics, self.notes = {}, []

        def metric(self, k, v):
            self.metrics[k] = v

        def note(self, s):
            self.notes.append(s)

    c = Ctx()
    report(c, "j8", "J8 title", False, echo_ms=[1.5])
    assert c.metrics == {"j8_budget": {"within": False, "echo_ms": [1.5]}}
    assert c.notes == ['J8 title (report-only): MISSED {"echo_ms": [1.5]}']
    assert usable_id(12_345_678) == 8_345_678
