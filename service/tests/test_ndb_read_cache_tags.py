#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import inspect  # noqa: E402
import re  # noqa: E402
from datetime import datetime  # noqa: E402
from types import SimpleNamespace  # noqa: E402

from sqlalchemy.orm import make_transient_to_detached  # noqa: E402
from sqlalchemy.sql import visitors  # noqa: E402

import fans  # noqa: E402
import msg_stats  # noqa: E402
import push_fan_names  # noqa: E402
import read_cache  # noqa: E402
import transactions  # noqa: E402
import tx_rollup  # noqa: E402
import vault  # noqa: E402
from db.models import ClockEvent, Fan, Message  # noqa: E402

AT = datetime(2026, 6, 1, 12, 0, 0)


def _src_cols(fn, model: str) -> set[str]:
    return set(re.findall(rf"\b{model}\.(\w+)\b", inspect.getsource(fn))) - {"c"}


def case_tx_credit_tag_tracks_trigger_columns():
    assert read_cache._MSG_TX_COLS == frozenset(tx_rollup._MSG_COLS), (read_cache._MSG_TX_COLS, tx_rollup._MSG_COLS)
    gate = tx_rollup._msg_affects_tx("R")
    assert gate.startswith("((R.sent_by_employee_id IS NOT NULL OR R.automation_kind IS NOT NULL) AND ("), gate
    assert set(re.findall(r"\bR\.(\w+)", gate)) <= read_cache._MSG_TX_COLS, gate


def case_chatter_send_tag_covers_msg_stats_predicate():
    orig = msg_stats.automation_id

    async def _auto():
        return 1
    msg_stats.automation_id = _auto
    try:
        clauses = asyncio.run(msg_stats.chatter_sends())
    finally:
        msg_stats.automation_id = orig
    cols = {c.name for cl in clauses for c in visitors.iterate(cl) if getattr(c, "table", None) is Message.__table__}
    assert cols == {"direction", "sent_by_employee_id", "mass_run_id", "automation_kind"}, cols
    assert cols <= read_cache._MSG_CHATTER_COLS, cols


def case_identity_and_mass_tags_cover_their_readers():
    assert _src_cols(fans.load_fan_identities, "Fan") <= read_cache._FAN_ID_COLS
    assert _src_cols(push_fan_names.warm, "Fan") <= read_cache._FAN_ID_COLS
    assert _src_cols(push_fan_names._fetch_one, "Fan") <= read_cache._FAN_ID_COLS
    assert _src_cols(transactions.top_tippers, "Fan") <= read_cache._FAN_ID_COLS
    assert _src_cols(vault.vault_media_stats, "Message") <= read_cache._MSG_MASS_COLS


def _orm_tags(new=(), dirty=()) -> tuple[set[str], set[str]]:
    sess = SimpleNamespace(new=list(new), dirty=list(dirty), deleted=[], info={})
    read_cache._on_after_flush(sess)
    return set(sess.info.get("read_cache_dirty", ())), set(sess.info.get("read_cache_scoped", {}))


def _sql_tags(sql: str, params: tuple) -> tuple[set[str], set[str]]:
    info: dict = {}
    read_cache._on_sql(info, sql, params=params)
    return set(info.get("read_cache_dirty", ())), set(info.get("read_cache_scoped", {}))


INSERTS = [
    (Fan, {}),
    (Fan, {"of_username": "u"}),
    (Fan, {"custom_nickname": "n"}),
    (Fan, {"customs_owed_at": AT}),
    (Fan, {"subscription_expires_at": AT}),
    (Message, {"direction": "out", "sent_by_employee_id": 7}),
    (Message, {"direction": "in", "sent_by_employee_id": 7}),
    (Message, {"direction": "out", "sent_by_employee_id": 7, "mass_run_id": 3}),
    (Message, {"direction": "out", "automation_kind": "wcfi"}),
    (Message, {"direction": "out"}),
]
UPDATES = [
    (Fan, {"of_username": "u"}),
    (Fan, {"custom_nickname": "n"}),
    (Fan, {"notes": "x"}),
    (Fan, {"subscribed_at": AT}),
    (Fan, {"customs_owed_at": AT}),
    (Message, {"mass_run_id": 3}),
    (Message, {"sent_by_employee_id": 7}),
    (Message, {"body": "hi"}),
    (ClockEvent, {"last_seen_utc": AT}),
    (ClockEvent, {"out_utc": AT}),
]


def _ids(model) -> dict:
    if model is ClockEvent:
        return {"id": 1, "agency_user_id": "u1", "account_id": "acc_tags", "in_utc": AT}
    if model is Message:
        return {"account_id": "acc_tags", "fan_id": 5, "message_id": 9}
    return {"account_id": "acc_tags", "fan_id": 5}


def case_orm_insert_tags_match_sql_insert_tags():
    for model, vals in [*INSERTS, (ClockEvent, {})]:
        row = {**_ids(model), **vals}
        orm = _orm_tags(new=[model(**row)])
        sql = _sql_tags(f"INSERT INTO {model.__tablename__} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                        tuple(row.values()))
        assert orm == sql, (model.__tablename__, vals, orm, sql)


def case_orm_update_tags_match_sql_update_tags():
    for model, vals in UPDATES:
        obj = model(**_ids(model))
        make_transient_to_detached(obj)
        for k, v in vals.items():
            setattr(obj, k, v)
        orm = _orm_tags(dirty=[obj])
        where = " AND ".join(f"{k} = ?" for k in _ids(model) if k in ("id", "account_id", "fan_id"))
        sql = _sql_tags(f"UPDATE {model.__tablename__} SET {', '.join(f'{k} = ?' for k in vals)} WHERE {where}",
                        (*vals.values(), *[v for k, v in _ids(model).items() if k in ("id", "account_id", "fan_id")]))
        assert orm[0] == sql[0], (model.__tablename__, vals, orm, sql)


_harness.run(
    case_tx_credit_tag_tracks_trigger_columns,
    case_chatter_send_tag_covers_msg_stats_predicate,
    case_identity_and_mass_tags_cover_their_readers,
    case_orm_insert_tags_match_sql_insert_tags,
    case_orm_update_tags_match_sql_update_tags,
)
