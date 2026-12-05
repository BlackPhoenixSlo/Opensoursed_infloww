#!/usr/bin/env python3
from __future__ import annotations

import _harness

import base64  # noqa: E402
import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

import requests  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="privacy_remote_login_")
ROOT = Path(_TMP.name)
account_registry.SESSIONS_DIR = ROOT
account_registry.ACCOUNTS_DIR = ROOT / "accounts"
account_registry.ACTIVE_FILE = ROOT / "active.json"
account_registry.MIGRATED_MARKER = ROOT / ".migrated"
account_registry.ACCOUNTS_DIR.mkdir()


def _no_requests(self, method, url, *a, **k):
    raise AssertionError(f"the test reached the network: {method} {url}")


requests.Session.request = _no_requests

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.bootstrap()

import platforms  # noqa: E402
import privacy_backend  # noqa: E402
import remote_login as rl  # noqa: E402
import remote_login_privacy as pl  # noqa: E402
import server  # noqa: E402

assert account_registry.ACCOUNTS_DIR == ROOT / "accounts", "server import moved the accounts dir"

PRIVACY = platforms.PRIVACY

EMAIL = "creator@example.test"
CPF = "111.444.777-35"
PASSWORD = "fixture-pass-0451"
ACCOUNT_ID = "10000001"
OTHER_ID = "10000009"
UA = "Mozilla/5.0 (FixtureBrowser) privacy-remote-login-test"
OTP = "246810"


def _b64(obj) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")


def _jwt(uid) -> str:
    now = int(time.time())
    return f"{_b64({'alg': 'HS256', 'typ': 'JWT'})}.{_b64({'uid': uid, 'iat': now, 'exp': now + 21600})}.fixture-sig"


def _jwe(uid) -> str:
    return f"{_b64({'alg': 'dir', 'enc': 'A256GCM'})}.{_b64({'uid': uid})}.fixture-iv.fixture-cipher.fixture-tag"


TOKEN = _jwt(int(ACCOUNT_ID))
COOKIE = _jwe(int(OTHER_ID))

_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>privacy.com.br (local fake)</title></head>
<body>
<div id="cookies">We use cookies <button id="accept">Accept</button> <button>English</button></div>
<script>
const CFG = __CFG__;
const jwt = () => (document.cookie.match(/(?:^|; )privacy_jwt=([^;]+)/) || [])[1];
if (location.pathname.startsWith("/auth")) {
  const host = document.createElement("privacy-web-auth");
  host.id = "privacy-web-auth";
  document.body.appendChild(host);
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `
    <style>.err { color: red }</style>
    <form id="login" novalidate>
      <input id="floating-input-x1" type="email" placeholder=" " autocomplete="off">
      <input id="floating-input-x2" type="password" placeholder=" " autocomplete="off">
      <button type="submit">Sign In</button>
      <button type="button">Sign in with Google</button>
      <div class="err" id="err"></div>
    </form>
    <form id="otp" hidden>
      <p>Enter the code from your authenticator app</p>
      <input name="code" autocomplete="one-time-code" inputmode="numeric">
      <button type="submit">Verify</button>
      <div class="err" id="otp-err"></div>
    </form>`;
  const $ = (id) => root.getElementById(id);
  root.querySelector("button[type=submit]").textContent = CFG.signIn;
  const finish = () => {
    document.cookie = "privacy_jwt=" + CFG.cookie + "; path=/";
    document.cookie = "privacy_uid=" + CFG.uid + "; path=/";
    location.href = "https://privacy.com.br/";
  };
  $("login").onsubmit = (e) => {
    e.preventDefault();
    const user = $("floating-input-x1").value, pw = $("floating-input-x2").value;
    if (!CFG.users.includes(user) || pw !== CFG.password) { $("err").textContent = CFG.errorText; return; }
    if (CFG.otp) { $("login").hidden = true; $("otp").hidden = false; return; }
    finish();
  };
  $("otp").onsubmit = (e) => {
    e.preventDefault();
    const field = $("otp").elements.code;
    if (field.value === CFG.otp) { finish(); return; }
    field.value = "";
    $("otp-err").textContent = "That code is not right.";
  };
} else if (jwt()) {
  document.body.appendChild(document.createElement("privacy-web-floatmenu")).textContent = "Feed Trending Post Chat Creator Hub";
  if (location.pathname === "/chat" && CFG.token) {
    fetch("/api/me", { headers: { Authorization: "Bearer " + CFG.decoy } });
    setTimeout(() => fetch("https://service.privacy.com.br/chat/v1/me",
                           { headers: { Authorization: "Bearer " + CFG.token } }), 300);
  }
}
</script>
</body></html>
"""


@contextlib.contextmanager
def _patched(obj, **attrs):
    old = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in old.items():
            setattr(obj, k, v)


class _Logs(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


@contextlib.contextmanager
def _captured_logs():
    h, root = _Logs(), logging.getLogger()
    old = root.level
    root.addHandler(h)
    root.setLevel(logging.DEBUG)
    try:
        yield h
    finally:
        root.removeHandler(h)
        root.setLevel(old)


def _wipe() -> None:
    for p in ROOT.iterdir():
        shutil.rmtree(p) if p.is_dir() else p.unlink()
    account_registry.ACCOUNTS_DIR.mkdir()
    privacy_backend.drop(None)
    rl._jobs.clear()


def _job(**kw) -> rl.RemoteLoginJob:
    now = time.time()
    base = dict(id=uuid.uuid4().hex, email=EMAIL, principal=None, created_at=now,
                expires_at=now + rl.JOB_WINDOW_S, proxy=rl.PROXY_NONE, platform=PRIVACY.key)
    base.update(kw)
    return rl.RemoteLoginJob(**base)


def _identify_ok(session):
    uid = privacy_backend.PrivacySession(session).account_id
    return {"id": int(uid), "name": "Fixture Creator", "username": "fixture"}, {"token": session["token"]}


_ABORTED: list[str] = []


@contextlib.contextmanager
def _local_backend(cfg: dict):
    from playwright.sync_api import sync_playwright

    html = _HTML.replace("__CFG__", json.dumps(cfg))

    def _route(route):
        url = route.request.url
        if url.startswith("https://privacy.com.br/"):
            route.fulfill(status=200, content_type="text/html", body=html)
        elif url.startswith("https://service.privacy.com.br/"):
            route.fulfill(status=200, content_type="application/json", body="{}", headers={
                "access-control-allow-origin": "https://privacy.com.br",
                "access-control-allow-headers": "authorization"})
        else:
            _ABORTED.append(url)
            route.abort()

    @contextlib.contextmanager
    def _backend(job):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                context = browser.new_context(user_agent=UA)
                context.route("**/*", _route)
                page = context.new_page()
                rl._open_site(job, context, page)
                yield context, page
            finally:
                browser.close()

    with _patched(rl, _browserbase_backend=_backend, POLL_S=0.1):
        yield


def _cfg(**kw) -> dict:
    return {"users": [EMAIL, CPF], "password": PASSWORD, "otp": None, "token": TOKEN, "cookie": COOKIE,
            "decoy": _jwt(int(OTHER_ID)), "uid": "fixture-uid-cookie",
            "signIn": "Sign In", "errorText": "Invalid email or password.", **kw}


def _until(cond, timeout=30.0):
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def _browser_login(cfg: dict, password=PASSWORD, during=None, identify=_identify_ok, **job_options):
    _wipe()
    _ABORTED.clear()
    hooks: list[str] = []
    job = _job(nickname="Fixture nick", **job_options)
    with _local_backend(cfg), _patched(privacy_backend, identify=identify), \
            _patched(server, post_bootstrap_hooks=hooks.append), _captured_logs() as logs:
        t = threading.Thread(target=rl._run_login, args=(job, password), daemon=True)
        t.start()
        if during:
            during(job)
        t.join(60)
        assert not t.is_alive(), "the login never ended"
    session_file = account_registry.ACCOUNTS_DIR / ACCOUNT_ID / privacy_backend.SESSION_FILENAME
    return job, hooks, logs.lines, session_file


def _assert_saved(job, hooks, lines, session_file):
    assert job.state == rl.STATE_DONE, (job.state, job.error)
    assert job.account_id == ACCOUNT_ID and hooks == [ACCOUNT_ID], (job.account_id, hooks)
    assert json.loads(session_file.read_text()) == {"token": TOKEN}
    meta = json.loads((session_file.parent / "meta.json").read_text())
    assert meta["platform"] == PRIVACY.key and meta["nickname"] == "Fixture nick", meta
    blob = json.dumps(job.public()) + "\n".join(lines)
    assert not [v for v in (PASSWORD, TOKEN, COOKIE) if v in blob], "a secret reached the job status or a log line"
    assert _ABORTED == [], f"the fake page reached past privacy.com.br: {_ABORTED}"


def case_failure_text_masks_tokens_and_cookies_it_was_never_told_about():
    token = _jwt("12345678")
    out = rl.scrub(f"boom Authorization: Bearer {token} / Cookie: privacy_jwt=opaque-cookie-value", "pw-secret")
    assert token not in out and "opaque-cookie-value" not in out, out
    assert "Bearer eyJh***" in out and "Cookie: privacy_jwt=opaq***" in out, out
    assert rl.scrub("pw-secret was wrong", "pw-secret") == "*** was wrong"


def case_driver_meets_the_login_driver_protocol():
    import typing

    members = [m for m in rl.LoginDriver.__dict__ if not m.startswith("_")] + list(
        typing.get_type_hints(rl.LoginDriver))
    assert not [m for m in members if not hasattr(pl, m)]
    assert rl.driver(PRIVACY.key) is pl and _job().login is pl
    assert pl.SITE == "privacy.com.br" and pl.HOME == "https://privacy.com.br/auth?route=sign-in"


def case_browserbase_session_runs_unproxied_with_captcha_solving_off():
    payload = rl._bb_session_payload("proj")
    assert "proxies" not in payload and payload["browserSettings"]["solveCaptchas"] is False, payload


def case_fixture_email_login_captures_the_api_bearer_and_saves():
    proved: list[dict] = []

    def identify(session):
        proved.append(dict(session))
        return _identify_ok(session)

    _assert_saved(*_browser_login(_cfg(), identify=identify))
    assert proved == [{"token": TOKEN, "accountId": ACCOUNT_ID, "user_agent": UA}], proved


def case_fixture_cpf_login_fills_the_same_field_unproven_novalidate():
    _assert_saved(*_browser_login(_cfg(), email=CPF))


def case_fixture_fill_pierces_the_auth_shadow_root():
    with _local_backend(_cfg()), rl._browserbase_backend(_job()) as (_, page):
        pl.fill_login_form(page, f" {CPF} ", PASSWORD)
        values = page.evaluate("() => [...document.querySelector('privacy-web-auth').shadowRoot"
                               ".querySelectorAll('input')].slice(0, 2).map(i => i.value)")
        assert values == [CPF, PASSWORD], values


def case_fixture_enter_submits_when_sign_in_cannot_be_clicked():
    with _local_backend(_cfg()), rl._browserbase_backend(_job()) as (context, page):
        pl.fill_login_form(page, EMAIL, PASSWORD)
        page.evaluate("() => document.querySelector('privacy-web-auth').shadowRoot"
                      ".querySelector('button[type=submit]').style.pointerEvents = 'none'")
        with _patched(rl, FIELD_TIMEOUT_MS=300):
            pl.submit_login_form(page)
        _until(lambda: pl.logged_in(page, context))


def case_fixture_login_with_otp_goes_through_the_otp_flow():
    asked: list[dict] = []

    def _during(job):
        _until(lambda: job.state == rl.STATE_OTP or job.is_terminal())
        asked.append(job.public())
        job.submit_otp(OTP)

    job, hooks, lines, session_file = _browser_login(_cfg(otp=OTP), during=_during)
    assert asked and asked[0]["state"] == rl.STATE_OTP, asked
    assert "privacy.com.br asks for the 2FA code" in asked[0]["message"], asked
    _assert_saved(job, hooks, lines, session_file)
    assert OTP not in json.dumps(job.public()) + "\n".join(lines)


def _refused_login(sign_in: str, text: str, user: str, leaks: tuple[str, ...]):
    t0 = time.monotonic()
    job, hooks, lines, session_file = _browser_login(
        _cfg(signIn=sign_in, errorText=text), password="wrong-pass-9", email=user)
    assert time.monotonic() - t0 < 30, f"a refused password must fail fast ({sign_in})"
    blob = json.dumps(job.public()) + "\n".join(lines)
    for secret in ("wrong-pass-9", *leaks):
        assert secret not in blob, (secret, blob)
    assert job.state == rl.STATE_ERROR, job.state
    assert job.error.endswith(f"privacy.com.br refused the login: {pl.REFUSED}"), job.error
    assert hooks == [] and not session_file.exists()


def case_fixture_error_text_fails_fast_and_saves_nothing():
    _refused_login("Sign In", "Invalid email or password.", EMAIL, ())
    _refused_login("Entrar", "E-mail ou senha inválidos.", EMAIL, ())


def case_fixture_refusal_echoing_email_or_cpf_stays_out_of_error_and_logs():
    _refused_login("Sign In", f"Invalid password for {EMAIL}", EMAIL, (EMAIL,))
    _refused_login("Entrar", f"Dados inválidos para o CPF {CPF}", CPF, (CPF,))


def case_fixture_logged_in_signal():
    with _local_backend(_cfg()), rl._browserbase_backend(_job()) as (context, page):
        assert pl.logged_in(page, context) is None, "the sign-in page is not logged in"
        page.goto("https://privacy.com.br/")
        assert pl.logged_in(page, context) is None, "no cookie: not logged in"
        page.goto(pl.HOME)
        context.add_cookies([{"name": "privacy_jwt", "value": COOKIE, "url": "https://privacy.com.br/"}])
        assert pl.logged_in(page, context) is None, "a cookie on /auth is not logged in"
        page.goto("https://privacy.com.br/")
        signal = pl.logged_in(page, context)
        assert signal and not [v for v in (ACCOUNT_ID, OTHER_ID, COOKIE) if v in signal], signal


class _UrlPage:
    def __init__(self, url: str) -> None:
        self.url = url


class _Request:
    def __init__(self, url: str, authorization: str | None = None) -> None:
        self.url = url
        self.headers = {} if authorization is None else {"authorization": authorization}


class _Listeners:
    def __init__(self) -> None:
        self.listeners: list = []

    def on(self, event, fn):
        assert event == "request", event
        self.listeners.append(fn)

    def remove_listener(self, event, fn):
        assert event == "request", event
        self.listeners.remove(fn)

    def _emit(self, request: _Request) -> None:
        for fn in list(self.listeners):
            fn(request)


class _FakeContext(_Listeners):
    def __init__(self, cookies=()) -> None:
        super().__init__()
        self._cookies = list(cookies)

    def cookies(self, _urls=None):
        return list(self._cookies)


class _FakePage(_Listeners):
    def __init__(self, context: _FakeContext, on_goto=(), later=(), other_tab=(), on_wait=None,
                 url="https://privacy.com.br/") -> None:
        super().__init__()
        self.context, self.url = context, url
        self.on_goto, self.later, self.other_tab, self.on_wait = list(on_goto), list(later), list(other_tab), on_wait
        self.visited: list[tuple[str, float]] = []
        self.waits = 0
        self.wait_ms: list[float] = []

    def fire(self, request: _Request) -> None:
        self._emit(request)
        self.context._emit(request)

    def goto(self, url, timeout=None, **_kw):
        self.visited.append((url, timeout))
        self.url = url
        for r in self.other_tab:
            self.context._emit(r)
        for r in self.on_goto:
            self.fire(r)

    def wait_for_timeout(self, ms):
        self.waits += 1
        self.wait_ms.append(ms)
        if self.waits == 2:
            for r in self.later:
                self.fire(r)
        if self.on_wait:
            self.on_wait(self.waits)
        time.sleep(min(ms, 20) / 1000)

    def evaluate(self, script, *_a):
        return UA


_API = "https://service.privacy.com.br/chat/v1/me"
_COOKIE_ROW = {"name": "privacy_jwt", "value": _jwt(int(OTHER_ID))}


def _capture(page, context, job=None):
    job = job or _job()
    uid, (_, cred) = pl.capture(job, page, context)
    assert page.listeners == [] == context.listeners, "the request listener must be removed"
    assert [u for u, _ in page.visited] == ["https://privacy.com.br/chat"], page.visited
    return job, uid, cred


def _fails(page, context, job, exc, timeout_s=3.0):
    t0 = time.monotonic()
    try:
        pl.capture(job, page, context)
    except exc as e:
        assert TOKEN not in str(e), e
        caught = e
    else:
        raise AssertionError(f"capture must raise {exc.__name__}")
    assert time.monotonic() - t0 < timeout_s, f"capture took {time.monotonic() - t0:.1f} s"
    assert page.listeners == [] == context.listeners, "the request listener must be removed"
    return caught


def case_bearer_comes_only_from_the_api_host_as_a_three_part_jwt():
    ctx = _FakeContext([_COOKIE_ROW])
    other = _jwt(int(OTHER_ID))
    page = _FakePage(ctx, on_goto=[
        _Request("https://privacy.com.br/api/me", f"Bearer {other}"),
        _Request("https://www.privacy.com.br/api/me", f"Bearer {other}"),
        _Request("https://service.privacy.com.br.evil.test/me", f"Bearer {other}"),
        _Request(_API),
        _Request(_API, f"Basic {other}"),
        _Request(_API, f"Bearer {_jwe(int(OTHER_ID))}"),
        _Request(_API, f"Bearer {TOKEN}"),
        _Request(_API, f"Bearer {other}"),
    ])
    job, uid, cred = _capture(page, ctx)
    assert uid == ACCOUNT_ID and cred == {"token": TOKEN, "accountId": ACCOUNT_ID, "user_agent": UA}, (uid, cred)
    assert TOKEN in job.secrets(), "the Bearer must be scrubbed from errors"


def case_a_bearer_without_a_creator_id_does_not_block_a_later_valid_one():
    ctx = _FakeContext([_COOKIE_ROW])
    page = _FakePage(ctx, on_goto=[
        _Request(_API, "Bearer not.a.jwt"),
        _Request(_API, f"Bearer {_jwt('abc')}"),
        _Request(_API, f"Bearer {_b64({'alg': 'HS256'})}.{_b64({'sub': 'x'})}.fixture-sig"),
    ], later=[_Request(_API, f"Bearer {TOKEN}")])
    _, uid, cred = _capture(page, ctx)
    assert uid == ACCOUNT_ID and cred["token"] == TOKEN, (uid, cred)


def case_a_malformed_bearer_with_a_creator_id_payload_does_not_win():
    hdr, body = _b64({"alg": "HS256", "typ": "JWT"}), _b64({"uid": int(OTHER_ID)})
    ctx = _FakeContext([_COOKIE_ROW])
    page = _FakePage(ctx, on_goto=[_Request(_API, f"Bearer {bad}") for bad in (
        f".{body}.fixture-sig", f"{hdr}.{body}.", f"{hdr}.{body}.sig+with/slash", f"{hdr}.{body}.sig=",
        f"{hdr}.{body}.sig sig", f"h.{body}.fixture-sig", f"{hdr}.{body}.s")], later=[_Request(_API, f"Bearer {TOKEN}")])
    _, uid, cred = _capture(page, ctx)
    assert uid == ACCOUNT_ID and cred["token"] == TOKEN, (uid, cred)


def case_a_bearer_seen_while_cancelling_is_not_returned():
    ctx = _FakeContext([_COOKIE_ROW])
    job = _job()
    page = _FakePage(ctx)
    page.on_wait = lambda n: n == 1 and (rl.cancel(job), page.fire(_Request(_API, f"Bearer {TOKEN}")))
    with _patched(pl, BEARER_WAIT_S=5):
        _fails(page, ctx, job, rl._Cancelled)


def case_each_poll_wait_fits_the_remaining_budget():
    ctx = _FakeContext([_COOKIE_ROW])
    page = _FakePage(ctx)
    with _patched(pl, BEARER_WAIT_S=0.3):
        _fails(page, ctx, _job(), rl.LoginFailure)
    assert page.wait_ms and max(page.wait_ms) <= 300, page.wait_ms


def case_a_bearer_from_another_tab_is_ignored():
    ctx = _FakeContext([_COOKIE_ROW])
    page = _FakePage(ctx, other_tab=[_Request(_API, f"Bearer {_jwt(int(OTHER_ID))}")],
                     later=[_Request(_API, f"Bearer {TOKEN}")])
    _, uid, cred = _capture(page, ctx)
    assert uid == ACCOUNT_ID and cred["token"] == TOKEN, (uid, cred)


def case_bearer_arriving_after_the_chat_page_loads_is_waited_for():
    ctx = _FakeContext([_COOKIE_ROW])
    page = _FakePage(ctx, later=[_Request(_API, f"Bearer {TOKEN}")])
    _, uid, cred = _capture(page, ctx)
    assert uid == ACCOUNT_ID == cred["accountId"] and page.waits >= 2, (uid, cred, page.waits)


def case_account_id_comes_from_the_bearer_not_the_cookie():
    ctx = _FakeContext([_COOKIE_ROW, {"name": "privacy_uid", "value": OTHER_ID}])
    _, uid, cred = _capture(_FakePage(ctx, on_goto=[_Request(_API, f"Bearer {TOKEN}")]), ctx)
    assert uid == ACCOUNT_ID and cred["token"] == TOKEN, (uid, cred)


def case_no_bearer_fails_clearly_after_the_wait():
    ctx = _FakeContext([_COOKIE_ROW])
    page = _FakePage(ctx, on_goto=[_Request("https://privacy.com.br/api/me", f"Bearer {TOKEN}")])
    with _patched(pl, BEARER_WAIT_S=0.3):
        e = _fails(page, ctx, _job(), rl.LoginFailure)
    assert "sent no API token" in str(e) and page.waits >= 1, (e, page.waits)
    assert 0 < page.visited[0][1] <= 300 + 50, page.visited


def case_cancel_during_the_wait_stops_promptly():
    ctx = _FakeContext([_COOKIE_ROW])
    job = _job()
    page = _FakePage(ctx, on_wait=lambda n: n == 2 and rl.cancel(job))
    with _patched(pl, BEARER_WAIT_S=5):
        _fails(page, ctx, job, rl._Cancelled)


def case_the_wait_ends_with_the_job_window():
    ctx = _FakeContext([_COOKIE_ROW])
    job = _job(expires_at=time.time() + 0.4)
    page = _FakePage(ctx)
    with _patched(pl, BEARER_WAIT_S=5):
        _fails(page, ctx, job, (rl.LoginFailure, TimeoutError))
    assert page.visited[0][1] <= 400 + 50, page.visited


def case_logged_in_needs_the_cookie_on_a_privacy_page():
    jar = _FakeContext([_COOKIE_ROW])
    for url in ("https://privacy.com.br/", "https://www.privacy.com.br/chat"):
        signal = pl.logged_in(_UrlPage(url), jar)
        assert signal and ACCOUNT_ID not in signal and OTHER_ID not in signal, (url, signal)
    for url, ctx in (("https://privacy.com.br/auth?route=sign-in", jar),
                     ("https://service.privacy.com.br/", jar),
                     ("https://accounts.google.com/", jar),
                     ("https://privacy.com.br/", _FakeContext()),
                     ("https://privacy.com.br/", _FakeContext([{"name": "privacy_jwt", "value": ""}])),
                     ("https://privacy.com.br/", _FakeContext([{"name": "privacy_uid", "value": OTHER_ID}]))):
        assert pl.logged_in(_UrlPage(url), ctx) is None, url


def case_social_sign_in_is_reported_unsupported():
    for url in ("https://accounts.google.com/o/oauth2/v2/auth?client_id=x", "https://appleid.apple.com/auth"):
        assert pl.login_error(_UrlPage(url)) == pl.SOCIAL_UNSUPPORTED, url


def case_capture_takes_exactly_the_credential_set():
    ctx = _FakeContext([_COOKIE_ROW])
    _, uid, cred = _capture(_FakePage(ctx, on_goto=[_Request(_API, f"Bearer {TOKEN}")]), ctx)
    assert (uid, cred) == (ACCOUNT_ID, {"token": TOKEN, "accountId": ACCOUNT_ID, "user_agent": UA}), (uid, cred)
    page = _FakePage(ctx, on_goto=[_Request(_API, f"Bearer {TOKEN}")])
    page.evaluate = lambda *_a: ""
    e = _fails(page, ctx, _job(), RuntimeError)
    assert "no user agent" in str(e), e


def case_fixture_relink_with_another_proven_id_is_refused():
    job, hooks, _, session_file = _browser_login(_cfg(), expected_account_id=OTHER_ID)
    assert job.state == rl.STATE_ERROR and f"signed in as account {ACCOUNT_ID}; expected account {OTHER_ID}" \
        in job.error, (job.state, job.error)
    assert hooks == [] and not session_file.exists() and job.proven_id is None


class _StaticPage:
    def evaluate(self, script, *_a):
        return UA


@contextlib.contextmanager
def _no_browser(_job):
    yield None, None


class _RacyJobs(dict):
    def __init__(self, jobs, race: threading.Barrier) -> None:
        super().__init__({j.id: j for j in jobs})
        self.race = race

    def values(self):
        yield from super().values()
        with contextlib.suppress(threading.BrokenBarrierError):
            self.race.wait(0.5)


def _two_logins_proving_one_id(jobs):
    _wipe()
    proving = threading.Barrier(2)
    attempts: list[str] = []
    saves: list[str] = []
    real_reserve, real_save = rl.reserve_proven, privacy_backend.save

    def identify(session):
        proving.wait(10)
        return _identify_ok(session)

    def reserve(account_id, job):
        try:
            return real_reserve(account_id, job)
        finally:
            attempts.append(job.id)

    def save(session, me, **kw):
        _until(lambda: len(attempts) == 2, timeout=5)
        saves.append(me["id"])
        return real_save(session, me, **kw)

    def run(job):
        rl._serve(job, secrets=(PASSWORD,), body=lambda page, ctx: rl._capture_and_persist(
            job, _StaticPage(), None))

    threads = [threading.Thread(target=run, args=(j,)) for j in jobs]
    with _patched(privacy_backend, identify=identify, save=save), _patched(server, post_bootstrap_hooks=lambda a: None), \
            _patched(rl, _browserbase_backend=_no_browser, reserve_proven=reserve,
                     _jobs=_RacyJobs(jobs, threading.Barrier(2))), \
            _patched(pl, _bearer=lambda _job, _page: (TOKEN, ACCOUNT_ID)):
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
    assert not any(t.is_alive() for t in threads)
    states = sorted(j.state for j in jobs)
    assert states == [rl.STATE_DONE, rl.STATE_ERROR], [(j.state, j.error) for j in jobs]
    loser = next(j for j in jobs if j.state == rl.STATE_ERROR)
    assert "RemoteLoginConflict" in loser.error and TOKEN not in loser.error, loser.error
    assert saves == [int(ACCOUNT_ID)], saves


def case_two_alias_jobs_proving_one_id_save_once():
    _two_logins_proving_one_id([_job(email=EMAIL), _job(email=CPF)])


def case_two_relinks_of_one_creator_save_once():
    _two_logins_proving_one_id([_job(email=EMAIL, expected_account_id=ACCOUNT_ID),
                                _job(email=CPF, expected_account_id=ACCOUNT_ID)])


def case_reservation_holds_for_live_jobs_and_ends_with_them():
    _wipe()
    a, b = _job(), _job(email=CPF)
    other_site = _job(email="fansly@example.test", platform="fansly")
    for j in (a, b, other_site):
        rl._register(j)
    rl.reserve_proven(ACCOUNT_ID, a)
    rl.reserve_proven(ACCOUNT_ID, a)
    for j in (b, other_site):
        try:
            rl.reserve_proven(ACCOUNT_ID, j)
        except rl.RemoteLoginConflict:
            pass
        else:
            raise AssertionError(f"a live job already holds this id ({j.platform})")
        assert j.proven_id is None
    a.set_state(rl.STATE_DONE)
    rl.reserve_proven(ACCOUNT_ID, b)
    assert b.proven_id == ACCOUNT_ID
    _wipe()


try:
    _harness.run()
finally:
    _TMP.cleanup()
