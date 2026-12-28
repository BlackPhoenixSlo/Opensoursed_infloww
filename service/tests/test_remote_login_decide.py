from __future__ import annotations

import _harness

_harness.bootstrap()

import remote_login  # noqa: E402
import remote_login_decide as decide  # noqa: E402
from remote_login_decide import (CHALLENGE_MSG, OTP_NOT_TYPED, OTP_VERIFY_S,  # noqa: E402
                                 STATE_CHALLENGE, STATE_OTP, STATE_TYPING, AskAgain, Cancel,
                                 Drive, Expire, Idle, LoggedIn, Poll, Show, Typed, TypeCode)

T = 1000.0
OTP_ASK = "OnlyFans asks for the 2FA code — enter it here or in the live view"
OTP_REJECTED = "OnlyFans didn't accept that code (or hasn't answered yet) — try again"
TYPING_MSG = "waiting for OnlyFans"


def login_step(st, ev, *a):
    return decide.login_step(st, ev, *a, site="OnlyFans")


def case_site_names_the_platform() -> None:
    assert decide.login_step(Drive(), Poll(T, otp=True, shown=STATE_TYPING), site="Fansly") == \
        (Drive(), Show(STATE_OTP, "Fansly asks for the 2FA code — enter it here or in the live view"))
    assert decide.login_step(Drive(), Poll(T, shown="starting"), site="Fansly") == \
        (Drive(), Show(STATE_TYPING, "waiting for Fansly"))


def case_terminal_signals_win() -> None:
    for st in (Drive(), Drive(T - 3)):
        for ev, eff in [
            (Poll(T, cancel=True, expired=True, uid="7"), Cancel()),
            (Poll(T, expired=True, uid="7", otp=True, code="123456"), Expire("timed_out")),
        ]:
            assert login_step(st, ev) == (st, eff), (st, ev)
        confirmed = Drive(st.otp_sent_at, st.challenge, uid_seen="7")
        assert login_step(confirmed, Poll(T, uid="7", challenge=True)) == (confirmed, LoggedIn("7"))


def case_refused_login_is_a_terminal_effect() -> None:
    _, effect = login_step(Drive(), Poll(T, refused="Invalid password", challenge=True))
    assert effect == decide.Fail("OnlyFans refused the login: Invalid password", "refused")


def case_otp_prompt() -> None:
    v = OTP_VERIFY_S
    assert v == remote_login.OTP_VERIFY_S == 15
    for sent, code, shown, now, after, eff in [
        (None, "123456", STATE_OTP, T, None, TypeCode("123456")),
        (T - 1, "654321", STATE_TYPING, T, T - 1, TypeCode("654321")),
        (None, None, STATE_TYPING, T, None, Show(STATE_OTP, OTP_ASK)),
        (None, None, STATE_CHALLENGE, T, None, Show(STATE_OTP, OTP_ASK)),
        (T - 3, None, STATE_TYPING, T, None, Show(STATE_OTP, OTP_REJECTED)),
        (T - v, None, STATE_TYPING, T, None, Show(STATE_OTP, OTP_ASK)),
        (T - v, None, STATE_OTP, T, None, AskAgain(OTP_REJECTED)),
        (T - v + 0.1, None, STATE_OTP, T, T - v + 0.1, Idle()),
        (None, None, STATE_OTP, T, None, Idle()),
    ]:
        got = login_step(Drive(sent), Poll(T if now is None else now, otp=True, code=code, shown=shown))
        assert got == (Drive(after), eff), (sent, code, shown, got)
    assert login_step(Drive(), Poll(T, otp=True, challenge=True, shown=STATE_TYPING)) == \
        (Drive(), Show(STATE_OTP, OTP_ASK))
    assert login_step(Drive(T - 0.5), Poll(T, otp=True, shown=STATE_OTP), 0.3) == (Drive(), AskAgain(OTP_REJECTED))


def case_a_second_code_step_is_not_a_refused_first_code() -> None:
    v = OTP_VERIFY_S
    asks_next = "OnlyFans asks for one more code — enter it here or in the live view"
    for sent, shown, code_refused, eff in [
        (T - 3, STATE_TYPING, False, Show(STATE_OTP, asks_next)),
        (T - 3, STATE_TYPING, True, Show(STATE_OTP, OTP_REJECTED)),
        (T - 3, STATE_TYPING, None, Show(STATE_OTP, OTP_REJECTED)),
        (T - v, STATE_OTP, False, AskAgain(asks_next)),
        (T - v, STATE_OTP, True, AskAgain(OTP_REJECTED)),
        (T - v, STATE_OTP, None, AskAgain(OTP_REJECTED)),
        (None, STATE_TYPING, False, Show(STATE_OTP, OTP_ASK)),
    ]:
        got = login_step(Drive(sent), Poll(T, otp=True, shown=shown, code_refused=code_refused))
        assert got == (Drive(None), eff), (sent, shown, code_refused, got)


def case_typed() -> None:
    for st in (Drive(), Drive(T - 20)):
        assert login_step(st, Typed(True, T)) == (Drive(T), Idle())
        assert login_step(st, Typed(False, T)) == (Drive(), AskAgain(OTP_NOT_TYPED))


def case_challenge_and_typing() -> None:
    for st in (Drive(), Drive(T - 2)):
        for shown in (STATE_TYPING, STATE_CHALLENGE, STATE_OTP):
            assert login_step(st, Poll(T, challenge=True, shown=shown)) == (
                Drive(st.otp_sent_at, challenge=True), Show(STATE_CHALLENGE, CHALLENGE_MSG))
        for shown, eff in [(STATE_TYPING, Idle()), (STATE_CHALLENGE, Show(STATE_TYPING, TYPING_MSG)),
                           (STATE_OTP, Show(STATE_TYPING, TYPING_MSG)), ("starting", Show(STATE_TYPING, TYPING_MSG))]:
            assert login_step(st, Poll(T, shown=shown)) == (st, eff), (st, shown)


def _run(polls: list) -> list:
    st, out = Drive(), []
    for ev in polls:
        st, eff = login_step(st, ev)
        if isinstance(eff, TypeCode):
            out.append(eff)
            st, eff = login_step(st, Typed(True, ev.now))
        out.append(eff)
    return out


def case_expiry_kind_tracks_current_challenge():
    challenge = Poll(T, challenge=True)
    for polls, kind in [
        ([], "timed_out"),
        ([challenge], "challenge"),
        ([challenge, Poll(T + 1, otp=True, shown=STATE_CHALLENGE)], "timed_out"),
        ([challenge, Poll(T + 1, shown=STATE_CHALLENGE)], "timed_out"),
        ([challenge, Poll(T + 1, otp=True, code="123456")], "timed_out"),
    ]:
        effect = _run([*polls, Poll(T + 2, expired=True)])[-1]
        assert effect == Expire(kind), (polls, effect)


def case_wrong_code_then_right_code() -> None:
    effs = _run([
        Poll(T, shown="starting"),
        Poll(T + 1, otp=True, shown=STATE_TYPING),
        Poll(T + 2, otp=True, shown=STATE_OTP),
        Poll(T + 3, otp=True, code="111111", shown=STATE_OTP),
        Poll(T + 4, otp=True, shown=STATE_OTP),
        Poll(T + 3 + OTP_VERIFY_S, otp=True, shown=STATE_OTP),
        Poll(T + 20, otp=True, code="222222", shown=STATE_OTP),
        Poll(T + 21, shown=STATE_OTP),
        Poll(T + 22, uid="42", shown=STATE_TYPING),
        Poll(T + 23, uid="42", shown=STATE_TYPING),
    ])
    assert effs == [Show(STATE_TYPING, TYPING_MSG), Show(STATE_OTP, OTP_ASK), Idle(), TypeCode("111111"), Idle(),
                    Idle(), AskAgain(OTP_REJECTED), TypeCode("222222"), Idle(), Show(STATE_TYPING, TYPING_MSG),
                    Idle(), LoggedIn("42")], effs


def case_cancel_while_checking_a_code() -> None:
    effs = _run([Poll(T, otp=True, shown=STATE_OTP), Poll(T + 1, otp=True, code="123456", shown=STATE_OTP),
                 Poll(T + 2, otp=True, shown=STATE_OTP), Poll(T + 3, cancel=True, otp=True, shown=STATE_OTP)])
    assert effs == [Idle(), TypeCode("123456"), Idle(), Idle(), Cancel()], effs
    assert _run([Poll(T, otp=True, code="1234567", shown=STATE_OTP), Poll(T + 1, expired=True)])[-1] == Expire("timed_out")


def case_cookie_with_2fa_showing_asks_for_the_code() -> None:
    assert login_step(Drive(), Poll(T, uid="7", otp=True, shown=STATE_TYPING)) == (Drive(), Show(STATE_OTP, OTP_ASK))
    assert login_step(Drive(), Poll(T, uid="7", otp=True, code="123456", shown=STATE_OTP)) == (Drive(), TypeCode("123456"))
    assert login_step(Drive(), Poll(T, uid="7", challenge=True, shown=STATE_TYPING)) == (Drive(uid_seen="7"), Idle())
    assert login_step(Drive(uid_seen="7"), Poll(T, uid="7", challenge=True, shown=STATE_TYPING)) == (Drive(uid_seen="7"), LoggedIn("7"))
    assert login_step(Drive(uid_seen="7"), Poll(T, uid="7", shown=STATE_OTP)) == (Drive(uid_seen="7"), LoggedIn("7"))
    assert login_step(Drive(uid_seen="7"), Poll(T, uid="7")) == (Drive(uid_seen="7"), LoggedIn("7"))
    st, eff = login_step(Drive(), Poll(T, uid="7", shown=STATE_TYPING))
    assert st == Drive(uid_seen="7") and eff == Idle()
    st, eff = login_step(st, Poll(T + 1, uid="7", otp=True, shown=STATE_TYPING))
    assert st == Drive() and eff == Show(STATE_OTP, OTP_ASK)
    st, eff = login_step(st, Poll(T + 2, uid="7", otp=True, code="654321", shown=STATE_OTP))
    assert eff == TypeCode("654321")
    st, eff = login_step(st, Typed(True, T + 3))
    st, eff = login_step(st, Poll(T + 5, uid="7", shown=STATE_OTP))
    assert st == Drive(T + 3, uid_seen="7") and eff == Idle()
    st, eff = login_step(st, Poll(T + 6, uid="7", shown=STATE_OTP))
    assert eff == LoggedIn("7"), eff


class _Page:
    def __init__(self, otp=False, challenge=False, info=None):
        self.otp, self.challenge, self.info = otp, challenge, info or {}

    def locator(self, sel):
        page = self

        class _L:
            first = None

        loc = _L()

        class _F:
            def is_visible(self_inner):
                return page.otp and "code" in sel

        loc.first = _F()
        return loc

    def evaluate(self, js):
        if "challenge-running" in js:
            return self.challenge
        return self.info

    @property
    def frames(self):
        return []


def case_poll_reads_the_code_screen_before_the_cookie() -> None:
    import remote_login_onlyfans as rof
    from types import SimpleNamespace
    job = SimpleNamespace(login=rof, _cancel=SimpleNamespace(is_set=lambda: False), expires_at=10 ** 12,
                          take_otp=lambda: None, state=STATE_TYPING)
    with_cookie = SimpleNamespace(cookies=lambda urls: [{"name": "auth_id", "value": "7"}])
    p = remote_login._poll(job, _Page(otp=True), with_cookie)
    assert p.uid == "7" and p.otp is True, p
    assert login_step(Drive(), p)[1] == Show(STATE_OTP, OTP_ASK)
    p = remote_login._poll(job, _Page(), with_cookie)
    assert p.uid == "7" and not p.otp
    st, eff = login_step(Drive(), p)
    assert st == Drive(uid_seen="7") and eff == Idle(), (st, eff)
    assert login_step(st, p)[1] == LoggedIn("7"), p


def case_capture_error_says_what_the_page_shows() -> None:
    import remote_login_onlyfans as rof
    assert remote_login.page_state(_Page(otp=True), rof) == "OnlyFans is still asking for the 2FA code"
    assert remote_login.page_state(_Page(challenge=True), rof) == "a human-verification check is still showing"
    got = remote_login.page_state(_Page(info={"path": "/", "fields": ["twofa/text/one-time-code", ""]}), rof)
    assert got == "the page at / (visible fields: twofa/text/one-time-code)", got
    assert remote_login.page_state(_Page(info={"path": "/my/chats/", "fields": []}), rof) == \
        "the page at /my/chats/ (visible fields: none)"
    src = (_harness._SERVICE / "remote_login_onlyfans.py").read_text()
    assert "try again" not in src.split("def wait_for_capture", 1)[1].split("def ", 1)[0]


def case_of_capture_requires_confirmed_session_and_no_otp() -> None:
    import time
    from types import SimpleNamespace
    import remote_login_onlyfans as rof

    class _Resp:
        def __init__(self, url: str, status: int, data: dict):
            self.url, self.status, self._data = url, status, data

        def json(self):
            return self._data

    class _CapPage(_Page):
        def __init__(self, resp, *, otp=False, cap_uid="777"):
            super().__init__(otp=otp)
            self._resp, self._cap_uid, self._listeners = resp, cap_uid, {}
            self.url = rof.OF_CHATS

        def on(self, event, fn):
            self._listeners.setdefault(event, []).append(fn)

        def remove_listener(self, event, fn):
            if event in self._listeners and fn in self._listeners[event]:
                self._listeners[event].remove(fn)

        def goto(self, url, **_k):
            self.url = url
            if self._resp is not None:
                for fn in list(self._listeners.get("response", ())):
                    fn(self._resp)

        def evaluate(self, js, *_a):
            if "__relayCapture" in js:
                return {"url": "https://onlyfans.com/api2/v2/users/me",
                        "headers": {"user-id": self._cap_uid, "x-bc": "bc", "x-of-rev": "r",
                                    "sign": "1:a:b:2", "time": "1"},
                        "rules": {"static_param": "SP"}}
            if "userAgent" in js:
                return "UA/2"
            return super().evaluate(js)

        def wait_for_timeout(self, _ms):
            return None

    ctx = SimpleNamespace(cookies=lambda urls: [{"name": "auth_id", "value": "777"}])
    job = SimpleNamespace(login=rof, _cancel=SimpleNamespace(is_set=lambda: False),
                          expires_at=time.time() + 600, state=STATE_TYPING)

    orig_wait, orig_s = remote_login.CAPTURE_WAIT_S, remote_login.POLL_S
    remote_login.CAPTURE_WAIT_S, remote_login.POLL_S = 0.05, 0.01
    try:
        for resp in (_Resp("https://onlyfans.com/api2/v2/users/me", 401, {"error": "unauth"}),
                     _Resp("https://onlyfans.com/api2/v2/users/me", 200, {"id": 999, "isAuth": True})):
            try:
                rof.capture(job, _CapPage(resp), ctx)
                raise AssertionError(f"accepted unverified response {resp.status} {resp._data}")
            except RuntimeError as e:
                assert "did not confirm the session" in str(e), e
        try:
            rof.capture(job, _CapPage(_Resp("https://onlyfans.com/api2/v2/users/me", 200, {"id": 777, "isAuth": True}),
                                      otp=True), ctx)
            raise AssertionError("accepted capture while OTP prompt was still visible")
        except remote_login.OtpPending:
            pass
    finally:
        remote_login.CAPTURE_WAIT_S, remote_login.POLL_S = orig_wait, orig_s

    uid, parsed = rof.capture(job, _CapPage(_Resp("https://onlyfans.com/api2/v2/users/me", 200, {"id": 777, "isAuth": True})), ctx)
    assert uid == "777" and parsed["headers"]["user-id"] == "777"


def case_late_otp_returns_to_otp_loop_and_caps_retries() -> None:
    from types import SimpleNamespace
    import remote_login_onlyfans as rof

    orig = (remote_login._serve, remote_login._type_credentials,
            remote_login._drive_until_logged_in, remote_login._capture_and_persist)
    drives, captures = [0], [0]

    def fake_serve(job, *, secrets, body):
        body(object(), object())

    def fake_drive(*_a, **_k):
        drives[0] += 1
        return "777"

    try:
        remote_login._serve = fake_serve
        remote_login._type_credentials = lambda *_a, **_k: None
        remote_login._drive_until_logged_in = fake_drive

        def fail_once_then_ok(*_a, **_k):
            captures[0] += 1
            if captures[0] == 1:
                raise remote_login.OtpPending()

        remote_login._capture_and_persist = fail_once_then_ok
        fake_job = SimpleNamespace(login=rof, email="a@b.c", set_state=lambda *_: None,
                                 _retry=SimpleNamespace(is_set=lambda: False))
        remote_login._run_login(fake_job, "pw")
        assert drives[0] == 2 and captures[0] == 2, (drives[0], captures[0])

        def always_otp(*_a, **_k):
            raise remote_login.OtpPending()

        remote_login._capture_and_persist = always_otp
        try:
            remote_login._run_login(fake_job, "pw")
            raise AssertionError("expected LoginFormError after 3 OtpPending retries")
        except remote_login.LoginFormError as e:
            assert "2FA" in str(e), e
    finally:
        (remote_login._serve, remote_login._type_credentials,
         remote_login._drive_until_logged_in, remote_login._capture_and_persist) = orig


_harness.run()
