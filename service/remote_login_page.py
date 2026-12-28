from __future__ import annotations

import logging
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

log = logging.getLogger("of-relay.remote-login")

NAV_TIMEOUT_MS = 45_000


def open_site(page, url: str) -> str | None:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        return (str(e).splitlines() or [type(e).__name__])[0]
    return None


def trusted_origin(page, login) -> bool:
    url = getattr(page, "url", None)
    if not isinstance(url, str):
        return True
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    home_host = (urlparse(login.HOME).hostname or "").lower()
    if parsed.scheme != "https" or parsed.port not in (None, 443) or not host or not home_host:
        return False
    return host == home_host or host == f"www.{home_host}"


def goto(page, url: str, wait_until: str = "domcontentloaded", *, timeout_ms: float = NAV_TIMEOUT_MS) -> None:
    try:
        page.goto(url, wait_until=wait_until, timeout=timeout_ms)
    except Exception as e:  # noqa: BLE001 — a slow load; inspect the page anyway
        log.info("navigation to %s did not settle: %s", url, type(e).__name__)


_RECAPTCHA_HOSTS = {f"{sub}{host}" for sub in ("", "www.") for host in ("google.com", "recaptcha.net")}
_RECAPTCHA_ANCHORS = {f"/recaptcha/{kind}/anchor" for kind in ("api2", "enterprise")}


def detect_challenge(page) -> bool:
    try:
        if page.evaluate(
            """() => {
                const t = (document.body && document.body.innerText || '').toLowerCase();
                if (t.includes('just a moment') || t.includes('verify you are human')
                    || t.includes('checking your browser')) return true;
                const shown = (el) => {
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden';
                };
                return [...document.querySelectorAll(
                    '#challenge-running, #challenge-stage, #challenge-form, .cf-turnstile')].some(shown);
            }"""
        ):
            return True
    except Exception:  # noqa: BLE001
        pass
    needles = ("turnstile", "recaptcha", "hcaptcha", "geetest", "challenges.cloudflare")
    try:
        return any(any(n in (f.url or "").lower() for n in needles) and not _is_recaptcha_badge(f.url)
                   and _frame_on_screen(f) for f in page.frames)
    except Exception:  # noqa: BLE001
        return False


# size=invisible is reCAPTCHA's corner badge; its real challenge opens in a separate bframe.
def _is_recaptcha_badge(url: str) -> bool:
    u = urlparse(url)
    return (u.hostname in _RECAPTCHA_HOSTS and u.path in _RECAPTCHA_ANCHORS
            and parse_qs(u.query).get("size") == ["invisible"])


def _frame_on_screen(frame) -> bool:
    try:
        while frame.parent_frame is not None:
            el = frame.frame_element()
            try:
                if not el.is_visible():
                    return False
            finally:
                try:
                    el.dispose()
                except Exception:  # noqa: BLE001
                    pass
            frame = frame.parent_frame
    except Exception:  # noqa: BLE001
        return False
    return True


def visible(page, target: str | Callable[[Any], Any]) -> bool:
    try:
        found = page.locator(target) if isinstance(target, str) else target(page)
        return bool(found.first.is_visible())
    except Exception:  # noqa: BLE001
        return False


def page_state(page, login) -> str:
    if visible(page, login.OTP_FIELD):
        return f"{login.SITE} is still asking for the 2FA code"
    if detect_challenge(page):
        return "a human-verification check is still showing"
    try:
        info = page.evaluate(
            """() => ({path: location.pathname,
                       fields: [...document.querySelectorAll('input')].filter(el => {
                           const r = el.getBoundingClientRect();
                           return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility !== 'hidden';
                       }).slice(0, 6).map(el => [el.name, el.type, el.autocomplete].filter(Boolean).join('/'))})"""
        ) or {}
    except Exception:  # noqa: BLE001
        info = {}
    fields = ", ".join(f for f in info.get("fields") or [] if f) or "none"
    return f"the page at {info.get('path') or '?'} (visible fields: {fields})"
