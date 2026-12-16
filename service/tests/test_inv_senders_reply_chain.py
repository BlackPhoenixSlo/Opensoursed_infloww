import _harness

_harness.bootstrap()

from datetime import datetime, timedelta
from types import SimpleNamespace

import automation_executor as ax
import llm_client
from automations import reply_mass_funnel as rmf
from automations import send_followup as sf
from db.engine import get_session
from automations._wordfilter import load_banned_words
from db.models import Account, AccountAiConfig, Fan, Message, SensitiveWord, User, UserAccount


class _FakeClient:
    def __init__(self):
        self.sent: list[dict] = []

    def send_message(self, fan_id: int, text: str, **kwargs):
        self.sent.append({"fan_id": fan_id, "text": text, **kwargs})
        return {"id": 99000 + len(self.sent)}


async def _seed_followup_fan(aid: str, fid: int, *, strip_emojis: bool = False):
    now = datetime.utcnow()
    async with get_session() as s:
        s.add(Account(id=aid))
        s.add(AccountAiConfig(
            account_id=aid,
            webhook_config_json='{"strip_emojis": false, "humanize_typos": false}' if not strip_emojis else '{"strip_emojis": true}',
        ))
        s.add(Fan(account_id=aid, fan_id=fid, of_display_name="Alex", lifetime_spend_cents=5000))
        s.add(Message(
            account_id=aid,
            fan_id=fid,
            message_id=1001,
            direction="out",
            body="hey",
            created_at=now - timedelta(hours=48),
        ))


async def case_followup_two_line_with_trailing_emoji_sent_whole():
    aid, fid = "acc_fu_2line", 7701
    await _seed_followup_fan(aid, fid, strip_emojis=False)
    fake = _FakeClient()
    orig_client = ax._make_client
    orig_chat = llm_client.chat
    orig_key = llm_client.llm_key_available
    try:
        ax._make_client = lambda _aid: fake
        async def _fake_key(*_a, **_kw):
            return True
        async def _fake_chat(*_a, **_kw):
            return SimpleNamespace(content="hey babe missed you\nhow was your week 😏")
        llm_client.llm_key_available = _fake_key
        llm_client.chat = _fake_chat
        res = await sf.run(aid, {"with_image": False}, run_id=1)
        assert res["followups_sent"] == 1, res
        assert len(fake.sent) == 1, fake.sent
        sent_text = fake.sent[0]["text"]
        assert "missed you" in sent_text and "how was your week" in sent_text and "😏" in sent_text, sent_text
    finally:
        ax._make_client = orig_client
        llm_client.chat = orig_chat
        llm_client.llm_key_available = orig_key


async def case_followup_and_funnel_guard_offplatform_draft():
    aid, fid = "acc_fu_guard", 7702
    await _seed_followup_fan(aid, fid, strip_emojis=False)
    fake = _FakeClient()
    orig_client = ax._make_client
    orig_chat = llm_client.chat
    orig_key = llm_client.llm_key_available
    try:
        ax._make_client = lambda _aid: fake
        async def _fake_key(*_a, **_kw):
            return True
        async def _fake_chat(*_a, **_kw):
            return SimpleNamespace(content="text me on whatsapp +1 555 123 4567")
        llm_client.llm_key_available = _fake_key
        llm_client.chat = _fake_chat

        res = await sf.run(aid, {"with_image": False}, run_id=2)
        assert res["followups_sent"] == 0 and fake.sent == [], (res, fake.sent)

        texts = await rmf._step_texts(aid, fid, {"step": 1, "prompt": "reply"}, "creator", "deepseek-v4-flash",
                                      strip_emoji_on=False)
        assert texts == [], texts
    finally:
        ax._make_client = orig_client
        llm_client.chat = orig_chat
        llm_client.llm_key_available = orig_key


async def case_funnel_banned_word_in_llm_step_reaches_screen_block():
    for n, word in enumerate(("spicy", "blood")):
        aid, fid = f"acc_fu_banned_{n}", 7703 + n
        await _seed_followup_fan(aid, fid, strip_emojis=False)
        owner = f"u_{aid}"
        async with get_session() as s:
            s.add(User(id=owner, username=owner, password="pw"))
        async with get_session() as s:
            s.add(UserAccount(user_id=owner, account_id=aid))
            s.add(SensitiveWord(agency_user_id=owner, word=word, word_key=word))
        orig_chat = llm_client.chat
        try:
            async def _fake_chat(*_a, _w=word, **_kw):
                return SimpleNamespace(content=f"got something {_w} for you")
            llm_client.chat = _fake_chat
            texts = await rmf._step_texts(aid, fid, {"step": 1, "prompt": "reply"}, "creator", "deepseek-v4-flash",
                                          strip_emoji_on=False)
            assert texts and word in texts[0], texts
            words, mode = await load_banned_words(aid)
            t = SimpleNamespace(account_id=aid, banned_words=words, banned_mode=mode)
            out, problems = rmf._screen(t, texts, False, [], fid, 1)
            assert out is None and problems == ["banned_words"], (word, out, problems)
        finally:
            llm_client.chat = orig_chat


_harness.run()
