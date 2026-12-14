#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
from datetime import datetime, timedelta  # noqa: E402
from unittest.mock import patch  # noqa: E402

from sqlalchemy import func, select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import clara_reads_api as c  # noqa: E402
from automations.full_ai_look import MODE  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import AiDecision, Employee, Fan, MassRun, Message  # noqa: E402

IDS = fx.seed_two_agencies()
CA, CB = IDS["creator_a"], IDS["creator_b"]
A = fx.login_owner("agency_a_owner")
B = fx.login_owner("agency_b_owner")
FAN, QUIET = 50_000_001, 50_000_002
NOW = datetime.utcnow().replace(microsecond=0)
T = NOW - timedelta(hours=3)


def _rj(**kw) -> str:
    base = {"parts": [{"text": "SECRET-BOT-WORDS"}], "attempts": [{"writer": "w", "outcome": "ok"}],
            "script": {"event": "talk", "reason": "talk", "buyer": False,
                       "signals": {"wants": True, "too_expensive": False}, "talk": {"writer": "one_ai:kimi"}},
            "fan_info": {"of_display_name": "Made Up"}, "first_landed_s": 40}
    for k, v in kw.items():
        if k == "script":
            base["script"] = {**base["script"], **v}
        else:
            base[k] = v
    return json.dumps(base)


async def _seed() -> int:
    async with get_session() as s:
        emp = Employee(display_name="Day Chatter", user_id=IDS["agency_a_owner"])
        other = Employee(display_name="Other Agency Chatter", user_id=IDS["agency_b_owner"])
        run = MassRun(account_id=CA, status="ok")
        s.add_all([emp, other, run])
        s.add(Fan(account_id=CA, fan_id=FAN, of_display_name="Made Up", lifetime_spend_cents=12_500))
        s.add(Fan(account_id=CA, fan_id=QUIET, of_username="quietone"))
        await s.flush()

        def msg(i, minutes, direction, body, **kw):
            s.add(Message(account_id=CA, fan_id=kw.pop("fan", FAN), message_id=i, direction=direction, body=body,
                          created_at=T + timedelta(minutes=minutes), **kw))
        msg(1, 0, "in", "hey you")
        msg(2, 1, "out", "hi babe", automation_kind="full_ai_chat")
        msg(3, 2, "out", "set for you", automation_kind="full_ai_chat", price_cents=3000, media_count=4,
            purchased_at=T + timedelta(minutes=9))
        msg(4, 3, "out", "big news", mass_run_id=run.id)
        msg(5, 4, "out", "welcome!", automation_kind="send_welcome")
        msg(6, 5, "out", "from a chatter", sent_by_employee_id=emp.id)
        msg(7, 6, "out", "from her own tool")
        msg(8, 7, "in", "tip", is_tip=True, price_cents=500)
        msg(9, 8, "out", "second set", automation_kind="full_ai_chat", price_cents=4500)
        msg(11, 9, "out", "from before the transfer", sent_by_employee_id=other.id)
        msg(12, 60 * 4, "in", "after the window", fan=QUIET)
        msg(10, 0, "in", "anyone there?", fan=QUIET)
        await s.flush()

        def dec(i, minutes, fan=FAN, **kw):
            s.add(AiDecision(id=i, account_id=CA, fan_id=fan, mode=MODE, trigger_kind="inbound", trigger_key=str(i),
                             route=kw.pop("route", "chat"), heat=0, route_row="r", question_version="q",
                             status=kw.pop("status", "sent"), created_at=T + timedelta(minutes=minutes),
                             anchor_created_at=T, **kw))
        dec(900, 1, reply_json=_rj())
        dec(901, 2, route="sell_now", reply_json=_rj(script={"event": "bundle", "talk": {"offered": "S30"}}),
            offer_price_cents=3000, offer_list_cents=3000, offer_item_ref="S30", offer_message_id=3, outcome="bought")
        dec(902, 8, route="sell_now", reply_json=_rj(), offer_price_cents=4500, offer_message_id=9)
        dec(903, 9, status="no_send", reply_json=_rj(stood_down={"check": "human_yield", "reason": "human"}))
        dec(904, 10, status="no_send", reply_json=_rj(script={"silent": "run7:hold:one_ai_error"},
                                                       attempts=[{"writer": "w", "outcome": "error"}]))
        dec(905, 11, status="failed", reply_json=_rj(cut={"check": "send_error", "reason": "OFAPIError"}))
        dec(906, 1, fan=QUIET, status="no_send", reply_json=_rj(stood_down={"check": "overtaken",
                                                                             "reason": "overtaken"}))
        dec(907, -60 * 24 * 9, reply_json=_rj())
        await s.commit()
        return other.id


OTHER = asyncio.run(_seed())


def _get(path, client=A, **params):
    return client.get(c.PREFIX + path, params={"account_id": CA, **params})


def case_chat_names_each_sender_oldest_first() -> None:
    r = _get("/fan-chat", fan_id=FAN)
    assert r.status_code == 200, r.text
    j = r.json()
    got = [(m["id"], m["from"]) for m in j["messages"]]
    assert got == [(1, "fan"), (2, "bot"), (3, "bot"), (4, "mass"), (5, "automation:send_welcome"),
                   (6, "chatter:Day Chatter"), (7, "her team"), (8, "fan"), (9, "bot"), (11, f"chatter:{OTHER}")], got
    assert "Other Agency Chatter" not in r.text
    by = {m["id"]: m for m in j["messages"]}
    assert by[3]["price_cents"] == 3000 and by[3]["bought_at"] and by[3]["media"] == 4 and by[3]["decision_id"] == 901
    assert by[9]["bought_at"] is None and by[9]["decision_id"] == 902
    assert by[8]["tip"] is True and by[1]["text"] == "hey you"
    assert j["fan_name"] == "Made Up" and j["spent_cents"] == 12_500 and j["hasMore"] is False


def case_chat_pages_back() -> None:
    j = _get("/fan-chat", fan_id=FAN, limit=3).json()
    assert [m["id"] for m in j["messages"]] == [8, 9, 11] and j["hasMore"] is True and "|" in (j["older_before"] or "")
    j2 = _get("/fan-chat", fan_id=FAN, limit=3, before=j["older_before"]).json()
    assert [m["id"] for m in j2["messages"]] == [5, 6, 7], j2
    j_plain = _get("/fan-chat", fan_id=FAN, limit=3, before=j["older_before"].split("|")[0]).json()
    assert [m["id"] for m in j_plain["messages"]] == [5, 6, 7], j_plain
    assert _get("/fan-chat", fan_id=FAN, limit=101).status_code == 422


def case_decisions_say_why_without_chat_words() -> None:
    j = _get("/bot-decisions").json()
    ds = {d["id"]: d for d in j["decisions"]}
    assert set(ds) == {900, 901, 902, 903, 904, 905, 906}, set(ds)
    assert ds[901]["offer"]["bought_at"] and ds[901]["offer"]["price_cents"] == 3000 and ds[901]["move"] == "bundle"
    assert ds[902]["offer"]["bought_at"] is None
    assert ds[903]["not_sent_because"] == "stood_down:human"
    assert ds[904]["not_sent_because"] == "run7:hold:one_ai_error" and ds[904]["writer_failures"] == ["error"]
    assert ds[905]["not_sent_because"] == "cut:OFAPIError"
    assert ds[900]["he_signalled"] == ["wants"] and ds[900]["writer"] == "one_ai:kimi"
    assert "SECRET-BOT-WORDS" not in json.dumps(j)
    assert [d["id"] for d in _get("/bot-decisions", fan_id=QUIET).json()["decisions"]] == [906]
    assert {d["id"] for d in _get("/bot-decisions", offers_only=True).json()["decisions"]} == {901, 902}
    old = _get("/bot-decisions", **{"from": (NOW - timedelta(days=10)).date().isoformat(),
                                    "to": (NOW - timedelta(days=4)).date().isoformat()}).json()
    assert [d["id"] for d in old["decisions"]] == [907], old


def case_health_counts() -> None:
    h = _get("/bot-health").json()
    assert h["turns"] == 7 and h["by_status"] == {"sent": 3, "no_send": 3, "failed": 1}, h
    assert h["holds"] == 1 and h["handed_to_person"] == 1 and h["errors"] == 2, h
    assert h["offers"] == 2 and h["offers_marked_bought"] == 1 and h["fans_answered"] == 1, h
    assert h["fans_left_waiting"] == 1 and h["waiting_fan_ids"] == [QUIET], h
    assert h["not_sent_reasons"]["stood_down:overtaken"] == 1 and h["median_first_landed_s"] == 40.0
    assert h["truncated"] is False and h["covers_from"] == h["from"], h
    upto = (T + timedelta(minutes=30)).isoformat()
    assert _get("/bot-health", to=upto).json()["waiting_fan_ids"] == [QUIET]


def case_health_caps_rows() -> None:
    with patch.object(c, "HEALTH_ROWS_MAX", 3):
        h = _get("/bot-health").json()
    assert h["turns"] == 3 and h["truncated"] is True and h["covers_from"] > h["from"], h


def case_logs_hold_counts_never_words() -> None:
    seen: list[str] = []

    class Grab(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())
    lg, grab = logging.getLogger("of-relay.clara_reads"), Grab()
    lg.addHandler(grab)
    old = lg.level
    lg.setLevel(logging.DEBUG)
    try:
        for path, extra in (("/fan-chat", {"fan_id": FAN}), ("/bot-decisions", {}), ("/bot-health", {})):
            assert _get(path, **extra).status_code == 200, path
    finally:
        lg.removeHandler(grab)
        lg.setLevel(old)
    assert len(seen) == 3, seen
    text = "\n".join(seen)
    for words in ("SECRET-BOT-WORDS", "hey you", "set for you", "Made Up", "quietone", "Day Chatter",
                  CA, str(FAN), str(QUIET)):
        assert words not in text, (words, text)

    import server

    class _TapQ:
        def __init__(self):
            self.lines: list[str] = []

        def put_nowait(self, line: str) -> None:
            self.lines.append(line)

    tap = _TapQ()
    assert server.redact_url(f"http://testserver/admin/clara/fan-chat?account_id={CA}&fan_id={FAN}") == \
        "http://testserver/admin/clara/fan-chat"
    with patch.object(server, "_api_log_queue", tap):
        assert _get("/fan-chat", fan_id=FAN).status_code == 200
    assert tap.lines and CA not in "\n".join(tap.lines) and str(FAN) not in "\n".join(tap.lines), tap.lines


def case_limits() -> None:
    assert _get("/bot-health", **{"from": "2026-11-01", "to": "2026-11-20"}).status_code == 422
    assert _get("/bot-decisions", **{"from": "not a date"}).status_code == 422
    assert A.get(c.PREFIX + "/bot-health").status_code == 422
    assert _get("/bot-decisions", limit=51).status_code == 422


def case_owner_own_agency_only() -> None:
    for path, extra in (("/fan-chat", {"fan_id": FAN}), ("/bot-decisions", {}), ("/bot-health", {})):
        assert _get(path, B, **extra).status_code == 403, path
        assert _get(path, fx.login_chatter("chatter_a"), **extra).status_code == 403, path
        assert _get(path, _harness.make_client(), **extra).status_code == 401, path


def case_read_only() -> None:
    async def counts():
        async with get_session() as s:
            return [(await s.execute(select(func.count()).select_from(t))).scalar() for t in (Message, AiDecision, Fan)]
    before = asyncio.run(counts())
    _get("/fan-chat", fan_id=FAN), _get("/bot-decisions"), _get("/bot-health")
    assert asyncio.run(counts()) == before


def case_sender_pure() -> None:
    from types import SimpleNamespace as N
    row = dict(direction="out", automation_kind=None, mass_run_id=None, from_queue=None, sent_by_employee_id=None)
    assert c.sender(N(**row), {}) == "her team"
    assert c.sender(N(**{**row, "mass_run_id": 7, "automation_kind": "mass_premade"}), {}) == "mass"
    assert c.sender(N(**{**row, "sent_by_employee_id": 3}), {}) == "chatter:3"
    assert c.sender(N(**{**row, "direction": "in"}), {}) == "fan"


def case_same_second_pagination_and_fan_scoped_bought() -> None:
    from types import SimpleNamespace as N

    other_fan = 50_000_003
    same_ts = T + timedelta(minutes=20)

    async def add_rows():
        async with get_session() as s:
            s.add(Fan(account_id=CA, fan_id=other_fan, of_username="samesecond"))
            for mid in (101, 102, 103, 104):
                s.add(Message(account_id=CA, fan_id=other_fan, message_id=mid, direction="in", body=f"m{mid}",
                              created_at=same_ts))
            s.add(Message(account_id=CA, fan_id=FAN, message_id=777, direction="out", body="bought by fan 1",
                          price_cents=2500, created_at=T + timedelta(minutes=21), purchased_at=T + timedelta(minutes=22)))
            s.add(Message(account_id=CA, fan_id=other_fan, message_id=777, direction="out", body="unbought offer",
                          automation_kind="full_ai_chat", price_cents=2500, created_at=T + timedelta(minutes=21)))
            s.add(AiDecision(id=990, account_id=CA, fan_id=other_fan, mode=MODE, trigger_kind="inbound",
                             trigger_key="990", route="sell_now", heat=0, route_row="r", question_version="q",
                             status="sent", created_at=T + timedelta(minutes=21), anchor_created_at=same_ts,
                             reply_json=_rj(), offer_price_cents=2500, offer_message_id=777))
            await s.commit()

    asyncio.run(add_rows())
    p1 = _get("/fan-chat", fan_id=other_fan, limit=2).json()
    assert [m["id"] for m in p1["messages"]] == [104, 777] and p1["hasMore"] is True, p1
    p2 = _get("/fan-chat", fan_id=other_fan, limit=2, before=p1["older_before"]).json()
    assert [m["id"] for m in p2["messages"]] == [102, 103] and p2["hasMore"] is True, p2
    p3 = _get("/fan-chat", fan_id=other_fan, limit=2, before=p2["older_before"]).json()
    assert [m["id"] for m in p3["messages"]] == [101] and p3["hasMore"] is False, p3

    ds = {d["id"]: d for d in _get("/bot-decisions", fan_id=other_fan).json()["decisions"]}
    assert ds[990]["offer"]["message_id"] == 777 and ds[990]["offer"]["bought_at"] is None, ds

    async def check_bought():
        async with get_session() as s:
            return await c._bought(s, CA, [N(fan_id=FAN, offer_message_id=777), N(fan_id=other_fan, offer_message_id=777)])

    got = asyncio.run(check_bought())
    assert (FAN, 777) in got and (other_fan, 777) not in got, got
    assert c._before_cursor("|42") == (None, 42)


_harness.run()
