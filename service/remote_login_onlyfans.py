from __future__ import annotations

import logging
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import remote_login as rl

log = logging.getLogger("of-relay.remote-login")

SITE = "OnlyFans"
HOME = "https://onlyfans.com/"
OF_CHATS = "https://onlyfans.com/my/chats/"
INTERCEPTOR_PATH = Path(__file__).resolve().parent.parent / "loginExtensionMulti" / "interceptor.js"

_EMAIL_FIELD = 'input[name="email"], input[type="email"], input[autocomplete="username"]'
_PASSWORD_FIELD = 'input[name="password"], input[type="password"]'
_SUBMIT_BUTTON = 'button[type="submit"]'
_COOKIE_ONLY_NECESSARY = 'button:has-text("Only necessary cookies")'
_OTP_SELECTORS = (
    'input[name="code"]', 'input[autocomplete="one-time-code"]',
    'input[name="otp"]',
)
OTP_FIELD = ", ".join(f"{s}:visible" for s in _OTP_SELECTORS)
OTP_SUBMIT_BUTTON = f"{_SUBMIT_BUTTON}:visible"
CHALLENGE_FIRST = False
BLOCKED_URLS = None
_SIGNED = ("user-id", "x-bc", "x-of-rev", "sign", "time")
_REFUSED = re.compile(
    r"\b(invalid|incorrect|wrong)\b[^.\n]{0,40}\b(password|e-?mail|credentials|login)\b"
    r"|\b(password|e-?mail|credentials|login|account)\b[^.\n]{0,40}\b(invalid|incorrect|wrong|not valid|not found)\b",
    re.I,
)

_CAPTURE_LISTENER_JS = r"""
(function () {
  window.addEventListener("message", function (e) {
    try {
      if (e.source !== window || !e.data || e.data.__chatterly_capture !== true) return;
      var p = e.data.payload || {}, prev = window.__relayCapture || {};
      var pr = prev.rules || {}, nr = p.rules || {};
      window.__relayCapture = {
        url: p.url, headers: p.headers || {},
        rules: {
          static_param: nr.static_param || pr.static_param || null,
          start: nr.start || pr.start || null,
          end: nr.end || pr.end || null,
        },
      };
    } catch (_) {}
  });
})();
"""


def init_scripts() -> tuple[str, ...]:
    return (_CAPTURE_LISTENER_JS, INTERCEPTOR_PATH.read_text(encoding="utf-8"))


def fill_login_form(page, email: str, password: str, *, wait_s: float = rl.FORM_WAIT_S) -> None:
    drv = sys.modules[__name__]
    rl.require_trusted_origin(page, drv)
    em = page.locator(_EMAIL_FIELD).first
    pw = page.locator(_PASSWORD_FIELD).first
    rl.await_form(page, em, SITE, wait_s)
    rl.require_trusted_origin(page, drv)
    _dismiss_cookie_banner(page)
    rl.fill_verified(em, email, "email", SITE)
    rl.require_trusted_origin(page, drv)
    rl.fill_verified(pw, password, "password", SITE)


def _dismiss_cookie_banner(page) -> None:
    try:
        btn = page.locator(_COOKIE_ONLY_NECESSARY).first
        if btn.is_visible():
            btn.click(timeout=rl.FIELD_TIMEOUT_MS)
    except Exception:  # noqa: BLE001
        pass


_ERROR_SELECTOR = (
    '[role="alert"], [aria-live="assertive"], [aria-live="polite"], '
    '.v-messages__message, [class*="error" i], [class*="alert" i], '
    '[class*="invalid" i], [class*="toast" i]'
)
_ERROR_SKIP = "a, button, input, select, textarea, label, script, style"
_VISIBLE_TEXT_FN = """const visibleText = (el) => {
    const w = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const parts = [];
    let node;
    while ((node = w.nextNode())) {
      const p = node.parentElement;
      if (!p || p.closest(skip)) continue;
      const cs = getComputedStyle(p);
      if (cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0 || p.getClientRects().length === 0) continue;
      const s = (node.nodeValue || '').trim();
      if (s) parts.push(s);
    }
    return parts.join(' ').trim();
  };"""
_MARK_STALE_ERROR_JS = f"""() => {{
  const sel = {_ERROR_SELECTOR!r};
  const skip = {_ERROR_SKIP!r};
  {_VISIBLE_TEXT_FN}
  window.__relayPreSubmitAt = Date.now();
  for (const el of document.querySelectorAll(sel)) {{
    if (el.closest(skip)) continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width <= 0 || r.height <= 0 || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) continue;
    const t = visibleText(el);
    if (t && el.dataset) el.dataset.relayPreSubmit = t;
  }}
}}"""
_LOGIN_ERROR_JS = f"""() => {{
  const sel = {_ERROR_SELECTOR!r};
  const skip = {_ERROR_SKIP!r};
  {_VISIBLE_TEXT_FN}
  const busy = !!document.querySelector('button[type="submit"]:disabled, button[type="submit"][aria-busy="true"]');
  const fresh = busy || (Date.now() - (window.__relayPreSubmitAt || 0)) < 10000;
  const out = [];
  for (const el of document.querySelectorAll(sel)) {{
    if (el.closest(skip)) continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    if (r.width <= 0 || r.height <= 0 || cs.visibility === 'hidden' || parseFloat(cs.opacity) === 0) continue;
    const t = visibleText(el);
    if (!t) continue;
    if (fresh && el.dataset && el.dataset.relayPreSubmit === t) continue;
    out.push(t);
  }}
  return out.join('\\n');
}}"""


def submit_login_form(page) -> None:
    try:
        page.evaluate(_MARK_STALE_ERROR_JS)
    except Exception:  # noqa: BLE001
        pass
    try:
        page.locator(_SUBMIT_BUTTON).first.click(timeout=rl.FIELD_TIMEOUT_MS)
        return
    except Exception as e:  # noqa: BLE001
        log.info("clicking OnlyFans' LOG IN failed: %s", type(e).__name__)
    try:
        page.locator(_PASSWORD_FIELD).first.press("Enter", timeout=rl.FIELD_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        log.info("pressing Enter in OnlyFans' password field failed: %s", type(e).__name__)


def login_error(page) -> str | None:
    if not rl.visible(page, _PASSWORD_FIELD) or rl.detect_challenge(page):
        return None
    try:
        text = page.evaluate(_LOGIN_ERROR_JS)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(text, str):
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.endswith("?") and _REFUSED.search(line):
            return line[:120]
    return None


def code_refused(_page) -> None:
    return None


def logged_in(page, context) -> str | None:
    return auth_id(context)


def auth_id(context) -> str | None:
    try:
        for c in context.cookies(["https://onlyfans.com"]):
            if c.get("name") == "auth_id" and c.get("value"):
                return c["value"]
    except Exception:  # noqa: BLE001
        pass
    return None


def _read_capture(page) -> dict[str, Any] | None:
    try:
        return page.evaluate("() => window.__relayCapture || null")
    except Exception:  # noqa: BLE001
        return None


def wait_for_capture(job: rl.RemoteLoginJob, page, verified_uids: set[str] | None = None) -> dict[str, Any]:
    deadline = time.time() + rl.CAPTURE_WAIT_S
    cap = None
    while time.time() < deadline:
        rl.check(job)
        if rl._detect_otp(page, job.login):
            raise rl.OtpPending()
        cap = _read_capture(page)
        hdrs = (cap or {}).get("headers") or {}
        if (all(hdrs.get(k) for k in _SIGNED) and ((cap or {}).get("rules") or {}).get("static_param")
                and (verified_uids is None or str(hdrs["user-id"]) in verified_uids)):
            return cap
        rl.wait(page, rl.POLL_S)
    hdrs = (cap or {}).get("headers") or {}
    if not all(hdrs.get(k) for k in _SIGNED):
        raise RuntimeError(f"signed in, but no chats request came within {rl.CAPTURE_WAIT_S}s: "
                           f"{rl.page_state(page, job.login)}")
    if verified_uids is not None and str(hdrs["user-id"]) not in verified_uids:
        raise RuntimeError(f"signed in, but {SITE} did not confirm the session within {rl.CAPTURE_WAIT_S}s: "
                           f"{rl.page_state(page, job.login)}")
    return cap


def request_from_capture(cap: dict[str, Any], cookies: list[dict], user_agent: str) -> dict[str, Any]:
    h = cap.get("headers") or {}
    rules = cap.get("rules") or {}
    headers = {k: str(h[k]) for k in _SIGNED if h.get(k)}
    headers["user-agent"] = str(h.get("user-agent") or user_agent)
    for key, hdr in (("static_param", "x-relay-static-param"), ("start", "x-relay-sign-start"),
                     ("end", "x-relay-sign-end")):
        if rules.get(key):
            headers[hdr] = str(rules[key])
    return {"url": cap.get("url") or "https://onlyfans.com/api2/v2/users/me",
            "method": "GET", "headers": headers, "cookies": cookies, "data": None}


def capture(job: rl.RemoteLoginJob, page, context) -> tuple[str, dict[str, Any]]:
    verified_uids: set[str] = set()

    def _on_response(resp) -> None:
        try:
            if getattr(resp, "status", None) != 200:
                return
            parts = urlsplit(str(getattr(resp, "url", "")))
            if parts.hostname not in ("onlyfans.com", "www.onlyfans.com") or parts.path != "/api2/v2/users/me":
                return
            data = resp.json()
            if isinstance(data, dict) and data.get("id") and data.get("isAuth") is not False:
                verified_uids.add(str(data["id"]))
        except Exception:  # noqa: BLE001
            return

    page.on("response", _on_response)
    try:
        rl.goto(page, OF_CHATS)
        cap = wait_for_capture(job, page, verified_uids)
    finally:
        page.remove_listener("response", _on_response)
    cookies = context.cookies(["https://onlyfans.com"])
    try:
        ua = page.evaluate("() => navigator.userAgent")
    except Exception:  # noqa: BLE001
        ua = ""
    parsed = request_from_capture(cap, cookies, ua)
    captured_uid = parsed["headers"]["user-id"]
    if str(captured_uid) not in verified_uids:
        raise rl.LoginFormError(f"{SITE} did not confirm the session for account {captured_uid}")
    cookie_uid = next((c["value"] for c in cookies if c.get("name") == "auth_id" and c.get("value")), None)
    if cookie_uid is None or str(cookie_uid) != str(captured_uid):
        raise rl.LoginFormError(
            f"{SITE} signed in as account {cookie_uid or 'unknown'}, but captured account {captured_uid}")
    return captured_uid, parsed


def claim(parsed: dict[str, Any]) -> dict[str, Any]:
    import accounts as account_registry
    import platforms

    account_registry.ensure_platform(parsed["headers"]["user-id"], platforms.ONLYFANS.key)
    return parsed


def save(job: rl.RemoteLoginJob, parsed: dict[str, Any]) -> Path:
    import session_bootstrap

    try:
        return session_bootstrap.from_request(parsed, nickname=job.nickname, make_active=job.make_active)
    except session_bootstrap.CurlParseError as e:
        raise RuntimeError(f"logged in, but the session could not be built: {e}") from None
