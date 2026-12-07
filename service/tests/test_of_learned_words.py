#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import logging  # noqa: E402
import os  # noqa: E402
import types  # noqa: E402

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

import accounts as account_registry  # noqa: E402
import of_learned_words as lw  # noqa: E402
from automations import _language, _reply_shape  # noqa: E402
from automations import _outbound_guard as og  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import OFLearnedWord  # noqa: E402
from of_client import OFAPIError, _learn_refusal  # noqa: E402

_harness.make_client()
import server  # noqa: E402

AID = "acc_learned_words"
CHAT = "/api2/v2/chats/42/messages"
SENT = "<p>Komm, Baby, ich zeige dir mein Geheimnis</p>"


def _body(highlight: str | None = None, message: str = "Input contains restricted words") -> str:
    errors: dict = {"text": [message]}
    if highlight is not None:
        errors["textHighLight"] = [highlight]
    return json.dumps({"error": {"code": 0, "message": message}, "errors": errors})


def _hl(marker: str = '<span class="m-restricted">{}</span>') -> str:
    return SENT.replace("Geheimnis", marker.format("Geheimnis"))


def _clear() -> None:
    lw._replace(())
    lw._logged.clear()


class _Resp:
    def __init__(self, text: str, status: int = 400):
        self.status_code, self.text = status, text


def case_marker_tag_or_class_names_the_word():
    for marker in ('<span class="m-restricted">{}</span>', "<mark>{}</mark>", '<b class="x">{}</b>'):
        assert lw.refusal_words(_hl(marker), SENT) == ["geheimnis"], marker


def case_chatters_own_formatting_is_not_a_marker():
    sent = '<p>Komm, <strong>Baby</strong>, ich zeige dir mein Geheimnis</p>'
    hl = '<p>Komm, <strong>Baby</strong>, ich zeige dir mein <mark>Geheimnis</mark></p>'
    assert lw.refusal_words(hl, sent) == ["geheimnis"]
    assert lw.refusal_words(sent, sent) == [], "same markup as sent: nothing marked"


def case_unsafe_parses_learn_nothing():
    assert lw.refusal_words(_hl().replace("Komm", "Geh"), SENT) == [], "text differs from what we sent"
    assert lw.refusal_words(SENT.replace("mein", "<i>ab</i>"), SENT.replace("mein", "ab")) == [], "<3 letters"
    two = SENT.replace("Komm", "<mark>Komm</mark>").replace("mein", '<span class="z">mein</span>')
    assert lw.refusal_words(two, SENT) == [], "two different markers: ambiguous"
    many = "<p>" + " ".join(f"<mark>wort{c}</mark>" for c in "abcd") + "</p>"
    assert lw.refusal_words(many, "<p>worta wortb wortc wortd</p>") == [], "more than 3 words: misparse"
    assert lw.refusal_words("", SENT) == []


def case_only_the_restricted_words_400_of_a_message_counts():
    _clear()
    hl = _body(_hl())
    assert lw.note_refusal(AID, CHAT, {"text": SENT}, 400, hl) == ["geheimnis"]
    assert lw.note_refusal(AID, "/api2/v2/messages/queue", {"text": SENT}, 400, hl) == ["geheimnis"]
    assert lw.note_refusal(AID, "/api2/v2/users/me", {"text": SENT}, 400, hl) is None, "not a message path"
    assert lw.note_refusal(AID, CHAT, {"text": SENT}, 403, hl) is None
    assert lw.note_refusal(AID, CHAT, {"price": 5}, 400, hl) is None
    assert lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body(_hl(), "Cannot send message to this user")) is None
    assert lw.note_refusal(AID, CHAT, {"text": SENT}, 400, "not json") is None
    assert lw.snapshot() == {"geheimnis"}


def case_no_marker_logs_the_full_highlight_once():
    _clear()
    seen: list[str] = []
    handler = logging.Handler()
    handler.emit = lambda r: seen.append(r.getMessage())
    lw.log.addHandler(handler)
    try:
        for _ in range(2):
            assert lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body(SENT)) == []
        assert lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body()) == []
    finally:
        lw.log.removeHandler(handler)
    unparsed = [m for m in seen if m.startswith("of_restricted_unparsed")]
    assert len(unparsed) == 2 and SENT in unparsed[0] and AID in unparsed[0], seen
    assert lw.snapshot() == frozenset()


def case_learned_word_is_rewritten_like_the_static_list():
    _clear()
    assert og.apply_word_restriction("Ich zeige dir mein Geheimnis") == "Ich zeige dir mein Geheimnis"
    lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body(_hl()))
    assert og.apply_word_restriction("Ich zeige dir mein Geheimnis") == "Ich zeige dir mein Geeheimnis"
    assert og.apply_word_restriction("let's meet, Geheimnis!") == "let's meeet, Geeheimnis!"
    assert og.apply_word_restriction("mein Geheimnis", restrict=False) == "mein Geheimnis", "non-OF untouched"
    assert _language.apply_word_restriction("mi Geheimnis", "es") == "mi Geeheimnis"
    assert og.apply_word_restriction("Geheimnisse") == "Geheimnisse", "whole word only"


def case_a_learned_sharp_s_keeps_its_spelling():
    _clear()
    sent = "<p>Meine Straße</p>"
    hl = _body("<p>Meine <mark>Straße</mark></p>")
    assert lw.note_refusal(AID, CHAT, {"text": sent}, 400, hl) == ["straße"]
    assert og.apply_word_restriction("Meine Straße") == "Meine Straaße"


def case_agency_block_precedes_learned_and_static_rewrites():
    _clear()
    lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body(_hl()))
    ctx = _reply_shape.ShapeCtx(
        seed_id=1, max_bubbles=3, max_chars=500, lang="en", restrict_lang="en",
        echo_of=None, style_on=False, recent_out=(), allow_empty=False,
        banned_words=["geheimnis", "meet"], banned_mode="block", nonnative_on=False,
        spacing_on=False, name_protect=(), every_clause=False,
    )
    for word in ctx.banned_words:
        shaped = _reply_shape.shape_parts(f"About {word}", ctx)
        assert shaped.parts == [] and shaped.dropped_reason == "banned", shaped
        assert shaped.banned_hits == [word], shaped


def case_our_own_rewrite_is_never_learned():
    _clear()
    lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body(_hl()))
    sent = "<p>mein Geeheimnis und meeet y saangre</p>"
    for w in ("Geeheimnis", "meeet", "saangre"):
        hl = sent.replace(w, f"<mark>{w}</mark>")
        assert _learn_refusal(AID, CHAT, {"text": sent}, _Resp(_body(hl))) == [w.lower()]
    assert lw.snapshot() == {"geheimnis"}


def case_kill_switch_stops_learning_and_rewriting():
    _clear()
    lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body(_hl()))
    os.environ["OF_LEARNED_WORDS"] = "0"
    try:
        assert og.apply_word_restriction("mein Geheimnis") == "mein Geheimnis"
        assert lw.note_refusal(AID, CHAT, {"text": SENT}, 400, _body(_hl())) is None
    finally:
        del os.environ["OF_LEARNED_WORDS"]
    assert og.apply_word_restriction("mein Geheimnis") == "mein Geeheimnis"


async def case_learned_words_persist_and_reload():
    _clear()
    async with get_session() as s:
        await s.execute(delete(OFLearnedWord))
    await lw.load()
    await asyncio.to_thread(lw.note_refusal, AID, CHAT, {"text": SENT}, 400, _body(_hl()))
    for _ in range(50):
        async with get_session() as s:
            rows = (await s.execute(select(OFLearnedWord.word, OFLearnedWord.account_id))).all()
        if rows:
            break
        await asyncio.sleep(0.02)
    assert [tuple(r) for r in rows] == [("geheimnis", AID)], rows
    lw._replace(())
    await lw.load()
    assert lw.snapshot() == {"geheimnis"}
    async with get_session() as s:
        await s.execute(delete(OFLearnedWord))
    await lw.load()
    assert lw.snapshot() == frozenset(), "a deleted row is unlearned on the next reload"


def _proxy(call):
    req = types.SimpleNamespace(method="POST", headers={"x-account-id": AID}, query_params={})
    token = server._request_ctx.set(req)
    try:
        return server._proxy(call)
    except HTTPException as e:
        return e
    finally:
        server._request_ctx.reset(token)


def case_relay_answers_422_naming_the_word():
    account_registry.get_account = lambda aid: {"id": aid, "nickname": aid}
    account_registry.get_platform = lambda aid: "onlyfans"

    def refused(words):
        def call():
            e = OFAPIError("400", response=_Resp(_body(_hl())))
            e.blocked_words = words
            raise e
        return call

    e = _proxy(refused(["geheimnis"]))
    assert e.status_code == 422 and e.detail["message"] == "OF blocked a word: geheimnis", e.detail
    assert e.detail["of_blocked_words"] == ["geheimnis"] and e.detail["upstream_status"] == 400
    e = _proxy(refused([]))
    assert e.status_code == 422 and e.detail["message"] == "OF blocked a word in this message"
    e = _proxy(refused(None))
    assert e.status_code == 502 and "message" not in e.detail, "any other OF 400 stays as before"


if __name__ == "__main__":
    _harness.run()
