from __future__ import annotations

import asyncio
import collections
import contextvars
import dataclasses
import json
import os
import re
import runpy
import signal
import sys
import threading
import time
from pathlib import Path

ROOT = Path(os.environ["DEMO_SHOTS_ROOT"])
runpy.run_path(str(ROOT / "scripts/demo-shots/net_guard.py"))
TMP = Path(os.environ["DEMO_SHOTS_TMP"])
os.environ["BIO_FILES_DIR"] = str(TMP / "bio_files")
sys.path.insert(0, str(ROOT / "service"))

import secrets_store  # noqa: E402
secrets_store._DIR = TMP / "secrets"
secrets_store._PATH = secrets_store._DIR / "secrets.json"
secrets_store._CACHE = None
import accounts as _accounts  # noqa: E402
_accounts.SESSIONS_DIR = TMP / "sessions"
_accounts.ACCOUNTS_DIR = _accounts.SESSIONS_DIR / "accounts"
_accounts.ACTIVE_FILE = _accounts.SESSIONS_DIR / "active.json"
_accounts.MIGRATED_MARKER = _accounts.SESSIONS_DIR / ".migrated"
_accounts.ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)
_accounts.MIGRATED_MARKER.write_text("automation-cost")
import of_client as _of_client  # noqa: E402
_of_client.SESSIONS_DIR = _accounts.SESSIONS_DIR
import session_bootstrap as _session_bootstrap  # noqa: E402
_session_bootstrap.SESSIONS_DIR = _accounts.SESSIONS_DIR
import db.import_legacy as _import_legacy  # noqa: E402
_import_legacy.SESSIONS_DIR = _accounts.SESSIONS_DIR
_import_legacy.ACCOUNTS_DIR = _accounts.ACCOUNTS_DIR
_import_legacy.ACTIVE_FILE = _accounts.ACTIVE_FILE
_import_legacy.PROXIES_FILE = TMP / "proxies.json"
import proxies as _proxies  # noqa: E402
_proxies.REGISTRY_PATH = _import_legacy.PROXIES_FILE
import proxy_probe as _proxy_probe  # noqa: E402
_proxy_probe.TRACE_URL = os.environ["OF_API_ORIGIN"] + "/cdn-cgi/trace"

import llm_providers  # noqa: E402
if os.environ.get("BENCH_LLM_URL"):
    for _k, _p in list(llm_providers.PROVIDERS.items()):
        llm_providers.PROVIDERS[_k] = dataclasses.replace(_p, base_url=os.environ["BENCH_LLM_URL"])

import of_call_counter  # noqa: E402

BENCH = contextvars.ContextVar("bench_label", default="")
CPU: dict[str, float] = collections.defaultdict(float)
STEPS: dict[str, int] = collections.defaultdict(int)
SLOW: dict[str, float] = collections.defaultdict(float)
SQL: dict[str, int] = collections.defaultdict(int)
STMT: dict[tuple[str, str], int] = collections.defaultdict(int)
COMMITS: dict[str, int] = collections.defaultdict(int)
WLOCK: dict[str, float] = collections.defaultdict(float)
LAG: list[float] = []
RUNS: list[tuple] = []
_mu = threading.Lock()
_DIGITS = re.compile(r"\d+")


def _fold(name: str) -> str:
    if name.startswith("Task-"):
        return "unnamed"
    return _DIGITS.sub("N", name)[:60]


def _ctx_label(ctx) -> str:
    return ctx.get(BENCH) or ctx.get(of_call_counter._caller) or ""


def _here() -> str:
    lab = BENCH.get() or of_call_counter._caller.get() or ""
    if lab:
        return lab
    try:
        t = asyncio.current_task()
    except RuntimeError:
        t = None
    if t is None:
        return "unlabelled"
    name = _fold(t.get_name())
    return f"task:{name}" if name != "unnamed" else f"coro:{getattr(t.get_coro(), '__qualname__', '?')}"


_real_run = asyncio.events.Handle._run


def _metered_run(self):
    lab = _ctx_label(self._context) if self._context is not None else ""
    if not lab:
        owner = getattr(self._callback, "__self__", None)
        if isinstance(owner, asyncio.Task) or type(owner).__name__ == "_asyncio.Task":
            coro = getattr(owner.get_coro(), "__qualname__", "?")
            name = _fold(owner.get_name())
            lab = f"task:{name}" if name != "unnamed" else f"coro:{coro}"
        else:
            lab = "loop:" + getattr(self._callback, "__qualname__", type(self._callback).__name__)
    t0 = time.thread_time()
    try:
        return _real_run(self)
    finally:
        d = time.thread_time() - t0
        CPU[lab] += d
        STEPS[lab] += 1
        if d > SLOW[lab]:
            SLOW[lab] = d


asyncio.events.Handle._run = _metered_run

import concurrent.futures.thread as _cft  # noqa: E402
_real_submit = _cft.ThreadPoolExecutor.submit


def _submit(self, fn, /, *a, **k):
    lab = _here()

    def run(*aa, **kk):
        t0 = time.thread_time()
        try:
            return fn(*aa, **kk)
        finally:
            d = time.thread_time() - t0
            with _mu:
                CPU[lab] += d
    return _real_submit(self, run, *a, **k)


_cft.ThreadPoolExecutor.submit = _submit

import aiosqlite.core as _aio  # noqa: E402
_real_exec = _aio.Connection._execute


async def _aio_execute(self, fn, *args, **kwargs):
    lab = _here()

    def run():
        t0 = time.thread_time()
        try:
            return fn(*args, **kwargs)
        finally:
            d = time.thread_time() - t0
            with _mu:
                CPU[lab] += d
    return await _real_exec(self, run)


_aio.Connection._execute = _aio_execute

from sqlalchemy import event  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
_WRITE = re.compile(r"\s*(insert|update|delete|replace|begin immediate)", re.I)
_LITS = re.compile(r"\s+")


@event.listens_for(Engine, "after_cursor_execute")
def _after(conn, cursor, statement, parameters, context, executemany):
    lab = _here()
    SQL[lab] += 1
    STMT[(lab, _LITS.sub(" ", statement)[:180])] += 1
    if _WRITE.match(statement) and "bench_w" not in conn.info:
        conn.info["bench_w"] = (time.perf_counter(), lab)


@event.listens_for(Engine, "commit")
def _commit(conn):
    w = conn.info.pop("bench_w", None)
    if w:
        conn.info["bench_c"] = w


@event.listens_for(Engine, "rollback")
def _rollback(conn):
    conn.info.pop("bench_w", None)


from sqlalchemy.engine import base as _sabase  # noqa: E402
_real_commit = _sabase.Connection._commit_impl


def _commit_impl(self):
    try:
        return _real_commit(self)
    finally:
        w = self.info.pop("bench_c", None)
        if w:
            WLOCK[w[1]] += time.perf_counter() - w[0]
            COMMITS[w[1]] += 1


_sabase.Connection._commit_impl = _commit_impl

from db import of_writer  # noqa: E402
_real_take = of_writer._take


def _take():
    out = _real_take()
    for e in out:
        def run(conn, items, real=e.run):
            async def go():
                tok = BENCH.set("write:" + real.__qualname__)
                try:
                    return await real(conn, items)
                finally:
                    BENCH.reset(tok)
            return go()
        run.__qualname__ = e.run.__qualname__
        e.run = run
    return out


of_writer._take = _take

import server  # noqa: E402
import automation_executor as ax  # noqa: E402
_real_once = ax.run_once


async def _run_once(account_id, kind, *a, **k):
    tok = BENCH.set(f"run:{kind}")
    c0 = CPU[f"run:{kind}"]
    try:
        out = await _real_once(account_id, kind, *a, **k)
        RUNS.append((round(time.time(), 2), str(account_id), kind, round(CPU[f"run:{kind}"] - c0, 5),
                     repr(out)[:300]))
        return out
    finally:
        BENCH.reset(tok)


ax.run_once = _run_once


async def _lag_probe():
    while True:
        t = time.perf_counter()
        await asyncio.sleep(0.05)
        LAG.append(time.perf_counter() - t - 0.05)


PROF: dict[tuple[str, str], float] = collections.defaultdict(float)
_SVC = str(ROOT / "service") + os.sep


def _sample(_sig, fr):
    now = time.thread_time()
    ms, _sample.last = (now - _sample.last) * 1000, now
    seen = []
    while fr is not None:
        c = fr.f_code
        if c.co_filename.startswith(_SVC):
            seen.append(f"{c.co_filename[len(_SVC):]}:{c.co_qualname}")
        elif not seen or seen[-1][0] != "<":
            seen.append(f"<{os.path.basename(c.co_filename)}:{c.co_qualname}>")
        fr = fr.f_back
    mine = [f for f in seen if f[0] != "<"]
    PROF[("leaf", seen[0])] += ms
    PROF[("self", mine[0] if mine else "~ no service frame")] += ms
    for f in set(mine):
        PROF[("incl", f)] += ms


from sqlalchemy.engine.interfaces import CacheStats  # noqa: E402
from sqlalchemy.sql.elements import ClauseElement  # noqa: E402

_real_compile = ClauseElement._compile_w_cache


def _compile_w_cache(self, *a, **k):
    t0 = time.thread_time()
    out = _real_compile(self, *a, **k)
    if out[2] is not CacheStats.CACHE_HIT:
        key = f"{_here()} | {out[2].name} | {_LITS.sub(' ', ' '.join(out[0].string.split()))[:400]}"
        PROF[("compile_ms", key)] += (time.thread_time() - t0) * 1000
        PROF[("compile_n", key)] += 1
    return out


if os.environ.get("BENCH_PROFILE"):
    ClauseElement._compile_w_cache = _compile_w_cache
    _sample.last = time.thread_time()
    signal.signal(signal.SIGPROF, _sample)
    signal.setitimer(signal.ITIMER_PROF, 0.005, 0.005)


def _snap(*_):
    k = int(time.time() * 1000)
    out = {"t": time.time(), "process_cpu": time.process_time(), "cpu": dict(CPU), "steps": dict(STEPS),
           "slow": dict(SLOW), "sql": dict(SQL), "commits": dict(COMMITS), "wlock": dict(WLOCK),
           "stmt": [[a, b, n] for (a, b), n in dict(STMT).items()], "lag": list(LAG), "runs": list(RUNS),
           "of": of_call_counter.snapshot(), "prof": [[a, b, n] for (a, b), n in dict(PROF).items()]}
    tmp = TMP / f".snap-{k}"
    tmp.write_text(json.dumps(out, default=str))
    tmp.rename(TMP / f"snap-{k}.json")
    SLOW.clear()


signal.signal(signal.SIGUSR1, _snap)

import uvicorn  # noqa: E402


async def main():
    probe = asyncio.create_task(_lag_probe(), name="bench-lag")
    cfg = uvicorn.Config(server.app, host="127.0.0.1", port=int(os.environ["DEMO_SHOTS_RELAY_PORT"]),
                         loop="asyncio", log_level="warning")
    await uvicorn.Server(cfg).serve()
    probe.cancel()


asyncio.run(main())
