from __future__ import annotations

import os
import re
import time
from collections import OrderedDict
from collections.abc import Hashable, Iterable
from functools import lru_cache
from typing import Any, NamedTuple

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import Session
from sqlalchemy.sql import operators
from sqlalchemy.sql.elements import BinaryExpression, BindParameter, BooleanClauseList, TextClause

import permission_cache
from db import engine as db_engine

_MAX_TTL_S = 900.0
TTL_S = min(_MAX_TTL_S, float(os.environ.get("CHATTERLY_READ_CACHE_TTL_S", "300")))
MUTATION_ONLY_TTL_S = min(_MAX_TTL_S, float(os.environ.get("CHATTERLY_MUTATION_CACHE_TTL_S", "900")))
MAX_ENTRIES = 4096

_CASCADE_DELETE_TABLES = frozenset({"accounts", "users", "chatters"})
_SCOPED_TABLES = frozenset({
    "messages",
    "messages.mass",
    "messages.chatter_send",
    "messages.unsent",
    "fans",
    "fans.custom_nickname",
    "fans.identity",
    "fans.subscription",
    "vault_sends",
})
_TRIGGER_DEPS: dict[str, tuple[str, ...]] = {
    "messages.tx_credit": ("transactions",),
    "transactions": ("transactions.core",),
    "of_learned_words": ("of_learned_word_agencies",),
}
_VIRTUAL_ALL: dict[str, tuple[str, ...]] = {
    "fans": ("fans.customs_owed_at", "fans.custom_nickname", "fans.identity", "fans.subscription"),
    "messages": ("messages.mass", "messages.chatter_send", "messages.tx_credit", "messages.unsent"),
    "clock_events": ("clock_events.lifecycle",),
}
_DELETE_TARGETS: dict[str, tuple[str, ...]] = {
    parent: tuple(dict.fromkeys(d for v in (child, *_VIRTUAL_ALL[child]) for d in (v, *_TRIGGER_DEPS.get(v, ()))))
    for parent, child in (("mass_runs", "messages"), ("shifts", "clock_events"))
}
_FAN_NICK_COLS = frozenset({"custom_nickname", "account_id", "fan_id"})
_FAN_ID_COLS = frozenset({"of_username", "of_display_name", "avatar_url", "custom_nickname", "account_id", "fan_id"})
_FAN_ID_VAL_COLS = ("of_username", "of_display_name", "avatar_url", "custom_nickname")
_FAN_SUB_COLS = frozenset({"subscription_expires_at", "subscribed_at", "account_id"})
_MSG_MASS_COLS = frozenset({"mass_run_id", "account_id", "fan_id", "message_id"})
_MSG_CHATTER_COLS = frozenset({
    "sent_by_employee_id", "direction", "mass_run_id", "automation_kind", "created_at", "account_id",
})
_MSG_TX_COLS = frozenset({
    "account_id", "fan_id", "message_id", "direction", "created_at",
    "sent_by_employee_id", "automation_kind", "mass_run_id",
})

_entries: OrderedDict[Hashable, tuple[float, tuple, Any]] = OrderedDict()
_table_gen: dict[str, int] = {}
_table_mut_gen: dict[str, int] = {}
_any_gen: dict[str, int] = {}
_any_mut_gen: dict[str, int] = {}
_acct_any_gen: dict[tuple[str, str], int] = {}
_acct_any_mut_gen: dict[tuple[str, str], int] = {}
_pair_gen: dict[tuple[str, str, int], int] = {}
_pair_mut_gen: dict[tuple[str, str, int], int] = {}
_conn_info: dict[int, dict[str, Any]] = {}
_global_gen = 0
_delete_listeners: dict[str, list[Any]] = {}
_invalidation_listeners: dict[str, list[Any]] = {}


def register_delete_listener(table: str, fn: Any) -> None:
    bucket = _delete_listeners.setdefault(table.lower(), [])
    if fn not in bucket:
        bucket.append(fn)


def register_invalidation_listener(table: str, fn: Any) -> None:
    bucket = _invalidation_listeners.setdefault(table.lower(), [])
    if fn not in bucket:
        bucket.append(fn)


def _fire_delete_listeners(table: str | None = None) -> None:
    if table is None:
        for bucket in _delete_listeners.values():
            for fn in bucket:
                fn()
        return
    for fn in _delete_listeners.get(table.lower(), ()):
        fn()


def _fire_invalidation_listeners(
    table: str | None = None,
    scopes: frozenset[tuple[str, int | None]] | None = None,
    *,
    delete: bool = False,
) -> None:
    if table is None:
        for bucket in _invalidation_listeners.values():
            for fn in bucket:
                fn(None, delete=delete)
        return
    for fn in _invalidation_listeners.get(table.lower(), ()):
        fn(scopes, delete=delete)


def _cinfo(conn) -> dict[str, Any]:
    return _conn_info.setdefault(id(conn), {})


def _pop_cinfo(conn) -> dict[str, Any] | None:
    return _conn_info.pop(id(conn), None)


_LEAD_SQL = re.compile(r"^(?:--[^\n]*\n|/\*.*?\*/|\s)*", re.DOTALL)
_DML_TARGET = re.compile(
    r"\b(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)"
    r"\s+(?:main\.)?[\"`\[]?([A-Za-z_][A-Za-z0-9_]*)[\"`\]]?",
    re.IGNORECASE,
)
_SQL_NOISE = re.compile(
    r'"(?:""|[^"])*"|`(?:``|[^`])*`|\[[^\]]*\]|--[^\n]*|/\*.*?\*/|\'(?:\'\'|[^\'])*\'',
    re.DOTALL,
)


@lru_cache(maxsize=512)
def _strip_sql_noise(sql: str) -> str:
    return _SQL_NOISE.sub(lambda m: m.group(0) if m.group(0)[0] in ('"', "`", "[") else " ", sql)
_WITH_DML = re.compile(r"\b(?:INSERT|UPDATE|DELETE|REPLACE\s+INTO)\b", re.IGNORECASE)
_WITH_DEL = re.compile(r"\bDELETE\s+FROM\b", re.IGNORECASE)
_WITH_MUT = re.compile(r"\b(?:UPDATE|REPLACE\s+INTO)\b", re.IGNORECASE)
_INSERT_COLS_RE = re.compile(
    r"^INSERT(?:\s+OR\s+\w+)?\s+INTO\s+(?:main\.)?[\"`\[]?[A-Za-z_][A-Za-z0-9_]*[\"`\]]?\s*\(([^)]+)\)\s*VALUES\s*",
    re.IGNORECASE,
)
_ONLY_LAST_SEEN_UPDATE = re.compile(
    r"\bSET\s+[\"`\[]?last_seen_utc[\"`\]]?\s*=\s*[^,]+?(?:\bWHERE\b|$)",
    re.IGNORECASE | re.DOTALL,
)
_SET_KW_RE = re.compile(r"\bSET\b", re.IGNORECASE)
_SET_STOP_RE = re.compile(r"\b(?:WHERE|FROM|RETURNING|ORDER|LIMIT)\b", re.IGNORECASE)
_SET_LHS_RE = re.compile(r'^\s*["`\[]?([A-Za-z_][A-Za-z0-9_]*)["`\]]?\s*=')
_DO_UPDATE_RE = re.compile(r"\bDO\s+UPDATE\b", re.IGNORECASE)


def _reset_state() -> None:
    global _global_gen
    _global_gen += 1
    _entries.clear()
    _acct_any_gen.clear()
    _acct_any_mut_gen.clear()
    _pair_gen.clear()
    _pair_mut_gen.clear()
    permission_cache.invalidate_local()


def invalidate_all() -> None:
    _reset_state()
    _fire_delete_listeners(None)
    _fire_invalidation_listeners(None, None, delete=True)


def _bump_scoped(d: dict, key: Any) -> bool:
    if key not in d and len(d) >= MAX_ENTRIES:
        _reset_state()
        return False
    d[key] = d.get(key, 0) + 1
    return True


def invalidate_tables(
    tables: Iterable[str],
    *,
    mutation: bool = True,
    delete: bool = False,
    follow_deps: bool = True,
    scopes: frozenset[tuple[str, int | None]] | None = None,
) -> None:
    for raw in tables:
        t = raw.lower()
        if delete and t in _CASCADE_DELETE_TABLES:
            invalidate_all()
            return
        if delete:
            _fire_delete_listeners(t)
        _fire_invalidation_listeners(t, scopes if t in _SCOPED_TABLES else None, delete=delete)
        if t in _SCOPED_TABLES and scopes:
            _any_gen[t] = _any_gen.get(t, 0) + 1
            if mutation:
                _any_mut_gen[t] = _any_mut_gen.get(t, 0) + 1
            for aid, fid in scopes:
                if (
                    not _bump_scoped(_acct_any_gen, (t, aid))
                    or (mutation and not _bump_scoped(_acct_any_mut_gen, (t, aid)))
                    or not _bump_scoped(_pair_gen, (t, aid, fid))
                    or (mutation and not _bump_scoped(_pair_mut_gen, (t, aid, fid)))
                ):
                    break
        else:
            _table_gen[t] = _table_gen.get(t, 0) + 1
            _any_gen[t] = _any_gen.get(t, 0) + 1
            if mutation:
                _table_mut_gen[t] = _table_mut_gen.get(t, 0) + 1
                _any_mut_gen[t] = _any_mut_gen.get(t, 0) + 1
        if follow_deps:
            extra = list(_TRIGGER_DEPS.get(t, ()))
            if delete:
                extra.extend(_DELETE_TARGETS.get(t, ()))
            for dep in extra:
                _fire_invalidation_listeners(dep, None, delete=delete)
                _table_gen[dep] = _table_gen.get(dep, 0) + 1
                _any_gen[dep] = _any_gen.get(dep, 0) + 1
                if mutation:
                    _table_mut_gen[dep] = _table_mut_gen.get(dep, 0) + 1
                    _any_mut_gen[dep] = _any_mut_gen.get(dep, 0) + 1


def stamp(
    tables: tuple[str, ...],
    *,
    mutation_only: bool = False,
    account_id: str | None = None,
    fan_id: int | None = None,
) -> tuple:
    t_gens = _table_mut_gen if mutation_only else _table_gen
    a_gens = _any_mut_gen if mutation_only else _any_gen
    acct_any_gens = _acct_any_mut_gen if mutation_only else _acct_any_gen
    pair_gens = _pair_mut_gen if mutation_only else _pair_gen
    aid = str(account_id) if account_id is not None else None
    fid = int(fan_id) if fan_id is not None else None
    parts: list[Any] = [_global_gen, permission_cache.full_reset_generation()]
    for t in tables:
        if t in _SCOPED_TABLES:
            if aid is None:
                parts.append((t_gens.get(t, 0), a_gens.get(t, 0)))
            elif fid is None:
                parts.append((t_gens.get(t, 0), acct_any_gens.get((t, aid), 0)))
            else:
                parts.append((t_gens.get(t, 0), pair_gens.get((t, aid, fid), 0)))
        else:
            parts.append(t_gens.get(t, 0))
    return tuple(parts)


def session_dirty(s: Any, tables: tuple[str, ...]) -> bool:
    if s is None:
        return False
    base_tables = {t.split(".", 1)[0] for t in tables}
    for obj in (s, getattr(s, "sync_session", None)):
        if obj is None:
            continue
        info = getattr(obj, "info", None)
        if info:
            dirty = info.get("read_cache_dirty")
            if dirty and ("*" in dirty or any(t in dirty for t in tables)):
                return True
            uncommitted = info.get("read_cache_uncommitted")
            if uncommitted and (base_tables & uncommitted):
                return True
        for bucket in (getattr(obj, "new", ()), getattr(obj, "dirty", ()), getattr(obj, "deleted", ())):
            if any(getattr(item, "__tablename__", None) in base_tables for item in bucket):
                return True
    return False


def _effective_ttl(mutation_only: bool, ttl_s: float | None) -> float:
    if TTL_S <= 0 or permission_cache.TTL_S <= 0:
        return 0.0
    if ttl_s is not None:
        return min(float(ttl_s), TTL_S, _MAX_TTL_S) if ttl_s > 0 else 0.0
    if mutation_only:
        return min(MUTATION_ONLY_TTL_S, _MAX_TTL_S) if MUTATION_ONLY_TTL_S > 0 else 0.0
    return min(TTL_S, _MAX_TTL_S)


def get(
    tables: tuple[str, ...],
    key: Hashable,
    *,
    s: Any = None,
    mutation_only: bool = False,
    account_id: str | None = None,
    fan_id: int | None = None,
    ttl_s: float | None = None,
) -> tuple[bool, Any]:
    eff_ttl = _effective_ttl(mutation_only, ttl_s)
    if eff_ttl <= 0 or session_dirty(s, tables):
        return False, None
    full = (db_engine.engine.url, tables, mutation_only, account_id, fan_id, key)
    hit = _entries.get(full)
    if hit is None:
        return False, None
    ts, saved, value = hit
    if (
        time.monotonic() - ts >= eff_ttl
        or saved != stamp(tables, mutation_only=mutation_only, account_id=account_id, fan_id=fan_id)
    ):
        _entries.pop(full, None)
        return False, None
    try:
        _entries.move_to_end(full)
    except KeyError:
        pass
    return True, value


def store(
    tables: tuple[str, ...],
    key: Hashable,
    value: Any,
    before_stamp: tuple,
    *,
    s: Any = None,
    mutation_only: bool = False,
    account_id: str | None = None,
    fan_id: int | None = None,
    ttl_s: float | None = None,
) -> None:
    if _effective_ttl(mutation_only, ttl_s) <= 0 or session_dirty(s, tables):
        return
    if before_stamp != stamp(tables, mutation_only=mutation_only, account_id=account_id, fan_id=fan_id):
        return
    full = (db_engine.engine.url, tables, mutation_only, account_id, fan_id, key)
    _entries[full] = (time.monotonic(), before_stamp, value)
    try:
        _entries.move_to_end(full)
    except KeyError:
        pass
    while len(_entries) > MAX_ENTRIES:
        _entries.popitem(last=False)
    if before_stamp != stamp(tables, mutation_only=mutation_only, account_id=account_id, fan_id=fan_id):
        _entries.pop(full, None)


def _record_dirty(
    info: dict,
    tables: Iterable[str],
    *,
    mutation: bool,
    delete: bool,
    scopes: frozenset[tuple[str, int | None]] | None = None,
) -> None:
    dirty = info.setdefault("read_cache_dirty", set())
    mut_dirty = info.setdefault("read_cache_mut_dirty", set())
    del_dirty = info.setdefault("read_cache_del_dirty", set())
    scoped_map: dict[str, set[tuple[str, int | None]] | None] = info.setdefault("read_cache_scoped", {})
    for raw in tables:
        t = raw.lower()
        deps = list(_TRIGGER_DEPS.get(t, ()))
        if delete:
            deps.extend(_DELETE_TARGETS.get(t, ()))
        for idx, tag in enumerate((t, *deps)):
            dirty.add(tag)
            if mutation:
                mut_dirty.add(tag)
            if delete and idx == 0:
                del_dirty.add(tag)
            if idx == 0 and tag in _SCOPED_TABLES and scopes:
                if tag in scoped_map:
                    cur = scoped_map[tag]
                    if cur is not None:
                        cur.update(scopes)
                else:
                    scoped_map[tag] = set(scopes)
            elif tag in _SCOPED_TABLES:
                scoped_map[tag] = None


def _flush_dirty(info: dict, *, rollback: bool = False) -> None:
    info.pop("read_cache_uncommitted", None)
    dirty = info.pop("read_cache_dirty", None)
    mut_dirty = info.pop("read_cache_mut_dirty", None) or set()
    del_dirty = info.pop("read_cache_del_dirty", None) or set()
    scoped_map = info.pop("read_cache_scoped", None) or {}
    if not dirty:
        return
    if "*" in dirty or (del_dirty & _CASCADE_DELETE_TABLES):
        invalidate_all()
        return
    for t in dirty:
        sc = None if rollback else scoped_map.get(t)
        invalidate_tables(
            (t,),
            mutation=(rollback or t in mut_dirty),
            delete=(t in del_dirty),
            follow_deps=False,
            scopes=frozenset(sc) if sc else None,
        )


_UNKNOWN = object()


@lru_cache(maxsize=512)
def _update_set_cols(cleaned: str) -> frozenset[str] | None:
    m = _SET_KW_RE.search(cleaned)
    if m is None:
        return None
    rest = cleaned[m.end():]
    depth = 0
    end = len(rest)
    i = 0
    n = len(rest)
    while i < n:
        ch = rest[i]
        if ch in ('"', "`"):
            q = ch
            i += 1
            while i < n:
                if rest[i] == q:
                    if i + 1 < n and rest[i + 1] == q:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "[":
            j = rest.find("]", i + 1)
            i = n if j == -1 else j + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0:
            if ch == ";":
                end = i
                break
            if ch.isalpha() and (i == 0 or not (rest[i - 1].isalnum() or rest[i - 1] == "_")):
                if _SET_STOP_RE.match(rest, i) is not None:
                    end = i
                    break
        i += 1
    if depth != 0:
        return None
    seg = rest[:end]
    cols: set[str] = set()
    start = 0
    depth = 0
    i = 0
    sn = len(seg)
    while i < sn:
        ch = seg[i]
        if ch in ('"', "`"):
            q = ch
            i += 1
            while i < sn:
                if seg[i] == q:
                    if i + 1 < sn and seg[i + 1] == q:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "[":
            j = seg.find("]", i + 1)
            i = sn if j == -1 else j + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            lhs = _SET_LHS_RE.match(seg[start:i])
            if lhs is None:
                return None
            cols.add(lhs.group(1).lower())
            start = i + 1
        i += 1
    lhs = _SET_LHS_RE.match(seg[start:])
    if lhs is None:
        return None
    cols.add(lhs.group(1).lower())
    return frozenset(cols)


@lru_cache(maxsize=512)
def _insert_plan(
    s: str,
) -> tuple[tuple[str, ...] | None, tuple[tuple[tuple[str, int | None, Any], ...], ...] | None, int, str]:
    m = _INSERT_COLS_RE.match(s)
    if m is None:
        return None, None, 0, ""
    cols = tuple(c.strip().strip('"`[]').lower() for c in m.group(1).split(","))
    ncols = len(cols)
    rest = s[m.end():]
    pos = 0
    n = len(rest)
    pidx = 0
    row_specs: list[tuple[tuple[str, int | None, Any], ...]] = []
    parseable = True
    while pos < n:
        while pos < n and rest[pos] in " \t\r\n":
            pos += 1
        if pos >= n or rest[pos] != "(":
            break
        end = rest.find(")", pos + 1)
        if end == -1:
            parseable = False
            break
        body = rest[pos + 1:end]
        if "(" in body or "'" in body:
            parseable = False
            break
        toks = [tok.strip() for tok in body.split(",")]
        if len(toks) != ncols:
            parseable = False
            break
        spec: list[tuple[str, int | None, Any]] = []
        for col, tok in zip(cols, toks):
            if tok == "?":
                spec.append((col, pidx, None))
                pidx += 1
            elif "?" in tok:
                parseable = False
                break
            elif tok.upper() == "NULL":
                spec.append((col, None, None))
            else:
                spec.append((col, None, _UNKNOWN))
        if not parseable:
            break
        row_specs.append(tuple(spec))
        pos = end + 1
        while pos < n and rest[pos] in " \t\r\n":
            pos += 1
        if pos < n and rest[pos] == ",":
            pos += 1
            continue
        break
    if not parseable or not row_specs:
        return cols, None, 0, rest
    tail = rest[pos:].lstrip()
    tail_up = tail.upper()
    if tail_up and not tail_up.startswith((";", "ON ", "ON\n", "ON\t", "RETURNING")):
        return cols, None, 0, tail
    return cols, tuple(row_specs), pidx, tail


def _parse_insert(
    s: str, params: Any, many: bool,
) -> tuple[list[str] | None, list[dict[str, Any]] | None, str]:
    cols_t, row_specs, pidx, tail = _insert_plan(s)
    cols = list(cols_t) if cols_t is not None else None
    if row_specs is None or params is None:
        return cols, None, tail
    rows: list[dict[str, Any]] = []
    if many:
        if len(row_specs) != 1 or not isinstance(params, (list, tuple)):
            return cols, None, tail
        spec = row_specs[0]
        for p_row in params:
            if not isinstance(p_row, (list, tuple)) or len(p_row) < pidx:
                return cols, None, tail
            rows.append({col: (p_row[idx] if idx is not None else lit) for col, idx, lit in spec})
    else:
        if not isinstance(params, (list, tuple)) or len(params) < pidx:
            return cols, None, tail
        for spec in row_specs:
            rows.append({col: (params[idx] if idx is not None else lit) for col, idx, lit in spec})
    return cols, rows, tail


def _scopes_from_rows(rows: list[dict[str, Any]] | None) -> frozenset[tuple[str, int | None]] | None:
    if not rows:
        return None
    found: set[tuple[str, int | None]] = set()
    for r in rows:
        aid = r.get("account_id")
        fid = r.get("fan_id")
        if not isinstance(aid, str) or not aid or not isinstance(fid, int) or isinstance(fid, bool):
            return None
        found.add((aid, fid))
    return frozenset(found) if found else None


_ONE_FAN_UPDATE_RE = re.compile(
    r"\s*UPDATE\s+(?P<table>\w+)\s+SET\s+(?P<set>(?:[\w\s.,=()+*|-]|\?(?!\w))+?)"
    r"\s+WHERE\s+(?P<where>[\w\s.,=<>!()?]+?)"
    r"(?:\s+RETURNING\s+(?:\w+\.)?\w+(?:\s*,\s*(?:\w+\.)?\w+)*)?\s*",
    re.IGNORECASE | re.ASCII,
)
_SET_UNSAFE_RE = re.compile(r"--|\b(?:WHERE|FROM|SELECT|CASE)\b", re.IGNORECASE)
_AND_RE = re.compile(r"\s+AND\s+", re.IGNORECASE | re.ASCII)
_WHERE_TERM_RE = re.compile(
    r"(?:(?P<table>\w+)\.)?(?P<col>[a-z_]\w*)\s*"
    r"(?:(?P<op>=|!=|<>|<=|>=|<|>|\bIS\s+NOT\b|\bIS\b)\s*(?P<val>\?|\b\d+|\bNULL)|\bIN\s*\(\s*\?(?:\s*,\s*\?)*\s*\))",
    re.IGNORECASE | re.ASCII,
)


@lru_cache(maxsize=512)
def _update_pair_plan(s: str, table: str) -> tuple[int, int, int] | None:
    m = _ONE_FAN_UPDATE_RE.fullmatch(s)
    if m is None or m["table"].lower() != table or _SET_UNSAFE_RE.search(m["set"]):
        return None
    set_cols = _update_set_cols(s)
    if not set_cols or set_cols & {"account_id", "fan_id"}:
        return None
    slot = m["set"].count("?")
    at: dict[str, int] = {}
    for term in _AND_RE.split(m["where"]):
        c = _WHERE_TERM_RE.fullmatch(term)
        if c is None or (c["table"] or table).lower() != table:
            return None
        col = c["col"].lower()
        if col in ("account_id", "fan_id"):
            if col in at or c["op"] != "=" or c["val"] != "?":
                return None
            at[col] = slot
        slot += term.count("?")
    if len(at) != 2:
        return None
    return at["account_id"], at["fan_id"], slot


def _scopes_from_update_sql(
    s: str, table: str, params: Any, many: bool,
) -> frozenset[tuple[str, int | None]] | None:
    plan = _update_pair_plan(s, table)
    if plan is None or not isinstance(params, (list, tuple)):
        return None
    aid_at, fid_at, n = plan
    rows: list[dict[str, Any]] = []
    for row in params if many else (params,):
        if not isinstance(row, (list, tuple)) or len(row) != n:
            return None
        rows.append({"account_id": row[aid_at], "fan_id": row[fid_at]})
    return _scopes_from_rows(rows)


def _scopes_from_update_stmt(
    stmt: Any, table: str, params: Any, set_cols: set[str] | None,
) -> frozenset[tuple[str, int | None]] | None:
    if params or not set_cols or set_cols & {"account_id", "fan_id"}:
        return None
    row: dict[str, Any] = {}
    todo = list(getattr(stmt, "_where_criteria", ()))
    while todo:
        c = todo.pop()
        if isinstance(c, BooleanClauseList) and c.operator is operators.and_:
            todo.extend(c.clauses)
        elif isinstance(c, BinaryExpression) and c.operator is operators.eq and isinstance(c.right, BindParameter):
            if getattr(getattr(c.left, "table", None), "name", None) == table:
                row.setdefault(c.left.name, c.right.value)
    return _scopes_from_rows([row])


def _col_non_null(col: str, col_set: set[str], rows: list[dict[str, Any]] | None) -> bool:
    if col not in col_set:
        return False
    if rows is None:
        return True
    return any(r.get(col) is not None for r in rows)


def _virtual_tags_for_insert_rows(
    table: str, cols: list[str] | None, rows: list[dict[str, Any]] | None,
) -> list[str]:
    if cols is None:
        return list(_VIRTUAL_ALL.get(table, ()))
    col_set = set(cols)
    extra: list[str] = []
    if table == "fans":
        if _col_non_null("customs_owed_at", col_set, rows):
            extra.append("fans.customs_owed_at")
        if _col_non_null("custom_nickname", col_set, rows):
            extra.append("fans.custom_nickname")
        if any(_col_non_null(c, col_set, rows) for c in _FAN_ID_VAL_COLS):
            extra.append("fans.identity")
        if _col_non_null("subscription_expires_at", col_set, rows):
            extra.append("fans.subscription")
    elif table == "messages":
        if _col_non_null("mass_run_id", col_set, rows):
            extra.append("messages.mass")
        has_emp = _col_non_null("sent_by_employee_id", col_set, rows)
        has_auto = _col_non_null("automation_kind", col_set, rows)
        if has_emp:
            if rows is None or any(
                r.get("sent_by_employee_id") is not None
                and r.get("mass_run_id") is None
                and r.get("automation_kind") is None
                and (r.get("direction") in (None, "out") or r.get("direction") is _UNKNOWN)
                for r in rows
            ):
                extra.append("messages.chatter_send")
        if has_emp or has_auto:
            extra.append("messages.tx_credit")
        if "is_unsent" in col_set and (rows is None or any(r.get("is_unsent") not in (None, False, 0) for r in rows)):
            extra.append("messages.unsent")
    elif table == "clock_events":
        extra.append("clock_events.lifecycle")
    return extra


def _virtual_tags_for_update_cols(table: str, cols: set[str] | None) -> list[str]:
    if not cols:
        return list(_VIRTUAL_ALL.get(table, ()))
    extra: list[str] = []
    if table == "fans":
        if "customs_owed_at" in cols:
            extra.append("fans.customs_owed_at")
        if cols & _FAN_NICK_COLS:
            extra.append("fans.custom_nickname")
        if cols & _FAN_ID_COLS:
            extra.append("fans.identity")
        if cols & _FAN_SUB_COLS:
            extra.append("fans.subscription")
    elif table == "messages":
        if cols & _MSG_MASS_COLS:
            extra.append("messages.mass")
        if cols & _MSG_CHATTER_COLS:
            extra.append("messages.chatter_send")
        if cols & _MSG_TX_COLS:
            extra.append("messages.tx_credit")
        if "is_unsent" in cols:
            extra.append("messages.unsent")
    elif table == "clock_events":
        if cols != {"last_seen_utc"}:
            extra.append("clock_events.lifecycle")
    return extra


def _virtual_tags_for_sql(
    targets: list[str],
    s: str,
    upper: str,
    is_del: bool,
    head: str,
) -> list[str]:
    extra: list[str] = []
    lower_set = {t.lower() for t in targets}
    single = len(lower_set) == 1
    for t in ("fans", "messages", "clock_events"):
        if t not in lower_set:
            continue
        if not is_del and single and head.startswith("UPDATE"):
            upd_cols = _update_set_cols(_strip_sql_noise(s))
            if t == "clock_events" and upd_cols is None:
                if not _ONLY_LAST_SEEN_UPDATE.search(upper):
                    extra.append("clock_events.lifecycle")
            else:
                extra.extend(_virtual_tags_for_update_cols(t, upd_cols))
        else:
            extra.extend(_VIRTUAL_ALL.get(t, ()))
    return extra


def _orm_obj_scope(obj: Any, *, check_dirty: bool = False) -> tuple[str, int | None] | None:
    if check_dirty:
        st = sa_inspect(obj)
        if ("account_id" in st.attrs and st.attrs["account_id"].history.has_changes()) or (
            "fan_id" in st.attrs and st.attrs["fan_id"].history.has_changes()
        ):
            return None
    aid = getattr(obj, "account_id", None)
    fid = getattr(obj, "fan_id", None)
    if isinstance(aid, str) and aid and isinstance(fid, int) and not isinstance(fid, bool):
        return (aid, fid)
    return None


def _orm_insert_rows(stmt: Any) -> list[dict[str, Any]] | None:
    raw_rows: list[dict] = []
    multi = getattr(stmt, "_multi_values", None)
    if multi:
        for batch in multi:
            for item in batch:
                if not isinstance(item, dict):
                    return None
                raw_rows.append(item)
    else:
        vals = getattr(stmt, "_values", None)
        if isinstance(vals, dict) and vals:
            raw_rows.append(vals)
    if not raw_rows:
        return None
    rows: list[dict[str, Any]] = []
    for r in raw_rows:
        row: dict[str, Any] = {}
        for k, v in r.items():
            name = getattr(k, "name", str(k)).lower()
            if hasattr(v, "value"):
                row[name] = v.value
            elif isinstance(v, (str, int, float, bool, bytes)) or v is None:
                row[name] = v
            else:
                row[name] = _UNKNOWN
        rows.append(row)
    return rows



def _emit_orm_bucket(
    session: Session,
    tables: set[str],
    scoped: dict[str, set[tuple[str, int | None]] | None],
    *,
    mutation: bool,
    delete: bool,
) -> None:
    for t in tables:
        sc = scoped.get(t) if t in _SCOPED_TABLES else None
        fsc = frozenset(sc) if sc else None
        _record_dirty(session.info, (t,), mutation=mutation, delete=delete, scopes=fsc)
        invalidate_tables((t,), mutation=mutation, delete=delete, scopes=fsc)


def _add_scope(
    scoped: dict[str, set[tuple[str, int | None]] | None],
    t: str,
    pair: tuple[str, int | None] | None,
) -> None:
    if t not in _SCOPED_TABLES:
        return
    if pair is None:
        scoped[t] = None
    elif t in scoped:
        if scoped[t] is not None:
            scoped[t].add(pair)
    else:
        scoped[t] = {pair}


def _on_after_flush(session: Session) -> None:
    ins: set[str] = set()
    ins_sc: dict[str, set[tuple[str, int | None]] | None] = {}
    mut: set[str] = set()
    mut_sc: dict[str, set[tuple[str, int | None]] | None] = {}
    dels: set[str] = set()
    del_sc: dict[str, set[tuple[str, int | None]] | None] = {}
    for obj in session.new:
        t = getattr(obj, "__tablename__", None)
        if t:
            ins.add(t)
            pair = _orm_obj_scope(obj)
            _add_scope(ins_sc, t, pair)
            if t in _VIRTUAL_ALL:
                row = {k: v for k, v in sa_inspect(obj).dict.items() if not k.startswith("_")}
                for tag in _virtual_tags_for_insert_rows(t, list(row), [row]):
                    ins.add(tag)
                    _add_scope(ins_sc, tag, pair)
    for obj in session.dirty:
        t = getattr(obj, "__tablename__", None)
        if t:
            mut.add(t)
            pair = _orm_obj_scope(obj, check_dirty=True)
            _add_scope(mut_sc, t, pair)
            if t in _VIRTUAL_ALL:
                changed = {a.key for a in sa_inspect(obj).attrs if a.history.has_changes()}
                for tag in _virtual_tags_for_update_cols(t, changed) if changed else ():
                    mut.add(tag)
                    _add_scope(mut_sc, tag, pair)
    for obj in session.deleted:
        t = getattr(obj, "__tablename__", None)
        if t:
            dels.add(t)
            pair = _orm_obj_scope(obj)
            _add_scope(del_sc, t, pair)
            for vtag in _VIRTUAL_ALL.get(t, ()):
                dels.add(vtag)
                _add_scope(del_sc, vtag, pair)
    if ins:
        _emit_orm_bucket(session, ins, ins_sc, mutation=False, delete=False)
    if mut:
        _emit_orm_bucket(session, mut, mut_sc, mutation=True, delete=False)
    if dels:
        _emit_orm_bucket(session, dels, del_sc, mutation=True, delete=True)


def _on_do_orm_execute(state) -> None:
    if state.is_select:
        return
    stmt = state.statement
    if isinstance(stmt, TextClause):
        _on_sql(state.session.info, stmt.text)
        return
    t = getattr(getattr(stmt, "table", None), "name", None)
    if not t:
        return
    post = getattr(stmt, "_post_values_clause", None)
    if post is not None and type(post).__name__ == "OnConflictDoNothing":
        state.session.info.setdefault("read_cache_uncommitted", set()).add(t.lower())
        return
    kind = type(stmt).__name__.lower()
    is_del = "delete" in kind
    is_mut = is_del or "update" in kind or post is not None
    tags = [t]
    vals = (getattr(stmt, "_values", None) or ()) if "update" in kind else ()
    upd_cols: set[str] | None = {getattr(k, "name", str(k)).lower() for k in vals} or None
    rows = _orm_insert_rows(stmt) if "insert" in kind else None
    if is_del:
        tags.extend(_VIRTUAL_ALL.get(t, ()))
    elif t in ("fans", "messages", "clock_events"):
        if "insert" in kind:
            ins_cols = list({k for r in rows for k in r}) if rows else None
            extra = set(_virtual_tags_for_insert_rows(t, ins_cols, rows))
            if post is not None:
                upd_pairs = getattr(post, "update_values_to_set", None) or ()
                upd_cols = {getattr(k, "name", str(k)).lower() for k, _ in upd_pairs} if upd_pairs else None
                extra.update(_virtual_tags_for_update_cols(t, upd_cols))
            tags.extend(extra)
        elif "update" in kind:
            tags.extend(_virtual_tags_for_update_cols(t, upd_cols))
        else:
            tags.extend(_VIRTUAL_ALL.get(t, ()))
    scopes = None
    if t in _SCOPED_TABLES:
        if "insert" in kind:
            scopes = _scopes_from_rows(rows)
        elif "update" in kind:
            scopes = _scopes_from_update_stmt(stmt, t, state.parameters, upd_cols)
    _record_dirty(state.session.info, tags, mutation=is_mut, delete=is_del, scopes=scopes)
    invalidate_tables(tags, mutation=is_mut, delete=is_del, scopes=scopes)


def _on_after_commit(session: Session) -> None:
    _flush_dirty(session.info)


def _on_after_rollback(session: Session) -> None:
    _flush_dirty(dict(session.info) if session.in_nested_transaction() else session.info, rollback=True)


class _SqlWritePlan(NamedTuple):
    sql: str
    is_del: bool
    is_ignore: bool
    is_mut: bool
    targets: tuple[str, ...]
    static_vtags: tuple[str, ...]
    ins_t: str | None
    upd_t: str | None


@lru_cache(maxsize=512)
def _sql_write_plan(statement: str, parsed_target: str | None) -> _SqlWritePlan | None:
    s = statement if parsed_target is not None else _LEAD_SQL.sub("", statement, count=1)
    head = s[:12].upper()
    if head.startswith(("SELECT", "PRAGMA", "BEGIN", "SAVEPOINT", "RELEASE", "EXPLAIN", "COMMIT", "ROLLBACK")):
        return None
    if not head.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE", "WITH")):
        return None
    is_with = head.startswith("WITH")
    cleaned = _strip_sql_noise(s) if is_with else s
    if is_with and _WITH_DML.search(cleaned) is None:
        return None
    upper = cleaned.upper()
    is_del = head.startswith("DELETE") or (is_with and _WITH_DEL.search(cleaned) is not None)
    is_ignore = head.startswith("INSERT") and (
        ("ON CONFLICT" in upper and "DO NOTHING" in upper) or "OR IGNORE" in upper[:24]
    )
    is_mut = (
        is_del
        or head.startswith(("UPDATE", "REPLACE"))
        or (is_with and _WITH_MUT.search(cleaned) is not None)
        or (head.startswith("INSERT") and "ON CONFLICT" in upper and "DO UPDATE" in upper)
    )
    targets = (parsed_target,) if parsed_target is not None else tuple(_DML_TARGET.findall(cleaned))
    if not targets:
        return _SqlWritePlan(s, is_del, is_ignore, is_mut, (), (), None, None)
    t0 = targets[0].lower() if len(targets) == 1 else ""
    ins_t = t0 if t0 and head.startswith("INSERT") and (t0 in _SCOPED_TABLES or t0 in _VIRTUAL_ALL) else None
    upd_t = t0 if t0 and head.startswith("UPDATE") and t0 in _SCOPED_TABLES else None
    if ins_t in ("fans", "messages", "clock_events") and not is_del:
        static_vtags = ()
        if "ON CONFLICT" in upper and "DO UPDATE" in upper:
            tail = _insert_plan(s)[3] or cleaned
            do_m = _DO_UPDATE_RE.search(tail)
            static_vtags = tuple(_virtual_tags_for_update_cols(
                ins_t, _update_set_cols(_strip_sql_noise(tail[do_m.end():])) if do_m else None))
    else:
        static_vtags = tuple(_virtual_tags_for_sql(list(targets), s, upper, is_del, head))
    return _SqlWritePlan(s, is_del, is_ignore, is_mut, targets, static_vtags, ins_t, upd_t)


def _on_sql(
    info: dict | None,
    statement: str,
    *,
    conn: Any = None,
    defer_ignore: bool = False,
    parsed_target: str | None = None,
    params: Any = None,
    many: bool = False,
) -> None:
    plan = _sql_write_plan(statement, parsed_target)
    if plan is None:
        return
    s, is_del, is_ignore, is_mut, targets, static_vtags, ins_t, upd_t = plan
    if info is None:
        info = _cinfo(conn)
    if targets:
        scopes, extra = None, static_vtags
        if ins_t is not None:
            ins_cols, ins_rows, _ = _parse_insert(s, params, many)
            if ins_t in _SCOPED_TABLES:
                scopes = _scopes_from_rows(ins_rows)
            if ins_t in ("fans", "messages", "clock_events") and not is_del:
                row_tags = _virtual_tags_for_insert_rows(ins_t, ins_cols, ins_rows)
                extra = tuple(dict.fromkeys((*row_tags, *static_vtags))) if static_vtags else tuple(row_tags)
        elif upd_t is not None:
            scopes = _scopes_from_update_sql(s, upd_t, params, many)
        all_targets = (*targets, *extra) if extra else targets
        if defer_ignore and is_ignore:
            info["read_cache_pending_ignore"] = (all_targets, scopes)
            return
        _record_dirty(info, all_targets, mutation=is_mut, delete=is_del, scopes=scopes)
        invalidate_tables(all_targets, mutation=is_mut, delete=is_del, scopes=scopes)
    else:
        info.setdefault("read_cache_dirty", set()).add("*")
        invalidate_all()


class _Observer:
    def on_after_flush(self, session: Session) -> None:
        _on_after_flush(session)

    def on_do_orm_execute(self, state) -> None:
        _on_do_orm_execute(state)

    def on_after_commit(self, session: Session) -> None:
        _on_after_commit(session)

    def on_after_rollback(self, session: Session) -> None:
        _on_after_rollback(session)

    def on_before_write_sql(self, conn, statement: str, target: str | None, params: Any = None, many: bool = False) -> None:
        info = _conn_info.get(id(conn))
        if info is not None:
            info.pop("read_cache_pending_ignore", None)
        _on_sql(info, statement, conn=conn, defer_ignore=True, parsed_target=target, params=params, many=many)

    def has_pending(self, cid: int) -> bool:
        return cid in _conn_info

    def on_after_cursor_execute(
        self, conn, cursor, *, is_commit: bool, is_rollback: bool, to_savepoint: bool = False,
    ) -> None:
        info = _conn_info.get(id(conn))
        if info is not None:
            pending = info.pop("read_cache_pending_ignore", None)
            if pending and getattr(cursor, "rowcount", -1) != 0:
                p_targets, p_scopes = pending
                _record_dirty(info, p_targets, mutation=False, delete=False, scopes=p_scopes)
                invalidate_tables(p_targets, mutation=False, delete=False, scopes=p_scopes)
        if to_savepoint:
            if info is not None:
                _flush_dirty(dict(info), rollback=True)
        elif is_commit or is_rollback:
            popped = _pop_cinfo(conn)
            if popped is not None:
                _flush_dirty(popped, rollback=is_rollback)

    def on_engine_commit(self, conn) -> None:
        popped = _pop_cinfo(conn)
        if popped is not None:
            _flush_dirty(popped)

    def on_engine_rollback(self, conn) -> None:
        popped = _pop_cinfo(conn)
        if popped is not None:
            _flush_dirty(popped, rollback=True)

    def on_invalidate_all(self) -> None:
        invalidate_all()

    def on_tables_invalidated(self, tables: Iterable[str]) -> None:
        expanded: list[str] = []
        for raw in tables:
            t = raw.lower()
            expanded.append(t)
            expanded.extend(_VIRTUAL_ALL.get(t, ()))
        invalidate_tables(expanded, mutation=True, delete=True)


permission_cache.register_write_observer(_Observer())
