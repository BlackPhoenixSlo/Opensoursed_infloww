#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import read_cache  # noqa: E402


def case_sql_parse_helpers_cache_repeated_templates():
    read_cache._strip_sql_noise.cache_clear()
    read_cache._update_set_cols.cache_clear()
    read_cache._insert_plan.cache_clear()
    read_cache._sql_write_plan.cache_clear()

    upd_sql = (
        "UPDATE fans SET last_message_at = ?, custom_nickname = ? "
        "WHERE account_id = ? AND fan_id = ?"
    )
    ins_sql = (
        "INSERT INTO messages (account_id, fan_id, message_id, direction, sent_by_employee_id, body) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (account_id, message_id) DO UPDATE SET body = excluded.body"
    )

    info: dict = {}
    for i in range(5):
        read_cache._on_sql(info, upd_sql, parsed_target="fans", params=("t", f"n{i}", "acc1", 100 + i))
        read_cache._on_sql(info, ins_sql, parsed_target="messages", params=("acc1", 100 + i, 500 + i, "out", None, "hi"))

    assert read_cache._sql_write_plan.cache_info().misses == 2
    assert read_cache._sql_write_plan.cache_info().hits == 8
    assert read_cache._insert_plan.cache_info().misses == 1
    assert read_cache._insert_plan.cache_info().hits >= 5
    assert read_cache._update_set_cols.cache_info().misses == 2
    assert isinstance(read_cache._update_set_cols("UPDATE fans SET custom_nickname = ?"), frozenset)


def case_cached_plans_preserve_param_dependent_scopes_and_virtual_tags():
    read_cache.invalidate_all()
    ins_sql = (
        "INSERT INTO messages (account_id, fan_id, message_id, direction, sent_by_employee_id, automation_kind, mass_run_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)"
    )

    st_fan1_before = read_cache.stamp(("messages", "messages.chatter_send"), account_id="acc1", fan_id=1)
    st_fan2_before = read_cache.stamp(("messages", "messages.chatter_send"), account_id="acc1", fan_id=2)

    info1: dict = {}
    read_cache._on_sql(info1, ins_sql, parsed_target="messages", params=("acc1", 1, 10, "in", None, None, None))
    assert "messages.chatter_send" not in info1["read_cache_dirty"]
    assert read_cache.stamp(("messages",), account_id="acc1", fan_id=1) != st_fan1_before[:1]
    assert read_cache.stamp(("messages", "messages.chatter_send"), account_id="acc1", fan_id=2) == st_fan2_before

    info2: dict = {}
    read_cache._on_sql(info2, ins_sql, parsed_target="messages", params=("acc1", 2, 11, "out", 42, None, None))
    assert "messages.chatter_send" in info2["read_cache_dirty"]
    assert read_cache.stamp(("messages.chatter_send",), account_id="acc1", fan_id=2) != st_fan2_before[2:]

    upd_sql = "UPDATE fans SET custom_nickname = ? WHERE account_id = ? AND fan_id = ?"
    st_nick_1 = read_cache.stamp(("fans.custom_nickname",), account_id="acc1", fan_id=1)
    st_nick_2 = read_cache.stamp(("fans.custom_nickname",), account_id="acc1", fan_id=2)
    info3: dict = {}
    read_cache._on_sql(info3, upd_sql, parsed_target="fans", params=("Bob/30", "acc1", 1))
    assert read_cache.stamp(("fans.custom_nickname",), account_id="acc1", fan_id=1) != st_nick_1
    assert read_cache.stamp(("fans.custom_nickname",), account_id="acc1", fan_id=2) == st_nick_2


def case_conflict_do_update_and_clock_events_vtags_preserved():
    ins_upsert = (
        "INSERT INTO fans (account_id, fan_id, of_username) VALUES (?, ?, ?) "
        "ON CONFLICT (account_id, fan_id) DO UPDATE SET custom_nickname = excluded.custom_nickname"
    )
    info: dict = {}
    read_cache._on_sql(info, ins_upsert, parsed_target="fans", params=("acc1", 7, None))
    assert "fans.custom_nickname" in info["read_cache_dirty"]
    assert "fans.identity" in info["read_cache_dirty"]

    clk_seen = "UPDATE clock_events SET last_seen_utc = ? WHERE id = ?"
    clk_end = "UPDATE clock_events SET ended_at = ? WHERE id = ?"
    i_seen: dict = {}
    i_end: dict = {}
    read_cache._on_sql(i_seen, clk_seen, parsed_target="clock_events", params=("2026-01-01", 1))
    read_cache._on_sql(i_end, clk_end, parsed_target="clock_events", params=("2026-01-01", 1))
    assert "clock_events.lifecycle" not in i_seen["read_cache_dirty"]
    assert "clock_events.lifecycle" in i_end["read_cache_dirty"]


_harness.run()
