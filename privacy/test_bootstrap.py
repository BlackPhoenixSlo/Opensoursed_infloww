from __future__ import annotations

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service"))

import bootstrap_from_capture as bc  # noqa: E402
from test_client import CREATOR, FakeHttp, Resp, jwt, profile  # noqa: E402

TMP_DIR = tempfile.TemporaryDirectory()
TMP = Path(TMP_DIR.name)
OLD = jwt({"uid": int(CREATOR), "iat": 1})
NEW = jwt({"uid": int(CREATOR), "iat": 2})
OTHER_HOST = jwt({"uid": int(CREATOR), "iat": 3})
PRIOR = {"token": "prior-session-marker"}


def check(cond, label, fails):
    if not cond:
        fails.append(label)


def capture(name: str, rows: list) -> Path:
    d = TMP / name
    d.mkdir()
    with (d / "http.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
    return d


def hop(url: str, t: float, headers: dict, method: str = "GET") -> dict:
    return {"url": url, "method": method, "headers": headers, "postData": None, "type": "XHR", "t": t,
            "status": 200, "respHeaders": {}}


ROWS = [
    hop("https://service.privacy.com.br/profile/Users", 10.0, {"authorization": f"Bearer {OLD}"}),
    "not json",
    hop("https://service.privacy.com.br/chat/rooms?page=1", 30.0,
        {"Authorization": f"Bearer {NEW}", "Cookie": "a=b", "x-request-id": "synthetic"}),
    hop("https://privacy.com.br/api/session", 40.0, {"authorization": f"Bearer {OTHER_HOST}"}),
    hop("https://service.privacy.com.br/media/avatar/1", 50.0, {"accept": "image/*"}),
    hop("https://service.privacy.com.br/chat/rooms?page=2", 20.0, {"AUTHORIZATION": f"Bearer {OLD}"}),
]

IDENTITY = TMP / "identity.json"
IDENTITY.write_text(json.dumps({"creator": CREATOR, "fan": "10000002", "other": ["Synthetic Name"]}))


def run(cap: Path, out: Path, http) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        rc = bc.main(["--capture", str(cap), "--identity", str(IDENTITY), "--out", str(out)], http=http)
    return rc, buf.getvalue()


def with_prior(name: str) -> Path:
    out = TMP / name / "privacy_session.json"
    out.parent.mkdir(parents=True)
    out.write_text(json.dumps(PRIOR))
    return out


def writes_newest_token_only_0600(fails):
    cap = capture("good", ROWS)
    out = with_prior("good-out")
    http = FakeHttp({"GET /profile/Users": [profile()]})
    rc, text = run(cap, out, http)
    check(rc == 0, f"good: exit 0, got {rc}: {text}", fails)
    check(json.loads(out.read_text()) == {"token": NEW}, "good: session holds exactly the newest token", fails)
    check(stat.S_IMODE(os.stat(out).st_mode) == 0o600, f"good: mode {oct(os.stat(out).st_mode)}", fails)
    check(http.calls and http.calls[0][1] == {"Authorization": f"Bearer {NEW}"},
          "good: identity checked with the new token before writing", fails)
    check(NEW not in text and CREATOR not in text, "good: token or id printed", fails)


def wrong_identity_leaves_prior(fails):
    out = with_prior("wrong-out")
    rc, text = run(capture("wrong", ROWS), out, FakeHttp({"GET /profile/Users": [profile(10000002)]}))
    check(rc != 0, "wrong identity: exit non-zero", fails)
    check(json.loads(out.read_text()) == PRIOR, "wrong identity: prior file changed", fails)
    check("10000002" not in text, "wrong identity: id printed", fails)


def failed_identity_call_leaves_prior(fails):
    out = with_prior("err-out")
    rc, _ = run(capture("err", ROWS), out, FakeHttp({"GET /profile/Users": [Resp(401, {"m": "x"})]}))
    check(rc != 0 and json.loads(out.read_text()) == PRIOR, "identity 401: non-zero, prior untouched", fails)


def failed_write_leaves_prior(fails):
    out = with_prior("ro-out")
    os.chmod(out.parent, 0o500)
    try:
        rc, text = run(capture("ro", ROWS), out, FakeHttp({"GET /profile/Users": [profile()]}))
    finally:
        os.chmod(out.parent, 0o700)
    check(rc != 0, "failed write: exit non-zero", fails)
    check(json.loads(out.read_text()) == PRIOR, "failed write: prior file changed", fails)
    check(sorted(p.name for p in out.parent.iterdir()) == ["privacy_session.json"], "failed write: temp left", fails)
    check(NEW not in text, "failed write: token printed", fails)


def no_bearer_writes_nothing(fails):
    out = TMP / "none-out" / "privacy_session.json"
    rc, _ = run(capture("none", [ROWS[3], ROWS[4]]), out, FakeHttp({}))
    check(rc != 0 and not out.exists(), "no Bearer request: non-zero, no file", fails)


def refuses_out_inside_repo(fails):
    out = Path(bc.__file__).resolve().parent / "privacy_session.json"
    rc, _ = run(capture("inrepo", ROWS), out, FakeHttp({"GET /profile/Users": [profile()]}))
    check(rc != 0 and not out.exists(), "out inside the repo: refused, no file", fails)


def malformed_url_row_is_skipped_silently(fails):
    secret = "synthcreator-qz.example.test"
    rows = [hop(f"https://[{secret}/chat/rooms", 60.0, {"authorization": f"Bearer {OTHER_HOST}"}), *ROWS]
    out = with_prior("badurl-out")
    rc, text = run(capture("badurl", rows), out, FakeHttp({"GET /profile/Users": [profile()]}))
    check(rc == 0, f"malformed URL row: skipped, still exit 0, got {rc}: {text[-200:]!r}", fails)
    check(json.loads(out.read_text()) == {"token": NEW}, "malformed URL row: token taken from the valid rows", fails)
    check(secret not in text and OTHER_HOST not in text, "malformed URL row: value from the row in output", fails)
    check("unparseable URL" in text, f"malformed URL row: fixed diagnostic, got {text!r}", fails)


def recorder_capture_feeds_bootstrap(fails):
    import asyncio
    sys.path.append(str(Path(__file__).resolve().parents[1] / "fansly" / "capture"))
    os.environ["CAPTURE_SITE"] = "privacy"
    import record

    class Cdp:
        async def send(self, method, params=None, session_id=None, timeout=10.0):
            return {"body": "{}", "base64Encoded": False}

    d = TMP / "recorded"
    d.mkdir()
    rec = record.Recorder(d, verbose=False, gate_ports=TMP / "no-gate.json")
    url = "https://service.privacy.com.br/chat/rooms?page=1"

    async def go():
        for rid, token in (("r1", OLD), ("r2", NEW)):
            for method, params in (
                    ("Network.requestWillBeSent", {"requestId": rid, "type": "XHR", "request": {
                        "url": url, "method": "GET", "headers": {"Authorization": f"Bearer {token}"}}}),
                    ("Network.responseReceived", {"requestId": rid, "type": "XHR", "response": {
                        "status": 200, "headers": {}, "mimeType": "application/json"}, "hasExtraInfo": False}),
                    ("Network.loadingFinished", {"requestId": rid})):
                await record.handle(Cdp(), rec, method, params, "S1")
    asyncio.run(go())
    rec.close()
    check(NEW not in (d / "http.jsonl").read_text(), "recorder: http.jsonl holds the raw Bearer", fails)
    out = with_prior("recorded-out")
    rc, text = run(d, out, FakeHttp({"GET /profile/Users": [profile()]}))
    check(rc == 0 and json.loads(out.read_text()) == {"token": NEW},
          f"recorder -> bootstrap: the newest recorded Bearer is the session: {rc} {text}", fails)
    creds = [f for f in d.iterdir() if NEW in f.read_text()]
    check(all(stat.S_IMODE(os.stat(f).st_mode) == 0o600 for f in creds),
          f"recorder: the file holding the raw Bearer is 0600: {[(f.name, oct(os.stat(f).st_mode)) for f in creds]}",
          fails)


def main() -> int:
    fails: list[str] = []
    for case in (writes_newest_token_only_0600, wrong_identity_leaves_prior, failed_identity_call_leaves_prior,
                 failed_write_leaves_prior, no_bearer_writes_nothing, refuses_out_inside_repo,
                 malformed_url_row_is_skipped_silently, recorder_capture_feeds_bootstrap):
        case(fails)
    for f in fails:
        print(f"FAIL {f}")
    print(f"test_bootstrap: {len(fails)} failure(s)")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
