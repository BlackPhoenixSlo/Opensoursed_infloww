#!/usr/bin/env python3
from __future__ import annotations

import _harness

import io  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import urllib.error  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.bootstrap()
client = _harness.make_client()

import auth  # noqa: E402
import chatters  # noqa: E402
import employees  # noqa: E402
import proxies as proxy_registry  # noqa: E402
import proxy_health  # noqa: E402
import remote_login as rl  # noqa: E402
import remote_login_onlyfans as ofl  # noqa: E402
from remote_login_decide import STATE_CHALLENGE  # noqa: E402

_TMP = Path(tempfile.gettempdir()) / f"bb_login_test_{uuid.uuid4().hex}"
_TMP.mkdir(parents=True, exist_ok=True)
proxy_registry.REGISTRY_PATH = _TMP / "proxies.json"
proxy_registry.REGISTRY_PATH.write_text(json.dumps({"proxies": []}))

PROXY_PW = "pr0xyPW"
OF_PW = "hunter2-of"
OTP_ASK = "OnlyFans asks for the 2FA code — enter it here or in the live view"
OTP_REJECTED = "OnlyFans didn't accept that code (or hasn't answered yet) — try again"
_ENV = ("BROWSERBASE_API_KEY", "BROWSERBASE_PROJECT_ID")


def _set_env(key="bb_test_key", project="proj-xyz"):
    for k, v in zip(_ENV, (key, project)):
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def _job(**kw):
    now = time.time()
    base = dict(id=uuid.uuid4().hex, email="e@x.com", principal=None,
                created_at=now, expires_at=now + rl.JOB_WINDOW_S, platform="onlyfans")
    base.update(kw)
    return rl.RemoteLoginJob(**base)


def _raises(exc, fn, *a, **kw):
    try:
        fn(*a, **kw)
    except exc as e:
        return e
    raise AssertionError(f"expected {exc.__name__}")


def case_backend_selector():
    import inspect
    assert inspect.signature(rl.start_login).parameters["backend"].default == rl.BACKEND_LOCAL
    _set_env()
    kw = dict(email="a@b", password="p", principal=None, platform="onlyfans")
    _raises(rl.BackendUnavailable, rl.start_login, **kw)
    _raises(ValueError, rl.start_login, **kw, backend="nope")


def case_env_and_proxy_fail_loud():
    _set_env(key=None, project=None)
    assert "BROWSERBASE_API_KEY" in str(_raises(RuntimeError, rl._bb_create_session))
    _set_env(project=None)
    assert "BROWSERBASE_PROJECT_ID" in str(_raises(RuntimeError, rl._bb_create_session))
    _set_env()
    _raises(ValueError, rl.start_login, email="a@b", password="p", proxy=rl.PROXY_CUSTOM,
            proxy_label="", principal=None, backend=rl.BACKEND_BROWSERBASE, platform="onlyfans")
    _raises(ValueError, rl.start_login, email="a@b", password="p", proxy="bogus",
            principal=None, backend=rl.BACKEND_BROWSERBASE, platform="onlyfans")
    assert not rl._jobs, "no job may be registered by a refused start"


def case_session_payload_shape():
    _set_env()
    seen = {}
    orig = rl._bb_request

    def _fake(path, method="GET", body=None):
        seen.update(path=path, method=method, body=body)
        return {"id": "s1", "connectUrl": "wss://connect.browserbase.com/x"}

    rl._bb_request = _fake
    try:
        session = rl._bb_create_session()
    finally:
        rl._bb_request = orig
    assert session["id"] == "s1"
    assert (seen["path"], seen["method"]) == ("/sessions", "POST")
    assert seen["body"] == {"projectId": "proj-xyz",
                            "browserSettings": {"solveCaptchas": False,
                                                 "viewport": {"width": 1280, "height": 800}}}, seen["body"]
    assert "proxies" not in seen["body"], seen["body"]


_BB = "https://api.browserbase.com/v1"


class _Resp:
    def __init__(self, obj):
        self._raw = json.dumps(obj).encode()

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _fake_browserbase(create_status=None, create_body=b"{}"):
    calls = []

    def _urlopen(req, timeout=None):
        body = json.loads(req.data.decode()) if req.data else None
        calls.append((req.get_method(), req.full_url, body))
        if req.full_url == f"{_BB}/sessions":
            if create_status is None:
                return _Resp({"id": "s1", "connectUrl": "wss://connect.browserbase.com/s1"})
            raise urllib.error.HTTPError(req.full_url, create_status, "refused", {},
                                         io.BytesIO(create_body))
        if req.full_url.endswith("/debug"):
            sid = req.full_url.split("/")[-2]
            return _Resp({"debuggerFullscreenUrl": f"https://www.browserbase.com/devtools-fullscreen/{sid}"})
        return _Resp({})

    return calls, _urlopen


_NAV_ERRORS: dict[str, str | None] = {}
_GOTOS: list[str] = []


class _FakePage:
    def __init__(self, cdp_url):
        self.cdp_url = cdp_url

    def goto(self, url, **_k):
        _GOTOS.append(f"{self.cdp_url.rsplit('/', 1)[-1]} {url}")
        err = _NAV_ERRORS.get(self.cdp_url)
        if err:
            raise Exception(f"Page.goto: {err} at {url}\nCall log: ...")


class _FakeBrowserCtx:
    def __init__(self, cdp_url):
        self.pages = [_FakePage(cdp_url)]

    def add_init_script(self, _js):
        return None


class _FakeBrowser:
    def __init__(self, cdp_url):
        self.contexts = [_FakeBrowserCtx(cdp_url)]

    def close(self):
        return None


class _FakePlaywright:
    class chromium:  # noqa: N801 — mirrors playwright's attribute
        @staticmethod
        def connect_over_cdp(url):
            return _FakeBrowser(url)

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def _with_fakes(urlopen, fn):
    import importlib.machinery
    import sys
    import types
    fake_mod = types.ModuleType("playwright.sync_api")
    fake_mod.sync_playwright = _FakePlaywright
    saved = {k: sys.modules.get(k) for k in ("playwright", "playwright.sync_api")}
    sys.modules["playwright"] = types.ModuleType("playwright")
    sys.modules["playwright"].__spec__ = importlib.machinery.ModuleSpec("playwright", None)
    sys.modules["playwright.sync_api"] = fake_mod
    orig = rl.urllib.request.urlopen
    rl.urllib.request.urlopen = urlopen
    try:
        return fn()
    finally:
        rl.urllib.request.urlopen = orig
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def _persist_fakes(order):
    import server
    import session_bootstrap
    orig = (proxy_registry.assign_account, proxy_health.assign_pool,
            session_bootstrap.from_request, server.post_bootstrap_hooks)
    proxy_registry.assign_account = lambda label, aid: order.append(("bind", label, aid))
    proxy_health.assign_pool = lambda aid: order.append(("pool", aid)) or ({}, False)
    session_bootstrap.from_request = lambda parsed, **kw: (
        order.append(("persist", parsed["headers"]["user-id"], kw.get("nickname")))
        or Path("/x/accounts/777/session_T.json"))
    server.post_bootstrap_hooks = lambda aid: order.append(("hooks", aid))

    def restore():
        (proxy_registry.assign_account, proxy_health.assign_pool,
         session_bootstrap.from_request, server.post_bootstrap_hooks) = orig
    return restore


def case_managed_login_binds_proxy():
    _set_env()
    _NAV_ERRORS.clear()
    _GOTOS.clear()
    order, seen = [], {}
    restore = _persist_fakes(order)
    calls, urlopen = _fake_browserbase()
    job = _job(proxy=rl.PROXY_CUSTOM, proxy_label="hu-1")

    def _body(page, ctx):
        seen["live"] = job.public()
        rl._capture_and_persist(job, _Page(), _Ctx())

    try:
        _with_fakes(urlopen, lambda: rl._serve(job, secrets=(OF_PW,), body=_body))
    finally:
        restore()

    assert job.state == rl.STATE_DONE, (job.state, job.error)
    assert seen["live"]["live_view_url"].endswith("/s1"), seen["live"]
    assert seen["live"]["message"] == "browser ready", seen["live"]
    assert "proxy_fallback" not in seen["live"]
    assert job.message == "session captured; proxy hu-1 attached for all later traffic", job.message
    assert order == [("bind", "hu-1", "777"), ("persist", "777", None), ("hooks", "777")], order
    assert _GOTOS == [f"s1 {ofl.HOME}"], _GOTOS
    creates = [b for m, u, b in calls if (m, u) == ("POST", f"{_BB}/sessions")]
    assert creates == [{"projectId": "proj-xyz",
                        "browserSettings": {"solveCaptchas": False,
                                                 "viewport": {"width": 1280, "height": 800}}}], creates
    assert ("POST", f"{_BB}/sessions/s1", {"projectId": "proj-xyz", "status": "REQUEST_RELEASE"}) in calls


def case_create_refused_fails_loud():
    _set_env()
    for status, body in ((402, b'{"message":"Payment required"}'),
                         (400, b'{"message":"projectId is invalid"}'),
                         (401, b'{"message":"Invalid API key"}'),
                         (429, b'{"message":"too many sessions"}'),
                         (500, b'{"message":"internal error"}')):
        calls, urlopen = _fake_browserbase(create_status=status, create_body=body)
        job, ran = _job(), []
        _with_fakes(urlopen, lambda: rl._serve(job, secrets=(OF_PW,), body=lambda p, c: ran.append(1)))
        assert job.state == rl.STATE_ERROR, (status, job.state)
        assert "couldn't start a Browserbase session: " in job.error, job.error
        assert f"HTTP {status}" in job.error, (status, job.error)
        assert not ran and len(calls) == 1, (status, calls)


def case_nav_error_fails_fast():
    _set_env()
    for err in ("net::ERR_NAME_NOT_RESOLVED", "net::ERR_TUNNEL_CONNECTION_FAILED",
                "Timeout 45000ms exceeded."):
        _NAV_ERRORS.clear()
        _NAV_ERRORS["wss://connect.browserbase.com/s1"] = err
        calls, urlopen = _fake_browserbase()
        job, ran = _job(), []
        t0 = time.monotonic()
        try:
            _with_fakes(urlopen, lambda: rl._serve(job, secrets=(OF_PW,), body=lambda p, c: ran.append(1)))
        finally:
            _NAV_ERRORS.clear()
        assert time.monotonic() - t0 < 5, "must fail fast, not wait out the job window"
        assert job.state == rl.STATE_ERROR and "couldn't open OnlyFans" in job.error, (err, job.error)
        assert not ran
        creates = [u for m, u, _b in calls if (m, u) == ("POST", f"{_BB}/sessions")]
        released = [u for m, u, b in calls if b and b.get("status") == "REQUEST_RELEASE"]
        assert len(creates) == 1 and released == [f"{_BB}/sessions/s1"], (err, calls)


def case_creator_moved_names_its_account():
    import creator_reservations
    calls, urlopen = _fake_browserbase()
    job = _job()

    def _body(page, ctx):
        raise creator_reservations.CreatorMoved("now yours", "777")

    _with_fakes(urlopen, lambda: rl._serve(job, secrets=(OF_PW,), body=_body))
    assert job.state == rl.STATE_ERROR and job.public()["moved_account_id"] == "777", job.public()
    other = _job()
    _with_fakes(urlopen, lambda: rl._serve(other, secrets=(OF_PW,), body=lambda p, c: 1 / 0))
    assert other.public()["moved_account_id"] is None


def case_backend_error_scrubbed():
    orig = rl._bb_create_session

    def _boom():
        raise RuntimeError(f"session could not start (pw={OF_PW})")

    rl._bb_create_session = _boom
    try:
        job = _job()
        rl._serve(job, secrets=(OF_PW,), body=lambda p, c: None)
    finally:
        rl._bb_create_session = orig
    assert job.is_terminal() and job.state == rl.STATE_ERROR
    assert "could not start" in job.message
    assert OF_PW not in job.message and "***" in job.message


def case_public_hides_secrets():
    j = _job(principal="u1")
    j.live_view_url = "https://www.browserbase.com/devtools-fullscreen/x"
    pub = j.public()
    assert "password" not in pub and "email" not in pub and "connectUrl" not in json.dumps(pub)
    assert pub["live_view_url"] and pub["state"] == rl.STATE_STARTING
    j.fail("boom")
    assert j.public()["live_view_url"] is None
    j.set_state(rl.STATE_DONE)
    assert j.state == rl.STATE_ERROR


def case_request_from_capture():
    cap = {"url": "https://onlyfans.com/api2/v2/chats?limit=10",
           "headers": {"user-id": "123", "x-bc": "bc", "x-of-rev": "rev1", "sign": "1:a:b:2",
                       "time": "1700000000000", "user-agent": None},
           "rules": {"static_param": "SP", "start": "1", "end": None}}
    cookies = [{"name": "auth_id", "value": "123", "domain": ".onlyfans.com", "path": "/"}]
    parsed = ofl.request_from_capture(cap, cookies, "UA/1")
    h = parsed["headers"]
    assert h["user-id"] == "123" and h["user-agent"] == "UA/1"
    assert h["x-relay-static-param"] == "SP" and h["x-relay-sign-start"] == "1"
    assert "x-relay-sign-end" not in h
    assert parsed["url"] == cap["url"] and parsed["cookies"] is cookies


class _Ctx:
    def cookies(self, _urls=None):
        return [{"name": "auth_id", "value": "777", "domain": ".onlyfans.com", "path": "/"}]


class _FakeResp:
    def __init__(self, url: str, status: int, data: dict):
        self.url, self.status, self._data = url, status, data

    def json(self):
        return self._data


class _Page:
    def __init__(self):
        self._listeners: dict[str, list] = {}

    def on(self, event, fn):
        self._listeners.setdefault(event, []).append(fn)

    def remove_listener(self, event, fn):
        if event in self._listeners and fn in self._listeners[event]:
            self._listeners[event].remove(fn)

    def goto(self, *_a, **_k):
        resp = _FakeResp("https://onlyfans.com/api2/v2/users/me", 200, {"id": 777, "isAuth": True})
        for fn in list(self._listeners.get("response", ())):
            fn(resp)

    def evaluate(self, script, *_a):
        if "__relayCapture" in script:
            return {"url": "https://onlyfans.com/api2/v2/users/me",
                    "headers": {"user-id": "777", "x-bc": "bc", "x-of-rev": "r",
                                "sign": "1:a:b:2", "time": "1"},
                    "rules": {"static_param": "SP"}}
        return "UA/2"

    def wait_for_timeout(self, _ms):
        return None


def case_capture_binds_before_persist():
    order = []
    restore = _persist_fakes(order)
    try:
        job = _job(proxy=rl.PROXY_CUSTOM, proxy_label="hu-1", nickname="Bella")
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("bind", "hu-1", "777"), ("persist", "777", "Bella"), ("hooks", "777")], order
        assert job.state == rl.STATE_DONE and job.account_id == "777"
        assert job.session_file == "session_T.json"

        order.clear()
        job = _job()
        assert job.proxy == rl.PROXY_INFLOWWW
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("pool", "777"), ("persist", "777", None), ("hooks", "777")], order
        assert job.message == "session captured; the Inflowwww proxy attached for all later traffic", job.message
        assert job.public()["proxy"] == rl.PROXY_INFLOWWW and job.public()["proxy_label"] == ""

        order.clear()
        job = _job(proxy=rl.PROXY_NONE)
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("persist", "777", None), ("hooks", "777")], order
        assert job.message == "session captured; no proxy attached (server IP)", job.message

        order.clear()

        def _bad_bind(label, aid):
            raise KeyError(label)

        proxy_registry.assign_account = _bad_bind
        job = _job(proxy=rl.PROXY_CUSTOM, proxy_label="gone")
        e = _raises(RuntimeError, rl._capture_and_persist, job, _Page(), _Ctx())
        assert str(e) == "proxy binding failed; the session was not saved", e

        def _no_pool(aid):
            raise LookupError("no Inflowwww proxies are set up on this relay")

        proxy_health.assign_pool = _no_pool
        e = _raises(RuntimeError, rl._capture_and_persist, _job(), _Page(), _Ctx())
        assert str(e) == "proxy binding failed; the session was not saved", e
        assert order == [], "nothing may be persisted when the bind fails"
    finally:
        restore()


def case_defaulted_pool_keeps_existing_binding():
    proxy_registry.upsert({"label": "keep-1", "host": "203.0.113.21", "port": 12323})
    proxy_registry.assign_account("keep-1", "777")
    order = []
    restore = _persist_fakes(order)
    try:
        job = _job(proxy_defaulted=True)
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("persist", "777", None), ("hooks", "777")], order
        assert job.public()["proxy"] == rl.PROXY_CUSTOM and job.public()["proxy_label"] == "keep-1", job.public()
        assert job.message == "session captured; proxy keep-1 attached for all later traffic", job.message

        order.clear()
        job = _job(proxy=rl.PROXY_INFLOWWW, proxy_defaulted=False)
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("pool", "777"), ("persist", "777", None), ("hooks", "777")], order

        order.clear()
        job = _job(proxy=rl.PROXY_NONE, proxy_defaulted=True)
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("persist", "777", None), ("hooks", "777")], order
        assert job.public()["proxy"] == rl.PROXY_CUSTOM and job.public()["proxy_label"] == "keep-1", job.public()

        order.clear()
        job = _job(proxy=rl.PROXY_NONE, proxy_defaulted=False)
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("persist", "777", None), ("hooks", "777")], order
        assert job.public()["proxy"] == rl.PROXY_NONE, job.public()
    finally:
        restore()
        proxy_registry.unbind_account("keep-1", "777")

    orig_get = proxy_registry.get_for_account
    proxy_registry.get_for_account = lambda aid: {"label": "infloww-0000aaaa", "pool": True}
    order = []
    restore = _persist_fakes(order)
    try:
        job = _job(proxy_defaulted=True)
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("pool", "777"), ("persist", "777", None), ("hooks", "777")], order
        assert job.public()["proxy"] == rl.PROXY_INFLOWWW and job.public()["proxy_label"] == ""
    finally:
        restore()
        proxy_registry.get_for_account = orig_get

    assert proxy_registry.get_for_account("777") is None
    order = []
    restore = _persist_fakes(order)
    try:
        job = _job(proxy_defaulted=True)
        rl._capture_and_persist(job, _Page(), _Ctx())
        assert order == [("pool", "777"), ("persist", "777", None), ("hooks", "777")], order
    finally:
        restore()



class _Field:

    def __init__(self, log, name, *, visible=True, appears=True, swallow=0):
        self.log, self.name, self.visible, self.appears = log, name, visible, appears
        self.swallow, self.value = swallow, ""

    @property
    def first(self):
        return self

    def wait_for(self, state="visible", timeout=None):
        self.log.append(("wait", self.name, timeout))
        if not self.appears:
            raise Exception(f"Timeout {timeout}ms exceeded waiting for {self.name}")

    def is_visible(self):
        return self.visible and self.appears

    def click(self, timeout=None):
        self.log.append(("click", self.name))

    def fill(self, value, timeout=None):
        if value:
            self.log.append(("fill", self.name))
        if self.swallow > 0 and value:
            self.swallow -= 1
            return
        self.value = value

    def press_sequentially(self, value, delay=None, timeout=None):
        self.log.append(("type", self.name))
        if self.swallow > 0:
            self.swallow -= 1
            return
        self.value = value

    def input_value(self, timeout=None):
        return self.value

    def press(self, key, timeout=None):
        self.log.append(("press", self.name, key))


class _FormPage:
    def __init__(self, **email_kw):
        self.log = []
        self._listeners: dict[str, list] = {}
        self.fields = {
            ofl._EMAIL_FIELD: _Field(self.log, "email", **email_kw),
            ofl._PASSWORD_FIELD: _Field(self.log, "password"),
            ofl._SUBMIT_BUTTON: _Field(self.log, "submit"),
            ofl._COOKIE_ONLY_NECESSARY: _Field(self.log, "only-necessary-cookies"),
        }

    def on(self, event, fn):
        self._listeners.setdefault(event, []).append(fn)

    def remove_listener(self, event, fn):
        if event in self._listeners and fn in self._listeners[event]:
            self._listeners[event].remove(fn)

    def _emit(self, event, payload):
        for fn in list(self._listeners.get(event, ())):
            fn(payload)

    def locator(self, sel):
        return self.fields[sel]

    def goto(self, *_a, **_k):
        return None

    frames: list = []

    def evaluate(self, *_a):
        return False


class _Frame:

    def __init__(self, url, *, parent=None, visible=True, detached=False):
        self.url, self.parent_frame, self.visible, self.detached = url, parent, visible, detached
        self.handles = []

    def frame_element(self):
        if self.detached:
            raise Exception("Frame was detached")
        el = _Field([], "iframe", visible=self.visible)
        el.disposed = False
        el.dispose = lambda: setattr(el, "disposed", True)
        self.handles.append(el)
        return el


def case_form_waited_filled_verified():
    page = _FormPage()
    rl._type_credentials(page, "a@b.com", OF_PW, ofl)
    assert page.log == [
        ("wait", "email", rl.FORM_WAIT_S * 1000),
        ("click", "only-necessary-cookies"),
        ("fill", "email"), ("fill", "password"),
        ("click", "submit"),
    ], page.log
    assert page.fields[ofl._EMAIL_FIELD].value == "a@b.com"
    assert page.fields[ofl._PASSWORD_FIELD].value == OF_PW
    page = _FormPage()
    page.fields[ofl._COOKIE_ONLY_NECESSARY].visible = False
    ofl.fill_login_form(page, "a@b.com", OF_PW)
    assert ("click", "only-necessary-cookies") not in page.log, page.log


def case_swallowed_fill_is_retyped():
    page = _FormPage(swallow=1)
    ofl.fill_login_form(page, "a@b.com", OF_PW)
    assert page.fields[ofl._EMAIL_FIELD].value == "a@b.com"
    assert [e for e in page.log if e[1] == "email"][-1] == ("type", "email"), page.log


def case_form_never_appears_fails_fast():
    _set_env()
    _NAV_ERRORS.clear()
    calls, urlopen = _fake_browserbase()
    page = _FormPage(appears=False)
    orig = _FakeBrowserCtx.__init__

    def _ctx_init(self, cdp_url):
        self.pages = [page]

    _FakeBrowserCtx.__init__ = _ctx_init
    job = _job()
    t0 = time.monotonic()
    try:
        _with_fakes(urlopen, lambda: rl._run_login(job, OF_PW))
    finally:
        _FakeBrowserCtx.__init__ = orig
    assert time.monotonic() - t0 < 5, "must fail fast, not wait out the job window"
    assert job.state == rl.STATE_ERROR, (job.state, job.error)
    assert "the OnlyFans login form did not appear" in job.error, job.error
    assert OF_PW not in job.error
    assert not [e for e in page.log if e[0] in ("fill", "type", "click")], page.log
    assert any(b and b.get("status") == "REQUEST_RELEASE" for _m, _u, b in calls)


def case_field_never_takes_value_fails():
    page = _FormPage(swallow=99)
    e = _raises(rl.LoginFormError, ofl.fill_login_form, page, "a@b.com", OF_PW)
    assert "email field" in str(e) and "a@b.com" not in str(e), e
    attempts = [x for x in page.log if x[1] == "email" and x[0] in ("fill", "type")]
    assert len(attempts) == rl.FILL_ATTEMPTS, page.log
    assert not [x for x in page.log if x[1] in ("password", "submit")], page.log


def case_live_server_is_the_serving_module():
    import sys
    import types
    import server
    assert rl.live_server() is server
    served = types.ModuleType("service.server")
    served.post_bootstrap_hooks = lambda aid: None
    sys.modules["service.server"] = served
    try:
        assert rl.live_server() is served
    finally:
        sys.modules.pop("service.server", None)


def case_api_proxy_choice():
    import remote_login_api
    proxy_registry.upsert({"label": "mine-1", "host": "203.0.113.11", "port": 12323})
    proxy_registry.upsert({"label": "theirs-1", "host": "203.0.113.12", "port": 12323, "user_id": "u-other"})
    seen = []
    orig = (rl.start_login, proxy_registry.pool_entries)
    rl.start_login = lambda **kw: seen.append(kw) or _job(proxy=kw["proxy"], proxy_label=kw["proxy_label"])
    base = {"email": "a@b.c", "password": OF_PW, "backend": "browserbase"}
    start = lambda **kw: client.post("/admin/login/remote/start", json={**base, **kw})
    try:
        proxy_registry.pool_entries = lambda: [{"label": "infloww-0000aaaa", "pool": True}]
        r = start()
        assert r.status_code == 200, r.text
        assert seen[-1]["proxy"] == rl.PROXY_INFLOWWW and seen[-1]["proxy_label"] == "", seen[-1]
        assert seen[-1]["proxy_defaulted"] is True, "no choice sent: the relay's default"
        assert r.json()["proxy"] == rl.PROXY_INFLOWWW and r.json()["proxy_label"] == ""
        assert start(proxy="infloww").status_code == 200 and seen[-1]["proxy_defaulted"] is False
        assert start(proxy="none").status_code == 200 and seen[-1]["proxy"] == rl.PROXY_NONE
        assert seen[-1]["proxy_defaulted"] is False
        r = start(proxy_label="mine-1")
        assert r.status_code == 200 and seen[-1]["proxy"] == rl.PROXY_CUSTOM, r.text
        assert seen[-1]["proxy_label"] == "mine-1" and seen[-1]["proxy_defaulted"] is False

        proxy_registry.pool_entries = lambda: []
        assert start().status_code == 200 and seen[-1]["proxy"] == rl.PROXY_NONE, "no pool: the flow's default is none"
        r = start(proxy="infloww")
        assert r.status_code == 409 and "Inflowwww" in r.text, r.text
        n = len(seen)
        assert start(proxy="custom").status_code == 400
        assert start(proxy="bogus").status_code == 400
        assert start(proxy="custom", proxy_label="missing").status_code == 404
        real_user = remote_login_api.remote_login.live_server()._get_request_user
        remote_login_api.remote_login.live_server()._get_request_user = lambda: type("U", (), {"id": "u-me", "account_ids": frozenset()})()
        try:
            assert start(proxy="custom", proxy_label="theirs-1").status_code == 404
        finally:
            remote_login_api.remote_login.live_server()._get_request_user = real_user
        assert len(seen) == n, "no job may start on a refused proxy"
    finally:
        rl.start_login, proxy_registry.pool_entries = orig
        rl._jobs.clear()


def case_api_relink_requires_account_grant():
    from types import SimpleNamespace
    from unittest.mock import patch
    import accounts
    import httpx
    import remote_login_api

    user = SimpleNamespace(id="u-me", account_ids=frozenset({"123456", "777777"}))
    label = "relink-proxy"
    proxy_registry.upsert({"label": label, "host": "relink.invalid", "port": 12323, "user_id": user.id})
    proxy_registry.assign_account(label, "123456")
    body = {"email": "a@b.c", "password": OF_PW, "backend": "browserbase", "proxy_label": label}
    registry = _TMP / "relink"
    for aid in ("123456", "654321", "777777"):
        (registry / aid).mkdir(parents=True)
    env = {"OI_CELL_ROLE": "data", "OI_ACCOUNTS": "onlyfans:123456,onlyfans:654321,onlyfans:777777",
           "OI_CELL_CONTROL_URL": "http://control.cells.test"}
    for mode in ("", "test-placement"):
        with patch.dict(os.environ, {**env, "OI_CELL_MAP": mode}), patch.object(auth, "get_request_user", return_value=user), \
                patch.object(accounts, "ACCOUNTS_DIR", registry), \
                patch.object(httpx, "post", return_value=httpx.Response(200, json={})) as reserve, \
                patch.object(remote_login_api, "_require_playwright"), \
                patch.object(rl, "start_login", return_value=_job()) as start:
            r = client.post("/admin/login/remote/start", json={**body, "expected_account_id": "654321"})
            assert r.status_code == 403, r.text
            assert not reserve.called and not start.called
            if mode:
                r = client.post("/admin/login/remote/start", json=body, headers={"X-Account-Id": "654321"})
                assert r.status_code == 403 and not reserve.called and not start.called
            r = client.post("/admin/login/remote/start", json={**body, "expected_account_id": "123456"})
            assert r.status_code == 200 and start.call_args.kwargs["expected_account_id"] == "123456", r.text
            assert start.call_args.kwargs["proxy_label"] == label
            assert reserve.call_count == int(bool(mode))
            if mode:
                r = client.post("/admin/login/remote/start", json={
                    **body, "expected_account_id": "123456", "proxy": "none", "proxy_label": "",
                })
                assert r.status_code == 200 and start.call_args.kwargs["proxy"] == rl.PROXY_NONE, r.text
                assert start.call_count == 2
                r = client.post("/admin/login/remote/start", json={
                    **body, "expected_account_id": "777777", "proxy": "none", "proxy_label": "",
                })
                assert r.status_code == 409 and r.json()["detail"] == "proxy_binding_required", r.text
                assert start.call_count == 2
            else:
                r = client.post("/admin/login/remote/start", json={
                    **body, "expected_account_id": "123456", "proxy": "none", "proxy_label": "",
                })
                assert r.status_code == 200 and start.call_args.kwargs["proxy"] == rl.PROXY_NONE, r.text
                assert reserve.call_count == 0


def _relink_header_without_grant(mode, existing):
    from types import SimpleNamespace
    from unittest.mock import patch
    import accounts
    import httpx
    import remote_login_api

    user = SimpleNamespace(id="u-me", account_ids=frozenset())
    aid = "654322"
    body = {"email": "a@b.c", "password": OF_PW, "backend": "browserbase", "proxy": "none"}
    env = {"OI_CELL_MAP": mode, "OI_CELL_ROLE": "data", "OI_ACCOUNTS": f"onlyfans:{aid}",
           "OI_CELL_CONTROL_URL": "http://control.cells.test"}
    with patch.dict(os.environ, env), patch.object(auth, "get_request_user", return_value=user), \
            patch.object(accounts, "is_account", return_value=existing) as lookup, \
            patch.object(httpx, "post", return_value=httpx.Response(200, json={})) as reserve, \
            patch.object(remote_login_api, "_require_playwright"), \
            patch.object(rl, "start_login", return_value=_job()) as start:
        response = client.post("/admin/login/remote/start", json=body, headers={"X-Account-Id": aid})
        assert response.status_code == (403 if mode else 200), response.text
        assert not lookup.called and not reserve.called
        if mode:
            assert not start.called
        else:
            assert start.call_args.kwargs["expected_account_id"] is None


def case_cell_relink_requires_grant_without_local_directory():
    _relink_header_without_grant("test-placement", False)


def case_single_relay_ignores_account_header():
    _relink_header_without_grant("", True)


def case_api_gates():
    proxy_registry.upsert({"label": "hu-1", "host": "203.0.113.10", "port": 12323,
                           "username": "puser", "password": PROXY_PW})
    base = {"email": "a@b.c", "password": OF_PW, "proxy_label": "hu-1"}
    r = client.post("/admin/login/remote/start", json={"email": "a@b.c", "proxy_label": 7})
    assert r.status_code in (400, 422) and OF_PW not in r.text, r.text
    r = client.post("/admin/login/remote/start", json={"email": "a@b.c", "password": ""})
    assert r.status_code == 400, r.text
    r = client.post("/admin/login/remote/start", json={**base, "backend": "nope"})
    assert r.status_code == 400, r.text
    r = client.post("/admin/login/remote/start", json=base)
    assert r.status_code == 501, r.text
    r = client.post("/admin/login/remote/start", json={**base, "proxy_label": "missing",
                                                       "backend": "browserbase"})
    assert r.status_code == 404, r.text
    _set_env(key=None, project=None)
    r = client.post("/admin/login/remote/start", json={**base, "backend": "browserbase"})
    assert r.status_code == 503 and "BROWSERBASE_API_KEY" in r.text, r.text
    assert OF_PW not in r.text and PROXY_PW not in r.text

    assert client.get("/admin/login/remote/nope").status_code == 404
    j = _job(principal="someone-else")
    rl._jobs[j.id] = j
    try:
        assert client.get(f"/admin/login/remote/{j.id}").status_code == 403
        assert client.post(f"/admin/login/remote/{j.id}/cancel").status_code == 403
        mine = _job(principal=None)
        rl._jobs[mine.id] = mine
        r = client.get(f"/admin/login/remote/{mine.id}")
        assert r.status_code == 200 and r.json()["id"] == mine.id
        assert client.post(f"/admin/login/remote/{mine.id}/cancel").status_code == 200
        assert mine._cancel.is_set()
    finally:
        rl._jobs.clear()

    assert any("/admin/login/remote/start".startswith(p) for p in employees._AUDIT_SKIP_PREFIXES)
    assert any("/admin/login/remote/start".startswith(p) for p in chatters._CHATTER_BLOCKED_ADMIN_PREFIXES)
    assert auth.get_request_user() is None



GOOD_OTP = "246810"


class _OtpField(_Field):

    def __init__(self, page):
        super().__init__(page.log, "otp")
        self.page = page

    def is_visible(self):
        return self.page.on_prompt()

    def locator(self, sel):
        if sel == "xpath=ancestor::form":
            return self
        assert sel == ofl.OTP_SUBMIT_BUTTON, sel
        return _OtpVerify(self)

    def press(self, key, timeout=None):
        super().press(key, timeout)
        if key == "Enter":
            self.send()

    def send(self):
        self.page.otp_tries.append(self.value)
        if self.value == GOOD_OTP:
            self.page.signed_in = True


class _OtpVerify(_Field):

    def __init__(self, otp_field):
        super().__init__(otp_field.log, "otp-form-submit")
        self.otp_field = otp_field

    def count(self):
        return 1

    def click(self, timeout=None):
        super().click(timeout)
        self.otp_field.send()


class _OtpPage(_FormPage):

    def __init__(self):
        super().__init__()
        self.signed_in = False
        self.otp_tries = []
        self.fields[ofl.OTP_FIELD] = _OtpField(self)

    hide_prompt = False

    def on_prompt(self):
        return ("click", "submit") in self.log and not self.signed_in and not self.hide_prompt

    def goto(self, *_a, **_k):
        if self.signed_in:
            self._emit("response", _FakeResp("https://onlyfans.com/api2/v2/users/me", 200, {"id": 777, "isAuth": True}))

    def cookies(self, _urls=None):
        return [{"name": "auth_id", "value": "777", "domain": ".onlyfans.com", "path": "/"}] if self.signed_in else []

    def evaluate(self, script, *_a):
        if "__relayCapture" in script:
            return _Page().evaluate(script)
        return "UA/2" if "userAgent" in script else False

    def wait_for_timeout(self, _ms):
        time.sleep(0.01)


class _LogTap(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _otp_login(steps, page=None):
    _set_env()
    _NAV_ERRORS.clear()
    calls, urlopen = _fake_browserbase()
    page, order, statuses = page or _OtpPage(), [], []
    restore = _persist_fakes(order)
    orig_init = _FakeBrowserCtx.__init__

    def _ctx_init(self, cdp_url):
        self.pages = [page]
        self.cookies = page.cookies

    tap = _LogTap()
    logging.getLogger().addHandler(tap)
    _FakeBrowserCtx.__init__ = _ctx_init

    def _run():
        r = client.post("/admin/login/remote/start", json={
            "email": "otp@x.com", "password": OF_PW, "backend": "browserbase", "proxy": "none"})
        assert r.status_code == 200, r.text
        job = rl.get_job(r.json()["id"])
        try:
            _until(lambda: job.state == rl.STATE_OTP)
            statuses.append(client.get(f"/admin/login/remote/{job.id}").json())
            steps(job.id, page, statuses)
            _until(job.is_terminal)
        finally:
            if not job.is_terminal():
                rl.cancel(job)
                _until(job.is_terminal)
        statuses.append(job.public())
        return job

    try:
        job = _with_fakes(urlopen, _run)
    finally:
        _FakeBrowserCtx.__init__ = orig_init
        logging.getLogger().removeHandler(tap)
        restore()
    return job, page, tap.lines, statuses


def _until(cond, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def case_otp_code_signs_in():
    def _steps(jid, page, statuses):
        assert statuses[-1]["state"] == rl.STATE_OTP and statuses[-1]["message"] == OTP_ASK, statuses[-1]
        r = client.post(f"/admin/login/remote/{jid}/otp", json={"code": f" {GOOD_OTP[:3]} {GOOD_OTP[3:]} "})
        assert r.status_code == 200, r.text
        statuses.append(r.json())

    job, page, lines, statuses = _otp_login(_steps)
    assert job.state == rl.STATE_DONE, (job.state, job.error)
    assert job.account_id == "777"
    otp = [e for e in page.log if e[1].startswith("otp")]
    assert otp == [("fill", "otp"), ("click", "otp-form-submit")], page.log
    assert page.otp_tries == [GOOD_OTP]
    blob = json.dumps(statuses) + "\n".join(lines)
    assert GOOD_OTP not in blob and OF_PW not in blob, "the code / password leaked into a status or log line"
    assert GOOD_OTP not in repr(vars(job)), "the finished job still holds the code"


def case_otp_wrong_code_retries():
    orig = rl.OTP_VERIFY_S
    rl.OTP_VERIFY_S = 0.3

    def _steps(jid, page, statuses):
        job = rl.get_job(jid)
        r = client.post(f"/admin/login/remote/{jid}/otp", json={"code": "000000"})
        assert r.status_code == 200 and r.json()["message"] == rl.OTP_CHECKING, r.text
        r = client.post(f"/admin/login/remote/{jid}/otp", json={"code": "111111"})
        assert r.status_code == 409 and "already being checked" in r.text and "111111" not in r.text, r.text
        _until(lambda: job.message == OTP_REJECTED)
        statuses.append(client.get(f"/admin/login/remote/{jid}").json())
        assert statuses[-1]["state"] == rl.STATE_OTP, statuses[-1]
        assert not page.signed_in
        r = client.post(f"/admin/login/remote/{jid}/otp", json={"code": GOOD_OTP})
        assert r.status_code == 200, r.text

    try:
        job, page, lines, statuses = _otp_login(_steps)
    finally:
        rl.OTP_VERIFY_S = orig
    assert job.state == rl.STATE_DONE, (job.state, job.error)
    assert page.otp_tries == ["000000", GOOD_OTP], page.otp_tries
    assert any(s["message"] == OTP_REJECTED and s["state"] == rl.STATE_OTP for s in statuses), statuses
    blob = json.dumps(statuses) + "\n".join(lines)
    assert "000000" not in blob and GOOD_OTP not in blob


def case_otp_prompt_back_within_verify_window():
    main = _Frame("https://onlyfans.com/")
    for gap_captcha in (False, True):
        seen = []

        def _steps(jid, page, statuses):
            job = rl.get_job(jid)
            assert client.post(f"/admin/login/remote/{jid}/otp", json={"code": "000000"}).status_code == 200
            _until(lambda: page.otp_tries == ["000000"])
            page.hide_prompt = True
            if gap_captcha:
                page.frames = [main, _Frame("https://www.google.com/recaptcha/api2/anchor?k=x", parent=main)]
            _until(lambda: job.state == (STATE_CHALLENGE if gap_captcha else rl.STATE_TYPING))
            seen.append(job.public())
            page.hide_prompt = False
            _until(lambda: job.state == rl.STATE_OTP, timeout=3)
            seen.append(job.public())
            assert client.post(f"/admin/login/remote/{jid}/otp", json={"code": GOOD_OTP}).status_code == 200

        job, page, lines, statuses = _otp_login(_steps)
        assert seen[0]["state"] == (STATE_CHALLENGE if gap_captcha else rl.STATE_TYPING), seen
        assert seen[1]["state"] == rl.STATE_OTP and seen[1]["message"] == OTP_REJECTED, (gap_captcha, seen)
        assert job.state == rl.STATE_DONE and page.otp_tries == ["000000", GOOD_OTP], (job.state, page.otp_tries)


class _OtpFormField(_Field):

    def __init__(self, log, *, swallow=0, press_fails=False, on_fill=None, button=True, submits_itself=False,
                 click_fails=False, on_click=None):
        super().__init__(log, "otp", swallow=swallow)
        self.press_fails, self.on_fill, self.timeouts = press_fails, on_fill, []
        self.button, self.submits_itself, self.click_fails = button, submits_itself, click_fails
        self.on_click = on_click

    def fill(self, value, timeout=None):
        self.timeouts.append(timeout)
        super().fill(value, timeout)
        if self.submits_itself:
            self.visible = False
        if self.on_fill:
            self.on_fill()

    def input_value(self, timeout=None):
        self.timeouts.append(timeout)
        if not self.visible:
            raise Exception(f"Timeout {timeout}ms exceeded")
        return self.value

    def press(self, key, timeout=None):
        self.timeouts.append(timeout)
        super().press(key, timeout)
        if self.press_fails:
            raise Exception("Timeout exceeded")

    def locator(self, sel):
        self.log.append(("locator", sel))
        if sel.startswith("xpath="):
            return self
        btn = _Field(self.log, "otp-form-submit")
        btn.count = lambda: 1 if self.button else 0
        if self.click_fails:
            def _click(timeout=None):
                self.log.append(("click", "otp-form-submit"))
                if self.on_click:
                    self.on_click()
                raise Exception(f"Timeout {timeout}ms exceeded")
            btn.click = _click
        return btn


def case_enter_otp_one_attempt_cancel_and_form_scope():
    def page_with(field):
        page = _FormPage()
        field.log = page.log
        page.fields[ofl.OTP_FIELD] = field
        return page

    job = _job(state=rl.STATE_OTP, expires_at=time.time() + 600)
    field = _OtpFormField([], swallow=1)
    page = page_with(field)
    assert rl._enter_otp(job, page, GOOD_OTP) is False
    assert page.log == [("fill", "otp")], page.log
    assert set(field.timeouts) == {rl.OTP_STEP_TIMEOUT_MS}, field.timeouts
    assert ofl.OTP_SUBMIT_BUTTON.endswith(":visible"), ofl.OTP_SUBMIT_BUTTON
    field = _OtpFormField([])
    page = page_with(field)
    assert rl._enter_otp(job, page, GOOD_OTP) is True
    assert page.log == [("fill", "otp"), ("locator", "xpath=ancestor::form"), ("locator", ofl.OTP_SUBMIT_BUTTON),
                        ("click", "otp-form-submit")], page.log
    assert ("click", "submit") not in page.log
    field = _OtpFormField([], button=False)
    page = page_with(field)
    assert rl._enter_otp(job, page, GOOD_OTP) is True
    assert page.log == [("fill", "otp"), ("locator", "xpath=ancestor::form"), ("locator", ofl.OTP_SUBMIT_BUTTON),
                        ("press", "otp", "Enter")], page.log
    assert ("click", "submit") not in page.log
    field = _OtpFormField([], click_fails=True)
    page = page_with(field)
    assert rl._enter_otp(job, page, GOOD_OTP) is True
    assert page.log[-2:] == [("click", "otp-form-submit"), ("press", "otp", "Enter")], page.log
    cjob = _job(state=rl.STATE_OTP, expires_at=time.time() + 600)
    field = _OtpFormField([], click_fails=True, on_click=cjob._cancel.set)
    page = page_with(field)
    assert isinstance(_raises(rl._Cancelled, rl._enter_otp, cjob, page, GOOD_OTP), rl._Cancelled)
    assert ("press", "otp", "Enter") not in page.log, page.log
    field = _OtpFormField([], click_fails=True, press_fails=True)
    page = page_with(field)
    assert rl._enter_otp(job, page, GOOD_OTP) is False
    field = _OtpFormField([], submits_itself=True)
    page = page_with(field)
    assert rl._enter_otp(job, page, GOOD_OTP) is True
    assert page.log == [("fill", "otp")], page.log
    field = _OtpFormField([], on_fill=job._cancel.set)
    page = page_with(field)
    assert isinstance(_raises(rl._Cancelled, rl._enter_otp, job, page, GOOD_OTP), rl._Cancelled)
    assert page.log == [("fill", "otp")], page.log


_MOVED = ("https://phish.example/", "https://login.onlyfans.com/", "https://onlyfans.com.phish.example/",
          "http://onlyfans.com/", "https://onlyfans.com:8443/", "about:blank")


def case_otp_page_moved_before_typing_ends_the_job():
    for moved in _MOVED:
        page = _OtpPage()
        page.url = ofl.HOME

        def _steps(jid, page, statuses):
            page.url = moved
            assert client.post(f"/admin/login/remote/{jid}/otp", json={"code": GOOD_OTP}).status_code == 200

        job, page, lines, statuses = _otp_login(_steps, page)
        assert not [e for e in page.log if e[1].startswith("otp")], (moved, page.log)
        assert page.otp_tries == [] and page.fields[ofl.OTP_FIELD].value == "", moved
        assert job.state == rl.STATE_ERROR, (moved, job.state)
        assert "refused to enter credentials outside OnlyFans" in job.error, (moved, job.error)
        assert GOOD_OTP not in json.dumps(statuses) + "\n".join(lines), moved


def case_otp_page_moved_after_typing_is_not_submitted():
    for moved in _MOVED:
        for kw, sent in (({"on_fill": True}, []), ({"on_click": True, "click_fails": True}, ["click"])):
            page = _FormPage()
            page.url = ofl.HOME

            def _move():
                page.url = moved

            field = _OtpFormField(page.log, **{k: _move if k.startswith("on_") else v for k, v in kw.items()})
            page.fields[ofl.OTP_FIELD] = field
            err = _raises(rl.LoginFormError, rl._enter_otp, _job(state=rl.STATE_OTP), page, GOOD_OTP)
            assert err.kind == "untrusted_origin", (moved, err.kind)
            assert [e[0] for e in page.log if e[0] in ("click", "press")] == sent, (moved, page.log)


def case_otp_page_moved_while_finding_the_button_is_not_clicked():
    page = _FormPage()
    page.url = ofl.HOME
    field = _OtpFormField(page.log)
    find = field.locator

    def _locator(sel):
        found = find(sel)
        if not sel.startswith("xpath="):
            def _count():
                page.url = "https://phish.example/"
                return 1
            found.count = _count
        return found

    field.locator = _locator
    page.fields[ofl.OTP_FIELD] = field
    err = _raises(rl.LoginFormError, rl._enter_otp, _job(state=rl.STATE_OTP), page, GOOD_OTP)
    assert err.kind == "untrusted_origin", err.kind
    assert not [e for e in page.log if e[0] in ("click", "press")], page.log


def case_otp_waiting_on_a_moved_page_without_a_prompt_ends_the_job():
    for url, code, refused in (*((m, GOOD_OTP, True) for m in _MOVED), (ofl.HOME, GOOD_OTP, False),
                               ("https://phish.example/", None, False)):
        page = _OtpPage()
        page.url = url
        job = _job(state=rl.STATE_OTP)
        job._otp_code = code
        if refused:
            assert _raises(rl.LoginFormError, rl._poll, job, page, page).kind == "untrusted_origin", url
        else:
            assert rl._poll(job, page, page).otp is False, url


def case_otp_typed_on_each_sites_own_page():
    for platform, host in (("onlyfans", "onlyfans.com"), ("fansly", "fansly.com"), ("privacy", "privacy.com.br")):
        job = _job(platform=platform, state=rl.STATE_OTP)
        for url in (job.login.HOME, f"https://{host}/", f"https://www.{host}/", f"https://{host}:443/x?y=1"):
            page = _FormPage()
            page.url = url
            page.fields[job.login.OTP_FIELD] = _OtpFormField(page.log)
            assert rl._enter_otp(job, page, GOOD_OTP) is True, url
            assert ("fill", "otp") in page.log and ("click", "otp-form-submit") in page.log, (url, page.log)
        for url in (f"http://{host}/", f"https://{host}:8443/", "https://phish.example/"):
            page = _FormPage()
            page.url = url
            assert not rl.trusted_origin(page, job.login), url


def case_challenge_only_visible():
    page = _FormPage()
    main = _Frame("https://onlyfans.com/")
    hidden = _Frame("https://www.google.com/recaptcha/api2/bframe?k=x", parent=main, visible=False)
    page.frames = [main, hidden]
    assert rl.detect_challenge(page) is False, "a hidden reCAPTCHA frame is no challenge"
    page.frames = [main, _Frame("https://www.google.com/recaptcha/api2/anchor?k=x", parent=main)]
    assert rl.detect_challenge(page) is True, "a visible reCAPTCHA frame is a challenge"
    page.frames = [main, _Frame("https://www.google.com/recaptcha/api2/anchor?k=x&size=invisible", parent=main)]
    assert rl.detect_challenge(page) is False, "the silent reCAPTCHA badge asks nobody anything"
    page.frames.append(_Frame("https://www.google.com/recaptcha/api2/bframe?k=x", parent=main))
    assert rl.detect_challenge(page) is True, "the badge's picture challenge is one"
    page.frames = [main, _Frame("https://www.google.com/recaptcha/enterprise/anchor?k=x&size=invisible", parent=main)]
    assert rl.detect_challenge(page) is False, "reCAPTCHA Enterprise shows the same badge"
    for url in ("https://newassets.hcaptcha.com/captcha/v1/x/static/hcaptcha.html#frame=challenge&size=invisible",
                "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/g/turnstile/if/x?size=invisible",
                "https://www.google.com/recaptcha/api2/bframe?k=x&size=invisible",
                "https://evil.example/recaptcha/api2/anchor?size=invisible"):
        page.frames = [main, _Frame(url, parent=main)]
        assert rl.detect_challenge(page) is True, url
    page.frames = [main, hidden, _Frame("https://challenges.cloudflare.com/cdn-cgi/x", parent=hidden)]
    assert rl.detect_challenge(page) is False, "a frame inside a hidden frame is not on screen"
    page.frames = [main, _Frame("https://js.hcaptcha.com/x", parent=main, detached=True)]
    assert rl.detect_challenge(page) is False, "a detached frame is not on screen"
    page.frames = [_Frame("https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x")]
    assert rl.detect_challenge(page) is True, "the page itself on a challenge URL is a challenge"
    handles = [h for f in (main, hidden) for h in f.handles]
    assert handles and all(h.disposed for h in handles), [h.disposed for h in handles]


def case_otp_prompt_beside_a_captcha_frame():
    main = _Frame("https://onlyfans.com/")
    for frame in (_Frame("https://www.google.com/recaptcha/api2/bframe?k=x", parent=main, visible=False),
                  _Frame("https://www.google.com/recaptcha/api2/anchor?k=x&size=invisible", parent=main)):
        page = _OtpPage()
        page.frames = [main, frame]

        def _steps(jid, _page, statuses):
            assert statuses[-1]["state"] == rl.STATE_OTP and statuses[-1]["message"] == OTP_ASK, statuses[-1]
            r = client.post(f"/admin/login/remote/{jid}/otp", json={"code": GOOD_OTP})
            assert r.status_code == 200, r.text

        job, page, _lines, _statuses = _otp_login(_steps, page)
        assert job.state == rl.STATE_DONE and page.otp_tries == [GOOD_OTP], (frame.visible, job.state, job.error)


def case_otp_every_code_scrubbed_then_forgotten():
    from contextlib import contextmanager

    @contextmanager
    def _backend(_job):
        yield None, None

    first, second = "111111", "222222"

    def _body(_page, _ctx):
        raise RuntimeError(f'Locator.fill: fill("{first}") then fill("{second}")')

    job = _job(state=rl.STATE_OTP)
    job.submit_otp(first)
    assert job.take_otp() == first
    job.otp_retry(OTP_REJECTED)
    job.submit_otp(second)
    assert job.take_otp() == second
    tap = _LogTap()
    logging.getLogger().addHandler(tap)
    orig = rl._browserbase_backend
    rl._browserbase_backend = _backend
    try:
        rl._serve(job, secrets=(OF_PW,), body=_body)
    finally:
        rl._browserbase_backend = orig
        logging.getLogger().removeHandler(tap)
    blob = json.dumps(job.public()) + "\n".join(tap.lines)
    assert job.state == rl.STATE_ERROR and job.error.count("***") == 2, job.error
    assert first not in blob and second not in blob, "an earlier code reached the job error or a log line"
    held = repr(vars(job))
    assert first not in held and second not in held, "the finished job still holds a code"


def case_api_otp_expired_job_is_404():
    otp = lambda jid: client.post(f"/admin/login/remote/{jid}/otp", json={"code": GOOD_OTP})
    gone = client.get("/admin/login/remote/nope").json()
    now = time.time()
    try:
        for exp in (now + rl.CAPTURE_RESERVE_S - 1, now - 30):
            j = _job(principal=None, state=rl.STATE_OTP, expires_at=exp)
            rl._jobs[j.id] = j
            r = otp(j.id)
            assert r.status_code == 404 and r.json() == gone, (exp - now, r.status_code, r.text)
            assert j._otp_code is None and not j._otp_busy and j.message != rl.OTP_CHECKING
        j = _job(principal=None, state=rl.STATE_OTP, expires_at=now + rl.CAPTURE_RESERVE_S + 30)
        rl._jobs[j.id] = j
        assert otp(j.id).status_code == 200, "a job inside its window takes the code"
        import threading
        j = _job(principal=None, state=rl.STATE_OTP, expires_at=time.time() + rl.CAPTURE_RESERVE_S + 30)
        out = []

        def _submit():
            try:
                j.submit_otp(GOOD_OTP)
                out.append("taken")
            except rl.RemoteLoginExpired:
                out.append("expired")

        with j._lock:
            t = threading.Thread(target=_submit)
            t.start()
            time.sleep(0.05)
            j.expires_at = time.time() + rl.CAPTURE_RESERVE_S - 1
        t.join(2)
        assert out == ["expired"], out
        assert j._otp_code is None and not j._otp_busy and j.message != rl.OTP_CHECKING
        theirs = _job(principal="someone-else", state=rl.STATE_OTP, expires_at=now - 30)
        rl._jobs[theirs.id] = theirs
        assert otp(theirs.id).status_code == 403, "another principal's job is 403 first"
    finally:
        rl._jobs.clear()


def case_otp_only_a_visible_field():
    page = _FormPage()
    page.fields[ofl.OTP_FIELD] = _Field(page.log, "otp", visible=False)
    page.query_selector = lambda sel: page.fields[ofl.OTP_FIELD]
    assert rl._detect_otp(page, ofl) is False, "a hidden code input is no 2FA prompt"
    page.fields[ofl.OTP_FIELD].visible = True
    assert rl._detect_otp(page, ofl) is True
    del page.fields[ofl.OTP_FIELD]
    assert rl._detect_otp(page, ofl) is False
    parts = ofl.OTP_FIELD.split(", ")
    assert len(parts) == len(ofl._OTP_SELECTORS) and all(p.endswith(":visible") for p in parts), ofl.OTP_FIELD


def case_otp_code_spaces_and_dashes():
    for typed, code in (("123 456", "123456"), ("123-456", "123456"), (" 1234-5678 ", "12345678"),
                        ("12\t34 56", "123456")):
        job = _job(state=rl.STATE_OTP)
        job.submit_otp(typed)
        assert job.take_otp() == code, typed
    mine = _job(principal=None, state=rl.STATE_OTP)
    rl._jobs[mine.id] = mine
    try:
        r = client.post(f"/admin/login/remote/{mine.id}/otp", json={"code": "246-810"})
        assert r.status_code == 200 and mine.take_otp() == GOOD_OTP, r.text
        for bad in ("123.456", "12a-456", "12-34-5", "123_456", "--"):
            fresh = _job(principal=None, state=rl.STATE_OTP)
            rl._jobs[fresh.id] = fresh
            r = client.post(f"/admin/login/remote/{fresh.id}/otp", json={"code": bad})
            assert r.status_code == 400 and bad not in r.text and fresh._otp_code is None, (bad, r.text)
    finally:
        rl._jobs.clear()


def case_scrub_longest_secret_first():
    for secrets in (("123456", "12345678"), ("12345678", "123456")):
        out = rl.scrub("codes 12345678 and 123456", *secrets)
        assert "1234" not in out and "78" not in out, (secrets, out)


def case_otp_scrubbed_from_job_error():
    from contextlib import contextmanager

    @contextmanager
    def _backend(_job):
        yield None, None

    def _body(_page, _ctx):
        raise RuntimeError(f'Locator.fill: Timeout 2000ms exceeded: fill("{GOOD_OTP}")')

    job = _job(state=rl.STATE_OTP)
    job.submit_otp(GOOD_OTP)
    assert job.take_otp() == GOOD_OTP
    tap = _LogTap()
    logging.getLogger().addHandler(tap)
    orig = rl._browserbase_backend
    rl._browserbase_backend = _backend
    try:
        rl._serve(job, secrets=(OF_PW,), body=_body)
    finally:
        rl._browserbase_backend = orig
        logging.getLogger().removeHandler(tap)
    assert job.state == rl.STATE_ERROR and "***" in job.error, job.error
    blob = json.dumps(job.public()) + "\n".join(tap.lines)
    assert GOOD_OTP not in blob, "the code reached the job error or a log line"


def case_api_otp_gates():
    otp = lambda jid, code: client.post(f"/admin/login/remote/{jid}/otp", json={"code": code})
    assert otp("nope", GOOD_OTP).status_code == 404
    theirs = _job(principal="someone-else", state=rl.STATE_OTP)
    typing = _job(principal=None, state=rl.STATE_TYPING)
    mine = _job(principal=None, state=rl.STATE_OTP)
    for j in (theirs, typing, mine):
        rl._jobs[j.id] = j
    try:
        r = otp(theirs.id, GOOD_OTP)
        assert r.status_code == 403 and theirs._otp_code is None, r.text
        r = otp(typing.id, GOOD_OTP)
        assert r.status_code == 409 and typing._otp_code is None, r.text
        for bad in ("", "12345", "123456789", "12a456"):
            r = otp(mine.id, bad)
            assert r.status_code == 400, (bad, r.text)
            assert not bad or bad not in r.text
        assert client.post(f"/admin/login/remote/{mine.id}/otp", json={}).status_code == 400
        for body in ({"code": 123456}, 123456, "123456", ["123456"], {"code": ["123456"]}):
            r = client.post(f"/admin/login/remote/{mine.id}/otp", json=body)
            assert r.status_code == 400 and "123456" not in r.text, (body, r.status_code, r.text)
        r = client.post(f"/admin/login/remote/{mine.id}/otp", content=b'{"code": 123456',
                        headers={"content-type": "application/json"})
        assert r.status_code in (400, 422) and "123456" not in r.text, (r.status_code, r.text)
        assert mine._otp_code is None
        r = otp(mine.id, GOOD_OTP)
        assert r.status_code == 200 and r.json()["state"] == rl.STATE_OTP, r.text
        assert r.json()["message"] == rl.OTP_CHECKING, r.text
        assert GOOD_OTP not in r.text and GOOD_OTP not in client.get(f"/admin/login/remote/{mine.id}").text
        assert GOOD_OTP not in repr(mine)
        r = otp(mine.id, "135791")
        assert r.status_code == 409 and "already being checked" in r.text and "135791" not in r.text, r.text
        assert mine.take_otp() == GOOD_OTP and mine.take_otp() is None
        assert otp(mine.id, "135791").status_code == 409, "still being checked after the worker took it"
        mine.otp_retry(OTP_REJECTED)
        assert otp(mine.id, "135791").status_code == 200
        mine.set_state(rl.STATE_TYPING)
        assert mine._otp_code is None and not mine._otp_busy
        mine.set_state(rl.STATE_OTP, OTP_ASK)
        assert otp(mine.id, GOOD_OTP).status_code == 200
        mine.fail("boom")
        assert mine._otp_code is None and not mine._otp_busy
        assert otp(mine.id, GOOD_OTP).status_code == 409, "a failed job takes no code"
        mine = _job(principal=None, state=rl.STATE_OTP)
        rl._jobs[mine.id] = mine
        mine.set_state(rl.STATE_DONE)
        assert otp(mine.id, GOOD_OTP).status_code == 409, "a finished job takes no code"
    finally:
        rl._jobs.clear()
    assert any("/admin/login/remote/x/otp".startswith(p) for p in employees._AUDIT_SKIP_PREFIXES)


def case_job_start_and_failure_log_lines():
    from contextlib import contextmanager

    @contextmanager
    def _backend(_job):
        yield None, None

    for followup, kind in [
        ([], "challenge"),
        ([rl.decide.Poll(2, otp=True)], "timed_out"),
        ([rl.decide.Poll(2)], "timed_out"),
    ]:
        job = _job()
        tap = _LogTap()
        logging.getLogger().addHandler(tap)
        orig = rl._browserbase_backend, rl._poll, rl.wait
        rl._browserbase_backend = _backend
        polls = iter([rl.decide.Poll(1, challenge=True), *followup, rl.decide.Poll(3, expired=True)])
        rl._poll = lambda *_: next(polls)
        rl.wait = lambda *_: None
        try:
            rl._serve(job, secrets=(OF_PW,), body=lambda page, ctx: rl._drive_until_logged_in(job, page, ctx))
        finally:
            rl._browserbase_backend, rl._poll, rl.wait = orig
            logging.getLogger().removeHandler(tap)
        assert f"remote login {job.id} started platform=onlyfans" in tap.lines, tap.lines
        assert any(f"remote login {job.id} failed platform=onlyfans kind={kind}: " in line
                   and rl.TIMED_OUT in line for line in tap.lines), tap.lines


class _NoCookies:
    def cookies(self, _urls=None):
        return []


class _ReloadPage(_FormPage):

    def __init__(self, *, form_until_reload=True):
        super().__init__(appears=form_until_reload)
        self.gotos = []

    def goto(self, url, **_k):
        self.gotos.append(url)
        self.fields[ofl._EMAIL_FIELD].appears = True


def _retrying(state=rl.STATE_TYPING):
    job = _job(state=state)
    job._retry.set()
    return job


def case_retry_refills_without_reload_when_form_is_up():
    page, job = _ReloadPage(), _retrying()
    rl._retry(job, page, _NoCookies(), OF_PW)
    assert page.gotos == [], page.gotos
    assert page.fields[ofl._PASSWORD_FIELD].value == OF_PW
    assert page.log[-1] == ("click", "submit"), page.log
    assert job.state == rl.STATE_TYPING and not job._retry.is_set()
    assert OF_PW not in job.message


def case_retry_reloads_when_form_is_gone():
    page, job = _ReloadPage(form_until_reload=False), _retrying()
    rl._retry(job, page, _NoCookies(), OF_PW)
    assert page.gotos == [ofl.HOME], page.gotos
    waits = [e[2] for e in page.log if e[0] == "wait"]
    assert waits == [rl.RETRY_PEEK_S * 1000, rl.RETRY_FORM_WAIT_S * 1000], page.log
    assert page.fields[ofl._EMAIL_FIELD].value == "e@x.com" and page.log[-1] == ("click", "submit"), page.log


def case_retry_signed_in_check_or_2fa_up_touches_nothing():
    for ctx, state, otp_up in ((_Ctx(), rl.STATE_TYPING, False), (_NoCookies(), rl.STATE_OTP, False),
                               (_NoCookies(), STATE_CHALLENGE, False), (_NoCookies(), rl.STATE_TYPING, True)):
        page, job = _ReloadPage(), _retrying(state)
        if otp_up:
            page.fields[ofl.OTP_FIELD] = _Field(page.log, "otp")
        rl._retry(job, page, ctx, OF_PW)
        assert page.log == [] and page.gotos == [], (state, otp_up, page.log)
        assert job.state == state and not job._retry.is_set()


def case_retry_never_reloads_over_a_2fa_prompt():
    page, job = _ReloadPage(form_until_reload=False), _retrying()
    otp = _Field(page.log, "otp", visible=False)
    page.fields[ofl.OTP_FIELD] = otp
    orig = ofl.fill_login_form

    def fill(*a, **k):
        otp.visible = True
        return orig(*a, **k)
    ofl.fill_login_form = fill
    try:
        rl._retry(job, page, _NoCookies(), OF_PW)
    finally:
        ofl.fill_login_form = orig
    assert page.gotos == [], page.gotos


def case_retry_and_stop_cut_a_slow_fill_short():
    for flag, exc in (("_retry", rl._Retry), ("_cancel", rl._Cancelled)):
        job = _job()
        getattr(job, flag).set()
        token = rl._CURRENT.set(job)
        try:
            _raises(exc, ofl.fill_login_form, _FormPage(swallow=99), "a@b.com", OF_PW)
        finally:
            rl._CURRENT.reset(token)
    page = _FormPage()
    ofl.fill_login_form(page, "a@b.com", OF_PW)
    assert page.fields[ofl._PASSWORD_FIELD].value == OF_PW


def case_drive_loop_runs_an_asked_retry_on_a_fresh_poll():
    job, calls = _retrying(STATE_CHALLENGE), []
    orig = rl._poll, rl.wait
    polls = iter([rl.decide.Poll(1, challenge=True), rl.decide.Poll(2, uid="777"), rl.decide.Poll(3, uid="777")])

    def poll(*_):
        calls.append("poll")
        return next(polls)
    rl._poll = poll
    rl.wait = lambda *_: calls.append("wait")
    try:
        uid = rl._drive_until_logged_in(job, None, None, retry=lambda: calls.append(("retry", job.state, job.take_retry())))
    finally:
        rl._poll, rl.wait = orig
    assert uid == "777" and calls == ["poll", ("retry", STATE_CHALLENGE, True), "poll", "wait", "poll"], calls


def case_api_retry():
    j = _job(principal="someone-else", state=rl.STATE_TYPING)
    mine = _job(principal=None, state=rl.STATE_TYPING)
    chal = _job(principal=None, state=STATE_CHALLENGE)
    otp = _job(principal=None, state=rl.STATE_OTP)
    for x in (j, mine, chal, otp):
        rl._jobs[x.id] = x
    try:
        assert client.post("/admin/login/remote/nope/retry").status_code == 404
        assert client.post(f"/admin/login/remote/{j.id}/retry").status_code == 403 and not j._retry.is_set()
        r = client.post(f"/admin/login/remote/{mine.id}/retry", json={"mode": "fill"})
        assert r.status_code == 200 and r.json()["id"] == mine.id and mine.take_retry_mode() == "fill", r.text
        r = client.post(f"/admin/login/remote/{chal.id}/retry", json={"mode": "check"})
        assert r.status_code == 200 and chal.take_retry_mode() == "check", r.text
        r = client.post(f"/admin/login/remote/{mine.id}/retry", json={"mode": "bogus"})
        assert r.status_code == 400, r.text
        r = client.post(f"/admin/login/remote/{otp.id}/retry")
        assert r.status_code == 409 and not otp._retry.is_set(), r.text
    finally:
        rl._jobs.clear()


def case_retry_check_mode_never_refills_even_after_state_becomes_typing():
    page = _ReloadPage()
    job = _job(state=STATE_CHALLENGE)
    job.ask_retry("check")
    job.set_state(rl.STATE_TYPING, "waiting for OnlyFans")
    rl._retry(job, page, _NoCookies(), OF_PW)
    assert page.log == [] and page.gotos == [], (page.log, page.gotos)


def case_retry_refuses_untrusted_origin_and_reloads_home():
    class _OriginPage(_ReloadPage):
        def __init__(self):
            super().__init__(form_until_reload=True)
            self.url = "https://phish.example/login"

        def goto(self, url, **_k):
            super().goto(url, **_k)
            self.url = url

    page, job = _OriginPage(), _retrying()
    rl._retry(job, page, _NoCookies(), OF_PW)
    assert page.gotos == [ofl.HOME], page.gotos
    assert page.url == ofl.HOME
    assert page.fields[ofl._PASSWORD_FIELD].value == OF_PW


def case_capture_rejects_mismatched_auth_id_cookie():
    class _WrongCookieCtx:
        def cookies(self, _urls=None):
            return [{"name": "auth_id", "value": "999", "domain": ".onlyfans.com", "path": "/"}]

    job = _job()
    _raises(rl.LoginFormError, rl._capture_and_persist, job, _Page(), _WrongCookieCtx())
    _raises(rl.LoginFormError, rl._capture_and_persist, job, _Page(), _Ctx(), signed_uid="999")


def case_await_form_sees_a_shown_field_when_every_wait_slice_times_out():
    class _SlowWait(_Field):
        def wait_for(self, state="visible", timeout=None):
            self.log.append(("wait", self.name, timeout))
            raise Exception(f"Timeout {timeout}ms exceeded")

    log = []
    field = _SlowWait(log, "email")
    token = rl._CURRENT.set(_job(state=rl.STATE_TYPING))
    try:
        rl.await_form(_Page(), field, "OnlyFans", 5)
    finally:
        rl._CURRENT.reset(token)
    assert not [e for e in log if e[0] == "wait"], log


class _FakeClock:
    def __init__(self):
        self.now = 0.0

    def __getattr__(self, name):
        return getattr(time, name)

    def monotonic(self):
        return self.now


def case_await_form_counts_the_visibility_round_trip_in_its_budget():
    clock = _FakeClock()

    class _SlowField(_Field):
        def wait_for(self, state="visible", timeout=None):
            clock.now += timeout / 1000
            raise Exception(f"Timeout {timeout}ms exceeded")

        def is_visible(self):
            clock.now += 2.0
            return False

    field = _SlowField([], "email")
    orig_time, rl.time = rl.time, clock
    token = rl._CURRENT.set(_job(state=rl.STATE_TYPING))
    try:
        e = _raises(rl.LoginFormError, rl.await_form, _Page(), field, "OnlyFans", 5)
    finally:
        rl._CURRENT.reset(token)
        rl.time = orig_time
    assert "did not appear within 5s" in str(e), e
    assert clock.now <= 5 + rl.POLL_S + 2.0, clock.now


def case_await_form_never_passes_a_zero_ms_slice_which_playwright_reads_as_no_limit():
    clock = _FakeClock()

    class _TimedField(_Field):
        def wait_for(self, state="visible", timeout=None):
            self.log.append(("wait", self.name, timeout))
            clock.now += timeout / 1000
            raise Exception(f"Timeout {timeout}ms exceeded")

    log = []
    field = _TimedField(log, "email", visible=False)
    orig_time, rl.time = rl.time, clock
    token = rl._CURRENT.set(_job(state=rl.STATE_TYPING))
    try:
        _raises(rl.LoginFormError, rl.await_form, _Page(), field, "OnlyFans", rl.POLL_S + 0.0004)
    finally:
        rl._CURRENT.reset(token)
        rl.time = orig_time
    assert all(e[2] >= 1 for e in log if e[0] == "wait"), log


def case_await_form_sees_a_field_shown_only_after_the_last_wait_slice():
    class _LateField(_Field):
        def wait_for(self, state="visible", timeout=None):
            self.log.append(("wait", self.name, timeout))
            if sum(1 for e in self.log if e[0] == "wait") >= 3:
                self.visible = True
            raise Exception(f"Timeout {timeout}ms exceeded")

    log = []
    field = _LateField(log, "email", visible=False)
    token = rl._CURRENT.set(_job(state=rl.STATE_TYPING))
    try:
        rl.await_form(_Page(), field, "OnlyFans", 3 * rl.POLL_S)
    finally:
        rl._CURRENT.reset(token)
    assert len([e for e in log if e[0] == "wait"]) == 3, log


def case_retry_during_initial_await_form_reloads_instead_of_failing():
    page = _ReloadPage(form_until_reload=False)
    job = _job(state=rl.STATE_TYPING)
    orig_wait = page.fields[ofl._EMAIL_FIELD].wait_for
    asked = [False]

    def _wait_and_retry(state="visible", timeout=None):
        if not asked[0]:
            asked[0] = True
            job.ask_retry("fill")
        return orig_wait(state=state, timeout=timeout)

    page.fields[ofl._EMAIL_FIELD].wait_for = _wait_and_retry
    token = rl._CURRENT.set(job)
    try:
        try:
            rl._type_credentials(page, job.email, OF_PW, job.login)
            raise AssertionError("expected _Retry")
        except rl._Retry:
            rl._retry(job, page, _NoCookies(), OF_PW)
    finally:
        rl._CURRENT.reset(token)
    assert page.gotos == [ofl.HOME], page.gotos
    assert page.fields[ofl._PASSWORD_FIELD].value == OF_PW


def case_of_bad_password_fails_fast():
    class _BadPasswordPage(_FormPage):
        url = ofl.HOME

        def __init__(self):
            super().__init__()
            self.fields[ofl.OTP_FIELD] = _Field(self.log, "otp", visible=False)

        def cookies(self, _urls=None):
            return []

        def evaluate(self, script, *_a):
            if "relayPreSubmit ===" in script:
                if ("click", "submit") in self.log:
                    return "Log in\nWrong email or password\nLOG IN"
                return "Log in\nEmail\nPassword\nLOG IN"
            return False

        def wait_for_timeout(self, ms):
            time.sleep(min(ms / 1000.0, 0.05))

    _set_env()
    _NAV_ERRORS.clear()
    _, urlopen = _fake_browserbase()
    page, order = _BadPasswordPage(), []
    restore = _persist_fakes(order)
    orig_init = _FakeBrowserCtx.__init__

    def _ctx_init(self, cdp_url):
        self.pages = [page]
        self.cookies = page.cookies

    tap = _LogTap()
    logging.getLogger().addHandler(tap)
    _FakeBrowserCtx.__init__ = _ctx_init
    t0 = time.monotonic()
    try:
        def _run():
            r = client.post("/admin/login/remote/start", json={
                "email": "bad@x.com", "password": OF_PW, "backend": "browserbase", "proxy": "none"})
            assert r.status_code == 200, r.text
            job = rl.get_job(r.json()["id"])
            try:
                _until(job.is_terminal, timeout=5.0)
            finally:
                if not job.is_terminal():
                    rl.cancel(job)
                    _until(job.is_terminal, timeout=5.0)
            return job

        job = _with_fakes(urlopen, _run)
    finally:
        _FakeBrowserCtx.__init__ = orig_init
        logging.getLogger().removeHandler(tap)
        restore()
    elapsed = time.monotonic() - t0
    assert elapsed < 10.0, f"bad password took {elapsed:.2f}s"
    assert job.state == rl.STATE_ERROR, (job.state, job.error)
    assert "OnlyFans refused the login: Wrong email or password" in job.error, job.error
    assert any("kind=refused" in line for line in tap.lines), tap.lines
    assert order == [], order
    blob = json.dumps(job.public()) + "\n".join(tap.lines)
    assert OF_PW not in blob, "password leaked into status or log"


def case_of_login_error_variants_and_non_errors():
    class _TextPage(_FormPage):
        url = ofl.HOME

        def __init__(self, text, *, pw_visible=True, otp_visible=False, challenge=False):
            super().__init__()
            self._text = text
            self._challenge = challenge
            self.fields[ofl._PASSWORD_FIELD].visible = pw_visible
            self.fields[ofl.OTP_FIELD] = _Field(self.log, "otp", visible=otp_visible)

        def evaluate(self, script, *_a):
            if "just a moment" in script:
                return self._challenge
            if "relayPreSubmit ===" in script:
                return self._text
            return False

    for line in (
        "Wrong email or password",
        "Incorrect password",
        "Invalid credentials",
        "The email or password you entered is incorrect.",
        "Email is not valid",
        "Account not found",
    ):
        got = ofl.login_error(_TextPage(f"Log in\n{line}\nLOG IN"))
        assert got == line, (line, got)

    for benign in (
        "Log in\nEmail\nPassword\nForgot password?\nSign up for OnlyFans",
        "Entered the wrong email?",
        "Forgot or entered the wrong password?",
        "Please complete the captcha\nreCAPTCHA verification failed",
        "Just a moment...\nVerify you are human",
        "Enter your 2FA code\nWrong code",
    ):
        assert ofl.login_error(_TextPage(benign)) is None, benign

    assert ofl.login_error(_TextPage("Wrong email or password", pw_visible=False)) is None
    assert ofl.login_error(_TextPage("Wrong email or password", challenge=True)) is None

    assert 'document.body.innerText' not in ofl._LOGIN_ERROR_JS
    assert '[role="alert"]' in ofl._LOGIN_ERROR_JS and "relayPreSubmit" in ofl._LOGIN_ERROR_JS

    class _StaleRetryPage(_FormPage):
        url = ofl.HOME

        def __init__(self):
            super().__init__()
            self.banner = "Wrong email or password"
            self.marked = None

        def evaluate(self, script, *_a):
            if "just a moment" in script:
                return False
            if "relayPreSubmit ===" in script:
                return "" if self.marked == self.banner else self.banner
            if "relayPreSubmit =" in script:
                self.marked = self.banner
                return None
            return False

    retry_page = _StaleRetryPage()
    assert ofl.login_error(retry_page) == "Wrong email or password"
    ofl.submit_login_form(retry_page)
    assert ofl.login_error(retry_page) is None, "stale banner from prior attempt must not kill retry"
    retry_page.banner = "Incorrect password"
    assert ofl.login_error(retry_page) == "Incorrect password"

    job = _job()
    challenge_poll = rl._poll(job, _TextPage("Wrong email or password", challenge=True), _NoCookies())
    assert challenge_poll.refused is None and challenge_poll.challenge is True, challenge_poll

    otp_poll = rl._poll(job, _TextPage("Wrong email or password", otp_visible=True), _NoCookies())
    assert otp_poll.refused is None and otp_poll.otp is True, otp_poll

    good_poll = rl._poll(job, _TextPage("Log in"), _Ctx())
    assert good_poll.refused is None and good_poll.uid == "777", good_poll


def case_of_login_error_real_dom_hidden_and_stale():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content("""
                <form>
                  <input type="email" name="email" value="a@b.com">
                  <input type="password" name="password" value="pw">
                  <button type="submit">Log in</button>
                  <p>Wrong email or password</p>
                  <div role="alert">
                    <span style="display:none">Incorrect password</span>
                    <span style="visibility:hidden">Invalid credentials</span>
                    <a href="#reset">Entered the wrong email?</a>
                    <span>Signing in...</span>
                  </div>
                </form>
            """)
            assert ofl.login_error(page) is None, "hidden error children, help links, and body copy must not trigger refusal"

            page.set_content("""
                <form onsubmit="event.preventDefault()">
                  <input type="email" name="email" value="a@b.com">
                  <input type="password" name="password" value="pw">
                  <button type="submit">Log in</button>
                  <div role="alert" id="err">Wrong email or password <a href="#reset">Forgot password?</a></div>
                </form>
            """)
            assert ofl.login_error(page) == "Wrong email or password"
            ofl.submit_login_form(page)
            assert ofl.login_error(page) is None, "unchanged pre-submit banner must be suppressed during submit"
            page.evaluate("() => { document.getElementById('err').textContent = 'Incorrect password'; }")
            assert ofl.login_error(page) == "Incorrect password"
        finally:
            browser.close()


_harness.run()
