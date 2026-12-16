#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import os  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from unittest.mock import patch  # noqa: E402

from hypothesis import HealthCheck, given, settings, strategies as st  # noqa: E402

import badge_reads_decide as brd  # noqa: E402
import badge_watch  # noqa: E402
import of_reads  # noqa: E402
import read_flip  # noqa: E402
import unread_total_decide as utd  # noqa: E402
import watch_decide  # noqa: E402

settings.register_profile(
    "npt_ci",
    max_examples=50,
    derandomize=True,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.register_profile(
    "deep",
    max_examples=500,
    derandomize=False,
    database=None,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "npt_ci"))


def _iso_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def case_52b3f10378_peek_sends_int64_max_and_pinned_always_peeks():
    class _StubReads(of_reads.ReadsMixin):
        def __init__(self):
            self.account_id = "acc-1"
            self.calls: list[tuple[str, dict]] = []

        def get_json(self, url, params=None):
            self.calls.append((url, dict(params or {})))
            return {"list": []}

    @given(
        chat_id=st.integers(min_value=1, max_value=10**9),
        limit=st.integers(min_value=1, max_value=100),
        bad_order=st.sampled_from(["asc", "ASC", "oldest", ""]),
    )
    def prop(chat_id, limit, bad_order):
        client = _StubReads()
        unpeeked: list = []
        with patch.object(of_reads, "API_BASE", "https://onlyfans.com/api2/v2", create=True), \
                patch.object(badge_watch, "note_unpeeked", side_effect=lambda *a: unpeeked.append(a)):
            client.get_messages(chat_id, limit=limit, order="desc", peek=True)
            assert client.calls[-1][1]["id"] == of_reads.PEEK_CURSOR == 9223372036854775807
            assert unpeeked == []

            client.get_pinned_messages(chat_id, limit=limit)
            assert client.calls[-1][1]["id"] == of_reads.PEEK_CURSOR
            assert client.calls[-1][1]["filter"] == "pinned"

            try:
                client.get_messages(chat_id, limit=limit, order=bad_order, peek=True)
            except ValueError:
                pass
            else:
                raise AssertionError("expected ValueError for non-desc peek")

    prop()


def case_8766519fcb_waiting_since_skips_muted_chats():
    @given(
        muted_fans=st.lists(st.integers(min_value=1, max_value=500), min_size=1, max_size=5, unique=True),
        muted_ts=st.integers(min_value=1_700_000_000_000, max_value=1_750_000_000_000),
        live_fan=st.integers(min_value=501, max_value=1000),
        delta_ms=st.integers(min_value=1000, max_value=10_000_000),
        include_live=st.booleans(),
    )
    def prop(muted_fans, muted_ts, live_fan, delta_ms, include_live):
        muted_ts_sec = (muted_ts // 1000) * 1000
        live_ts_sec = muted_ts_sec + (delta_ms // 1000) * 1000
        rows = [
            {
                "withUser": {"id": fid},
                "hasUnread": True,
                "unreadMessagesCount": 2,
                "isMutedNotifications": True,
                "lastMessage": {"createdAt": _iso_ms(muted_ts_sec)},
            }
            for fid in muted_fans
        ]
        if include_live:
            rows.append({
                "withUser": {"id": live_fan},
                "hasUnread": True,
                "unreadMessagesCount": 1,
                "isMutedNotifications": False,
                "lastMessage": {"createdAt": _iso_ms(live_ts_sec)},
            })
        got = watch_decide.waiting_since(rows, None, None, set())
        if include_live:
            assert got == live_ts_sec
        else:
            assert got is None

    prop()


def case_128ef3b09a_of_counts_includes_restricted_muted_reason():
    @given(
        unread_count=st.integers(min_value=1, max_value=50),
        reason=st.sampled_from(["muted", "only_friends", "blocked", "deleted", "banned", "", None]),
        notif_muted=st.booleans(),
    )
    def prop(unread_count, reason, notif_muted):
        row = {
            "hasUnread": True,
            "unreadMessagesCount": unread_count,
            "isMutedNotifications": notif_muted,
            "canSendMessage": False,
            "canNotSendReason": reason,
        }
        expected = (not notif_muted) and (reason in ("only_friends", "muted"))
        assert utd.of_counts(row) is expected

    prop()


def case_56e31afdf0_is_stale_compares_seen_only():
    @given(
        at=st.one_of(st.none(), st.integers(min_value=1, max_value=10**9)),
        seen=st.one_of(st.none(), st.integers(min_value=1, max_value=10**9)),
        asked_at=st.integers(min_value=1, max_value=10**9),
    )
    def prop(at, seen, asked_at):
        s = utd.State(n=5, at=at, seen=seen)
        expected = seen is not None and asked_at < seen
        assert utd.is_stale(s, asked_at) is expected

    prop()


def case_af3956ad2f_dm_before_mark_all_cutoff_moves_nothing():
    @given(
        n=st.integers(min_value=0, max_value=50),
        cut=st.integers(min_value=1000, max_value=10**9),
        lag=st.integers(min_value=0, max_value=1000),
        late_now=st.integers(min_value=1, max_value=10000),
        fan=st.integers(min_value=1, max_value=10**6),
        prior=st.sampled_from([utd.READ, utd.UNREAD, utd.UNKNOWN]),
    )
    def prop(n, cut, lag, late_now, fan, prior):
        state = utd.State(n=n, at=cut - 1, seen=cut, cut=cut)
        dm = utd.DmIn(fan=fan, prior=prior, at=cut - lag)
        nxt = utd.adjust(state, dm, cut + late_now)
        assert nxt == state

    prop()


def case_5d565cd0ad_one_asked_at_watermark_for_counter_and_counterless():
    @given(
        n=st.integers(min_value=0, max_value=100),
        old_at=st.integers(min_value=1000, max_value=10**8),
        gap=st.integers(min_value=1, max_value=10**6),
        observed=st.integers(min_value=0, max_value=100),
    )
    def prop(n, old_at, gap, observed):
        new_at = old_at + gap
        s1 = utd.unconfirmed(utd.State(n=n, at=old_at, seen=old_at), new_at)
        assert s1.n is None and s1.seen == new_at
        s2, actions = utd.reconcile(s1, observed, old_at, new_at + 10)
        assert s2 == s1 and actions == ()

        s3, _ = utd.reconcile(utd.State(), observed, new_at, new_at + 10)
        s4 = utd.unconfirmed(s3, old_at)
        assert s4 == s3 and s4.n == observed

    prop()


def case_cbac85e7c8_row_unread_on_flag_or_positive_count():
    @given(
        has_unread=st.booleans(),
        count=st.integers(min_value=0, max_value=20),
        fan=st.integers(min_value=1, max_value=10**6),
    )
    def prop(has_unread, count, fan):
        row = {"withUser": {"id": fan}, "hasUnread": has_unread, "unreadMessagesCount": count}
        expected = has_unread or count > 0
        assert utd._row_unread(row) is expected
        assert utd.prior_of(utd.State(), fan, row) == (utd.UNREAD if expected else utd.READ)

    prop()


def case_93e0ffaaff_older_flip_never_beats_newer_dm():
    @given(
        fan=st.integers(min_value=1, max_value=10**6),
        n=st.integers(min_value=1, max_value=50),
        flip_at=st.integers(min_value=1000, max_value=10**8),
        gap=st.integers(min_value=1, max_value=10**5),
    )
    def prop(fan, n, flip_at, gap):
        dm_at = flip_at + gap
        s0 = utd.State(n=n, at=flip_at - 10, seen=flip_at - 10)
        s1 = utd.adjust(s0, utd.DmIn(fan=fan, prior=utd.READ, at=dm_at), dm_at + 5)
        assert s1.rec[fan] == (True, dm_at)
        s2 = utd.adjust(s1, utd.ReadFlip(fan=fan, unread=0, at=flip_at, prior=utd.UNREAD), dm_at + 10)
        assert s2 == s1

    prop()


def case_23b325a3da_refresh_rows_updates_only_newer_entries():
    @given(
        held_fan=st.integers(min_value=1, max_value=500),
        other_fan=st.integers(min_value=501, max_value=1000),
        stamp=st.integers(min_value=10_000, max_value=10**8),
        delta=st.integers(min_value=-5000, max_value=5000),
    )
    def prop(held_fan, other_fan, stamp, delta):
        old_row = {"withUser": {"id": held_fan}, "hasUnread": True, "canSendMessage": True}
        fresh_held = {"withUser": {"id": held_fan}, "hasUnread": True, "canSendMessage": False, "canNotSendReason": "muted"}
        fresh_other = {"withUser": {"id": other_fan}, "hasUnread": True, "canSendMessage": True}
        s = brd.UnreadSet(at=stamp, entries={held_fan: (old_row, stamp)})
        as_of = stamp + delta
        out = brd.refresh_rows(s, [fresh_held, fresh_other], as_of)
        assert other_fan not in out.entries
        if brd.newer_than_ask(as_of, stamp):
            assert out.entries[held_fan][0] is fresh_held
            assert brd.restricted_unread(out, set()).n == 1
        else:
            assert out.entries[held_fan][0] is old_row
            assert brd.restricted_unread(out, set()).n == 0

    prop()


def case_532d5f7c29_acked_fans_only_for_partial_mark_all():
    @given(
        partial=st.booleans(),
        good_ids=st.lists(st.integers(min_value=1, max_value=10**8), max_size=6),
        junk=st.lists(st.sampled_from(["abc", "", None, "12x"]), max_size=3),
    )
    def prop(partial, good_ids, junk):
        mixed = [str(i) if idx % 2 == 0 else i for idx, i in enumerate(good_ids)] + list(junk)
        res = {"partial": partial, "acked_fan_ids": mixed}
        got = read_flip.acked_fans(res)
        if not partial:
            assert got is None
        else:
            assert got == good_ids

    prop()


_harness.run()
