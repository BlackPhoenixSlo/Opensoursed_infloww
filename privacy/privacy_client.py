from __future__ import annotations

import argparse
import base64
import json
import logging
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

from fixture_guard import IdentityError, load_identity
from secret_mask import mask_text

log = logging.getLogger("of-relay.privacy.client")

API_BASE = "https://service.privacy.com.br"
DEFAULT_TIMEOUT_S = 30
REFRESH_PATH = "/auth/identity/refresh-token"
REFRESH_TIMEOUT_S = 10
REFRESH_RETRY_S = 300


class PrivacyAPIError(Exception):
    status_code = 502
    token_replaced = False

    def __init__(self, message: str, *, status_code: int | None = None, response: Any = None) -> None:
        super().__init__(message)
        self.response = response
        if response is not None:
            self.status_code = response.status_code
        elif status_code is not None:
            self.status_code = status_code


def _jwt_claims(token: str) -> Any:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def _jwt_uid(token: str) -> str:
    try:
        uid = _jwt_claims(token)["uid"]
    except (IndexError, ValueError, KeyError, TypeError):
        raise PrivacyAPIError("session token carries no uid claim") from None
    if isinstance(uid, bool) or not isinstance(uid, int | str) or not str(uid).isdigit():
        raise PrivacyAPIError("session token uid claim is not a decimal id")
    return str(uid)


class PrivacySession:
    def __init__(self, data: Any) -> None:
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token.strip():
            raise PrivacyAPIError("session has no token")
        self.token = token.strip()
        self.account_id = _jwt_uid(self.token)
        self._refresh_lock = threading.Lock()
        self._refresh_tried_at: float | None = None

    @classmethod
    def load(cls, path: Path) -> "PrivacySession":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise PrivacyAPIError(f"cannot read session ({type(e).__name__})") from None
        return cls(data)


class PrivacyClient:
    proxy_label: str | None = None
    proxy_url: str | None = None

    def __init__(self, session: PrivacySession, *, http: Any = None, timeout: float = DEFAULT_TIMEOUT_S,
                 proxies: dict[str, str] | None = None, proxy_label: str | None = None,
                 on_refresh: Callable[[str], Any] | None = None, now: Callable[[], float] = time.time) -> None:
        self.session = session
        self.timeout = timeout
        self.proxy_label = proxy_label
        self.proxy_url = (proxies or {}).get("https")
        self._on_refresh = on_refresh
        self._now = now
        if http is None:
            from curl_cffi import CurlOpt, requests
            from of_origin import IMPERSONATE
            http = requests.Session(impersonate=IMPERSONATE, proxies=proxies,
                                    curl_options={CurlOpt.NOPROXY: ""} if proxies else None)
        self.http = http

    def retire_http(self) -> None:
        from curl_cffi.requests import Session

        if isinstance(self.http, Session):
            self.http.close()

    def _refresh_due(self) -> bool:
        try:
            claims = _jwt_claims(self.session.token)
            iat, exp = float(claims["iat"]), float(claims["exp"])
        except (IndexError, ValueError, KeyError, TypeError, OverflowError):
            return False
        now = self._now()
        if not iat + (exp - iat) / 2 <= now < exp:
            return False
        tried = self.session._refresh_tried_at
        return tried is None or now - tried >= REFRESH_RETRY_S

    def _fetch_refreshed(self) -> PrivacySession | None:
        try:
            resp = self.http.request("GET", API_BASE + REFRESH_PATH,
                                     headers={"Authorization": f"Bearer {self.session.token}"},
                                     timeout=min(self.timeout, REFRESH_TIMEOUT_S))
        except OSError as e:
            log.warning("privacy token refresh failed: %s, keeping the current token", type(e).__name__)
            return None
        if not 200 <= resp.status_code < 300:
            log.warning("privacy token refresh failed: HTTP %d, keeping the current token", resp.status_code)
            return None
        try:
            fresh = PrivacySession(resp.json())
        except (ValueError, RecursionError, PrivacyAPIError):
            log.warning("privacy token refresh failed: HTTP %d without a usable token, keeping the current token",
                        resp.status_code)
            return None
        if fresh.account_id != self.session.account_id:
            log.warning("privacy token refresh failed: refreshed token names another account, keeping the current "
                        "token")
            return None
        return fresh

    def refresh_if_due(self) -> None:
        if not self._refresh_due():
            return
        with self.session._refresh_lock:
            if not self._refresh_due():
                return
            try:
                fresh = self._fetch_refreshed()
                if fresh is None:
                    return
                if self._on_refresh is not None:
                    try:
                        self._on_refresh(fresh.token)
                    except Exception as e:
                        log.warning("privacy token refresh hook failed: %s", type(e).__name__)
                self.session.token = fresh.token
                log.info("privacy token refreshed")
            except Exception as e:
                log.warning("privacy token refresh crashed: %s, keeping the current token", type(e).__name__)
            finally:
                self.session._refresh_tried_at = self._now()

    def _request(self, method: str, path: str, params: Any = None, *, exact: bool = False) -> Any:
        self.refresh_if_due()
        url = API_BASE + path + (f"?{urlencode(params)}" if params else "")
        token = self.session.token
        try:
            resp = self.http.request(method, url, headers={"Authorization": f"Bearer {token}"},
                                     timeout=self.timeout)
        except OSError as e:
            raise PrivacyAPIError(f"{method} {path}: {type(e).__name__}") from None
        if not 200 <= resp.status_code < 300:
            error = PrivacyAPIError(f"{method} {path}: HTTP {resp.status_code}", response=resp)
            error.token_replaced = token != self.session.token
            raise error
        try:
            return json.loads(resp.text, parse_float=Decimal) if exact else resp.json()
        except ValueError:
            raise PrivacyAPIError(f"{method} {path}: HTTP {resp.status_code} without a JSON body") from None

    def get_profile(self) -> dict:
        body = self._request("GET", "/profile/Users")
        if not isinstance(body, dict):
            raise PrivacyAPIError("GET /profile/Users: not an object")
        return body


def identity_matches(session: PrivacySession, identity: Path, *, http: Any = None) -> bool:
    creator = load_identity(identity)[0].strip()
    return str(PrivacyClient(session, http=http).get_profile().get("id")) == creator


def whoami(session: Path, identity: Path, *, http: Any = None) -> int:
    try:
        matched = identity_matches(PrivacySession.load(session), identity, http=http)
    except (IdentityError, PrivacyAPIError) as e:
        print(f"whoami: {mask_text(e)}", file=sys.stderr)
        return 2
    if matched:
        print("identity: match")
        return 0
    print("identity: mismatch")
    return 1


def main(argv: list[str], *, http: Any = None) -> int:
    ap = argparse.ArgumentParser(prog="privacy_client.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("whoami")
    w.add_argument("--session", type=Path, required=True)
    w.add_argument("--identity", type=Path, required=True)
    a = ap.parse_args(argv)
    return whoami(a.session, a.identity, http=http)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))
    raise SystemExit(main(sys.argv[1:]))
