#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

from automations import pic_rating, wcfi_bot, wcfi_offers, wcfi_price, wcfi_rate, wcfi_settings  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from db.models import Blacklist, Fan  # noqa: E402
from db.engine import get_session  # noqa: E402
from test_wcfi_bot import DISC_SENT, _closed_and_discounted, _jev_stubbed, _ppvs, _say  # noqa: E402
from test_wcfi_bot import _tick as _bot_tick  # noqa: E402
from test_wcfi_haggle import OFFER, _offered  # noqa: E402
from test_wcfi_haggle import _tick as _haggle_tick  # noqa: E402
from test_wcfi_rate import _entered  # noqa: E402
from test_wcfi_rate import _say as _rate_say  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0)
CLOSE = {"price_cents": 9500, "media_ids": [501, 502], "bundle": {"photos": 4, "videos": 2}}
REC = {"bucket": "big", "score": 9, "desc": "d", "fields": {}, "at": "2026-12-10T11:00:00"}
S = wcfi_settings.Settings.from_steps({"tuning": {"haggle_tease_pct": 0}})
HOUR = timedelta(hours=1)
STALE = wcfi_rate.TTL + HOUR


class Jev:
    def __init__(self, p=None, error: bool = False):
        self.p, self.error, self.calls = p, error, []

    async def __call__(self, st, account_id):
        self.calls.append(st)
        if self.error:
            raise GateError("no TypeSafe key")
        return self.p


def _fan(rate: dict, close=CLOSE, fid: int = 1) -> Fan:
    f = Fan(account_id="x", fan_id=fid, tags="[]")
    f.custom_fields = json.dumps({pic_rating.STATE_KEY: rate, wcfi_bot.STATE_KEY: {},
                                  **({wcfi_offers.STATE_KEY: close} if close else {})})
    f.gather_close_at = NOW - HOUR
    return f


def _open(**kw) -> Fan:
    return _fan({"close_at": (NOW - HOUR).isoformat(), **kw})


def _discounted(**kw) -> Fan:
    return _fan({"rating": REC, "close_at": (NOW - 2 * HOUR).isoformat(), "done_at": (NOW - HOUR).isoformat(),
                 "discount_at": (NOW - HOUR).isoformat(), **kw})


def _cand(text: str, *, photo: bool = False, fid: int = 1, turn: str = "t1") -> wc._Candidate:
    c = wc._Candidate(fid)
    c.messages = [("in", "hey"), ("out", "a lil gift 😘"), ("in", text)]
    c.last_dir, c.last_in_id, c.turn_photo = "in", turn, photo
    return c


async def _probe(f, c, jev: Jev, *, keys: bool = True, paid: bool = False) -> bool:
    wcfi_price._seen.clear()
    with patch.object(wcfi_price, "_ask", jev):
        return await wcfi_price.probe(c, f, S, account_id="x", keys=keys, now=NOW, paid=paid)


def _haggle_offer(f, c):
    return wcfi_rate.offer(f, wcfi_bot.his_turn(c), S, keys=True, price=c.price_ask)


async def case_pre_rating_price_objection_table():
    rows = [
        ("can I get it lil lowwer", .75, True, 1),
        ("omg sooo much", .65, True, 1),
        ("damn 95 😳", .73, True, 1),
        ("too much for me", .83, True, 1),
        ("woah thats a lot", .61, True, 1),
        ("at the line", .60, True, 1),
        ("just under", .59, False, 1),
        ("i dont need a discount", .9, False, 0),
        ("thanks for the discount", .9, False, 0),
        ("u look expensive lol", .51, False, 1),
        ("ur too much 😂", .49, False, 1),
        ("any cheaper?", .9, True, 0),
        ("too much, are you a bot?", .9, False, 0),
    ]
    for text, p, want, calls in rows:
        f, c, jev = _open(), _cand(text), Jev(p)
        await _probe(f, c, jev)
        offer = _haggle_offer(f, c)
        assert len(jev.calls) == calls, (text, jev.calls)
        assert (offer is not None and offer.trigger == "haggle") is want, (text, offer)
    jev = Jev(.75)
    f, c = _open(), _cand("can I get it lil lowwer")
    await _probe(f, c, jev)
    assert jev.calls == [{"fan_new_messages": "can I get it lil lowwer",
                          "ppv": "locked bundle of photos and videos, price $95, not bought",
                          "her_last_line": "a lil gift 😘"}], jev.calls
    assert _haggle_offer(f, c).lines[0] == wcfi_settings.HAGGLE_NO_AMOUNT


async def case_pre_gate_off_makes_no_jev_call():
    text = "can I get it lil lowwer"
    rows = [
        ("keys off", _open(), _cand(text), {"keys": False}),
        ("paid", _open(), _cand(text), {"paid": True}),
        ("photo turn", _open(), _cand(text, photo=True), {}),
        ("empty turn", _open(), _cand(""), {}),
        ("rate ask already sent", _open(rate_asked_at=NOW.isoformat()), _cand(text), {}),
        ("teased", _open(haggle_teased_at=NOW.isoformat()), _cand(text), {}),
        ("close too old", _fan({"close_at": (NOW - STALE).isoformat()}), _cand(text), {}),
        ("no close record", _fan({"close_at": (NOW - HOUR).isoformat()}, close=None), _cand(text), {}),
        ("price too low to discount", _fan({"close_at": (NOW - HOUR).isoformat()}, close={**CLOSE, "price_cents": 300}),
         _cand(text), {}),
        ("second discount sent", _discounted(discount2_at=NOW.isoformat()), _cand(text), {}),
        ("discount too old", _discounted(discount_at=(NOW - STALE).isoformat()), _cand(text), {}),
        ("not rated", _fan({"close_at": "a", "done_at": "b", "discount_at": NOW.isoformat()}), _cand(text), {}),
    ]
    for why, f, c, kw in rows:
        jev = Jev(.99)
        assert await _probe(f, c, jev, **kw) is False and jev.calls == [], why
    with patch.dict(os.environ, {"WCFI_PRICE_JEV": "0"}):
        jev = Jev(.99)
        assert await _probe(_open(), _cand(text), jev) is False and jev.calls == []
    c = _cand(text)
    c.last_dir = "out"
    assert await _probe(_open(), c, jev := Jev(.99)) is False and jev.calls == []


async def case_jev_error_falls_back_to_the_regex():
    for text, want in (("can I get it lil lowwer", False), ("any cheaper?", True)):
        f, c, jev = _open(), _cand(text), Jev(error=True)
        await _probe(f, c, jev)
        assert c.price_ask is False and (_haggle_offer(f, c) is not None) is want, text
    f, c = _discounted(), _cand("can I get it lil lowwer")
    await _probe(f, c, Jev(error=True))
    assert not wcfi_bot.discount_ask_due(f, c, S)


async def case_after_the_first_discount_a_price_objection_fires_the_package_ask():
    f, c, jev = _discounted(), _cand("can I get it lil lowwer"), Jev(.75)
    assert not wcfi_bot.discount_ask_due(f, c, S)
    await _probe(f, c, jev)
    assert wcfi_bot.discount_ask_due(f, c, S)
    assert wcfi_bot.rated_lane(f, c, S, allowed=False, keys=True)
    assert jev.calls[0]["ppv"] == "locked bundle of photos and videos at 60% off, price $38, not bought", jev.calls
    f, c = _discounted(), _cand("ur too much 😂")
    await _probe(f, c, Jev(.49))
    assert not wcfi_bot.discount_ask_due(f, c, S)


async def case_one_jev_call_per_turn():
    jev = Jev(.75)
    wcfi_price._seen.clear()
    with patch.object(wcfi_price, "_ask", jev):
        for _ in range(3):
            c = _cand("can I get it lil lowwer", turn="t9")
            assert await wcfi_price.probe(c, _open(), S, account_id="x", keys=True, now=NOW, paid=False)
        c = _cand("can I get it lil lowwer", turn="t10")
        await wcfi_price.probe(c, _open(), S, account_id="x", keys=True, now=NOW, paid=False)
    assert len(jev.calls) == 2, jev.calls


def _texts(fake) -> list[str]:
    return [t for _, t, _ in fake.sent]


async def case_live_sooo_much_after_the_closing_ppv_gets_the_haggle_offer():
    jev = Jev(.65)
    wcfi_price._seen.clear()
    with patch.object(wcfi_price, "_ask", jev):
        fake, fakes, n, llm = await _offered("acc_price1", 19_101, "omg sooo much")
    assert _texts(fake)[n:] == [wcfi_settings.HAGGLE_NO_AMOUNT, OFFER[1]] and len(fakes.llm) == llm, fake.sent[n:]
    assert len(jev.calls) == 1 and jev.calls[0]["ppv"].endswith("price $15, not bought"), jev.calls


async def case_blacklisted_fan_spends_no_jev_call():
    aid, fid = "acc_price3", 19_103
    fake, _ = await _entered(aid, fid)
    async with get_session() as s:
        s.add(Blacklist(fan_id=fid))
    n, jev = len(fake.sent), Jev(.65)
    wcfi_price._seen.clear()
    with patch.object(wcfi_price, "_ask", jev):
        await _rate_say(aid, fid, "omg sooo much")
        await _haggle_tick(aid)
    assert _texts(fake)[n:] == [] and jev.calls == [], (fake.sent[n:], jev.calls)


@_jev_stubbed
async def case_live_lowwer_after_the_discount_ppv_gets_the_package_ask():
    aid, fid = "acc_price2", 19_102
    fake, fakes = await _closed_and_discounted(aid, fid)
    wcfi_price._seen.clear()
    jev = Jev(error=True)
    with patch.object(wcfi_price, "_ask", jev):
        n = len(fake.sent)
        await _say(aid, fid, "can I get it lil lowwer")
        await _bot_tick(aid)
        assert _texts(fake)[n:] == [] and len(jev.calls) == 1, (fake.sent[n:], jev.calls)
    jev = Jev(.75)
    with patch.object(wcfi_price, "_ask", jev):
        await _say(aid, fid, "pls lowwer")
        await _bot_tick(aid)
        await _bot_tick(aid)
    assert _texts(fake)[n:] == DISC_SENT and len(_ppvs(fake)) == 2 and len(jev.calls) == 1, (fake.sent[n:], jev.calls)


def case_docs_name_the_question():
    root = Path(__file__).resolve().parents[2] / "docs/prompts"
    row = next(line for line in (root / "README.md").read_text().splitlines() if line.startswith("| NEW-190 "))
    assert "WCFI_PRICE_JEV" in row and "DISCOUNT_ASK_LINES" in row and "0.60" in row, row
    assert wcfi_price.QUESTION["instructions"] in (root / "new/current-repo.md").read_text()


if __name__ == "__main__":
    _harness.run()
