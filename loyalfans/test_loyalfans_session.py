from __future__ import annotations

import base64
import importlib.util
import json
import stat
import sys
import tempfile
import threading
import traceback
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "service"))
sys.path.insert(0, str(HERE))

import loyalfans_session
from loyalfans_session import LoyalFansSession, SessionFileError, save, token_claims

NOW = 1_800_000_000
HOUR = 3600
UA = "Mozilla/5.0 (synthetic)"
SUB = "synthetic-sub"
UID = "synthetic-uid"
SLUG = "synthetic-slug"


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def jwt(claims: object) -> str:
    return ".".join([b64url(b'{"alg":"HS256","typ":"JWT"}'), b64url(json.dumps(claims).encode()),
                     b64url(b"synthetic-signature")])


def token(hours_left: float, sub: object = SUB, jti: str = "a") -> str:
    return jwt({"sub": sub, "exp": int(NOW + hours_left * HOUR), "iat": NOW - HOUR, "jti": jti})


def saved(path: Path, tok: str, **over: str) -> dict:
    return save(path, **{"token": tok, "user_agent": UA, "uid": UID, "slug": SLUG, "now": NOW, **over})


def refusal(fn) -> Exception:
    try:
        fn()
    except Exception as e:
        return e
    raise AssertionError("nothing was raised")


def spill(e: BaseException | None) -> str:
    text = ""
    while e is not None:
        text += "".join(traceback.format_exception(e)) + repr(e) + repr(vars(e))
        e = e.__cause__ or e.__context__
    return text


def test_saved_file_holds_exactly_the_agreed_fields_and_is_private() -> None:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "loyalfans_session.json"
        tok = token(24)
        saved(path, tok)
        assert json.loads(path.read_text()) == {
            "schema": 1, "generation": 0, "token": tok, "user_agent": UA, "uid": UID, "slug": SLUG,
            "captured_at": NOW, "refreshed_at": None}
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert [p.name for p in Path(d).iterdir()] == ["loyalfans_session.json"]
        assert LoyalFansSession(path).read()["token"] == tok


def test_relink_replaces_the_file_whole_and_moves_the_generation() -> None:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "loyalfans_session.json"
        saved(path, token(24))
        path.chmod(0o644)
        saved(path, token(24, jti="b"))
        assert json.loads(path.read_text())["generation"] == 1
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        path.write_text("{broken")
        saved(path, token(24, jti="c"))
        assert LoyalFansSession(path).read()["token"] == token(24, jti="c")


def test_a_relink_from_another_process_outlives_a_refresh_caught_mid_write() -> None:
    spec = importlib.util.spec_from_file_location("loyalfans_session_of_another_process", loyalfans_session.__file__)
    other = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(other)
    write = loyalfans_session.write_atomic
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "loyalfans_session.json"
        seen = saved(path, token(1))
        relinked = threading.Event()

        def relink() -> None:
            other.save(path, token=token(48, jti="relink"), user_agent=UA, uid=UID, slug=SLUG, now=NOW)
            relinked.set()

        relinking = threading.Thread(target=relink)

        def caught(*a: object, **kw: object) -> None:
            relinking.start()
            relinked.wait(0.5)
            write(*a, **kw)

        with mock.patch.object(loyalfans_session, "write_atomic", caught):
            LoyalFansSession(path).refresh(
                seen, lambda _seen: (200, {"success": True, "token": token(24, jti="refresh")}), lambda: NOW)
        relinking.join(10)
        assert relinked.is_set() and LoyalFansSession(path).read()["token"] == token(48, jti="relink")
        assert [p.name for p in Path(d).iterdir()] == ["loyalfans_session.json"]


def test_a_file_that_is_not_a_session_is_refused_by_field_and_never_quoted() -> None:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "loyalfans_session.json"
        good = saved(path, token(24))
        cases: list[tuple[str, object]] = [
            ("file", b"{broken planted-secret"), ("file", b"[" * 100_000), ("file", b"\xff planted-secret"),
            ("file", ["planted-secret"]), ("schema", {**good, "schema": 2}), ("schema", {**good, "schema": True}),
            ("generation", {**good, "generation": -1}), ("captured_at", {**good, "captured_at": "planted-secret"}),
            ("refreshed_at", {**good, "refreshed_at": "planted-secret"}),
            ("captured_at", {**good, "captured_at": float("nan")}), ("refreshed_at", {**good, "refreshed_at": float("nan")}),
            ("refreshed_at", {**good, "refreshed_at": float("inf")}), ("captured_at", {**good, "captured_at": 10**400}),
            ("extra", {**good, "adt": {"pk": "planted-secret"}}),
        ]
        for value in ("", None, 5, "planted-secret\nx", "planted secret", "planted-secret", token(24) + "\nplanted-secret",
                      token(24) + "\u00e9", jwt({"sub": SUB}), jwt({"exp": NOW + HOUR})):
            cases.append(("token", {**good, "token": value}))
        for field in ("user_agent", "uid", "slug"):
            cases += [(field, {**good, field: v}) for v in ("", None, "planted-secret\r\nx")]
        cases.append(("slug", {**good, "slug": "planted-secret" * 10}))
        cases += [(k, {f: v for f, v in good.items() if f != k}) for k in good]
        for field, doc in cases:
            path.write_bytes(doc if isinstance(doc, bytes) else json.dumps(doc).encode())
            e = refusal(LoyalFansSession(path).read)
            assert type(e) is SessionFileError and e.field == field, (field, type(e), getattr(e, "field", None))
            assert "planted" not in spill(e), field
        path.unlink()
        e = refusal(LoyalFansSession(path).read)
        assert type(e) is SessionFileError and (e.field, e.problem) == ("file", "missing")


def test_a_bad_relink_is_refused_before_the_old_file_is_touched() -> None:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "loyalfans_session.json"
        saved(path, token(24))
        before = path.read_bytes()
        bad = "planted secret"
        e = refusal(lambda: saved(path, bad))
        assert type(e) is SessionFileError and "planted" not in spill(e)
        assert path.read_bytes() == before


def test_claims_are_read_without_the_signature_and_junk_reads_as_unknown() -> None:
    assert token_claims(jwt({"sub": "s", "exp": NOW})) == (NOW, "s")
    assert token_claims(jwt({"sub": 12, "exp": NOW + 0.5})) == (NOW + 0.5, "12")
    for junk in ("opaque", "a.b.c", "a.e30.c", "..", "a.\u00e9\u00e9.c", jwt([1]), jwt(None), jwt("x"),
                 "a." + b64url(b"\xff\xfe") + ".c", "a." + b64url(b"[" * 100_000) + ".c",
                 jwt({"sub": True, "exp": True}), jwt({"sub": "", "exp": "1"}), jwt({"sub": {}, "exp": -1}),
                 "a." + b64url(b'{"exp": NaN}') + ".c", "a." + b64url(b'{"exp": 1e999}') + ".c"):
        assert token_claims(junk) == (None, None), junk[:20]
