"""SLOP_SQL_COUNT=1 (a scenario's RELAY_ENV): every statement, BEGIN, COMMIT and write lock of the relay, counted at
the sqlite3 driver (SQLAlchemy async and sync engines, and raw sqlite3), each with the request or task that ran it.
SLOP_REAL_BOOT=1: the relay boots as in production (every background loop runs); the network guard stays on."""
import ast
import asyncio
import contextvars
import functools
import inspect
import itertools
import os
import re
import sqlite3
import sys
import threading
import time
from pathlib import Path

ON = os.environ.get("SLOP_SQL_COUNT") == "1"
_DML = ("INSERT", "UPDATE", "DELETE", "REPLAC")
_DDL = ("CREATE", "DROP", "ALTER", "VACUUM", "REINDE", "ANALYZ")
_ID = re.compile(r"/(?:\d{2,}|[0-9a-fA-F-]{16,}|ofacc[^/]*)(?=/|$)")
_IN = re.compile(r"\(\s*\?(?:\s*,\s*\?)+\s*\)")
_VALUES = re.compile(r"(\(\?…\))(?:\s*,\s*\(\?…\))+")
_TABLE = re.compile(r"\b(?:FROM|INTO|UPDATE|JOIN)\s+\"?([A-Za-z_][\w.]*)", re.I)
_SKIP_FILES = ("engine.py", "write_telemetry.py")
LATE_S = 2.0

_req: contextvars.ContextVar[dict | None] = contextvars.ContextVar("slop_sql_req", default=None)
_who: contextvars.ContextVar[tuple | None] = contextvars.ContextVar("slop_sql_who", default=None)
_seq = itertools.count(1)
_state = {"stage": "boot"}
_events: list[list] = []
_reqs: dict[int, dict] = {}
_sqls: dict[str, int] = {}
_real_connect = sqlite3.connect


def _norm(sql: str) -> str:
    return _VALUES.sub(r"\1", _IN.sub("(?…)", " ".join(sql.split())))


def _sql_id(sql: str) -> int:
    n = _sqls.get(sql)
    return n if n is not None else _sqls.setdefault(sql, len(_sqls))


def _service(code) -> str | None:
    p = code.co_filename
    if "/service/" not in p or p.endswith(_SKIP_FILES):
        return None
    return f"{p.rsplit('/service/', 1)[1]}:{code.co_qualname}"


def _task_site() -> tuple[str | None, str | None, str | None]:
    try:
        task = asyncio.current_task()
    except RuntimeError:
        return None, None, None
    if task is None:
        return None, None, None
    site, site2, c = None, None, task.get_coro()
    root = getattr(c, "__qualname__", type(c).__name__)
    while c is not None:
        code = getattr(c, "cr_code", None) or getattr(c, "ag_code", None) or getattr(c, "gi_code", None)
        s = _service(code) if code is not None else None
        if s:
            site, site2 = s, site
        c = (getattr(c, "cr_await", None) or getattr(c, "ag_await", None) or getattr(c, "gi_yieldfrom", None))
    name = task.get_name()
    return (root if name.startswith("Task-") else name), site, site2


def _thread_site() -> tuple[str | None, str | None]:
    f, got = sys._getframe(2), []
    while f is not None and len(got) < 2:
        s = _service(f.f_code)
        if s and (not got or got[-1] != s):
            got.append(s)
        f = f.f_back
    return (got[0] if got else None), (got[1] if len(got) > 1 else None)


def _owner() -> tuple:
    root, site, site2 = _task_site()
    r = _req.get()
    if r is not None and r["end"] is not None and time.time() - r["end"] > LATE_S:
        r = None
    return (r["id"] if r else 0), root or f"thread:{threading.current_thread().name.split('_')[0]}", site, site2


class _Conn(sqlite3.Connection):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._db = Path(str(a[0] if a else k.get("database"))).name.split("?")[0]
        self._txn = None

    def cursor(self, factory=None):
        return super().cursor(factory or self._cur)

    def _note(self, kind: str, sql: str, ms: float, changed: int, extra=None) -> None:
        w = _who.get()
        if w is None:
            r = _req.get()
            site, site2 = _thread_site()
            w = (r["id"] if r and (r["end"] is None or time.time() - r["end"] <= LATE_S) else 0,
                 f"thread:{threading.current_thread().name.split('_')[0]}", site, site2)
        _events.append([round(time.time(), 4), _state["stage"], *w, kind, _sql_id(_norm(sql)), round(ms, 3), changed,
                        self._db, extra])

    def _end(self, real, kind: str):
        was = self.in_transaction
        t = time.perf_counter()
        out = real()
        if was and not self.in_transaction:
            self._closed(kind, (time.perf_counter() - t) * 1000)
        return out

    def _closed(self, kind: str, ms: float) -> None:
        txn, self._txn = self._txn, None
        self._note(kind, kind, ms, 0)
        if txn and txn["locked"]:
            self._note("TXN", txn["first"], txn["wait"], self.total_changes - txn["tc"],
                       round((time.perf_counter() - txn["t"]) * 1000, 3))

    def commit(self):
        return self._end(super().commit, "COMMIT")

    def rollback(self):
        return self._end(super().rollback, "ROLLBACK")

    def close(self):
        if self.in_transaction:
            self._closed("ROLLBACK", 0.0)
        return super().close()


class _Cur(sqlite3.Cursor):
    def _run(self, real, sql, *a):
        con = self.connection
        head = sql.lstrip()[:16].upper()
        dml = head.startswith((*_DML, *_DDL)) or (head.startswith("WITH") and bool(re.search(r"\b(INSERT|UPDATE|DELETE)\b", sql)))
        pre, tc, t = con.in_transaction, con.total_changes, time.perf_counter()
        try:
            return real(sql, *a)
        finally:
            ms = (time.perf_counter() - t) * 1000
            post = con.in_transaction
            immediate = head.startswith(("BEGIN IMMEDIATE", "BEGIN EXCLUSIVE"))
            if post and not pre:
                con._txn = {"t": t, "tc": tc, "locked": False, "wait": 0.0, "first": sql}
                con._note("BEGIN", sql if head.startswith("BEGIN") else "BEGIN (implicit)", ms if immediate else 0.0, 0)
            txn = con._txn
            if (dml or immediate) and txn is not None and not txn["locked"]:
                txn.update(locked=True, wait=ms, first=sql, t=t)
            if immediate:
                pass
            elif txn is not None and head.startswith(("COMMIT", "END", "ROLLBACK")) and pre and not post:
                con._closed("ROLLBACK" if head.startswith("ROLLBACK") else "COMMIT", ms)
            elif not head.startswith("BEGIN"):
                kind = "PRAGMA" if head.startswith("PRAGMA") else "WRITE" if dml else "READ"
                con._note(kind, sql, ms, con.total_changes - tc)
                if dml and not pre and not post:
                    con._note("TXN", sql, ms, con.total_changes - tc, round(ms, 3))
            elif txn is not None and dml:
                txn["first"] = sql

    def execute(self, sql, *a):
        return self._run(super().execute, sql, *a)

    def executemany(self, sql, *a):
        return self._run(super().executemany, sql, *a)


_Conn._cur = _Cur


@functools.lru_cache
def _counted(base):
    cur = inspect.signature(base.cursor).parameters["factory"].default
    return type("_Counted", (_Conn, base), {"_cur": type("_CountedCur", (_Cur, cur), {})})


def _connect(*a, **k):
    if len(a) < 6:
        k["factory"] = _counted(k["factory"]) if "factory" in k else _Conn
    return _real_connect(*a, **k)


def _install() -> None:
    import sqlite3.dbapi2 as dbapi2

    import aiosqlite.core
    sqlite3.connect = dbapi2.connect = _connect
    real = aiosqlite.core.Connection._execute

    async def _execute(self, fn, *a, **k):
        token = _who.set(_owner())
        try:
            ctx = contextvars.copy_context()
        finally:
            _who.reset(token)
        return await real(self, functools.partial(ctx.run, fn, *a, **k))

    aiosqlite.core.Connection._execute = _execute


if ON:
    _install()


class _Middleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith("/__slop"):
            return await self.app(scope, receive, send)
        r = {"id": next(_seq), "stage": _state["stage"], "method": scope["method"], "path": _ID.sub("/{}", scope["path"]),
             "raw": scope["path"], "status": None, "t": time.time(), "end": None}
        _reqs[r["id"]] = r
        token = _req.set(r)

        async def watched(m):
            if m["type"] == "http.response.start":
                r["status"] = m["status"]
            await send(m)

        try:
            await self.app(scope, receive, watched)
        finally:
            r["end"] = time.time()
            _req.reset(token)


def _original(mod, name: str):
    """`mod.name` as written: service/_run_ui_safe.py swapped it for a no-op."""
    tree = ast.parse(Path(mod.__file__).read_text())
    fn = next(n for n in tree.body if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == name)
    ns: dict = {}
    exec(compile(ast.Module(body=[fn], type_ignores=[]), mod.__file__, "exec"), mod.__dict__, ns)  # noqa: S102
    return ns[name]


def _real_boot() -> None:
    import automation_executor
    import purchase_poll
    import server
    import transaction_ingest
    os.environ["CHATTERLY_TEST_MODE"] = "0"
    for mod, name in ((automation_executor, "automation_supervisor"), (transaction_ingest, "start_supervisor"),
                      (purchase_poll, "start_fast_poll"), (server, "_pump_supervisor")):
        setattr(mod, name, _original(mod, name))


def wire(app, loopback, _relay) -> None:
    if not ON:
        return
    from fastapi import Request

    if os.environ.get("SLOP_REAL_BOOT") == "1":
        _real_boot()

    async def stage(request: Request) -> dict:
        loopback(request)
        _state["stage"] = request.query_params["name"]
        return {"events": len(_events)}

    async def dump(request: Request) -> dict:
        loopback(request)
        return {"events": list(_events), "reqs": list(_reqs.values()),
                "sqls": sorted(_sqls, key=_sqls.get)}

    app.add_api_route("/__slop/sql/stage", stage, methods=["POST"])
    app.add_api_route("/__slop/sql", dump, methods=["GET"])
    app.add_middleware(_Middleware)
