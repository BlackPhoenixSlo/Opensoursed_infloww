from __future__ import annotations

import asyncio
import os
import sys
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (str(ROOT / "service"), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

for k, v in (("DEMO_SHOTS_ROOT", str(ROOT)), ("DEMO_SHOTS_TMP", str(ROOT / ".scratch/demo-shots-test")),
             ("DEMO_SHOTS_APP", "http://127.0.0.1:1"), ("DEMO_SHOTS_RELAY", "http://127.0.0.1:2")):
    os.environ.setdefault(k, v)

import capture  # noqa: E402
import fansly_backend  # noqa: E402
import fansly_nova  # noqa: E402
import fansly_relay  # noqa: E402
import privacy_backend  # noqa: E402
import privacy_creator  # noqa: E402
import send_tripwire  # noqa: E402
from privacy_ws import PrivacyWebSocket  # noqa: E402

APIError = (fansly_backend.APIError, privacy_backend.APIError)
FAKES = {"fansly": fansly_nova, "privacy": privacy_creator}


@pytest.fixture(autouse=True)
def installed(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_SHOTS_TMP", str(tmp_path))
    for owner, name in ((fansly_backend, "get_client"), (privacy_backend, "get_client"), (PrivacyWebSocket, "_open")):
        monkeypatch.setattr(owner, name, getattr(owner, name))
    monkeypatch.setattr(privacy_backend, "_pool", {})
    fansly_relay.install(datetime.now(timezone.utc).isoformat())
    privacy_creator.install_relay()


def _client(platform):
    backend = {"fansly": fansly_backend, "privacy": privacy_backend}[platform]
    return backend.get_client(FAKES[platform].ACCOUNT)


def _send(platform, text, **kw):
    token = send_tripwire.claim.set(send_tripwire.Budget("receipt", lambda: None))
    try:
        return _client(platform).send_message(int(FAKES[platform].FAN), text, **kw)
    finally:
        send_tripwire.claim.reset(token)


def _thread(platform, **kw):
    return _client(platform).get_messages(FAKES[platform].FAN, **kw)


@pytest.mark.parametrize("platform", FAKES)
def test_text_send_returns_a_receipt_and_lands_in_the_thread(platform):
    before = [m["id"] for m in _thread(platform)["list"]]
    first, second = _send(platform, "first one"), _send(platform, "second one")
    assert [first["text"], second["text"]] == ["first one", "second one"]
    assert {first["fromUser"]["id"], second["fromUser"]["id"]} == {FAKES[platform].ACCOUNT}
    assert first["id"] and second["id"] and len({first["id"], second["id"], *before}) == len(before) + 2
    rows = _thread(platform)["list"]
    assert [m["id"] for m in rows] == [second["id"], first["id"], *before]
    assert (rows[0]["text"], rows[0]["fromUser"]) == ("second one", second["fromUser"])
    assert _client(platform).list_chats(limit=10)["list"][0]["lastMessage"]["id"] == second["id"]


def test_privacy_thread_still_pages_back_after_many_sends():
    seeded = [m["id"] for m in _thread("privacy")["list"]]
    sent = []
    for i in range(12):
        sent.append(_send("privacy", f"line {i}")["id"])
    seen, page = [], _thread("privacy")
    while True:
        seen += [m["id"] for m in page["list"]]
        if not page["hasMore"]:
            break
        page = _thread("privacy", before_id=seen[-1])
    assert seen == [*reversed(sent), *seeded]


@pytest.mark.parametrize("platform, asked", [
    ("privacy", {"price": 5}), ("privacy", {"media_files": [1]}),
    ("fansly", {"media_files": [fansly_nova.FIRST_MEDIA]}),
    ("fansly", {"media_files": [fansly_nova.FIRST_MEDIA], "price": 5}),
])
def test_media_and_price_sends_are_still_refused(platform, asked):
    before = _thread(platform)
    with pytest.raises(APIError):
        _send(platform, "locked", **asked)
    assert _thread(platform) == before


@pytest.mark.parametrize("platform, method, path, body", [
    ("fansly", "POST", "/message/ack", {"messageIds": ["1"], "type": 2}),
    ("fansly", "POST", "/message", {"groupId": fansly_nova.BROADCAST_GROUP, "content": "x", "attachments": []}),
    ("fansly", "POST", "/message/broadcast", {"groupId": fansly_nova.GROUP, "content": "x", "attachments": []}),
    ("fansly", "DELETE", "/message", None),
    ("privacy", "POST", "/chat/messages", None),
])
def test_other_writes_are_still_refused(platform, method, path, body):
    kw = {"json_body": body} if body else {}
    with pytest.raises(APIError):
        _client(platform)._request(method, path, **kw)


def test_privacy_mass_send_is_still_refused(monkeypatch):
    opened = []
    monkeypatch.setattr(PrivacyWebSocket, "_open", lambda *a: opened.append(a))
    token = send_tripwire.claim.set(send_tripwire.Budget("mass", lambda: None))
    try:
        with pytest.raises(APIError):
            _client("privacy").send_mass_message(text="hi all", included_users=[int(privacy_creator.FAN)])
    finally:
        send_tripwire.claim.reset(token)
    assert opened == []


def test_privacy_listening_socket_joins_once_and_stays_open(monkeypatch):
    opened, real = [], PrivacyWebSocket._open
    monkeypatch.setattr(PrivacyWebSocket, "_open", lambda self, proxy: opened.append(1) or real(self, proxy))

    async def listen():
        sock = privacy_backend.ws(_client("privacy"))
        events = sock.events()
        event = asyncio.ensure_future(anext(events))
        done, _ = await asyncio.wait({event}, timeout=1)
        joined = sock._based
        sock.stop()
        with suppress(StopAsyncIteration):
            await event
        return done, joined

    assert asyncio.run(listen()) == (set(), True) and opened == [1]


class _Route:
    def __init__(self):
        self.calls = []

    def continue_(self):
        self.calls.append("relay")

    def fulfill(self, **kw):
        self.calls.append(kw["body"])


@pytest.mark.parametrize("fake", FAKES.values(), ids=FAKES)
@pytest.mark.parametrize("may_send, want", [(True, ["relay"]), (False, ["{}"])])
def test_only_a_send_account_reaches_the_relay(fake, may_send, want):
    accounts = frozenset({fake.ACCOUNT})
    router = capture.Router(SimpleNamespace(answer=lambda *_: None), relay_accounts=accounts,
                            send_accounts=accounts if may_send else frozenset())
    route = _Route()
    router.handle(route, SimpleNamespace(url=f"{capture.APP}/api/of/v2/chats/{fake.FAN}/messages", method="POST",
                                         headers={"x-account-id": fake.ACCOUNT}))
    assert route.calls == want
