from __future__ import annotations

import _harness

import asyncio  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
from datetime import datetime  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from sqlalchemy import text  # noqa: E402

_harness.bootstrap()
_harness.reports_see_db_accounts()

KEYS = os.environ.get("XREAD_ACCOUNTS", "onlyfans:900539700124344320,onlyfans:900539700124344321,"
                                        "onlyfans:900539700124344322").split(",")
A, B, C = (k.split(":", 1)[1] for k in KEYS)
KEY = dict(zip((A, B, C), KEYS))
ALL = {A, B, C}
CELLS = {"s02": (A,), "s03": (B, C)}
SERVICE = Path(__file__).resolve().parents[1]
FROM, TO = "2026-11-01", "2026-11-03"
WINDOW = f"from={FROM}&to={TO}"
_tmp = Path(tempfile.mkdtemp())
_placement = _tmp / "placement.json"
_placement.write_text(json.dumps({
    "schema": 1, "agency": "acme", "generation": 1, "written_at": "2026-11-26T10:00:00Z", "by": "fleet.py",
    "min_cell_proto": 1,
    "cells": {"ctl": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:1", "role": "control", "state": "live"},
              "s02": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:2", "role": "data", "state": "live"},
              "s03": {"box": "b1", "epoch": 1, "relay": "127.0.0.1:3", "role": "data", "state": "live"}},
    "accounts": {KEY[a]: sid for sid, accts in CELLS.items() for a in accts}}))
_CELL_ENV = {"OI_CELL_MAP": str(_placement), "OI_CELL_ID": "s02", "OI_CELL_ROLE": "data",
             "OI_ACCOUNTS": KEY[A], "OI_EPOCH": "1"}
MASTER, OWNER = "u-master", "u-owner"
os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"

import actor_token  # noqa: E402

_PUB = actor_token.new_key(_tmp / "keys")
os.environ.update({"OI_CELL_ROLE": "control", "OI_CELL_ACTOR_KEY_FILE": str(_tmp / "keys" / "actor_ed25519.pem")})
actor_token.configure("acme")
ACTOR = {u: actor_token.mint("user", u, ggen=1) for u in (MASTER, OWNER)}
os.environ.pop("OI_CELL_ACTOR_KEY_FILE")
os.environ.update({**_CELL_ENV, "OI_CELL_ACTOR_PUBKEY": _PUB})

import accounts as account_registry  # noqa: E402
import agency_copy  # noqa: E402
import auth  # noqa: E402
import cell_mode  # noqa: E402
import live_rev  # noqa: E402
import proxies as proxy_registry  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Employee, Transaction, User, UserAccount  # noqa: E402

client = _harness.make_client()
import accounts_admin_api  # noqa: E402

ENGINE = sa.create_engine(os.environ["CHATTERLY_DB_URL"])
agency_copy._held = (time.time() + 3600, 1)
with ENGINE.begin() as _conn:
    _conn.execute(text(f"CREATE TABLE IF NOT EXISTS {agency_copy.MISSING} "
                       "(user_id TEXT PRIMARY KEY, since TEXT NOT NULL)"))
_SESSIONS = {sid: _tmp / sid for sid in ("all", *CELLS)}
for _sid, _root in _SESSIONS.items():
    for _aid in ALL if _sid == "all" else CELLS[_sid]:
        (_root / "accounts" / _aid).mkdir(parents=True)
        (_root / "accounts" / _aid / "meta.json").write_text(json.dumps(
            {"id": _aid, "nickname": f"n{_aid[-1]}", "platform": KEY[_aid].split(":")[0]}))
account_registry.SESSIONS_DIR = _SESSIONS["all"]
account_registry.ACCOUNTS_DIR = _SESSIONS["all"] / "accounts"
account_registry.ACTIVE_FILE = _SESSIONS["all"] / "active.json"
account_registry.MIGRATED_MARKER = _SESSIONS["all"] / ".migrated"
proxy_registry.REGISTRY_PATH = _tmp / "proxies.json"
proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": [
    {"label": "p1", "scheme": "http", "host": "p.invalid", "port": 8080, "user_id": None,
     "assigned_account_ids": sorted(ALL)}]}))

MAIN_CHATTING_KEYS = {
    "employee_id", "display_name", "per_account", "direct_messages_sent", "direct_ppvs_sent", "ppvs_unlocked",
    "character_count", "fans_chatted", "sales_cents", "ppv_sales_cents", "tip_sales_cents",
    "direct_message_sales_cents", "mass_message_sales_cents", "priority_mass_message_sales_cents", "fans_who_spent",
    "replies", "golden_ratio", "unlock_rate", "fan_cvr", "avg_spend_per_fan_cents", "avg_reply_seconds",
    "clocked_minutes", "sales_per_clocked_hour_cents", "messages_per_clocked_hour", "fans_chatted_per_clocked_hour", "subtotals"}
RAW_CHATTING_KEYS = {"chat_tip_cents", "reply_seconds", "usd_fans_chatted"}


@contextlib.contextmanager


def _env(staged: str = "all", **kv):
    keys = (*_CELL_ENV, "OI_ACCOUNTS")
    saved = {k: os.environ.get(k) for k in keys}
    dir_was, data_was = account_registry.ACCOUNTS_DIR, actor_token.DATA
    for k in keys:
        os.environ.pop(k, None)
    os.environ.update({k: v for k, v in kv.items() if v is not None})
    account_registry.ACCOUNTS_DIR = _SESSIONS[staged] / "accounts"
    actor_token.DATA = bool(kv)
    try:
        yield
    finally:
        account_registry.ACCOUNTS_DIR, actor_token.DATA = dir_was, data_was
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _cell(sid: str, staged: bool = False):
    accts = ",".join(KEY[a] for a in CELLS[sid])
    return _env(sid if staged else "all", **{**_CELL_ENV, "OI_CELL_ID": sid, "OI_ACCOUNTS": accts})


_mid = iter(range(80_000_001, 80_100_000))
_EMP: dict[str, int] = {}


def _msg(aid: str, fan: int, sender: int | None, at: datetime, direction: str = "out") -> int:
    mid = next(_mid)
    with ENGINE.begin() as conn:
        conn.execute(text(
            "INSERT INTO messages (account_id, fan_id, message_id, direction, sender_name, body, media_ids, "
            "media_count, price_cents, is_paid, is_tip, is_unsent, is_promise, sent_by_employee_id, mass_run_id, "
            "automation_kind, created_at, ingested_at) VALUES (:a, :f, :m, :d, '', 'hey', '[]', 0, 0, NULL, 0, 0, 0, "
            ":e, NULL, NULL, :c, :c)"),
            {"a": aid, "f": fan, "m": mid, "d": direction, "e": sender, "c": at.strftime("%Y-%m-%d %H:%M:%S.%f")})
    return mid


def _seed() -> None:
    async def go():
        async with get_session() as s:
            for aid in sorted(ALL):
                s.add(Account(id=aid, nickname=f"n{aid[-1]}"))
            s.add(User(id=MASTER, username="master", password="x", is_admin=True))
            s.add(User(id=OWNER, username="owner", password="x", is_admin=False))
            emp = Employee(display_name="Ana", is_active=True, user_id=OWNER)
            s.add(emp)
            await s.flush()
            _EMP["ana"] = emp.id
            for aid in sorted(ALL):
                s.add(UserAccount(user_id=MASTER, account_id=aid))
            for aid in (A, B):
                s.add(UserAccount(user_id=OWNER, account_id=aid))
            for aid, cents in ((A, 1000), (B, 2000), (C, 4000)):
                s.add(Transaction(account_id=aid, fan_id=7, kind="tip", amount_cents=cents, status="cleared",
                                  occurred_at=datetime(2026, 11, 2, 12), currency="USD", source="ledger",
                                  attributed_employee_id=emp.id))
    asyncio.run(go())
    for aid in sorted(ALL):
        _msg(aid, 7, None, datetime(2026, 11, 2, 10), direction="in")
        _msg(aid, 7, _EMP["ana"], datetime(2026, 11, 2, 10, 5))
        _msg(aid, 8, None, datetime(2026, 11, 2, 11))
    live_rev._cache.update(rev="r1", fetched_at=1.0)
    accounts_admin_api._roster_last.update({a: {"unread": 1, "owe_reply": 0, "as_of": 1} for a in ALL})


_seed()


def _get(path: str, user: str | None = MASTER):
    client.cookies.clear()
    if user and cell_mode.cells_on():
        client.cookies.set(actor_token.COOKIE, ACTOR[user])
    elif user:
        client.cookies.set(auth.COOKIE_NAME, auth._make_cookie(user))
    r = client.get(path)
    assert r.status_code == 200, (path, r.status_code, r.text[:300])
    return r.json()


def _roster_counts(user=MASTER) -> set[str]:
    return set(_get("/admin/accounts/roster-counts", user)["counts"])


def _full_ai_rules(user=MASTER) -> set[str]:
    raw = json.dumps(_get("/admin/full-ai/rules", user))
    return {a for a in ALL if a in raw}


def _proxies(user=MASTER) -> set[str]:
    body = _get("/admin/proxies", user)
    bound = {a for p in body["proxies"] for a in p["assigned_account_ids"]}
    listed = {a["id"] for a in body["accounts"]}
    assert bound == listed, (bound, listed)
    return listed


def _rev_live(user=MASTER) -> set[str]:
    body = _get("/admin/rev/live", user)
    assert set(body) == {"live_rev", "live_fetched_at", "sign_rules"}, body
    return {a for a in ALL if a in json.dumps(body)}


def _dashboard(user=MASTER) -> set[str]:
    answers = _get(f"/admin/screens/dashboard?{WINDOW}&deadline_ms=0", user)["answers"]
    out = set()
    for a in answers:
        if a.get("accountId"):
            out.add(a["accountId"])
        elif a.get("read") == "perModel" and a.get("body"):
            out |= {str(r["account_id"]) for r in a["body"]["per_model"]}
        elif a.get("read") == "accounts":
            out |= {r["id"] for r in a["body"]["accounts"]}
    return out


def _coverage(user=MASTER) -> set[str]:
    return {m["account_id"] for m in _get("/admin/stats/attribution-coverage/recent?limit=200", user)["messages"]}


def _chatting(user=MASTER) -> set[str]:
    rows = _get(f"/admin/stats/chatting-stats?{WINDOW}", user)["employees"]
    return {p["account_id"] for r in rows for p in r["per_account"]}


def _per_employee(user=MASTER) -> set[str]:
    rows = _get(f"/admin/stats/per-employee?{WINDOW}&by_account=true", user)["employees"]
    return {str(p["account_id"]) for r in rows for p in r.get("per_account") or ()}


def _llm_key_status(user=MASTER) -> dict[str, int]:
    return {a["user_id"]: a["accounts"] for a in _get("/admin/users/llm-key-status", user)["agencies"]
            if a["user_id"] in (MASTER, OWNER)}


def _user_accounts(user=MASTER) -> set[str]:
    body = _get(f"/admin/users/{OWNER}/accounts", user)
    return {g["account_id"] for g in body["granted"]} | {g["account_id"] for g in body["available"]}


ROUTE_CASES = {
    "GET /admin/accounts/roster-counts": (_roster_counts, False),
    "GET /admin/full-ai/rules": (_full_ai_rules, False),
    "GET /admin/proxies": (_proxies, False),
    "GET /admin/rev/live": (_rev_live, False),
    "GET /admin/screens/dashboard": (_dashboard, False),
    "GET /admin/stats/attribution-coverage/recent": (_coverage, False),
    "GET /admin/stats/chatting-stats": (_chatting, False),
    "GET /admin/stats/per-employee": (_per_employee, False),
    "GET /admin/users/{user_id}/accounts": (_user_accounts, True),
}
NO_CREATOR_ROWS = {"GET /admin/full-ai/rules", "GET /admin/rev/live"}
OWNER_ONLY: set[str] = set()


def _own_and_other(key: str) -> None:
    read, staged = ROUTE_CASES[key]
    with _env():
        whole = read()
    if key in NO_CREATOR_ROWS:
        assert whole == set(), (key, whole)
    else:
        assert whole == ({A, B} if key in OWNER_ONLY else ALL), (key, whole)
    for sid, owned in CELLS.items():
        with _cell(sid, staged):
            got = read()
        want = set() if key in NO_CREATOR_ROWS else set(owned) & whole
        assert got == want, (key, sid, got, want)
