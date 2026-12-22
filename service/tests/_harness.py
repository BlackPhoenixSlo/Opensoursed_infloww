#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import atexit
import contextlib
import fcntl
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
import weakref
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SERVICE = _REPO_ROOT / "service"
for _p in (_REPO_ROOT, _SERVICE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

def perf_path(path: Path) -> Path:
    from db.engine import perf_db_path
    return perf_db_path(f"sqlite:///{path}")


def cleanup_db(path: Path) -> None:
    for p in (path, perf_path(path)):
        for suffix in ("", "-wal", "-shm", "-journal"):
            Path(f"{p}{suffix}").unlink(missing_ok=True)


# Bind a temp DB before any engine import: engine/alembic fall back to the prod DB if the env is unset.
DB_PATH = Path(tempfile.gettempdir()) / f"chatterly_test_{uuid.uuid4().hex}.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{DB_PATH}"
os.environ["CHATTERLY_DB_URL"] = f"sqlite:///{DB_PATH}"
atexit.register(cleanup_db, DB_PATH)
os.environ["SHARE_TOKEN"] = ""
# Server startup early-returns in test mode instead of spawning WS pump / ingest supervisors.
os.environ["CHATTERLY_TEST_MODE"] = "1"
# run() gives every case its own event loop, so no DB connection may persist across cases.
os.environ["CHATTERLY_DB_NULLPOOL"] = "1"
os.environ.pop("INFLOWW_PROXIES", None)
os.environ.pop("PROXY_HOLDS_DIR", None)
os.environ.setdefault("SESSION_SECRET", "test-session-secret-not-for-prod")
os.environ.setdefault("CHATTER_SESSION_SECRET", "test-chatter-secret-not-for-prod")
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password")
os.environ.setdefault("DEEPSEEK_API_KEY", "test-deepseek-key")
# A resolving Anthropic key changes help_assistant's default model; keep it empty so a developer's service/.env cannot leak in. An exported TypeSafe key would make paid Jev calls: forced empty.
_HERMETIC_KEYS = ("ANTHROPIC_API_KEY", "HELP_ASSISTANT_ANTHROPIC_KEY", "TYPESAFE_API_KEY")
for _k in _HERMETIC_KEYS:
    os.environ.setdefault(_k, "")
os.environ["TYPESAFE_API_KEY"] = ""
os.environ.setdefault("VAPID_KEY_FILE", str(Path(tempfile.gettempdir()) / f"vapid_test_{uuid.uuid4().hex}.pem"))
os.environ.setdefault("FANVUE_TOKEN_KEY_FILE", str(Path(tempfile.gettempdir()) / f"fanvue_key_test_{uuid.uuid4().hex}"))
os.environ.setdefault("APNS_CONFIG_FILE", str(Path(tempfile.gettempdir()) / f"apns_test_{uuid.uuid4().hex}.json"))


_ANCHOR_CONN: sqlite3.Connection | None = None
_ANCHOR_KEY: tuple[int, int] | None = None
_ANCHOR_ON = False
_LOOP_POOL = None


def _db_file_key() -> tuple[int, int] | None:
    try:
        st = DB_PATH.stat()
        return (st.st_dev, st.st_ino)
    except OSError:
        return None


def _close_anchor() -> None:
    global _ANCHOR_CONN, _ANCHOR_KEY
    if _ANCHOR_CONN is not None:
        with contextlib.suppress(sqlite3.Error):
            _ANCHOR_CONN.close()
        _ANCHOR_CONN = None
        _ANCHOR_KEY = None


def _open_anchor() -> None:
    global _ANCHOR_CONN, _ANCHOR_KEY
    _close_anchor()
    try:
        con = sqlite3.connect(f"{DB_PATH.as_uri()}?mode=rw", uri=True, timeout=30, isolation_level=None)
    except sqlite3.Error:
        return
    try:
        con.execute("PRAGMA busy_timeout=30000")
        con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    except sqlite3.Error:
        con.close()
        return
    _ANCHOR_CONN, _ANCHOR_KEY = con, _db_file_key()


def _close_dead_record(record) -> None:
    dbapi = record.dbapi_connection
    if dbapi is None:
        return
    try:
        drv = dbapi._connection
        if drv is not None:
            raw_sql = drv._connection
            drv._stop_running()
            if drv.is_alive():
                drv.join(timeout=2.0)
            if raw_sql is not None:
                raw_sql.close()
            drv._connection = None
    except sqlite3.Error:
        pass
    finally:
        record.dbapi_connection = None


async def _close_live_record(record) -> None:
    dbapi = record.dbapi_connection
    if dbapi is None:
        return
    try:
        drv = dbapi._connection
        if drv is not None:
            await drv.close()
    except (sqlite3.Error, ValueError):
        pass
    finally:
        record.dbapi_connection = None


def _running_loop():
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _make_loop_pool(old_pool):
    from sqlalchemy.pool import Pool

    class _LoopPool(Pool):
        def __init__(self, creator, **kw):
            super().__init__(creator, **kw)
            # GC can finalize a leaked fairy while _mu is held; its checkin re-enters _do_return_conn on this thread.
            self._mu = threading.RLock()
            self._idle: dict[int, tuple[weakref.ref, list]] = {}

        def _purge_dead(self) -> None:
            dead = []
            with self._mu:
                for lid, entry in list(self._idle.items()):
                    lp = entry[0]()
                    if lp is None or lp.is_closed():
                        dead.extend(entry[1])
                        if self._idle.get(lid) is entry:
                            del self._idle[lid]
            for rec in dead:
                _close_dead_record(rec)

        def _do_get(self):
            if _ANCHOR_ON and _db_file_key() != _ANCHOR_KEY:
                self.dispose()
            self._purge_dead()
            loop = _running_loop()
            if loop is not None:
                lid = id(loop)
                with self._mu:
                    entry = self._idle.get(lid)
                    if entry and entry[1]:
                        return entry[1].pop()
            return self._create_connection()

        def _do_return_conn(self, record) -> None:
            loop = _running_loop()
            if loop is None or loop.is_closed():
                _close_dead_record(record)
                return
            lid = id(loop)
            fresh = (weakref.ref(loop), [record])
            with self._mu:
                entry = self._idle.get(lid)
                if entry is None or entry[0]() is not loop:
                    self._idle[lid] = fresh
                    return
                if len(entry[1]) < 4:
                    entry[1].append(record)
                    return
            record.close()

        async def dispose_current_loop(self) -> None:
            loop = _running_loop()
            if loop is None:
                return
            with self._mu:
                entry = self._idle.pop(id(loop), None)
            if entry:
                for rec in entry[1]:
                    await _close_live_record(rec)

        def dispose(self) -> None:
            empty: dict[int, tuple[weakref.ref, list]] = {}
            with self._mu:
                old, self._idle = self._idle, empty
            for _lref, recs in old.values():
                for rec in recs:
                    _close_dead_record(rec)
            if _ANCHOR_ON:
                _open_anchor()
            else:
                _close_anchor()

        def recreate(self):
            global _LOOP_POOL
            new_pool = _LoopPool(
                self._creator,
                echo=self.echo,
                logging_name=self._orig_logging_name,
                reset_on_return=self._reset_on_return,
                pre_ping=self._pre_ping,
                _dispatch=self.dispatch,
                dialect=self._dialect,
            )
            _LOOP_POOL = new_pool
            return new_pool

        def status(self) -> str:
            return "_LoopPool"

    return _LoopPool(
        old_pool._creator,
        echo=old_pool.echo,
        logging_name=old_pool._orig_logging_name,
        reset_on_return=old_pool._reset_on_return,
        pre_ping=old_pool._pre_ping,
        _dispatch=old_pool.dispatch,
        dialect=old_pool._dialect,
    )


def _schema_key() -> str:
    import aiosqlite
    import sqlalchemy

    h = hashlib.sha256(f"{sqlite3.sqlite_version}:{sqlalchemy.__version__}:{aiosqlite.__version__}".encode())
    paths = {p for p in _SERVICE.rglob("*.py") if p.relative_to(_SERVICE).parts[0] != "tests"}
    paths |= {p for p in (_SERVICE / "db").rglob("*") if p.is_file()}
    paths.add(Path(__file__).resolve())
    for p in sorted(p for p in paths if "__pycache__" not in p.parts):
        h.update(str(p.relative_to(_SERVICE)).encode())
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:16]


def _prune_old_templates(tmp_dir: Path, keep_name: str) -> None:
    cutoff = time.time() - 7200
    for p in tmp_dir.glob("chatterly_tpl_*"):
        if (p.name in (keep_name, f"{keep_name}.lock", perf_path(Path(keep_name)).name)
                or p.stem == Path(keep_name).stem):
            continue
        with contextlib.suppress(OSError):
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)


def _teardown_harness() -> None:
    global _ANCHOR_ON
    _ANCHOR_ON = False
    if _LOOP_POOL is not None:
        _LOOP_POOL.dispose()
    _close_anchor()


def _adopt_template(tpl: Path) -> bool:
    try:
        shutil.copyfile(perf_path(tpl), perf_path(DB_PATH))
        shutil.copyfile(tpl, DB_PATH)
    except FileNotFoundError:
        cleanup_db(DB_PATH)
        return False
    for p in (tpl, perf_path(tpl)):
        with contextlib.suppress(OSError):
            os.utime(p)
    import db.models  # noqa: F401
    from sqlalchemy import create_engine, inspect
    db_engine = sys.modules["db.engine"]
    db_engine.perf_doc_seq_index = False
    for path in (DB_PATH, perf_path(DB_PATH)):
        eng = create_engine(f"sqlite:///{path}")
        try:
            insp = inspect(eng)
            if "perf_events" in insp.get_table_names():
                db_engine.perf_doc_seq_index = db_engine.perf_doc_seq_index_ok(insp)
                break
        finally:
            eng.dispose()
    return True


def _init_from_template(init_db, creator_links) -> None:
    default_url = f"sqlite+aiosqlite:///{DB_PATH}"
    if (os.environ.get("DATABASE_URL") != default_url or DB_PATH.exists()
            or os.environ.get("CHATTERLY_NO_TEMPLATE_DB") == "1"):
        asyncio.run(init_db())
        creator_links.install(os.environ["CHATTERLY_DB_URL"])
        return
    tpl = Path(tempfile.gettempdir()) / f"chatterly_tpl_{_schema_key()}.db"
    if _adopt_template(tpl):
        return
    lock_path = tpl.with_suffix(".lock")
    with open(lock_path, "wb") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        if _adopt_template(tpl):
            return
        _prune_old_templates(tpl.parent, tpl.name)
        asyncio.run(init_db())
        creator_links.install(os.environ["CHATTERLY_DB_URL"])
        for src, dst in ((perf_path(DB_PATH), perf_path(tpl)), (DB_PATH, tpl)):
            with contextlib.closing(sqlite3.connect(src, timeout=30, isolation_level=None)) as con:
                con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            tmp = dst.with_name(f"{dst.name}.{os.getpid()}.tmp")
            try:
                shutil.copyfile(src, tmp)
                os.replace(tmp, dst)
            except OSError:
                tmp.unlink(missing_ok=True)


def bootstrap() -> None:
    global _ANCHOR_ON, _LOOP_POOL
    from db.engine import engine as async_engine, init_db  # noqa: E402 — env already bound above
    from sqlalchemy.pool import NullPool

    try:
        import secrets_store
        _store_dir = Path(tempfile.mkdtemp(prefix="harness_secrets_"))
        atexit.register(shutil.rmtree, _store_dir, True)
        secrets_store._DIR = _store_dir
        secrets_store._PATH = _store_dir / "secrets.json"
        secrets_store._CACHE = None
    except Exception:
        pass

    import llm_providers
    _file_backed = llm_providers._api_key

    def _api_key(env_name: str) -> str:
        if env_name in _HERMETIC_KEYS:
            import secrets_store
            return (secrets_store.stored(env_name)
                    or os.environ.get(env_name, "")).strip()
        return _file_backed(env_name)
    llm_providers._api_key = _api_key

    from automations import _jev, _router_jev, _text_jev
    _real_client = _jev.client

    def _faked_client_or_no_key(key: str):
        if _jev.client is _real_client:
            raise _router_jev.GateError("no TypeSafe key in tests")
        return _jev.wcfi_client(key)
    _text_jev._client = _faked_client_or_no_key

    import creator_links
    _init_from_template(init_db, creator_links)
    no_pool = os.environ.get("CHATTERLY_DB_NO_LOOP_POOL") == "1"
    if (not no_pool and os.environ.get("DATABASE_URL") == f"sqlite+aiosqlite:///{DB_PATH}"
            and not _ANCHOR_ON):
        _ANCHOR_ON = True
        _open_anchor()
    if not no_pool and isinstance(async_engine.sync_engine.pool, NullPool):
        _LOOP_POOL = _make_loop_pool(async_engine.sync_engine.pool)
        async_engine.sync_engine.pool = _LOOP_POOL
    atexit.register(_teardown_harness)
    import runtime_switches
    async def _load_switches():
        try:
            await runtime_switches.load()
        finally:
            if _LOOP_POOL is not None:
                await _LOOP_POOL.dispose_current_loop()
    asyncio.run(_load_switches())


def send_restart(url: str) -> int:
    import send_ops
    for fd in send_ops._boot_locks.values():
        os.close(fd)
    send_ops._boot_locks.clear()
    send_ops.BOOT_ID = uuid.uuid4().hex
    send_ops.install(url)
    return send_ops.recover_orphans()


async def call_route(fn, *args, **kwargs):
    from starlette.background import BackgroundTasks
    later = BackgroundTasks()
    out = await fn(*args, later=later, **kwargs)
    await later()
    return out


async def seed_owed(account_id: str, fans, *, unread=(), muted=()) -> None:
    from datetime import datetime, timedelta
    import accounts_admin_api
    from db.engine import get_session
    from db.models import Account, Chat, Fan, Message
    aid, at = str(account_id), datetime.utcnow() - timedelta(minutes=1)
    async with get_session() as s:
        if await s.get(Account, aid) is None:
            s.add(Account(id=aid, nickname=aid))
        for fid in fans:
            await s.merge(Fan(account_id=aid, fan_id=fid, is_muted=fid in muted))
            await s.merge(Message(account_id=aid, fan_id=fid, message_id=fid * 10, direction="in", body="hi",
                                  created_at=at))
            await s.merge(Chat(account_id=aid, fan_id=fid, last_message_id=fid * 10, last_message_at=at,
                               last_message_preview="hi", unread_count=1 if fid in unread else 0))
        await s.commit()
    accounts_admin_api._owed_memo.pop(aid, None)


def wipe_chats(account_id: str) -> None:
    with contextlib.closing(sqlite3.connect(str(DB_PATH), timeout=30)) as con:
        for table in ("chats", "messages", "fans"):
            con.execute(f"DELETE FROM {table} WHERE account_id = ?", (str(account_id),))
        con.commit()


async def amber_settled() -> None:
    while pending := [t for t in asyncio.all_tasks()
                      if getattr(t.get_coro(), "__qualname__", "") == "_amber_refresh" and not t.done()]:
        await asyncio.gather(*pending)


def unpace_of_writes(fn) -> None:
    kw = fn.__kwdefaults__ or {}
    assert "min_gap_s" in kw, f"{fn.__qualname__} has no min_gap_s keyword default to zero"
    kw["min_gap_s"] = 0.0


def reports_see_db_accounts() -> None:
    import _db_accounts_live
    _db_accounts_live.install()


def make_client():
    from fastapi.testclient import TestClient  # noqa: E402
    import server  # noqa: E402 — registers routers + middleware

    async def _noop_async(*_a, **_k):  # pragma: no cover
        return None

    if hasattr(server, "_start_event_pumps"):
        server._start_event_pumps = _noop_async  # type: ignore[attr-defined]
    live_rev = getattr(server, "live_rev", None)
    if live_rev is not None and hasattr(live_rev, "refresh"):
        try:
            live_rev.refresh = lambda *_a, **_k: None  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    return TestClient(server.app)


@contextlib.contextmanager
def slot_lost_at_hold(module, n: int):
    import run_slot
    real, calls = module.hold_with_typing, [0]

    async def _hold(*a, **k):
        calls[0] += 1
        if calls[0] >= n:
            raise run_slot.SlotLost("test: take-back budget spent")
        return await real(*a, **k)
    module.hold_with_typing = _hold
    try:
        yield calls
    finally:
        module.hold_with_typing = real


@contextlib.contextmanager
def log_lines(name: str):
    import logging
    got: list[str] = []
    h = logging.Handler(logging.DEBUG)
    h.emit = lambda r: got.append(r.getMessage())
    log = logging.getLogger(name)
    level = log.level
    log.setLevel(logging.DEBUG)
    log.addHandler(h)
    try:
        yield got
    finally:
        log.removeHandler(h)
        log.setLevel(level)


def parking_chat(fake, n=1):
    calls = [0]

    async def chat(**kw):
        calls[0] += 1
        if (n(kw) if callable(n) else calls[0] == n) and not chat.parked.is_set():
            chat.parked.set()
            await chat.go.wait()
        return await fake(**kw)
    chat.parked, chat.go = asyncio.Event(), asyncio.Event()
    return chat


async def slot_parked(run, chat, *, keep_s: float = 0.0, wait_s: float = 5.0):
    import run_slot
    pool, took = run_slot.SlotPool(1), []

    async def first():
        async with run_slot.hold(pool):
            return await run()

    async def second():
        async with run_slot.hold(pool):
            took.append(True)
            chat.go.set()
            await asyncio.sleep(keep_s)

    task = asyncio.create_task(first())
    try:
        await asyncio.wait_for(chat.parked.wait(), wait_s)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(second(), wait_s + keep_s)
    finally:
        chat.go.set()
    (res,) = await asyncio.gather(task, return_exceptions=True)
    assert took, "no second run got the slot while the model answered: the wait pinned it"
    if isinstance(res, BaseException):
        raise res
    return res


def of_promo_view(p: dict) -> dict:
    v, cap, n = dict(p), int(p.get("subscribeCounts") or 0), int(p.get("claimsCount") or 0)
    if cap > 0:
        v["subscribeCounts"] = max(cap - n, 0)
    if p.get("isFinished") or cap > 0 and n >= cap:
        v["canClaim"] = False
    else:
        v.setdefault("canClaim", True)
    return v


FLEET = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "deploy", "fleet")


def fleet_only(fn):
    fn._fleet_only = True
    return fn


def xfail(reason: str, strict: bool = True):
    def deco(fn):
        fn._xfail_reason = reason
        fn._xfail_strict = strict
        return fn
    return deco


def _module_cases(depth: int = 2) -> list:
    caller = sys._getframe(depth).f_globals
    here = caller.get("__name__")
    found = [v for k, v in caller.items()
             if k.startswith("case_") and callable(v) and getattr(v, "__module__", None) == here]
    return sorted(found, key=lambda f: getattr(getattr(f, "__code__", None), "co_firstlineno", 0))


def run(*cases) -> None:
    """Run independent case callables; collect ALL failures; exit 1 if any.

    Cases may be sync or async (coroutine fns). Failures don't short-circuit,
    so one run surfaces every regression — matching test_chatter_auth.py.

    Call `run()` with NO arguments to run every `case_*` in the module, in
    definition order — that is the preferred form, because a hand-maintained
    argument list is bookkeeping whose failure mode is SILENTLY NOT RUNNING YOUR
    TEST. Two cases were written, committed and never executed that way
    (test_vault_scripts.py), and the same list swallowed two more the day this
    guard was written.

    An explicit `run(a, b, ...)` still works — ordering sometimes matters — but a
    `case_*` defined in the module and missing from the list is now a hard error
    rather than a silent skip. To keep one out of the run deliberately, give it a
    name that does not start with `case_`.
    """
    if not cases:
        cases = tuple(_module_cases())
    else:
        listed = {getattr(c, "__name__", None) for c in cases}
        missing = [f.__name__ for f in _module_cases() if f.__name__ not in listed]
        if missing:
            print(f"[FAIL] {len(missing)} case(s) defined but never registered with run():")
            for name in missing:
                print(f"    - {name}")
            print("Add them, or call run() with no arguments to collect them automatically.")
            sys.exit(1)
    if not os.path.isdir(FLEET):
        for c in cases:
            if getattr(c, "_fleet_only", False):
                print(f"[fleet-only] {c.__name__}: no deploy/fleet in this tree")
        cases = tuple(c for c in cases if not getattr(c, "_fleet_only", False))

    async def _run_async(coro):
        try:
            return await coro
        finally:
            if _LOOP_POOL is not None:
                await _LOOP_POOL.dispose_current_loop()

    failures: list[tuple[str, str]] = []
    for case in cases:
        name = getattr(case, "__name__", repr(case))
        reason = getattr(case, "_xfail_reason", None)
        try:
            result = case()
            if asyncio.iscoroutine(result):
                asyncio.run(_run_async(result))
        except AssertionError as exc:
            if reason is not None:
                print(f"[xfail] {name} — {reason}")
                continue
            failures.append((name, str(exc) or "assertion failed"))
        except Exception as exc:  # noqa: BLE001 — surface, don't crash the run
            if reason is not None:
                print(f"[xfail] {name} — {reason}")
                continue
            failures.append((name, f"ERROR: {exc!r}"))
        else:
            if reason is not None:
                if not getattr(case, "_xfail_strict", True):
                    print(f"[xpass] {name} — intermittent; still marked xfail ({reason})")
                    continue
                failures.append((name, f"XPASS: marked xfail ({reason}) but PASSED — drop the marker"))
                continue
            print(f"[ok] {name}")
    for name, msg in failures:
        print(f"[FAIL] {name}: {msg}")
    if failures:
        print(f"{len(failures)} case(s) failed")
        sys.exit(1)
    print("all cases passed")
