from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import re
import stat
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import push_decide as pd
import push_native

log = logging.getLogger("of-relay.push")

DEFAULT_PATH = Path(__file__).resolve().parent / "secrets" / "fcm-service-account.json"
PATH = Path(os.environ.get("FCM_SERVICE_ACCOUNT_FILE", "").strip() or DEFAULT_PATH)
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
CHANNEL = "activity"
JWT_EXP_S = 3600
TOKEN_EARLY_S = 300
REFUSED_S = 60.0
BLIP_S = 0.5
RETRY_AFTER_429 = "60"
DATA_KEYS = ("v", "tag", "href", "type", "account_id", "sid")
OAUTH_ERRORS = frozenset({"invalid_grant", "invalid_client", "invalid_request", "invalid_scope",
                          "unauthorized_client", "unsupported_grant_type", "access_denied"})


@dataclass(frozen=True, slots=True)
class _Config:
    project_id: str
    client_email: str
    key: rsa.RSAPrivateKey
    kid: str | None
    token_uri: str


Answer = tuple[int | None, str | None]

_parsed = False
_version: tuple | None = None
_cfg: _Config | None = None
_token: tuple[_Config, str, float] | None = None
_held: tuple[float, Answer] | None = None
_reload = threading.Lock()
_lock: asyncio.Lock | None = None
_lock_loop: asyncio.AbstractEventLoop | None = None


def _parse(path: Path) -> _Config:
    raw = json.loads(path.read_bytes())
    if not isinstance(raw, dict):
        raise ValueError("not a JSON object")
    fields = [raw.get(k) for k in ("project_id", "client_email", "private_key")]
    if not all(isinstance(v, str) and v.strip() for v in fields):
        raise ValueError("needs project_id, client_email and private_key")
    project_id, client_email, pem = fields
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ValueError("private_key is not RSA")
    kid = raw.get("private_key_id")
    token_uri = raw.get("token_uri")
    token_uri = token_uri if isinstance(token_uri, str) and token_uri else TOKEN_URI
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", project_id) or not _https_url(token_uri):
        raise ValueError("project_id or token_uri unusable")
    return _Config(project_id, client_email, key, kid if isinstance(kid, str) and kid else None, token_uri)


def _https_url(raw: str) -> bool:
    try:
        u = httpx.URL(raw)
        return u.scheme == "https" and bool(u.host) and (u.port is None or 0 < u.port < 65536)
    except (httpx.InvalidURL, ValueError, TypeError):
        return False


def _current() -> _Config | None:
    with _reload:
        return _reload_locked()


def _reload_locked() -> _Config | None:
    global _parsed, _version, _cfg, _token, _held
    try:
        st = PATH.stat()
        v = (st.st_ino, st.st_size, st.st_mtime_ns, stat.S_ISREG(st.st_mode), os.access(PATH, os.R_OK))
    except OSError:
        v = None
    if _parsed and v == _version:
        return _cfg
    cfg = None
    if v is None:
        log.info("FCM push off: no service-account key at %s", PATH)
    elif not v[3]:
        log.warning("FCM push off: %s is not a regular file", PATH)
    else:
        try:
            cfg = _parse(PATH)
        except Exception as e:
            log.warning("FCM push off: service-account key at %s unusable (%s)", PATH, e.__class__.__name__)
        else:
            log.info("FCM push on: project %s", cfg.project_id)
    _parsed, _version, _cfg, _token, _held = True, v, cfg, None, None
    return cfg


def enabled() -> bool:
    return _current() is not None


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _assertion(cfg: _Config) -> str:
    header = {"alg": "RS256", "typ": "JWT"}
    if cfg.kid:
        header["kid"] = cfg.kid
    iat = int(time.time())
    claims = {"iss": cfg.client_email, "scope": SCOPE, "aud": cfg.token_uri, "iat": iat, "exp": iat + JWT_EXP_S}
    signing = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    sig = cfg.key.sign(signing.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing}.{_b64(sig)}"


def _cached(cfg: _Config) -> str | None:
    t = _token
    if t is not None and t[0] is cfg and time.monotonic() < t[2]:
        return t[1]
    return None


def _mint_lock() -> asyncio.Lock:
    # Python 3.12 binds a Lock to the first loop that waits on it; a new loop (asyncio.run per test) needs a new Lock.
    global _lock, _lock_loop
    loop = asyncio.get_running_loop()
    if _lock is None or _lock_loop is not loop:
        _lock, _lock_loop = asyncio.Lock(), loop
    return _lock


def _gone() -> pd.Sent:
    if _cfg is None:
        return pd.Sent(401, note="fcm push is not configured on this relay")
    return pd.Sent(503)


def _hold(cfg: _Config, answer: Answer, seconds: float) -> Answer:
    global _held
    if _cfg is cfg:
        _held = (time.monotonic() + seconds, answer)
    return answer


def _not_before(answer: Answer, seconds: float) -> Answer:
    try:
        if answer[1] is not None and float(answer[1]) < seconds:
            return answer[0], f"{seconds:g}"
    except ValueError:
        pass
    return answer


def _retry_after_s(raw: str | None) -> float:
    try:
        s = float(raw) if raw is not None else BLIP_S
    except ValueError:
        s = BLIP_S
    return min(max(s, BLIP_S), REFUSED_S) if math.isfinite(s) else BLIP_S


async def _bearer(cfg: _Config, client: httpx.AsyncClient) -> str | Answer | pd.Sent:
    global _token
    if tok := _cached(cfg):
        return tok
    async with _mint_lock():
        if _current() is not cfg:
            return _gone()
        if tok := _cached(cfg):
            return tok
        if _held is not None and time.monotonic() < _held[0]:
            return _held[1]
        try:
            r = await client.post(cfg.token_uri, data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": _assertion(cfg)})
        except httpx.HTTPError:
            return _hold(cfg, (None, None), BLIP_S)
        if r.status_code == 429 or r.status_code >= 500:
            ra = r.headers.get("retry-after")
            secs = _retry_after_s(ra)
            return _hold(cfg, _not_before((429 if r.status_code == 429 else 503, ra), secs), secs)
        if not 200 <= r.status_code < 300:
            log.warning("FCM token refused status=%s error=%s", r.status_code, _oauth_error(r))
            return _hold(cfg, (401, None), REFUSED_S)
        try:
            body = r.json()
            tok, ttl = body["access_token"], float(body["expires_in"])
            if not isinstance(tok, str) or not re.fullmatch(r"[\x21-\x7e]{1,4096}", tok) or not 0 < ttl < math.inf:
                raise ValueError
        except (ValueError, KeyError, TypeError, OverflowError):
            log.warning("FCM token answer unreadable status=%s", r.status_code)
            return _hold(cfg, (503, None), BLIP_S)
        if _cfg is cfg:
            life = min(ttl, JWT_EXP_S)
            _token = (cfg, tok, time.monotonic() + max(life - TOKEN_EARLY_S, life / 2))
        return tok


def _oauth_error(r: httpx.Response) -> str:
    try:
        e = r.json().get("error")
    except (ValueError, AttributeError):
        return "?"
    return e if isinstance(e, str) and e in OAUTH_ERRORS else "?"


def _compact_json(obj: object) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "replace")


def _message(token: str, payload: dict) -> dict:
    data = {k: str(payload[k]) for k in DATA_KEYS if payload.get(k) is not None}
    return {"message": {
        "token": token,
        "notification": {"title": payload.get("title", ""), "body": payload.get("body", "")},
        "data": data,
        "android": {"priority": "HIGH", "ttl": f"{pd.TTL_S}s",
                    "notification": {"tag": data.get("tag", ""), "channel_id": CHANNEL}},
    }}


def _invalid_token(r: httpx.Response) -> bool:
    if r.status_code not in (400, 404):
        return False
    try:
        error = r.json()["error"]
        details = error["details"]
    except (ValueError, KeyError, TypeError):
        return False
    if not isinstance(details, list):
        return False
    if r.status_code == 404:
        return any(isinstance(d, dict) and d.get("errorCode") == "UNREGISTERED" for d in details)
    return error.get("status") == "INVALID_ARGUMENT" and any(
        isinstance(v, dict) and v.get("field") == "message.token"
        for d in details if isinstance(d, dict) and isinstance(d.get("fieldViolations"), list)
        for v in d["fieldViolations"]
    )


_AUTH_REFUSED = "fcm refused the relay's push credentials; check its key file"


async def send(token: str, topic: str, payload: dict, urgency: str, client: httpx.AsyncClient) -> pd.Sent:
    global _token
    cfg = _current()
    if cfg is None:
        return _gone()
    bearer = await _bearer(cfg, client)
    if isinstance(bearer, pd.Sent):
        return bearer
    if not isinstance(bearer, str):
        return pd.Sent(*bearer)
    if _current() is not cfg:
        return _gone()
    body = _compact_json(_message(token, payload))
    if not push_native.fenced():
        return pd.Sent(None)
    try:
        r = await client.post(SEND_URL.format(project_id=cfg.project_id), content=body,
                              headers={"Authorization": f"Bearer {bearer}", "Content-Type": "application/json"})
    except httpx.HTTPError:
        return pd.Sent(None)
    s = r.status_code
    if 200 <= s < 300:
        return pd.Sent(200)
    if _invalid_token(r):
        return pd.Sent(410)
    if _current() is not cfg:
        return _gone()
    if s == 401:
        if _token is not None and _token[1] == bearer:
            _token = None
        return pd.Sent(503, note=_AUTH_REFUSED)
    if s == 429:
        return pd.Sent(429, r.headers.get("retry-after") or RETRY_AFTER_429)
    if s >= 500:
        return pd.Sent(503, r.headers.get("retry-after"))
    return pd.Sent(400)
