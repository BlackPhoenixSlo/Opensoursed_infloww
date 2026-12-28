#!/usr/bin/env python3
from __future__ import annotations

import contextvars
import importlib
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol
from urllib.parse import urlparse

from fastapi import HTTPException

import accounts
from brand import BRAND_NAME
import platforms
import proxies as proxy_registry
import remote_login_decide as decide
from relay_host import live_server
from remote_login_decide import OTP_VERIFY_S, STATE_OTP, STATE_TYPING
from remote_login_page import detect_challenge, goto, open_site, page_state, trusted_origin, visible  # noqa: F401

from secret_mask import mask_text

log = logging.getLogger("of-relay.remote-login")

BACKEND_LOCAL = "local"
BACKEND_BROWSERBASE = "browserbase"
BACKENDS = (BACKEND_LOCAL, BACKEND_BROWSERBASE)

PROXY_INFLOWWW = "infloww"
PROXY_NONE = "none"
PROXY_CUSTOM = "custom"
PROXY_CHOICES = (PROXY_INFLOWWW, PROXY_NONE, PROXY_CUSTOM)

BROWSERBASE_API = "https://api.browserbase.com/v1"
BB_HTTP_TIMEOUT_S = 30
BB_VIEWPORT = {"width": 1280, "height": 800}

# Browserbase sessions last 300 s: stop short so the job ends with our own error, not a dropped CDP socket.
JOB_WINDOW_S = 285
CAPTURE_WAIT_S = 25
CAPTURE_RESERVE_S = 60
POLL_S = 1.0
JOB_TTL_S = 600
TIMED_OUT = "login did not complete in time (the Browserbase session window)"

STATE_STARTING = "starting"
STATE_CAPTURING = "capturing"
STATE_DONE = "done"
STATE_ERROR = "error"
STATE_CANCELLED = "cancelled"
_TERMINAL = {STATE_DONE, STATE_ERROR, STATE_CANCELLED}

# Sites render the login form via JS after domcontentloaded (often late in a Browserbase session): wait for the fields, never look up once.
FORM_WAIT_S = 30
FIELD_TIMEOUT_MS = 5_000
FILL_ATTEMPTS = 3
OTP_CODE_RE = re.compile(r"\d{6,8}")
OTP_STEP_TIMEOUT_MS = 2_000
OTP_CHECKING = "checking the 2FA code"
RETRY_NAV_MS = 20_000
RETRY_PEEK_S = 2
RETRY_FORM_WAIT_S = 10
RETRY_STATES = (STATE_TYPING, decide.STATE_CHALLENGE)


class LoginDriver(Protocol):
    SITE: str
    HOME: str
    OTP_FIELD: str
    OTP_SUBMIT_BUTTON: str
    CHALLENGE_FIRST: bool
    BLOCKED_URLS: re.Pattern[str] | None

    def init_scripts(self) -> tuple[str, ...]: ...
    def fill_login_form(self, page, email: str, password: str, *, wait_s: float = FORM_WAIT_S) -> None: ...
    def submit_login_form(self, page) -> None: ...
    def login_error(self, page) -> str | None: ...
    def code_refused(self, page) -> bool | None: ...
    def logged_in(self, page, context) -> str | None: ...
    def capture(self, job: RemoteLoginJob, page, context) -> tuple[str | None, Any]: ...
    def claim(self, captured: Any) -> Any: ...
    def save(self, job: RemoteLoginJob, claimed: Any) -> Path: ...


class BackendUnavailable(RuntimeError):
    pass


class RemoteLoginConflict(RuntimeError):
    pass


class RemoteLoginExpired(LookupError):
    pass


class _Cancelled(Exception):
    pass


class _Retry(Exception):
    pass


def scrub(text: Any, *secrets: str | None) -> str:
    s = "" if text is None else str(text)
    for secret in sorted({x for x in secrets if x}, key=len, reverse=True):
        s = s.replace(secret, "***")
    return mask_text(s)


@dataclass
class RemoteLoginJob:
    id: str
    email: str
    principal: str | None
    created_at: float
    expires_at: float
    platform: str
    proxy: str = PROXY_INFLOWWW
    proxy_label: str = ""
    proxy_defaulted: bool = False
    backend: str = BACKEND_BROWSERBASE
    nickname: str | None = None
    make_active: bool = True
    expected_account_id: str | None = None
    proven_id: str | None = None
    moved_account_id: str | None = None
    moved_ready: bool = True
    state: str = STATE_STARTING
    message: str = ""
    error: str | None = None
    account_id: str | None = None
    session_file: str | None = None
    live_view_url: str | None = None
    finished_at: float | None = None
    _cancel: threading.Event = field(default_factory=threading.Event)
    _retry: threading.Event = field(default_factory=threading.Event)
    _retry_mode: str | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    # Request threads only write the code (submit_otp); only the worker touches the page.
    _otp_code: str | None = field(default=None, repr=False)
    _otp_busy: bool = field(default=False, repr=False)
    _otp_seen: set[str] = field(default_factory=set, repr=False)
    _hidden: set[str] = field(default_factory=set, repr=False)
    _route_label: str = field(default="", repr=False)
    login: LoginDriver = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        self.login = driver(self.platform)

    @property
    def needs_intake_binding(self) -> bool:
        return self.expected_account_id is None and platforms.get(self.platform).needs_bound_proxy_after_login

    def set_state(self, state: str, message: str = "") -> None:
        with self._lock:
            if self.state in _TERMINAL:
                return
            self.state = state
            if message:
                self.message = message
            if state != STATE_OTP:
                self._otp_code, self._otp_busy = None, False
            if state in _TERMINAL:
                self.finished_at = time.time()

    def fail(self, message: str) -> None:
        with self._lock:
            self.state = STATE_ERROR
            self.error = message
            self.message = message
            self.finished_at = time.time()
            self._otp_code, self._otp_busy = None, False

    def is_terminal(self) -> bool:
        return self.state in _TERMINAL

    def submit_otp(self, code: str) -> None:
        code = re.sub(r"[\s-]", "", code or "")
        if not OTP_CODE_RE.fullmatch(code):
            raise ValueError("the 2FA code is 6 to 8 digits")
        with self._lock:
            if time.time() > self.expires_at - CAPTURE_RESERVE_S:
                raise RemoteLoginExpired("no such login job (expired?)")
            if self.state != STATE_OTP:
                raise RemoteLoginConflict(f"the login is not waiting for a 2FA code (state: {self.state})")
            if self._otp_busy:
                raise RemoteLoginConflict("a code is already being checked")
            self._otp_code, self._otp_busy = code, True
            self._otp_seen.add(code)
            self.message = OTP_CHECKING

    def ask_retry(self, mode: str | None = None) -> None:
        if mode is not None and mode not in ("fill", "check"):
            raise ValueError("retry mode must be 'fill' or 'check'")
        with self._lock:
            if self.state not in RETRY_STATES:
                raise RemoteLoginConflict(f"nothing to fill or check right now (state: {self.state})")
            self._retry_mode = "check" if self.state == decide.STATE_CHALLENGE else (mode or "fill")
            self._retry.set()

    def take_retry(self) -> bool:
        with self._lock:
            asked = self._retry.is_set()
            self._retry.clear()
            self._retry_mode = None
            return asked

    def take_retry_mode(self) -> str | None:
        with self._lock:
            if not self._retry.is_set():
                return None
            mode = self._retry_mode or ("fill" if self.state == STATE_TYPING else "check")
            self._retry.clear()
            self._retry_mode = None
            return mode

    def otp_retry(self, message: str) -> None:
        with self._lock:
            if self.state in _TERMINAL:
                return
            self.state, self.message = STATE_OTP, message
            self._otp_code, self._otp_busy = None, False

    def hide(self, *secrets: str | None) -> None:
        with self._lock:
            self._hidden.update(x for x in secrets if x)

    def secrets(self) -> tuple[str, ...]:
        with self._lock:
            return (*self._otp_seen, *self._hidden)

    def forget_secrets(self) -> None:
        with self._lock:
            self._otp_code, self._otp_busy = None, False
            self._otp_seen.clear()
            self._hidden.clear()

    def take_otp(self) -> str | None:
        with self._lock:
            code, self._otp_code = self._otp_code, None
            return code

    def public(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id,
                "backend": self.backend,
                "state": self.state,
                "message": self.message,
                "error": self.error,
                "account_id": self.account_id,
                "moved_account_id": self.moved_account_id,
                "moved_ready": self.moved_ready,
                "session_file": self.session_file,
                "proxy": self.proxy,
                "proxy_label": self.proxy_label,
                "live_view_url": None if self.state in _TERMINAL else self.live_view_url,
                "expires_at": self.expires_at,
            }


_CURRENT: contextvars.ContextVar[RemoteLoginJob | None] = contextvars.ContextVar("remote_login_job", default=None)

_jobs: dict[str, RemoteLoginJob] = {}
_jobs_lock = threading.Lock()
_held: set[str] = set()


def _gc_locked() -> None:
    now = time.time()
    for jid in [jid for jid, j in _jobs.items()
                if j.is_terminal() and now - (j.finished_at or now) > JOB_TTL_S]:
        _jobs.pop(jid, None)


def get_job(job_id: str) -> RemoteLoginJob | None:
    with _jobs_lock:
        _gc_locked()
        return _jobs.get(job_id)


def running() -> int:
    with _jobs_lock:
        return sum(not j.is_terminal() for j in _jobs.values())


def driver(platform: str) -> LoginDriver:
    if platform not in platforms.KEYS:
        raise ValueError(f"unknown platform {platform!r} (expected one of {platforms.KEYS})")
    if not (login := platforms.get(platform).login):
        raise ValueError(f"{platform} links by consent")
    return importlib.import_module(login)


def _register(job: RemoteLoginJob) -> None:
    key = (job.platform, job.email.strip().lower())
    with _jobs_lock:
        _gc_locked()
        for j in _jobs.values():
            if not j.is_terminal() and (j.platform, j.email.strip().lower()) == key:
                raise RemoteLoginConflict(
                    f"a login is already running for this {job.login.SITE} email — cancel it first")
        _jobs[job.id] = job


def _linking_locked(account_id: str, job: RemoteLoginJob | None = None) -> bool:
    return account_id in _held or any(
        j is not job and not j.is_terminal() and j.proven_id == account_id for j in _jobs.values())


def reserve_proven(account_id: str, job: RemoteLoginJob) -> None:
    account_id = str(account_id)
    with _jobs_lock:
        if _linking_locked(account_id, job):
            raise RemoteLoginConflict(
                f"another {job.login.SITE} login is already linking this account — cancel it first")
        job.proven_id = account_id


@contextmanager
def hold_proven(account_id: str):
    account_id = str(account_id)
    with _jobs_lock:
        if _linking_locked(account_id):
            raise RemoteLoginConflict("another login is already linking this account — cancel it first")
        _held.add(account_id)
    try:
        yield
    finally:
        with _jobs_lock:
            _held.discard(account_id)


def start_login(*, email: str, password: str, principal: str | None,
                proxy: str = PROXY_INFLOWWW, proxy_label: str = "",
                proxy_defaulted: bool = False,
                nickname: str | None = None, make_active: bool = True,
                backend: str = BACKEND_LOCAL, platform: str,
                expected_account_id: str | None = None) -> RemoteLoginJob:
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r} (expected one of {BACKENDS})")
    if backend == BACKEND_LOCAL:
        raise BackendUnavailable(
            "the local browser backend is not available in this build (the "
            "relay ships no Chromium) — use backend=\"browserbase\"")
    if not email or not password:
        raise ValueError("email and password are required")
    if proxy not in PROXY_CHOICES:
        raise ValueError(f"unknown proxy choice {proxy!r} (expected one of {PROXY_CHOICES})")
    if proxy == PROXY_CUSTOM and not proxy_label:
        raise ValueError("a custom proxy needs its label")
    now = time.time()
    job = RemoteLoginJob(
        id=uuid.uuid4().hex, email=email, principal=principal,
        proxy=proxy, proxy_label=proxy_label if proxy == PROXY_CUSTOM else "",
        proxy_defaulted=proxy_defaulted,
        created_at=now, expires_at=now + JOB_WINDOW_S, backend=backend,
        nickname=nickname, make_active=make_active, platform=platform, message="starting browser",
        expected_account_id=expected_account_id,
    )
    _register(job)
    try:
        if os.environ.get("OI_CELL_MAP"):
            from cell_hold import refuse_writes
            refuse_writes()
        bb_env()
    except BaseException:
        with _jobs_lock:
            _jobs.pop(job.id, None)
        raise
    ctx = contextvars.copy_context()
    threading.Thread(
        target=ctx.run, args=(_run_login, job, password),
        name=f"remote-login-{job.id[:8]}", daemon=True,
    ).start()
    return job


def cancel(job: RemoteLoginJob) -> None:
    job._cancel.set()


def _run_login(job: RemoteLoginJob, password: str) -> None:
    def _body(page, context) -> Callable[[], None] | None:
        job.set_state(STATE_TYPING, "entering credentials")
        try:
            _type_credentials(page, job.email, password, job.login)
        except _Retry:
            _retry(job, page, context, password)
        except LoginFormError:
            if job._retry.is_set():
                _retry(job, page, context, password)
            else:
                raise
        for attempt in range(3):
            signed_uid = _drive_until_logged_in(job, page, context, retry=lambda: _retry(job, page, context, password))
            try:
                return _capture_and_persist(job, page, context, signed_uid=signed_uid)
            except OtpPending:
                if attempt == 2:
                    raise LoginFormError(f"{job.login.SITE} is still asking for the 2FA code") from None

    _serve(job, secrets=(password,), body=_body)


class OtpPending(Exception):
    pass


class LoginFailure(RuntimeError):
    def __init__(self, message: str, *, kind: decide.LoginKind = "other"):
        super().__init__(message)
        self.kind = kind


def _serve(job: RemoteLoginJob, *, secrets: tuple[str | None, ...],
           body: Callable[[Any, Any], Callable[[], None] | None]) -> None:
    log.info("remote login %s started platform=%s", job.id, job.platform)
    cur_token = _CURRENT.set(job)
    try:
        with _browserbase_backend(job) as (context, page):
            finish = body(page, context)
        if finish is not None:
            with job._lock:
                job.live_view_url = None
            finish()
    except _Cancelled:
        job.set_state(STATE_CANCELLED, "cancelled")
    except Exception as e:  # noqa: BLE001
        msg = scrub(f"{type(e).__name__}: {e}", *secrets, *job.secrets())
        kind: decide.LoginKind = "timed_out" if isinstance(e, TimeoutError) else "other"
        if isinstance(e, LoginFailure):
            kind = e.kind
        log.warning("remote login %s failed platform=%s kind=%s: %s", job.id, job.platform, kind, msg)
        from creator_takeover import CreatorMoved
        job.moved_account_id = e.account_id if isinstance(e, CreatorMoved) else None
        job.moved_ready = e.ready if isinstance(e, CreatorMoved) else True
        job.fail(msg)
    finally:
        _CURRENT.reset(cur_token)
        if not job.is_terminal():
            job.fail("login ended without capturing a session")
        job.forget_secrets()


@contextmanager
def _browserbase_backend(job: RemoteLoginJob):
    from playwright.sync_api import sync_playwright

    session = _bb_create_session()
    with sync_playwright() as p, _bb_connected(job, p, session) as (context, page):
        _open_site(job, context, page)
        yield context, page


@contextmanager
def _bb_connected(job: RemoteLoginJob, p, session: dict[str, Any]):
    sid = session.get("id")
    try:
        lv = _bb_live_view_url(sid)
        with job._lock:
            job.live_view_url = lv
        try:
            browser = p.chromium.connect_over_cdp(session["connectUrl"])
        except Exception as e:  # noqa: BLE001
            raise LoginFailure(f"couldn't connect to Browserbase: {e}", kind="session") from None
        try:
            context = browser.contexts[0]
            page = context.pages[0] if context.pages else context.new_page()
            yield context, page
        finally:
            try:
                browser.close()
            except Exception:  # noqa: BLE001
                pass
    finally:
        _bb_release(sid)


def _open_site(job: RemoteLoginJob, context, page) -> None:
    login = job.login
    if login.BLOCKED_URLS is not None:
        context.route(login.BLOCKED_URLS, lambda route: route.abort())
        context.route_web_socket(login.BLOCKED_URLS, lambda _socket: None)
    for js in login.init_scripts():
        context.add_init_script(js)
    err = open_site(page, login.HOME)
    if err:
        raise LoginFailure(f"couldn't open {login.SITE} in the remote browser: {err}", kind="page_load")
    job.set_state(STATE_STARTING, "browser ready" if job.live_view_url else
                  "browser ready (live view unavailable — challenges cannot be solved)")


def bb_env() -> tuple[str, str]:
    api_key = os.environ.get("BROWSERBASE_API_KEY")
    project_id = os.environ.get("BROWSERBASE_PROJECT_ID")
    if not api_key:
        raise RuntimeError("BROWSERBASE_API_KEY is not set — cannot start a Browserbase login")
    if not project_id:
        raise RuntimeError("BROWSERBASE_PROJECT_ID is not set — cannot start a Browserbase login")
    return api_key, project_id


def _bb_session_payload(project_id: str) -> dict[str, Any]:
    # No proxy: the session runs on Browserbase's own network (ours is never sent, bound to the account after login); captcha solving OFF (defaults on); laptop viewport so the live view reads on a phone.
    return {
        "projectId": project_id,
        "browserSettings": {"solveCaptchas": False, "viewport": dict(BB_VIEWPORT)},
    }


def _bb_request(path: str, method: str = "GET", body: dict | None = None) -> dict[str, Any]:
    api_key, _ = bb_env()
    req = urllib.request.Request(
        f"{BROWSERBASE_API}{path}",
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"X-BB-API-Key": api_key, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=BB_HTTP_TIMEOUT_S) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        raise RuntimeError(f"Browserbase {method} {path} failed (HTTP {e.code}): {detail}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"Browserbase {method} {path} failed: {e.reason}") from None
    return json.loads(raw.decode() or "{}")


def _bb_create_session() -> dict[str, Any]:
    _, project_id = bb_env()
    try:
        session = _bb_request("/sessions", "POST", _bb_session_payload(project_id))
    except RuntimeError as e:
        raise LoginFailure(f"couldn't start a Browserbase session: {e}", kind="session") from None
    if not session.get("connectUrl") or not session.get("id"):
        raise LoginFailure("Browserbase session-create returned no id/connectUrl", kind="session")
    return session


def _bb_live_view_url(session_id: str) -> str | None:
    try:
        dbg = _bb_request(f"/sessions/{session_id}/debug")
    except Exception as e:  # noqa: BLE001
        log.warning("browserbase live view unavailable for %s: %s", session_id, e)
        return None
    url = dbg.get("debuggerFullscreenUrl") or dbg.get("debuggerUrl")
    pages = dbg.get("pages") or []
    if not url and pages:
        url = pages[0].get("debuggerFullscreenUrl") or pages[0].get("debuggerUrl")
    return url


def _bb_release(session_id: str | None) -> None:
    if not session_id:
        return
    try:
        _, project_id = bb_env()
        _bb_request(f"/sessions/{session_id}", "POST",
                    {"projectId": project_id, "status": "REQUEST_RELEASE"})
    except Exception as e:  # noqa: BLE001 — the session times out on its own
        log.info("browserbase release of %s failed: %s", session_id, e)


class LoginFormError(LoginFailure):
    pass


def require_trusted_origin(page, login: LoginDriver) -> None:
    if not trusted_origin(page, login):
        raise LoginFormError(f"refused to enter credentials outside {login.SITE}", kind="untrusted_origin")


def _type_credentials(page, email: str, password: str, login: LoginDriver) -> None:
    require_trusted_origin(page, login)
    login.fill_login_form(page, email, password)
    require_trusted_origin(page, login)
    login.submit_login_form(page)


def form_missing(page, site: str, wait_s: float) -> LoginFormError:
    challenge = detect_challenge(page)
    why = " (a human-verification challenge is on screen)" if challenge else ""
    return LoginFormError(f"the {site} login form did not appear within {wait_s:.0f}s{why}",
                          kind="challenge" if challenge else "no_form")


def await_form(page, field, site: str, wait_s: float) -> None:
    interrupt_point()
    if _CURRENT.get() is None or wait_s <= POLL_S:
        try:
            field.wait_for(state="visible", timeout=int(wait_s * 1000))
            return
        except Exception:  # noqa: BLE001
            raise form_missing(page, site, wait_s) from None
    remaining = float(wait_s)
    while True:
        interrupt_point()
        t0 = time.monotonic()
        if visible(page, lambda _p: field):
            return
        if remaining <= 0:
            break
        slice_s = min(POLL_S, remaining)
        try:
            field.wait_for(state="visible", timeout=max(1, int(slice_s * 1000)))
            return
        except Exception:  # noqa: BLE001
            elapsed = time.monotonic() - t0
            remaining -= max(elapsed, slice_s)
    raise form_missing(page, site, wait_s)


def _possessive(site: str) -> str:
    return f"{site}'" if site.endswith("s") else f"{site}'s"


def interrupt_point() -> None:
    job = _CURRENT.get()
    if job is None:
        return
    if job._cancel.is_set():
        raise _Cancelled()
    if job._retry.is_set():
        raise _Retry()


def await_person(page) -> None:
    job = _CURRENT.get()
    if job is None or not detect_challenge(page):
        return
    job.set_state(decide.STATE_CHALLENGE, decide.CHALLENGE_MSG)
    while detect_challenge(page):
        check(job, CAPTURE_RESERVE_S)
        if job.login.logged_in(page, page.context):
            raise _Retry()
        job.take_retry()
        wait(page, POLL_S)
    if job.login.logged_in(page, page.context) or _detect_otp(page, job.login):
        raise _Retry()
    require_trusted_origin(page, job.login)
    job.set_state(STATE_TYPING, decide.typing_msg(job.login.SITE))


def fill_verified(field, value: str, what: str, site: str) -> None:
    for attempt in range(FILL_ATTEMPTS):
        interrupt_point()
        job = _CURRENT.get()
        page = getattr(field, "page", None)
        if job is not None and page is not None:
            require_trusted_origin(page, job.login)
            if _person_first(page, job.login):
                await_person(page)
        try:
            if attempt == 0 or (job is not None and job.login.CHALLENGE_FIRST):
                field.fill(value, timeout=FIELD_TIMEOUT_MS)
            else:
                field.click(timeout=FIELD_TIMEOUT_MS)
                field.fill("", timeout=FIELD_TIMEOUT_MS)
                field.press_sequentially(value, delay=30, timeout=FIELD_TIMEOUT_MS * 4)
            if field.input_value(timeout=FIELD_TIMEOUT_MS) == value:
                return
        except Exception as e:  # noqa: BLE001 — Playwright's message echoes the value
            log.info("filling the %s %s field, attempt %d: %s",
                     site, what, attempt + 1, type(e).__name__)
    raise LoginFormError(f"couldn't fill the {site} {what} field — the login form did not take it")


def _detect_otp(page, login: LoginDriver) -> bool:
    return visible(page, login.OTP_FIELD)


def _person_first(page, login: LoginDriver) -> bool:
    return login.CHALLENGE_FIRST and detect_challenge(page)


def check(job: RemoteLoginJob, reserve_s: float = 0) -> None:
    if job._cancel.is_set():
        raise _Cancelled()
    if time.time() > job.expires_at - reserve_s:
        raise TimeoutError(TIMED_OUT)


def wait(page, seconds: float) -> None:
    try:
        page.wait_for_timeout(int(seconds * 1000))
    except Exception:  # noqa: BLE001
        time.sleep(seconds)


def _enter_otp(job: RemoteLoginJob, page, code: str) -> bool:
    login = job.login
    site = _possessive(login.SITE)
    field = page.locator(login.OTP_FIELD).first
    require_trusted_origin(page, login)
    try:
        field.fill(code, timeout=OTP_STEP_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001 — Playwright's message echoes the value
        log.info("filling %s 2FA field failed: %s", site, type(e).__name__)
        return False
    if not _detect_otp(page, login):
        return True
    try:
        if field.input_value(timeout=OTP_STEP_TIMEOUT_MS) != code:
            return False
    except Exception as e:  # noqa: BLE001
        log.info("reading %s 2FA field failed: %s", site, type(e).__name__)
        return not _detect_otp(page, login)
    check(job, CAPTURE_RESERVE_S)
    try:
        button = field.locator("xpath=ancestor::form").locator(login.OTP_SUBMIT_BUTTON).first
        has_button = bool(button.count())
    except Exception as e:  # noqa: BLE001
        log.info("finding %s 2FA submit button failed: %s", site, type(e).__name__)
        has_button = False
    require_trusted_origin(page, login)
    if _person_first(page, login):
        return False
    try:
        if has_button:
            button.click(timeout=OTP_STEP_TIMEOUT_MS)
            return True
    except Exception as e:  # noqa: BLE001
        log.info("clicking %s 2FA submit button failed: %s", site, type(e).__name__)
    if not _detect_otp(page, login):
        return True
    check(job, CAPTURE_RESERVE_S)
    require_trusted_origin(page, login)
    if _person_first(page, login):
        return False
    try:
        field.press("Enter", timeout=OTP_STEP_TIMEOUT_MS)
    except Exception as e:  # noqa: BLE001
        log.info("sending %s 2FA code failed: %s", site, type(e).__name__)
        return False
    return True


def _retry(job: RemoteLoginJob, page, context, password: str) -> None:
    login = job.login
    while (mode := job.take_retry_mode()) is not None:
        if mode == "check" or job.state != STATE_TYPING or login.logged_in(page, context) or _detect_otp(page, login):
            return
        check(job, CAPTURE_RESERVE_S)
        job.set_state(STATE_TYPING, f"filling the {login.SITE} login again")
        try:
            _refill(job, page, password)
        except _Retry:
            continue


def _refill(job: RemoteLoginJob, page, password: str) -> None:
    login = job.login
    for wait_s in (RETRY_PEEK_S, RETRY_FORM_WAIT_S):
        if wait_s == RETRY_PEEK_S and not trusted_origin(page, login):
            continue
        if wait_s == RETRY_FORM_WAIT_S:
            if _detect_otp(page, login):
                return
            goto(page, login.HOME, timeout_ms=RETRY_NAV_MS)
        try:
            require_trusted_origin(page, login)
            login.fill_login_form(page, job.email, password, wait_s=wait_s)
            require_trusted_origin(page, login)
        except LoginFormError as e:
            log.info("remote login %s retry: no form to fill (%s)", job.id, e.kind)
            continue
        login.submit_login_form(page)
        return


def _drive_until_logged_in(job: RemoteLoginJob, page, context,
                           retry: Callable[[], None] | None = None) -> str:
    site = job.login.SITE
    state = decide.Drive()
    while True:
        state, eff = decide.login_step(state, _poll(job, page, context), OTP_VERIFY_S, site=site)
        if isinstance(eff, decide.TypeCode):
            state, eff = decide.login_step(
                state, decide.Typed(_enter_otp(job, page, eff.code), time.time()), OTP_VERIFY_S, site=site)
        if isinstance(eff, decide.Cancel):
            raise _Cancelled()
        if isinstance(eff, decide.Expire):
            raise LoginFailure(TIMED_OUT, kind=eff.kind)
        if isinstance(eff, decide.Fail):
            raise LoginFailure(eff.message, kind=eff.kind)
        if isinstance(eff, decide.LoggedIn):
            return eff.uid
        if isinstance(eff, decide.Show):
            job.set_state(eff.state, eff.message)
        elif isinstance(eff, decide.AskAgain):
            job.otp_retry(eff.message)
        if retry is not None and job._retry.is_set():
            retry()
            continue
        wait(page, POLL_S)


def _poll(job: RemoteLoginJob, page, context) -> decide.Poll:
    login = job.login
    now = time.time()
    if job._cancel.is_set():
        return decide.Poll(now, cancel=True)
    if now > job.expires_at - CAPTURE_RESERVE_S:
        return decide.Poll(now, expired=True)
    uid = login.logged_in(page, context)
    if _detect_otp(page, login):
        if _person_first(page, login):
            return decide.Poll(now, challenge=True, shown=job.state)
        return decide.Poll(now, uid=uid, otp=True, code=job.take_otp(), shown=job.state,
                           code_refused=login.code_refused(page))
    if uid:
        return decide.Poll(now, uid=uid)
    if job._otp_code is not None:
        require_trusted_origin(page, login)
    if detect_challenge(page):
        return decide.Poll(now, challenge=True, shown=job.state)
    refused = login.login_error(page)
    if refused:
        return decide.Poll(now, refused=refused)
    return decide.Poll(now, challenge=False, shown=job.state)


def bind_proxy(job: RemoteLoginJob, account_id: str) -> None:
    import proxy_health

    if job.proxy_defaulted and job.proxy in (PROXY_INFLOWWW, PROXY_NONE):
        bound = proxy_registry.get_for_account(account_id)
        if bound is not None and not proxy_registry.is_pool(bound):
            with job._lock:
                job.proxy, job.proxy_label = PROXY_CUSTOM, str(bound.get("label") or "")
            return
    if job.proxy == PROXY_INFLOWWW:
        if proxy_health.first_pick_free(job.platform, job._route_label):
            try:
                proxy_registry.assign_account(job._route_label, account_id)
                return
            except (proxy_registry.BindingConflict, KeyError, HTTPException) as e:
                log.info("remote login %s: its first proxy is gone (%s)", job.id, type(e).__name__)
        proxy_health.assign_pool(account_id)
    elif job.proxy == PROXY_CUSTOM:
        proxy_registry.assign_account(job.proxy_label, account_id)


def proxy_text(job: RemoteLoginJob) -> str:
    if job.proxy == PROXY_INFLOWWW:
        return f"the {BRAND_NAME} proxy"
    if job.proxy == PROXY_CUSTOM:
        return f"proxy {job.proxy_label}"
    return "no proxy (server IP)"


def first_route(job: RemoteLoginJob) -> dict[str, Any]:
    import proxy_health

    where = "remote login"
    if job.expected_account_id is not None:
        return proxy_registry.provider_client_proxy(job.expected_account_id, where)
    if not job.needs_intake_binding:
        return {}
    if job.proxy == PROXY_CUSTOM:
        entry = proxy_registry.get_by_label(job.proxy_label)
    elif job.proxy == PROXY_INFLOWWW:
        entry = proxy_health.first_pick(job.platform)
        job._route_label = str(entry.get("label") or "") if entry else ""
    else:
        entry = None
    if entry is None:
        raise proxy_registry.no_proxy("not known yet", where)
    return {"proxies": proxy_registry.proxies_dict_for_requests(entry), "proxy_label": entry.get("label")}


def _capture_and_persist(job: RemoteLoginJob, page, context, *,
                         signed_uid: str | None = None) -> Callable[[], None] | None:
    login = job.login
    job.set_state(STATE_CAPTURING, "capturing session")
    uid, captured = login.capture(job, page, context)
    if uid is None:
        whoami = getattr(login, "whoami", None)
        if not callable(whoami):
            raise LoginFormError(f"{login.SITE} gave no account id")

        def finish() -> None:
            check(job)
            _persist_as(job, whoami(job, captured), captured)
        return finish
    if signed_uid is not None and signed_uid != getattr(login, "_SIGNED_IN", None) and str(signed_uid) != str(uid):
        raise LoginFormError(
            f"{login.SITE} signed in as account {signed_uid}, but captured account {uid}")
    _persist_as(job, uid, captured)
    return None


def _persist_as(job: RemoteLoginJob, uid: str, captured) -> None:
    login = job.login
    if job.expected_account_id is not None and uid != job.expected_account_id:
        raise LoginFormError(f"{login.SITE} signed in as account {uid}; expected account {job.expected_account_id}")
    import creator_takeover
    token = creator_takeover.set_proven(job.platform, uid)
    try:
        _persist(job, login, uid, captured)
    finally:
        creator_takeover.proven_login.reset(token)


def _persist(job: RemoteLoginJob, login, uid: str, captured) -> None:
    check(job)
    saved = False
    try:
        spec = platforms.get(job.platform)
        if job.needs_intake_binding:
            reserve_proven(uid, job)
            check(job)
            with (
                accounts.platform_admission(uid, job.platform),
                proxy_registry.provisional_binding(uid, job.platform),
            ):
                _bind_for_persist(job, uid, intake=True)
                check(job)
                claimed = login.claim(captured)
                check(job)
                with proxy_registry.hold_intake_binding(uid) as bound:
                    path = login.save(job, claimed)
                    saved = True
            if job.make_active:
                accounts.set_active_account_id(path.parent.name)
        else:
            claimed = login.claim(captured)
            reserve_proven(uid, job)
            check(job)
            if spec.bind_login_proxy and (job.proxy_defaulted or job.proxy != PROXY_NONE):
                _bind_for_persist(job, uid)
            elif spec.bind_login_proxy and os.environ.get("OI_CELL_MAP") and spec.requires_proxy:
                latest = accounts.latest_session_path(uid)
                entry = proxy_registry.require_proxy(uid, "remote login",
                                                     session_filename=latest.name if latest is not None else None)
                if uid not in proxy_registry.ids_on(entry):
                    proxy_registry.assign_account(entry["label"], uid)
            path = login.save(job, claimed)
            saved = True
            bound = proxy_registry.get_for_account(path.parent.name) if (
                spec.needs_bound_proxy_after_login
                or (spec.bind_login_proxy and os.environ.get("OI_CELL_MAP") and spec.requires_proxy)
            ) else None
    except BaseException as e:
        if not saved and os.environ.get("OI_CELL_MAP"):
            import creator_takeover
            if not isinstance(e, creator_takeover.CreatorMoved):
                import creator_reservations
                creator_reservations.release_on_control(job.platform, uid)
        raise
    aid = path.parent.name
    with job._lock:
        if bound is not None:
            job.proxy = PROXY_INFLOWWW if proxy_registry.is_pool(bound) else PROXY_CUSTOM
            job.proxy_label = bound.get("label", "") if job.proxy == PROXY_CUSTOM else ""
        job.account_id = aid
        job.session_file = path.name

    live_server().post_bootstrap_hooks(aid)
    if job.proxy == PROXY_NONE:
        message = "session captured; no proxy attached (server IP)"
    else:
        message = f"session captured; {proxy_text(job)} attached for all later traffic"
    job.set_state(STATE_DONE, message)


def _bind_for_persist(job: RemoteLoginJob, uid: str, *, intake: bool = False) -> None:
    try:
        if intake:
            with proxy_registry.check_intake_binding(uid):
                bind_proxy(job, uid)
        else:
            bind_proxy(job, uid)
    except Exception:
        raise RuntimeError("proxy binding failed; the session was not saved") from None
