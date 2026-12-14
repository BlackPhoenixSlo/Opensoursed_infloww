from __future__ import annotations

import base64
import contextlib
import fcntl
import hashlib
import ssl
import json
import logging
import os
import secrets
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Iterator

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fanvue_client import (FanvueAPIError, FanvueAppConfigError, FanvueAuthDead, FanvueGrantBusy, FanvueRateLimited,
                           FanvueUnavailable, FanvueUnreachable, Lease, TokenReply, expires_in, token_post,
                           token_shaped)

log = logging.getLogger("of-relay.fanvue.grant")

ENVELOPE_VERSION = 1
_DEFAULT_KEY_FILE = Path(__file__).resolve().parent.parent / "service" / "secrets" / "fanvue_token_key"
REFRESH_EARLY_S = 60.0
REFRESH_TIMEOUT_S = 30
RESEND_PAUSE_S = 3
MALFORMED_LIMIT = 3
RETRY_BASE_S = 5
RETRY_MAX_S = 300
_TOKEN = ("POST", "/oauth2/token")


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _parse_key(text: str) -> tuple[str, bytes]:
    kid, sep, b64 = text.strip().partition(":")
    key = _b64d(b64) if sep and kid else b""
    if len(key) != 32:
        raise ValueError("a Fanvue token key is kid:base64url of 32 bytes")
    return kid, key


def key_path() -> Path:
    path = Path(os.environ.get("FANVUE_TOKEN_KEY_FILE", "").strip() or _DEFAULT_KEY_FILE)
    real, repo = path.resolve(), _DEFAULT_KEY_FILE.parent.parent.parent.resolve()
    if real.is_relative_to(repo) and not real.is_relative_to(_DEFAULT_KEY_FILE.parent.resolve()):
        raise ValueError("FANVUE_TOKEN_KEY_FILE must be in service/secrets/ or outside the repo: anywhere else it is built into the image")
    return path


class TokenKeyLost(RuntimeError):
    pass


def _file_keys() -> list[tuple[str, bytes]]:
    try:
        return [_parse_key(line) for line in key_path().read_text().splitlines() if line.strip()]
    except FileNotFoundError:
        return []


def _env_keys() -> tuple[tuple[str, bytes] | None, dict[str, bytes]]:
    primary = os.environ.get("FANVUE_TOKEN_KEY", "").strip()
    previous = dict(_parse_key(t) for t in os.environ.get("FANVUE_TOKEN_PREVIOUS_KEYS", "").split(",") if t.strip())
    return (_parse_key(primary) if primary else None), previous


def _keyring() -> dict[str, bytes]:
    primary, previous = _env_keys()
    return {**dict(reversed(_file_keys())), **previous, **dict([primary] if primary else [])}


def token_key_configured() -> bool:
    primary, _ = _env_keys()
    return primary is not None or bool(_file_keys())


@dataclass(frozen=True)
class Tokens:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: float
    scope: str
    obtained_at: float
    refreshed_at: float | None = None


@dataclass(frozen=True)
class Grant:
    client_id: str
    grant_id: str
    generation: int
    dead_at: float | None
    tokens: Tokens
    revision: int = 0

    def lease(self) -> Lease:
        return Lease(self.tokens.access_token, self.grant_id, self.generation, self.revision)


def _ident(x: Grant | Lease | FanvueAuthDead | dict[str, Any]) -> tuple[Any, Any, Any]:
    if isinstance(x, dict):
        return x.get("grant_id"), x.get("generation"), x.get("revision", 0)
    return x.grant_id, x.generation, x.revision


def _aad(grant_id: str, generation: int) -> bytes:
    return f"{grant_id}:{generation}".encode()


def _rt_hash(refresh_token: str) -> str:
    return hashlib.sha256(refresh_token.encode()).hexdigest()[:32]


def _write_atomic(path: Path, body: bytes, *, mkdir: bool = True) -> None:
    if mkdir:
        path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
    os.chmod(path, 0o600)


class GrantCorrupt(ValueError):
    pass


_PATH_LOCKS: dict[str, threading.RLock] = {}
_PATH_LOCKS_GUARD = threading.Lock()


def path_lock(path: Path | str) -> threading.RLock:
    with _PATH_LOCKS_GUARD:
        return _PATH_LOCKS.setdefault(os.path.abspath(path), threading.RLock())


_FLOCKED: set[str] = set()


def _open_lock(lock: Path) -> int:
    try:
        lock.parent.mkdir(parents=True, exist_ok=True)
        return os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    except PermissionError as e:
        log.error("ALERT Fanvue grant lock %s cannot be created: the accounts dir is not writable", lock.name)
        raise FanvueGrantBusy(*_TOKEN, None, "grant_unwritable", retry_after="30") from e


@contextlib.contextmanager
def _file_lock(owner: Path | str, lock: Path) -> Iterator[None]:
    key = os.path.abspath(owner)
    with path_lock(key):
        if key in _FLOCKED:
            yield
            return
        fd = _open_lock(lock)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            _FLOCKED.add(key)
            yield
        finally:
            _FLOCKED.discard(key)
            os.close(fd)


def lock_file(path: Path | str) -> Path:
    path = Path(os.path.abspath(path))
    return path.parent.parent / f"{path.parent.name}.grant.lock"


def grant_lock(path: Path | str) -> contextlib.AbstractContextManager[None]:
    return _file_lock(path, lock_file(path))


_BOOT = secrets.token_hex(8)
_BOOT_FDS: dict[str, int] = {}


def _boot_lock(lock_dir: Path, boot: str) -> Path:
    return lock_dir / f".fanvue-boot-{boot}.lock"


def _reborn() -> None:
    global _BOOT
    _BOOT = secrets.token_hex(8)
    for fd in _BOOT_FDS.values():
        os.close(fd)
    _BOOT_FDS.clear()


os.register_at_fork(after_in_child=_reborn)


def _hold_boot(lock_dir: Path) -> None:
    key = os.path.abspath(lock_dir)
    with _PATH_LOCKS_GUARD:
        if key in _BOOT_FDS:
            return
        for stale in lock_dir.glob(".fanvue-boot-*.lock"):
            _holder_alive(lock_dir, stale.name[len(".fanvue-boot-"):-len(".lock")])
        tmp = lock_dir / f".fanvue-boot-{_BOOT}.tmp"
        fd = _open_lock(tmp)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.replace(tmp, _boot_lock(lock_dir, _BOOT))
        _BOOT_FDS[key] = fd


def _mine(mark: dict[str, Any]) -> bool:
    return mark.get("boot") == _BOOT and mark.get("pid") == os.getpid()


def _holder_alive(lock_dir: Path, boot: object) -> bool:
    if not isinstance(boot, str) or not boot.isalnum():
        return False
    lock = _boot_lock(lock_dir, boot)
    try:
        fd = os.open(lock, os.O_RDWR)
    except FileNotFoundError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(fd)
    lock.unlink(missing_ok=True)
    return False


def _read_env(path: Path | str) -> dict[str, Any] | None:
    try:
        env = json.loads(Path(path).read_bytes())
    except (OSError, ValueError):
        return None
    return env if isinstance(env, dict) else None


def fence(path: Path | str) -> tuple[str, int] | None:
    env = _read_env(path)
    if env is None or not isinstance(env.get("grant_id"), str) or type(env.get("generation")) is not int:
        return None
    return env["grant_id"], env["generation"]


def superseded(exc: FanvueAuthDead) -> bool:
    if exc.grant_path is None:
        return False
    if exc.grant_id is None:
        return not Path(exc.grant_path).parent.exists()
    env = _read_env(exc.grant_path)
    return env is None or _ident(env) != _ident(exc)


_PENDING: dict[str, Grant] = {}


class GrantStore:
    def __init__(self, path: Path | str, *, clock: Callable[[], float] = time.time, transport: Any = None,
                 app_keys: Callable[[], tuple[str, str] | None] | None = None,
                 refresh_scope: Callable[[], contextlib.AbstractContextManager[Callable[[], None] | None]] = contextlib.nullcontext,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.path = Path(path)
        self._key = os.path.abspath(self.path)
        self._lock_dir = Path(self._key).parent.parent
        self._clock, self._sleep = clock, sleep
        self._transport, self._app_keys = transport, app_keys
        self._refresh_scope = refresh_scope
        self._lock = threading.Lock()
        self._seen: tuple[int, int, int] | None = None
        self._grant: Grant | None = None

    def _auth_dead(self, reason: str, grant: Grant | Lease | dict[str, Any] | None = None, *, method: str = "load",
                   path_template: str = "grant", status: int | None = None) -> FanvueAuthDead:
        grant_id, generation, revision = _ident(grant) if grant is not None else (None, None, None)
        return FanvueAuthDead(method, path_template, status, reason, grant_path=str(self.path),
                              grant_id=grant_id if isinstance(grant_id, str) else None,
                              generation=generation if type(generation) is int else None,
                              revision=revision if type(revision) is int else None)

    def load(self) -> Grant:
        with self._lock:
            try:
                st = self.path.stat()
                stamp = (st.st_ino, st.st_mtime_ns, st.st_size)
                if self._grant is None or self._seen != stamp:
                    self._grant, self._seen = self._decrypt(json.loads(self.path.read_bytes())), stamp
            except FileNotFoundError as e:
                raise self._auth_dead("no_grant") from e
            return self._grant

    def _reload(self) -> Grant:
        with self._lock:
            self._grant, self._seen = None, None
        return self.load()

    def client_id(self) -> str:
        return self.load().client_id

    def lease(self) -> Lease:
        grant = self._current()
        if self._fresh(grant):
            return grant.lease()
        return self._renew(grant.lease(), forced=False)

    def force_refresh(self, used: Lease) -> Lease:
        return self._renew(used, forced=True)

    def dead(self, err: FanvueAuthDead, used: Lease) -> FanvueAuthDead:
        reason = "missing_scope" if err.code == "missing_scope" else "unauthorized"
        self.mark_dead(reason, used)
        return self._auth_dead(reason, used, method=err.method, path_template=err.path_template, status=err.status)

    def mark_dead(self, reason: str, used: Grant | Lease) -> bool:
        try:
            with grant_lock(self.path):
                env = _read_env(self.path)
                if env is None or _ident(env) != _ident(used) or env.get("dead_at") is not None:
                    return False
                _PENDING.pop(self._key, None)
                env["dead_at"] = self._clock()
                _write_atomic(self.path, json.dumps(env).encode(), mkdir=False)
        except (FanvueAPIError, OSError):
            return False
        log.warning("Fanvue grant %s is dead (%s): the creator must reconnect Fanvue", self.path.parent.name, reason)
        return True

    def _dead(self, reason: str, grant: Grant) -> FanvueAuthDead:
        self.mark_dead(reason, grant)
        return self._auth_dead(reason, grant)

    def _fresh(self, grant: Grant) -> bool:
        return grant.tokens.expires_at - REFRESH_EARLY_S > self._clock()

    def _locked(self) -> contextlib.AbstractContextManager[None]:
        return grant_lock(self.path)

    def _current(self) -> Grant:
        if self._key in _PENDING:
            with self._locked(), self._refresh_scope():
                return self._settle()
        grant = self.load()
        if grant.dead_at is not None:
            raise self._auth_dead("grant_dead", grant)
        return grant

    def _settle(self) -> Grant:
        pending = _PENDING.get(self._key)
        if pending is not None:
            env = _read_env(self.path)
            if env is None:
                _PENDING.pop(self._key, None)
                raise self._auth_dead("no_grant")
            if _ident(env)[:2] != _ident(pending)[:2] or env.get("dead_at") is not None:
                _PENDING.pop(self._key, None)
                log.warning("Fanvue grant %s moved on to generation %s: unsaved refresh discarded",
                            self.path.parent.name, env.get("generation"))
            else:
                self._commit(pending)
                return pending
        grant = self._reload()
        if grant.dead_at is not None:
            raise self._auth_dead("grant_dead", grant)
        return grant

    def _renew(self, used: Lease, *, forced: bool) -> Lease:
        with self._locked(), self._refresh_scope() as check_owner:
            grant = self._settle()
            if (forced and _ident(grant) != _ident(used)) or (not forced and self._fresh(grant)):
                return grant.lease()
            if self._key in _PENDING:
                raise FanvueGrantBusy(*_TOKEN, None, "grant_unsaved", retry_after="30")
            keys = self._app_keys() if self._app_keys is not None else None
            if keys is None or self._transport is None:
                raise FanvueAppConfigError(*_TOKEN, None, "not_configured")
            if keys[0] != grant.client_id:
                raise FanvueAppConfigError(*_TOKEN, None, "client_id_mismatch")
            env = _read_env(self.path)
            if env is None:
                raise self._auth_dead("no_grant")
            sent = self._presented(env, grant)
            return self._present(grant, env, keys, sent, check_owner)

    def _presented(self, env: dict[str, Any], grant: Grant) -> int:
        mark = env.get("inflight")
        if not isinstance(mark, dict) or mark.get("rt") != _rt_hash(grant.tokens.refresh_token):
            return 0
        if not _mine(mark):
            if _holder_alive(self._lock_dir, mark.get("boot")):
                raise FanvueGrantBusy(*_TOKEN, None, "grant_busy", retry_after="5")
            log.warning("Fanvue grant %s: the process refreshing it died with the outcome unknown; taking it over",
                        self.path.parent.name)
        due = mark.get("due")
        if isinstance(due, (int, float)) and due > self._clock():
            raise FanvueGrantBusy(*_TOKEN, None, "refresh_retrying", retry_after=str(int(due - self._clock()) + 1))
        sent = mark.get("sent")
        return sent if type(sent) is int and sent > 0 else 1

    def _mark(self, env: dict[str, Any], grant: Grant, sent: int, due: float | None = None) -> None:
        if sent:
            _hold_boot(self._lock_dir)
            env["inflight"] = {"rt": _rt_hash(grant.tokens.refresh_token), "at": time.time(), "boot": _BOOT,
                               "pid": os.getpid(), "sent": sent, "due": due}
        else:
            env.pop("inflight", None)
        _write_atomic(self.path, json.dumps(env).encode(), mkdir=False)

    def _present(self, grant: Grant, env: dict[str, Any], keys: tuple[str, str], sent: int,
                 check_owner: Callable[[], None] | None) -> Lease:
        data = {"grant_type": "refresh_token", "refresh_token": grant.tokens.refresh_token}
        for again in (False, True):
            if again:
                log.warning("Fanvue refresh reply for %s lost: presenting the same refresh token once more",
                            self.path.parent.name)
                self._sleep(RESEND_PAUSE_S)
            if check_owner is not None:
                check_owner()
            try:
                self._mark(env, grant, sent + 1, due=self._clock() + _step(sent + 1))
            except OSError as e:
                log.error("ALERT Fanvue grant %s cannot record its refresh: not presenting the token",
                          self.path.parent.name)
                raise FanvueGrantBusy(*_TOKEN, None, "grant_unwritable", retry_after="30") from e
            sent += 1
            reply: TokenReply | None = None
            try:
                reply = token_post(self._transport, keys, data, REFRESH_TIMEOUT_S)
            except requests.RequestException as e:
                if _never_sent(e):
                    self._unmark(env, grant, sent - 1)
                    raise FanvueUnreachable(*_TOKEN, None, "fanvue_unreachable") from e
            if reply is not None and reply.status != 200:
                if reply.code == "invalid_grant":
                    raise self._dead("invalid_grant", grant)
                if _unspent(reply):
                    self._unmark(env, grant, sent - 1)
                else:
                    self._backoff(env, grant, sent)
                raise self._refused(reply)
            fresh = self._rotated(grant, reply.body) if reply is not None else None
            if fresh is not None:
                self._commit(fresh)
                return fresh.lease()
            if reply is not None:
                malformed = env.get("malformed")
                env["malformed"] = malformed + 1 if type(malformed) is int else 1
                if env["malformed"] >= MALFORMED_LIMIT:
                    raise self._dead("malformed_token", grant)
        wait = self._backoff(env, grant, sent)
        raise FanvueGrantBusy(*_TOKEN, None, "refresh_retrying", retry_after=str(wait))

    def _backoff(self, env: dict[str, Any], grant: Grant, sent: int) -> int:
        wait = _step(sent)
        try:
            self._mark(env, grant, sent, due=self._clock() + wait)
        except OSError:
            log.warning("Fanvue grant %s: refresh backoff not recorded", self.path.parent.name)
        return wait

    def _unmark(self, env: dict[str, Any], grant: Grant, sent: int) -> None:
        try:
            self._mark(env, grant, sent)
        except OSError:
            log.warning("Fanvue grant %s: in-flight marker left set", self.path.parent.name)

    @staticmethod
    def _refused(reply: TokenReply) -> FanvueAPIError:
        if reply.status == 401 or reply.code == "invalid_client":
            return FanvueAppConfigError(*_TOKEN, reply.status, reply.code or "invalid_client")
        if reply.status == 429:
            return FanvueRateLimited(*_TOKEN, reply.status, reply.code)
        if reply.status >= 500:
            return FanvueUnavailable(*_TOKEN, reply.status, reply.code)
        return FanvueAPIError(*_TOKEN, reply.status, reply.code)

    def _rotated(self, grant: Grant, body: dict | None) -> Grant | None:
        if body is None:
            return None
        access, ttl, scope = body.get("access_token"), expires_in(body), body.get("scope")
        refresh = body.get("refresh_token")
        if not token_shaped(access) or ttl is None:
            return None
        if refresh is None or refresh == grant.tokens.refresh_token:
            refresh = grant.tokens.refresh_token
        elif not token_shaped(refresh):
            return None
        now = self._clock()
        return replace(grant, revision=grant.revision + 1, tokens=replace(
            grant.tokens, access_token=access, refresh_token=refresh, expires_at=now + ttl,
            scope=scope if isinstance(scope, str) and scope else grant.tokens.scope, refreshed_at=now))

    def _commit(self, grant: Grant) -> None:
        try:
            _write_atomic(self.path, json.dumps(self._encrypt(grant)).encode(), mkdir=False)
            st = self.path.stat()
        except Exception:
            _PENDING[self._key] = grant
            log.error("ALERT Fanvue grant %s refreshed but not saved: serving from memory, retrying the write on "
                      "every call; a restart before it lands kills the chain", self.path.parent.name)
            return
        _PENDING.pop(self._key, None)
        with self._lock:
            self._grant, self._seen = grant, (st.st_ino, st.st_mtime_ns, st.st_size)

    def write_new(self, tokens: dict[str, Any], client_id: str, generation: int) -> Grant:
        ttl = expires_in(tokens)
        if not tokens.get("access_token") or not tokens.get("refresh_token") or ttl is None:
            raise ValueError("a Fanvue token answer needs access_token, refresh_token and expires_in")
        if not token_shaped(tokens["access_token"]) or not token_shaped(tokens["refresh_token"]):
            raise ValueError("a Fanvue token answer holds a malformed token")
        now = self._clock()
        grant = Grant(client_id=client_id, grant_id=_b64e(secrets.token_bytes(16)), generation=int(generation),
                      dead_at=None, tokens=Tokens(
                          access_token=tokens["access_token"], refresh_token=tokens["refresh_token"],
                          expires_at=now + ttl, scope=tokens.get("scope") or "", obtained_at=now))
        body = json.dumps(self._encrypt(grant)).encode()
        with self._lock:
            _write_atomic(self.path, body)
            self._grant, self._seen = None, None
        _PENDING.pop(self._key, None)
        return grant

    def write_next(self, tokens: dict[str, Any], client_id: str) -> Grant:
        with grant_lock(self.path):
            try:
                env = json.loads(self.path.read_bytes())
            except FileNotFoundError:
                generation = 0
            except ValueError as e:
                raise GrantCorrupt(f"{self.path.name} is not a grant envelope") from e
            else:
                generation = env.get("generation") if isinstance(env, dict) else None
                if type(generation) is not int:
                    raise GrantCorrupt(f"{self.path.name} has no generation")
            return self.write_new(tokens, client_id, generation + 1)

    def _grants_exist(self) -> bool:
        return any(self.path.parent.parent.glob(f"*/{self.path.name}"))

    def _token_key(self) -> tuple[str, bytes]:
        primary, previous = _env_keys()
        if primary is not None:
            return primary
        if previous:
            raise ValueError("FANVUE_TOKEN_PREVIOUS_KEYS is set without FANVUE_TOKEN_KEY: no key to write grants with")
        if keys := _file_keys():
            return keys[0]
        if os.environ.get("OI_CELL_MAP"):
            raise TokenKeyLost("a shared Fanvue token key is required in a Placement Cell")
        path = key_path()
        with _file_lock(path, path.with_name(path.name + ".lock")):
            if keys := _file_keys():
                return keys[0]
            if self._grants_exist():
                raise TokenKeyLost(f"{path.name} is missing while Fanvue grants exist: restore it, never regenerate it")
            key = secrets.token_bytes(32)
            _write_atomic(path, f"{hashlib.sha256(key).digest()[:8].hex()}:{_b64e(key)}\n".encode())
        log.warning("Fanvue token key generated at %s: keep it out of backups, never rotate or lose it", path)
        return _file_keys()[0]

    def _encrypt(self, grant: Grant) -> dict[str, Any]:
        kid, key = self._token_key()
        nonce = secrets.token_bytes(12)
        ct = AESGCM(key).encrypt(nonce, json.dumps(asdict(grant.tokens)).encode(),
                                 _aad(grant.grant_id, grant.generation))
        return {"v": ENVELOPE_VERSION, "kid": kid, "client_id": grant.client_id, "grant_id": grant.grant_id,
                "generation": grant.generation, "revision": grant.revision, "kind": "creator",
                "dead_at": grant.dead_at, "nonce": _b64e(nonce), "ct": _b64e(ct)}

    def _decrypt(self, env: dict[str, Any]) -> Grant:
        key = _keyring().get(str(env.get("kid")))
        if key is None:
            raise self._auth_dead("unknown_key", env)
        try:
            body = AESGCM(key).decrypt(_b64d(env["nonce"]), _b64d(env["ct"]),
                                       _aad(env["grant_id"], int(env["generation"])))
        except Exception as e:
            raise self._auth_dead("decrypt_failed", env) from e
        revision = env.get("revision", 0)
        return Grant(client_id=env["client_id"], grant_id=env["grant_id"], generation=int(env["generation"]),
                     dead_at=env.get("dead_at"), tokens=Tokens(**json.loads(body)),
                     revision=revision if type(revision) is int else 0)


_REFUSED_UNREAD = frozenset({"invalid_request", "unauthorized_client"})
_PRE_SEND = (requests.exceptions.ConnectTimeout, requests.exceptions.ProxyError, requests.exceptions.URLRequired,
             requests.exceptions.MissingSchema, requests.exceptions.InvalidSchema, requests.exceptions.InvalidURL,
             requests.exceptions.InvalidHeader, requests.exceptions.InvalidJSONError)


def _unspent(reply: TokenReply) -> bool:
    return (reply.status in (401, 429) or reply.code == "invalid_client"
            or (reply.status == 400 and reply.code in _REFUSED_UNREAD))


def _step(sent: int) -> int:
    return min(RETRY_BASE_S * 2 ** min(sent, 16), RETRY_MAX_S)


def _chain(e: BaseException) -> Iterator[object]:
    todo, seen = [e], set()
    while todo:
        x = todo.pop()
        if id(x) in seen or len(seen) > 16:
            continue
        seen.add(id(x))
        yield x
        if isinstance(x, BaseException):
            todo += [y for y in (getattr(x, "reason", None), x.__cause__, x.__context__, *x.args[:1])
                     if isinstance(y, BaseException)]


def _never_sent(e: BaseException) -> bool:
    import urllib3.exceptions

    if isinstance(e, _PRE_SEND):
        return True
    for x in _chain(e):
        if isinstance(x, (urllib3.exceptions.NewConnectionError, ssl.SSLCertVerificationError)):
            return True
        if isinstance(x, ssl.SSLError) and "HANDSHAKE" in str(getattr(x, "reason", None) or x).upper():
            return True
    return False
