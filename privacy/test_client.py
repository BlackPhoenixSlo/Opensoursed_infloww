from __future__ import annotations

import base64
import contextlib
import io
import json
import logging
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import privacy_client as pc

HERE = Path(__file__).resolve().parent
TMP_DIR = tempfile.TemporaryDirectory()
TMP = Path(TMP_DIR.name)
CREATOR = "10000001"


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def jwt(claims: dict) -> str:
    return ".".join([b64url(b'{"alg":"HS256","typ":"JWT"}'), b64url(json.dumps(claims).encode()),
                     b64url(b"synthetic-signature")])


TOKEN = jwt({"uid": int(CREATOR), "iat": 1, "exp": 21601})
REFRESH = "GET /auth/identity/refresh-token"
PROFILE = "GET /profile/Users"
IAT, LIFE = 1_800_000_000, 21600
DUE = IAT + LIFE // 2 + 60


def life_token(iat: int = IAT, uid: int = int(CREATOR), jti: str = "synthetic-a") -> str:
    return jwt({"uid": uid, "iat": iat, "exp": iat + LIFE, "jti": jti})


OLD = life_token()
NEW = life_token(DUE, jti="synthetic-b")


class Clock:
    def __init__(self, t: float):
        self.t = t

    def __call__(self) -> float:
        return self.t


class Resp:
    def __init__(self, status: int, body=None, text: str | None = None):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body) if text is None else text

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class FakeHttp:
    def __init__(self, responses: dict):
        self.responses = {k: list(v) for k, v in responses.items()}
        self.calls: list[tuple[str, dict]] = []
        self.timeouts: dict[str, list] = {}

    def request(self, method, url, headers=None, timeout=None, **_):
        assert url.startswith(pc.API_BASE + "/"), url
        key = f"{method} {url[len(pc.API_BASE):]}"
        self.calls.append((key, dict(headers or {})))
        self.timeouts.setdefault(key, []).append(timeout)
        got = self.responses[key].pop(0)
        if callable(got):
            got = got()
        if isinstance(got, Exception):
            raise got
        return got if isinstance(got, Resp) else Resp(200, got)


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def write(name: str, data) -> Path:
    p = TMP / name
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def identity(creator: str = CREATOR) -> Path:
    return write(f"identity-{creator}.json", {"creator": creator, "fan": "10000002", "other": ["Synthetic Name"]})


def whoami(http, *, ident=None, session=None):
    out, err = io.StringIO(), io.StringIO()
    session = session or write("session.json", {"token": TOKEN})
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = pc.main(["whoami", "--session", str(session), "--identity", str(ident or identity())], http=http)
    return rc, out.getvalue(), err.getvalue()


def profile(uid: int = int(CREATOR)) -> dict:
    return {"id": uid, "nickName": "Synthetic User", "name": "Synthetic User"}


def whoami_match_sends_bearer_only(fails):
    http = FakeHttp({"GET /profile/Users": [profile()]})
    rc, out, err = whoami(http)
    check(rc == 0, f"match: exit 0, got {rc}", fails)
    check(out == "identity: match\n", f"match: stdout {out!r}", fails)
    check(len(http.calls) == 1 and http.calls[0][1] == {"Authorization": f"Bearer {TOKEN}"},
          f"match: one GET with Bearer only, got {[sorted(h) for _, h in http.calls]}", fails)
    check(CREATOR not in out + err and TOKEN not in out + err, "match: id or token printed", fails)


def whoami_mismatch_exits_non_zero(fails):
    http = FakeHttp({"GET /profile/Users": [profile(10000002)]})
    rc, out, err = whoami(http)
    check(rc != 0, "mismatch: exit non-zero", fails)
    check(out == "identity: mismatch\n", f"mismatch: stdout {out!r}", fails)
    check("10000002" not in out + err and CREATOR not in out + err, "mismatch: id printed", fails)


def whoami_errors_exit_non_zero_without_values(fails):
    cases = {
        "401": FakeHttp({"GET /profile/Users": [Resp(401, {"message": "unauthorized"})]}),
        "network": FakeHttp({"GET /profile/Users": [ConnectionError("down")]}),
        "not json": FakeHttp({"GET /profile/Users": [Resp(200, None, text="<html>")]}),
    }
    for label, http in cases.items():
        rc, out, err = whoami(http)
        check(rc != 0, f"{label}: exit non-zero", fails)
        check(out == "", f"{label}: stdout must be empty, got {out!r}", fails)
        check(TOKEN not in err and CREATOR not in err, f"{label}: value in stderr", fails)
    rc, out, err = whoami(FakeHttp({}), ident=write("bad-identity.json", {"creator": CREATOR}))
    check(rc != 0 and out == "", "bad identity file: exit non-zero, no stdout", fails)
    rc, out, err = whoami(FakeHttp({}), session=write("empty-session.json", {}))
    check(rc != 0 and out == "", "session without token: exit non-zero, no stdout", fails)


def api_error_carries_status(fails):
    client = pc.PrivacyClient(pc.PrivacySession({"token": TOKEN}), http=FakeHttp({
        "GET /profile/Users": [Resp(401, {"message": "unauthorized"}), ConnectionError("down"),
                               Resp(200, None, text="<html>")]}))
    got = []
    for _ in range(3):
        try:
            client.get_profile()
        except pc.PrivacyAPIError as e:
            got.append(e.status_code)
    check(got == [401, 502, 502], f"status codes: want [401, 502, 502], got {got}", fails)
    check(pc.PrivacyAPIError("x").status_code == 502, "no response: 502", fails)
    check(pc.PrivacyAPIError("x", status_code=404).status_code == 404, "explicit status kept", fails)
    check(pc.PrivacyAPIError("x", status_code=404, response=Resp(429)).status_code == 429,
          "response status wins", fails)


def session_account_id_is_jwt_uid(fails):
    check(pc.PrivacySession({"token": TOKEN}).account_id == CREATOR, "account_id = uid claim as string", fails)
    for label, data in (("no token", {}), ("not a jwt", {"token": "opaque"}),
                        ("no uid", {"token": jwt({"sub": "x"})})):
        try:
            pc.PrivacySession(data)
        except pc.PrivacyAPIError:
            continue
        fails.append(f"session {label}: must raise PrivacyAPIError")


def only_transport_errors_become_502(fails):
    client = pc.PrivacyClient(pc.PrivacySession({"token": TOKEN}), http=FakeHttp({
        "GET /profile/Users": [TypeError("bug in caller"), TimeoutError("slow")]}))
    try:
        client.get_profile()
    except TypeError:
        pass
    except Exception as e:
        fails.append(f"TypeError must propagate, got {type(e).__name__}")
    else:
        fails.append("TypeError must propagate")
    try:
        client.get_profile()
    except pc.PrivacyAPIError as e:
        check(e.status_code == 502, f"transport error: 502, got {e.status_code}", fails)
    else:
        fails.append("transport error must raise PrivacyAPIError")


def library_import_leaves_sys_path_alone(fails):
    for mod in ("privacy_client", "privacy_shim", "bootstrap_from_capture"):
        code = f"import sys; before = list(sys.path); import {mod}; print(sys.path == before)"
        r = subprocess.run([sys.executable, "-c", code], cwd=HERE, capture_output=True, text=True, timeout=60)
        check(r.returncode == 0 and r.stdout.strip() == "True",
              f"import {mod}: sys.path untouched, got rc={r.returncode} {r.stdout.strip()!r} {r.stderr[-200:]!r}",
              fails)


def slow(resp, delay: float = 0.2):
    def respond():
        time.sleep(delay)
        return resp
    return respond


def refreshed(token: str = NEW) -> Resp:
    return Resp(200, {"token": token, "expiration": "2027-01-15T08:00:00.000Z"})


def bearers(http, key: str) -> list[str]:
    return [h.get("Authorization") for k, h in http.calls if k == key]


def refreshing(refresh: list, *, t: float = DUE, reads: int = 1, token: str = OLD, hook=None):
    clock = Clock(t)
    http = FakeHttp({REFRESH: refresh, PROFILE: [profile()] * reads})
    client = pc.PrivacyClient(pc.PrivacySession({"token": token}), http=http, now=clock, on_refresh=hook)
    return client, http, clock


def read_in_threads(client, n: int) -> list:
    barrier = threading.Barrier(n)
    errors: list = []

    def read():
        barrier.wait(5)
        try:
            client.get_profile()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=read) for _ in range(n)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(10)
    return errors


class LogCapture:
    def __enter__(self):
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        root = logging.getLogger()
        root.addHandler(self.handler)
        self.level = root.level
        root.setLevel(logging.DEBUG)
        return self

    def __exit__(self, *_exc):
        root = logging.getLogger()
        root.removeHandler(self.handler)
        root.setLevel(self.level)

    def text(self) -> str:
        return self.stream.getvalue()


def concurrent_reads_share_one_refresh(fails):
    hooked: list[str] = []
    client, http, _clock = refreshing([slow(refreshed())] * 8, reads=8, hook=hooked.append)
    errors = read_in_threads(client, 8)
    check(errors == [], f"refresh: reads raised {errors!r}", fails)
    check(bearers(http, REFRESH) == [f"Bearer {OLD}"], f"refresh: want 1 refresh with the old token, got "
          f"{len(bearers(http, REFRESH))}", fails)
    check(bearers(http, PROFILE) == [f"Bearer {NEW}"] * 8, "refresh: all 8 reads carry the new token", fails)
    check(hooked == [NEW], f"refresh: hook called once with the new token, got {len(hooked)}", fails)
    check(client.session.token == NEW and client.session.account_id == CREATOR, "refresh: session swapped", fails)
    check(all(t is not None and t <= 10 for t in http.timeouts.get(REFRESH, [])), "refresh: timeout <= 10 s", fails)


def failed_refresh_keeps_old_token_and_spaces_retries(fails):
    client, http, clock = refreshing([slow(Resp(500, None, text="SECRET-BODY"))] * 8 + [Resp(500, None)],
                                     reads=10)
    with LogCapture() as logs:
        errors = read_in_threads(client, 8)
        check(errors == [], f"failed refresh: reads raised {errors!r}", fails)
        check(len(bearers(http, REFRESH)) == 1,
              f"failed refresh: want 1 refresh, got {len(bearers(http, REFRESH))}", fails)
        check(bearers(http, PROFILE) == [f"Bearer {OLD}"] * 8, "failed refresh: reads use the old token", fails)
        clock.t += pc.REFRESH_RETRY_S - 1
        client.get_profile()
        check(len(bearers(http, REFRESH)) == 1, "failed refresh: no retry inside REFRESH_RETRY_S", fails)
        clock.t += 1
        client.get_profile()
    check(len(bearers(http, REFRESH)) == 2, "failed refresh: retried once REFRESH_RETRY_S passed", fails)
    check(client.session.token == OLD, "failed refresh: old token kept", fails)
    text = logs.text()
    check("refresh" in text, "failed refresh: logged", fails)
    for needle in (OLD, OLD.split(".")[1], CREATOR, "SECRET-BODY"):
        check(needle not in text, f"failed refresh: log leaked {needle[:12]!r}", fails)


def refresh_only_inside_the_due_window(fails):
    for label, t, token in (("before half-life", IAT + LIFE // 2 - 1, OLD), ("at exp", IAT + LIFE, OLD),
                            ("past exp", IAT + LIFE + 240, OLD), ("no exp/iat", DUE, jwt({"uid": int(CREATOR)})),
                            ("oversized iat", DUE, jwt({"uid": int(CREATOR), "iat": 10**400, "exp": 10**400 + 1}))):
        client, http, _clock = refreshing([refreshed()], t=t, token=token)
        client.get_profile()
        check(bearers(http, REFRESH) == [], f"{label}: 0 refresh requests", fails)
        check(bearers(http, PROFILE) == [f"Bearer {token}"], f"{label}: read carries the current token", fails)
    client, http, _clock = refreshing([refreshed()], t=IAT + LIFE // 2)
    client.refresh_if_due()
    check(len(bearers(http, REFRESH)) == 1, "exactly at half-life: due", fails)


class Nested(Resp):
    def __init__(self):
        super().__init__(200, None, text="[" * 100000)

    def json(self):
        return json.loads(self.text)


def crash_with_status(status: int) -> Exception:
    e = RuntimeError("transport")
    e.status_code = status
    return e


def refresh_failures_never_raise(fails):
    cases = {
        "uid mismatch": refreshed(life_token(DUE, uid=10000002, jti="synthetic-c")),
        "network": ConnectionError("down"),
        "not json": Resp(200, None, text="<html>"),
        "no token": Resp(200, {"expiration": "2027-01-15T08:00:00.000Z"}),
        "not a jwt": Resp(200, {"token": "opaque"}),
        "401": Resp(401, None, text=""),
        "too deep": Nested(),
        "crash with a status": crash_with_status(401),
    }
    for label, resp in cases.items():
        hooked: list[str] = []
        client, http, _clock = refreshing([resp], hook=hooked.append)
        with LogCapture() as logs:
            try:
                client.get_profile()
            except Exception as e:
                fails.append(f"{label}: read raised {type(e).__name__}")
        check(len(bearers(http, REFRESH)) == 1, f"{label}: one refresh attempt", fails)
        check(client.session.token == OLD and bearers(http, PROFILE) == [f"Bearer {OLD}"],
              f"{label}: old token kept", fails)
        check(hooked == [], f"{label}: hook not called", fails)
        check("10000002" not in logs.text() and OLD not in logs.text(), f"{label}: log leaked a value", fails)


def reader_mid_refresh_carries_new_token(fails):
    readers: list[threading.Thread] = []

    def respond():
        th = threading.Thread(target=client.get_profile)
        readers.append(th)
        th.start()
        time.sleep(0.2)
        return refreshed()

    client, http, clock = refreshing([Resp(500, None), respond], reads=3)
    with LogCapture():
        client.get_profile()
        clock.t += pc.REFRESH_RETRY_S
        client.get_profile()
    for th in readers:
        th.join(5)
    check(len(readers) == 1 and len(bearers(http, REFRESH)) == 2, "mid-refresh: failed attempt then one retry", fails)
    check(bearers(http, PROFILE) == [f"Bearer {OLD}", f"Bearer {NEW}", f"Bearer {NEW}"],
          "mid-refresh: a reader arriving during the retry carries the new token", fails)


def raising_hook_still_swaps(fails):
    def hook(_token):
        raise RuntimeError(f"disk full {NEW}")

    client, http, _clock = refreshing([refreshed()], hook=hook)
    with LogCapture() as logs:
        try:
            client.get_profile()
        except Exception as e:
            fails.append(f"raising hook: read raised {type(e).__name__}")
    check(client.session.token == NEW and bearers(http, PROFILE) == [f"Bearer {NEW}"],
          "raising hook: token swapped, read used it", fails)
    check("RuntimeError" in logs.text() and NEW not in logs.text() and "disk full" not in logs.text(),
          "raising hook: logged by type only", fails)


def main() -> int:
    fails: list[str] = []
    for case in (whoami_match_sends_bearer_only, whoami_mismatch_exits_non_zero,
                 whoami_errors_exit_non_zero_without_values, api_error_carries_status,
                 session_account_id_is_jwt_uid, only_transport_errors_become_502,
                 library_import_leaves_sys_path_alone, concurrent_reads_share_one_refresh,
                 failed_refresh_keeps_old_token_and_spaces_retries, refresh_only_inside_the_due_window,
                 refresh_failures_never_raise, raising_hook_still_swaps,
                 reader_mid_refresh_carries_new_token):
        case(fails)
    for f in fails:
        print(f"FAIL {f}")
    print(f"test_client: {len(fails)} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
