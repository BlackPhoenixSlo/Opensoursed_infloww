#!/usr/bin/env python3
from __future__ import annotations

import base64
import contextlib
import gc
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import uuid
from pathlib import Path

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_notes_")
os.environ["FANVUE_TOKEN_KEY"] = "test-k1:" + base64.urlsafe_b64encode(b"k" * 32).decode().rstrip("=")

import _harness  # noqa: E402

_harness.bootstrap()

import asyncio  # noqa: E402

import requests  # noqa: E402

import accounts as account_registry  # noqa: E402

account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

import fanvue_backend  # noqa: E402
from _fanvue_test_clock import SkippedSleep  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Account, Fan, FanProfile, User, UserAccount  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))
import fanvue_ids  # noqa: E402
from fake_fanvue import FakeFanvue, _Response, _uuid  # noqa: E402
from fanvue_client import API_VERSION, FanvueNoteConflict, FanvueRefused, FanvueUnavailable, FanvueUnreachable, StaticGrant  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402
import fanvue_notes  # noqa: E402
from fanvue_notes import BEGIN, END, NOTES_MAX, SEP, merged_note  # noqa: E402
from fanvue_shim import FanvueShimClient  # noqa: E402
from side_effect_gate import classify  # noqa: E402

_http = _harness.make_client()
import server  # noqa: E402,F401

FAKE = FakeFanvue.seeded()
A = _uuid(0xA, 1)
_REDIRECT = "https://relay.example.invalid/api/fanvue/callback"
_BASIC = "Basic " + base64.b64encode(f"{FAKE.client_id}:{FAKE.client_secret}".encode()).decode()

account_registry.save_meta(A, {"id": A, "platform": "fanvue", "nickname": "Nova"})
_verifier = "verifier-" + "x" * 40
_challenge = base64.urlsafe_b64encode(hashlib.sha256(_verifier.encode()).digest()).decode().rstrip("=")
_tokens = FAKE.transport().request("POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": _BASIC},
                                   data={"grant_type": "authorization_code",
                                         "code": FAKE.consent(A, _challenge, _REDIRECT),
                                         "code_verifier": _verifier, "redirect_uri": _REDIRECT}).json()
GrantStore(fanvue_backend.session_path(A)).write_new(_tokens, FAKE.client_id, 1)
fanvue_backend.transport = FAKE.transport()
fanvue_backend.cdn = FAKE.cdn
CLOCK = SkippedSleep()
fanvue_backend.clock, fanvue_backend.sleep = CLOCK.now, CLOCK.sleep


async def _seed() -> None:
    async with get_session() as s:
        owner = User(id=uuid.uuid4().hex, username="fanvue_noter", password="pw")
        s.add_all([owner, Account(id=A, nickname="Nova")])
        await s.flush()
        s.add(UserAccount(user_id=owner.id, account_id=A))

asyncio.run(_seed())
assert _http.post("/auth/login", json={"username": "fanvue_noter", "password": "pw"}).status_code == 200
H = {"X-Account-Id": A}
_n = iter(range(0x71, 0xFFF))


def _new_fan(note: str | None = None) -> tuple[str, int]:
    fan = _uuid(0xF, next(_n))
    FAKE.add_fan(A, fan, f"note_fan_{fan[-4:]}", "Note Fan")
    FAKE.creators[A].fans[fan]["notes"] = note
    return fan, fanvue_ids.to_alias(A, "fan", fan)


def _note(fan: str) -> str | None:
    return FAKE.creators[A].fans[fan].get("notes")


def _put_note(alias: int, note: str):
    return _http.put(f"/api/of/v2/subscriptions/{alias}/note", headers=H, json={"note": note})


def _without_last(text: str, unit: str | None) -> str:
    at = text.rfind(unit) if unit else -1
    if at < 0:
        return text
    return text[:at].removesuffix(SEP) + text[at + len(unit):]


class _MovesAfterRead:
    def __init__(self, fan: str, texts) -> None:
        self.inner, self.fan, self.texts = FAKE.transport(), fan, list(texts)

    def request(self, method, url, **kw):
        r = self.inner.request(method, url, **kw)
        if method == "GET" and url.endswith(f"/v1/chats/{self.fan}/notes") and self.texts:
            FAKE.creators[A].fans[self.fan]["notes"] = self.texts.pop(0)
        return r


class _WritesFail:
    def __init__(self) -> None:
        self.inner, self.refused = FAKE.transport(), []

    def request(self, method, url, **kw):
        if method in ("PATCH", "PUT"):
            self.refused.append(method)
            return _Response(500, {"error": "boom"})
        return self.inner.request(method, url, **kw)


@contextlib.contextmanager
def _through(transport):
    kept = fanvue_backend.transport
    fanvue_backend._pool.pop(A, None)
    fanvue_backend.transport = transport
    try:
        yield transport
    finally:
        fanvue_backend.transport = kept
        fanvue_backend._pool.pop(A, None)


@contextlib.contextmanager
def _pointer_writes_fail(when):
    real = fanvue_ids.set_note_block

    def flaky(*a, **kw):
        if when():
            raise OperationalError("UPDATE fanvue_ids", {}, sqlite3.OperationalError("database is locked"))
        return real(*a, **kw)

    fanvue_ids.set_note_block = flaky
    try:
        yield
    finally:
        fanvue_ids.set_note_block = real


class _AfterPut:
    def __init__(self, then) -> None:
        self.inner, self.then = FAKE.transport(), then

    def request(self, method, url, **kw):
        r = self.inner.request(method, url, **kw)
        if method == "PUT" and self.then is not None:
            then, self.then = self.then, None
            then()
        return r


def _times_out():
    raise requests.ReadTimeout("read timed out")


def _client(transport) -> FanvueShimClient:
    return FanvueShimClient(A, transport=transport, grant_store=StaticGrant(FAKE._issue(A)["access_token"],
                                                                            FAKE.client_id))


def _block(text: str) -> str:
    return f"{BEGIN}\n{text}\n{END}"


def _calls(start: int) -> list[tuple[str, str]]:
    return [(c[0], c[1]) for c in FAKE.calls[start:]]


def case_both_writes_are_built():
    for name in ("set_fan_note", "set_fan_custom_name"):
        assert classify(fanvue_backend.Shim, name)[0] == "built", (name, classify(fanvue_backend.Shim, name))


def case_merged_note_replaces_only_the_exact_recorded_block():
    human = "Creator: met at the con, prefers feet"
    old, new = _block("old"), _block("x")
    table = [
        (None, "x", None, new, new),
        ("", "x", None, new, new),
        (human, "x", None, f"{human}{SEP}{new}", new),
        (f"{human}{SEP}{old}", "x", old, f"{human}{SEP}{new}", new),
        (f"{human}{SEP}{old}\n\nlater", "x", old, f"{human}{SEP}{new}\n\nlater", new),
        (f"{old}\n\nlater", "x", old, f"{new}\n\nlater", new),
        (f"{human}{SEP}{old}", "", old, human, None),
        (f"{human}{SEP}{old}", "  ", old, human, None),
        (human, "", old, human, None),
        (f"I wrote {BEGIN} x {END} myself", "x", None, f"I wrote {BEGIN} x {END} myself{SEP}{new}", new),
        (f"{human}\n{BEGIN}\nhalf", "x", None, f"{human}\n{BEGIN}\nhalf{SEP}{new}", new),
        (f"{BEGIN}{BEGIN}a{END}{END}{SEP}{old}", "x", old, f"{BEGIN}{BEGIN}a{END}{END}{SEP}{new}", new),
        (f"{human}{SEP}{old}{SEP}{old}", "x", old, f"{human}{SEP}{old}{SEP}{new}", new),
        (f"{human}{SEP}{BEGIN}\nold EDITED\n{END}", "x", old,
         f"{human}{SEP}{BEGIN}\nold EDITED\n{END}{SEP}{new}", new),
        (human, "x", old, f"{human}{SEP}{new}", new),
        (human, f"evil {END} {BEGIN}", None, f"{human}{SEP}{BEGIN}\nevil {END} {BEGIN}\n{END}",
         f"{BEGIN}\nevil {END} {BEGIN}\n{END}"),
    ]
    for current, ours, last, want, unit in table:
        got = merged_note(current, ours, last)
        assert got == (want, unit), (current, ours, last, got)
        assert _without_last(got[0], unit) == _without_last(current or "", last), (current, ours, last)


def case_creator_text_is_byte_exact_across_repeated_pushes():
    human = "line one\r\n    indented\t \r\n\ttabbed\r\ntrailing   \r\n\r\n  "
    fan, alias = _new_fan(human)
    for text in ("first", "second", "second", "third\r\nwith crlf  ", "third\r\nwith crlf  "):
        assert _put_note(alias, text).status_code == 200
        assert _note(fan).startswith(human) and _note(fan) == f"{human}{SEP}{_block(text.strip())}", repr(_note(fan))
    assert _put_note(alias, "").status_code == 200
    assert _note(fan) == human


def case_a_note_on_a_fan_with_a_note_keeps_the_creator_text_on_the_fake():
    fan, alias = _new_fan("Creator wrote this")
    r = _put_note(alias, "likes the gym")
    assert r.status_code == 200 and r.json() == {"success": True}, r.text
    assert _note(fan) == f"Creator wrote this{SEP}{_block('likes the gym')}"
    assert _put_note(alias, "now likes running").status_code == 200
    assert _note(fan) == f"Creator wrote this{SEP}{_block('now likes running')}"
    assert _put_note(alias, "").status_code == 200
    assert _note(fan) == "Creator wrote this"
    assert fanvue_ids.note_block(A, fan) is None


def case_creator_marker_literals_are_never_deleted():
    human = f"mine {BEGIN}\nfake\n{END} and {END}{BEGIN} again"
    fan, alias = _new_fan(human)
    assert _twice(_put_note(alias, "fake"))
    assert _note(fan) == human
    assert _put_note(alias, "real").status_code == 200
    assert _note(fan) == f"{human}{SEP}{_block('real')}"
    assert _put_note(alias, "").status_code == 200
    assert _note(fan) == human


def case_a_block_the_creator_edited_stays_and_ours_is_appended():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "ours").status_code == 200
    edited = f"hers{SEP}{BEGIN}\nours, and she typed here\n{END}"
    FAKE.creators[A].fans[fan]["notes"] = edited
    assert _put_note(alias, "ours v2").status_code == 200
    assert _note(fan) == f"{edited}{SEP}{_block('ours v2')}"
    FAKE.creators[A].fans[fan]["notes"] = f"{_note(fan)}\n\nshe added more"
    assert _put_note(alias, "ours v3").status_code == 200
    assert _note(fan) == f"{edited}{SEP}{_block('ours v3')}\n\nshe added more"


def case_a_note_changed_between_read_and_write_reuses_the_reread():
    fan, alias = _new_fan("v1 creator")
    start = len(FAKE.calls)
    assert _client(_MovesAfterRead(fan, ["v2 creator typed more"])).set_fan_note(alias, "ours") == {
        "success": True}
    assert _note(fan) == f"v2 creator typed more{SEP}{_block('ours')}", _note(fan)
    path = f"/v1/chats/{fan}/notes"
    assert _calls(start) == [("GET", path), ("GET", path), ("GET", path), ("PUT", path)], _calls(start)


def case_a_note_that_keeps_moving_makes_no_put():
    fan, alias = _new_fan("v1")
    start = len(FAKE.calls)
    try:
        _client(_MovesAfterRead(fan, [f"v{i}" for i in range(2, 9)])).set_fan_note(alias, "ours")
    except FanvueUnavailable as e:
        assert "note_moving" in str(e), e
    else:
        raise AssertionError("no note_moving")
    assert [m for m, _ in _calls(start)] == ["GET"] * 4, _calls(start)
    assert BEGIN not in (_note(fan) or "")
    assert fanvue_ids.note_block(A, fan) is None


def case_an_unchanged_note_is_not_written():
    fan, alias = _new_fan("mine")
    assert _put_note(alias, "same").status_code == 200
    start = len(FAKE.calls)
    assert FAKE.client(A).set_fan_note(alias, "same") == {"success": True}
    assert [m for m, _ in _calls(start)] == ["GET"], _calls(start)


def case_a_note_over_the_limit_is_refused_whole_and_never_truncated():
    room = NOTES_MAX - len(SEP + _block("ours"))
    fan, alias = _new_fan("h" * room)
    assert _put_note(alias, "ours").status_code == 200
    assert len(_note(fan)) == NOTES_MAX
    fan, alias = _new_fan("h" * (room + 1))
    start = len(FAKE.calls)
    r = _put_note(alias, "ours")
    assert r.status_code == 501 and r.json()["detail"] == "platform_lacks:note_length", r.text
    assert [m for m, _ in _calls(start)] == ["GET"], _calls(start)
    assert _note(fan) == "h" * (room + 1)
    fan, alias = _new_fan()
    r = _put_note(alias, "y" * NOTES_MAX)
    assert r.status_code == 501 and r.json()["detail"] == "platform_lacks:note_length", r.text
    assert _note(fan) is None


async def case_apply_profiles_marks_nothing_pushed_when_fanvue_refuses_both_writes():
    from automations import apply_profiles

    fan, alias = _new_fan("hers")
    async with get_session() as s:
        s.add(FanProfile(account_id=A, fan_id=alias, nickname="Tom/Gym", short_bio="likes the gym"))
    payload = {"push_to_of": True, "force_ids": [alias]}
    failing, kept = _WritesFail(), fanvue_backend.transport
    fanvue_backend._pool.pop(A, None)
    fanvue_backend.transport = failing
    try:
        out = await apply_profiles.run(A, payload, run_id=0)
    finally:
        fanvue_backend.transport = kept
        fanvue_backend._pool.pop(A, None)
    assert failing.refused == ["PATCH"], failing.refused
    assert (out["pushed_to_of"], out["failed"], out["pushed_nick"], out["pushed_note"]) == (True, 1, 0, 0), out
    assert FAKE.creators[A].fans[fan]["nickname"] is None and _note(fan) == "hers"
    assert fanvue_ids.note_block(A, fan) is None
    async with get_session() as s:
        row = (await s.execute(select(Fan).where(Fan.account_id == A, Fan.fan_id == alias))).scalar_one()
        assert (row.custom_nickname, row.notes) == (None, None), (row.custom_nickname, row.notes)
    out = await apply_profiles.run(A, payload, run_id=0)
    assert (out["pushed_nick"], out["pushed_note"]) == (1, 1), out
    assert FAKE.creators[A].fans[fan]["nickname"] == "Tom/Gym"
    assert _note(fan).startswith(f"hers{SEP}{BEGIN}\n") and "likes the gym" in _note(fan), _note(fan)
    async with get_session() as s:
        row = (await s.execute(select(Fan).where(Fan.account_id == A, Fan.fan_id == alias))).scalar_one()
        assert row.custom_nickname == "Tom/Gym" and "likes the gym" in row.notes, (row.custom_nickname, row.notes)


async def case_apply_profiles_retry_after_the_pointer_write_fails_leaves_one_block():
    from automations import apply_profiles

    fan, alias = _new_fan("hers")
    assert _put_note(alias, "old facts").status_code == 200
    async with get_session() as s:
        s.add(FanProfile(account_id=A, fan_id=alias, short_bio="likes the gym"))
    start, path = len(FAKE.calls), f"/v1/chats/{fan}/notes"
    with _pointer_writes_fail(lambda: ("PUT", path) in _calls(start)):
        out = await apply_profiles.run(A, {"push_to_of": True}, run_id=0)
    landed = _note(fan)
    assert out["pushed_note"] == 0 and out["failed"] >= 1, out
    assert landed.startswith(f"hers{SEP}{BEGIN}\n") and landed.count(BEGIN) == 1 and "likes the gym" in landed, landed
    out = await apply_profiles.run(A, {"push_to_of": True}, run_id=0)
    assert out["pushed_note"] == 1, out
    assert _note(fan) == landed, _note(fan)
    assert fanvue_ids.note_block(A, fan) == landed[len("hers" + SEP):]
    async with get_session() as s:
        prof = (await s.execute(select(FanProfile).where(FanProfile.account_id == A,
                                                         FanProfile.fan_id == alias))).scalar_one()
        assert prof.notes_applied_successfully and prof.last_applied_notes in landed, prof.last_applied_notes


def case_a_put_that_never_landed_with_the_pointer_restore_lost_still_leaves_one_block():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    before = _note(fan)
    with _through(_WritesFail()) as failing, _pointer_writes_fail(lambda: bool(failing.refused)):
        assert _put_note(alias, "v2").status_code != 200
    assert _note(fan) == before
    assert _put_note(alias, "v2").status_code == 200
    assert _note(fan) == f"hers{SEP}{_block('v2')}", _note(fan)


def _twice(r) -> bool:
    return r.status_code == 409 and r.json()["detail"]["error"] == "note_block_twice" and "platform_lacks" not in r.text


def case_a_creator_typed_copy_of_our_block_is_never_taken_over():
    hers = f"hers{SEP}{_block('x')}"
    fan, alias = _new_fan(hers)
    start = len(FAKE.calls)
    with _through(_WritesFail()):
        assert _put_note(alias, "x").status_code != 200
    r = _put_note(alias, "x")
    assert _twice(r), r.text
    assert "PUT" not in [m for m, _ in _calls(start)], _calls(start)
    assert _note(fan) == hers
    assert _put_note(alias, "y").status_code == 200
    assert _note(fan) == f"{hers}{SEP}{_block('y')}", _note(fan)


def case_a_put_that_landed_but_timed_out_retries_to_one_block():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    try:
        _client(_AfterPut(_times_out)).set_fan_note(alias, "v2")
    except FanvueUnreachable:
        pass
    else:
        raise AssertionError("no timeout")
    assert _note(fan) == f"hers{SEP}{_block('v2')}", _note(fan)
    assert _put_note(alias, "v2").status_code == 200
    assert _note(fan) == f"hers{SEP}{_block('v2')}", _note(fan)
    assert fanvue_ids.note_block(A, fan) == _block("v2")


def case_a_lost_collapse_merges_ours_with_the_pointer_another_push_recorded():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200

    def other_push_finished():
        FAKE.creators[A].fans[fan]["notes"] = f"hers{SEP}{_block('v3')}"
        fanvue_ids.set_note_block(A, fan, _block("v3"), expect=fanvue_ids.note_block(A, fan))

    _client(_AfterPut(other_push_finished)).set_fan_note(alias, "v2")
    assert json.loads(fanvue_ids.note_block(A, fan)) == [_block("v2"), _block("v3")]
    assert _put_note(alias, "v3").status_code == 200
    assert _note(fan) == f"hers{SEP}{_block('v3')}", _note(fan)


def case_pushes_to_one_fan_run_one_at_a_time():
    fan, alias = _new_fan("hers")
    held, go = threading.Event(), threading.Event()
    a = threading.Thread(target=_client(_AfterPut(lambda: (held.set(), go.wait(10)))).set_fan_note, args=(alias, "a"))
    a.start()
    assert held.wait(10)
    at = len(FAKE.calls)
    b = threading.Thread(target=_client(FAKE.transport()).set_fan_note, args=(alias, "b"))
    b.start()
    b.join(0.5)
    assert len(FAKE.calls) == at, _calls(at)
    go.set()
    a.join(10)
    b.join(10)
    assert _note(fan) == f"hers{SEP}{_block('b')}", _note(fan)
    assert fanvue_ids.note_block(A, fan) == _block("b")


def case_a_creator_copy_of_our_landed_block_stops_the_push():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v2").status_code == 200
    copied = f"{_note(fan)}{SEP}{_block('v2')}"
    FAKE.creators[A].fans[fan]["notes"] = copied
    pointer, start = fanvue_ids.note_block(A, fan), len(FAKE.calls)
    try:
        _client(FAKE.transport()).set_fan_note(alias, "v3")
    except FanvueNoteConflict as e:
        assert e.error == "note_block_twice" and fanvue_backend.write_refused(e), e
    else:
        raise AssertionError("pushed over a Creator copy")
    assert [m for m, _ in _calls(start)] == ["GET"], _calls(start)
    assert _note(fan) == copied and fanvue_ids.note_block(A, fan) == pointer


class _NoOpBeforeFinalGet:
    def __init__(self, fan, note) -> None:
        self.inner, self.fan, self.note, self.gets = FAKE.transport(), fan, note, 0

    def request(self, method, url, **kw):
        if method == "GET" and url.endswith("/notes"):
            self.gets += 1
            if self.gets == 2:
                _client(FAKE.transport())._set_note(self.fan, self.note)
        return self.inner.request(method, url, **kw)


def case_a_no_op_push_between_staging_and_put_never_strands_ours():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    _client(_NoOpBeforeFinalGet(fan, "v1")).set_fan_note(alias, "v2")
    assert _note(fan) == f"hers{SEP}{_block('v2')}", _note(fan)
    start = len(FAKE.calls)
    assert _put_note(alias, "v2").status_code == 200
    assert [m for m, _ in _calls(start)] == ["GET"], _calls(start)
    assert fanvue_ids.note_block(A, fan) == _block("v2")
    assert _put_note(alias, "v3").status_code == 200
    assert _note(fan) == f"hers{SEP}{_block('v3')}", _note(fan)


def case_our_block_is_found_after_the_creator_removes_the_prose_before_it():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    FAKE.creators[A].fans[fan]["notes"] = _block("v1")
    assert _put_note(alias, "v2").status_code == 200
    assert _note(fan) == _block("v2"), _note(fan)


def case_a_creator_copy_after_removing_the_prose_stops_the_push():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    copied = f"{_block('v1')}{SEP}{_block('v1')}"
    FAKE.creators[A].fans[fan]["notes"] = copied
    start = len(FAKE.calls)
    r = _put_note(alias, "v3")
    assert _twice(r), r.text
    assert [m for m, _ in _calls(start)] == ["GET"], _calls(start)
    assert _note(fan) == copied


def case_finished_pushes_leave_no_lock_behind():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    gc.collect()
    assert not any(k[1] == fan for k in fanvue_notes._fan_locks), list(fanvue_notes._fan_locks)


def _legacy_pointer(fan, block):
    fanvue_ids.set_note_block(A, fan, SEP + block, expect=fanvue_ids.note_block(A, fan))


def case_a_legacy_pointer_with_leading_blank_lines_still_matches():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    _legacy_pointer(fan, _block("v1"))
    FAKE.creators[A].fans[fan]["notes"] = _block("v1")
    assert _put_note(alias, "v2").status_code == 200
    assert _note(fan) == _block("v2"), _note(fan)
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    _legacy_pointer(fan, _block("v1"))
    copied = f"{_block('v1')}{SEP}{_block('v1')}"
    FAKE.creators[A].fans[fan]["notes"] = copied
    assert _twice(_put_note(alias, "v3"))
    assert _note(fan) == copied


class _CreatorCopiesBeforePreflight:
    def __init__(self, fan, block) -> None:
        self.inner, self.fan, self.block, self.gets = FAKE.transport(), fan, block, 0

    def request(self, method, url, **kw):
        if method == "GET" and url.endswith("/notes"):
            self.gets += 1
            if self.gets == 2:
                FAKE.creators[A].fans[self.fan]["notes"] += SEP + self.block
        return self.inner.request(method, url, **kw)


def case_a_creator_copy_of_our_staged_block_is_never_adopted():
    fan, alias = _new_fan("hers")
    assert _put_note(alias, "v1").status_code == 200
    try:
        _client(_CreatorCopiesBeforePreflight(fan, _block("v2"))).set_fan_note(alias, "v2")
    except FanvueNoteConflict as e:
        assert e.error == "note_block_twice" and fanvue_backend.write_refused(e), e
    else:
        raise AssertionError("adopted the Creator's copy")
    assert fanvue_ids.note_block(A, fan) == _block("v1")
    assert _twice(_put_note(alias, "v2"))
    assert _put_note(alias, "v3").status_code == 200
    assert _note(fan) == f"hers{SEP}{_block('v3')}{SEP}{_block('v2')}", _note(fan)

def case_a_31_char_nickname_is_refused_before_any_call_and_30_reaches_the_fake():
    fan, alias = _new_fan()
    start = len(FAKE.calls)
    r = _http.put(f"/api/of/v2/subscriptions/{alias}/custom-name", headers=H, json={"name": "n" * 31})
    assert r.status_code == 501 and r.json()["detail"] == "platform_lacks:nickname_length", r.text
    assert FAKE.calls[start:] == []
    assert FAKE.creators[A].fans[fan]["nickname"] is None
    r = _http.put(f"/api/of/v2/subscriptions/{alias}/custom-name", headers=H, json={"name": "n" * 30})
    assert r.status_code == 200 and r.json() == {"success": True}, r.text
    assert _calls(start) == [("PATCH", f"/v1/chats/{fan}")], _calls(start)
    assert FAKE.creators[A].fans[fan]["nickname"] == "n" * 30
    r = _http.put(f"/api/of/v2/subscriptions/{alias}/custom-name", headers=H, json={"name": ""})
    assert r.status_code == 200, r.text
    assert FAKE.creators[A].fans[fan]["nickname"] is None


def case_the_fake_refuses_what_fanvue_would():
    fan, _ = _new_fan()
    t = FAKE.transport()
    h = {"Authorization": f"Bearer {FAKE._issue(A)['access_token']}", "X-Fanvue-API-Version": API_VERSION}
    base = "https://api.fanvue.com"
    assert t.request("PUT", f"{base}/v1/chats/{fan}/notes", headers=h, json={"notes": "x" * 5001}).status_code == 400
    assert t.request("PUT", f"{base}/v1/chats/{fan}/notes", headers=h, json={"note": "x"}).status_code == 400
    assert t.request("PATCH", f"{base}/v1/chats/{fan}", headers=h, json={"nickname": "x" * 31}).status_code == 400
    assert t.request("PATCH", f"{base}/v1/chats/{fan}", headers=h, json={"nickname": 7}).status_code == 400
    assert t.request("GET", f"{base}/v1/chats/{_uuid(0xF, 0xFFF)}/notes", headers=h).status_code == 404
    assert t.request("PATCH", f"{base}/v1/chats/{fan}", headers=h,
                     json={"isRead": True, "nickname": "both"}).status_code == 204
    assert FAKE.creators[A].fans[fan]["nickname"] == "both"


_harness.run()
