from __future__ import annotations

import base64
import contextlib
import copy
import fcntl
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable, Iterator

from atomic_json import write_atomic

log = logging.getLogger("of-relay.loyalfans.session")

SCHEMA = 1
BAD_GATEWAY = 502
UNAVAILABLE = 503
MAX_STAMP = 10**11
MAX_SLUG = 128
REFRESH_EARLY_S = 12 * 3600
REFRESH_HOLD_S = 60
TOKEN_REFUSALS = ("invalid_token", "token_expired")

Refresh = Callable[[dict[str, Any]], tuple[int, Any]]


class LoyalFansAPIError(Exception):
    def __init__(self, message: str, *, status_code: int = BAD_GATEWAY) -> None:
        super().__init__(message)
        self.status_code = status_code


class SessionDeadError(Exception):
    def __init__(self, reason: str, *, uid: str | None = None, captured_at: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.uid = uid
        self.captured_at = captured_at


class SessionFileError(Exception):
    def __init__(self, field: str, problem: str = "invalid") -> None:
        super().__init__(field, problem)
        self.field = field
        self.problem = problem

    def __str__(self) -> str:
        return f"LoyalFans session {self.field} is {self.problem}"


def _stamp(v: Any) -> bool:
    return type(v) in (int, float) and 0 < v < MAX_STAMP


def _word(v: Any) -> bool:
    return isinstance(v, str) and re.fullmatch(r"[\x21-\x7e]+", v) is not None


def _line(v: Any) -> bool:
    return isinstance(v, str) and re.fullmatch(r"[\x20-\x7e]+", v) is not None and v == v.strip()


def _token(v: Any) -> bool:
    return _word(v) and None not in token_claims(v)


FIELDS: dict[str, Callable[[Any], bool]] = {
    "schema": lambda v: type(v) is int and v == SCHEMA,
    "generation": lambda v: type(v) is int and v >= 0,
    "token": _token,
    "user_agent": _line,
    "uid": _word,
    "slug": lambda v: _word(v) and len(v) <= MAX_SLUG,
    "captured_at": _stamp,
    "refreshed_at": lambda v: v is None or _stamp(v),
}


def _validate(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict):
        raise SessionFileError("file")
    for field, ok in FIELDS.items():
        if field not in doc:
            raise SessionFileError(field, "missing")
        if not ok(doc[field]):
            raise SessionFileError(field)
    if len(doc) != len(FIELDS):
        raise SessionFileError("extra")
    return doc


def token_claims(token: str) -> tuple[float | None, str | None]:
    try:
        _, part, _ = token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (ValueError, RecursionError):
        return None, None
    if not isinstance(claims, dict):
        return None, None
    exp, sub = claims.get("exp"), claims.get("sub")
    return (exp if _stamp(exp) else None,
            str(sub) if type(sub) in (int, str) and sub != "" else None)


def token_refused(status: int, body: Any) -> bool:
    return status == 401 and isinstance(body, dict) and body.get("error") in TOKEN_REFUSALS


def _refreshed_token(status: int, body: Any, seen: dict[str, Any], now: float) -> str:
    if token_refused(status, body):
        raise SessionDeadError("refresh_rejected", uid=seen["uid"], captured_at=seen["captured_at"])
    if not 200 <= status < 300:
        raise LoyalFansAPIError(f"refresh -> {status}", status_code=UNAVAILABLE)
    token = body.get("token") if isinstance(body, dict) and body.get("success") is True else None
    if not _token(token) or token_claims(token)[0] <= now:
        raise LoyalFansAPIError(f"refresh -> {status}, no usable token", status_code=UNAVAILABLE)
    if token_claims(token)[1] != token_claims(seen["token"])[1]:
        raise LoyalFansAPIError(f"refresh -> {status}, token of another account", status_code=UNAVAILABLE)
    return token


class _Account:
    def __init__(self) -> None:
        self.refresh = threading.Lock()
        self.write = threading.Lock()
        self.failed: tuple[dict[str, Any], float, Exception] | None = None


_ACCOUNTS: dict[Path, _Account] = {}
_ACCOUNTS_LOCK = threading.Lock()


def _account(path: Path) -> _Account:
    with _ACCOUNTS_LOCK:
        return _ACCOUNTS.setdefault(path, _Account())


@contextlib.contextmanager
def _writing(path: Path) -> Iterator[None]:
    fd = failure = None
    with _account(path).write:
        try:
            try:
                fd = os.open(path.parent, os.O_RDONLY)
                fcntl.flock(fd, fcntl.LOCK_EX)
            except FileNotFoundError:
                pass
            except OSError as e:
                failure = type(e).__name__
            if failure is not None:
                raise LoyalFansAPIError(f"LoyalFans session lock -> {failure}", status_code=UNAVAILABLE)
            yield
        finally:
            if fd is not None:
                os.close(fd)


def _read(path: Path) -> dict[str, Any]:
    raw = doc = failure = None
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        pass
    except OSError as e:
        failure = type(e).__name__
    if failure is not None:
        raise LoyalFansAPIError(f"LoyalFans session read -> {failure}", status_code=UNAVAILABLE)
    if raw is None:
        raise SessionFileError("file", "missing")
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        pass
    return _validate(doc)


def _write(path: Path, doc: dict[str, Any]) -> None:
    failure = None
    try:
        write_atomic(path, doc)
    except OSError as e:
        failure = type(e).__name__
    if failure is not None:
        raise LoyalFansAPIError(f"LoyalFans session save -> {failure}", status_code=UNAVAILABLE)


def save(path: Path, *, token: str, user_agent: str, uid: str, slug: str, now: float) -> dict[str, Any]:
    path = Path(path).resolve()
    doc = _validate({"schema": SCHEMA, "generation": 0, "token": token, "user_agent": user_agent, "uid": uid,
                     "slug": slug, "captured_at": now, "refreshed_at": None})
    with _writing(path):
        try:
            doc["generation"] = _read(path)["generation"] + 1
        except SessionFileError:
            pass
        _write(path, doc)
    return doc


class LoyalFansSession:
    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()

    def read(self) -> dict[str, Any]:
        return _read(self.path)

    def fresh(self, ask: Refresh, now: Callable[[], float]) -> dict[str, Any]:
        data = self.read()
        while (exp := token_claims(data["token"])[0]) - now() < REFRESH_EARLY_S:
            try:
                data = self.refresh(data, ask, now)
            except LoyalFansAPIError:
                if exp <= now():
                    raise
                break
        return data

    def refresh(self, seen: dict[str, Any], ask: Refresh, now: Callable[[], float]) -> dict[str, Any]:
        account = _account(self.path)
        with account.refresh:
            current = self.read()
            if current != seen:
                return current
            if _held(seen["refreshed_at"], now()):
                raise LoyalFansAPIError("token was refreshed moments ago", status_code=UNAVAILABLE)
            if account.failed is not None and account.failed[0] == seen and _held(account.failed[1], now()):
                raise copy.copy(account.failed[2])
            token = error = None
            try:
                token = _refreshed_token(*ask(seen), seen, now())
            except (LoyalFansAPIError, SessionDeadError) as e:
                error = e
            with _writing(self.path):
                current = self.read()
                if current != seen:
                    return current
                if error is None:
                    data = {**seen, "token": token, "generation": seen["generation"] + 1, "refreshed_at": now()}
                    try:
                        _write(self.path, data)
                    except LoyalFansAPIError as e:
                        error = e
            if error is not None:
                account.failed = (seen, now(), copy.copy(error))
                log.warning("loyalfans token refresh failed: %s", error)
                raise error
            account.failed = None
            return data


def _held(since: float | None, now: float) -> bool:
    return since is not None and 0 <= now - since < REFRESH_HOLD_S
