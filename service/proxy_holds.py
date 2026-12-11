from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import socket
import stat
import tempfile
import time
from pathlib import Path
from typing import Any

import proxies

log = logging.getLogger("of-relay.proxy-holds")

VERSION = 1
STALE_S = 24 * 3600
MAX_BYTES = 1024 * 1024
_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_KEY_RE = re.compile(r"[0-9a-f]{16}")
_warned: set[str] = set()


def holds_dir() -> Path | None:
    raw = (os.environ.get("PROXY_HOLDS_DIR") or "").strip()
    return Path(raw) if raw else None


def _name() -> str:
    cell = os.environ.get("OI_CELL_ID") or ""
    if _NAME_RE.fullmatch(cell):
        return cell
    return re.sub(r"[^A-Za-z0-9_-]", "_", socket.gethostname())[:64] or "relay"


def _warn_once(what: str, msg: str, *args: Any) -> None:
    if what not in _warned:
        _warned.add(what)
        log.warning(msg, *args)


def hold_key(entry: dict[str, Any]) -> str | None:
    ident = proxies.label_identity(entry)
    return hashlib.sha256(ident.encode("utf-8", "surrogatepass")).hexdigest()[:16] if ident else None


def _holds(p: dict[str, Any]) -> bool:
    return bool(proxies._ids_on(p) or p.get("assigned_session"))


def write(data: dict[str, Any]) -> None:
    d = holds_dir()
    if d is None:
        return
    tmp = None
    try:
        keys = sorted({k for p in data.get("proxies", []) if _holds(p) and (k := hold_key(p))})
        path = d / f"{_name()}.json"
        fd, tmp = tempfile.mkstemp(dir=d, prefix=".", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o644)
            f.write(json.dumps({"v": VERSION, "keys": keys}))
        os.replace(tmp, path)
    except Exception as e:
        _warn_once("write", "proxy holds: cannot write own file in PROXY_HOLDS_DIR (%s); other Cells will not see "
                   "this relay's holds", type(e).__name__)
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _reject(token: str) -> None:
    raise ValueError(token)


class _Bad(Exception):
    pass


def _keys_in(path: Path, now: float) -> set[str]:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise _Bad("not-regular")
            if now - st.st_mtime >= STALE_S:
                return set()
            if st.st_size > MAX_BYTES:
                raise _Bad("oversize")
            raw = os.read(fd, MAX_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) > MAX_BYTES:
            raise _Bad("oversize")
        doc = json.loads(raw.decode("utf-8"), parse_constant=_reject)
        if not isinstance(doc, dict) or type(doc.get("v")) is not int or doc["v"] != VERSION \
                or not isinstance(doc.get("keys"), list):
            raise _Bad("schema")
        keys = doc["keys"]
        if not all(isinstance(k, str) and _KEY_RE.fullmatch(k) for k in keys):
            raise _Bad("schema")
    except Exception as e:
        _warn_once(f"file:{path.name}", "proxy holds: ignoring %r in PROXY_HOLDS_DIR (%s)", path.name,
                   e.args[0] if isinstance(e, _Bad) else type(e).__name__)
        return set()
    return set(keys)


def foreign_keys() -> frozenset[str]:
    d = holds_dir()
    if d is None:
        return frozenset()
    try:
        names = os.listdir(d)
    except OSError as e:
        _warn_once("read", "proxy holds: cannot read PROXY_HOLDS_DIR (%s); picks ignore other Cells' holds",
                   type(e).__name__)
        return frozenset()
    own, now = f"{_name()}.json", time.time()
    out: set[str] = set()
    for n in names:
        if n != own and n.endswith(".json"):
            out |= _keys_in(d / n, now)
    return frozenset(out)


def foreign_labels() -> frozenset[str]:
    held = foreign_keys()
    if not held:
        return frozenset()
    return frozenset(p["label"] for p in proxies.load().get("proxies", []) if p.get("label") and hold_key(p) in held)
