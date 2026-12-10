import pytest

from slop.lib.journey_checks import budget, discriminates, held_reads, median_diff, required_missing, row_match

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


def test_an_op_started_before_the_click_is_rejected_even_when_the_browser_names_it():
    ok, detail = _match(_rows(520, ts=CLICK - 900, op="chat.open:0:zz"), ops=("chat.open:0:zz",))
    assert not ok and detail["why"] == "before click", detail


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
    assert median_diff([], [500]) is None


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
