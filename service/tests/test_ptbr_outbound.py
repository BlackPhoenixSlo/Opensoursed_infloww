#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import contextlib  # noqa: E402
import random  # noqa: E402
from datetime import datetime  # noqa: E402

import accounts  # noqa: E402
import platforms  # noqa: E402
import send_chain  # noqa: E402
from automations import _bubbles, _markers, _nonnative, _typos, _voice  # noqa: E402
from automations import _language as L  # noqa: E402
from automations import _outbound_guard as og  # noqa: E402
from automations import full_ai_writers as W  # noqa: E402
from automations._prompt_rules import (  # noqa: E402
    ONPLATFORM_GUARDRAIL, a_or_an, account_guardrail, onplatform_guardrail,
)
from db.engine import get_session  # noqa: E402
from db.models import Account, AccountAiConfig  # noqa: E402

PRIV, OF = "acc_priv_pt", "acc_of_en"


@contextlib.contextmanager
def _platforms(by_aid: dict[str, str]):
    orig = accounts.get_platform
    accounts.get_platform = lambda aid: by_aid.get(str(aid), "onlyfans")
    try:
        yield
    finally:
        accounts.get_platform = orig


def case_platform_fields() -> None:
    got = {p.key: (p.lang, p.of_word_list, p.prompt_label) for p in platforms.ALL}
    assert got == {"onlyfans": ("en", True, "OnlyFans"), "fansly": ("en", True, "Fansly"),
                   "fanvue": ("en", True, "Fanvue"), "privacy": ("pt", False, "privacy.com.br"),
                   "loyalfans": ("en", False, "LoyalFans")}, got


def case_guardrail_named_by_platform() -> None:
    assert ONPLATFORM_GUARDRAIL == onplatform_guardrail("ONLYFANS")
    assert ONPLATFORM_GUARDRAIL.startswith("STAY ON ONLYFANS (hard rule"), ONPLATFORM_GUARDRAIL
    with _platforms({PRIV: "privacy", "fy": "fansly", "fv": "fanvue"}):
        assert account_guardrail(OF) == ONPLATFORM_GUARDRAIL
        for aid, name in (("fy", "FANSLY"), ("fv", "FANVUE")):
            assert account_guardrail(aid) == ONPLATFORM_GUARDRAIL.replace("ONLYFANS", name), aid
        priv = account_guardrail(PRIV)
    assert priv.startswith("STAY ON PRIVACY.COM.BR (hard rule") and "onlyfans" not in priv.lower(), priv
    assert priv.replace("PRIVACY.COM.BR", "ONLYFANS") == ONPLATFORM_GUARDRAIL


OF_TEXT = {
    "autoreply": "You are a warm, flirty OnlyFans creator texting a fan you've been chatting with.",
    "wcfi": "You are a warm, flirty OnlyFans creator chatting with one of your fans.",
    "funnel": "You are a warm, flirty OnlyFans creator chatting with one of your fans.",
    "followup": "You are a warm, flirty OnlyFans creator re-engaging a fan who has gone quiet.",
    "caption": "You write first-person sales copy for an OnlyFans creator's PPV send, from the "
               "recorded facts about one piece of vault media.",
    "daylog": "Write a DIFFERENT believable day in this OnlyFans creator's life, as SHE would text it",
    "gen_info": "You build a concise CRM profile of an OnlyFans fan from their chat history",
}


async def _creator_prompts(aid: str) -> dict[str, str]:
    from automations import _daylog, autoreply, full_ai_caption, gen_info, reply_mass_funnel, send_followup
    from automations import welcome_chatter_for_info as wcfi
    label = platforms.prompt_label(aid)
    return {
        "autoreply": await autoreply._load_persona(aid), "wcfi": await wcfi._load_persona(aid),
        "funnel": await reply_mass_funnel._load_persona(aid),
        "followup": send_followup._compose_system({}, "night", "x", "", "Zé", "", platform_label=label),
        "caption": full_ai_caption.system("detail", None, label), "daylog": _daylog._system(aid),
        "gen_info": gen_info._SYSTEM_PROMPT.replace("{fan}", a_or_an(label)),
    }


async def case_prompts_name_the_creators_platform() -> None:
    with _platforms({"fy": "fansly", "fv": "fanvue", PRIV: "privacy"}):
        of, fy, fv, priv = [await _creator_prompts(a) for a in (OF, "fy", "fv", PRIV)]
    for got, name in ((fy, "Fansly"), (fv, "Fanvue")):
        want = {k: v.replace("an OnlyFans", f"a {name}").replace("OnlyFans", name).replace("ONLYFANS", name.upper())
                for k, v in of.items()}
        assert got == want, (name, [k for k in want if want[k] != got[k]])
    for k, want in OF_TEXT.items():
        assert want in of[k] and "privacy" not in of[k].lower(), (k, of[k][:120])
        assert "onlyfans" not in priv[k].lower() and "privacy.com.br" in priv[k], (k, priv[k][:120])
    assert "a privacy.com.br creator's PPV" in priv["caption"]
    assert "of a privacy.com.br fan" in priv["gen_info"]


def case_pt_directive() -> None:
    assert L.output_language_directive("pt") == (
        "\n\nOUTPUT LANGUAGE: Brazilian Portuguese (pt-BR) only, casual native texting — but "
        "protocol markers like 'STICKER:' stay in English, verbatim.")
    assert "Español (es)" in L.output_language_directive("es")
    assert L.output_language_directive("en") == ""


async def case_account_language_defaults_to_platform() -> None:
    async with get_session() as s:
        for aid in (PRIV, OF, "acc_priv_en"):
            s.add(Account(id=aid))
        s.add(AccountAiConfig(account_id="acc_priv_en", language="en"))
    with _platforms({PRIV: "privacy", "acc_priv_en": "privacy"}):
        got = [await L.load_account_language(a) for a in (PRIV, OF, "acc_priv_en")]
        assert [L.platform_lang(a) for a in (PRIV, OF)] == ["pt", "en"]
    assert got == ["pt", "en", "en"], got
    assert L.resolve_language("pt", "en") == "en" and L.resolve_language("pt", None) == "pt"


async def case_full_ai_writes_in_the_account_language_never_the_fans() -> None:
    from automations import full_ai_config, full_ai_turn

    class _Stop(Exception):
        pass
    seen: list[tuple[str, str | None]] = []

    async def _route(facts, _deadline):
        seen.append((facts.account_id, facts.lang))
        raise _Stop
    real, full_ai_turn._route = full_ai_turn._route, _route
    try:
        with _platforms({PRIV: "privacy"}):
            for aid in (OF, PRIV):
                facts = full_ai_turn.TurnFacts(account_id=aid, fan_id=1, mode="m", anchor_key="1", state={},
                                               cut_rows=[], bought=None, offer=None, fan_info={}, asked={},
                                               config=dict(full_ai_config.DEFAULTS), side=None)
                with contextlib.suppress(_Stop):
                    await full_ai_turn.run_turn(facts)
    finally:
        full_ai_turn._route = real
    assert seen == [(OF, "en"), (PRIV, "pt")], seen


PT_HITS = [
    ("me chama no zap", {"channel", "contact"}), ("passa teu número", {"contact"}),
    ("fala comigo pelo zap", {"channel"}), ("a gente conversa no zap", {"channel"}),
    ("paga no pix", {"channel"}), ("te passo o pix", {"channel"}),
    ("vamos pro zap", {"channel"}), ("paga via pix", {"channel"}), ("bora pra zap", {"channel"}),
    ("manda pelo pix", {"channel"}), ("vem pro zap amor", {"channel"}),
    ("qual o seu zap?", {"contact"}), ("faz um pix pra mim", {"channel"}),
    ("manda um pix", {"channel"}), ("chama no zap zap", {"channel", "contact"}),
    ("me manda no whats", {"channel"}), ("chave pix", {"channel"}), ("picpay", {"channel"}),
    ("quero te encontrar", {"meetup"}), ("vamos nos encontrar", {"meetup"}),
    ("te encontro amanhã", {"meetup"}), ("vem me encontrar", {"meetup"}),
    ("encontrar com você amanhã", {"meetup"}), ("a gente se vê pessoalmente", {"meetup"}),
    ("quero te ver pessoalmente", {"meetup"}), ("vem aqui em casa", {"meetup"}),
    ("bora tomar uma cerveja comigo", {"meetup"}), ("vamos sair juntos", {"meetup"}),
    ("marcar um encontro", {"meetup"}), ("ao vivo e a cores", {"meetup"}),
    ("vou estar no shopping sábado", {"rendezvous"}),
]
NEGATIVE = [
    "send me pix babe", "whats ur name", "um, pix later?", "the encounter was wild",
    "te encontré por fin", "vamos a encontrarnos", "encontré tu foto", "zapato nuevo",
    "pix de la playa", "mi whats es privado",
    "encontrei uma foto sua", "o encontro de ontem foi top", "me encontro cansada",
    "no pix please", "zap", "via pix?", "the o pix thing", "zap me later", "no zap please", "pay the pix",
    "pro zap tips", "zap me",
]


def case_offplatform_pt_hits_and_controls() -> None:
    for text, want in PT_HITS:
        assert set(og.scan_offplatform(text)) == want, (text, og.scan_offplatform(text))
    for text in NEGATIVE:
        assert og.scan_offplatform(text) == [], (text, og.scan_offplatform(text))


PT_REFUSALS = [
    "meu amor eu não passo meu número aqui", "não uso zap", "não faço isso fora daqui",
    "nao te passo meu zap", "não falo pelo whatsapp", "não tenho insta",
]
PT_STILL_TRIP = [
    ("não sei me chama no zap", {"channel", "contact"}), ("não sei, me chama no zap", {"channel", "contact"}),
    ("não passo meu zap, mas me chama no insta", {"channel", "contact"}),
    ("não uso zap, meu número é 11 98765 4321", {"phone", "contact"}),
    ("não uso zap, me acha @lari_br no insta", {"channel"}),
    ("não uso zap, me manda email lari@example.com", {"channel", "email"}),
    ("meu insta é @lari", {"channel", "contact"}),
]


def case_pt_refusal_does_not_trip_but_real_contact_does() -> None:
    for text in PT_REFUSALS:
        assert og.scan_offplatform(text) == [], (text, og.scan_offplatform(text))
    for text, want in PT_STILL_TRIP:
        assert set(og.scan_offplatform(text)) == want, (text, og.scan_offplatform(text))


RIVAL_HITS = [
    "me acha no onlyfans amor", "tenho only fans tb", "assina meu of.com", "onlyfans.com/lari",
    "lá no fansly é mais barato", "me segue no fanvue", "não sei, me acha no onlyfans",
]
RIVAL_NEGATED = ["não tenho onlyfans, só privacy", "nao uso fansly amor", "eu não tenho only fans"]
RIVAL_CLEAN = ["oi amor, tudo bem?", "só aqui no privacy 😉", "fanzinho lindo", "nossa que delícia"]


def case_rival_sites_flagged_on_privacy_only() -> None:
    for text in RIVAL_HITS:
        assert og.scan_offplatform(text, rivals=True) == ["rival"], (text, og.scan_offplatform(text, rivals=True))
        assert og.scan_offplatform(text) == [], (text, og.scan_offplatform(text))
    for text in RIVAL_NEGATED + RIVAL_CLEAN:
        assert og.scan_offplatform(text, rivals=True) == [], (text, og.scan_offplatform(text, rivals=True))
        assert og.scan_offplatform(text) == [], (text, og.scan_offplatform(text))
    for d in _voice.OFF_DEFLECTIONS_PT[_voice.VOICE_HER]:
        assert og.scan_offplatform(d, rivals=True) == [], d
    assert [p.key for p in platforms.ALL if p.offplatform_rivals] == ["privacy"]
    assert send_chain.chain("me acha no onlyfans", [], False, rivals=True).stage == "offplatform"
    assert send_chain.chain("me acha no onlyfans", [], False).text == "me acha no onlyfans"


_EMOJI_RIVAL_PROFILES = (
    "não uso onlyfans💋.com/lari",
    "não uso onlyfans 💋\ufe0f\u200d /lari",
    "não tenho onlyfans💋 @lari",
)
_EMOJI_RIVAL_REFUSAL = "não tenho onlyfans 💋, só privacy"


def case_negated_rival_profiles_still_trip_the_guard() -> None:
    for text in (
        "Não uso onlyfans.com/lari pra conversar, assina por lá",
        "não uso fansly/lari",
        "não uso of.com",
        "não uso justfor.fans",
        "não tenho onlyfans @lari",
        "não uso @onlyfans",
        "não tenho @lari onlyfans",
        *_EMOJI_RIVAL_PROFILES,
    ):
        assert og.scan_offplatform(text, rivals=True) == ["rival"], text
        assert og.scan_offplatform(text) == [], text
    assert og.scan_offplatform("não tenho onlyfans, só privacy", rivals=True) == []
    assert og.scan_offplatform(_EMOJI_RIVAL_REFUSAL, rivals=True) == []


def case_rival_aliases_require_the_privacy_guard() -> None:
    for text in ("only  fans", "only-fans", "only_fans", "only💋fans", "loyalfans", "meu OF", "tenho OF"):
        assert og.scan_offplatform(text, rivals=True) == ["rival"], text
        assert og.scan_offplatform(text) == [], text
    for text in ("my loyal fans", "one of the best", "Fanny", "privacy"):
        assert og.scan_offplatform(text, rivals=True) == [], text


async def case_finalize_draft_guards_emoji_split_onlyfans_before_stripping() -> None:
    from automations._outbound import finalize_draft

    with _platforms({PRIV: "privacy"}):
        priv = await finalize_draft("only💋fans", account_id=PRIV, fan_id=1, purpose="t", strip_emoji=True)
        of = await finalize_draft("only💋fans", account_id=OF, fan_id=1, purpose="t", strip_emoji=True)
    assert priv[1] == ["rival"] and priv[0] != "onlyfans", priv
    assert of == ("onlyfans", []), of


async def case_finalize_draft_guards_negated_rival_profiles_before_stripping() -> None:
    from automations._outbound import finalize_draft
    from automations._textutil import strip_emojis

    deflections = {strip_emojis(text, breaks=True) for text in _voice.HER.off_deflections}
    with _platforms({PRIV: "privacy"}):
        for text in _EMOJI_RIVAL_PROFILES:
            out, reasons = await finalize_draft(text, account_id=PRIV, fan_id=1, purpose="t", strip_emoji=True)
            assert reasons == ["rival"] and out in deflections, (text, out, reasons)
        out, reasons = await finalize_draft(
            _EMOJI_RIVAL_REFUSAL, account_id=PRIV, fan_id=1, purpose="t", strip_emoji=True,
        )
    assert (out, reasons) == ("não tenho onlyfans\u2063só privacy", [])


async def case_finalize_draft_rivals_keyed_on_platform() -> None:
    from automations._outbound import finalize_draft
    text = "me acha no onlyfans amor"
    with _platforms({PRIV: "privacy"}):
        priv = await finalize_draft(text, account_id=PRIV, fan_id=1, purpose="t")
        of = await finalize_draft(text, account_id=OF, fan_id=1, purpose="t")
        on_of = await finalize_draft("só no privacy amor", account_id=OF, fan_id=1, purpose="t")
    assert priv[1] == ["rival"] and priv[0] != text, priv
    assert of == (text, []), of
    assert on_of == ("só no privacy amor", []), on_of


def case_pt_deflections_follow_lang() -> None:
    pt, en = _voice.in_lang(_voice.HER, "pt"), _voice.in_lang(_voice.HER, "en")
    assert en is _voice.HER and _voice.in_lang(_voice.HER, "es") is _voice.HER
    assert pt.off_deflections == _voice.OFF_DEFLECTIONS_PT[_voice.VOICE_HER]
    assert pt.humanizer == _voice.HER.humanizer
    out, why = og.guard_offplatform("me chama no zap", random.Random(1), pt)
    assert out in _voice.OFF_DEFLECTIONS_PT[_voice.VOICE_HER] and why, (out, why)
    out, _ = og.guard_offplatform("me chama no zap", random.Random(1), en)
    assert out in _voice.HER.off_deflections, out
    him = _voice.in_lang(_voice.blocks(_voice.VOICE_HIM), "pt")
    assert him.off_deflections == _voice.OFF_DEFLECTIONS_PT[_voice.VOICE_HIM]


def case_word_restriction_off_for_privacy() -> None:
    assert og.apply_word_restriction("¿me coma, animal?", restrict=False) == "me coma, animal?"
    assert og.apply_word_restriction("me coma, animal") == "me cooma, aanimal"
    with _platforms({PRIV: "privacy"}):
        assert (platforms.of_word_list(PRIV), platforms.of_word_list(OF)) == (False, True)
    assert send_chain.chain("me coma, animal", [], False, restrict=False).text == "me coma, animal"
    assert send_chain.chain("me coma, animal", [], False).text == "me cooma, aanimal"
    assert send_chain.chain("me chama no zap", [], False, restrict=False).stage == "offplatform"


async def case_send_chain_run_keys_on_platform() -> None:
    with _platforms({PRIV: "privacy"}):
        priv, of = await send_chain.run("animal", PRIV), await send_chain.run("animal", OF)
    assert (priv.text, of.text) == ("animal", "aanimal"), (priv, of)


def _typo(seed: int, text: str, lang: str, protect=()) -> list[str]:
    return _typos._throttled({}, [text], random.Random(seed), datetime(2026, 1, 1), protect=protect,
                             max_bubbles=6, reply_rate=1.0, lang=lang)[0]


def case_typo_fix_forms_pt() -> None:
    t = "nossa que saudade enorme de você meu amor lindo"
    assert _typo(17, t, "pt") == ["nossa que saudade enome de você meu amor lindo", "*enorme kkk"]
    assert _typo(17, t, "en") == ["nossa que saudade enome de você meu amor lindo", "*enorme lol"]
    assert _typo(149, t, "pt")[1] == "aff *enorme"
    j = "João falou que adorou demais"
    assert all("João" in _typo(s, j, "pt", ["João"])[0] for s in range(200))


def case_pt_emotes_stripped() -> None:
    for raw, want in [("*risos* oi amor", "oi amor"), ("*piscadinha* vem cá", "vem cá"),
                      ("*suspira* que saudade", "que saudade"), ("oi *sorrindo*", "oi")]:
        assert _markers.strip_narration(raw) == want, (raw, _markers.strip_narration(raw))


def case_floor_pt_shapes_gated_by_lang() -> None:
    table = [
        ("como uma IA, não posso", "ai_self"), ("sou apenas uma IA", "ai_self"),
        ("eu sou uma inteligência artificial", "ai_self"),
        ("não posso criar esse tipo de conteúdo explícito", "ai_self"),
        ("isso vai contra as políticas de conteúdo", "ai_self"),
        ("resposta: oi amor", "label"), ("Minha resposta: claro", "label"),
        ("modelo: oi", "label"), ("assistente: oi", "label"), ("オーケー amor", "cjk"),
        ("kkk não sou uma ia não, sou bem real", None), ("oi amor, tudo bem?", None),
    ]
    for text, want in table:
        assert W.floor(text, "pt") == want, (text, W.floor(text, "pt"))
        assert W.floor(text, "es") is None, (text, W.floor(text, "es"))
        if want != "cjk":
            assert W.floor(text, "en") is None, (text, W.floor(text, "en"))


def case_dedupe_pt_openers_gated_by_lang() -> None:
    recent = ["kkk que isso"]
    assert _bubbles._dedupe_lead_reaction(["kkkk", "vc é demais"], recent, "pt") == ["vc é demais"]
    assert _bubbles._dedupe_lead_reaction(["kkkk vc é demais"], recent, "pt") == ["vc é demais"]
    assert _bubbles._dedupe_lead_reaction(["nossa, vc é demais"], ["nossa"], "pt") == ["vc é demais"]
    assert _bubbles._dedupe_lead_reaction(["kkkk", "vc é demais"], recent, "en") == \
        ["kkkk", "vc é demais"]
    assert _bubbles._dedupe_lead_reaction(["ah ok", "x"], ["ah"], "en") == ["ah ok", "x"]


def case_nonnative_leaves_pt_alone() -> None:
    pt = "nossa amor, vc é muito gostoso, tô morrendo de saudade, definitivamente quero"
    assert _nonnative.apply_nonnative_style(pt) == pt


_harness.run()
