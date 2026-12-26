#!/usr/bin/env python3
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _harness  # noqa: E402,F401  (first: temp DB)  (first: temp DB)

import json
from pathlib import Path

import push_decide as pd  # noqa: E402
import push_notice as pn  # noqa: E402
from types import SimpleNamespace as NS  # noqa: E402

_FX = Path(__file__).parent / "fixtures"
SHARED = json.loads((_FX / "notice_cases.json").read_text())["cases"]
CASES = json.loads((_FX / "notice_cases_relay.json").read_text())["cases"]

_DEFAULT_TOAST = {"message": False, "purchases": True, "tip": True, "subscribed": False,
                  "mentioned": False, "commented": False, "favorited": False}


def _row(n):
    return {"id": n.tag, "typeKey": n.type_key, "title": n.title, "body": n.body, "href": n.href}


def _pushed(c):
    s = c.get("settings") or {}
    toast = {**_DEFAULT_TOAST, **(s.get("toast") or {})}
    on = s.get("enabled", True) and s.get("osPing", True)
    sub = NS(types=frozenset(k for k, v in toast.items() if v and on), platforms=s.get("platforms") or {})
    return [_row(n) for n in pn.notices_for(c["frame"])
            if pd.should_push(sub, n, frozenset({n.account_id}), "onlyfans", None)]


def test_shared_fixture_cases():
    bad = [c["name"] for c in SHARED if _pushed(c) != c["expect"]]
    assert not bad, f"mismatch: {bad}"
    assert len(SHARED) >= 15


def test_relay_extra_cases():
    bad = [c["name"] for c in CASES if [_row(n) for n in pn.notices_for(c["frame"])] != c["expect"]]
    assert not bad, f"mismatch: {bad}"
    unknown = next(c for c in CASES if c["name"] == "toast_unknown_type")
    assert _pushed({**unknown, "settings": {"toast": dict.fromkeys(_DEFAULT_TOAST, True)}}) == []


def test_no_account_or_agency_frame():
    dm = CASES[0]["frame"]
    assert pn.notices_for({k: v for k, v in dm.items() if k != "__account_id"}) == []
    assert pn.notices_for({**dm, "__agency": "a1"}) == []
    assert pn.notices_for({"chat_responded": {}, "__account_id": "1"}) == []


def test_body_cap_and_payload():
    long = {"api2_chat_message": {"id": 1, "fromUser": {"id": 9, "name": "T"}, "text": "x" * 500},
            "__account_id": "1"}
    n = pn.notices_for(long)[0]
    assert len(n.body) == pn.BODY_MAX and n.body.endswith("…")
    p = pn.payload(n)
    assert set(p) == {"v", "tag", "title", "body", "href", "type", "account_id", "icon"} and p["v"] == 1
    assert p["tag"] == "1:m1" and p["type"] == "message" and p["account_id"] == "1"
    like = pn.notices_for({"toasts": [{"id": 5, "type": "like", "text": "x"}], "__account_id": "1"})[0]
    assert (like.type_key, pn.payload(like)["type"]) == ("favorited", "like"), "type = the raw OF type"
    test = pn.Notice("test-1", "", "test", "T", "B", "/", "test")
    assert "account_id" not in pn.payload(test) and pn.payload(test)["tag"] == "test-1"
    assert len(json.dumps(p).encode()) < 3072
    big = pn.Notice("2", "1", "message", "T" * 500, "B" * 500, "/messages-pro/1/2?fanTab=" + "x" * 600, "message")
    q = pn.payload(big)
    assert len(q["title"]) == pn.TITLE_MAX and q["title"].endswith("…") and len(q["body"]) == pn.BODY_MAX
    assert q["href"] is None, "an over-long href is dropped, not cut"
    assert pn.payload(n)["href"] == n.href and pn.payload(n)["title"] == n.title
    assert pn.urgency(n) == "normal"
    tip = pn.notices_for(next(c for c in CASES if c["name"] == "tip_dm_5")["frame"])[0]
    assert pn.urgency(tip) == "high"


def test_creator_marks_only_for_shared_names():
    rows = [("1", "Nora Rae", "OnlyFans"), ("2", "Nora Rae", "Fansly"), ("3", "Ava", "Fansly")]
    assert pn.creator_marks(rows) == {"1": "Nora Rae · OnlyFans", "2": "Nora Rae · Fansly"}
    assert pn.creator_marks(rows[1:]) == {}
    n = pn.notices_for(CASES[0]["frame"])[0]
    assert pn.payload(n)["title"] == n.title
    from dataclasses import replace
    assert pn.payload(replace(n, creator="Nora Rae · Fansly"))["title"] == f"{n.title} · Nora Rae · Fansly"



def test_payload_marks_a_new_subscriber_only():
    def sub(sub_type):
        t = {"id": 7, "type": "subscribed", "text": "x", "data": {"relatedUser": {"id": 9}}}
        return pn.payload(pn.notices_for({"toasts": [{**t, "subType": sub_type}], "__account_id": "1"})[0])
    assert sub("new_subscriber")["sub"] == 1 and sub("new_subscriber_trial")["sub"] == 1
    assert "sub" not in sub("returning_subscriber") and "sub" not in sub(None)
    tip = {"toasts": [{"id": 8, "type": "tip", "subType": "new_subscriber", "text": "x"}], "__account_id": "1"}
    assert "sub" not in pn.payload(pn.notices_for(tip)[0])


def test_payload_at_is_the_sale_time():
    st = 1_765_000_000_000
    toast = {"toasts": [{"id": 5, "type": "tip", "text": "x", "createdAt": "2026-12-12T10:00:00+00:00"},
                        {"id": 6, "type": "tip", "text": "y"}], "__account_id": "1", "__st": st}
    a, b = pn.notices_for(toast)
    assert pn.payload(a)["at"] == 1_797_069_600_000, "OF's createdAt wins"
    assert pn.payload(b)["at"] == st, "no createdAt: the relay's send time"
    buy = {"purchase_notified": {"notif_id": "n1", "fan_id": 9, "created_at": "2026-12-12 10:00:00"},
           "__account_id": "1", "__st": st}
    assert pn.payload(pn.notices_for(buy)[0])["at"] == 1_797_069_600_000, "naive time is UTC"
    bad = {"purchase_notified": {"notif_id": "n1", "fan_id": 9, "created_at": "soon"}, "__account_id": "1", "__st": st}
    assert pn.payload(pn.notices_for(bad)[0])["at"] == st
    dm = {"api2_chat_message": {"id": 1, "fromUser": {"id": 9, "name": "T"}, "text": "hi"}, "__account_id": "1",
          "__st": st}
    assert "at" not in pn.payload(pn.notices_for(dm)[0]), "no reader for a DM's time"
    tip = {"api2_chat_message": {"id": 2, "fromUser": {"id": 9, "name": "T"}, "isTip": True, "tipAmount": 5,
                                 "createdAt": "2026-12-12T10:00:00Z"}, "__account_id": "1", "__st": st}
    assert pn.payload(pn.notices_for(tip)[0])["at"] == 1_797_069_600_000, "a chat tip is a sale: it carries its time"
    no_time = {**tip, "api2_chat_message": {k: v for k, v in tip["api2_chat_message"].items() if k != "createdAt"}}
    assert pn.payload(pn.notices_for(no_time)[0])["at"] == st
    assert "at" not in pn.payload(pn.notices_for({**toast, "__st": None, "toasts": toast["toasts"][1:]})[0])

def test_fmt_price():
    assert [pn.fmt_price(c) for c in (700, 750, 123456, None)] == ["$7", "$7.50", "$1,234.56", "—"]
    assert [pn.fmt_price(c, "BRL") for c in (700, 123456, -500)] == ["R$7.00", "R$1,234.56", "-R$5.00"]
    assert [pn.fmt_price(1250, c) for c in ("EUR", "ARS", None)] == ["€12.50", "ARS 12.50", "12.50"]


def test_one_push_per_tip_across_chat_and_toasts_frames():
    import events_wire as ew
    chat = {"__account_id": "1", "api2_chat_message": {
        "id": 5300, "isTip": True, "tipAmount": 10, "fromUser": {"id": 777, "name": "Tipper"}}}
    link = '<a href="https://onlyfans.com/my/chats/chat/777/?firstId=5300">$10.00 tip</a>'
    toast = ew.slim_sse_event({"__account_id": "1", "toasts": [
        {"id": 8300, "type": "tip", "text": link, "data": {"relatedUser": {"id": 777, "name": "Tipper"}}}]})
    sub = NS(types=frozenset({"tip"}), platforms={})
    for order in ((chat, toast), (toast, chat)):
        seen, sent = pd.Seen(), []
        for frame in order:
            for n in pn.notices_for(frame):
                if pd.should_push(sub, n, frozenset({"1"}), "onlyfans", seen, 0.0):
                    seen.add(n.tag, 0.0)
                    sent.append(n.tag)
        assert sent == ["1:m5300"], sent


if __name__ == "__main__":
    import sys
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"ok   {name}")
            except AssertionError as e:
                fails += 1
                print(f"FAIL {name}: {e}")
    sys.exit(1 if fails else 0)
