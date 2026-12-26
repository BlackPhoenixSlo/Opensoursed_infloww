#!/usr/bin/env python3
from __future__ import annotations

import ast
import asyncio
import logging
import sys
import time
from pathlib import Path
from unittest.mock import patch

_SERVICE = Path(__file__).resolve().parents[1]
for _p in (_SERVICE, _SERVICE.parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from cadence import cadence, run_periodic  # noqa: E402

_failures: list[str] = []


def _expect(label: str, ok: bool, detail: str = "") -> None:
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f"  — {detail}" if detail and not ok else ""))
    if not ok:
        _failures.append(label)



def _unguarded_subtractions(tree: ast.AST) -> bool:
    found = False

    def walk(node: ast.AST) -> None:
        nonlocal found
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "max":
            return
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub):
            found = True
            return
        for child in ast.iter_child_nodes(node):
            walk(child)

    walk(tree)
    return found


def _is_sleep(func: ast.AST) -> bool:
    if isinstance(func, ast.Name):
        return func.id == "sleep"
    if isinstance(func, ast.Attribute):
        return func.attr == "sleep"
    return False


def _scan(path: Path) -> list[tuple[int, str]]:
    try:
        src = path.read_text()
    except Exception:
        return []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    lines = src.splitlines()
    hits = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and _is_sleep(node.func) and node.args):
            continue
        if not _unguarded_subtractions(node.args[0]):
            continue
        line = lines[node.lineno - 1] if node.lineno <= len(lines) else ""
        if "cadence-ok" in line:
            continue
        hits.append((node.lineno, line.strip()))
    return hits


def case_no_unguarded_computed_sleeps() -> None:
    skip = ("__pycache__", "/tests/", "/node_modules/")
    offenders, scanned = [], 0
    for p in sorted(_SERVICE.rglob("*.py")):
        s = str(p)
        if any(k in s for k in skip) or p.name.startswith(("_drive_", "_verify_", "_send_", "_wipe_")):
            continue
        scanned += 1
        for lineno, text in _scan(p):
            offenders.append(f"{p.relative_to(_SERVICE)}:{lineno}  {text}")
    _expect(f"no unguarded computed sleeps ({scanned} modules scanned)",
            not offenders,
            detail="\n      " + "\n      ".join(offenders)
            + "\n      wrap the delay in max(FLOOR, ...), or for a deliberate exception put"
            " `# cadence-ok: <reason>` on the sleep line")


def case_guard_actually_detects_the_2026_08_21_bug() -> None:
    bad = ast.parse("import asyncio\nasync def f():\n    await asyncio.sleep(INTERVAL - elapsed)\n")
    good = ast.parse("import asyncio\nasync def f():\n    await asyncio.sleep(max(FLOOR, INTERVAL - elapsed))\n")
    plain = ast.parse("import asyncio\nasync def f():\n    await asyncio.sleep(30)\n")

    def hits(tree):
        return any(_unguarded_subtractions(n.args[0])
                   for n in ast.walk(tree)
                   if isinstance(n, ast.Call) and _is_sleep(n.func) and n.args)

    _expect("guard FLAGS sleep(interval - elapsed)", hits(bad))
    _expect("guard ALLOWS sleep(max(floor, interval - elapsed))", not hits(good))
    _expect("guard ALLOWS a plain constant sleep", not hits(plain))


def case_floor_holds_when_the_body_raises() -> None:
    async def run():
        t0 = time.monotonic()
        try:
            async with cadence(interval_s=10, floor_s=0.25, name="t"):
                raise RuntimeError("cycle blew up immediately")
        except RuntimeError:
            pass
        return time.monotonic() - t0
    took = asyncio.run(run())
    _expect("floor still applied when the body raises", took >= 0.25, detail=f"took {took:.3f}s")


def case_cancellation_is_not_delayed() -> None:
    async def run():
        async def loop():
            while True:
                async with cadence(interval_s=60, floor_s=60, name="t"):
                    pass
        task = asyncio.create_task(loop())
        await asyncio.sleep(0.05)
        t0 = time.monotonic()
        task.cancel()
        try:
            await asyncio.wait_for(task, timeout=5)
        except (asyncio.CancelledError, asyncio.TimeoutError):
            pass
        return time.monotonic() - t0
    took = asyncio.run(run())
    _expect("cancellation is immediate, not held for the interval",
            took < 1.0, detail=f"took {took:.3f}s")


def case_zero_floor_is_rejected() -> None:
    async def run():
        try:
            async with cadence(interval_s=10, floor_s=0):
                pass
            return None
        except ValueError as e:
            return e
    err = asyncio.run(run())
    _expect("floor_s=0 is rejected (that IS the bug)", isinstance(err, ValueError))


def case_run_periodic_contract() -> None:
    import badge_reads
    import boot_defer
    import cadence as cadence_mod

    records: list[logging.LogRecord] = []

    class _Cap(logging.Handler):
        def emit(self, r: logging.LogRecord) -> None:
            records.append(r)

    async def run():
        events: list[str] = []

        async def fake_wait_ready():
            events.append("wait_ready")

        async def fake_tick_1():
            events.append("tick1")
            raise RuntimeError("boom")

        async def fake_tick_2():
            events.append("tick2")
            raise asyncio.CancelledError

        cap = _Cap()
        badge_reads.log.addHandler(cap)
        try:
            with patch.object(boot_defer, "wait_ready", fake_wait_ready), \
                 patch.object(badge_reads, "TICK_S", 0.01), \
                 patch.object(badge_reads, "tick", fake_tick_1):
                calls = 0

                async def switcher():
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        await fake_tick_1()
                    badge_reads.tick = fake_tick_2

                badge_reads.tick = switcher
                try:
                    await badge_reads._loop()
                except asyncio.CancelledError:
                    events.append("cancelled")
        finally:
            badge_reads.log.removeHandler(cap)

        grace_events: list[str] = []
        err_records: list[logging.LogRecord] = []

        class _ErrCap(logging.Handler):
            def emit(self, r: logging.LogRecord) -> None:
                err_records.append(r)

        err_log = logging.getLogger("of-relay.test_periodic_err")
        ecap = _ErrCap()
        err_log.addHandler(ecap)
        try:
            async def fake_grace(delay_s, *, name=""):
                grace_events.append(f"grace:{delay_s}:{name}")

            n = 0

            async def err_tick():
                nonlocal n
                n += 1
                if n == 1:
                    raise ValueError("err")
                raise asyncio.CancelledError

            with patch.object(cadence_mod, "boot_grace", fake_grace):
                try:
                    await run_periodic(err_tick, 0.01, logger=err_log, error_msg="err tick failed",
                                       level=logging.ERROR, boot_grace_s=5.0, name="demo")
                except asyncio.CancelledError:
                    grace_events.append("cancelled")
        finally:
            err_log.removeHandler(ecap)
        return events, grace_events, err_records

    events, grace_events, err_records = asyncio.run(run())
    _expect("wait_ready runs before tick, call-time tick swap works, CancelledError exits",
            events == ["wait_ready", "tick1", "tick2", "cancelled"], detail=str(events))
    _expect("warning logger name, level, message, funcName, and exc_info preserved",
            len(records) == 1 and records[0].name == "of-relay.badge_reads"
            and records[0].levelno == logging.WARNING and records[0].getMessage() == "badge_reads_tick_failed"
            and records[0].funcName == "_loop" and records[0].filename == "badge_reads.py"
            and records[0].exc_info is not None, detail=f"{records} {[(r.filename, r.funcName) for r in records]}")
    _expect("boot_grace runs before tick and error level preserved",
            grace_events == ["grace:5.0:demo", "cancelled"]
            and len(err_records) == 1 and err_records[0].levelno == logging.ERROR
            and err_records[0].name == "of-relay.test_periodic_err" and err_records[0].exc_info is not None,
            detail=f"{grace_events} {err_records}")


for c in (case_no_unguarded_computed_sleeps,
          case_guard_actually_detects_the_2026_08_21_bug,
          case_floor_holds_when_the_body_raises,
          case_cancellation_is_not_delayed,
          case_zero_floor_is_rejected,
          case_run_periodic_contract):
    c()

print()
if _failures:
    print(f"{len(_failures)} FAILED: {', '.join(_failures)}")
    sys.exit(1)
print("all cases passed")
