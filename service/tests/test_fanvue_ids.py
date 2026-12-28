#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import sys  # noqa: E402
from unittest.mock import patch  # noqa: E402

sys.path.insert(0, str(_harness._REPO_ROOT / "fanvue"))

import fanvue_ids  # noqa: E402

A = "00000000-0000-4000-8000-00000000000a"
B = "00000000-0000-4000-8000-00000000000b"
T = 1764547200123


def _u(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012x}"


def case_message_page_with_tied_times_orders_by_send_time_then_uuid():
    page = [(_u(0x3b), T), (_u(0x3a), T), (_u(0x3c), T - 5), (_u(0x3d), T)]
    got = fanvue_ids.message_aliases(A, page)
    assert got == [1764547200123501, 1764547200123500, 1764547200118500, 1764547200123502], got
    assert all(1.5e15 <= a < 5e15 for a in got)
    assert [fanvue_ids.sent_ms(a) for a in got] == [ms for _, ms in page]
    assert fanvue_ids.to_alias(A, "message", _u(0x3b), sent_at_ms=T) == 1764547200123501
    assert fanvue_ids.to_uuid(A, "message", 1764547200123501) == _u(0x3b)


def case_same_ms_message_first_seen_on_an_older_page_sorts_below_the_seen_ones():
    ms = T + 50
    a, b, c, d, e = (_u(n) for n in (0x4a, 0x4b, 0x4c, 0x4d, 0x4e))
    alias_c, alias_d = fanvue_ids.message_aliases(A, [(c, ms), (d, ms)])
    older = fanvue_ids.message_aliases(A, [(a, ms), (b, ms), (c, ms)], older=True)
    assert older == [1764547200173498, 1764547200173499, alias_c], older
    assert [x for x in older if x < alias_c] == older[:2]
    alias_e = fanvue_ids.message_aliases(A, [(e, ms)])[0]
    assert alias_e > max(older + [alias_d]), (alias_e, alias_d)
    fanvue_ids.clear_cache()
    assert fanvue_ids.to_alias(A, "message", c) == alias_c
    try:
        fanvue_ids.to_alias(A, "message", _u(0x4f))
    except ValueError:
        pass
    else:
        raise AssertionError("a new message alias was made without its send time")


def case_full_message_bucket_raises_and_never_spills_into_the_next_ms():
    ms, base = T + 70, (T + 70) * 1000
    down = fanvue_ids.message_aliases(A, [(_u(0x5000 + n), ms) for n in range(501)], older=True)
    assert down == list(range(base, base + 501)), (down[0], down[-1])
    up = fanvue_ids.message_aliases(A, [(_u(0x6000 + n), ms) for n in range(499)])
    assert up == list(range(base + 501, base + 1000)), (up[0], up[-1])
    for older in (True, False):
        try:
            fanvue_ids.message_aliases(A, [(_u(0x7000), ms)], older=older)
        except ValueError:
            pass
        else:
            raise AssertionError(f"full bucket allocated (older={older})")
    assert fanvue_ids.message_aliases(A, [(_u(0x7000), ms + 1)]) == [base + 1500]


@patch.object(fanvue_ids, "_clock", lambda: 0)
def case_non_message_kinds_share_one_counter_per_creator():
    c, d = _u(0xc1), _u(0xd1)
    fan = fanvue_ids.to_alias(c, "fan", _u(0x101))
    media = fanvue_ids.to_alias(c, "media", _u(0x102))
    fan2 = fanvue_ids.to_alias(c, "fan", _u(0x103))
    user = fanvue_ids.to_alias(c, "user", _u(0x105))
    assert (fan, media, fan2, user) == (100_000_000_000_000, 100_000_000_000_001, 100_000_000_000_002,
                                        100_000_000_000_003)
    assert fanvue_ids.to_uuid(c, "user", user) == _u(0x105)
    assert fanvue_ids.to_alias(d, "post", _u(0x104)) == 100_000_000_000_000
    assert fanvue_ids.to_uuid(c, "media", media) == _u(0x102)
    assert fanvue_ids.to_uuid(d, "post", 100_000_000_000_000) == _u(0x104)


def case_a_creator_with_counter_aliases_counts_on_from_her_top_whatever_the_clock_says():
    c = _u(0xc7)
    with patch.object(fanvue_ids, "_clock", lambda: 1_800_000_000.9):
        first = fanvue_ids.to_alias(c, "fan", _u(0x171))
    assert first == 101_800_000_000_000, first
    for n, now in enumerate((0, 1_700_000_000, 1_900_000_000), 1):
        with patch.object(fanvue_ids, "_clock", lambda: now):
            assert fanvue_ids.to_alias(c, "post", _u(0x171 + n)) == first + n
    year_9999 = 253_402_300_799
    with patch.object(fanvue_ids, "_clock", lambda: year_9999):
        last = fanvue_ids.to_alias(_u(0xc8), "fan", _u(0x171))
    assert first < last < min(fanvue_ids.COUNTER_HI, 2 ** 53), last


def case_unknown_and_wrong_kind_alias_raise():
    fan = fanvue_ids.to_alias(A, "fan", _u(0x201))
    msg = fanvue_ids.to_alias(A, "message", _u(0x202), sent_at_ms=T + 7)
    for kind, alias in (("fan", 999_999_999_999_999), ("message", 1764547200999000),
                        ("media", fan), ("fan", msg), ("fan", fan + 10**9)):
        for cached in (True, False):
            if not cached:
                fanvue_ids.clear_cache()
            try:
                fanvue_ids.to_uuid(A, kind, alias)
            except fanvue_ids.UnknownAlias as exc:
                assert isinstance(exc, LookupError)
            else:
                raise AssertionError(f"{kind} {alias} resolved")
    try:
        fanvue_ids.to_uuid(B, "fan", fan)
    except fanvue_ids.UnknownAlias:
        pass
    else:
        raise AssertionError("another Creator's alias resolved")


def case_same_uuid_twice_is_the_same_alias_after_a_cache_clear():
    fan = fanvue_ids.to_alias(A, "fan", _u(0x301))
    msg = fanvue_ids.to_alias(A, "message", _u(0x302), sent_at_ms=T + 9)
    assert fanvue_ids.to_alias(A, "fan", _u(0x301)) == fan
    fanvue_ids.clear_cache()
    assert fanvue_ids.to_alias(A, "fan", _u(0x301)) == fan
    assert fanvue_ids.to_alias(A, "message", _u(0x302)) == msg == 1764547200132500
    fanvue_ids.clear_cache()
    assert fanvue_ids.to_uuid(A, "fan", fan) == _u(0x301)
    assert fanvue_ids.to_uuid(A, "message", msg) == _u(0x302)
    assert fanvue_ids.to_alias(A, "fan", _u(0x301).upper()) == fan


def case_opaque_keys_round_trip_and_only_uuid_kinds_are_lowercased():
    slug = fanvue_ids.to_alias(A, "list", "spent_more_than_50")
    folder = fanvue_ids.to_alias(A, "vault_folder", "Beach Shoot")
    assert fanvue_ids.to_uuid(A, "list", slug) == "spent_more_than_50"
    assert fanvue_ids.to_uuid(A, "vault_folder", folder) == "Beach Shoot"
    assert fanvue_ids.to_alias(A, "vault_folder", "beach shoot") != folder
    upper = "ABCDEF01-2345-4678-89AB-CDEF01234567"
    alias = fanvue_ids.to_alias(A, "fan", upper)
    assert fanvue_ids.to_uuid(A, "fan", alias) == upper.lower()
    named = fanvue_ids.to_alias(A, "vault_folder", upper)
    fanvue_ids.clear_cache()
    assert fanvue_ids.to_uuid(A, "vault_folder", named) == upper
    lower = fanvue_ids.to_alias(A, "vault_folder", upper.lower())
    assert lower != named
    assert fanvue_ids.to_uuid(A, "vault_folder", lower) == upper.lower()


def _rows() -> int:
    import sqlalchemy as sa

    with fanvue_ids._db().connect() as con:
        return con.execute(sa.select(sa.func.count()).select_from(fanvue_ids._T)).scalar()


def case_lookup_answers_known_aliases_and_never_allocates():
    d = "00000000-0000-4000-8000-00000000000d"
    msg = fanvue_ids.to_alias(d, "message", _u(0x801), sent_at_ms=T + 11)
    post = fanvue_ids.to_alias(d, "post", _u(0x802))
    fan = fanvue_ids.to_alias(d, "fan", _u(0x803))
    before = _rows()
    for cached in (True, False):
        if not cached:
            fanvue_ids.clear_cache()
        assert fanvue_ids.lookup(d, "message", _u(0x801)) == msg
        assert fanvue_ids.lookup(d, "post", _u(0x802)) == post
        assert fanvue_ids.lookup(d, "fan", _u(0x803).upper()) == fan
        assert fanvue_ids.lookup(d, "message", _u(0x804)) is None
        assert fanvue_ids.lookup(d, "post", _u(0x801)) is None
        assert fanvue_ids.lookup(A, "fan", _u(0x803)) is None
    fanvue_ids.clear_cache()
    with fanvue_ids._write_lock_before_read():
        assert fanvue_ids.lookup(d, "post", _u(0x802)) == post
        assert fanvue_ids.lookup(d, "message", _u(0x804)) is None
    assert _rows() == before
    assert fanvue_ids.to_alias(d, "message", _u(0x801)) == msg
    assert fanvue_ids.to_uuid(d, "fan", fan) == _u(0x803)


def case_two_processes_allocating_for_one_creator_never_pick_the_same_alias():
    import subprocess

    c = "00000000-0000-4000-8000-00000000000c"
    script = (
        "import sys, time; sys.path[:0] = [sys.argv[1], sys.argv[2]]\n"
        "import fanvue_ids\n"
        "while time.time() < float(sys.argv[4]): pass\n"
        "for n in range(40): fanvue_ids.to_alias(sys.argv[5], sys.argv[3], f'{sys.argv[3]}-{n}')\n"
    )
    start = __import__("time").time() + 1.5
    root = _harness._REPO_ROOT
    procs = [subprocess.Popen([sys.executable, "-c", script, str(root / "service"), str(root / "fanvue"), kind,
                               str(start), c], stderr=subprocess.PIPE, text=True) for kind in ("fan", "post")]
    errs = [p.communicate(timeout=60)[1] for p in procs]
    assert [p.returncode for p in procs] == [0, 0], errs
    fanvue_ids.clear_cache()
    got = {fanvue_ids.to_alias(c, k, f"{k}-{n}") for k in ("fan", "post") for n in range(40)}
    assert len(got) == 80, len(got)


if __name__ == "__main__":
    _harness.run()
