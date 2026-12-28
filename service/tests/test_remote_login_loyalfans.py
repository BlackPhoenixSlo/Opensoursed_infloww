#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os  # noqa: E402

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.bootstrap()

import contextlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import uuid  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "loyalfans"))

import requests  # noqa: E402

import accounts  # noqa: E402
import loyalfans_backend as backend  # noqa: E402
import platforms  # noqa: E402
import remote_login as rl  # noqa: E402
import remote_login_loyalfans as lf  # noqa: E402
from test_loyalfans_client import INBOX, INVALID, ME, Site  # noqa: E402
from test_loyalfans_session import HOUR, SLUG, jwt  # noqa: E402

_harness.make_client()
import server  # noqa: E402

EMAIL = "creator@example.test"
PASSWORD = "fixture-pass-0451"
AID = "SYNTHETIC-creator-uid-000000000000000000000b2"
OTHER = "SYNTHETIC-creator-uid-000000000000000000000c3"
KEY = platforms.LOYALFANS.key
UA = "Mozilla/5.0 (FixtureBrowser) loyalfans-remote-login-test"
TOKEN = jwt({"sub": "synthetic-sub", "exp": int(time.time() + 24 * HOUR), "jti": "new"})
OLD_TOKEN = jwt({"sub": "synthetic-sub", "exp": int(time.time() + 20 * HOUR), "jti": "old"})
UPLOAD_KEY, BALANCE = "planted-upload-key", 987654.25
EMAIL_CODE, APP_CODE = "246810", "13579024"

_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>LoyalFans (local fake)</title>
<style>#age { position: fixed; inset: 0; background: #fff; z-index: 9 }
#bar { position: fixed; bottom: 0; height: 20px }</style></head>
<body>
<div id="bar">We use cookies <button>Accept</button></div>
<div id="dialog"></div>
<script>
const CFG = __CFG__;
const $ = (id) => document.getElementById(id);
const age = () => {
  const box = document.createElement("div");
  box.id = "age";
  box.innerHTML = "<p>Adults only</p><button>I AGREE</button>";
  box.querySelector("button").onclick = () => { box.remove(); if (CFG.age === "gate") form(); };
  document.body.appendChild(box);
};
const finish = () => {
  document.cookie = "NEXOSESSION=" + CFG.token + "; path=/; secure";
  $("dialog").innerHTML = "<p>Welcome back</p>";
};
const challenge = (then) => {
  document.body.insertAdjacentHTML("beforeend",
    '<div class="cf-turnstile" style="width:300px;height:65px"><button id="human">I am human</button></div>');
  $("human").onclick = () => { document.querySelector(".cf-turnstile").remove(); if (then) then(); };
};
window.touched = [];
for (const kind of ["input", "click", "keydown"]) {
  document.addEventListener(kind, (e) => {
    if (document.querySelector(".cf-turnstile") && !e.target.closest(".cf-turnstile")) window.touched.push(kind);
  }, true);
}
const steps = [...CFG.codes];
const code = () => {
  if (!steps.length) return finish();
  const attr = CFG.oddBox ? 'id="odd"' : 'name="code"';
  $("dialog").innerHTML = `<form id="otp"><p>Enter the code we sent you</p><input ${attr}>
    <button type="submit">Confirm</button><div id="otp-err"></div></form>`;
  if (CFG.captcha === "code") challenge();
  $("otp").onsubmit = (e) => {
    e.preventDefault();
    const field = $("otp").querySelector("input");
    if (field.value !== steps[0]) { field.value = ""; $("otp-err").textContent = "Invalid code."; return; }
    steps.shift();
    $("dialog").innerHTML = "";
    setTimeout(code, 400);
  };
};
const form = () => {
  history.replaceState({}, "", "/");
  $("dialog").innerHTML = `<form id="login" novalidate><input name="username"><input name="password" type="password">
    <button class="btn-submit" type="submit" disabled>Log in</button><a>Forgot password?</a><div id="err"></div></form>`;
  const f = $("login"), button = f.querySelector("button");
  f.oninput = () => {
    button.disabled = !(f.username.value && f.password.value);
    if (CFG.captcha === "typing" && !f.password.value) challenge();
    const lost = { "lost username": f.username, "lost password": f.password }[CFG.captcha];
    if (lost && lost.value && !window.lost) { window.lost = true; lost.value = ""; challenge(); }
    if (CFG.captcha === "burst") {
      if (!window.lost) { window.lost = true; f.username.value = ""; }
      else if (f.username.value && f.username.value !== CFG.email && !document.querySelector(".cf-turnstile")) challenge();
    }
  };
  if (CFG.captcha === "form") challenge();
  f.onsubmit = (e) => {
    e.preventDefault();
    window.submits = (window.submits || 0) + 1;
    if (f.username.value !== CFG.email || f.password.value !== CFG.password) { $("err").textContent = CFG.errorText; return; }
    if (CFG.captcha === true) { challenge(code); return; }
    if (CFG.moveTo) { location.href = CFG.moveTo; return; }
    if (!CFG.stuck) code();
  };
};
if (CFG.age === "first" || CFG.age === "gate") age();
if (CFG.age === "late") setTimeout(age, 300);
if (CFG.age !== "gate") setTimeout(form, CFG.age === "late" ? 900 : 0);
</script>
</body></html>
"""


@contextlib.contextmanager
def _patched(obj, **attrs):
    saved = {k: getattr(obj, k) for k in attrs}
    for k, v in attrs.items():
        setattr(obj, k, v)
    try:
        yield
    finally:
        for k, v in saved.items():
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
    level = root.level
    root.addHandler(h)
    root.setLevel(logging.DEBUG)
    try:
        yield h.lines
    finally:
        root.removeHandler(h)
        root.setLevel(level)


@contextlib.contextmanager
def _world():
    with tempfile.TemporaryDirectory(prefix="loyalfans_login_") as d:
        root = Path(d)
        with _patched(accounts, SESSIONS_DIR=root, ACCOUNTS_DIR=root / "accounts", ACTIVE_FILE=root / "active.json",
                      MIGRATED_MARKER=root / ".migrated"):
            accounts.ACCOUNTS_DIR.mkdir(parents=True)
            backend.drop()
            rl._jobs.clear()
            try:
                yield accounts.ACCOUNTS_DIR
            finally:
                backend.drop()


def _identity(uid: str = AID, user_type: str = "model") -> dict:
    return {"success": True, "response": {
        "user": {"uid": uid, "slug": SLUG, "user_type": user_type, "display_name": "Synthetic Creator",
                 "balance": BALANCE, "adt": {"pk": UPLOAD_KEY}},
        "adt": {"pk": UPLOAD_KEY}, "balance": BALANCE}}


def _until(cond, timeout=30.0):
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


class _Run:
    def __init__(self) -> None:
        self.hooks: list[str] = []
        self.lines: list[str] = []
        self.opened: list[str] = []
        self.browser_open = False
        self.shim_calls_while_open: list[str] = []
        self.live_view_at_first_call: list = []
        self.outside: list[str] = []
        self.states: list[dict] = []
        self.submits = 0


def _login(*, during=None, on_page=None, uid=AID, user_type="model", routes=None, password=PASSWORD,
           cfg=None, **job_kw):
    from playwright.sync_api import sync_playwright

    run = _Run()
    now = time.time()
    job = rl.RemoteLoginJob(**{
        "id": uuid.uuid4().hex, "email": EMAIL, "principal": None, "created_at": now, "platform": KEY,
        "expires_at": now + rl.JOB_WINDOW_S, "proxy": rl.PROXY_NONE, "nickname": "Fixture nick", **job_kw})
    html = _HTML.replace("__CFG__", json.dumps({
        "email": EMAIL, "password": PASSWORD, "token": TOKEN, "codes": [], "errorText": "Invalid email or password.",
        **(cfg or {})}))
    answer = _identity(uid, user_type)
    site = Site({ME: (200, answer), INBOX: (200, {"conversations": []}), **(routes or {})})
    real_session, real_send = requests.Session, site.send

    def send(request, **kw):
        if run.browser_open:
            run.shim_calls_while_open.append(request.url)
        assert TOKEN in job.secrets(), "an error text could still show the token"
        run.live_view_at_first_call.append(job.public()["live_view_url"])
        return real_send(request, **kw)

    site.send = send

    def session():
        http = real_session()
        http.mount("https://", site)
        return http

    def route(r):
        url = r.request.url
        run.opened.append(url)
        if url in ("https://www.loyalfans.com/", "https://www.loyalfans.com/login") \
                or url.startswith(("https://moved.example/", "https://accounts.google.com/")):
            r.fulfill(status=200, content_type="text/html", body=html)
        else:
            run.outside.append(url)
            r.abort()

    @contextlib.contextmanager
    def browser_session(_job):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            run.browser_open = True
            job.live_view_url = "https://live.example/window"
            try:
                context = browser.new_context(user_agent=UA)
                context.route("**/*", route)
                page = context.new_page()
                rl._open_site(job, context, page)
                yield context, page
            finally:
                with contextlib.suppress(Exception):
                    run.submits = page.evaluate("() => window.submits || 0")
                browser.close()
                run.browser_open = False

    real_wait = rl.wait

    def wait(page, seconds):
        run.states.append(job.public())
        if on_page:
            on_page(page, job)
        real_wait(page, seconds)

    with _patched(rl, _browserbase_backend=browser_session, POLL_S=0.1, OTP_VERIFY_S=3, wait=wait), \
            _patched(requests, Session=session), _patched(server, post_bootstrap_hooks=run.hooks.append), \
            _captured_logs() as run.lines:
        t = threading.Thread(target=rl._run_login, args=(job, password), daemon=True)
        t.start()
        if during:
            during(job)
        t.join(90)
        assert not t.is_alive(), "the login never ended"
    run.site = site
    blob = json.dumps(run.states + [job.public()]) + "\n".join(run.lines)
    leaked = [v for v in (PASSWORD, TOKEN, UPLOAD_KEY, str(BALANCE), EMAIL_CODE, APP_CODE) if v in blob]
    assert not leaked, f"reached the job status or a log line: {leaked}"
    assert run.outside == [], run.outside
    assert run.shim_calls_while_open == [], run.shim_calls_while_open
    assert not any(run.live_view_at_first_call), run.live_view_at_first_call
    return job, run


def _assert_saved(job, run, aid=AID):
    assert job.state == rl.STATE_DONE, (job.state, job.error)
    assert job.account_id == aid and run.hooks == [aid], (job.account_id, run.hooks)
    saved = json.loads(backend.session_path(aid).read_text())
    assert (saved["token"], saved["uid"], saved["user_agent"]) == (TOKEN, aid, UA)
    assert UPLOAD_KEY not in json.dumps(saved)
    meta = accounts.load_meta(aid)
    assert meta["platform"] == KEY and meta["nickname"] == "Fixture nick", meta


def _assert_refused(job, run, says: str, aid=AID):
    assert job.state == rl.STATE_ERROR and says in job.error, (job.state, job.error)
    assert run.hooks == [] and not backend.session_path(aid).exists()


def _linked(aid: str = AID) -> Path:
    blob = backend.session_blob(token=OLD_TOKEN, user_agent=UA, uid=aid, slug=SLUG)
    return backend.save(blob, {"id": aid, "name": "Synthetic Creator"}, nickname="Fixture nick", make_active=False)


def _send_code(job, code, says=None):
    _until(lambda: job.is_terminal() or (job.state == rl.STATE_OTP and not job._otp_busy
                                         and (says is None or says in job.message)))
    assert job.state == rl.STATE_OTP, (job.state, job.error)
    job.submit_otp(code)


def case_driver_meets_the_login_driver_protocol():
    import typing

    members = [m for m in rl.LoginDriver.__dict__ if not m.startswith("_")] + list(typing.get_type_hints(rl.LoginDriver))
    assert not [m for m in members if not hasattr(lf, m)]
    assert rl.driver(KEY) is lf


def case_a_login_saves_the_token_the_shim_calls_used_after_the_window_closed():
    with _world():
        job, run = _login()
        _assert_saved(job, run)
        assert set(run.opened) == {"https://www.loyalfans.com/login"}, run.opened
        assert run.site.calls() == [ME, ME, INBOX], run.site.calls()
        assert {(r.headers["Authorization"], r.headers["User-Agent"]) for _, r, _ in run.site.seen} == {
            (f"Bearer {TOKEN}", UA)}


def case_the_age_box_is_closed_when_it_covers_the_form_and_when_it_comes_first():
    for age in ("first", "late", "gate"):
        with _world():
            _assert_saved(*_login(cfg={"age": age}))


def case_a_refused_password_ends_at_once_and_is_not_sent_again():
    for text in ("Invalid email or password.", "The username is incorrect", f"Wrong password for {EMAIL}"):
        with _world():
            job, run = _login(password="wrong-pass-9", cfg={"errorText": text})
            _assert_refused(job, run, f"LoyalFans refused the login: {lf.REFUSED}")
            assert run.submits == 1, run.submits
            assert run.site.calls() == [] and "wrong-pass-9" not in job.error + "".join(run.lines)


def case_the_person_solves_a_captcha_in_the_live_window():
    with _world():
        seen = []

        def solve(page, job):
            if job.state == "challenge" and not seen:
                seen.append(job.public()["message"])
                page.click("#human")

        job, run = _login(cfg={"captcha": True}, on_page=solve)
        assert seen and "solve it in the live view" in seen[0], seen
        _assert_saved(job, run)


def case_nothing_is_typed_or_clicked_while_a_challenge_is_showing():
    for where in ("form", "typing", "lost username", "lost password", True, "code"):
        with _world():
            waited, touched = [], []

            def person(page, job):
                showing = page.evaluate("() => !!document.querySelector('.cf-turnstile')")
                touched.extend(page.evaluate("() => window.touched"))
                if not showing:
                    return
                waited.append((job.state, job.message))
                if len(waited) == 5 and job.state in rl.RETRY_STATES:
                    job.ask_retry("fill")
                if len(waited) == 15:
                    page.click("#human")

            job, run = _login(cfg={"captcha": where, "codes": [EMAIL_CODE] if where == "code" else []}, on_page=person,
                              during=(lambda job: _send_code(job, EMAIL_CODE)) if where == "code" else None)
            assert touched == [], (where, touched)
            assert len(waited) == 15 and waited[-1] == ("challenge", rl.decide.CHALLENGE_MSG), (where, waited)
            assert run.submits == 1, (where, run.submits)
            _assert_saved(job, run)


def case_a_lost_value_is_filled_again_without_a_burst_of_keys():
    with _world():
        touched = []
        job, run = _login(cfg={"captcha": "burst"},
                          on_page=lambda page, _job: touched.extend(page.evaluate("() => window.touched")))
        assert touched == [], touched
        _assert_saved(job, run)


def _login_error(fn) -> rl.LoginFormError:
    try:
        fn()
    except rl.LoginFormError as e:
        return e
    raise AssertionError("no login error was raised")


def case_a_click_that_failed_is_repeated_only_when_it_did_nothing():
    for after, wanted in (("nothing", ["click", "click", "Enter"]), ("gone", ["click"]), ("gone late", ["click"]),
                          ("refused", ["click"]), ("captcha", ["click"]), ("elsewhere", ["click"])):
        done, waits = [], []

        class Box:
            def click(self, **_k):
                done.append("click")
                if after == "elsewhere":
                    page.url = "https://evil.example/login"
                raise RuntimeError("fixture: the page moved during the click")

            def press(self, key, **_k):
                done.append(key)

        def visible(_page, target):
            up = after != "gone" and not (after == "gone late" and len(waits) >= 3)
            return up and target == lf._PASSWORD_FIELD

        Box.first = Box()
        page = type("Page", (), {"url": lf.HOME, "locator": lambda _s, _t: Box,
                                 "context": type("Context", (), {"cookies": lambda *_a: []})()})()
        with _patched(rl, visible=visible, wait=lambda *_a: waits.append(1),
                      detect_challenge=lambda _p: bool(done) and after == "captcha"), \
                _patched(lf, _says=lambda _p, _w: after == "refused"):
            if after == "elsewhere":
                assert _login_error(lambda: lf.submit_login_form(page)).kind == "untrusted_origin"
            else:
                lf.submit_login_form(page)
        assert done == wanted, (after, done)


def case_a_page_that_moved_away_during_a_challenge_gets_nothing_typed():
    page = type("Page", (), {"url": lf.HOME, "context": None})()
    typed = []
    field = type("Field", (), {"page": page, "fill": lambda _s, *_a, **_k: typed.append(1)})()
    job = type("Job", (), {"login": lf, "set_state": lambda *_a: None, "take_retry": lambda *_a: None})()
    showing = [True, True, True]

    def challenge(_page):
        if showing and showing.pop():
            return True
        page.url = "https://evil.example/login"
        return False

    token = rl._CURRENT.set(job)
    try:
        with _patched(rl, visible=lambda *_a: False, wait=lambda *_a: None, detect_challenge=challenge,
                      check=lambda *_a: None, interrupt_point=lambda: None):
            err = _login_error(lambda: rl.fill_verified(field, "synthetic", "password", lf.SITE))
        assert err.kind == "untrusted_origin", err.kind
        assert typed == []
    finally:
        rl._CURRENT.reset(token)


def case_an_emailed_code_then_a_second_factor_code():
    with _world():
        def codes(job):
            _send_code(job, EMAIL_CODE)
            _send_code(job, APP_CODE, says="one more code")

        job, run = _login(cfg={"codes": [EMAIL_CODE, APP_CODE]}, during=codes)
        assert not [s for s in run.states if "didn't accept" in (s["message"] or "")]
        _assert_saved(job, run)


def case_a_refused_first_code_is_asked_for_again():
    with _world():
        def codes(job):
            _send_code(job, "000000")
            _send_code(job, EMAIL_CODE, says="didn't accept that code")

        job, run = _login(cfg={"codes": [EMAIL_CODE]}, during=codes)
        assert not [s for s in run.states if "one more code" in (s["message"] or "")]
        _assert_saved(job, run)


def case_a_code_box_nobody_knows_can_be_typed_in_the_live_window():
    with _world():
        typed = []

        def person(page, job):
            if not typed and page.locator("#odd").count():
                typed.append(job.state)
                page.fill("#odd", EMAIL_CODE)
                page.press("#odd", "Enter")

        job, run = _login(cfg={"codes": [EMAIL_CODE], "oddBox": True}, on_page=person)
        assert typed == [rl.STATE_TYPING], typed
        _assert_saved(job, run)


def case_a_window_that_ends_early_leaves_the_old_session_alone():
    def cancel(page, job):
        rl.cancel(job)

    def close(page, job):
        page.close()

    for on_page, wanted, kw in ((cancel, rl.STATE_CANCELLED, {}),
                                (close, rl.STATE_ERROR, {"window": rl.CAPTURE_RESERVE_S + 8}),
                                (None, rl.STATE_ERROR, {"window": rl.CAPTURE_RESERVE_S + 8})):
        with _world():
            path = _linked()
            before = path.read_bytes()
            job, run = _login(cfg={"stuck": True}, on_page=on_page, expected_account_id=AID,
                              expires_at=time.time() + kw.get("window", rl.JOB_WINDOW_S))
            assert job.state == wanted, (job.state, job.error)
            assert path.read_bytes() == before and run.hooks == []


def case_a_fan_account_is_refused_before_anything_is_saved():
    with _world() as root:
        job, run = _login(user_type="user")
        _assert_refused(job, run, "fan account")
        assert list(root.iterdir()) == [] and run.site.calls() == [ME]


def case_a_login_loyalfans_does_not_confirm_is_not_saved():
    with _world():
        for refused in (ME, INBOX):
            job, run = _login(routes={refused: INVALID})
            _assert_refused(job, run, "did not accept this session")
        job, run = _login(routes={ME: [(200, _identity()), (200, _identity(OTHER))]})
        _assert_refused(job, run, "another account")
        assert not backend.session_path(OTHER).exists()


def case_a_relink_with_another_account_is_refused():
    with _world():
        path = _linked(OTHER)
        before = path.read_bytes()
        job, run = _login(expected_account_id=OTHER)
        _assert_refused(job, run, f"signed in as account {AID}; expected account {OTHER}")
        assert path.read_bytes() == before


def case_a_relink_replaces_the_session():
    with _world():
        path = _linked()
        assert json.loads(path.read_text())["token"] == OLD_TOKEN
        _assert_saved(*_login(expected_account_id=AID))


def case_a_creator_of_another_platform_is_refused():
    with _world():
        accounts.save_meta(AID, {"id": AID, "nickname": "Elsewhere", "platform": platforms.FANVUE.key})
        job, run = _login()
        _assert_refused(job, run, "already a Fanvue Creator")
        assert accounts.load_meta(AID)["platform"] == platforms.FANVUE.key


def case_a_page_that_moved_away_never_counts_as_signed_in():
    with _world():
        job, run = _login(cfg={"moveTo": "https://moved.example/login"},
                          expires_at=time.time() + rl.CAPTURE_RESERVE_S + 8)
        _assert_refused(job, run, "")
        assert run.site.calls() == []


def case_the_token_counts_only_while_the_window_is_on_the_sites_own_page():
    context = SimpleNamespace(cookies=lambda _urls: [{"name": "NEXOSESSION", "value": TOKEN}])
    for url, signed_in in (("https://www.loyalfans.com/", True), ("http://www.loyalfans.com/", False),
                           ("https://moved.example/", False), ("https://www.loyalfans.com.evil.example/", False)):
        assert bool(lf.logged_in(SimpleNamespace(url=url), context)) is signed_in, url


@contextlib.contextmanager
def _cells(*labels, bound_to_another=()):
    import cell_mode
    import proxies
    import proxy_health

    with _world() as root, _patched(proxies, REGISTRY_PATH=root / "proxies.json", _last_egress=None,
                                    _last_good_text=None), \
            _patched(cell_mode, cells_on=lambda: True), \
            _patched(proxy_health, bad_reasons=lambda: {"pool-down": "refused"}):
        for label in labels:
            proxies.upsert({"label": label, "host": f"{label}.invalid", "port": 8080, "username": "u", "password": "p",
                            "pool": label.startswith("pool")})
        for label in bound_to_another:
            accounts.save_meta(OTHER, {"id": OTHER, "nickname": "Other", "platform": KEY})
            proxies.assign_account(label, OTHER)
        yield


def case_on_cells_the_first_call_of_a_new_creator_leaves_through_a_proxy():
    def job(**kw):
        return rl.RemoteLoginJob(id="j", email=EMAIL, principal=None, created_at=0, expires_at=0, platform=KEY, **kw)

    with _cells("own", "pool-a", "pool-down", "pool-taken", bound_to_another=("pool-taken",)):
        custom = rl.first_route(job(proxy=rl.PROXY_CUSTOM, proxy_label="own"))
        assert custom["proxy_label"] == "own" and "own.invalid" in custom["proxies"]["https"]
        for _ in range(20):
            assert rl.first_route(job(proxy=rl.PROXY_INFLOWWW))["proxy_label"] == "pool-a"
        relink = rl.first_route(job(expected_account_id=OTHER, proxy=rl.PROXY_CUSTOM, proxy_label="own"))
        assert relink["proxy_label"] == "pool-taken"
    with _cells("pool-down"):
        for kw in ({"proxy": rl.PROXY_INFLOWWW}, {"proxy": rl.PROXY_NONE},
                   {"proxy": rl.PROXY_CUSTOM, "proxy_label": "gone"}, {"expected_account_id": AID}):
            try:
                rl.first_route(job(**kw))
            except rl.proxy_registry.NoProxyRefused:
                continue
            raise AssertionError(f"a call may leave without a proxy: {kw}")


def case_the_first_proxy_follows_the_allocators_avoid_list_and_tiers():
    import proxies
    import proxy_health

    def picked():
        return {proxy_health.first_pick(KEY)["label"] for _ in range(20)}

    with _cells("pool-a", "pool-b", "pool-dc"):
        proxies.upsert({**proxies.get_by_label("pool-dc"), "tier": 1})
        assert picked() == {"pool-a", "pool-b"}
        with _patched(proxy_health, avoid_labels=lambda: frozenset({"pool-a"})):
            assert picked() == {"pool-b"}
            assert proxy_health.first_pick_free(KEY, "pool-a"), "a proxy proven at login stays the one bound"
        with _patched(proxy_health, avoid_labels=lambda: frozenset({"pool-a", "pool-b"})):
            assert picked() == {"pool-a", "pool-b"}


@contextlib.contextmanager
def _intake(*labels):
    import cell_mode
    import creator_reservations
    import proxies
    import proxy_binding_control
    import proxy_health
    from db import account_purge

    released: list[str] = []
    site = Site({ME: (200, _identity()), INBOX: (200, {"conversations": []})})
    real = requests.Session

    def session():
        http = real()
        http.mount("https://", site)
        return http

    with _cells(*labels), _patched(proxies, CELLS=True), _patched(accounts, _CELLS=True), \
            _patched(cell_mode, is_intake=lambda: True, _owned_platforms=dict), \
            _patched(account_purge, check_write=lambda *_a, **_k: None), \
            _patched(proxy_binding_control, send=lambda *_a, **_k: {"revision": 1}), \
            _patched(proxy_health, verify_pick=lambda *_a, **_k: True), \
            _patched(creator_reservations, admit=lambda *_a: None,
                     release_on_control=lambda _platform, aid: released.append(aid)), \
            _patched(server, post_bootstrap_hooks=lambda _aid: None), _patched(requests, Session=session):
        os.environ["OI_CELL_MAP"] = str(accounts.SESSIONS_DIR / "placement.json")
        try:
            yield SimpleNamespace(site=site, released=released)
        finally:
            del os.environ["OI_CELL_MAP"]


def _first_link(meanwhile=lambda _label: None) -> tuple[str, str]:
    import proxies

    job = rl.RemoteLoginJob(id="j", email=EMAIL, principal=None, created_at=0, expires_at=time.time() + 60,
                            platform=KEY, proxy=rl.PROXY_INFLOWWW, make_active=False)
    captured = {"token": TOKEN, "user_agent": UA}
    seen = []
    real = rl.first_route
    with _patched(rl, first_route=lambda j: seen.append(real(j)) or seen[-1]):
        uid = lf.whoami(job, captured)
    first = seen[0]["proxy_label"]
    meanwhile(first)
    rl._persist_as(job, uid, captured)
    assert job.state == rl.STATE_DONE, (job.state, job.error)
    return first, proxies.get_for_account(AID)["label"]


def case_a_new_creator_keeps_the_proxy_its_login_was_proved_through():
    for _ in range(6):
        with _intake("pool-a", "pool-b", "pool-c") as run:
            first, bound = _first_link()
            assert bound == first, (first, bound)
            assert len({kw["proxies"]["https"] for _, _, kw in run.site.seen}) == 1, "two exits in one login"


def case_a_proxy_taken_or_down_since_the_first_call_is_replaced():
    import proxies
    import proxy_health

    def taken(label):
        accounts.save_meta(OTHER, {"id": OTHER, "nickname": "Other", "platform": KEY})
        proxies.assign_account(label, OTHER)

    def down(label):
        proxy_health.bad_reasons = lambda: {label: "refused"}

    for meanwhile in (taken, down, lambda label: proxies.remove(label)):
        with _intake("pool-a", "pool-b", "pool-c"):
            first, bound = _first_link(meanwhile)
            assert bound != first and bound.startswith("pool-"), (first, bound)


def case_a_first_link_that_cannot_be_saved_leaves_nothing_and_gives_the_reservation_back():
    import proxies

    def broken(*_a, **_k):
        raise OSError("fixture: disk full")

    with _intake("pool-a", "pool-b") as run, _patched(backend.loyalfans_session, write_atomic=broken):
        try:
            _first_link()
        except backend.LoyalFansAPIError:
            pass
        else:
            raise AssertionError("the save did not fail")
        assert run.released == [AID], run.released
        assert not accounts.is_account(AID) and proxies.get_for_account(AID) is None


def case_other_platforms_still_save_while_the_browser_is_open():
    seen = []
    login = SimpleNamespace(SITE="Other", capture=lambda *_a: (AID, {}))
    with _patched(rl, _persist=lambda *_a: seen.append("saved")):
        job = SimpleNamespace(login=login, set_state=lambda *_a: None, expected_account_id=None, platform=KEY)
        assert rl._capture_and_persist(job, None, None) is None
    assert seen == ["saved"]


def case_the_sites_live_socket_never_opens_in_the_login_window():
    from playwright.sync_api import sync_playwright

    dialled, asked = [], []
    page_js = """<script>
      window.done = Promise.allSettled([
        ...["wss://interact.loyalfans.com/socket.io/?EIO=4&transport=websocket", "wss://loyalfans.com/live",
            "wss://other.example/socket.io/"].map((u) => new Promise((r) => {
          const s = new WebSocket(u); s.onopen = s.onerror = s.onclose = r; })),
        ...["https://interact.loyalfans.com/socket.io/?EIO=4&transport=polling", "https://www.loyalfans.com/api/v2/x",
            "https://other.example/socket.io/"].map((u) => fetch(u, {mode: "no-cors"}))]);
    </script>"""

    def answer(route):
        asked.append(route.request.url)
        route.fulfill(status=200, content_type="text/html", body=page_js if route.request.url == lf.HOME else "")

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            context = browser.new_context()
            context.route("**/*", answer)
            context.route_web_socket("**/*", lambda ws: dialled.append(ws.url))
            page = context.new_page()
            rl._open_site(SimpleNamespace(login=lf, live_view_url=None, set_state=lambda *_a: None), context, page)
            page.evaluate("() => window.done.then(() => null)")
        finally:
            browser.close()
    assert dialled == ["wss://other.example/socket.io/"], dialled
    assert sorted(asked) == ["https://other.example/socket.io/", "https://www.loyalfans.com/api/v2/x", lf.HOME], asked


def case_a_social_sign_in_says_what_to_do_instead():
    with _world():
        job, run = _login(cfg={"moveTo": "https://accounts.google.com/o/oauth2"})
        _assert_refused(job, run, "set a LoyalFans password first")


def case_credentials_are_typed_only_on_the_sites_own_page():
    class Page:
        url = ""

    for url, ok in (("https://www.loyalfans.com/login", True), ("https://www.loyalfans.com:443/", True),
                    ("http://www.loyalfans.com/login", False), ("https://www.loyalfans.com:8443/", False),
                    ("https://loyalfans.com.evil.example/", False), ("https://evil.example/", False)):
        page = Page()
        page.url = url
        assert rl.trusted_origin(page, lf) is ok, url


if __name__ == "__main__":
    _harness.run()
