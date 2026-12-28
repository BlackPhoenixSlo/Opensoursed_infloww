from __future__ import annotations

import logging
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import privacy_backend
import remote_login as rl

log = logging.getLogger("of-relay.remote-login")

SITE = "privacy.com.br"
HOME = "https://privacy.com.br/auth?route=sign-in"

_HOSTS = ("privacy.com.br", "www.privacy.com.br")
_AUTH = "privacy-web-auth"
_EMAIL_FIELD = f'{_AUTH} input[type="email"]:visible'
_PASSWORD_FIELD = f'{_AUTH} input[type="password"]:visible'
_SIGN_IN = re.compile(r"^\s*(sign\s*in|entrar)\s*$", re.I)
_JWT_COOKIE = "privacy_jwt"
# privacy_jwt is an encrypted JWE, not the API Bearer: it only signals sign-in; the id comes from the Bearer.
_SIGNED_IN = "signed-in"
_API_HOST = "service.privacy.com.br"
_CHAT = "https://privacy.com.br/chat"
BEARER_WAIT_S = 25.0
_JWT = re.compile(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_OTP_SELECTORS = (
    'input[autocomplete="one-time-code"]', 'input[name="code"]', 'input[name="otp"]',
    'input[name*="2fa" i]', 'input[name*="mfa" i]',
)
OTP_FIELD = ", ".join(f"{s}:visible" for s in _OTP_SELECTORS)
OTP_SUBMIT_BUTTON = 'button[type="submit"]:visible'
CHALLENGE_FIRST = False
BLOCKED_URLS = None
_REFUSED = re.compile(
    r"(invalid|incorrect|wrong|inv[aá]lid|incorret|errad)[^.\n]{0,40}"
    r"(password|e-?mail|cpf|credentials|login|senha|dados|usu[aá]rio)"
    r"|(password|senha|e-?mail|cpf|credentials|credenciais|dados)[^.\n]{0,40}"
    r"(invalid|incorrect|wrong|inv[aá]lid|incorret|errad)", re.I)
_SOCIAL_HOSTS = ("accounts.google.com", "appleid.apple.com", "facebook.com", "twitter.com", "x.com")
SOCIAL_UNSUPPORTED = "social sign-in is not supported here; sign in with email or CPF and password"
REFUSED = "the email/CPF or password was not accepted"

_AUTH_TEXT_JS = """() => {
  const root = document.querySelector('privacy-web-auth');
  const shadow = root && root.shadowRoot;
  if (!shadow) return '';
  return [...shadow.children]
    .filter((el) => !['STYLE', 'SCRIPT', 'TEMPLATE'].includes(el.tagName))
    .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
    .map((el) => el.innerText || '').join('\\n');
}"""


def init_scripts() -> tuple[str, ...]:
    return ()


def _sign_in(page):
    return page.locator(_AUTH).get_by_role("button", name=_SIGN_IN).filter(visible=True)


def fill_login_form(page, email: str, password: str, *, wait_s: float = rl.FORM_WAIT_S) -> None:
    user = page.locator(_EMAIL_FIELD).first
    rl.await_form(page, user, SITE, wait_s)
    rl.fill_verified(user, email.strip(), "email or CPF", SITE)
    rl.fill_verified(page.locator(_PASSWORD_FIELD).first, password, "password", SITE)


def submit_login_form(page) -> None:
    try:
        _sign_in(page).first.click(timeout=rl.FIELD_TIMEOUT_MS)
        return
    except Exception as e:  # noqa: BLE001
        log.info("clicking privacy.com.br's Sign In failed: %s", type(e).__name__)
    try:
        page.locator(_PASSWORD_FIELD).first.press("Enter", timeout=rl.FIELD_TIMEOUT_MS)
    except Exception:
        raise rl.LoginFormError("Couldn't submit privacy.com.br's sign-in form; try again") from None


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except Exception:  # noqa: BLE001
        return ""


def login_error(page) -> str | None:
    host = _host(page.url)
    if any(host == h or host.endswith(f".{h}") for h in _SOCIAL_HOSTS):
        return SOCIAL_UNSUPPORTED
    if not rl.visible(page, _sign_in):
        return None
    try:
        text = page.evaluate(_AUTH_TEXT_JS)
    except Exception:  # noqa: BLE001
        return None
    return REFUSED if any(_REFUSED.search(line) for line in (text or "").splitlines()) else None


def _user_agent(page) -> str:
    try:
        return _text(page.evaluate("() => navigator.userAgent || ''"))
    except Exception:  # noqa: BLE001
        return ""


def _text(v: Any) -> str:
    return "" if v is None else str(v)


def _uid(token: str) -> str | None:
    try:
        return privacy_backend.PrivacySession({"token": token}).account_id
    except privacy_backend.APIError:
        return None


def _has_jwt_cookie(context) -> bool:
    try:
        return any(c.get("name") == _JWT_COOKIE and c.get("value")
                   for c in context.cookies(["https://privacy.com.br"]))
    except Exception:  # noqa: BLE001
        return False


def code_refused(_page) -> None:
    return None


def logged_in(page, context) -> str | None:
    if _host(page.url) not in _HOSTS or urlparse(page.url).path.startswith("/auth"):
        return None
    return _SIGNED_IN if _has_jwt_cookie(context) else None


def _bearer_of(request) -> tuple[str, str] | None:
    try:
        if _host(request.url) != _API_HOST:
            return None
        scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    except Exception:  # noqa: BLE001
        return None
    token = token.strip()
    if scheme.lower() != "bearer" or not _JWT.fullmatch(token) or any(len(s) % 4 == 1 for s in token.split(".")):
        return None
    uid = _uid(token)
    return (token, uid) if uid else None


def _bearer(job: rl.RemoteLoginJob, page) -> tuple[str, str] | None:
    deadline = min(time.time() + BEARER_WAIT_S, job.expires_at)
    seen: list[tuple[str, str]] = []

    def on_request(request) -> None:
        found = _bearer_of(request)
        if found and not seen and time.time() <= deadline:
            seen.append(found)

    page.on("request", on_request)
    try:
        rl.goto(page, _CHAT, timeout_ms=max(100.0, (deadline - time.time()) * 1000))
        while not seen and (left := deadline - time.time()) > 0:
            rl.check(job)
            rl.wait(page, min(0.5, left))
        rl.check(job)
    finally:
        page.remove_listener("request", on_request)
    return seen[0] if seen else None


def capture(job: rl.RemoteLoginJob, page, context) -> tuple[str, tuple[rl.RemoteLoginJob, dict[str, str]]]:
    found = _bearer(job, page)
    if not found:
        raise rl.LoginFailure("logged in, but privacy.com.br's chat page sent no API token in time — try again")
    token, account_id = found
    job.hide(token)
    user_agent = _user_agent(page)
    if not user_agent:
        raise RuntimeError("logged in, but the browser reported no user agent — try again")
    cred = {"token": token, "accountId": account_id, "user_agent": user_agent}
    return account_id, (job, cred)


def claim(captured: tuple[rl.RemoteLoginJob, dict[str, str]]) -> tuple[dict, dict]:
    _, cred = captured
    return privacy_backend.prove(cred)


def save(job: rl.RemoteLoginJob, claimed: tuple[dict, dict]) -> Path:
    me, session = claimed
    return privacy_backend.save(session, me, nickname=job.nickname,
                                make_active=job.make_active and not job.needs_intake_binding)
