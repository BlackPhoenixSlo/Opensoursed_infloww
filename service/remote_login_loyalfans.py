from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import loyalfans_backend
import remote_login as rl

log = logging.getLogger("of-relay.remote-login")

SITE = "LoyalFans"
HOME = "https://www.loyalfans.com/login"

_ORIGIN = "https://www.loyalfans.com"
_USER_FIELD = "input[name=username]:visible"
_PASSWORD_FIELD = "input[name=password]:visible"
_SUBMIT = "button.btn-submit:visible"
_AGE_BUTTON = re.compile(r"^\s*i agree\s*$", re.I)
_TOKEN_COOKIE = "NEXOSESSION"
_SIGNED_IN = "signed-in"
CHALLENGE_FIRST = True
# An open live socket shows the Creator online to fans.
BLOCKED_URLS = re.compile(
    r"^(?:wss?://(?:[^/]*\.)?loyalfans\.com[:/]|https?://(?:[^/]*\.)?loyalfans\.com(?::\d+)?/socket\.io)", re.I)
CLICK_SETTLE_POLLS = 5
# No login has shown a code box yet, so these are the usual names, not the site's.
_OTP_SELECTORS = (
    'input[autocomplete="one-time-code"]', 'input[name="code"]', 'input[name="otp"]', 'input[name="pin"]',
    'input[name*="2fa" i]', 'input[name*="mfa" i]', 'input[name*="verification" i]', 'input[name*="confirmation" i]',
)
OTP_FIELD = ", ".join(f"{s}:visible" for s in _OTP_SELECTORS)
OTP_SUBMIT_BUTTON = 'button[type="submit"]:visible, button.btn-submit:visible'
_BAD = r"(invalid|incorrect|wrong|expired|not (?:valid|correct|match|found|recogni[sz]ed)|do(?:es)?n['’]t match)"
_LOGIN_WORDS = r"(password|e-?mail|user ?name|credentials|login|account)"
_CODE_WORDS = r"(code|otp|pin)"
_REFUSED = re.compile(rf"{_BAD}[^.\n]{{0,40}}{_LOGIN_WORDS}|{_LOGIN_WORDS}[^.\n]{{0,40}}{_BAD}", re.I)
_CODE_REFUSED = re.compile(rf"{_BAD}[^.\n]{{0,40}}\b{_CODE_WORDS}\b|\b{_CODE_WORDS}\b[^.\n]{{0,40}}{_BAD}", re.I)
_SOCIAL_HOSTS = ("accounts.google.com", "appleid.apple.com", "facebook.com", "twitter.com", "x.com")
SOCIAL_UNSUPPORTED = "social sign-in is not supported here; set a LoyalFans password first and sign in with it"
REFUSED = "the email or password was not accepted"


def init_scripts() -> tuple[str, ...]:
    return ()


def _agree(page):
    return page.get_by_role("button", name=_AGE_BUTTON).filter(visible=True)


def _dismiss_age_box(page) -> None:
    rl.await_person(page)
    if not rl.visible(page, _agree):
        return
    try:
        _agree(page).first.click(timeout=rl.FIELD_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        log.info("closing LoyalFans' age box failed: %s", type(e).__name__)


def fill_login_form(page, email: str, password: str, *, wait_s: float = rl.FORM_WAIT_S) -> None:
    user = page.locator(_USER_FIELD).first
    rl.await_person(page)
    rl.await_form(page, page.locator(_USER_FIELD).or_(_agree(page)).first, SITE, wait_s)
    _dismiss_age_box(page)
    rl.await_form(page, user, SITE, wait_s)
    rl.fill_verified(user, email.strip(), "email", SITE)
    rl.fill_verified(page.locator(_PASSWORD_FIELD).first, password, "password", SITE)


def _click_did_nothing(page) -> bool:
    for _ in range(CLICK_SETTLE_POLLS):
        rl.wait(page, rl.POLL_S)
        if (not rl.visible(page, _PASSWORD_FIELD) or rl.visible(page, OTP_FIELD) or login_error(page)
                or rl.detect_challenge(page) or logged_in(page, page.context)):
            return False
    rl.require_trusted_origin(page, sys.modules[__name__])
    return True


def submit_login_form(page) -> None:
    for _ in range(2):
        _dismiss_age_box(page)
        rl.await_person(page)
        try:
            page.locator(_SUBMIT).first.click(timeout=rl.FIELD_TIMEOUT_MS)
            return
        except Exception as e:  # noqa: BLE001
            log.info("clicking LoyalFans' login button failed: %s", type(e).__name__)
        if not _click_did_nothing(page):
            return
    rl.await_person(page)
    try:
        page.locator(_PASSWORD_FIELD).first.press("Enter", timeout=rl.FIELD_TIMEOUT_MS)
    except Exception:
        raise rl.LoginFormError("Couldn't submit LoyalFans' sign-in form; try again") from None


def _says(page, pattern: re.Pattern[str]) -> bool:
    try:
        text = page.evaluate("() => (document.body && document.body.innerText) || ''")
    except Exception:  # noqa: BLE001
        return False
    return any(pattern.search(line) for line in (text or "").splitlines())


def login_error(page) -> str | None:
    host = (urlparse(page.url).hostname or "").lower()
    if any(host == h or host.endswith(f".{h}") for h in _SOCIAL_HOSTS):
        return SOCIAL_UNSUPPORTED
    if not rl.visible(page, _PASSWORD_FIELD):
        return None
    return REFUSED if _says(page, _REFUSED) else None


def code_refused(page) -> bool:
    return _says(page, _CODE_REFUSED)


def _token(context) -> str:
    try:
        cookies = context.cookies([f"{_ORIGIN}/"])
    except Exception:  # noqa: BLE001
        return ""
    return next((str(c["value"]) for c in cookies if c.get("name") == _TOKEN_COOKIE and c.get("value")), "")


def logged_in(page, context) -> str | None:
    url = urlparse(page.url)
    if url.scheme != "https" or url.netloc.lower() != urlparse(_ORIGIN).netloc:
        return None
    return _SIGNED_IN if _token(context) else None


def capture(job: rl.RemoteLoginJob, page, context) -> tuple[None, dict[str, str]]:
    rl.require_trusted_origin(page, job.login)
    token = _token(context)
    job.hide(token)
    user_agent = _user_agent(page)
    if not token or not user_agent:
        raise rl.LoginFailure("logged in, but the browser gave no session; try again")
    return None, {"token": token, "user_agent": user_agent}


def _user_agent(page) -> str:
    for _ in range(3):
        try:
            return page.evaluate("() => navigator.userAgent || ''")
        except Exception as e:  # noqa: BLE001 — the page navigates right after a login
            log.info("reading the browser's user agent failed: %s", type(e).__name__)
            rl.wait(page, rl.POLL_S)
    return ""


def whoami(job: rl.RemoteLoginJob, captured: dict[str, str]) -> str:
    captured["uid"] = loyalfans_backend.creator_of(captured, rl.first_route(job))
    return captured["uid"]


def claim(captured: dict[str, str]) -> tuple[dict, dict]:
    me, session = loyalfans_backend.prove(captured, account_id=captured["uid"])
    if me["id"] != captured["uid"]:
        raise loyalfans_backend.SessionRefused("LoyalFans answered for another account; nothing saved")
    return me, session


def save(job: rl.RemoteLoginJob, claimed: tuple[dict, dict]) -> Path:
    me, session = claimed
    return loyalfans_backend.save(session, me, nickname=job.nickname,
                                  make_active=job.make_active and not job.needs_intake_binding)
