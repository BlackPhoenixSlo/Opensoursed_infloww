#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import os  # noqa: E402
import random  # noqa: E402
import threading  # noqa: E402


import account_health  # noqa: E402
import proxies  # noqa: E402
import proxy_failover  # noqa: E402
import proxy_health  # noqa: E402
import proxy_health_decide  # noqa: E402
import proxy_probe  # noqa: E402
from _proxy_health_fixtures import (  # noqa: E402
    legacy_shared_proxies,
    DOWN_PROBES, _Events, _Lines, _Watch, _advance, _bad, _fail, _herd_guard, _on, _pool, _recently_bad,
    _spread_refusals)

D = len(DOWN_PROBES)


def case_failover_moves_pool_creators_after_the_failed_rechecks():
    a, b, c = _pool()
    switched: list[list[str]] = []
    proxies._switch_listeners.append(switched.append)
    try:
        with _Events() as ev, _Watch(*DOWN_PROBES, True, True, True) as w:
            _fail(a)
    finally:
        proxies._switch_listeners.remove(switched.append)
    assert w.probed.count(a) == D + 1 and sorted(w.probed[D:D + 2]) == sorted([b, c]), \
        f"confirm, the rechecks, each destination probed once, the recheck that passes: {w.probed}"
    assert _on(a) == [], "its Creators left it"
    assert sorted(_on(b) + _on(c)) == ["1", "2", "3", "4", "5", "6"]
    assert len(_on(b)) == 3 and len(_on(c)) == 3, "least-used: one each, not both onto one"
    assert switched == [["1", "4"]], f"one registry write moved both at once: {switched}"
    snap = proxy_health.snapshot(a)
    assert snap["failed_over"] == 2 and snap["state"] == "healthy", snap
    assert _on(a) == [], "back up: nobody is moved back (the recovered proxy is the standby)"
    moved_events = [e[1] for e in ev.seen if "down" not in e[1]]
    assert sorted(x["account_id"] for x in moved_events) == ["1", "1", "4", "4"], \
        f"the registry write, then a refresh once last_failover is stored: {ev.seen}"
    with _Watch():
        p, kept = proxy_health.assign_pool("7", random.Random(1))
    assert p["label"] != a and not kept, "recently bad: a new attach goes to a peer that answers"
    os.environ[proxy_health.AVOID_RECENT_BAD_ENV] = "0"
    try:
        with _Watch():
            proxies.unbind_pool("7")
            p, kept = proxy_health.assign_pool("7", random.Random(1))
    finally:
        os.environ.pop(proxy_health.AVOID_RECENT_BAD_ENV, None)
    assert p["label"] == a and not kept, "avoid off: the least-used recovered proxy"


def _idle_peers(n: int = 4) -> list[str]:
    labels = _pool(n)
    for x in labels[2:]:
        for aid in _on(x):
            proxies.unbind_account(x, aid)
    return labels


def case_failover_takes_the_fastest_fresh_idle_peer_then_spreads():
    a, b, c, d = _idle_peers()
    with _Watch(*DOWN_PROBES):
        proxy_health._keep_probe(proxies.get_by_label(c), {"ok": True, "ttfb_ms": 900})
        proxy_health._keep_probe(proxies.get_by_label(d), {"ok": True, "ttfb_ms": 200})
        assert proxy_health.fresh_ttfb(proxies.get_by_label(d)) == 200
        _fail(a)
    assert _on(d) == ["1"] and _on(c) == ["5"], f"fastest first, then least-used beats speed: {_on(c)} {_on(d)}"


def case_stale_or_failed_ttfb_falls_back_to_the_old_order():
    a, b, c, d = _idle_peers()
    seen = set()
    with _Watch():
        proxy_health._keep_probe(proxies.get_by_label(d), {"ok": True, "ttfb_ms": 200})
        _advance(proxy_health.TTFB_FRESH_S + 1)
        proxy_health._keep_probe(proxies.get_by_label(c),
                                 {"ok": False, "ttfb_ms": 150, "error": "proxy_probe_failed: x"})
        assert proxy_health.fresh_ttfb(proxies.get_by_label(d)) is None, "stale"
        assert proxy_health.fresh_ttfb(proxies.get_by_label(c)) is None, "failed probe"
        assert proxy_health.fresh_ttfb(proxies.get_by_label(b)) is None, "never probed"
        for seed in range(20):
            got, kept = proxies.assign_pool("7", bad=set(), dead=set(), due=set(), geo=proxy_health.last_geo,
                                            verify=lambda p: True, deactivated=frozenset(),
                                            speed=proxy_health.fresh_ttfb, rng=random.Random(seed))
            seen.add(got["label"])
            proxies.unbind_pool("7")
    assert seen == {c, d}, f"random over the idle peers as before: {seen}"


def _trace(label: str, geo: str) -> None:
    proxy_health._step_if_listed(proxies.get_by_label(label), trace={"ok": True, "geo": geo})


def case_failover_prefers_the_same_country():
    a, b, c = _pool()
    _trace(a, "HU")
    _trace(c, "HU")
    _trace(b, "DE")
    with _Watch(*DOWN_PROBES, True, True, True, geo={b: "DE"}):
        _fail(a)
    assert _on(c) == ["1", "3", "4", "6"] and _on(b) == ["2", "5"], "both went to the HU standby"


def case_failover_spreads_over_idle_peers_of_unknown_country():
    labels = _pool(6)
    a, known = labels[0], labels[4]
    for aid in ("2", "3", "4"):
        proxies.assign_account(a, aid)
    _trace(a, "HU")
    _trace(known, "HU")
    with _Watch(*DOWN_PROBES):
        _fail(a)
    loads = sorted(len(_on(x)) for x in labels)
    assert _on(a) == [] and loads == [0, 1, 1, 1, 1, 2], f"spread, not stacked on the one known HU peer: {loads}"
    assert all(_on(x) for x in labels[1:4]), "each idle unknown peer took one"


def case_failover_skips_a_peer_whose_probe_shows_another_country():
    a, b, c = _pool()
    for x in (b, c):
        for aid in _on(x):
            proxies.unbind_account(x, aid)
    _trace(a, "HU")
    with _Watch(*DOWN_PROBES, geo={b: "DE"}):
        _fail(a)
    assert _on(c) == ["1", "4"] and _on(b) == [], f"b's trace said DE: {_on(b)} {_on(c)}"
    assert proxy_health.last_geo(proxies.get_by_label(b)) == "DE"


def case_failover_prefers_the_first_tier_then_falls_back():
    a, b, c = _pool(tier_break=2)
    assert [proxies.get_by_label(x)["tier"] for x in (a, b, c)] == [0, 0, 1]
    for aid in ("3", "6"):
        proxies.unbind_account(c, aid)
    with _Watch(*DOWN_PROBES, True, True, True) as w:
        _fail(a)
    assert _on(b) == ["1", "2", "4", "5"] and _on(c) == [], f"tier 0 first, though c is idle: {_on(b)} {_on(c)}"
    assert c not in w.probed, f"tier 1 not probed while tier 0 answers: {w.probed}"
    a, b, c = _pool(tier_break=2)
    with _Watch(*DOWN_PROBES, dead={b}) as w:
        _fail(a)
    assert _on(c) == ["1", "3", "4", "6"] and _on(b) == ["2", "5"], "tier 0 dead: tier 1"
    assert w.probed.count(b) == 1, f"b probed once for the whole move: {w.probed}"


def case_failover_skips_a_destination_that_does_not_answer():
    a, b, c = _pool()
    with _Watch(*DOWN_PROBES, dead={b}) as w:
        _fail(a)
    assert _on(c) == ["1", "3", "4", "6"] and _on(b) == ["2", "5"], "both went to c; nobody onto b"
    assert w.probed.count(b) == 1, f"b probed once for the whole move: {w.probed}"
    assert b not in w.traced and proxy_health._state[b]["errors"] >= 1, (w.traced, proxy_health._state.get(b))
    snap = proxy_health.snapshot(b)
    assert snap["state"] == "suspect" and snap["errors"] == 1, f"b's failed probe counts: {snap}"


def case_failover_retried_after_no_destination_answered():
    a, b, c = _pool()
    os.environ[proxy_health.FLAP_PCT_ENV] = "0"
    try:
        with _Watch(*DOWN_PROBES, False, False, False, True, True) as w:
            _fail(a)
    finally:
        os.environ.pop(proxy_health.FLAP_PCT_ENV, None)
    assert _on(a) == [] and sorted(_on(b) + _on(c)) == ["1", "2", "3", "4", "5", "6"], (_on(a), w.probed)
    snap = proxy_health.snapshot(a)
    assert snap["failed_over"] == 2 and snap["state"] == "healthy", snap


def case_failover_skips_a_still_flapping_destination_until_its_window_drains():
    a, b, c = _pool()
    os.environ.pop(proxy_health.FLAP_PCT_ENV, None)
    _bad(a, due=True)
    with _Watch(False, False) as w:
        assert proxy_health._failover(a) == [] and sorted(w.probed) == sorted([b, c]), w.probed
        assert not proxy_health.herd_guarded(b) and not proxy_health.herd_guarded(c), "one refusal: no rate"
        for other in (b, c):
            _herd_guard(other)
        assert proxy_health.herd_guarded(b) and proxy_health.herd_guarded(c), "flapping: over half"
        assert proxy_health._failover(a) == [], "answering now, but herd-guarded: skipped"
        assert _on(a) == ["1", "4"] and len(w.probed) == 2, w.probed
        _advance(proxy_health.window_s() / 5 + 1)
        assert proxy_health.herd_guarded(b), "no recency rule: a quiet spell alone does not clear it"
        assert proxy_health._failover(a) == [] and len(w.probed) == 2, w.probed
        _advance(proxy_health.window_s())
        assert not proxy_health.herd_guarded(b) and not proxy_health.herd_guarded(c), "window drained"
        moved = proxy_health._failover(a)
    assert sorted(moved) == ["1", "4"] and _on(a) == [], (moved, _on(a))


def _flapping_due(label: str) -> None:
    _bad(label, due=True)
    proxy_health._state[label]["bad_reason"] = "flapping"


def case_failover_keeps_a_creator_moved_within_the_cooldown_then_moves_it_once_it_passed():
    a, b, c = _pool()
    _flapping_due(a)
    with _Lines() as lines, _Watch() as w:
        proxy_health.note_moves(["1"])
        _advance(proxy_health_decide.MOVE_COOLDOWN_S - 1)
        assert proxy_health._failover(a) == ["4"] and _on(a) == ["1"], _on(a)
        assert f"proxy {a}: 1 Creator(s) stay, moved too recently: ['1']" in lines, lines
        assert proxy_health.snapshot(a)["failed_over"] == 1
        _advance(proxy_health.window_s())
        assert not proxy_health.still_flapping(a), "the refusal window drained"
        assert proxy_health._failover(a) == ["1"] and _on(a) == [], (_on(a), w.probed)
        assert not proxy_health.still_flapping(a), "nobody left on it: the window decides again"
    assert proxy_health.snapshot(a)["failed_over"] == 2


def case_failover_with_every_creator_held_stamps_nothing():
    a, b, c = _pool()
    _flapping_due(a)
    with _Lines() as lines, _Watch() as w:
        proxy_health.note_moves(["1", "4"])
        assert proxy_health._failover(a) == [] and _on(a) == ["1", "4"]
    assert w.probed == [], f"nobody to move: no destination probed ({w.probed})"
    assert not any("nobody moved" in ln for ln in lines), lines
    assert any("stay, moved too recently" in ln for ln in lines), lines
    snap = proxy_health.snapshot(a)
    assert not snap.get("failed_over_at") and not snap.get("failed_over"), snap


def case_failover_off_a_dead_proxy_ignores_the_cooldown_not_the_hourly_cap():
    a, b, c = _pool()
    _flapping_due(a)
    with _Watch():
        proxy_health.note_moves(["1"])
        proxy_health.note_moves(["4"] * proxy_health_decide.MOVES_PER_HOUR)
        assert proxy_health._failover(a) == [], "flapping: the cooldown holds 1, the cap holds 4"
        _bad(a, due=True)
        assert proxy_health._failover(a) == ["1"], "dead: 1 moves despite the cooldown"
    assert _on(a) == ["4"], "the hourly cap still holds 4"


def case_rebalance_skips_a_held_mover():
    a, b, c, d = _pool(4)
    proxies.unbind_account(d, "4")
    with _Watch():
        proxy_health.note_moves(["5"])
        assert proxy_health.rebalance(since=proxy_health._now() + 1) == ("1", a, d)
    assert _on(a) == ["5"] and _on(d) == ["1"], (_on(a), _on(d))


def case_assign_pool_keeps_a_held_creator_on_its_due_proxy():
    a, b, c = _pool()
    proxy_health.verify_pick = lambda p, **_: True
    _flapping_due(a)
    with _Watch():
        proxy_health.note_moves(["1"])
        p, kept = proxy_health.assign_pool("1", random.Random(0))
        assert kept and p["label"] == a and "1" in _on(a), "held: stays on the due proxy"
        _advance(proxy_health_decide.MOVE_COOLDOWN_S)
        p, kept = proxy_health.assign_pool("1", random.Random(0))
        assert not kept and p["label"] in (b, c) and "1" not in _on(a), "cooldown passed: re-picked"
        assert "1" in proxy_health.held_ids(), "the re-pick counts as a move"


def case_failover_of_an_empty_or_a_live_custom_proxy_probes_nothing():
    a, b, c = _pool()
    proxies.upsert({"label": "mine", "scheme": "http", "host": "198.51.100.9", "port": 8080})
    proxies.assign_account("mine", "9")
    for aid in _on(a):
        proxies.unbind_pool(aid)
    with _Watch() as w:
        assert proxy_health._failover(a) == [] and proxy_health._failover("mine") == []
    assert w.probed == [], f"nobody to move: no destination probed ({w.probed})"
    assert not proxy_health.snapshot(a).get("failed_over_at"), "not applicable: nothing stamped"


def _custom(label: str, owner: str | None, *aids: str, **extra) -> str:
    n = sum(1 for p in proxies.load()["proxies"] if not proxies.is_pool(p))
    proxies.upsert({"label": label, "scheme": "http", "host": f"198.51.100.{20 + n}", "port": 8080,
                    "user_id": owner, **extra})
    for aid in aids:
        proxies.assign_account(label, aid)
    return label


def _custom_set() -> list[str]:
    pool = _pool()
    for x in pool:
        for aid in _on(x):
            proxies.unbind_account(x, aid)
    return pool


def case_failover_of_a_custom_proxy_moves_its_creators_to_the_owners_answering_proxy():
    pool = _custom_set()
    a = _custom("a-dead", "agency-a", "11", "12")
    a2 = _custom("a-spare", "agency-a")
    b = _custom("b-idle", "agency-b")
    shared = _custom("shared", None)
    with _Watch(*DOWN_PROBES) as w:
        _fail(a)
    assert _on(a) == [] and _on(a2) == ["11", "12"], f"moved within agency-a: {_on(a)} {_on(a2)}"
    assert all(_on(x) == [] for x in (*pool, b, shared)), "never the pool, agency-b or the shared proxy"
    assert set(w.probed) <= {a, a2}, f"only the owner's own proxies probed: {w.probed}"
    assert proxy_health.snapshot(a)["failed_over"] == 2


def case_custom_failover_leaves_a_deactivated_creator_off_the_owners_spare():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11", "12")
    a2 = _custom("a-spare", "agency-a")
    gate = account_health._writes_off
    account_health._writes_off = frozenset({"12"})
    try:
        with _Watch(*DOWN_PROBES):
            _fail(a)
    finally:
        account_health._writes_off = gate
    assert _on(a2) == ["11"] and _on(a) == ["12"], f"off Creator never moved onto a spare: {_on(a)} {_on(a2)}"


def case_custom_failover_with_no_other_answering_owner_proxy_moves_nobody():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11")
    _custom("b-idle", "agency-b")
    _bad(a, due=True)
    with _Watch() as w:
        assert proxy_health._failover(a) == [] and _on(a) == ["11"]
    assert w.probed == [], f"no candidate: nothing probed ({w.probed})"
    a2 = _custom("a-spare", "agency-a")
    with _Watch(dead={a2}):
        assert proxy_health._failover(a) == [] and _on(a) == ["11"] and _on(a2) == []


def case_custom_failover_never_crosses_owner_and_skips_a_session_bound_proxy():
    _custom_set()
    src = _custom("shared-dead", None, "11")
    _custom("agency-owned", "agency-a")
    legacy = _custom("legacy", None, assigned_session="s.json")
    _bad(src, due=True)
    with _Watch() as w:
        assert proxy_health._failover(src) == [] and _on(src) == ["11"]
    assert w.probed == [], f"shared source: no agency-owned or session-bound target ({w.probed})"
    spare = _custom("shared-spare", None)
    with _Watch():
        assert proxy_health._failover(src) == ["11"] and _on(spare) == ["11"] and _on(legacy) == []


def case_custom_failover_retries_onto_a_dead_marked_spare_when_nothing_else_answers():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")
    proxies.set_quality_marks({a2: "dead"})
    _bad(a, due=True)
    with _Watch() as w:
        assert proxy_health._failover(a) == ["11"] and _on(a2) == ["11"], _on(a)
    assert w.probed == [a2], w.probed


def case_custom_failover_cas_drops_a_target_that_changed_owner_while_probing():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")

    def verify(p):
        proxies.upsert({**proxies.get_by_label(a2), "user_id": "agency-b"})
        return True
    moved = proxy_failover.failover_pool(a, bad=set(), geo=proxy_health.last_geo, verify=verify, deactivated=frozenset())
    assert moved == {} and _on(a) == ["11"] and _on(a2) == [], f"re-checked under the lock: {moved}"


def case_custom_proxy_that_is_only_stalling_or_refusing_moves_nobody():
    _custom_set()
    a = _custom("a-slow", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")
    for stall in (True, False):
        _flapping_due(a)
        proxy_health._state[a]["stall_trip"] = stall
        with _Watch() as w:
            assert proxy_health._failover(a) == [] and _on(a) == ["11"] and _on(a2) == [], (stall, _on(a2))
        assert w.probed == [], f"not dead: nothing probed ({w.probed})"


def case_custom_failover_drops_the_move_when_the_source_answers_during_the_probe():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")
    _bad(a, due=True)

    def verify(p, **_):
        proxy_health.record(a, True)
        return True
    proxy_health.verify_pick = verify
    with _Watch():
        assert proxy_health._failover(a) == [] and _on(a) == ["11"] and _on(a2) == [], _on(a2)


def case_failover_drops_a_target_whose_endpoint_changed_while_probing():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")

    def verify(p):
        proxies.upsert({**proxies.get_by_label(a2), "host": "198.51.100.99"})
        return True
    moved = proxy_failover.failover_pool(a, bad=set(), geo=proxy_health.last_geo, verify=verify, deactivated=frozenset())
    assert moved == {} and _on(a) == ["11"] and _on(a2) == [], f"the probed endpoint is gone: {moved}"


def case_no_standby_nobody_moves_still_surfaced():
    a, b, c = _pool()
    for label in (b, c):
        proxy_health._state[label] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "down"}
    with _Events() as ev, _Watch(*DOWN_PROBES, True):
        _fail(a)
    assert _on(a) == ["1", "4"], "nobody moved: no healthy pool proxy existed"
    snap = proxy_health.snapshot(a)
    assert snap["failed_over"] == 0 and not snap.get("failed_over_at") and snap["state"] == "healthy", snap
    assert [e[1]["down"] for e in ev.seen] == [True, True, False, False], "surfaced down, then back up"


def case_assign_pool_skips_bad_and_moves_a_held_one_only_when_failover_is_due():
    a, b, c = _pool()
    proxy_health.verify_pick = lambda p, **_: True
    _bad(a)
    for seed in range(20):
        proxies.unbind_pool("7")
        assert proxy_health.assign_pool("7", random.Random(seed))[0]["label"] != a, "a bad pool proxy is never picked"
    p, kept = proxy_health.assign_pool("1", random.Random(0))
    assert kept and p["label"] == a and "1" in _on(a), "bad but not due: kept (a re-attach is no faster mover)"
    _bad(a, due=True)
    p, kept = proxy_health.assign_pool("1", random.Random(0))
    assert not kept and p["label"] in (b, c) and "1" not in _on(a), "due: re-picked off the bad one"
    _bad(b, due=True)
    _bad(c, due=True)
    p, kept = proxy_health.assign_pool("4", random.Random(0))
    assert kept and p["label"] == a, "all bad: a held pick is kept"


def case_assign_pool_prefers_the_first_tier_and_skips_a_flapping_proxy():
    a, b, c = _pool(tier_break=2)
    for aid in ("3", "6"):
        proxies.unbind_account(c, aid)
    os.environ.pop(proxy_health.FLAP_PCT_ENV, None)
    with _Watch() as w:
        for seed in range(8):
            proxies.unbind_pool("7")
            p, kept = proxy_health.assign_pool("7", random.Random(seed))
            assert not kept and p["label"] in (a, b), f"tier 0 first, though c is idle: {p['label']}"
        assert c not in w.probed, w.probed
        _spread_refusals(a, 16, 4, buckets=1)
        assert proxy_health.still_flapping(a) and a not in proxy_health.unusable_labels(proxy_health.bad_reasons()), "a blip: still usable"
        _advance(proxy_health.window_s())
        _herd_guard(a)
        assert proxy_health.herd_guarded(a) and not proxy_health.snapshot(a)["down"]
        w.probed.clear()
        for seed in range(8):
            proxies.unbind_pool("7")
            p, _ = proxy_health.assign_pool("7", random.Random(seed))
            assert p["label"] == b, f"never onto the flapping one: {p['label']}"
        assert a not in w.probed, w.probed
        _herd_guard(b)
        _bad(c)
        w.probed.clear()
        proxies.unbind_pool("7")
        p, kept = proxy_health.assign_pool("7", random.Random(0))
    assert not kept and proxies.get_for_account("7")["label"] == p["label"] and w.probed == [], (p, w.probed)
    assert p["label"] != c, "all unusable: a herd-guarded one before the dead one"


def case_assign_pool_never_binds_to_a_proxy_that_failed_its_probe():
    a, b, c = _pool()
    for seed in range(12):
        proxies.unbind_pool("7")
        with _Watch(False) as w:
            label = proxy_health.assign_pool("7", random.Random(seed))[0]["label"]
        assert label != w.probed[0] and label == w.probed[-1], f"passed over {w.probed[0]}: {w.probed} -> {label}"
        assert proxy_health.snapshot(w.probed[0])["errors"] >= 1, "the failed probe counts toward its state"
        proxy_health._state.clear()
    assert label in (a, b, c)


def case_assign_pool_unbound_and_no_pick_answers_binds_the_least_used_not_bad():
    a, b, c = _pool()
    proxies.unbind_pool("6")
    for seed in range(8):
        proxies.unbind_pool("7")
        proxy_health._state.clear()
        with _Watch(dead={a, b, c}) as w:
            p, kept = proxy_health.assign_pool("7", random.Random(seed))
        assert not kept and proxies.get_for_account("7")["label"] == p["label"], "bound and stored"
        assert len(w.probed) == proxies.ATTACH_PROBES, f"probes bounded: {w.probed}"
        untried = {a, b, c} - set(w.probed)
        assert p["label"] in untried, f"an untried pick before one that just failed: {w.probed} -> {p['label']}"
    proxy_health._state.clear()
    _bad(c)
    proxies.unbind_pool("7")
    with _Watch(dead={a, b}) as w:
        p, kept = proxy_health.assign_pool("7", random.Random(0))
    assert p["label"] in (a, b) and sorted(w.probed) == sorted([a, b]), "never the bad one"


def case_assign_pool_unbound_and_every_proxy_bad_binds_the_least_used():
    a, b, c = _pool()
    proxies.unbind_pool("6")
    for label in (a, b, c):
        _bad(label)
    for seed in range(8):
        proxies.unbind_pool("7")
        with _Watch() as w:
            p, kept = proxy_health.assign_pool("7", random.Random(seed))
        assert not kept and p["label"] == c, f"the least-used: {p['label']}"
        assert proxies.get_for_account("7")["label"] == c, "bound and stored"
        assert w.probed == [], f"no probe when every proxy is bad: {w.probed}"


def case_assign_pool_every_proxy_bad_binds_a_flapping_one_before_a_dead_one():
    a, b, c = _pool()
    for aid in ("1", "4"):
        proxies.unbind_account(a, aid)
    _bad(a)
    for label in (b, c):
        _bad(label)
        proxy_health._state[label]["bad_reason"] = "flapping"
    for seed in range(8):
        proxies.unbind_pool("7")
        with _Watch() as w:
            p, kept = proxy_health.assign_pool("7", random.Random(seed))
        assert not kept and p["label"] in (b, c), f"a flapping one, not the dead least-used: {p['label']}"
        assert w.probed == [], w.probed


def case_assign_pool_bound_on_a_due_proxy_and_no_pick_answers_stays():
    a, b, c = _pool()
    _bad(a, due=True)
    with _Watch(dead={b, c}) as w:
        p, kept = proxy_health.assign_pool("1", random.Random(0))
    assert kept and p["label"] == a and "1" in _on(a), "due but no destination answers: stays (no IP change)"
    assert len(w.probed) <= proxies.ATTACH_PROBES, w.probed


def case_assign_pool_loses_a_race_with_a_concurrent_failover():
    a, b, c = _pool()
    _bad(a, due=True)
    raced: list[str] = []

    def _verify(p, **_):
        other = b if p["label"] == c else c
        if not raced:
            proxy_failover.failover_pool(a, bad={a}, geo=lambda q: None,
                                  verify=lambda q: q["label"] == other, deactivated=frozenset())
            raced.append(other)
        return True
    proxy_health.verify_pick = _verify
    switched: list[list[str]] = []
    proxies._switch_listeners.append(switched.append)
    try:
        p, kept = proxy_health.assign_pool("1", random.Random(0))
    finally:
        proxies._switch_listeners.remove(switched.append)
    assert kept and p["label"] == raced[0], f"the failover's binding is kept: {p['label']} vs {raced}"
    assert "1" in _on(raced[0]) and "1" not in _on(a) and sum("1" in _on(x) for x in (a, b, c)) == 1
    assert sum("1" in ids for ids in switched) == 1, f"one move for Creator 1, not two: {switched}"
    proxies.unbind_pool("7")

    def _verify_bind(p, **_):
        if proxies.get_for_account("7") is None:
            proxies.assign_account(b, "7")
        return True
    proxy_health.verify_pick = _verify_bind
    p, kept = proxy_health.assign_pool("7", random.Random(0))
    assert kept and p["label"] == b and proxies.get_for_account("7")["label"] == b


def case_braked_creators_stay_on_recovered_proxy():
    a, _, _ = _pool()
    _flapping_due(a)
    with _Events(), _Watch():
        proxy_health.note_moves(_on(a))
        assert proxy_health._failover(a) == []
        proxy_health._watch(a)
        assert _on(a) == ["1", "4"]
        assert proxy_health.snapshot(a)["state"] == "healthy"


def case_attach_can_move_off_confirmed_down_proxy_at_cap():
    a, _, _ = _pool()
    with _Watch():
        with proxy_health._lock:
            proxy_health._state[a] = {"down": True, "bad_reason": "down", "rechecks_failed": 1}
        proxy_health.note_moves(["1"])
        proxy_health.note_moves(["1"])
        p, kept = proxy_health.assign_pool("1", random.Random(1))
        assert not kept and p["label"] != a


def case_offline_creators_do_not_count_as_stranded_or_stamp_moves():
    import account_health

    a, _, _ = _pool()
    _flapping_due(a)
    before = account_health._writes_off
    account_health._writes_off = frozenset({"1", "4"})
    try:
        with _Events(), _Watch():
            proxy_health.note_moves(["1"])
            proxy_health._failover(a)
            assert "4" not in proxy_health._moves
    finally:
        account_health._writes_off = before


class _OneThreadAtATimeOnFakeClock:
    def __init__(self):
        self.due: list[tuple[float, int, threading.Event]] = []
        self.back = threading.Semaphore(0)
        self.seq = 0

    def _park(self, at: float) -> threading.Event:
        go, self.seq = threading.Event(), self.seq + 1
        self.due.append((at, self.seq, go))
        return go

    def spawn(self, fn, name):
        go = self._park(proxy_health._now())

        def run():
            go.wait()
            try:
                fn()
            finally:
                self.back.release()
        threading.Thread(target=run, name=name, daemon=True).start()

    def sleep(self, s):
        go = self._park(proxy_health._now() + s)
        self.back.release()
        go.wait()

    def run_due(self):
        while ready := sorted(x for x in self.due if x[0] <= proxy_health._now()):
            self.due.remove(ready[0])
            ready[0][2].set()
            self.back.acquire()


def _replay_turns(window: float = 1800.0, hours: float = 6.0, tick: float = 20.0) -> tuple[float, list[str]]:
    a, b, c, d = _pool(4)
    for p in (a, b, c, d):
        for aid in _on(p):
            proxies.unbind_account(p, aid)
    proxies.assign_account(a, "1")
    for aid in ("2", "3"):
        proxies.assign_account(d, aid)
    turns = {a: 0, b: 1, c: 2}
    clocked = _OneThreadAtATimeOnFakeClock()
    with _Watch():
        start = proxy_health._now()
        proxy_health._spawn, proxy_health._sleep = clocked.spawn, clocked.sleep

        def refusing(label):
            return label in turns and ((proxy_health._now() - start) % (3 * window)) // window == turns[label]

        def probe_of(p, timeout_s=15):
            if refusing(p["label"]):
                return {"ok": False, "ttfb_ms": None, "refused": True,
                        "error": "proxy_probe_failed: CONNECT tunnel failed, response 403"}
            return {"ok": True, "ttfb_ms": 80, "error": None}
        proxy_probe.probe_of = probe_of
        sat = longest = 0.0
        path = [a]
        while proxy_health._now() - start < hours * 3600:
            for p in proxies.pool_entries():
                bad = refusing(p["label"])
                for aid in proxies.ids_on(p):
                    proxy_health.attempt_start(p["label"])
                    proxy_health.attempt_end(p["label"], bad, False, aid)
                    proxy_health.record(p["label"], not bad, "CONNECT tunnel failed, response 403" if bad else None)
            clocked.run_due()
            cur = proxies.get_for_account("1")["label"]
            if cur != path[-1]:
                path.append(cur)
            sat = sat + tick if refusing(cur) else 0.0
            longest = max(longest, sat)
            _advance(tick)
    return longest, path


def _refusing_due(label: str) -> None:
    _flapping_due(label)
    proxy_health._state[label]["probe"] = {"ok": False, "ttfb_ms": None, "error": "CONNECT tunnel failed, response 403"}


def case_failover_skips_a_sibling_that_recovered_from_its_own_refusals():
    a, b, c = _pool()
    for p in (a, b, c):
        for aid in _on(p):
            proxies.unbind_account(p, aid)
    proxies.assign_account(a, "1")
    proxies.assign_account(c, "2")
    with _Watch(*DOWN_PROBES, True, True):
        _fail(a)
        assert _on(b) == ["1"] and not proxy_health.snapshot(a)["down"], "A -> B (least used); A back up"
        assert proxy_health.recently_bad_labels() == {a}
        _advance(proxy_health.window_s() + 1)
        _bad(b, due=True)
        assert proxy_health._failover(b) == ["1"]
    assert _on(c) == ["1", "2"] and _on(a) == [], "B refuses: onto C, not back onto the idle but recently bad A"


def case_attach_reserves_a_probe_for_an_avoided_sibling():
    a, b, c, d = _pool(4)
    _bad(a, due=True)
    _recently_bad(d)
    with _Watch(dead={b, c}) as w:
        p, kept = proxy_health.assign_pool("1", random.Random(0))
    assert p["label"] == d and not kept
    assert len(w.probed) == 2 and w.probed[-1] == d


def case_failover_prefers_avoided_same_tier_over_fresh_other_tier():
    a, b, c = _pool(tier_break=2)
    _bad(a, due=True)
    _recently_bad(b)
    with _Watch() as w:
        moved = proxy_health._failover(a)
    assert moved and all(proxies.get_for_account(aid)["label"] == b for aid in moved)
    assert w.probed == [b]


def case_failover_with_every_sibling_recently_bad_still_moves():
    a, b, c = _pool()
    _recently_bad(b)
    _recently_bad(c)
    _bad(a, due=True)
    with _Watch():
        assert sorted(proxy_health._failover(a)) == ["1", "4"] and _on(a) == []


def case_attach_avoids_a_proxy_after_a_long_outage():
    a, _, _ = _pool()
    with _Watch():
        _bad(a)
        proxy_health._state[a]["bad_since"] = proxy_health._now()
        _advance(proxy_health_decide.AVOID_RECENT_BAD_S + 1)
        proxy_health.record(a, ok=True)
        assert proxy_health.recently_bad_labels() == {a}
        _advance(proxy_health_decide.AVOID_RECENT_BAD_S)
        assert proxy_health.recently_bad_labels() == frozenset()


def case_recently_bad_window_expires_and_turns_off():
    a, b, c = _pool()
    with _Watch():
        _recently_bad(b, proxy_health_decide.AVOID_RECENT_BAD_S - 1)
        _recently_bad(c, proxy_health_decide.AVOID_RECENT_BAD_S)
        _bad(a)
        assert proxy_health.recently_bad_labels() == {b}, "a still-down label is bad, not avoided; c aged out"
        os.environ[proxy_health.AVOID_RECENT_BAD_ENV] = "0"
        try:
            assert proxy_health.recently_bad_labels() == frozenset()
        finally:
            os.environ.pop(proxy_health.AVOID_RECENT_BAD_ENV, None)


def case_capped_creator_escapes_a_refusing_source_once_an_hour():
    a, b, c = _pool()
    _refusing_due(a)
    proxy_health._state[a]["stall_trip"] = True
    with _Watch():
        proxy_health.note_moves(["1"] * proxy_health_decide.MOVES_PER_HOUR)
        assert proxy_health._failover(a) == ["4"], "a stall trip is not a refusal: the hourly cap holds 1"
        proxy_health._state[a]["stall_trip"] = False
        assert proxy_health._failover(a) == ["1"] and _on(a) == [], "refusing: 1 escapes past the cap"
        dest = proxies.get_for_account("1")["label"]
        _refusing_due(dest)
        proxy_health._failover(dest)
        assert "1" in _on(dest), "one escape per rolling hour: held on the next refusal"
        _flapping_due(dest)
        proxy_health._state[dest]["probe"] = {"ok": True, "ttfb_ms": 80, "error": None}
        assert "1" in proxy_health.held_ids(refusing=proxy_health._refusing(dest)), "no fresh refusal: caps hold"


def case_total_outage_moves_nobody_and_consumes_no_cap():
    a, b, c = _pool()
    _refusing_due(a)
    with _Watch(dead={b, c}):
        proxy_health.note_moves(["1"] * proxy_health_decide.MOVES_PER_HOUR)
        assert "1" not in proxy_health.held_ids(refusing=True)
        assert proxy_health._failover(a) == [] and _on(a) == ["1", "4"]
    assert len(proxy_health._moves["1"]) == proxy_health_decide.MOVES_PER_HOUR and "4" not in proxy_health._moves


def case_rebalance_runs_but_never_targets_a_recently_bad_label():
    a, b, c, d = _pool(4)
    proxies.unbind_account(c, "3")
    proxies.unbind_account(d, "4")
    _recently_bad(d)
    with _Watch():
        for seed in range(6):
            random.seed(seed)
            moved = proxy_health.rebalance(since=proxy_health._now() + 1)
            assert moved and moved[2] == c, f"the idle, not recently bad peer: {moved}"
            proxies.assign_account(moved[1], moved[0])
            proxies.unbind_account(c, moved[0])
            proxy_health._moves.clear()
        _recently_bad(c)
        assert proxy_health.rebalance(since=proxy_health._now() + 1) is None
    assert _on(c) == [] and _on(d) == []


def case_creator_does_not_sit_on_siblings_that_take_turns_refusing():
    for seed in range(3):
        random.seed(seed)
        longest, path = _replay_turns()
        assert longest <= 25 * 60, f"sat {longest / 60:.0f} min on a refusing proxy; path {path}"
        assert len(path) - 1 <= 4, f"{len(path) - 1} moves in 6 h: {path}"


def case_custom_proxy_flapping_with_failed_outage_probes_fails_over():
    _custom_set()
    a = _custom("a-dying", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")
    proxy_health._state[a] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "flapping"}
    with _Watch(*(False,) * proxy_health_decide.FAILOVER_AFTER_RECHECKS, True, True):
        proxy_health._watch(a)
    assert _on(a) == [] and _on(a2) == ["11"], (_on(a), _on(a2))


def case_a_recheck_answer_that_drains_the_flap_window_recovers_instead_of_failing_over():
    a, *_ = _pool()
    with _Watch(True):
        _spread_refusals(a, 19, 1)
        proxy_health._state[a] = {**proxy_health_decide.blank(), "down": True, "bad_reason": "flapping"}
        proxy_health._probed_step(a, lambda ok: proxy_health_decide.RecheckResult(
            proxy_health._now(), ok, *proxy_health._held(a)))
    assert not proxy_health._state[a]["down"] and _on(a) == ["1", "4"], (proxy_health._state[a], _on(a))


def case_failover_holds_when_the_source_endpoint_changed_while_probing():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11")
    a2 = _custom("a-spare", "agency-a")

    def verify(p):
        proxies.upsert({**proxies.get_by_label(a), "port": 8181})
        return True
    moved = proxy_failover.failover_pool(a, bad=set(), geo=proxy_health.last_geo, verify=verify, deactivated=frozenset())
    assert moved is None and _on(a) == ["11"] and _on(a2) == [], f"the source was edited: {moved}"


def case_failover_stops_probing_destinations_past_its_deadline():
    _custom_set()
    a = _custom("a-dead", "agency-a", "11")
    spares = [_custom(f"a-spare-{i}", "agency-a") for i in range(4)]
    _bad(a, due=True)
    clock = [0.0]
    real = proxy_health._monotonic
    proxy_health._monotonic = lambda: clock[0]
    probed: list[str] = []

    def verify(p, **_):
        probed.append(p["label"])
        clock[0] += proxy_health.FAILOVER_DEADLINE_S
        return False
    proxy_health.verify_pick = verify
    try:
        with _Watch():
            assert proxy_health._failover(a) == [] and _on(a) == ["11"]
    finally:
        proxy_health._monotonic = real
    assert len(probed) == 1 and all(_on(x) == [] for x in spares), probed


def case_custom_failover_does_not_block_pool_rebalance():
    a, b, c, d = _pool(4)
    proxies.unbind_account(c, "3")
    proxies.unbind_account(d, "4")
    cust = _custom("a-dead", "agency-a")
    with _Watch():
        proxy_health._state[cust] = {**proxy_health_decide.blank(), "failed_over_at": proxy_health._now() + 5}
        assert proxy_health.rebalance(since=proxy_health._now() + 1) is not None
        proxy_health._state[a] = {**proxy_health_decide.blank(), "failed_over_at": proxy_health._now() + 5}
        assert proxy_health.rebalance(since=proxy_health._now() + 1) is None


def case_session_sync_does_not_bind_a_creator_back_to_its_failed_proxy():
    _custom_set()
    src = _custom("legacy-dead", None)
    proxies.upsert({**proxies.get_by_label(src), "assigned_session": "s.json"})
    assert proxies.migrate_legacy_assignments({"s.json": "11"}) == 1 and _on(src) == ["11"]
    spare = _custom("shared-spare", None)
    _bad(src, due=True)
    with _Watch():
        assert proxy_health._failover(src) == ["11"]
    assert proxies.migrate_legacy_assignments({"s.json": "11"}) == 0
    assert _on(src) == [] and _on(spare) == ["11"], (_on(src), _on(spare))


if __name__ == "__main__":
    with legacy_shared_proxies():
        _harness.run()
