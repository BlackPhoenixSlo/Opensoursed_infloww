import json

import pytest

from slop.lib import net as netlib
from slop.lib import slow_chatter as sc

ENTRY = {"budget": "send.bubble", "profile": "slow-cpu", "reason": "measured 180 ms", "measured_ms": 180, "max_ms": 270}


@pytest.mark.parametrize("results, known, run_label, fail, known_ids, noted", [
    ({"send.bubble": 180}, [ENTRY], "slow-cpu", [], ["send.bubble"], []),
    ({"send.bubble": 180}, [], "slow-cpu", ["send.bubble"], [], []),
    ({"send.bubble": 180}, [{**ENTRY, "profile": "*"}], "slow-cpu", [], ["send.bubble"], []),
    ({"send.bubble": 180}, [{**ENTRY, "profile": "*"}], "slow-cpu+multi-doc", [], ["send.bubble"], []),
    ({"send.bubble": 80}, [ENTRY], "slow-cpu", [], [], ["send.bubble"]),
    ({"send.bubble": 180}, [{**ENTRY, "profile": "slow-net"}], "slow-cpu", ["send.bubble"], [], []),
    ({"send.bubble": 180}, [ENTRY], "slow-cpu+multi-doc", ["send.bubble"], [], []),
    ({"send.bubble": None}, [ENTRY], "slow-cpu", ["send.bubble"], [], []),
    ({"send.bubble": None}, [{**ENTRY, "profile": "*"}], "slow-cpu", ["send.bubble"], [], []),
    ({}, [], "slow-cpu", [sc.NONE_JUDGED], [], []),
    ({"send.bubble": 180}, [{**ENTRY, "profile": "slow-cpu+multi-doc"}], "slow-cpu", ["send.bubble"], [], []),
    ({"send.bubble": 180}, [{**ENTRY, "profile": "slow-cpu+multi-doc"}], "slow-cpu+multi-doc", [], ["send.bubble"], []),
    ({"send.bubble": None}, [], "slow-cpu", ["send.bubble"], [], []),
    ({"send.bubble": 180, "open.paint": 150}, [], "slow-cpu", ["send.bubble"], [], []),
    ({"inbox.list_error": 0}, [], "slow-cpu", [], [], []),
    ({"inbox.list_error": 1}, [], "slow-cpu", ["inbox.list_error"], [], []),
    ({"send.single": 2}, [], "slow-cpu", ["send.single"], [], []),
    ({"send.bubble": 270}, [ENTRY], "slow-cpu", [], ["send.bubble"], []),
    ({"send.bubble": 270.1}, [ENTRY], "slow-cpu", ["send.bubble"], [], []),
    ({"send.bubble": 2000}, [{**ENTRY, "profile": "*"}], "slow-cpu", ["send.bubble"], [], []),
    ({"send.bubble": 180}, [{**ENTRY, "profile": "slow-cpu+3-docs-0-hidden"}], "slow-cpu+3-docs-0-hidden", [],
     ["send.bubble"], []),
])
def test_judge(results, known, run_label, fail, known_ids, noted):
    v = sc.judge(results, known, run_label)
    assert [f["budget"] for f in v["fail"]] == fail
    assert [k["budget"] for k in v["known"]] == known_ids
    assert v["listed_passed"] == noted


def test_unknown_budget_in_results_raises():
    with pytest.raises(ValueError):
        sc.judge({"nope": 1}, [], "slow-cpu")


@pytest.mark.parametrize("row", [
    {**ENTRY, "budget": "nope"},
    {**ENTRY, "profile": "slow-cpu+3-docs-x-hidden"},
    {**ENTRY, "profile": "slow-cpu+3-docs-2-hidden"},
    {**ENTRY, "profile": "slow-cpu+2-docs-0-hidden"},
    {k: v for k, v in ENTRY.items() if k != "max_ms"},
    {k: v for k, v in ENTRY.items() if k != "measured_ms"},
    {**ENTRY, "max_ms": "270"},
    {**ENTRY, "max_ms": 150},
    {**ENTRY, "measured_ms": 90},
    {**ENTRY, "profile": "fast"},
    {**ENTRY, "reason": " "},
    {**ENTRY, "reason": 5},
    {**ENTRY, "reason": ["measured"]},
    {k: v for k, v in ENTRY.items() if k != "reason"},
])
def test_load_known_rejects(tmp_path, row):
    p = tmp_path / "k.json"
    p.write_text(json.dumps([row]))
    with pytest.raises(ValueError):
        sc.load_known(p)


def test_checked_in_list_loads():
    assert all(r["budget"] in sc.BUDGETS for r in sc.load_known())


@pytest.mark.parametrize("entry", sc.load_known(), ids=lambda r: r["budget"])
def test_removing_a_known_entry_turns_its_miss_red(entry):
    known = sc.load_known()
    miss = {entry["budget"]: entry["measured_ms"]}
    assert not sc.judge(miss, known, entry["profile"])["fail"]
    rest = [r for r in known if r != entry]
    assert [f["budget"] for f in sc.judge(miss, rest, entry["profile"])["fail"]] == [entry["budget"]]


def test_every_future_id_accepted(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps([{"budget": b, "profile": p_, "reason": "r", "measured_ms": lim + 1,
                              "max_ms": sc.ceiling(lim + 1)}
                             for b, (lim, _d) in sc.BUDGETS.items() for p_ in ("slow-net+multi-doc", "lowmem", "*")]))
    assert len(sc.load_known(p)) == 3 * len(sc.BUDGETS)


@pytest.mark.parametrize("xs, want", [([], None), ([5], 5), (list(range(1, 21)), 19), ([None, 3], 3)])
def test_p95(xs, want):
    assert sc.p95(xs) == want


@pytest.mark.parametrize("docs, hidden, want", [
    (1, 0, "slow-cpu"), (3, 2, "slow-cpu+multi-doc"), (3, 1, "slow-cpu+3-docs-1-hidden"),
    (3, 0, "slow-cpu+3-docs-0-hidden")])
def test_label(docs, hidden, want):
    assert sc.label("slow-cpu", docs, hidden) == want


@pytest.mark.parametrize("samples, n, want", [
    ([{"v": 1}, {"v": 3}, {"v": 2}], 3, 3),
    ([{"v": 1}, {"v": 3}], 3, None),
    ([{"v": 1}, {"v": None}, {"v": 2}], 3, None),
    ([{"v": 1}, {"error": "row not found"}, {"v": 2}], 3, None),
    ([], 0, None),
])
def test_worst_counts_every_sample(samples, n, want):
    assert sc.worst(samples, "v", n) == want


@pytest.mark.parametrize("echo, chars, want", [([10, 20, 30], 3, 30), ([10, 20], 3, None), ([], 0, None)])
def test_keystroke_needs_every_char(echo, chars, want):
    assert sc.keystroke_p95(echo, chars) == want


@pytest.mark.parametrize("params, want", [
    ({}, {"profile": "slow-cpu", "docs": 1, "journey": "all", "shell": "browser"}),
    ({"profile": "slow-cpu", "docs": "3", "journey": "send"},
     {"profile": "slow-cpu", "docs": 3, "journey": "send", "shell": "browser"}),
    ({"journey": "emoji"}, {"profile": "slow-cpu", "docs": 1, "journey": "emoji", "shell": "browser"}),
    ({"profile": "slow-both", "journey": "panes"},
     {"profile": "slow-both", "docs": 1, "journey": "panes", "shell": "browser"}),
    ({"profile": "lossy-net"}, {"profile": "lossy-net", "docs": 1, "journey": "all", "shell": "browser"}),
    ({"profile": "lowmem"}, {"profile": "lowmem", "docs": 1, "journey": "all", "shell": "browser"}),
    ({"shell": "installed", "journey": "freeze"},
     {"profile": "slow-cpu", "docs": 1, "journey": "freeze", "shell": "installed"}),
])
def test_parse_knobs(params, want):
    assert sc.parse_knobs(params) == want


@pytest.mark.parametrize("params", [
    {"known": "/tmp/k.json"}, {"chats": "20"}, {"docs": "2"}, {"docs": "x"}, {"shell": "app"},
    {"profile": "fast"}, {"journey": "nope"}])
def test_parse_knobs_rejects(params):
    with pytest.raises(ValueError):
        sc.parse_knobs(params)


MEM = "MemTotal: 30000000 kB\nMemFree: 100 kB\nMemAvailable: {} kB\n"


@pytest.mark.parametrize("load, avail_kb, held", [
    ("3.10 2.00 1.00 1/100 5", 20_000_000, False),
    ("16.00 2.00 1.00 1/100 5", 6 * 1024 * 1024, False),
    ("16.01 2.00 1.00 1/100 5", 20_000_000, True),
    ("3.10 2.00 1.00 1/100 5", 6 * 1024 * 1024 - 1, True),
])
def test_held(load, avail_kb, held):
    msg = sc.held(load, MEM.format(avail_kb))
    assert (msg is not None) == held
    if held:
        assert msg.startswith("held: ") and load.split()[0] in msg and str(avail_kb) in msg


@pytest.mark.parametrize("profile, avail_kb, held", [
    ("lowmem", 12 * 1024 * 1024, False), ("lowmem", 12 * 1024 * 1024 - 1, True),
    ("slow-cpu", 12 * 1024 * 1024 - 1, False)])
def test_lowmem_holds_below_12_gb(profile, avail_kb, held):
    msg = sc.held("3.10 2.00 1.00 1/100 5", MEM.format(avail_kb), sc.min_avail_kb(profile))
    assert (msg is not None) == held


@pytest.mark.parametrize("held_chats, visited, ok", [(100, 100, True), (95, 100, True), (94, 100, False),
                                                    (100, 94, False), (0, 0, False)])
def test_seed_held(held_chats, visited, ok):
    assert sc.seed_ok(held_chats, visited, 100) == ok


@pytest.mark.parametrize("stats, ok", [(None, False), ({}, False), ({"requests": 0, "aborted": 0}, False),
                                       ({"requests": 40, "aborted": 0}, False), ({"requests": 40, "aborted": 2}, True)])
def test_lossy_run_needs_injected_loss(stats, ok):
    assert sc.loss_ok(stats) == ok


def _row(kind, phase, fg=None, err=None):
    return {"kind": kind, "phase": phase, "fg_ms": fg, "meta": {"errName": err} if err else None}


@pytest.mark.parametrize("after, session, want", [
    ([], [], (None, None)),
    ([_row("chat.list", "done")], [_row("chat.list", "done")], (None, 0)),
    ([_row("wait.inbox.cached", "start")], [], (0, None)),
    ([_row("wait.inbox.grey", "start"), _row("wait.inbox.grey", "done", 1200)], [_row("chat.list", "done")], (1200, 0)),
    ([_row("wait.inbox.grey", "start"), _row("wait.inbox.cached", "start")], [_row("chat.list", "done")], (None, 0)),
    ([_row("wait.inbox.loading", "start")], [_row("chat.list", "error", err="other"),
                                            _row("chat.list", "error", err="abort")], (0, 1)),
])
def test_inbox_needs_rows_read_back(after, session, want):
    assert sc.inbox_results(after, session) == want


@pytest.mark.parametrize("measured, want", [(165.7, 250), (200, 300), (243.7, 370), (1, 10)])
def test_ceiling_is_one_and_a_half_measured_rounded_up_to_10(measured, want):
    assert sc.ceiling(measured) == want


@pytest.mark.parametrize("throttle, end, held", [
    ("6.25 14.4 23.3", "4.01 12.9 22.5", False), ("16.00 1 1", "16.00 1 1", False),
    ("16.01 1 1", "3 1 1", True), ("3 1 1", "16.5 1 1", True)])
def test_load_holds_never_judges(throttle, end, held):
    msg = sc.load_hold(throttle.split(), end.split())
    assert (msg is not None) == held
    if held:
        assert msg == f"held: load {throttle.split()[0]} {end.split()[0]}"


@pytest.mark.parametrize("profile", sc.PROFILES)
@pytest.mark.parametrize("docs, hidden", [(1, 0), (3, 0), (3, 1), (3, 2)])
def test_every_printable_label_can_be_listed(tmp_path, profile, docs, hidden):
    p = tmp_path / "k.json"
    p.write_text(json.dumps([{**ENTRY, "profile": sc.label(profile, docs, hidden)}]))
    assert sc.load_known(p)[0]["profile"] == sc.label(profile, docs, hidden)


@pytest.mark.parametrize("v, want", [
    (90, "send.bubble: {d}: measured 90, budget 100 (slow-cpu)"),
    (180, "send.bubble (known) measured 180, budget 100, ceiling 270 (slow-cpu): measured 180 ms"),
    (300, "send.bubble: {d}: measured 300, budget 100, over ceiling 270 (slow-cpu)"),
    (None, "send.bubble: {d}: measured None, budget 100 (slow-cpu)"),
])
def test_budget_line_names_the_ceiling_only_when_it_applies(v, want):
    verdict = sc.judge({"send.bubble": v}, [ENTRY], "slow-cpu")
    assert sc.budget_line("send.bubble", v, verdict, "slow-cpu") == want.format(d=sc.BUDGETS["send.bubble"][1])


def test_load_known_rejects_two_entries_for_one_budget_and_label(tmp_path):
    p = tmp_path / "k.json"
    p.write_text(json.dumps([ENTRY, {**ENTRY, "measured_ms": 200, "max_ms": 300}]))
    with pytest.raises(ValueError):
        sc.load_known(p)


def test_judge_records_the_ceiling_it_failed_against():
    verdict = sc.judge({"send.bubble": 300}, [ENTRY], "slow-cpu")
    assert verdict["fail"] == [{"budget": "send.bubble", "value": 300, "limit": 100, "max_ms": 270}]


@pytest.mark.parametrize("profile, cpu, net, loss", [
    ("slow-cpu", 6, None, False), ("slow-net", 1, "jp-bad", False), ("lossy-net", 1, "jp-mobile", True),
    ("slow-both", 6, "jp-bad", False), ("lowmem", 2, None, False)])
def test_profiles_bound_to_ticket(profile, cpu, net, loss):
    p = sc.PROFILES[profile]
    assert (p["cpu"], p["net"], p["loss"]) == (cpu, net, loss)
    assert net is None or not netlib.is_wire(net)


def _flips(doc2: list[str], doc3: list[str]) -> list[dict]:
    return [{"doc": 2, "state": x} for x in doc2] + [{"doc": 3, "state": x} for x in doc3]


@pytest.mark.parametrize("doc2, doc3, ok, changes", [
    (["hidden", "visible", "hidden", "visible", "hidden"], ["hidden"], True, 4),
    (["hidden", "visible", "hidden", "visible"], ["hidden"], False, 3),
    (["hidden", "visible", "hidden", "visible", "hidden"], ["hidden", "visible"], False, 4),
    ([], [], False, 0)])
def test_flip_ok(doc2, doc3, ok, changes):
    assert sc.flip_ok(_flips(doc2, doc3), 4) == (ok, changes)


@pytest.mark.parametrize("doc2, doc3, want", [
    (["hidden", "visible"], ["hidden"], "slow-cpu+multi-doc"),
    (["visible"], ["hidden"], "slow-cpu+3-docs-1-hidden"),
    ([], [], "slow-cpu+3-docs-0-hidden")])
def test_label_counts_docs_the_flipper_hid(doc2, doc3, want):
    assert sc.label("slow-cpu", 3, sc.flip_hidden(_flips(doc2, doc3))) == want


def test_results_of_maps_panes():
    from slop.lib.slow_chatter_drive import results_of
    out = {"panes": {"vault_ms": 75.5, "vault_closed": True, "scripts_ms": 52.1, "scripts_closed": True}}
    assert results_of(out, {"panes"}) == {"vault.open": 75.5, "scripts.open": 52.1}
    assert results_of({}, {"panes"}) == {"vault.open": None, "scripts.open": None}


def test_lowmem_is_the_baseline_laptop_with_other_apps_open():
    assert sc.PROFILES["lowmem"]["mem"] == {"max": "8G", "cpus": "0-7", "filler_mb": 4096}
    assert not any("mem" in p for name, p in sc.PROFILES.items() if name != "lowmem")


def test_every_journey_is_built():
    from slop.lib.slow_chatter_drive import journeys
    assert journeys("all") == set(sc.JOURNEYS)
    assert journeys("emoji") == {"emoji"}


CLICKS = {"reply": 120.0, "quick_emoji": 80.5, "back": 210.2, "filter_pill": 95.0}


@pytest.mark.parametrize("freeze, want", [
    ({"clicks_ms": CLICKS, "type": {"chars": 3, "echo_ms": [10.0, 250.5, 30.0]}},
     {"click.local": 210.2, "type.max": 250.5}),
    ({"clicks_ms": {**CLICKS, "back": None}, "type": {"chars": 3, "echo_ms": [10.0, 30.0]}},
     {"click.local": None, "type.max": None}),
    ({"clicks_ms": {"reply": 50.0}, "type": {"chars": 0, "echo_ms": []}}, {"click.local": None, "type.max": None}),
    (None, {"click.local": None, "type.max": None})])
def test_results_of_maps_freeze(freeze, want):
    from slop.lib.slow_chatter_drive import results_of
    assert results_of({"freeze": freeze} if freeze else {}, {"freeze"}) == want


def test_results_of_maps_emoji():
    from slop.lib.slow_chatter_drive import results_of
    assert results_of({"emoji": {"open_ms": 140.2}}, {"emoji"}) == {"emoji.open": 140.2}
    assert results_of({}, {"emoji"}) == {"emoji.open": None}
