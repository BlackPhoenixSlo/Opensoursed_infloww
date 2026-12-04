from __future__ import annotations

import base64
from contextlib import asynccontextmanager
from dataclasses import dataclass
import hashlib
import json
import logging
import os
import re
import stat
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import push_decide as pd

if TYPE_CHECKING:
    import httpx
    from cryptography.hazmat.primitives.asymmetric import ec

log = logging.getLogger("of-relay.push")

PROD_HOST = "api.push.apple.com"
SANDBOX_HOST = "api.sandbox.push.apple.com"
JWT_REUSE_S = 3000
PAYLOAD_MAX = 4096
COLLAPSE_MAX = 64
_JSON_CHAR_MAX_BYTES = 6
_DEFAULT_CONFIG = Path(__file__).resolve().parent / "secrets" / "apns.json"
_APPLE_ID = re.compile(r"[A-Z0-9]{10}")
_DEVICE_HOSTS = "|".join(map(re.escape, (PROD_HOST, SANDBOX_HOST)))
_DEVICE_URL = re.compile(rf"(https://(?:{_DEVICE_HOSTS})/3/device/)[^\s?#/]+")


def _redact_device_url(record: logging.LogRecord) -> bool:
    msg = record.getMessage()
    redacted = _DEVICE_URL.sub(r"\1[redacted]", msg)
    if redacted != msg:
        record.msg, record.args = redacted, ()
    return True


logging.getLogger("httpx").addFilter(_redact_device_url)


class _Config(NamedTuple):
    key_id: str
    team_id: str
    key: ec.EllipticCurvePrivateKey
    ident: tuple


@dataclass
class _Connection:
    client: httpx.AsyncClient
    ident: tuple
    users: int = 0


_lock = threading.Lock()
_loaded: tuple[tuple, _Config | None] | None = None
_jwt: tuple[tuple, float, str] | None = None
_connection: _Connection | None = None
_sandbox: dict[str, tuple] = {}
_sandbox_ident: tuple | None = None


def _path() -> Path:
    return Path(os.environ.get("APNS_CONFIG_FILE", "").strip() or _DEFAULT_CONFIG)


def _read(path: Path) -> _Config | None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    try:
        d = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        log.warning("APNs push is off: cannot read %s (%s)", path, e.__class__.__name__)
        return None
    if not isinstance(d, dict) or not all(isinstance(d.get(k), str) and d[k].strip()
                                          for k in ("key_id", "team_id", "key_p8")):
        log.warning("APNs push is off: %s needs non-empty key_id, team_id and key_p8", path)
        return None
    key_id, team_id = d["key_id"].strip(), d["team_id"].strip()
    if not (_APPLE_ID.fullmatch(key_id) and _APPLE_ID.fullmatch(team_id)):
        log.warning("APNs push is off: key_id and team_id in %s must each be 10 characters A-Z 0-9", path)
        return None
    try:
        key = serialization.load_pem_private_key(d["key_p8"].encode(), password=None)
    except (ValueError, TypeError) as e:
        log.warning("APNs push is off: key_p8 in %s does not load (%s)", path, e.__class__.__name__)
        return None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        log.warning("APNs push is off: key_p8 in %s is not an EC P-256 key", path)
        return None
    try:
        import h2  # noqa: F401
    except ImportError:
        log.warning("APNs push is off: the h2 package does not import")
        return None
    pub = key.public_key().public_numbers()
    return _Config(key_id, team_id, key, (team_id, key_id, pub.x, pub.y))


def _parse(path: Path) -> _Config | None:
    try:
        return _read(path)
    except Exception as e:
        log.warning("APNs push is off: %s does not load (%s)", path, e.__class__.__name__)
        return None


def _stat(path: Path) -> tuple[tuple, os.stat_result | None]:
    try:
        st = path.stat()
    except OSError as e:
        return (str(path), e.__class__.__name__), None
    return (str(path), st.st_ino, st.st_mode, st.st_uid, st.st_gid, st.st_mtime_ns, st.st_size), st


def _config() -> _Config | None:
    global _loaded, _sandbox_ident
    path = _path()
    with _lock:
        ver, st = _stat(path)
        if _loaded is not None and _loaded[0] == ver:
            return _loaded[1]
        if st is None:
            log.info("APNs push is off: no key file at %s (%s)", path, ver[1])
            cfg = None
        elif not stat.S_ISREG(st.st_mode):
            log.warning("APNs push is off: %s is not a regular file", path)
            cfg = None
        else:
            cfg = _parse(path)
            if _stat(path)[0] != ver:
                return _loaded[1] if _loaded is not None else None
        _loaded = (ver, cfg)
        if cfg is not None and cfg.ident != _sandbox_ident:
            _sandbox.clear()
            _sandbox_ident = cfg.ident
        return cfg


def enabled() -> bool:
    return _config() is not None


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _mint(cfg: _Config, now: float) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    head = _b64(json.dumps({"alg": "ES256", "kid": cfg.key_id}, separators=(",", ":")).encode())
    claims = _b64(json.dumps({"iss": cfg.team_id, "iat": int(now)}, separators=(",", ":")).encode())
    r, s = decode_dss_signature(cfg.key.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    return f"{head}.{claims}.{_b64(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _bearer(cfg: _Config) -> str:
    global _jwt
    now = time.time()
    if _jwt is not None and _jwt[0] == cfg.ident and now - _jwt[1] < JWT_REUSE_S:
        return _jwt[2]
    token = _mint(cfg, now)
    _jwt = (cfg.ident, now, token)
    return token


def _drop_jwt(bearer: str) -> None:
    global _jwt
    if _jwt is not None and _jwt[2] == bearer:
        _jwt = None


def _encode(payload: dict, body: str) -> bytes:
    aps: dict[str, Any] = {"alert": {"title": payload.get("title", ""), "body": body}, "sound": "default"}
    account = payload.get("account_id")
    if account:
        aps["thread-id"] = account
    out = {"aps": aps, **{k: payload.get(k) for k in ("v", "tag", "href", "type")}}
    if account:
        out["account_id"] = account
    if payload.get("sid"):
        out["sid"] = payload["sid"]
    return json.dumps(out, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")


def _fit(payload: dict) -> bytes | None:
    body = str(payload.get("body") or "")
    while len(data := _encode(payload, body)) > PAYLOAD_MAX:
        if not body:
            return None
        body = body[: len(body) - max(1, (len(data) - PAYLOAD_MAX) // _JSON_CHAR_MAX_BYTES)]
    return data


def _collapse_id(tag: str) -> bytes:
    raw = tag.encode("utf-8", "replace")
    return raw if len(raw) <= COLLAPSE_MAX else hashlib.sha1(raw).hexdigest().encode()


@asynccontextmanager
async def _http(cfg: _Config):
    global _connection
    import httpx
    old = None
    if _connection is None or _connection.ident != cfg.ident:
        old = _connection
        _connection = _Connection(
            httpx.AsyncClient(http2=True, timeout=10.0, limits=httpx.Limits(max_connections=4)), cfg.ident)
    conn = _connection
    conn.users += 1
    try:
        if old is not None and not old.users:
            await old.client.aclose()
        yield conn.client
    finally:
        conn.users -= 1
        if conn is not _connection and not conn.users:
            await conn.client.aclose()


def _status(code: int, reason: str) -> int:
    if 200 <= code < 300:
        return 200
    if code == 410 or (code == 400 and reason in ("BadDeviceToken", "DeviceTokenNotForTopic")):
        return 410
    if code == 403 and reason == "ExpiredProviderToken":
        return 503
    if code == 403 and reason == "InvalidProviderToken":
        return 401
    if code == 429:
        return 429
    if code >= 500:
        return 503
    return 400


def _reason(r: httpx.Response) -> str:
    try:
        return str(r.json().get("reason") or "")
    except Exception:
        return ""


def _gone_ms(r: httpx.Response) -> int | None:
    if r.status_code != 410:
        return None
    try:
        ts = r.json().get("timestamp")
    except Exception:
        return None
    return ts if isinstance(ts, int) and not isinstance(ts, bool) and ts > 0 else None


def _note(status: int, reason: str) -> str | None:
    if status == 401:
        return f"Apple refused the relay's push credentials ({reason}); check the APNs key file"
    return None


async def send(token: str, topic: str, payload: dict, urgency: str, client: httpx.AsyncClient) -> pd.Sent:
    import httpx
    import push_native
    cfg = _config()
    if cfg is None:
        return pd.Sent(401, note="apns push is not configured on this relay")
    data = _fit(payload)
    if data is None:
        log.warning("APNs payload over %d bytes even with an empty body: not sent", PAYLOAD_MAX)
        return pd.Sent(400)
    bearer = _bearer(cfg)
    headers = {"authorization": f"bearer {bearer}", "apns-topic": topic, "apns-push-type": "alert",
               "apns-priority": "10", "apns-expiration": str(int(time.time()) + pd.TTL_S),
               "apns-collapse-id": _collapse_id(str(payload.get("tag") or "")),
               "content-type": "application/json"}
    sandbox = _sandbox.get(token) == cfg.ident
    try:
        async with _http(cfg) as http:
            if not push_native.fenced():
                return pd.Sent(None)
            r = await http.post(f"https://{SANDBOX_HOST if sandbox else PROD_HOST}/3/device/{token}",
                                content=data, headers=headers)
            reason = _reason(r)
            if not sandbox and r.status_code == 400 and reason == "BadDeviceToken":
                if not push_native.fenced():
                    return pd.Sent(None)
                r = await http.post(f"https://{SANDBOX_HOST}/3/device/{token}", content=data, headers=headers)
                reason = _reason(r)
                if 200 <= r.status_code < 300:
                    _sandbox[token] = cfg.ident
    except httpx.HTTPError:
        return pd.Sent(None)
    if r.status_code == 403 and reason == "ExpiredProviderToken":
        _drop_jwt(bearer)
    status = _status(r.status_code, reason)
    return pd.Sent(status, r.headers.get("retry-after") if r.status_code == 429 else None, _gone_ms(r),
                   _note(status, reason))


async def aclose() -> None:
    global _connection
    conn, _connection = _connection, None
    if conn is not None and not conn.users:
        await conn.client.aclose()
