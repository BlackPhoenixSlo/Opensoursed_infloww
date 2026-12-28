#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import sqlite3  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402

import send_ops  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Message  # noqa: E402

AT = "2026-12-13 02:40:19.265"
SENT_AT = datetime(2026, 12, 13, 2, 40, 19)
IDS = iter(range(7_700_000_000_001, 7_800_000_000_000))


def _db(sql: str, args: tuple = ()):
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH))) as c, c:
        return c.execute(sql, args).fetchall()


def _op(aid: str, op: str, fan: int, *, at: str = AT, state: str = "uncertain", kind: str = "composer",
        upstream: str | None = None) -> None:
    _db("INSERT INTO send_ops (account, op_id, kind, target, digest, state, upstream_id, attempts, created_at,"
        " updated_at) VALUES (?,?,?,?,'d',?,?,1,?,?)", (aid, op, kind, str(fan), state, upstream, at, at))


async def _out(aid: str, fan: int, at: datetime = SENT_AT, **tags) -> int:
    mid = next(IDS)
    async with get_session() as s:
        s.add(Message(account_id=aid, fan_id=fan, message_id=mid, direction="out", body="hey", created_at=at,
                      **tags))
    return mid


def _row(aid: str, op: str):
    return _db("SELECT state, upstream_id, resolved_by FROM send_ops WHERE account=? AND op_id=?", (aid, op))[0]


PINNED = '{"request_id": "r"}'
send_ops.install(f"sqlite:///{_harness.DB_PATH}")


async def case_one_synced_untagged_outbound_resolves_sent_and_links_it():
    aid = "acc_heal_match"
    _op(aid, "op", 501)
    mid = await _out(aid, 501)
    await _out(aid, 501, SENT_AT + timedelta(minutes=5))
    await _out(aid, 501, SENT_AT - timedelta(seconds=1), automation_kind="funnel")
    assert send_ops.heal_landed() == 1
    assert _row(aid, "op") == ("resolved_sent", str(mid), "auto:synced-message"), _row(aid, "op")
    assert send_ops.heal_landed() == 0
    assert "501" not in send_ops.held_targets(aid)


async def case_a_result_that_is_not_json_stops_no_other_heal():
    aid = "acc_heal_result"
    for op, fan, result in (("null", 521, None), ("empty", 522, ""), ("broken", 523, "{"), ("pinned", 524, PINNED)):
        _op(aid, op, fan)
        _db("UPDATE send_ops SET result=? WHERE account=? AND op_id=?", (result, aid, op))
        await _out(aid, fan)
    assert send_ops.heal_landed() == 3
    assert [_row(aid, op)[0] for op in ("null", "empty", "broken", "pinned")] == ["resolved_sent"] * 3 + ["uncertain"]


async def case_two_candidates_stay_uncertain():
    aid = "acc_heal_two"
    _op(aid, "op", 502)
    await _out(aid, 502)
    await _out(aid, 502, SENT_AT + timedelta(seconds=3))
    send_ops.heal_landed()
    assert _row(aid, "op") == ("uncertain", None, None)


async def case_no_candidate_in_window_stays_uncertain():
    aid = "acc_heal_none"
    _op(aid, "op", 503)
    await _out(aid, 503, SENT_AT - timedelta(seconds=30))
    await _out(aid, 503, SENT_AT + timedelta(minutes=2))
    await _out(aid, 504, SENT_AT)
    await _out("acc_heal_other", 503, SENT_AT)
    send_ops.heal_landed()
    assert _row(aid, "op") == ("uncertain", None, None)


async def case_message_linked_to_another_op_stays_uncertain():
    aid = "acc_heal_linked"
    mid = await _out(aid, 505)
    _op(aid, "op", 505)
    _op(aid, "other", 505, at="2026-12-13 02:38:00.000", state="sent", kind="autoreply", upstream=str(mid))
    send_ops.heal_landed()
    assert _row(aid, "op") == ("uncertain", None, None)


async def case_human_resolved_first_is_untouched():
    aid = "acc_heal_human"
    _op(aid, "op", 506)
    await _out(aid, 506)
    assert send_ops.resolve(aid, "op", False, "user:owner", updated_at=AT)
    assert send_ops.heal_landed() == 0
    assert _row(aid, "op") == ("resolved_not_sent", None, "user:owner")


async def case_two_uncertain_ops_near_one_message_stay_uncertain():
    aid = "acc_heal_twin_ops"
    _op(aid, "a", 507)
    _op(aid, "b", 507, at="2026-12-13 02:40:31.521")
    await _out(aid, 507)
    send_ops.heal_landed()
    assert [_row(aid, "a"), _row(aid, "b")] == [("uncertain", None, None)] * 2


async def case_non_composer_op_is_left_for_a_person():
    aid = "acc_heal_kind"
    _op(aid, "op", 508, kind="scheduled_send")
    await _out(aid, 508)
    send_ops.heal_landed()
    assert _row(aid, "op") == ("uncertain", None, None)


async def case_reclaimed_op_heals_against_its_latest_claim_not_the_first():
    aid = "acc_heal_reclaim"
    _op(aid, "op", 509, state="refused")
    await _out(aid, 509)
    claim = send_ops.begin("onlyfans", aid, "op", "composer", "509", "d", ledger=True)
    assert isinstance(claim, send_ops.Claim), claim
    _db("UPDATE send_ops SET state='uncertain' WHERE account=? AND op_id=?", (aid, "op"))
    send_ops.heal_landed()
    assert _row(aid, "op") == ("uncertain", None, None), _row(aid, "op")
    (claimed,) = _db("SELECT claimed_at FROM send_ops WHERE account=? AND op_id=?", (aid, "op"))[0]
    mid = await _out(aid, 509, datetime.strptime(claimed, "%Y-%m-%d %H:%M:%S.%f") + timedelta(seconds=2))
    assert send_ops.heal_landed() == 1
    assert _row(aid, "op") == ("resolved_sent", str(mid), "auto:synced-message"), _row(aid, "op")


async def case_nearby_sent_op_without_upstream_id_blocks_heal():
    aid = "acc_heal_sent_noid"
    _op(aid, "op", 510)
    _op(aid, "other", 510, at="2026-12-13 02:40:25.000", state="sent", kind="autoreply")
    await _out(aid, 510)
    send_ops.heal_landed()
    assert _row(aid, "op") == ("uncertain", None, None), _row(aid, "op")


async def case_stuck_op_without_candidate_takes_no_write_lock():
    aid = "acc_heal_stuck"
    _op(aid, "op", 511)
    with contextlib.closing(sqlite3.connect(str(_harness.DB_PATH), isolation_level=None)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        try:
            assert send_ops.heal_landed() == 0
        finally:
            writer.execute("ROLLBACK")
    assert _row(aid, "op") == ("uncertain", None, None)


if __name__ == "__main__":
    _harness.run()
