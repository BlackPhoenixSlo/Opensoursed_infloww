from __future__ import annotations

import json
import re
import sys
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DAY = range(1767312000, 1767398400)
FORBIDDEN_KEYS = {"adt", "pk", "sk", "balance", "authorization", "cookie", "setcookie", "token", "accesstoken",
                  "refreshtoken", "email", "password", "secret"}
KEY = re.compile(r"[a-z]+([_-][a-z]+)*|_membership|httpCode|dateKey")
MESSAGE_ID = re.compile(r"([0-9a-f]{8})0{13}[0-9a-f]{3}")
WORDS = {
    "synthetic-user", "Synthetic User", "synthetic message", "synthetic-page-token",
    "creator", "fan", "member", "model", "image", "image/jpeg", "all", "public", "global", "individual", "UTC",
    "private-message", "private-message-seen", "private-message-reaction", "private-edit-message",
    "private-delete-message", "private-live-typing", "subscription", "message", "offline_tip", "lcm",
    "clip_store", "bundle", "audio_store", "post_photo", "post_video", "post_audio",
}
FORMS = re.compile("|".join((
    r"SYNTHETIC-(fan|creator)-uid-0{10,}[0-9a-f]{2}",
    r"00000000-0000-4000-8000-0{10}[0-9]{2}",
    r"1001_2002",
    r"2026-01-02( [0-9]{2}:[0-9]{2}:[0-9]{2}|T[0-9]{2}:[0-9]{2}:[0-9]{2}\.0{6}Z)?",
    r"https://public-cdn2\.loyalfans\.com/synthetic/[a-z_-]+\.jpg",
    r"https://lcm-cdn2\.loyalfans\.com/synthetic/[a-z_-]+\.jpg"
    r"\?Expires=1767344645&Signature=synthetic&Key-Pair-Id=synthetic",
)))


def _made_up(key: str, value: str) -> bool:
    if value in WORDS or value == f"synthetic {key}" or FORMS.fullmatch(value):
        return True
    if m := MESSAGE_ID.fullmatch(value):
        return int(m[1], 16) in DAY
    return key == "timestamp" and re.fullmatch(r"[0-9]{13}", value) is not None and int(value) // 1000 in DAY


def _object(pairs):
    if len({k for k, _ in pairs}) != len(pairs):
        raise ValueError("duplicate key")
    return dict(pairs)


def _walk(value, where, key=""):
    if isinstance(value, dict):
        for k, v in value.items():
            if not KEY.fullmatch(k) or len(k) > 30:
                yield f"{where}: key is not a field name"
            elif re.sub(r"[-_]", "", k) in FORBIDDEN_KEYS:
                yield f"{where}.{k}: forbidden key"
            yield from _walk(v, f"{where}.{k}", k)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _walk(v, f"{where}[{i}]", key)
    elif isinstance(value, str):
        if value and not _made_up(key, value):
            yield f"{where}: string is not a known made-up value"
    elif value is not None and abs(value) > 9999:
        yield f"{where}: number too large to be made up"


def leaks(name: str, text: str) -> list[str]:
    try:
        return list(_walk(json.loads(text, object_pairs_hook=_object), name))
    except ValueError as e:
        return [f"{name}: {type(e).__name__}"]


_SIGNED = "https://lcm-cdn2.loyalfans.com/synthetic/a.jpg?Expires=1767344645&Signature=synthetic&Key-Pair-Id=synthetic"
PLANTED = {
    "jwt": '{"x": "eyJhbGciOi.x.y"}',
    "token": '{"token": "synthetic"}',
    "refresh-token": '{"refresh_token": "secret123"}',
    "upload-keys": '{"adt": {}}',
    "balance": '{"balance": 1}',
    "email": '{"note": "someone' + '@gmail.com"}',
    "uuid": '{"request_id": "1b4e28ba-2fa1-41d2-883f-0016d3cca427"}',
    "message-id": '{"uid": "6b2ddac0555443418f7c0000"}',
    "message-id-same-day": '{"uid": "69573865555443418f7c0000"}',
    "message-id-in-text": '{"message": "synthetic 6b2ddac0555443418f7c0000"}',
    "user-id": '{"to_user_id": "aB3-dE6fG9hJ2kL5mN8pQ1rS4tU7vW0xY3zA6bC9dE2"}',
    "user-id-in-room": '{"room": "user:aB3-dE6fG9hJ2kL5mN8pQ1rS4tU7vW0xY3zA6bC9dE2"}',
    "user-id-as-key": '{"aB3-dE6fG9hJ2kL5mN8pQ1rS4tU7vW0xY3zA6bC9dE2": 1}',
    "conversation-id": '{"mid": "4567123_8912345"}',
    "numeric-id": '{"id": 4567123}',
    "numeric-id-string": '{"id": "4567123"}',
    "receipt-time": '{"created_at": "2026-12-25T10:20:30.000000Z"}',
    "receipt-id": '{"id": "6b2ddac0555443418f7c0000"}',
    "timestamp": '{"timestamp": "1766650000123"}',
    "name": '{"display_name": "Someone Real"}',
    "name-behind-synthetic": '{"name": "synthetic Someone Real"}',
    "username": '{"username": "realhandle"}',
    "bio": '{"bio": "hello there"}',
    "text": '{"message": "hey you"}',
    "page-token": '{"page_token": "YWJjZA=="}',
    "root-string": '"Someone Real"',
    "list-item": '{"tags": ["Someone Real"]}',
    "duplicate-key": '{"name": "Someone Real", "name": "synthetic-user"}',
    "signature": '{"asset": "%s"}' % _SIGNED.replace("Signature=synthetic", "Signature=abc"),
    "signature-twice": '{"asset": "%s"}' % _SIGNED.replace("Signature=", "Signature=abc&Signature="),
    "no-scheme": '{"asset": "%s"}' % _SIGNED.removeprefix("https:"),
    "path-climb": '{"asset": "%s"}' % _SIGNED.replace("/a.jpg", "/../real.jpg"),
    "real-path": '{"asset": "https://lcm-cdn2.loyalfans.com/ab/messages/c"}',
    "other-host": '{"asset": "%s"}' % _SIGNED.replace("loyalfans.com", "loyalfans.com.evil.test"),
}


def test_fixtures_are_clean() -> None:
    files = sorted(FIXTURES.rglob("*"))
    assert files, "empty fixture set"
    assert not [f.name for f in files if f.suffix != ".json"], "only JSON fixtures"
    found = [leak for f in files for leak in leaks(f.name, f.read_text())]
    assert not found, found


def test_planted_leaks_are_caught() -> None:
    missed = [label for label, text in PLANTED.items() if not leaks(label, text)]
    assert not missed, missed
    assert not leaks("clean", '{"asset": "%s"}' % _SIGNED)


if __name__ == "__main__":
    for check in (test_fixtures_are_clean, test_planted_leaks_are_caught):
        try:
            check()
        except AssertionError as e:
            print(f"  FAIL {check.__name__}: {e}", file=sys.stderr)
            raise SystemExit(1)
    print(f"loyalfans fixture guard: fixtures clean, {len(PLANTED)} planted leaks caught")
