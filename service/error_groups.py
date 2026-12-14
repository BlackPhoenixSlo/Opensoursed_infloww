from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import threading
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError

import relay_host
from db.engine import get_session
from db.models import ErrorGroup

log = logging.getLogger("of-relay.error_groups")

ROOT = os.path.dirname(os.path.abspath(__file__))
FLUSH_EVERY_S = 30
DRAIN_S = 1.0
DRAIN_BUSY_MS = 250
_DEFAULT_BUSY_MS = 30000
MAX_GROUPS = 800
MAX_BROWSER_GROUPS = 200
MAX_PENDING = 200
MSG_MAX = 200
SAMPLE_MAX = 4000
FRAMES_MAX = 20
_TB_MAX = 200
_SCRUB_IN_MAX = 1024
_BROWSER_MSG_IN_MAX = 2000
_BROWSER_STACK_IN_MAX = 16384
_BROWSER_STACK_LINES_MAX = 80
OVERFLOW = "overflow"
OVERFLOW_BROWSER = "overflow-browser"
_SEEN = "_oi_error_grouped"
# Owner limit: no fan text in this table, so Python exception text is never kept and browser text keeps only allowlisted categories.
_SCRUB = (
    (re.compile(r"https?://\S+"), "<url>"),
    (re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+"), "<email>"),
    (re.compile(r"(?<![\w.])@[\w.]{1,64}"), "<at>"),
    (re.compile(r"'[^'\n]{0,512}'|\"[^\"\n]{0,512}\"|`[^`\n]{0,512}`"), "<s>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\b(?=[0-9a-f]*\d)[0-9a-f]{8,}\b",
                re.I), "<id>"),
    (re.compile(r"\d+"), "<n>"),
)
_BROWSER_REPORTER_KINDS = frozenset({"error", "window-error", "unhandled-rejection", "react-render"})
_BROWSER_JS_KINDS = frozenset({
    "Error", "TypeError", "ReferenceError", "RangeError", "SyntaxError", "URIError", "EvalError", "AggregateError",
    "DOMException", "ChunkLoadError", "AbortError", "SecurityError", "QuotaExceededError", "DataError",
    "InvalidStateError", "NotAllowedError", "NotFoundError", "NotReadableError", "ConstraintError",
    "TransactionInactiveError", "VersionError", "NetworkError", "InternalError",
})
_JS_TYPE = re.compile(r"([A-Z][A-Za-z]{0,40}): ?")
_V8_FRAME = re.compile(
    r"^at (?:async )?(?:[A-Za-z_$][A-Za-z0-9_$.]{0,63} \()?([^()\s]{1,240}):(\d{1,7}):(\d{1,7})\)?$")
_FF_FRAME = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$.]{0,63}?@([^@\s]{1,240}):(\d{1,7}):(\d{1,7})$|^@([^@\s]{1,240}):(\d{1,7}):(\d{1,7})$")
_APP_ROUTES = frozenset(json.loads(Path(__file__).resolve().with_name("perf_kinds.json").read_text())["routes"])
_JS_APP_CHUNK = re.compile(
    r"^/_next/static/chunks/app/(?:([a-z][a-z0-9-]{0,31})((?:/(?:\[[A-Za-z0-9_.-]{1,32}\]|%5[Bb][A-Za-z0-9_.-]{1,32}%5[Dd])){0,3})/)?"
    r"(page|layout|error|loading|template|not-found|global-error)(?:-[0-9a-f]{8,20})?\.(js|mjs|cjs)$")
_JS_STD_CHUNK = re.compile(
    r"^/_next/static/chunks/(main-app|webpack|framework|polyfills|main|app|_app|_error|\d{1,6})"
    r"(?:-[0-9a-f]{8,20})?\.(js|mjs|cjs)$")
_BROWSER_MSG_RULES = (
    (re.compile(r"Cannot read properties of undefined", re.I), "Cannot read properties of undefined"),
    (re.compile(r"Cannot read properties of null", re.I), "Cannot read properties of null"),
    (re.compile(r"Cannot set properties of undefined", re.I), "Cannot set properties of undefined"),
    (re.compile(r"Cannot set properties of null", re.I), "Cannot set properties of null"),
    (re.compile(r"Cannot destructure property", re.I), "Cannot destructure property"),
    (re.compile(r"\bis not a function\b", re.I), "is not a function"),
    (re.compile(r"\bis not iterable\b", re.I), "is not iterable"),
    (re.compile(r"\bis not defined\b", re.I), "is not defined"),
    (re.compile(r"\bis not a constructor\b", re.I), "is not a constructor"),
    (re.compile(r"Loading (?:CSS )?chunk\b|ChunkLoadError|Failed to fetch dynamically imported module|"
                r"Importing a module script failed", re.I), "Loading chunk failed"),
    (re.compile(r"Minified React error #(\d{1,5})\b"), None),
    (re.compile(r"Hydration failed|Text content does not match|There was an error while hydrating", re.I),
     "Hydration failed"),
    (re.compile(r"Maximum update depth exceeded", re.I), "Maximum update depth exceeded"),
    (re.compile(r"Maximum call stack size exceeded", re.I), "Maximum call stack size exceeded"),
    (re.compile(r"ResizeObserver loop", re.I), "ResizeObserver loop"),
    (re.compile(r"Unexpected end of JSON input", re.I), "Unexpected end of JSON input"),
    (re.compile(r"Unexpected token", re.I), "Unexpected token"),
    (re.compile(r"Invalid time value", re.I), "Invalid time value"),
    (re.compile(r"QuotaExceededError|exceeded the quota", re.I), "QuotaExceededError"),
    (re.compile(r"The operation was aborted|signal is aborted|\babort", re.I), "aborted"),
    (re.compile(r"^Script error\.?$", re.I), "Script error"),
    (re.compile(r"Failed to execute\b", re.I), "Failed to execute"),
    (re.compile(r"unknown account_id|unknown_account", re.I), "unknown_account"),
    (re.compile(r"\b429\b"), "rate_limited"),
    (re.compile(r"timed? ?out", re.I), "timeout"),
    (re.compile(r"failed to fetch|load failed|networkerror", re.I), "network"),
    (re.compile(r"\b5\d\d\b"), "server"),
)

_lock = threading.RLock()
_pending: dict[str, dict] = {}
_warned_missing = False
_handler: logging.Handler | None = None
_flushing: asyncio.Task | None = None


def enabled() -> bool:
    return os.environ.get("ERROR_TRACKER", "1").strip().lower() not in ("0", "false", "no", "off")


def scrub(text: object) -> str:
    head = str(text or "").split("\n", 1)[0][:_SCRUB_IN_MAX]
    for rx, sub in _SCRUB:
        head = rx.sub(sub, head)
    head, cut, _ = head.partition(": ")
    return (head.strip() + (": …" if cut else ""))[:MSG_MAX] or "-"


def _short(path: str) -> str:
    return path[len(ROOT) + 1:] if path.startswith(ROOT + os.sep) else os.path.basename(path)


def _walk_tb(tb) -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []
    n = 0
    while tb is not None and n < _TB_MAX:
        code = tb.tb_frame.f_code
        out.append((code.co_filename, tb.tb_lineno, code.co_name))
        tb = tb.tb_next
        n += 1
    return out


def _top(frames: list[tuple[str, int, str]]) -> str:
    own = [f for f in frames if f[0].startswith(ROOT + os.sep) and "site-packages" not in f[0]]
    f = (own or frames or [None])[-1]
    return f"{_short(f[0])}:{f[2]}"[:200] if f else ""


def _py_sample(frames: list[tuple[str, int, str]], kind: str, msg: str, *extra: str) -> str:
    lines = [f"{_short(fn)}:{ln} {name}" for fn, ln, name in frames[-FRAMES_MAX:]]
    return "\n".join([*lines, f"{kind}: {msg}", *extra])[:SAMPLE_MAX]


def _overflow(web: bool) -> tuple[str, dict]:
    return (OVERFLOW_BROWSER if web else OVERFLOW,
            {"source": "browser" if web else "-", "kind": "overflow", "frame": None, "message": "(overflow)",
             "sample": None})


def _full(web: bool) -> bool:
    return sum((b["source"] == "browser") == web for b in _pending.values()) >= MAX_PENDING


def _add(source: str, kind: str, frame: str | None, message: str, sample: str | None, key: str) -> None:
    fp = hashlib.sha1(f"{source}|{kind}|{key}".encode()).hexdigest()[:16]
    now = datetime.utcnow()
    with _lock:
        b = _pending.get(fp)
        if b is None:
            row = {"source": source, "kind": kind[:64], "frame": frame, "message": message, "sample": sample}
            if _full(source == "browser"):
                fp, row = _overflow(source == "browser")
                b = _pending.get(fp)
            if b is None:
                b = _pending[fp] = {**row, "n": 0, "first": now}
        b["n"] += 1
        b["last"] = now


def _mark(exc: BaseException) -> bool:
    if getattr(exc, _SEEN, False):
        return False
    try:
        setattr(exc, _SEEN, True)
    except Exception:  # noqa: BLE001
        pass
    return True


def capture_exc(exc: BaseException, source: str = "server", where: str = "") -> None:
    if not enabled() or not _mark(exc):
        return
    try:
        frames = _walk_tb(exc.__traceback__)
        kind, frame, msg = type(exc).__name__[:64], _top(frames), scrub(where)
        _add(source, kind, frame, msg, _py_sample(frames, kind, msg), f"{frame}|{msg}")
    except Exception:  # noqa: BLE001
        pass


def _js_script_path(raw_url: str) -> str | None:
    path = raw_url.split("?", 1)[0].split("#", 1)[0]
    if "://" in path:
        _, _, rest = path.partition("://")
        path = "/" + rest.partition("/")[2]
    idx = path.find("/_next/static/chunks/")
    if idx < 0:
        return None
    cand = path[idx:]
    m = _JS_APP_CHUNK.fullmatch(cand)
    if m:
        route, dyn, leaf, ext = m.group(1), m.group(2) or "", m.group(3), m.group(4)
        if route is not None and route not in _APP_ROUTES:
            return None
        tail = "/[dyn]" * dyn.count("/")
        return f"/_next/static/chunks/app/{route + tail + '/' if route else ''}{leaf}.{ext}"
    m = _JS_STD_CHUNK.fullmatch(cand)
    if m:
        return f"/_next/static/chunks/{m.group(1)}.{m.group(2)}"
    return None


def _parse_js_frame(line: str) -> tuple[str, str] | None:
    s = line.strip()[:300]
    m = _V8_FRAME.fullmatch(s)
    if m:
        raw_url, ln, col = m.group(1), m.group(2), m.group(3)
    else:
        m = _FF_FRAME.fullmatch(s)
        if not m:
            return None
        raw_url, ln, col = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(4), m.group(5), m.group(6))
    path = _js_script_path(raw_url)
    if path is None:
        return None
    return f"at {path}:{ln}:{col}"[:200], path


def browser_message_category(text: object) -> str:
    head = str(text or "").split("\n", 1)[0][:512].strip()
    if not head:
        return "-"
    for rx, label in _BROWSER_MSG_RULES:
        m = rx.search(head)
        if m:
            return label if label is not None else f"Minified React error #{m.group(1)}"
    return "-"


def capture_browser(reporter_kind: str, message: str, stack: str | None) -> None:
    if not enabled():
        return
    try:
        rkind = reporter_kind if reporter_kind in _BROWSER_REPORTER_KINDS else "error"
        raw_msg = str(message or "")[:_BROWSER_MSG_IN_MAX]
        raw_stack = str(stack or "")[:_BROWSER_STACK_IN_MAX]
        first_line = ""
        frames: list[str] = []
        first_loc = ""
        scanned = 0
        for raw in raw_stack.splitlines():
            ln = raw.strip()
            if not ln:
                continue
            if not first_line:
                first_line = ln[:300]
            scanned += 1
            if scanned > _BROWSER_STACK_LINES_MAX:
                break
            parsed = _parse_js_frame(ln)
            if parsed is not None:
                frames.append(parsed[0])
                if not first_loc:
                    first_loc = parsed[1]
                if len(frames) >= FRAMES_MAX:
                    break
        typed = _JS_TYPE.match(first_line[:120]) or _JS_TYPE.match(raw_msg[:120])
        kind = typed.group(1) if typed and typed.group(1) in _BROWSER_JS_KINDS else rkind
        frame = f"{rkind} {first_loc}".strip()[:200]
        msg = browser_message_category(raw_msg)
        if msg == "-" and first_line:
            msg = browser_message_category(first_line.partition(": ")[2] or first_line)
        _add("browser", kind, frame, msg, "\n".join([*frames, f"{kind}: {msg}"])[:SAMPLE_MAX], f"{frame}|{msg}")
    except Exception:  # noqa: BLE001
        pass


class _Handler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        if record.name.startswith(log.name):
            return
        exc = record.exc_info[1] if record.exc_info and len(record.exc_info) > 1 else None
        if record.levelno < logging.ERROR and exc is None:
            return
        try:
            site = f"{_short(record.pathname)}:{record.lineno}"
            where = f"{_short(record.pathname)}:{record.funcName}"[:200]
            template = scrub(record.msg) if record.args and isinstance(record.msg, str) else "-"
            if exc is None:
                key = f"{where}|{record.levelname}|{template}"
                _add("log", record.levelname, where, template,
                     f"{site} {record.funcName}\n{record.levelname}: {template}", key)
            elif _mark(exc):
                frames = _walk_tb(exc.__traceback__)
                kind = type(exc).__name__[:64]
                top = _top(frames) or where
                key = f"{where}|{top}|{template}"
                _add("log", kind, top, template,
                     _py_sample(frames, kind, template, f"logged at {site}"), key)
        except Exception:  # noqa: BLE001
            pass


def install() -> bool:
    global _handler
    if not enabled():
        return False
    if _handler is None:
        _handler = _Handler(logging.WARNING)
        logging.getLogger().addHandler(_handler)
    return True


def _requeue(batch: dict[str, dict]) -> None:
    with _lock:
        for fp, b in batch.items():
            cur = _pending.get(fp)
            if cur is None and _full(b["source"] == "browser"):
                fp, over = _overflow(b["source"] == "browser")
                b = {**b, **over}
                cur = _pending.get(fp)
            if cur is not None:
                cur["n"] += b["n"]
                cur["first"], cur["last"] = min(cur["first"], b["first"]), max(cur["last"], b["last"])
            else:
                _pending[fp] = b


async def flush(*, busy_ms: int | None = None) -> int:
    global _pending, _warned_missing
    with _lock:
        batch, _pending = _pending, {}
    if not batch:
        return 0
    try:
        async with get_session() as s:
            if busy_ms is not None:
                await s.execute(text(f"PRAGMA busy_timeout = {int(busy_ms)}"))
            try:
                have = set((await s.execute(
                    select(ErrorGroup.fingerprint).where(ErrorGroup.fingerprint.in_(list(batch))))).scalars())
                web_n, all_n = (await s.execute(select(
                    func.count().filter(ErrorGroup.source == "browser"), func.count()).select_from(ErrorGroup))).one()
                room = {True: MAX_BROWSER_GROUPS - web_n, False: MAX_GROUPS - (all_n - web_n)}
                rows: dict[str, dict] = {}
                for fp, b in batch.items():
                    web = b["source"] == "browser"
                    if fp not in have and fp not in (OVERFLOW, OVERFLOW_BROWSER):
                        if room[web] <= 0:
                            fp, over = _overflow(web)
                            b = {**b, **over}
                        else:
                            room[web] -= 1
                    r = rows.get(fp)
                    if r is None:
                        rows[fp] = {"fingerprint": fp, "source": b["source"], "kind": b["kind"], "frame": b["frame"],
                                    "message": b["message"], "sample": b["sample"], "count": b["n"],
                                    "first_seen": b["first"], "last_seen": b["last"]}
                    else:
                        r["count"] += b["n"]
                        r["first_seen"], r["last_seen"] = min(r["first_seen"], b["first"]), max(r["last_seen"], b["last"])
                stmt = insert(ErrorGroup).values(list(rows.values()))
                await s.execute(stmt.on_conflict_do_update(index_elements=["fingerprint"], set_={
                    "count": ErrorGroup.count + stmt.excluded.count,
                    "last_seen": func.max(ErrorGroup.last_seen, stmt.excluded.last_seen)}))
                await s.commit()
            except BaseException:
                await s.rollback()
                raise
            finally:
                if busy_ms is not None:
                    try:
                        await s.execute(text(f"PRAGMA busy_timeout = {_DEFAULT_BUSY_MS}"))
                    except Exception:  # noqa: BLE001
                        pass
    except BaseException as exc:
        _requeue(batch)
        if not isinstance(exc, Exception):
            raise
        if not isinstance(exc, OperationalError) or "no such table" not in str(exc):
            log.warning("error_groups flush failed (%d groups kept for retry): %s", len(batch), type(exc).__name__)
        elif not _warned_missing:
            _warned_missing = True
            log.warning("error_groups table missing (%d groups held): run migrations", len(batch))
        return 0
    return len(batch)


async def _flush_step() -> None:
    global _flushing
    _flushing = asyncio.get_running_loop().create_task(flush())
    await asyncio.shield(_flushing)


async def drain() -> int:
    if _flushing is not None and not _flushing.done():
        await asyncio.shield(_flushing)
    return await flush(busy_ms=DRAIN_BUSY_MS)


async def flush_forever() -> None:
    await relay_host.periodic("error-groups flush", FLUSH_EVERY_S, _flush_step)
