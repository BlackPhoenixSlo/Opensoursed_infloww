#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace as ns  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

from automations import _jev, pic_rating, wcfi_bot, wcfi_rate, wcfi_react, wcfi_signals  # noqa: E402
from automations import welcome_chatter_for_info as wc  # noqa: E402
from automations._router_jev import GateError  # noqa: E402
from automations.fan_state import fan_state  # noqa: E402
from _wcfi_price_jev import talk  # noqa: E402
from _gc_fixtures import _seed_account  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Fan, Message  # noqa: E402
from sqlalchemy import select  # noqa: E402
from test_wcfi_bot import _closed_and_discounted, _jev_stubbed, _new_fan, _normal_fan, _say  # noqa: E402
from test_wcfi_bot import _tick as _bot_tick  # noqa: E402
from test_wcfi_price import CLOSE, HOUR, NOW, REC, S, STALE, _discounted, _fan, _open  # noqa: E402
from test_wcfi_rate import CHAT, _entered, _st, _texts  # noqa: E402
from test_wcfi_react import _haggled as _react_haggled  # noqa: E402
from test_wcfi_react import _tick as _react_tick  # noqa: E402

PIN = Path(__file__).resolve().parent / "wcfi_signals_pin.json"
KEY = wcfi_signals.STATE_KEY


class Jev:
    def __init__(self, p: float = .9, error: str | None = None, delay: float = 0, cause: type | None = None):
        self.p, self.error, self.delay, self.cause, self.calls = p, error, delay, cause, []

    async def __call__(self, st, account_id, qs=()):
        self.calls.append(st)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise GateError(self.error) from (self.cause() if self.cause else None)
        return {"price_reaction": {"wants_lower": self.p, "refuses_or_accepts": 0.0, "asks_price": 0.0,
                                   "other_cost": 0.0, "other": round(1 - self.p, 4)},
                "says_under_18": {"true": 0.0, "false": 1.0}, **talk(st, qs)}

    @property
    def price(self) -> list[dict]:
        return [x for x in self.calls if "ppv" in x]


class Logs(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())

    def __enter__(self):
        logging.getLogger().addHandler(self)
        wcfi_signals.log.setLevel(logging.INFO)
        return self

    def __exit__(self, *a):
        logging.getLogger().removeHandler(self)

    def diff(self) -> list[str]:
        return [x for x in self.lines if x.startswith("wcfi_sig_diff")]


def _cand(text: str, ids=(11,), *, fid: int = 1, photo: bool = False) -> wc._Candidate:
    c = wc._Candidate(fid)
    c.messages = [("in", "hey"), ("out", "a lil gift 😘"), *(("in", t) for t in text.split("|"))]
    c.msg_ids = [1, 2, *ids]
    c.last_dir, c.turn_photo = "in", photo
    c.turn_ids = list(ids)
    c.last_in_id = str(ids[-1]) if ids else None
    return c


async def _db_fan(aid: str, fid: int, rows) -> Fan:
    f = _open()
    await _seed_account(aid)
    async with get_session() as s:
        s.add(Fan(account_id=aid, fan_id=fid, tags="[]", custom_fields=f.custom_fields,
                  gather_close_at=f.gather_close_at))
        for row in rows:
            await _db_msg(aid, fid, *row, session=s)
        await s.commit()
    return Fan(account_id=aid, fan_id=fid, tags="[]", custom_fields=f.custom_fields, gather_close_at=f.gather_close_at)


async def _db_msg(aid: str, fid: int, mid: int, direction: str, body: str, ago: timedelta, kind: str | None = None,
                  *, session=None) -> None:
    m = Message(account_id=aid, fan_id=fid, message_id=mid, direction=direction, body=body, automation_kind=kind,
                media_count=0, raw_json="{}", created_at=NOW - ago)
    if session is not None:
        session.add(m)
        return
    async with get_session() as s:
        s.add(m)
        await s.commit()


async def _sweep(by_fan: dict, fans: dict, jev: Jev, aid: str = "x", **kw) -> dict:
    kw.setdefault("keys", True)
    with patch.object(wcfi_signals, "_ask", jev):
        return await wcfi_signals.prepass(aid, by_fan, fans, S, now=NOW, **kw)


async def _one(f, c, jev: Jev, **kw) -> dict:
    return await _sweep({c.fan_id: c}, {c.fan_id: f}, jev, **kw)


def _bot(c):
    c.signal = wcfi_signals.Signal(False, {}, "not_due", bot=True)
    return c


def case_version_pinned():
    pin = json.loads(PIN.read_text())
    assert pin["question_versions"] == {"price_reaction": "3620c9a9e886", "says_under_18": "63a4b6d2feec",
                                        "asks_if_ai": "a06c7985b350", "wants_content": "dd45b4d7a9ae",
                                        "stop": "2a508db835c9"}, pin
    for qid, want in pin["question_versions"].items():
        blob = {"model": pin["model"], "questions": {qid: pin["questions"][qid]},
                "thresholds": {k: v for k, v in pin["thresholds"].items() if k.startswith(qid + ".")}}
        assert hashlib.sha256(json.dumps(blob, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12] \
            == want, ("pin hash scheme", qid)
        assert wcfi_signals.question_version(qid) == want, (qid, wcfi_signals.question_version(qid))
    assert wcfi_signals.MODEL == pin["model"]
    assert wcfi_signals.QUESTIONS == pin["questions"]
    assert wcfi_signals.THRESHOLDS == pin["thresholds"]
    with patch.dict(wcfi_signals.THRESHOLDS, {"price_reaction.wants_lower": 0.45}):
        assert wcfi_signals.question_version("price_reaction") != pin["question_versions"]["price_reaction"]
        assert wcfi_signals.question_version("says_under_18") == pin["question_versions"]["says_under_18"]


async def case_one_call_per_new_inbound_across_many_sweeps():
    f, jev = _open(), Jev(.75)
    for _ in range(4):
        c = _cand("can I get it lil lowwer")
        await _one(f, c, jev)
    assert len(jev.calls) == 1, jev.calls
    st = jev.calls[0]
    assert set(st) == {"fan_new_messages", "ppv", "her_last_line", "thread"}, st
    assert st["fan_new_messages"] == "can I get it lil lowwer" and st["her_last_line"] == "a lil gift 😘"
    assert st["ppv"] == "locked bundle of photos and videos, price $95, not bought" and st["thread"] == [], st
    saved = fan_state(f, KEY)
    assert {k: v for k, v in saved.items() if k != "probs"} == {
        "turn": ["11"], "model": wcfi_signals.MODEL, "versions": {
            q: wcfi_signals.question_version(q) for q in wcfi_signals.QUESTIONS}}, saved
    assert saved["probs"]["price_reaction"]["wants_lower"] == .75
    a = wcfi_signals.answer(c)
    assert a.price_ask is True and a.fallback is None and a.probs == saved["probs"], a
    for _ in range(3):
        c = _cand("can I get it lil lowwer|pls", ids=(11, 12))
        await _one(f, c, jev)
    assert len(jev.calls) == 2 and jev.calls[1]["fan_new_messages"] == "can I get it lil lowwer\npls", jev.calls
    assert wcfi_signals.answer(c)[:3] == (True, fan_state(f, KEY)["probs"], None)
    restarted = Fan(account_id="x", fan_id=1, tags="[]", custom_fields=f.custom_fields,
                    gather_close_at=f.gather_close_at)
    await _one(restarted, _cand("can I get it lil lowwer|pls", ids=(11, 12)), jev)
    assert len(jev.calls) == 2


async def case_a_regex_hit_or_veto_never_skips_the_call():
    for text in ("any cheaper?", "too much, are you a bot?", "i dont need a discount", "thanks for the discount"):
        jev = Jev(.1)
        await _one(_open(), _cand(text), jev)
        assert len(jev.calls) == 1, text
    f, jev = _discounted(), Jev(.8)
    await _one(f, _cand("lowwer"), jev)
    assert jev.calls[0]["ppv"] == "locked bundle of photos and videos at 60% off, price $38, not bought", jev.calls


async def case_none_when_nothing_due():
    text = "any cheaper?"
    graduated = _discounted()
    wrote = _cand(text)
    wrote.last_operator_key = (NOW - timedelta(minutes=30), 5)
    paused = _open()
    paused.automation_paused_until = NOW + HOUR
    muted = _open()
    muted.is_muted, muted.source = True, "creator_we_follow"
    flagged = _open()
    flagged.tags = json.dumps([pic_rating.FLAG_TAG])
    flagged.custom_fields = json.dumps({**json.loads(flagged.custom_fields),
                                        pic_rating.STATE_KEY: {"close_at": (NOW - HOUR).isoformat(),
                                                               "done_reason": pic_rating.FLAGGED_MINOR}})
    out = _cand(text)
    out.last_dir = "out"
    rows = [
        ("content payer", _open(), _cand(text), {"payers": {1}}),
        ("blocked", _open(), _cand(text), {"blocked": {1}}),
        ("photo turn", _open(), _cand(text, photo=True), {}),
        ("emoji only", _open(), _cand("😂🔥"), {}),
        ("empty", _open(), _cand(""), {}),
        ("her turn", _open(), out, {}),
        ("haggle offer already sent", _open(rate_asked_at=NOW.isoformat(), ask_trigger="haggle"), _cand(text), {}),
        ("close too old", _fan({"close_at": (NOW - STALE).isoformat()}), _cand(text), {}),
        ("no close record", _fan({"close_at": (NOW - HOUR).isoformat()}, close=None), _cand(text), {}),
        ("second discount sent", _discounted(discount2_at=NOW.isoformat()), _cand(text), {}),
        ("discount too old", _discounted(discount_at=(NOW - STALE).isoformat()), _cand(text), {}),
        ("chatter wrote since he graduated", graduated, wrote, {}),
        ("paused", paused, _cand(text), {}),
        ("muted", muted, _cand(text), {}),
        ("flagged", flagged, _cand(text), {}),
        ("no fan row", None, _cand(text), {}),
    ]
    no_call = {"blocked", "emoji only", "empty", "her turn", "paused", "muted", "flagged", "no fan row"}
    for why, f, c, kw in rows:
        jev = Jev()
        with Logs() as logs:
            stats = await _one(f, c, jev, **kw)
            assert wcfi_signals.answer(c)[:3] == (False, {}, "not_due"), why
        assert jev.price == [] and (jev.calls == []) is (why in no_call), (why, stats)
        if why in no_call:
            assert stats["asked"] == 0 and not any(x.startswith("wcfi_sig") for x in logs.lines), (why, logs.lines)
    with patch.object(wcfi_rate, "_paid", _true):
        c = _cand(text)
        await _one(_open(), c, Jev())
    assert wcfi_signals.answer(c)[:3] == (False, {}, "not_due")
    unvisited = _cand(text)
    with Logs() as logs:
        assert wcfi_signals.answer(unvisited)[:3] == (False, {}, "unseen")
    assert [x for x in logs.lines if x.startswith("wcfi_sig")] == ["wcfi_sig unseen fan=1"], logs.lines
    assert CLOSE["price_cents"] == 9500


async def _true(*a, **kw) -> bool:
    return True


async def case_settle_requeue_makes_no_call():
    f, jev = _open(), Jev(.75)
    stats = await _one(f, _cand("can I get it lil lowwer"), jev, requeue=True)
    assert jev.calls == [] and stats["due"] == 1 and stats["asked"] == 0, stats
    assert fan_state(f, KEY) == {}
    await _one(f, _cand("can I get it lil lowwer"), jev)
    c = _cand("can I get it lil lowwer")
    await _one(f, c, jev, requeue=True)
    assert len(jev.calls) == 1 and wcfi_signals.answer(c).price_ask


async def case_a_no_is_saved_and_reused():
    f, jev = _discounted(), Jev(.05)
    for _ in range(5):
        c = _cand("lol")
        await _one(f, c, jev)
    assert len(jev.calls) == 1, jev.calls
    a = wcfi_signals.answer(c)
    assert a.price_ask is False and a.fallback is None and a.probs, a
    assert fan_state(f, KEY)["probs"]["price_reaction"]["wants_lower"] == .05


async def case_version_or_model_mismatch_is_not_covering():
    f, jev = _open(), Jev(.75)
    await _one(f, _cand("too much"), jev)
    for n, ctx in ((2, patch.dict(wcfi_signals.THRESHOLDS, {"price_reaction.wants_lower": 0.5})),
                   (3, patch.object(wcfi_signals, "MODEL", "jev-9"))):
        with ctx:
            c = _cand("too much")
            await _one(f, c, jev)
            assert len(jev.calls) == n and wcfi_signals.answer(c).fallback is None, jev.calls


async def case_failure_gives_no_price_trigger_and_is_not_cached():
    for text, want in (("can I get it lil lowwer", False), ("any cheaper?", False)):
        f, c, jev = _open(), _cand(text), Jev(error="read timed out", cause=TimeoutError)
        with Logs() as logs:
            stats = await _one(f, c, jev)
        assert fan_state(f, KEY) == {} and stats["failed"] == 1 and stats["timeouts"] == 1, stats
        a = wcfi_signals.answer(c)
        assert a.price_ask is want and a.fallback == "timeout" and a.probs == {}, a
        assert len(logs.diff()) == 1 and "fallback=timeout " in logs.diff()[0] + " " and text not in logs.diff()[0], \
            logs.lines
        await _one(f, _cand(text), jev)
        assert len(jev.calls) == 2, text
        ok, c = Jev(.75), _cand(text)
        await _one(f, c, ok)
        assert len(ok.calls) == 1 and wcfi_signals.answer(c).fallback is None


async def case_three_failures_stop_the_sweep():
    fans = {i: _fan({"close_at": (NOW - HOUR).isoformat()}, fid=i) for i in range(1, 7)}
    by_fan = {i: _cand("too much", fid=i) for i in fans}
    jev = Jev(error="no TypeSafe key")
    with Logs() as logs:
        stats = await _sweep(by_fan, fans, jev)
    assert len(jev.calls) == 3 and stats["failed"] == 3 and stats["stopped"] == 3, stats
    assert [wcfi_signals.answer(by_fan[i]).fallback for i in fans] == ["no_key"] * 3 + ["stopped"] * 3
    summary = [x for x in logs.lines if x.startswith("wcfi_sig sweep")]
    assert len(summary) == 1 and "attempts=3" in summary[0] and "timeouts=0" in summary[0] \
        and "p95_ms=" in summary[0], logs.lines


async def case_per_sweep_cap():
    fans = {i: _fan({"close_at": (NOW - HOUR).isoformat()}, fid=i) for i in range(1, 6)}
    by_fan = {i: _cand("too much", fid=i) for i in fans}
    jev = Jev(.8)
    with patch.object(wcfi_signals, "SWEEP_CAP", 2), Logs() as logs:
        stats = await _sweep(by_fan, fans, jev)
        assert len(jev.calls) == 2 and stats["capped"] == 3, stats
        got = [wcfi_signals.answer(by_fan[i]) for i in fans]
        assert [a.fallback for a in got] == [None, None, "capped", "capped", "capped"], got
        assert [a.price_ask for a in got] == [True, True, False, False, False], got
        assert all(fan_state(fans[i], KEY) == {} for i in (3, 4, 5))
        assert sum("fallback=capped" in x for x in logs.diff()) == 3, logs.lines
        await _sweep(by_fan, fans, jev)
        await _sweep(by_fan, fans, jev)
    assert len(jev.calls) == 5, jev.calls


async def case_concurrent_duplicates_share_one_call():
    f, jev = _open(), Jev(.8, delay=0.05)
    g = _open()
    with patch.object(wcfi_signals, "_ask", jev):
        await asyncio.gather(*(wcfi_signals.prepass("x", {1: _cand("too much")}, {1: fan}, S, keys=True, now=NOW)
                               for fan in (f, g)))
    assert len(jev.calls) == 1, jev.calls
    assert fan_state(f, KEY)["probs"] == fan_state(g, KEY)["probs"]


async def case_kill_switch_no_price_trigger():
    wcfi_signals._log_off.cache_clear()
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}), Logs() as logs:
        for f in (_open(), _discounted()):
            jev, c = Jev(.9), _cand("any cheaper?")
            await _one(f, c, jev)
            assert jev.calls == [] and wcfi_signals.answer(c)[:3] == (False, {}, "off"), wcfi_signals.answer(c)
            await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
            assert c.offer is None and not wcfi_bot.discount_ask_due(f, c, S, now=NOW), c.offer
    assert [x for x in logs.lines if x.startswith("wcfi_sig ")] == ["wcfi_sig off reason=WCFI_JEV_SIGNALS=0"], logs.lines
    assert not any("cheaper" in x for x in logs.lines), logs.lines
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": ""}):
        assert wcfi_signals.enabled()


async def case_diff_line_only_on_under18_disagreement_without_chat_text():
    with Logs() as logs:
        await _one(_open(), _cand("omg sooo much"), Jev(.9))
        await _one(_open(), _cand("any cheaper?"), Jev(.1))
        await _one(_open(), _cand("im 16 sooo much"), Jev(.9))
    d = logs.diff()
    assert len(d) == 1, logs.lines
    for part in ("fan=1", "questions=price_reaction,says_under_18,asks_if_ai,wants_content,stop ", "wants_lower", "under18_jev=False under18_regex=True ",
                 f"model={wcfi_signals.MODEL}", "version=3620c9a9e886,63a4b6d2feec,a06c7985b350,dd45b4d7a9ae,2a508db835c9 ms=", "fallback=None"):
        assert part in d[0], (part, d[0])
    assert "sooo" not in d[0] and "im 16" not in d[0]


async def _bad_answer(st, account_id, qs=()):
    raise wcfi_signals.BadAnswer("BadAnswer")


async def case_jev_none_no_price_trigger():
    text = "any cheaper?"
    rows = (("no_key", Jev(), {"keys": False}, None),
            ("timeout", Jev(error="read timed out", cause=TimeoutError), {}, None),
            ("error:BadAnswer", _bad_answer, {}, None),
            ("stopped", Jev(), {}, patch.object(wcfi_signals, "MAX_FAILURES", 0)),
            ("deadline", Jev(), {}, patch.object(wcfi_signals, "DEADLINE_S", -1)))
    for why, jev, kw, ctx in rows:
        for f in (_open(), _discounted()):
            c = _cand(text)
            with ctx or patch.dict(os.environ, {}), Logs() as logs:
                await _one(f, c, jev, **kw)
            assert wcfi_signals.answer(c)[:3] == (False, {}, why), (why, wcfi_signals.answer(c))
            assert fan_state(f, KEY) == {}, why
            if why != "deadline":
                assert any(f"fallback={why}" in x for x in logs.diff()), (why, logs.lines)
            assert not any("cheaper" in x for x in logs.lines), logs.lines
            await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
            assert c.offer is None and not wcfi_bot.discount_ask_due(f, c, S, now=NOW), (why, c.offer)
            assert not wcfi_bot.price_ask(c), why


async def case_under18_regex_still_runs_in_an_outage():
    f, c = _open(), _cand("im 16 any cheaper?")
    with Logs() as logs:
        await _one(f, c, Jev(error="read timed out", cause=TimeoutError))
    assert wcfi_signals.answer(c)[:3] == (False, {}, "timeout")
    d = logs.diff()
    assert len(d) == 1 and "under18_jev=None under18_regex=True " in d[0] and "fallback=timeout" in d[0], logs.lines
    aid, fid = "acc_sig_minor1", 19_601
    fake, _ = await _entered(aid, fid)
    n = len(fake.sent)
    await _say(aid, fid, "im 16 any cheaper?")
    await _bot_tick(aid, jev=Jev(error="read timed out", cause=TimeoutError))
    assert fake.sent[n:] == [] and (await _st(aid, fid))["done_reason"] == pic_rating.FLAGGED_MINOR, fake.sent[n:]


async def case_wall_time_is_per_try_timeout_times_tries():
    assert wcfi_signals.TIMEOUT_S == 4.0 and wcfi_signals.MAX_RETRIES == 1 and wcfi_signals.WALL_S == 8.0
    seen = {}

    async def ask_one(client_of, account_id, st, questions, model, timeout_s, error, headers=None):
        seen.update(model=model, timeout=timeout_s, qids=sorted(questions),
                    kind={type(q).__name__ for q in questions.values()})
        return ns(choices={"price_reaction": ns(probabilities=FULL), "says_under_18": ns(probabilities=NO)}), 5

    with patch.object(_jev, "ask_one", ask_one):
        probs = await wcfi_signals._ask({"fan_new_messages": "x", "ppv": "y"}, "x", (wcfi_signals.PRICE, wcfi_signals.UNDER18))
    assert seen == {"model": wcfi_signals.MODEL, "timeout": 8.0, "qids": ["price_reaction", "says_under_18"],
                    "kind": {"Choice"}}, seen
    assert probs == {"price_reaction": FULL, "says_under_18": NO}, probs


FULL = {"wants_lower": 0.7, "refuses_or_accepts": 0.0, "asks_price": 0.0, "other_cost": 0.0, "other": 0.3}
NO = {"true": 0.1, "false": 0.9}


async def case_bad_probability_map_is_a_failure_and_not_saved():
    bad = [{}, {"wants_lower": .9, "other": .1}, {**FULL, "wants_lower": float("nan")},
           {**FULL, "other": float("inf")}, {**FULL, "other": 1.5}, {**FULL, "asks_price": -0.1}]

    def answering(probs):
        async def ask_one(*a, **kw):
            return ns(choices={"price_reaction": ns(probabilities=probs), "says_under_18": ns(probabilities={})}), 5
        return ask_one

    for probs in bad:
        f, c = _open(), _cand("any cheaper?")
        with patch.object(_jev, "ask_one", answering(probs)), Logs() as logs:
            stats = await wcfi_signals.prepass("x", {1: c}, {1: f}, S, keys=True, now=NOW)
        assert stats["failed"] == 1 and stats["ok"] == 0 and fan_state(f, KEY) == {}, (probs, stats)
        assert wcfi_signals.answer(c)[:3] == (False, {}, "error:BadAnswer"), (probs, wcfi_signals.answer(c))
        assert any("fallback=error:BadAnswer" in x for x in logs.diff()), logs.lines
    fans = {i: _fan({"close_at": (NOW - HOUR).isoformat()}, fid=i) for i in range(1, 5)}
    by_fan = {i: _cand("too much", fid=i) for i in fans}
    with patch.object(_jev, "ask_one", answering({"wants_lower": .9})):
        stats = await wcfi_signals.prepass("x", by_fan, fans, S, keys=True, now=NOW)
    assert stats["failed"] == 3 and stats["stopped"] == 1, stats
    assert all(fan_state(fans[i], KEY) == {} for i in fans)


class DbDown(Exception):
    pass


async def case_db_error_gives_that_fan_no_trigger_and_the_sweep_goes_on():
    secret = "zebrasecret"
    real_paid, real_thread, real_commit = wcfi_rate._paid, wcfi_signals._thread, wcfi_signals._commit
    n = {"paid": 0}

    async def paid(*a):
        n["paid"] += 1
        if n["paid"] == 1:
            raise DbDown(secret)
        return await real_paid(*a)

    async def fresh(account_id, fan_id):
        if fan_id == 1:
            raise DbDown(secret)
        return {}

    async def thread(account_id, fan_id, *a):
        if fan_id == 2:
            raise DbDown(secret)
        return await real_thread(account_id, fan_id, *a)

    async def commit(account_id, fid, saved):
        if fid == 1:
            raise DbDown(secret)
        return await real_commit(account_id, fid, saved)

    def sweep(k):
        fans = {i: _fan({"close_at": (NOW - HOUR).isoformat()}, fid=i) for i in range(1, k + 1)}
        return fans, {i: _cand("any cheaper?", fid=i) for i in fans}

    fans, by_fan = sweep(2)
    with patch.object(wcfi_rate, "_paid", paid), Logs() as logs:
        stats = await _sweep(by_fan, fans, Jev(.1))
    assert [wcfi_signals.answer(by_fan[i]).fallback for i in fans] == ["error:DbDown", None], stats
    assert wcfi_signals.answer(by_fan[1])[:3] == (False, {}, "error:DbDown") and stats["ok"] == 1, stats
    fans, by_fan, jev = *sweep(3), Jev(.1)
    with patch.multiple(wcfi_signals, _fresh=fresh, _thread=thread), Logs() as more:
        stats = await _sweep(by_fan, fans, jev)
    logs.lines += more.lines
    assert [wcfi_signals.answer(by_fan[i]).fallback for i in fans] == ["error:DbDown", "error:DbDown", None], stats
    assert stats["ok"] == 1 and stats["failed"] == 2, stats
    assert [fan_state(fans[i], KEY) == {} for i in fans] == [True, True, False]
    fans, by_fan, jev = *sweep(2), Jev(.1)
    with patch.object(wcfi_signals, "_commit", commit), Logs() as more:
        stats = await _sweep(by_fan, fans, jev)
    logs.lines += more.lines
    assert [wcfi_signals.answer(by_fan[i]).fallback for i in fans] == [None, None], stats
    assert stats["ok"] == 2 and stats["failed"] == 0, stats
    assert [fan_state(fans[i], KEY) == {} for i in fans] == [True, False]
    assert not any(secret in x for x in logs.lines), logs.lines


async def case_save_failure_keeps_the_jev_verdict_for_the_turn_uncached():
    secret = "zebrasecret"

    async def commit(*a):
        raise DbDown(secret)

    for p, want in ((.1, False), (.9, True)):
        f, c, jev = _open(), _cand("any cheaper?"), Jev(p)
        with patch.object(wcfi_signals, "_commit", commit), Logs() as logs:
            stats = await _one(f, c, jev)
        a = wcfi_signals.answer(c)
        assert a.price_ask is want and a.fallback is None and a.probs["price_reaction"]["wants_lower"] == p, a
        assert len(jev.calls) == 1 and stats["failed"] == 0 and fan_state(f, KEY) == {}, stats
        saves = [x for x in logs.lines if "save:DbDown" in x]
        assert len(saves) == 1 and not any(secret in x or "cheaper" in x for x in logs.lines), logs.lines
        await wc._prep_offer("acc", c, f, S, keys=True, paid=False)
        assert (c.offer is not None and c.offer.trigger == "haggle") is want, c.offer


async def case_older_turn_never_overwrites_a_newer_saved_one():
    aid, fid = "acc_sig_c5", 19_304
    await _db_fan(aid, fid, [])
    a_asked, calls = asyncio.Event(), []

    async def ask(st, account_id, qs=()):
        calls.append(st["fan_new_messages"])
        if st["fan_new_messages"] == "too much":
            a_asked.set()
            await asyncio.sleep(0.2)
        return await Jev(.8)(st, account_id, qs)

    def run(c):
        return wcfi_signals.prepass(aid, {fid: c}, {fid: _open()}, S, keys=True, now=NOW)

    a, b = _cand("too much", fid=fid), _cand("too much|pls", ids=(11, 12), fid=fid)
    with patch.object(wcfi_signals, "_ask", ask):
        first = asyncio.create_task(run(a))
        await asyncio.wait_for(a_asked.wait(), 2)
        await run(b)
        assert not first.done() and (await _saved(aid, fid))["turn"] == ["11", "12"]
        await first
        assert (await _saved(aid, fid))["turn"] == ["11", "12"], await _saved(aid, fid)
        assert wcfi_signals.answer(a).fallback is None and wcfi_signals.answer(b).fallback is None
        await run(_cand("too much|pls", ids=(11, 12), fid=fid))
    assert calls == ["too much", "too much\npls"], calls


async def case_two_saves_for_one_fan_never_interleave():
    aid, fid = "acc_sig_c6", 19_306
    await _db_fan(aid, fid, [])
    read, go, opened = asyncio.Event(), asyncio.Event(), []

    class Held:
        def __init__(self, s):
            self._s = s

        async def get(self, *a, **k):
            fan = await self._s.get(*a, **k)
            read.set()
            await go.wait()
            return fan

        def __getattr__(self, name):
            return getattr(self._s, name)

    @asynccontextmanager
    async def session():
        opened.append(1)
        async with get_session() as s:
            yield Held(s) if len(opened) == 1 else s

    def rec(*ids):
        return {"turn": [str(i) for i in ids], "due": ["price"], "model": "m", "version": "v", "probs": {}}

    with patch.object(wcfi_signals, "get_session", session):
        older = asyncio.create_task(wcfi_signals._commit(aid, fid, rec(10)))
        await asyncio.wait_for(read.wait(), 2)
        newer = asyncio.create_task(wcfi_signals._commit(aid, fid, rec(11, 12)))
        await asyncio.sleep(0.1)
        go.set()
        await asyncio.gather(older, newer)
    assert (await _saved(aid, fid))["turn"] == ["11", "12"], await _saved(aid, fid)


async def case_raw_error_text_never_reaches_a_log():
    secret = "zebrasecret"

    class Boom:
        def __init__(self, exc):
            self.exc = exc

        async def system_one(self, *a, **kw):
            raise self.exc

    async def key(_):
        return "k"

    rows = ((RuntimeError(f"400 bad request: state echoed {secret} too much"), "error:RuntimeError"),
            (asyncio.TimeoutError(), "timeout"))
    for exc, want in rows:
        f, c = _open(), _cand(f"{secret} too much")
        with Logs() as logs, patch("tenant_keys.typesafe_key_for", key), \
                patch.object(wcfi_signals, "_client", lambda _k: Boom(exc)):
            stats = await wcfi_signals.prepass("x", {1: c}, {1: f}, S, keys=True, now=NOW)
        assert stats["failed"] == 1 and fan_state(f, KEY) == {}, stats
        a = wcfi_signals.answer(c)
        assert a.fallback == want, a
        assert logs.diff() and f"fallback={want}" in logs.diff()[0], logs.lines
        assert not any(secret in x for x in logs.lines), logs.lines
    for msg in (f"he said {secret}", f"{secret}: too much", f"TimeoutError: {secret}"):
        f, c = _open(), _cand("too much")
        with Logs() as logs:
            await _one(f, c, Jev(error=msg))
        assert wcfi_signals.answer(c).fallback == "error:GateError", msg
        assert not any(secret in x for x in logs.lines), logs.lines


async def case_a_due_fan_always_gets_an_answer_with_a_reason():
    text = "can I get it lil lowwer"
    rows = [
        ("off", {"env": "0"}, {}),
        ("no_key", {}, {"keys": False}),
        ("requeue", {}, {"requeue": True}),
    ]
    for want, env, kw in rows:
        f, c, jev = _open(), _cand(text), Jev(.9)
        with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": env.get("env", "1")}):
            await _one(f, c, jev, **kw)
            a = wcfi_signals.answer(c)
        assert jev.calls == [] and a[:3] == (False, {}, want), (want, a)
    f, jev = _open(), Jev(.9)
    await _one(f, _cand(text), jev)
    for kw in ({"keys": False}, {"requeue": True}, {}):
        c = _cand(text)
        with patch("tenant_keys.typesafe_key_for", AsyncMock(return_value="k")):
            await _one(f, c, jev, **kw)
        assert wcfi_signals.answer(c)[:3] == (True, fan_state(f, KEY)["probs"], None), kw
    with patch.dict(os.environ, {"WCFI_JEV_SIGNALS": "0"}):
        c = _cand(text)
        await _one(f, c, jev)
        assert wcfi_signals.answer(c).fallback == "off"
    assert len(jev.calls) == 1


async def case_overlapping_sweep_waits_for_the_commit():
    aid, fid = "acc_sig_c2", 19_301
    await _db_fan(aid, fid, [(fid * 10 + 1, "in", "hey", timedelta(minutes=5)),
                             (fid * 10 + 2, "out", "a lil gift", timedelta(minutes=4)),
                             (fid * 10 + 3, "in", "too much", timedelta(minutes=3))])
    gate, real, jev = asyncio.Event(), wcfi_signals._commit, Jev(.8)

    async def held(*a):
        await gate.wait()
        return await real(*a)

    async def sweep(fan) -> wc._Candidate:
        c = (await wc._gather(aid, {fid}))[fid]
        await wcfi_signals.prepass(aid, {fid: c}, {fid: fan}, S, keys=True, now=NOW)
        return c

    stale = [Fan(account_id=aid, fan_id=fid, tags="[]", custom_fields=_open().custom_fields,
                 gather_close_at=NOW - HOUR) for _ in range(3)]
    with patch.object(wcfi_signals, "_ask", jev), patch.object(wcfi_signals, "_commit", held):
        first = asyncio.create_task(sweep(stale[0]))
        for _ in range(100):
            await asyncio.sleep(0.01)
            if jev.calls:
                break
        await asyncio.sleep(0.05)
        second = asyncio.create_task(sweep(stale[1]))
        await asyncio.sleep(0.1)
        assert len(jev.calls) == 1 and not first.done(), jev.calls
        gate.set()
        await asyncio.gather(first, second)
        assert fan_state(stale[0], KEY)["probs"] == fan_state(stale[1], KEY)["probs"]
        c = await sweep(stale[2])
    assert len(jev.calls) == 1, jev.calls
    assert wcfi_signals.answer(c).fallback is None and (await _saved(aid, fid))["turn"] == [str(fid * 10 + 3)]


async def case_turn_ids_and_text_share_one_slice():
    aid, fid = "acc_sig_c3", 19_302
    a_id, b_id = fid * 10 + 3, fid * 10 + 5
    f = await _db_fan(aid, fid, [(fid * 10 + 1, "in", "hey", timedelta(minutes=6)),
                                 (fid * 10 + 2, "out", "a lil gift", timedelta(minutes=5)),
                                 (a_id, "in", "too much", timedelta(minutes=4)),
                                 (fid * 10 + 4, "out", "", timedelta(minutes=3), "image_reply"),
                                 (b_id, "in", "can u do better", timedelta(minutes=2))])
    c = (await wc._gather(aid, {fid}))[fid]
    assert c.turn_ids == [a_id, b_id], c.turn_ids
    jev = Jev(.8)
    await _sweep({fid: c}, {fid: f}, jev, aid=aid)
    st = jev.calls[0]
    assert st["fan_new_messages"] == "can u do better", st
    assert fan_state(f, KEY)["turn"] == [str(b_id)], fan_state(f, KEY)
    assert any(e["text"] == "too much" for e in st["thread"]), st["thread"]
    assert wcfi_signals.answer(c).fallback is None


async def case_thread_stops_before_the_turn():
    aid, fid = "acc_sig_c4", 19_303
    turn_id = fid * 10 + 3
    f = await _db_fan(aid, fid, [(fid * 10 + 1, "in", "hey", timedelta(minutes=5)),
                                 (fid * 10 + 2, "out", "a lil gift", timedelta(minutes=4)),
                                 (turn_id, "in", "too much", timedelta(minutes=3))])
    c = (await wc._gather(aid, {fid}))[fid]
    await _db_msg(aid, fid, fid * 10 + 9, "in", "newer one", timedelta(seconds=10))
    jev = Jev(.8)
    await _sweep({fid: c}, {fid: f}, jev, aid=aid)
    st = jev.calls[0]
    assert st["fan_new_messages"] == "too much" and fan_state(f, KEY)["turn"] == [str(turn_id)], st
    assert [e["text"] for e in st["thread"]] == ["hey", "a lil gift"], st["thread"]


async def case_sweep_deadline_leaves_the_rest_without_a_trigger():
    fans = {i: _fan({"close_at": (NOW - HOUR).isoformat()}, fid=i) for i in range(1, 6)}
    by_fan = {i: _cand("too much", fid=i) for i in fans}
    jev = Jev(.8, delay=0.2)
    with patch.object(wcfi_signals, "DEADLINE_S", 0.3), Logs() as logs:
        stats = await _sweep(by_fan, fans, jev)
    assert len(jev.calls) == 2 and stats["deadline"] == 3 and stats["ok"] == 2, stats
    assert [wcfi_signals.answer(by_fan[i]).fallback for i in fans] == [None, None] + ["deadline"] * 3
    assert all(fan_state(fans[i], KEY) == {} for i in (3, 4, 5))
    late = [x for x in logs.lines if x.startswith("wcfi_sig deadline")]
    assert len(late) == 1 and "fans=3" in late[0] and not any("fallback=deadline" in x for x in logs.lines), logs.lines
    assert wcfi_signals.DEADLINE_S == 20.0


async def case_reopened_or_handed_off_turn_is_asked():
    text = "can I get it lil lowwer"
    f, c, jev = _open(), _cand(text), Jev(.8)
    c.messages.append(("out", "hehe"))
    c.msg_ids.append(99)
    c.last_dir, c.last_id, c.last_idx = "out", 99, 3
    f.custom_fields = json.dumps({**json.loads(f.custom_fields), wcfi_react.STATE_KEY: {"msg": "99"}})
    await _one(f, c, jev)
    assert len(jev.calls) == 1 and jev.calls[0]["fan_new_messages"] == text, jev.calls
    assert jev.calls[0]["her_last_line"] == "a lil gift 😘" and c.last_dir == "out", jev.calls
    assert fan_state(f, KEY)["turn"] == ["11"], fan_state(f, KEY)
    assert wcfi_signals.answer(c)[:3] == (True, fan_state(f, KEY)["probs"], None)

    g, h, jev = _open(), _cand(text), Jev(.1)
    h.messages.append(("out", "heyy thanks for subbing"))
    h.msg_ids.append(99)
    h.last_dir = "out"
    h.turn.last_worded_in, h.turn.window_open, h.last_worded_index = text, True, 2
    await _one(g, h, jev)
    assert jev.calls == [], jev.calls
    await _one(g, h, jev, handoff_ids={1})
    await _one(g, h, jev, handoff_ids={1})
    assert len(jev.calls) == 1 and fan_state(g, KEY)["turn"] == ["11"], jev.calls
    assert h.handoff_index is None and wcfi_signals.answer(h)[:3] == (False, fan_state(g, KEY)["probs"], None)


@_jev_stubbed
async def case_wired_sweep_asks_the_reopened_turn_once():
    aid, fid = "acc_sig_r1", 19_401
    fake, _, n, _ = await _react_haggled(aid, fid)
    real_send, sends = fake.send_message, {"n": 0}

    def flaky(chat_id, text, **kw):
        sends["n"] += 1
        if sends["n"] == 2:
            raise RuntimeError("of down")
        return real_send(chat_id, text, **kw)
    fake.send_message = flaky
    unsaved, up, seen, real_prep = Jev(.8), Jev(.8), [], wc._prep_offer

    async def commit(*a):
        raise DbDown("x")

    async def spy(aid, c, *a, **kw):
        if c.reacted:
            seen.append(wcfi_signals.answer(c))
        return await real_prep(aid, c, *a, **kw)
    with patch.object(wcfi_signals, "_ask", unsaved), patch.object(wcfi_signals, "_commit", commit):
        await _react_tick(aid, jev=None)
    assert len(unsaved.calls) == 1 and _texts(fake)[n:] == [CHAT], (unsaved.calls, fake.sent[n:])
    assert wcfi_signals.PRICE not in (await _saved(aid, fid)).get("probs", {}), await _saved(aid, fid)
    with patch.object(wcfi_signals, "_ask", up), patch.object(wc, "_prep_offer", spy):
        await _react_tick(aid, jev=None)
    assert len(up.calls) == 1 and up.calls[0]["fan_new_messages"] == "gimme for 3$", up.calls
    probs = (await _saved(aid, fid))["probs"]
    assert [x[:3] for x in seen] == [(True, probs, None)], seen


@_jev_stubbed
async def case_wired_handoff_turn_reads_its_answer_at_prep_offer():
    aid, fid = "acc_sig_h1", 19_501
    jev, seen, real_prep = Jev(.8), [], wc._prep_offer

    async def spy(aid, c, *a, **kw):
        seen.append((c.handoff_index, wcfi_signals.answer(c)))
        return await real_prep(aid, c, *a, **kw)
    with patch.object(wcfi_signals, "_ask", jev):
        await _closed_and_discounted(aid, fid)
        await _say(aid, fid, "can I get it lil lowwer")
        async with get_session() as s:
            s.add(Message(account_id=aid, fan_id=fid, message_id=fid * 10_000 + 9001, direction="out",
                          body="heyy thanks for subbing", automation_kind="welcome", media_count=0, raw_json="{}",
                          created_at=datetime.utcnow() + timedelta(seconds=1)))
        with patch.object(wc, "_prep_offer", spy):
            await _bot_tick(aid, only_fan_ids=[fid], force_ids=[fid], turn_handoff_ids=[fid], jev=None)
    assert len(jev.price) == 1 and jev.price[0]["fan_new_messages"] == "can I get it lil lowwer", jev.calls
    probs = (await _saved(aid, fid))["probs"]
    assert [(h, x[:3]) for h, x in seen] == [(None, (True, probs, None))], seen


async def _saved(aid: str, fid: int) -> dict:
    async with get_session() as s:
        f = (await s.execute(select(Fan).where(Fan.account_id == aid, Fan.fan_id == fid))).scalar_one()
        return fan_state(f, KEY)


ASK_ONLY = {"second_discount_when": "ask"}


@_jev_stubbed
async def case_live_sweeps_ask_once_per_inbound_and_keep_the_answer():
    aid, fid = "acc_sig1", 19_201
    jev = Jev(.2)
    with patch.object(wcfi_signals, "_ask", jev):
        await _closed_and_discounted(aid, fid)
        assert jev.price == [], jev.calls
        mid = await _say(aid, fid, "can I get it lil lowwer")
        await _bot_tick(aid, replans=1, jev=None, tuning=ASK_ONLY)
        assert jev.price == [], jev.calls
        for _ in range(3):
            await _bot_tick(aid, jev=None, tuning=ASK_ONLY)
        assert len(jev.price) == 1, jev.calls
        st = jev.price[0]
        assert st["fan_new_messages"] == "can I get it lil lowwer" and st["ppv"].endswith("not bought"), st
        assert st["thread"] and {"from", "text", "when"} <= set(st["thread"][-1]), st["thread"]
        assert all(e["text"] != "can I get it lil lowwer" for e in st["thread"]), st["thread"]
        saved = await _saved(aid, fid)
        assert saved["turn"] == [str(mid)] and saved["versions"]["price_reaction"] == "3620c9a9e886", saved
        mid2 = await _say(aid, fid, "pls")
        await _bot_tick(aid, jev=None, tuning=ASK_ONLY)
        await _bot_tick(aid, jev=None, tuning=ASK_ONLY)
    assert len(jev.price) == 2 and (await _saved(aid, fid))["turn"] == [str(mid), str(mid2)], jev.calls


def case_rated_lane_and_price_due_respect_the_rate_ttl():
    fresh, stale = (NOW - HOUR).isoformat(), (NOW - STALE).isoformat()
    for done, want in ((fresh, True), (stale, False)):
        nopic = _fan({"close_at": (NOW - 2 * HOUR).isoformat(), "done_at": done, "done_reason": "rated_nopic",
                      "discount_at": fresh})
        c = _bot(_cand("are you a bot"))
        assert wcfi_bot.discount_ask_due(nopic, c, S, now=NOW) is want, done
        assert wcfi_bot.rated_lane(nopic, c, S, allowed=False, keys=True, now=NOW) is want, done
        rated = _discounted(done_at=done)
        assert wcfi_bot.rated_ask_due(rated, c, S.bot_rated_lines, now=NOW) is want, done
        assert wcfi_bot.rated_lane(rated, c, S, allowed=True, keys=False, now=NOW) is want, done
        assert (wcfi_signals.due(rated, _cand("too much"), S, now=NOW) is not None) is want, done
    assert wcfi_rate.TTL == timedelta(hours=48)


def case_rated_lane_ttl_without_done_at_anchors_on_the_rating():
    for at, want in (((NOW - HOUR).isoformat(), True), ((NOW - STALE).isoformat(), False)):
        f, c = _fan({"rating": {**REC, "at": at}}), _bot(_cand("are you a bot"))
        f.gather_close_at = None
        assert wcfi_bot.rated_ask_due(f, c, S.bot_rated_lines, now=NOW) is want, at
        assert wcfi_bot.rated_lane(f, c, S, allowed=True, keys=False, now=NOW) is want, at


def case_rate_ttl_reads_offset_timestamps_as_utc():
    rows = (((NOW - HOUR).isoformat() + "+00:00", True), ((NOW - STALE).isoformat() + "+00:00", False),
            ((NOW - HOUR + 2 * HOUR).isoformat() + "+02:00", True),
            ((NOW - STALE + 2 * HOUR).isoformat() + "+02:00", False))
    for done, want in rows:
        f, c = _discounted(done_at=done), _bot(_cand("are you a bot"))
        assert wcfi_bot.rated_ask_due(f, c, S.bot_rated_lines, now=NOW) is want, done


def case_rate_ttl_closes_on_future_or_overflowing_anchors():
    rows = (({"done_at": (NOW + HOUR).isoformat()}, NOW + HOUR + wcfi_rate.TTL),
            ({"done_at": None, "rating": {**REC, "at": (NOW + HOUR).isoformat()}}, NOW + HOUR + wcfi_rate.TTL),
            ({"done_at": "9999-12-31T00:00:00"}, None),
            ({"done_at": "9999-12-31T23:00:00-05:00"}, None))
    for kw, ends in rows:
        f, c = _discounted(**kw), _bot(_cand("are you a bot"))
        assert wcfi_bot.reopen_ends(f) == ends, kw
        assert wcfi_bot.rated_ask_due(f, c, S.bot_rated_lines, now=NOW) is False, kw
        assert wcfi_bot.rated_lane(f, c, S, allowed=True, keys=True, now=NOW) is False, kw


def _b(fid, *, quiet=False, ends=None, n=1, close=None):
    return ns(fan_id=fid, quiet=quiet, reopen_ends=ends, fan_msg_n=n, close_reason=close, rate=None, bot_nopic=None)


def case_batch_fills_active_fans_first_then_reopened_by_earliest_ttl():
    soon, late = NOW, NOW + HOUR
    rows = (
        ("full of active incl quiet", 2, False, [_b(1), _b(2, quiet=True), _b(3, ends=soon, n=9)], [1, 2]),
        ("quiet reopened takes no reserve", 2, False, [_b(1), _b(2), _b(3, ends=soon, quiet=True)], [1, 2]),
        ("spare slots, cap 1", 5, False, [_b(1), _b(3, ends=late, n=9), _b(4, ends=soon), _b(5, ends=late)], [1, 4]),
        ("earliest ttl beats message count", 5, False, [_b(3, ends=late, n=9), _b(4, ends=soon)], [4]),
        ("cap after llm filter", 5, True, [_b(1, close="x"), _b(3, ends=soon), _b(4, ends=late, close="x")], [1, 4]),
        ("cap 2 at limit 10", 10, False, [_b(3, ends=late), _b(4, ends=soon), _b(5, ends=late + HOUR)], [4, 3]),
    )
    for why, limit, capped, cands, want in rows:
        got, _ = wc._batch(cands, ns(limit=limit, max_replies=5, llm_capped=capped))
        assert [c.fan_id for c in got] == want, (why, [c.fan_id for c in got])


async def case_price_lane_closes_after_the_rate_ttl():
    for done, want in (((NOW - HOUR).isoformat(), True), ((NOW - STALE).isoformat(), False)):
        f, c, jev = _discounted(done_at=done), _cand("can I get it lil lowwer"), Jev(.9)
        await _one(f, c, jev)
        assert (len(jev.price) == 1) is want, done
        assert wcfi_bot.discount_ask_due(f, c, S, now=NOW) is want, done
        assert wcfi_bot.rated_lane(f, c, S, allowed=False, keys=True, now=NOW) is want, done


def _to(fake, fid: int, n: int) -> list[str]:
    return [t for chat, t, _ in fake.sent[n:] if int(chat) == fid]


@_jev_stubbed
async def case_reopened_graduated_fan_never_displaces_an_active_one():
    aid = "acc_sig_sort1"
    old, new = 19_601, _normal_fan(19_700)
    with patch.object(wcfi_signals, "_ask", Jev(.1)):
        fake, _ = await _closed_and_discounted(aid, old)
        await _say(aid, old, "are you a bot")
        await _new_fan(aid, new)
        n = len(fake.sent)
        res = await _bot_tick(aid, limit=1, jev=None)
    assert res["candidates"] == 1 and _to(fake, new, n) and not _to(fake, old, n), (res, fake.sent[n:])


@_jev_stubbed
async def case_fan_rated_before_graduating_is_active_not_reopened():
    aid = "acc_sig_sort3"
    old, fresh = 19_951, _normal_fan(19_960)
    with patch.object(wcfi_signals, "_ask", Jev(.1)):
        fake, _ = await _closed_and_discounted(aid, old)
        await _say(aid, old, "are you a bot")
        await _new_fan(aid, fresh)
        async with get_session() as s:
            (await s.get(Fan, (aid, fresh))).custom_fields = json.dumps(
                {pic_rating.STATE_KEY: {"rating": {**REC, "at": datetime.utcnow().isoformat()}}})
        await _say(aid, fresh, "are you a bot")
        n = len(fake.sent)
        res = await _bot_tick(aid, limit=1, jev=None)
    assert res["candidates"] == 1 and _to(fake, fresh, n) and not _to(fake, old, n), (res, fake.sent[n:])


@_jev_stubbed
async def case_reopened_graduated_fans_have_their_own_cap():
    aid = "acc_sig_sort2"
    a, b, new = 19_801, 19_802, _normal_fan(19_900)
    with patch.object(wcfi_signals, "_ask", Jev(.1)):
        await _closed_and_discounted(aid, a)
        fake, _ = await _closed_and_discounted(aid, b)
        await _say(aid, a, "are you a bot")
        await _say(aid, b, "are you a bot")
        await _new_fan(aid, new)
        n = len(fake.sent)
        res = await _bot_tick(aid, limit=5, jev=None)
    assert res["candidates"] == 2 and _to(fake, new, n), (res, fake.sent[n:])
    assert bool(_to(fake, a, n)) != bool(_to(fake, b, n)), fake.sent[n:]


@_jev_stubbed
async def case_missing_answer_claims_no_fan():
    rows = ((0, patch.object(wcfi_signals, "prepass", _noop)), (0, patch.object(wcfi_signals, "SWEEP_CAP", 0)),
            (0, patch.object(wcfi_signals, "DEADLINE_S", -1)), (1, patch.dict(os.environ, {})))
    for i, (want, ctx) in enumerate(rows):
        aid, fid = f"acc_sig_miss{i}", 20_001 + i
        with patch.object(wcfi_signals, "_ask", Jev(.9)):
            fake, _ = await _closed_and_discounted(aid, fid)
            await _say(aid, fid, "can I get it lil lowwer")
            n = len(fake.sent)
            with ctx:
                res = await _bot_tick(aid, jev=None)
        assert res["candidates"] == want and bool(_to(fake, fid, n)) is bool(want), (i, res, fake.sent[n:])


async def _noop(*a, **kw) -> dict:
    return {}


def case_docs_name_the_question():
    root = Path(__file__).resolve().parents[2] / "docs/prompts"
    row = next(line for line in (root / "README.md").read_text().splitlines() if "`wcfi_signals.QUESTIONS`" in line)
    for part in ("WCFI_JEV_SIGNALS", "0.46", wcfi_signals.MODEL, wcfi_signals.question_version("price_reaction"),
                 "wants_lower"):
        assert part in row, (part, row)
    doc = (root / "new/current-repo.md").read_text()
    q = wcfi_signals.QUESTIONS["price_reaction"]
    assert q["instructions"] in doc and all(v in doc for v in q["criteria"].values())


async def case_missing_stop_answer_never_fires_standalone_jev_call():
    have_qs = (wcfi_signals.UNDER18, *wcfi_signals.TALK)
    saved = {
        "turn": ["11"], "model": wcfi_signals.MODEL,
        "versions": {q: wcfi_signals.question_version(q) for q in have_qs},
        "probs": {q: {"true": 0.01, "false": 0.99} for q in have_qs},
    }
    for f, keys, want_due in ((Fan(account_id="acc_stop_only", fan_id=1, tags="[]"), True, 0), (_open(), False, 1)):
        wcfi_signals.put_fan_state(f, KEY, saved)
        c = _cand("hey babe")
        c.messages, c.msg_ids, c.turn_ids = [("in", "hey babe")], [11], [11]
        c.last_dir, c.last_in_id = "in", "11"
        jev = Jev(.05)
        with patch.object(wcfi_signals, "_ask", jev), patch.object(wcfi_signals._jev, "has_key", _true):
            stats = await wcfi_signals.prepass("acc_stop_only", {c.fan_id: c}, {c.fan_id: f}, S, keys=keys, now=NOW)
        assert jev.calls == [] and stats["asked"] == 0 and stats["due"] == want_due, (keys, jev.calls, stats)
        assert wcfi_signals.answer(c).stop is False and wcfi_signals.talk_ok(wcfi_signals.answer(c))


async def case_overlapping_sweep_skips_call_when_only_stop_remains():
    have_qs = (wcfi_signals.UNDER18, *wcfi_signals.TALK)
    fresh_saved = {
        "turn": ["11"], "model": wcfi_signals.MODEL,
        "versions": {q: wcfi_signals.question_version(q) for q in have_qs},
        "probs": {q: {"true": 0.01, "false": 0.99} for q in have_qs},
    }
    async def fresh(_aid, _fid):
        return fresh_saved
    jev = Jev(.05)
    c = _cand("hey babe")
    c.messages, c.msg_ids, c.turn_ids = [("in", "hey babe")], [11], [11]
    with patch.object(wcfi_signals, "_fresh", fresh), patch.object(wcfi_signals, "_ask", jev):
        got, asked, stored = await wcfi_signals._resolve(
            "acc_ov", 1, c, None, (*have_qs, wcfi_signals.STOP), [("11", "hey babe")], NOW)
    assert got == fresh_saved and asked is False and stored is True and jev.calls == [], (got, asked, stored, jev.calls)


if __name__ == "__main__":
    _harness.run()
