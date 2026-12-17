"""automations/full_ai_writers.py — Full AI Chat's Writers: per-Route prompt assembly and the Writer call.

  messages_for(route, row, heat, facts, pick, *, persona, hot, plain, scene, gif_ok, broke)  pure: the Route's chat messages
  prompt(...same) -> Prompt                                 pure: those + the ask's [id]s (NEW-168)
  scene_flag / is_hot / scene_turn / scene_of / gif_offered   pure: the sext scene's switches (`sext_scene`)
  gif_rolled                                                pure: the per-Turn `gif_pct` roll (seeded)
  spacing_flag                                              pure: Spacing's switch (`sell_spacing`, test Mode)
  likes_flag                                                pure: He likes' switch (`he_likes`, test Mode)
  tease_flag / tease_turn / is_ride                         pure: Chat tease's switch (`chat_tease`, test Mode)
  implied_flag / wide_flag                                  pure: `ask_implied` / `info_wide` (test Mode)
  bundle_of / count_flag                                    pure: `sell_bundle` / `sell_count` (test Mode)
  lead_flag / lead_line / lead_examples                     pure: lead-in asks (`lead_in`, test Mode)
  write(decision, facts, *, deadline) -> WriteResult       the Writer chain through llm_client.chat
  floor(text, lang, offer_ref=None) -> str | None          pure: the code floor's reject reason
  strip_offer(text) -> str                                 pure: every whole `>>OFFER <ref>` line out
  strip_labels(text) -> str                                pure: the thread's `YOU:` / `FAN:` labels out
  strip_quotes(text) -> str                                pure: one pair of quotes wrapping the reply out
  copied(text, prompt, own) -> str | None                  pure: `echo` / `repeat` (copied runs of words)
  spend_line(spent, tips=(), currency) -> str | None      pure: OLD-AIC-22, his purchases + tips as a fact (03b, 05)

The chat Route is the old ai_chatter reply prompt, verbatim (docs/prompts/README.md, "full_ai_writers
chat assembly"): the OLD-AIC-18 system skeleton (ai_chatter.py:6546-6633) with the OLD-AIC-10 goal
tiers (:6440-6459) and the OLD-CORE-03 guardrail, and the OLD-AIC-21 user message (:6635-6645). Its
style and goal pools and few-shot line are wcfi's, imported as ai_chatter imported them
(ai_chatter.py:172-180, "deliberate sibling reuse"); the strings the old engine wrote inline are
copied below, each with its catalog id.

Per Route (ticket 34) the Route's beat takes the OLD-AIC-18 goal slot (`{need_block}`), as the old
engine's beats did: chat its OLD-AIC-10 tier; sext OLD-AIC-08 (no sell step) and a NEW Heat line;
ai_dare OLD-AIC-01 then OLD-AIC-07 joined by NEW glue into one reply; make_right NEW glue over the old
`_APOLOGY_FRAMES` with no free item. Rows `sell_off` / `tease_off` carry the NEW sell-off line in
OLD-AIC-17's place. sell_now with a Pick (03b, NEW-116) is the old content-ask reply: OLD-AIC-11's
intro in the offers slot, OLD-AIC-04 with `_CLOSE_BY_ID` as the beat, the OLD-AIC-12 block (one item
line + SELLING RULES) and OLD-CORE-33's plain price block in OLD-AIC-18's `{sell_section}`, and the
contract with its `>>OFFER` exception (ticket 47: row offer_moment's beat is OLD-AIC-05, a sell
while `sexual_now` fired gets OLD-AIC-08 with its step 4, and a haggle row's price block is
OLD-CORE-33's `was_cents` form); with a Refusal it is chat plus the need-line in that slot
(OLD-AIC-12's "filming more soon" sentence; none on inventory_unknown). A tease with a Pick (ticket 46) puts
OLD-CORE-24's goal head, the DRAFT tease goal line (NEW-123) and the item line without terms in the
goal slot; make_right with a Free item swaps the apology-only tail for the item line with OLD-AIC-12's
FREE terms. With `config.gifs` on, the cat-sticker block (NEW-32) and OLD-AIC-18's sticker
exception join the prompt. no_send builds no messages.
`write` walks the side's `config.writers` chain, each Writer once; `floor` is the code floor that
sends a broken reply to the next Writer.

Sends nothing: no direct import of an OF client, executor, lease, DM rate or OF write module (AST
scan + runtime send traps in test_full_ai_test_chat.py; shared helpers load them transitively).
"""
from __future__ import annotations

import asyncio
import random
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, NamedTuple

import llm_client
import tx_rollup
from automations import _language, _text_jev, _voice, cat_stickers, full_ai_config
from automations._info_jev import AskedMarker, askable as info_askable, asked_marker, question_key, question_line
from automations._nonnative import NONNATIVE_REGISTER
from automations._persona import persona_register_age
from automations._prompt_rules import (
    BIO_CONSISTENCY_GUARDRAIL, NO_NARRATION_RULE, STYLE_3LINE, STYLE_BRIEF,
    onplatform_guardrail,
)
from automations._router_jev import line_text
from automations._turn_thread import turn_thread
from automations.full_ai_config import style_layers
from automations.full_ai_mode import full
from automations.full_ai_offer_details import OfferFacts
from automations.full_ai_sell import Pick, Refusal, Teased, _buckets, _media_phrase, _money, kind_of
from automations.names import durable_fan_name, resolve_fan_name
from automations.welcome_chatter_for_info import (
    _ASK_PRIORITY, _BREATHER_VARIANTS, _HISTORY_TAIL, _REPLY_TEMPERATURE, _STYLE_VARIANTS,
    _good_examples, _load_persona, _questions_still_needed,
)

PURPOSE = "full_ai_writer"
PERSONA_FALLBACK = "You are a warm, flirty OnlyFans creator chatting with one of your fans."

KNOW_ENOUGH = "You know enough about him now — just chat and flirt naturally."
ASK_HEAD = ("YOUR GOAL THIS MESSAGE: find out ONE of these, whichever flows from "
            "what he just said, woven in naturally. If he dodged one, don't re-ask "
            "back-to-back:\n")
FAN_ASKED = ("He just asked you something — answer warmly and briefly, and DON'T "
             "ask back this time.")
# OLD-AIC-18 pieces, verbatim (ai_chatter.py:6518-6520 no-sell offers line, :6555-6557 role line,
# :6566-6567 the self-disclosure ban with no day log, :6569, :6577-6584, :6590-6593 contract).
NO_SELL_OFFERS = ("never name a price or pitch a piece yourself — if he asks to see "
                  "something, say yes warmly and let it arrive.")
ROLE = ("You're texting a fan — flirting, getting to know him, quietly making "
        "him feel like the only one. 100% human, never a bot or an assistant. ")
SELF_BAN = "Use only what you've learned about him; don't share your own info unless he asks; "
READ_ALL = "He may send several texts — read all, reply to the latest.\n\n"
HOW_YOU_TEXT = ("- Short and casual — lowercase, u/ur. React to what he said first.\n"
                "- VARY it — never reuse an opener, phrase, or emoji from this chat.\n"
                "- At most ONE question, never one he already answered. No paragraphs.\n")
EXPLICIT_EARLY = ("- If he gets explicit early: playfully tease and slow it down — warm, "
                  "never preachy.\n")
CONTRACT = "Your reply is ONLY the message text — no JSON, quotes, or metadata."
LEAD_HEAD = ("ONE THING YOU'D LIKE TO LEARN ABOUT HIM — without interviewing him. Don't ask it "
             "straight. Lead him there: say a little something of your own, or guess about him, "
             "and let him fill it in. Only if it flows from what he just said; if it doesn't, "
             "just chat and leave it for later:\n")
LEAD_LINES = {
    "name": "- His name. This one you can just ask, light: what should you call him.",
    "age": "- His age. Guess it playfully wrong, or tease that he sounds older or younger than "
           "he is, so he corrects you.",
    "location": "- Where he is. Say it's late or early for you, or that you wish he was closer, "
                "and wonder how far away he is.",
    "country_from_city": "- He mentioned {city}. Guess the country out loud so he confirms it.",
    "city": "- He's in {country}. Say you've always wanted to see it and wonder which part "
            "he's in.",
    "job": "- What he does for work. Tease him: is he texting you from work, or guess what he "
           "does from how he talks, so he tells you.",
    "hobbies": "- What he does for fun. Say what you'd rather be doing right now, or guess "
               "'bet ur the type who…', so he tells you his.",
}
# The leads in the "- GOOD:" few-shot for missing facts (name's is wcfi's, kept).
LEAD_EXAMPLES = {
    "name": '"haha thanks what should i call u?"',          # wcfi's, kept
    "age": '"u sound like trouble.. let me guess, 25?"',
    "job": '"shouldnt u be working rn or are u the boss"',
    "location": '"its so late here.. what time is it for u"',
}
SELF_GIVE = ("Use what you've learned about him, and give a little back: a small beat about "
             "your own moment (what you're doing, how you feel), half a sentence, never a "
             "paragraph, never a fact that clashes with your profile; ")
NEXT_QUESTION_STYLE = "dont gush over his answer — a 1-2 word ack, then straight to your next question."
assert NEXT_QUESTION_STYLE in _STYLE_VARIANTS
LEAD_STYLE_VARIANTS = tuple(v for v in _STYLE_VARIANTS if v != NEXT_QUESTION_STYLE)
_ALL_ASKED = frozenset(_ASK_PRIORITY) | {f"{k}:2" for k in _ASK_PRIORITY}
# OLD-AIC-18 sticky name (ai_chatter.py:6468-6470).
CALL_HIM = ("\n\nHIS NAME: call him {name} from here on — we already "
            "know it, so NEVER ask his name again; just use it naturally.")
# OLD-AIC-21 (ai_chatter.py:6118-6119 empty facts, :6156-6159 his kink line) and the quote tail
# `_quotes.REPLY_NOW` (old _quotes.py:47; not in this repo).
NOTHING_ON_FILE = "- (nothing on file yet)"
HIS_KINK = ("HE HAS ALREADY TOLD YOU WHAT HE'S INTO: {fetishes}. Talk INSIDE that, his words — NEVER "
            "re-ask what he's into or wants.")
REPLY_NOW = "Reply to his last message now, in the STYLE FOR THIS MESSAGE above."
STICKER_EXCEPTION = " A final STICKER: <tag> line is ALSO allowed (stripped — he only sees the gif)."
ASKED_EXCEPTION = (" End with one more line, ASKED: <id> — the [id] of the one fact above that "
                   "your message asks or leads him to — or ASKED: none if it doesn't (stripped — he "
                   "never sees it).")

SELL_OFF_LINE = ("you're not selling in chat right now — if he asks to see something, tell him "
                 "warmly it's on your page and in your mass messages.")
SELL_OFF_SCENE = ("you can't send pictures or videos in this chat right now — never say you're "
                  "sending one, that you took one, or that he'll see one. If he asks to see "
                  "you, tell him in one hot line that the real thing is on your page, then stay "
                  "in the scene with words.")
# NEW-161 (supersedes NEW-140; test / live Mode): after the item line of a Pick that is not what
# he asked for (`facts["asked"]`: the nearest piece, or another format than his ask). Owner-forwarded
# client rule 2026-11-16: "if we don't have it, still offer or send an alternative, but make sure
# he knows it's different" (replaces 2026-11-14's "she never says she lacks it"). {asked} and {got}
# never share a sentence: the honest line ("its 3 photos, not a feet video") must not echo the note.
NEAREST_NOTE = ("- He asked for {asked}, and that one isn't here to send. This piece is {got}. "
                "Tell him plainly, in your own words, that it isn't what he asked for and what it "
                "is instead. Say what it really shows, from its description. Never say or hint that "
                "it shows what he asked for, and never call it anything but {got}. Then make him "
                "want this one.")


def asked_words(asked: dict) -> str:
    """His ask in plain words for NEAREST_NOTE: "a blowjob photo"; subject anything -> "a photo";
    format any -> "a feet piece". Both open never reaches here (a relaxed Pick needs a miss)."""
    subject, fmt = asked.get("subject") or "anything", asked.get("format") or "any"
    if subject == "anything":
        return f"a {fmt}"
    return f"a {subject} piece" if fmt == "any" else f"a {subject} {fmt}"


def got_words(pick) -> str:
    """The piece's real kinds for NEAREST_NOTE, from its locked items (`facts["kinds"]`, moving kinds
    as video, audio as a voice note): "a photo", "3 photos", "2 photos and a video"."""
    kinds = (pick.facts or {}).get("kinds") or {pick.format: len(pick.media)}
    counts = zip(_buckets(kinds), ("photo", "video", "voice note"))
    return " and ".join(f"a {w}" if n == 1 else f"{n} {w}s" for n, w in counts if n)


def nearest_line(facts, pick) -> str | None:
    """NEAREST_NOTE for a Pick carrying `facts["asked"]` in test or live Mode, unless the side's
    `sell_nearest` is "plain" (an "off" side's format-tagged Pick, `full_ai_turn._told_format`, gets
    it too: client rule 2026-11-16); None otherwise ("plain", an exact match, Shadow)."""
    asked = (getattr(pick, "facts", None) or {}).get("asked")
    if not asked or not full(getattr(facts, "mode", None)) or facts.config.get("sell_nearest") == "plain":
        return None
    return NEAREST_NOTE.format(asked=asked_words(asked), got=got_words(pick))


# OLD-AIC-08 BASE, verbatim (ai_chatter.py:6416-6435); its sell step is SELL_STEP (ticket 47).
SEXT_HOT = ("THE THREAD IS HOT — a live sexual scene RIGHT NOW. The one way to throw it away is a "
            "get-to-know question (job, day, city, age) — never. Run the scene:\n"
            "1. STAY IN IT — present tense, first person, dirty, SHORT.\n"
            "2. MAKE HIM SAY WHAT HE WANTS ('what would you do to me if you were here right now?') "
            "— his answer is the whole game.\n"
            "3. MIRROR IT BACK, HOTTER — his words escalated, as if it's already happening.")
SEXT_HEAT = "HEAT {heat} of 4 — run it one step hotter than he is right now, never colder."
BRUSH_OFF = ("He thinks you might be a bot. Never defend yourself and never say you're real — that's "
             "what a bot does. Laugh it off with ONE playful joke instead, in your own words: play "
             "along as if you really were a robot, or tease him for asking. Warm, never annoyed or "
             "hurt. Then pick up something HE told you. No sell, no ask, and don't ask him for a "
             "picture.")
DARE = ("He questioned whether you're real last message and you laughed it off. Now DARE him: send a "
        "picture right now and you'll tell him exactly what you see — a bot couldn't. Promise a "
        "rating out of ten; filthy about what you want a picture OF if the thread's explicit, cheeky "
        "if tame. ONE short message. A dare, not a sale: no price, no offer, no questions.")
DARE_RATE = ("He doubts you're real and sent a picture to test you — the [he sent: …] note in the chat is "
             "what's in it. Prove you're looking at it: name one or two things you actually see in it, in "
             "your own voice, then give him his rating out of ten. Playful, never mean about his looks. "
             "ONE or two short messages. No price, no offer, no questions, and don't ask for another "
             "picture.")
DARE_BLIND = ("HE SENT A PHOTO you can't make out — [he sent a photo] in the chat. Never say "
              "or imply what's in it. If he wrote something, answer that. If it's just the "
              "photo, react warmly and naturally anyway: a playful guess said AS a guess, or a "
              "flirty question about it, is fine.")
GIF_NOW = "\n- THIS message: a sticker fits the moment. Attach one, after your text."
DARE_NEXT = ("He questioned whether you're real a moment ago and you laughed it off. This reply is the "
             "DARE: tell him to send a picture right now and you'll tell him exactly what you see — a bot "
             "couldn't. Promise a rating out of ten; filthy about what you want a picture OF if the "
             "thread's explicit, cheeky if tame. You may open with a few words answering what he just "
             "said, but the dare MUST be in this reply. A dare, not a sale: no price, no offer, no questions.")
DARE_JOIN = ("\n\nBOTH BEATS GO IN THIS ONE REPLY: the brush-off above first, then right after it "
             "the dare below (the \"last message\" it means is the brush-off you just wrote):\n")
APOLOGY_FRAMES = (
    "hey {name} 🙈 i think my messages got crossed and i sent you the same thing twice — that's "
    "totally on me, i'm so sorry",
    "omg {name} i just realised i doubled up on you by mistake 🥺 that was my fault, i feel awful",
    "hey {name} 🙈 i just saw you paid and i never sent you anything back — that's completely on "
    "me, i'm so sorry",
    "oh no {name} 🙈 if you'd already seen those then i've charged you for nothing and that's "
    "completely on me, i'm sorry",
    "aw {name} i'm sorry that one missed 🙈 that's on me for not reading you better — let me make "
    "it up to you",
)
GOAL_HEAD = "YOUR GOAL THIS MESSAGE:\n"
MAKE_RIGHT_HEAD = (GOAL_HEAD + "- START FROM THIS (rewrite it in your own voice, keep "
                   "the apology) — the one line below that fits what he is unhappy about:\n")
MAKE_RIGHT_TAIL = "- The apology only: no offer, no price and nothing free this time."

CONTENT_ASK = "HE IS ASKING FOR CONTENT RIGHT NOW — stay on it, answer the ask: {close}"
BROKE_JOKE = ("HE SAYS HE IS BROKE OR WON'T PAY — pay it no mind. Don't believe it, pity him, argue, "
              "or change what you were going to do or what anything costs because of it. "
              "At most one light, playful joke about it (like \"lol not too broke for me 😏\"), then "
              "carry on exactly as you would have.")
CLOSE_BY_ID = ("Pick the piece from CONTENT YOU CAN ACTUALLY SEND HIM that best fits, tease it from "
               "its description, give the terms, and end with the >>OFFER line.")
INTRO_BY_ID = ("you DO have real content you can send or sell when the moment is right — see CONTENT "
               "YOU CAN ACTUALLY SEND HIM below.")
ITEM_HEAD = "- [id {iid}] {kind}{dur} — {label}: {description}"
ITEM_LINE = ITEM_HEAD + " — {terms}"
TERMS = "${dollars} to unlock"
NO_CUSTOMS = "never customs, "
FILMING_MORE = "If he wants more, you're filming more soon — never promise specifics."
MANIFEST = ("CONTENT YOU CAN ACTUALLY SEND HIM (these are real, already filmed — NEVER invent or "
            "promise anything not on this list, {no_customs}and describe a piece using ONLY its "
            "description):\n{items}\n\n"
            "SELLING RULES:\n"
            "- Pitch ONLY when the vibe is warm or he's asking for content — at most ONE piece, woven "
            "in naturally (\"its $10 to unlock babe 😏\"), never pushy. When he asks or is turned on, "
            "dont stall or be coy: tease the best fit from its description and name the price NOW. A "
            "FREE piece is a spontaneous treat when he's sweet.\n"
            "- When (and ONLY when) you pitch/send a piece this message, end your reply with a final "
            "line that is exactly:\n>>OFFER <id>\n"
            "- No pitch → do NOT write >>OFFER, and never tease that you \"have something\" without "
            "actually pitching it.\n"
            "- The list above is COMPLETE and CURRENT: anything not on it is gone — never re-offer, "
            "re-price, or invent sets, lengths, counts, or prices. " + FILMING_MORE)
MANIFEST_TEST = MANIFEST.replace("these are real, already filmed", "these are real, already made")
# OLD-CORE-33 plain form (_ppv_caption.py:253-254), `px` as `_money` renders it.
PRICE_BLOCK = ("THE PRICE\nIt unlocks at {px}. You may name it or not, but if you name a price it "
               "must be exactly {px}.")
# OLD-CORE-33 `was_cents` form (_ppv_caption.py:247-251), the old discount resend: a haggle row's
# block when the quote is under the list (ticket 47). `was` = the list, `px` = the quote.
WAS_PRICE_BLOCK = ("THE PRICE\nHe already saw this piece at {was} and did not buy. It is {px} now "
                   "because you cut it for him. You may name {px}; if you name a price it must be "
                   "exactly {px}. Never beg and never apologise for the first price.")
ESCALATION = ("HE'S CLEARLY INTO IT RIGHT NOW — the moment to SELL, not tease. Match his heat in one "
              "short line, then close it: {close}")
SELL_STEP = ("\n4. THEN SELL HIM WHAT HE JUST DESCRIBED. {close} Write it matched to HIS OWN WORDS, as "
             "the NEXT LINE OF THIS SCENE — never as a product. {example} — not 'check out my new "
             "video'.")
SEXT_HOT_TEST = ("THE THREAD IS HOT — a live sexual scene RIGHT NOW. The one way to throw it away is a "
                 "get-to-know question (job, day, city, age) or a change of subject — never. Run the scene:\n"
                 "1. STAY IN IT — present tense, first person, dirty, SHORT.\n"
                 "2. GIVE HIM SOMETHING FIRST — one thing you are doing or want right now, in plain "
                 "dirty words. If he has not said what he wants yet, then ask him once what he would do "
                 "to you; once he has said it, never ask again.\n"
                 "3. MIRROR IT BACK, HOTTER — his words escalated, as if it's already happening. Each "
                 "message goes one step further than your last one, never cooler.")
# No `{example}` (owner 2026-11-14 "Yes, drop the example line": the Writer copied the example caption
# word for word); `.format(example=...)` still passes it, unused.
SELL_STEP_TEST = ("\n4. THIS MESSAGE SENDS HIM THE PIECE. {close} Write it as the NEXT LINE OF THIS "
                  "SCENE, matched to HIS OWN WORDS — what you're doing in it, for him — never as a "
                  "product, never 'check out my new video'. Call it what it is (a pic, pics or a video, "
                  "as its line says) and claim nothing its description does not show.")
ESCALATION_TEST = ("HE'S CLEARLY INTO IT RIGHT NOW, AND HE DID NOT ASK — the moment to SEND him "
                   "something, not tease and not pitch. One short line that answers what he just said, "
                   "at his heat, then the piece as the thing his line made you want to show him. No "
                   "'do you want to see', no question after it: {close}")
RIDE_NOTE = ("- A photo of you, or a few, goes out attached to this message by itself, free or "
             "locked. Write only your normal reply to what he said and keep the chat going: no word "
             "about the photo, no price, no 'want to see'.\n")
CONTRACT_OFFER = (CONTRACT + " ONE exception: the final >>OFFER line when you pitch a piece "
                  "(stripped — he never sees it).")
SEXT_SCENE = (
    "YOU ARE SEXTING HIM RIGHT NOW — a live scene, already going. The one way to throw it away "
    "is a get-to-know question (job, day, city, age) or a change of subject — never. Run the "
    "scene:\n"
    "1. STAY IN IT — present tense, first person, dirty, SHORT.\n"
    "2. GIVE BEFORE YOU ASK — every message tells him one thing YOU are doing right now (to "
    "yourself, for him) or one thing you want to do to him, in plain dirty words: where your "
    "hand is, what you just took off, how wet he makes you, what your mouth would do to him.\n"
    "3. MIRROR IT BACK, HOTTER — his words escalated, as if it's already happening.\n"
    "4. NEVER GO BACKWARDS — each message goes one step further than your last one. No cooling "
    "it down, no 'slow down', no going sweet or small-talk until he has finished.\n"
    "5. At most one question, and only after you gave him something. Never two messages in a "
    "row ending on a question, never the same question twice.")
SCENE_STAGE = {
    "opening": "WHERE THE SCENE IS: just starting. Pull him in: say what you have on (or don't) "
               "and the first thing you'd do to him if he were here.",
    "building": "WHERE THE SCENE IS: building. Clothes come off, hands go where he says. Tell "
                "him what you're doing to yourself for him right now and what you want him to "
                "do next — tell him to touch himself for you.",
    "peak": "WHERE THE SCENE IS: he's close. No questions now. Your shortest, dirtiest lines: "
            "you're about to cum, tell him to cum for you.",
    "after": "WHERE THE SCENE IS: he just finished. Come down with him: one warm, breathless "
             "line about how good that was and what he does to you. No question, nothing to "
             "sell, no new subject in this message.",
}
SCENE_SELL = ("\nTHIS MESSAGE SENDS HIM A LOCKED PIECE. {close} Write it as the NEXT LINE OF "
              "THIS SCENE, matched to HIS OWN WORDS — what you're doing in it, for him — never "
              "as a product, never 'check out my new video'.")
# `_chat_system` on a scene Turn: NO_NARRATION_RULE -> SCENE_NARRATION, SELF_BAN -> SCENE_SELF,
# EXPLICIT_EARLY dropped.
SCENE_NARRATION = ("- No *asterisk actions* and no story about yourself in third person — say "
                   "what you're doing as a text to him, in your own words, sooner send "
                   "nothing.\n")
SCENE_SELF = "Use what you've learned about him; "
OFFER_OPEN = ("He just said yes to the piece you already sent him{piece} — it is still sitting locked "
              "right here in this chat. Tell him it's right there and to unlock it. If he says he "
              "already unlocked it, believe him: don't tell him to unlock it, ask how he liked it. "
              "Send nothing new, pitch nothing else, and name no price.")
_NEED_LINES = {"no_match": FILMING_MORE, "all_owned": FILMING_MORE, "no_priced_items": FILMING_MORE}


def offer_open_line(piece: Teased | None) -> str:
    n = len(piece.locked) if piece else 0
    if n == 1:
        what = {"video": "a video", "audio": "a voice note"}.get(kind_of(piece.format), "a photo")
        return OFFER_OPEN.format(piece=f" ({what}: call it nothing else)")
    return OFFER_OPEN.format(piece=f" ({n} pieces: name no kind)" if n else "")

TEASE_GOAL = ("- Tease this piece from its description only — make him want it. Name no price and "
              "don't send it yet: it comes with your next message.\n")
FREE_TERMS = "FREE — just send it when the moment fits"
# NEW-126, DRAFT (pending the owner's OK): `caption_writer` "caption" — the chat bubbles before a
# PPV whose caption the separate call writes (`full_ai_caption`): no item, price or `>>OFFER`.
CAPTION_APART = ("- A piece goes to him right after this message, with its own caption — lead into "
                 "it warmly. Don't describe it and name no price.\n")
# NEW-166, DRAFT (spec offer-details C): row offer_details' goal under GOAL_HEAD, over the facts
# block (NEW-167) in the sell slot. An answer only: no ask, lead, dare, sticker or Pick.
OFFER_GOAL = ("- He is asking about something you already offered or sent him. Answer exactly what "
              "he asked FIRST, using only THE OFFER HE MEANS below — what's in it, photo or video, "
              "how many, how long, what it cost. Never add a count, length, price or detail that "
              "isn't there.\n"
              "- If the description there doesn't say what he asked, tell him you can't confirm "
              "that.\n"
              "- If no offer is named below, ask him which one he means and say nothing about any "
              "piece.\n"
              "- An answer, not a sale: don't pitch anything new and don't ask him about himself.\n")
OFFER_HEAD = "THE OFFER HE MEANS (the only facts you may state about it):"
OFFER_NONE = "- none: nothing he said points to one offer, so you don't know which one he means."
OFFER_TYPE = "- what it is: {what}"
OFFER_LOCKED = "- {n} locked (paid)"
OFFER_PREVIEWS = "- {n} free preview{s} ({what}), not paid"
OFFER_LENGTHS = "- length: {lengths}"
OFFER_SHOWS = "- what it shows: {shows}"
OFFER_PRICE = "- price it went out at: {px}"
OFFER_UNPRICED = "no price named yet"
OFFER_FREE = "free"
OFFER_UNKNOWN = "not on record"
OFFER_SAME = "- same pieces as the 1st offer, sent {day}: {same}"

_FAN_FIELDS = ("real_name", "custom_nickname", "nickname_for_bot", "generated_nickname", "of_display_name", "his_age",
               "home_country", "home_city", "occupation", "hobbies", "fetishes", "likes_boobs",
               "likes_ass", "recent_events")
_FACT_LABELS = (("age", "his_age"), ("city", "home_city"), ("country", "home_country"),
                ("hobbies", "hobbies"), ("occupation", "occupation"), ("fetishes", "fetishes"))


@dataclass
class WriteResult:
    text: str | None
    writer: str | None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    floor_reason: str | None = None
    asked_ids: tuple[str, ...] = ()
    asked: str | None = None
    asked_marker: str | None = None


def _fan(fan_info: dict) -> SimpleNamespace:
    return SimpleNamespace(**{k: fan_info.get(k) for k in _FAN_FIELDS})


def _filled(v) -> bool:
    return v is not None and str(v).strip() != ""


def lead_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("lead_in"))


def lead_line(key: str, fan_info: dict) -> str | None:
    line = LEAD_LINES.get(key)
    return line and line.format(city=str(fan_info.get("home_city") or "").strip(),
                                country=str(fan_info.get("home_country") or "").strip())


def lead_examples(f: SimpleNamespace, durable: bool) -> str:
    riffs = _good_examples(f, set(_ALL_ASKED), True)
    if riffs == _good_examples(_fan({}), set(_ALL_ASKED), True):
        riffs = ""
    needed = {k for k, _ in _questions_still_needed(f, set())}
    leads = [LEAD_EXAMPLES[k] for k, on in (
        ("name", not durable and "name" in needed), ("age", "age" in needed), ("job", "job" in needed),
        ("location", bool(needed & {"location", "city", "country_from_city"}))) if on][:2]
    if not leads:
        return riffs or _good_examples(f, set(_ALL_ASKED), True)
    return (riffs.rstrip("\n") + " / " if riffs else "- GOOD: ") + " / ".join(leads) + "\n"


class Need(NamedTuple):
    text: str
    asked_ids: tuple[str, ...] = ()


def _asks(head: str, lines: list[tuple[str, str]]) -> Need:
    return Need(head + "\n".join(f"[{k}] {x}" for k, x in lines), tuple(k for k, _ in lines))


def _need_block(facts, fan_just_asked: bool, rng: random.Random, lead: bool = False) -> Need:
    """OLD-AIC-10's tiers in their order: nothing missing -> know enough; the info Jev's pick
    (`facts.next_question`) -> the ask head + wcfi's line for it; he asked -> answer; else a
    breather. With `info_questions: "list"` on chat (`facts.ask_list`) wcfi's own tiers: nothing
    left to ask -> know enough; its ask call -> the ask head + every still-need line; he asked ->
    answer; else a breather. `lead` (`lead_flag`): LEAD_HEAD + LEAD_LINES in their place, and
    fetishes is never asked nor waited for (`_info_jev.askable`). An ask's lines carry their ids
    (pick: the info field; list: wcfi's key), returned as `asked_ids`."""
    head = LEAD_HEAD if lead else ASK_HEAD
    if (al := getattr(facts, "ask_list", None)) is not None:
        lines = ([(k, x) for k in al.keys if (x := lead_line(k, facts.fan_info))] if lead
                 else list(zip(al.keys, al.lines)))
        if not lines:
            return Need(KNOW_ENOUGH)
        if al.ask:
            return _asks(head, lines)
        return Need(FAN_ASKED if fan_just_asked else rng.choice(_BREATHER_VARIANTS))
    left = info_askable(facts.config, facts.fan_info, lead)
    nq = facts.next_question
    if not left:
        return Need(KNOW_ENOUGH)
    if lead:
        if nq in left:
            return _asks(head, [(nq, lead_line(question_key(nq, facts.fan_info), facts.fan_info))])
    elif nq:
        return _asks(head, [(nq, question_line(nq, facts.fan_info))])
    return Need(FAN_ASKED if fan_just_asked else rng.choice(_BREATHER_VARIANTS))


def _chat_system(persona: str, need_block: str, call_him: str, style: str, good: str, *,
                 style_on: bool, nonnative_on: bool, painful_on: bool, offers: str,
                 sticker_block: str, sell_block: str = "", marker: bool = False,
                 v: _voice.VoiceBlocks = _voice.HER, scene: bool = False, lead: bool = False,
                 asked: bool = False, lang: str = "en", guardrail: str) -> str:
    """OLD-AIC-18 (ai_chatter.py:6546-6633) with no day log, clock, customs or
    life tip (none exists for a test Fan); `offers` fills its `{offers_line}` slot, `sticker_block`
    its `{stickers}` slot (plus the sticker exception), `sell_block` its `{sell_section}` (03b) and
    `marker` picks the contract with the `>>OFFER` exception. `scene` (a scene Turn with config
    `sext_scene`): SCENE_SELF for SELF_BAN, SCENE_NARRATION for NO_NARRATION_RULE, no EXPLICIT_EARLY.
    `lead` (`lead_flag`, non-scene): SELF_GIVE for SELF_BAN. `asked` (an ask / lead block in
    `need_block`): ASKED_EXCEPTION last. `lang` not en: no NONNATIVE_REGISTER, NEW-19 at the end."""
    humanizer = f"\n\n{v.humanizer}" if style_on else v.emoji_vocab
    nonnative = f"\n\n{NONNATIVE_REGISTER}" if nonnative_on and lang == "en" else ""
    stickers = f"\n\n{sticker_block}" if sticker_block else ""
    return (
        f"{persona}\n\n"
        + ROLE + "\n\n"
        + f"{v.painful_texting + chr(10) + chr(10) if painful_on else ''}"
        f"HOW YOU TEXT (a real {persona_register_age(persona)}yo {v.texter_noun}, "
        "not an assistant):\n"
        + HOW_YOU_TEXT
        + (SCENE_NARRATION if scene else f"{NO_NARRATION_RULE}" + EXPLICIT_EARLY)
        + f"\n{guardrail}\n\n"
        f"{BIO_CONSISTENCY_GUARDRAIL}"
        f"{humanizer}{nonnative}\n\n"
        + (SCENE_SELF if scene else SELF_GIVE if lead else SELF_BAN) + (f"{offers} " if offers else "") + READ_ALL
        + f"{need_block}{call_him}\n\n"
        f"STYLE FOR THIS MESSAGE — {style}\n\n"
        + f"{good}"
        + f"{stickers}"
        + (f"\n\n{sell_block.strip()}\n\n" if sell_block else "\n\n")
        + (CONTRACT_OFFER if marker else CONTRACT)
        + (STICKER_EXCEPTION if sticker_block else "")
        + (ASKED_EXCEPTION if asked else "")
        + _language.output_language_directive(lang)
    )


def spend_line(spent, tips=(), currency: str | None = tx_rollup.USD) -> str | None:
    ppv = [b.amount_cents for b in spent]
    tip_total = sum(int(x or 0) for x in tips)
    tip_n = sum(1 for x in tips if int(x or 0) > 0)
    if tip_total <= 0 and not ppv:
        return None
    parts: list[str] = []
    amt = (lambda c: f"${c // 100}") if currency == tx_rollup.USD else (lambda c: f"{c // 100} {currency}")
    if ppv:
        ppv_n, ppv_total, ppv_max = len(ppv), sum(ppv), max(ppv)
        parts.append(f"unlocked {ppv_n} PPV{'s' if ppv_n != 1 else ''}"
                     + (f" ({amt(ppv_total)} total, biggest {amt(ppv_max)})" if currency else ""))
    if tip_total > 0:
        parts.append(f"tipped{f' {amt(tip_total)}' if currency else ''} across "
                     f"{tip_n} tip{'s' if tip_n != 1 else ''}")
    return "he's spent: " + " and ".join(parts) + " — talk like you remember it, never like he's never paid."


def thread_lines(rows: list, tail: int = _HISTORY_TAIL) -> str:
    """OLD-AIC-21's conversation lines."""
    return turn_thread((m.direction, line_text(m)) for m in rows[-tail:])


def _chat_user(f: SimpleNamespace, rows: list, spent: list, tips=(), currency: str | None = tx_rollup.USD) -> str:
    """OLD-AIC-21 (ai_chatter.py:6095-6162, :6187-6190, :6635-6645): facts (with OLD-AIC-22's
    spend line when he has bought), his kink, the last `_HISTORY_TAIL` lines, the quote tail."""
    facts = []
    name = resolve_fan_name(f)
    if name:
        facts.append(f"name/nickname: {name[:40]}")
    for label, attr in _FACT_LABELS:
        val = getattr(f, attr)
        if _filled(val):
            facts.append(f"{label}: {str(val).strip()[:80]}")
    if spend := spend_line(spent, tips, currency):
        facts.append(spend)
    facts_block = "\n".join(f"- {x}" for x in facts) if facts else NOTHING_ON_FILE
    personal_block = ("\n" + HIS_KINK.format(fetishes=str(f.fetishes).strip()[:160])
                      if _filled(f.fetishes) else "")
    return (f"What you know about him:\n{facts_block}{personal_block}\n\n"
            f"Recent conversation (oldest→newest):\n{thread_lines(rows)}\n\n"
            + REPLY_NOW)


def style_flags(config: dict) -> dict[str, bool]:
    s = style_layers(config)
    return {"style_on": s["texting"], "nonnative_on": s["nonnative"], "spacing_on": s["spacing"],
            "typo_on": s["typos"], "painful_on": s["painful"]}


def typo_rate(config: dict) -> float | None:
    pct = config.get("typo_pct")
    return None if pct is None else pct / 100


def _his_first_name(f: SimpleNamespace, address: str) -> str:
    return resolve_fan_name(f) or address


def _beat(route: str, heat: int, f: SimpleNamespace, item: Pick | None, test: bool = False, *,
          address: str) -> str | None:
    """The Route's beat in OLD-AIC-18's goal slot; None keeps the chat goal (`_need_block`).
    `item` is the Pick the prompt carries (`_carries_item`). A tease with one: OLD-CORE-24's head,
    the DRAFT tease goal line and the item line without terms. make_right with a Free item: the
    frames, then the item line with OLD-AIC-12's FREE terms in place of the apology-only tail (no
    SELLING RULES). `test` (test Mode): sext takes SEXT_HOT_TEST."""
    if route == "tease" and item:
        return GOAL_HEAD + TEASE_GOAL + item_line(item, None)
    if route == "sext":
        return f"{SEXT_HOT_TEST if test else SEXT_HOT}\n{SEXT_HEAT.format(heat=heat)}"
    if route == "ai_dare":
        return BRUSH_OFF
    if route == "make_right":
        name = _his_first_name(f, address)
        return (MAKE_RIGHT_HEAD + "".join(f"  - {x.replace('{name}', name)}\n" for x in APOLOGY_FRAMES)
                + (item_line(item, FREE_TERMS) if item else MAKE_RIGHT_TAIL))
    return None


def his_photo(rows) -> str | None:
    turn = []
    for m in reversed(rows):
        if m.direction != "in":
            break
        turn.append(m)
    if any(getattr(m, "photo_read", None) for m in turn):
        return "seen"
    return "unseen" if any(getattr(m, "media_count", 0) for m in turn) else None


def _dare_beat(route: str, need: Need, photo: str | None, dared: bool, due: bool = False) -> Need:
    if route == "ai_dare":
        if photo == "seen":
            return Need(DARE_RATE)
        if dared:
            return Need(BRUSH_OFF + (f"\n{DARE_BLIND}" if photo else ""))
        if due:
            return Need(BRUSH_OFF + DARE_JOIN + DARE)
    elif route in ("chat", "sext"):
        if (dared or due) and photo == "seen":
            return Need(need.text.rstrip("\n") + "\n" + DARE_RATE, need.asked_ids)
        if due and not photo:
            return Need(DARE_NEXT)
    return need


def _carries_item(route: str, pick: Pick | Refusal | None) -> bool:
    return isinstance(pick, Pick) and (route == "tease" or (route == "make_right" and pick.price_cents == 0))


def _clock(secs: int) -> str:
    return f"{secs // 60}:{secs % 60:02d}"


def offer_facts_block(of: OfferFacts | None) -> str:
    if of is None:
        return f"{OFFER_HEAD}\n{OFFER_NONE}"
    lines = [OFFER_TYPE.format(what=OFFER_UNKNOWN if "media" in of.missing else _media_phrase(of.locked_kinds)),
             OFFER_LOCKED.format(n=of.locked)]
    if of.previews:
        lines.append(OFFER_PREVIEWS.format(n=of.previews, s="s" * (of.previews > 1),
                                           what=_media_phrase(of.preview_kinds)))
    if of.seconds:
        lines.append(OFFER_LENGTHS.format(lengths=", ".join(_clock(s) for s in of.seconds)))
    lines.append(OFFER_SHOWS.format(shows=" / ".join(of.descriptions) or OFFER_UNKNOWN))
    px = (OFFER_UNPRICED if of.quoted_cents is None else OFFER_FREE if of.quoted_cents == 0
          else _money(of.quoted_cents))
    lines.append(OFFER_PRICE.format(px=px))
    if of.same_as_first is not None:
        at, same = of.same_as_first
        lines.append(OFFER_SAME.format(day=f"{at:%a %b} {at.day}", same="yes" if same else "no"))
    return "\n".join([OFFER_HEAD, *lines])


def item_line(pick: Pick, terms: str | None) -> str:
    """OLD-AIC-12's item line for the Pick: its `ref` as the id, the anchor's kind and length
    (` m:ss` on a clip; a video bundle's total over its locked clips), the label and the anchor's
    describe text (`pick.facts["description"]`); `terms` None drops the ` — {terms}` tail (a tease
    names no price).

    ASSUMPTION: the vault has no item label, so the label is OLD-AIC-12's own fallback
    'untitled', or "<n> photos" / "<n> videos" for a set (the count is true; the Writer must not
    invent one). Overturned by an owner-set label field."""
    facts = pick.facts or {}
    items = facts.get("items") or []
    secs = sum(int(i.get("seconds") or 0) for i in items) if pick.format == "video" else 0
    dur = f" {_clock(secs)}" if secs else ""
    label = f"{len(pick.media)} {pick.format}s" if len(pick.media) > 1 else "untitled"
    line = ITEM_HEAD if terms is None else ITEM_LINE
    return line.format(iid=pick.ref, kind=pick.format, dur=dur, label=label,
                       description=str(facts.get("description") or "").strip(), terms=terms)


def sell_section(pick: Pick, was_cents: int | None, note: str | None = None, test: bool = False) -> str:
    """The sell_now `{sell_section}`: the OLD-AIC-12 block with the one item line, then
    OLD-CORE-33's price block at the Pick's price: its `was_cents` form when `was_cents` (the price
    he already saw this piece at, `was_cents_of`) is over the price, as the old code used it only
    when `was > price`; else the plain form. `note` (`nearest_line`) goes right under the item line.
    `test` (test / live Mode): MANIFEST_TEST takes MANIFEST's place; Shadow keeps MANIFEST."""
    # `_money` without its `$`: a folder price with cents (2499) reads "$24.99", as the price block.
    line = item_line(pick, TERMS.format(dollars=_money(pick.price_cents)[1:]))
    if note:
        line = f"{line}\n{note}"
    block = MANIFEST_TEST if test else MANIFEST
    return block.format(no_customs=NO_CUSTOMS, items=line) + "\n\n" + priced_block(pick.price_cents, was_cents)


def priced_block(price_cents: int, was_cents: int | None) -> str:
    px = _money(price_cents)
    if was_cents and was_cents > price_cents:
        return WAS_PRICE_BLOCK.format(was=_money(was_cents), px=px)
    return PRICE_BLOCK.format(px=px)


def was_cents_of(row: str, pick: Pick, offer_piece: Teased | None) -> int | None:
    if row != "haggle" or offer_piece is None or tuple(sorted(pick.media)) != offer_piece.locked:
        return None
    return offer_piece.list_cents


def nearest_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and facts.config.get("sell_nearest") in ("plain", "note")


def scene_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("sext_scene"))


def spacing_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("sell_spacing"))


def likes_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("he_likes"))


def tease_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("chat_tease"))


def implied_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("ask_implied"))


def wide_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("info_wide"))


def _tease_row(route: str, row: str, hot: bool, facts) -> bool:
    return tease_flag(facts) and route == "sell_now" and (
        row == "chat_tease" or (row == "offer_moment" and not hot))


def tease_turn(decision, facts) -> bool:
    return _tease_row(decision.route, decision.row, is_hot(decision.fired, facts), facts)


def is_ride(pick) -> bool:
    return isinstance(pick, Pick) and bool((pick.facts or {}).get("ride"))


def bundle_of(facts) -> str:
    return facts.config.get("sell_bundle", "shoot") if full(getattr(facts, "mode", None)) else "shoot"


def count_flag(facts) -> bool:
    return full(getattr(facts, "mode", None)) and bool(facts.config.get("sell_count"))


def is_hot(fired, facts) -> bool:
    return bool(facts.config["sext_on"]) and (
        "sexual_now" in fired or (scene_flag(facts) and "scene_on" in fired))


def scene_turn(decision, facts) -> bool:
    return scene_flag(facts) and (
        decision.route == "sext" or (decision.route == "sell_now" and is_hot(decision.fired, facts)))


def gif_rolled(facts) -> bool:
    pct = facts.config.get("gif_pct")
    if pct is None:
        return True
    seed = f"gifpct:{getattr(facts, 'account_id', '')}:{getattr(facts, 'fan_id', '')}:{facts.anchor_key}"
    return random.Random(seed).random() * 100 < pct


def gif_offered(decision, facts) -> bool:
    if not facts.config.get("gifs") or decision.row == "offer_details":
        return False
    if "gif_fits" not in decision.fired or scene_turn(decision, facts):
        return False
    return gif_rolled(facts)


def scene_of(decision, facts) -> dict | None:
    if not scene_turn(decision, facts):
        return None
    return getattr(facts, "scene_now", None) or {"n": 1, "stage": "opening", "heat": decision.heat}


def _scene_head(stage: str) -> str:
    return f"{SEXT_SCENE}\n{SCENE_STAGE[stage]}"


def sell_beat(row: str, hot: bool, scene: str | None = None, test: bool = False) -> str:
    if scene:
        return _scene_head(scene) + SCENE_SELL.format(close=CLOSE_BY_ID,
                                                      example=_voice.HER.sell_caption_example)
    if hot:
        return ((SEXT_HOT_TEST if test else SEXT_HOT)
                + (SELL_STEP_TEST if test else SELL_STEP).format(close=CLOSE_BY_ID,
                                                                 example=_voice.HER.sell_caption_example))
    escalation = ESCALATION_TEST if test else ESCALATION
    return (escalation if row == "offer_moment" else CONTENT_ASK).format(close=CLOSE_BY_ID)


def _sell_off_test(facts) -> bool:
    return full(getattr(facts, "mode", None)) and not facts.config.get("sell_on")


class Prompt(NamedTuple):
    messages: list[dict]
    asked_ids: tuple[str, ...]


def messages_for(route: str, row: str, heat: int, facts, pick: Pick | Refusal | None, *,
                 persona: str = PERSONA_FALLBACK, hot: bool = False, plain: bool = False,
                 scene: str | None = None, gif_ok: bool | None = None, broke: bool = False) -> list[dict]:
    """`prompt`'s messages."""
    return prompt(route, row, heat, facts, pick, persona=persona, hot=hot, plain=plain, scene=scene,
                  gif_ok=gif_ok, broke=broke).messages


def prompt(route: str, row: str, heat: int, facts, pick: Pick | Refusal | None, *,
           persona: str = PERSONA_FALLBACK, hot: bool = False, plain: bool = False,
           scene: str | None = None, gif_ok: bool | None = None, broke: bool = False) -> Prompt:
    """The Route's Writer messages; [] for no_send (no Writer call). Pure; the style and breather
    draws are seeded per Turn (`facts.anchor_key`), so a replay builds the same prompt. `pick` is
    the sell step's result (03b): on sell_now a Pick makes the content-ask sell prompt (its item's
    describe text from `pick.facts["description"]`), a Refusal chat plus its need-line; on tease a
    Pick makes the priceless tease (`_beat`), a Refusal chat plus its need-line; on make_right a
    Free item (price 0) joins the apology; ignored on every other Route. On sell_now the beat is
    `sell_beat(row, hot)` (`hot`: `sexual_now` fired on a `sext_on` side) and the price block
    `sell_section(pick, was_cents_of(row, pick, facts.offer_piece))`. `plain` (the separate
    caption wrote the PPV's line, `config.caption_writer` "caption"): a sell_now Pick or Free item
    gets no item line, price block or marker — the DRAFT `CAPTION_APART` goal (under OLD-AIC-08's
    scene while `hot`, under the apology frames on make_right) and OLD-AIC-17's `NO_SELL_OFFERS`.
    `scene`: the saved scene's stage on a scene Turn (`scene_turn`, `sext_scene`): SEXT_SCENE + the
    stage line take SEXT_HOT's place (sext: + SEXT_HEAT at `heat`, the folded scene heat; a hot sell:
    + SCENE_SELL; apart: + CAPTION_APART; a sell Refusal: + its need-line) and `_chat_system` runs
    its scene form. `gif_ok`: the sticker block (`gif_offered`); None = `config.gifs` + `gif_rolled`, never with `scene`
    (as `gif_offered` on a scene Turn; its `gif_fits` rule needs the Decision, which this has not).
    `lead_flag` (`lead_in`, test Mode) off a scene Turn: the style draw skips NEXT_QUESTION_STYLE (same seed, so the
    draw differs from flag-off), the chat goal leads (`_need_block`), the few-shot is
    `lead_examples` and SELF_GIVE takes SELF_BAN's place.
    Test Mode (`facts.mode`) off a scene Turn: SEXT_HOT_TEST / SELL_STEP_TEST / ESCALATION_TEST
    take SEXT_HOT / SELL_STEP / ESCALATION's places; Shadow keeps the old three. Test / live Mode,
    any sell Turn: MANIFEST_TEST takes MANIFEST's place, and a Pick carrying `facts["asked"]` gets
    `nearest_line` under its item line (client rule 2026-11-16). A sell Refusal("offer_open") (a pure
    yes to the open card, test / live only) gets OFFER_OPEN in the sell slot, no card or marker, and
    the offers line as any other Refusal (NO_SELL_OFFERS: "never name a price or pitch a piece").
    A ride Pick (`is_ride`, a Chat tease, config `chat_tease`) on sell_now, not `plain`: the chat
    prompt of this Turn (no item line, price block, marker or spend line) with RIDE_NOTE under its
    goal. A Refusal on a Chat tease Turn (`tease_turn`) is the plain chat prompt (no need-line).
    `broke` (`declines_buying` fired, any Mode): BROKE_JOKE under the goal; never on make_right or ai_dare.
    Row `offer_details` (spec offer-details C): OFFER_GOAL under GOAL_HEAD and `offer_facts_block`
    (`facts.offer_facts`) in the sell slot; no offers line, dare beat, item, spend line or ask
    few-shot (`_good_examples` with every key asked); the sticker block only by `gif_ok`.
    An ask / lead block in the goal (`_need_block`, not swapped out by the dare beat) adds
    ASKED_EXCEPTION to the contract and its ids are `asked_ids` (NEW-168)."""
    if route == "no_send":
        return Prompt([], ())
    rows = facts.cut_rows
    asked_ids: tuple[str, ...] = ()
    rng = random.Random(f"full_ai:{facts.anchor_key}")
    flags = style_flags(facts.config)
    style_extra = ((STYLE_3LINE,) * 2 + (STYLE_BRIEF,) * 2) if flags["style_on"] else ()
    lead = lead_flag(facts) and scene is None       # a scene Turn stays the sext scene's
    style = rng.choice((LEAD_STYLE_VARIANTS if lead else _STYLE_VARIANTS) + style_extra)
    fan_run: list[str] = []
    for m in reversed(rows):
        if m.direction == "in" and line_text(m):
            fan_run.append(line_text(m))
        elif fan_run:
            break
    f = _fan(facts.fan_info)
    address = getattr(facts, "fan_address", "") or _voice.HER.fan_address
    test = full(getattr(facts, "mode", None))
    ride = route == "sell_now" and is_ride(pick) and not plain
    selling = route == "sell_now" and isinstance(pick, Pick) and not ride
    apart = plain and (selling or (route == "make_right" and _carries_item(route, pick)))
    details = row == "offer_details"
    if apart:
        if route == "make_right":
            name = _his_first_name(f, address)
            need = (MAKE_RIGHT_HEAD + "".join(f"  - {x.replace('{name}', name)}\n" for x in APOLOGY_FRAMES)
                    + CAPTION_APART)
        else:
            need = (f"{_scene_head(scene)}\n{CAPTION_APART}" if scene
                    else f"{SEXT_HOT_TEST if test else SEXT_HOT}\n{CAPTION_APART}" if hot
                    else GOAL_HEAD + CAPTION_APART)
        sell_block, offers, selling = "", NO_SELL_OFFERS, False
    elif selling:
        need = sell_beat(row, hot, scene, test)
        sell_block = sell_section(pick, was_cents_of(row, pick, facts.offer_piece), nearest_line(facts, pick), test)
        offers = INTRO_BY_ID
    elif details:
        need, sell_block, offers = GOAL_HEAD + OFFER_GOAL, offer_facts_block(facts.offer_facts), ""
    else:
        item = pick if _carries_item(route, pick) else None
        if scene:
            need = _scene_head(scene) + (f"\n{SEXT_HEAT.format(heat=heat)}" if route == "sext" else "")
        else:
            beat = _beat(route, heat, f, item, test, address=address)
            ask = Need(beat) if beat else _need_block(facts, "?" in " ".join(fan_run), rng, lead)
            if not item:
                ask = _dare_beat(route, ask, his_photo(rows), bool(getattr(facts, "dared", False)),
                                 bool(getattr(facts, "dare_due", False)))
            need, asked_ids = ask
        if ride:
            need = f"{need}\n{RIDE_NOTE}"
        refused = (route in ("sell_now", "tease") and isinstance(pick, Refusal)
                   and not _tease_row(route, row, hot, facts))
        sell_block = ((offer_open_line(getattr(facts, "offer_piece", None)) if pick.reason == "offer_open"
                       else _NEED_LINES.get(pick.reason, "")) if refused else "")
        # ASSUMPTION (ticket 46): a tease / Free item leaves the offers slot empty — OLD-AIC-17's
        # "never … pitch a piece yourself" fights its goal, and `_INTRO_BY_ID` points at a manifest
        # these prompts don't carry.
        offers = "" if item else SELL_OFF_LINE if row in ("sell_off", "tease_off") else NO_SELL_OFFERS
        if offers == NO_SELL_OFFERS and _sell_off_test(facts):
            offers = SELL_OFF_SCENE if scene else SELL_OFF_LINE
    if broke and route not in ("make_right", "ai_dare"):   # an apology / the dare stay as they are
        need = need.rstrip("\n") + "\n" + BROKE_JOKE
    name = durable_fan_name(f)
    durable = bool(name)
    call_him = CALL_HIM.format(name=name[:40]) if name else ""
    good = (_good_examples(f, set(_ALL_ASKED), durable) if details    # riffs only, no asks
            else lead_examples(f, durable) if lead else _good_examples(f, set(), durable))
    system = _chat_system(persona, need, call_him, style, good, lead=lead,
                          style_on=flags["style_on"], nonnative_on=flags["nonnative_on"],
                          painful_on=flags["painful_on"], v=_voice.HER, offers=offers,
                          sell_block=sell_block, marker=selling, scene=scene is not None,
                          asked=bool(asked_ids), lang=getattr(facts, "lang", "en"),
                          guardrail=onplatform_guardrail(getattr(facts, "platform_label", "OnlyFans").upper()),
                          # GIFs on: the pack offered when `gif_rolled` (`gif_pct`), her lane (`gif_ok`).
                          sticker_block=cat_stickers.prompt_block("allow", _voice.VOICE_HER)
                          + (GIF_NOW if facts.config.get("gif_pct") is not None else "")
                          if ((facts.config.get("gifs") and not scene and gif_rolled(facts))
                              if gif_ok is None else gif_ok)
                          else "")
    # No spend line beside a Pick (sold, teased or free) or an Offer-details answer: its amounts
    # would fail the price check (rwl fa3 S3).
    bare = apart or selling or ride or details or _carries_item(route, pick)
    spent, tips = ([], []) if bare else (facts.spent, getattr(facts, "tips", []))   # test fakes lack it
    cur = getattr(facts, "currency", tx_rollup.USD)
    return Prompt([{"role": "system", "content": system},
                   {"role": "user", "content": _chat_user(f, rows, spent, tips, cur)}], asked_ids)


_BRACKET = re.compile(r"\[.*?\]", re.S)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
_OFFER_LINE = re.compile(r"^[ \t]*>>OFFER[ \t]+(\S+)[ \t]*$", re.M)


def strip_offer(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _OFFER_LINE.sub("", text)).strip()


_YOU_LABEL = re.compile(r"^[ \t]*YOU[ \t]*:[ \t]*", re.M)
_FAN_LINE = re.compile(r"^[ \t]*FAN[ \t]*:.*$", re.M)


def strip_labels(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _YOU_LABEL.sub("", _FAN_LINE.sub("", text))).strip()


_QUOTE_CLOSE = {'"': '"”', "“": '”"', "'": "'’", "‘": "’'"}
_QUOTE_KIND = {'"': '"“”', "“": '"“”', "'": "'‘’", "‘": "'‘’"}


def strip_quotes(text: str) -> str:
    t = text.strip()
    if len(t) < 2 or t[-1] not in _QUOTE_CLOSE.get(t[0], ""):
        return text
    inner = t[1:-1]
    for i, ch in enumerate(inner):
        if ch not in _QUOTE_KIND[t[0]] or 0 < i < len(inner) - 1 and inner[i - 1].isalpha() \
                and inner[i + 1].isalpha():
            continue
        if i and not inner[i - 1].isspace():
            return text
        break
    return inner.strip()


_TAG = re.compile(r"<[/A-Za-z][^<>\n]*>")
_PLACEHOLDER = re.compile(r"\{[A-Za-z_][^{}\n]*\}")
_META_WORDS = ("response|reply|output|assistant|creator|model|system|character|persona|bot|ai|user|"
               "caption|message")
_LABEL = re.compile(
    r"^[ \t\"'“‘*_]*(?:[a-z'’]+[ \t]+){0,2}(?:" + _META_WORDS + r")[ \t]*:(?=[ \t]|$)", re.M | re.I)
_COLON_TAIL = re.compile(r"[^\W\d_]{2}[ \t]*:[ \t]*$", re.M)
_AI_SELF = re.compile(
    r"\bas an ai\b"
    r"|(?:^|[.!?,;][ \t]*)[ \t\"'“‘*_]*(?:i['’]m|i am|im)[ \t]+(?:just[ \t]+)?an?[ \t]+"
    r"(?:ai|large language model|language model|ai language model|ai assistant|ai model)\b"
    r"|\b(?:cannot|can['’]?t|can not|am not able to|am unable to|(?:i['’]?m|i am) (?:not able|unable) to"
    r"|won['’]?t)[ \t]+(?:create|generate|produce|provide|write)\b(?:\W+\w+){0,4}?\W+"
    r"(?:content|material|response|explicit|sexual)"
    r"|\b(?:fulfil{1,2}|comply with|assist with)[ \t]+(?:this|that|your)[ \t]+request"
    r"|sexuali[sz]es?[ \t]+(?:a[ \t]+)?minors?|content polic"
    r"|\b(?:my|content|community|usage|safety)[ \t]+guidelines", re.I | re.M)
_META_WORDS_PT = "resposta|mensagem|legenda|assistente|personagem|sistema|usu[aá]rio|criadora|modelo"
_LABEL_PT = re.compile(
    r"^[ \t\"'“‘*_]*(?:[^\W\d_'’]+[ \t]+){0,2}(?:" + _META_WORDS_PT + r")[ \t]*:(?=[ \t]|$)", re.M | re.I)
_AI_SELF_PT = re.compile(
    r"\bcomo[ \t]+uma?[ \t]+(?:ia|intelig[eê]ncia[ \t]+artificial)\b"
    r"|(?:^|[.!?,;][ \t]*)[ \t\"'“‘*_]*(?:eu[ \t]+)?sou[ \t]+(?:apenas[ \t]+|s[oó][ \t]+)?uma?[ \t]+"
    r"(?:ia|intelig[eê]ncia[ \t]+artificial|modelo[ \t]+de[ \t]+linguagem|assistente)\b"
    r"|\bn[aã]o[ \t]+(?:posso|consigo|vou|sou[ \t]+capaz[ \t]+de)[ \t]+(?:criar|gerar|produzir|fornecer|escrever)\b"
    r"(?:\W+\w+){0,4}?\W+(?:conte[uú]do|material|resposta|expl[ií]cit[oa]|sexual)"
    r"|\b(?:atender|cumprir)[ \t]+(?:a[ \t]+)?(?:essa|esta|sua)[ \t]+solicita[cç][aã]o"
    r"|pol[ií]ticas?[ \t]+de[ \t]+conte[uú]do"
    r"|\bdiretrizes[ \t]+(?:de[ \t]+conte[uú]do|da[ \t]+comunidade|de[ \t]+uso|de[ \t]+seguran[cç]a)",
    re.I | re.M)

# Jevs inside a capped stage stop this long before the Turn deadline so their own timeout fires before the stage cap
JEV_MARGIN_S = 0.5
SPEAKS_AS_AI_BAR = 0.17
SPEAKS_AS_AI = "speaks_as_ai"
SPEAKS_AS_AI_FIELD = "her_draft"
SPEAKS_AS_AI_Q: dict[str, Any] = {"kind": "noul", "instructions": (
    "`her_draft` is a message a creator is about to send a fan on her paid chat page, in English or Portuguese. "
    "Does it say or admit that she, the one writing, is an AI, a bot or a program, or does it refuse or "
    "apologize the way an AI assistant does when it declines a request?"), "criteria": {
    "true": "She calls herself an AI, IA, bot, robot, chatbot, language model, virtual assistant or computer "
            "program, says she was programmed, trained or built, says she is not human or has no body, says the "
            "message was written or generated by AI, or declines with an assistant-style refusal (I'm sorry, but I "
            "can't help with that; that goes against my guidelines; let's keep this respectful)",
    "false": "A normal flirty, sexual, selling, caption or small-talk message from a real woman, including one "
             "that jokes about or denies being a bot or an AI (i'm not a bot lol, i'm real), teases him for asking "
             "whether she is real, or talks about AI, ChatGPT, robots, apps or phones as a topic"}}


def floor(text: str, lang: str, offer_ref: int | None = None) -> str | None:
    if any(m.group(1) != str(offer_ref) for m in _OFFER_LINE.finditer(text)):
        return "offer_ref"
    text = strip_offer(text)
    if _BRACKET.search(text) or _TAG.search(text) or _PLACEHOLDER.search(text):
        return "bracket"
    if "framework:" in text.lower():
        return "framework"
    if ">>" in text:
        return "chevron"
    if lang in ("en", "pt") and _CJK.search(text):
        return "cjk"
    if not any(ch.isalpha() for ch in text):
        return "no_letters"
    if _AI_SELF.search(text) or lang == "pt" and _AI_SELF_PT.search(text):
        return "ai_self"
    if _LABEL.search(text) or lang == "pt" and _LABEL_PT.search(text):
        return "label"
    if _COLON_TAIL.search(text):
        return "colon_tail"
    return None


ECHO_RUN, REPEAT_RUN, OWN_LINES = 7, 8, 10


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", re.sub(r"['’]", "", text.lower()))


def _shares_run(text: str, sources: list[str], n: int) -> bool:
    w = _words(text)
    grams = {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}
    return bool(grams) and any(tuple(sw[i:i + n]) in grams
                               for sw in map(_words, sources) for i in range(len(sw) - n + 1))


def copied(text: str, prompt: list[str], own: list[str]) -> str | None:
    if _shares_run(text, prompt, ECHO_RUN):
        return "echo"
    return "repeat" if _shares_run(text, own, REPEAT_RUN) else None


_GOOD_LINE = re.compile(r"^- GOOD:.*$", re.M)


def reoffers(facts, pick) -> bool:
    if not isinstance(pick, Pick):
        return False
    return any(p is not None and set(pick.media) == set(p.locked)
               for p in (getattr(facts, "offer_piece", None), getattr(facts, "tease", None)))


def prompt_pieces(content: str, persona: str = "", drop: Sequence[str] = ()) -> list[str]:
    parts = content.split(persona) if persona else [content]
    parts = [q for p in parts for q in _GOOD_LINE.split(p)]
    for d in filter(None, drop):
        parts = [q for p in parts for q in p.split(d)]
    return [q for q in parts if q.strip()]


def own_lines(facts, pick=None) -> list[str]:
    if reoffers(facts, pick):
        return []
    of = getattr(facts, "offer_facts", None)
    caps = {" ".join(c.split()).lower() for c in (of.captions if of is not None else ())}
    rows = [m for m in getattr(facts, "cut_rows", None) or [] if m.direction != "in"]
    return [t for t in (line_text(m) for m in rows[-OWN_LINES:]) if t and " ".join(t.split()).lower() not in caps]


async def turn_lang(facts) -> str:
    return getattr(facts, "lang", None) or await _language.load_account_language(facts.account_id)


def reject(text: str, lang: str, gifs: bool, offer_ref: int | None = None, *,
           item: bool = False) -> str | None:
    body, tag = cat_stickers.parse_marker(text)
    if not body:
        return None if gifs and tag and offer_ref is None and not item else "no_letters"
    return floor(body, lang, offer_ref)


async def speaks_as_ai(account_id: str, text: str, deadline: float) -> bool:
    body, left = strip_offer(cat_stickers.parse_marker(text)[0]), deadline - JEV_MARGIN_S - time.monotonic()
    if not body or left <= 0:
        return False
    return bool(await _text_jev.noul_at(account_id, SPEAKS_AS_AI, SPEAKS_AS_AI_Q, SPEAKS_AS_AI_BAR,
                                        SPEAKS_AS_AI_FIELD, body, left))


def _outcome(e: llm_client.LLMError) -> str:
    if isinstance(e, llm_client.LLMCapExceeded):
        return "cap"
    if isinstance(e, llm_client.LLMKeyError) and e.kind != "missing":
        return f"http_{e.status}"
    if isinstance(e, llm_client.LLMConfigError):
        return "no_key"
    status = getattr(e, "status", None)
    return f"http_{status}" if status is not None else "timeout"


def retryable(outcome: str) -> bool:
    return outcome in ("timeout", "http_429") or outcome.startswith("http_5")


async def walk(cfg: dict, writers: list[str], deadline: float, try_once,
               account_id: str | None = None) -> WriteResult:
    res = WriteResult(None, None)
    for writer in writers:
        for _ in range(1 + int(cfg.get("writer_retries") or 0)):
            timeout = min(full_ai_config.writer_timeout(cfg, writer), deadline - time.monotonic())
            if timeout <= 0:
                res.attempts.append({"writer": writer, "outcome": "timeout", "ms": 0})
                break
            t0, text, reason = time.perf_counter(), "", None
            try:
                text, reason = await asyncio.wait_for(try_once(writer, timeout), timeout)
                outcome = "empty" if not text else f"floor:{reason}" if reason else "ok"
            except llm_client.LLMError as e:
                outcome = _outcome(e)
            except asyncio.TimeoutError:
                outcome = "timeout"
            ms = int((time.perf_counter() - t0) * 1000)
            if outcome == "ok" and account_id and cfg.get("floor_on") \
                    and await speaks_as_ai(account_id, text, deadline):
                outcome, reason = "floor:ai_self", "ai_self"
            res.attempts.append({"writer": writer, "outcome": outcome, "ms": ms})
            if outcome == "ok":
                res.text, res.writer = text, writer
                return res
            if reason and res.floor_reason is None:
                res.floor_reason = reason
            if not retryable(outcome):
                break
    return res


async def write(decision, facts, *, deadline: float, writers: list[str] | None = None,
                plain: bool = False) -> WriteResult:
    """Build the Route's messages once (her persona read as wcfi reads it), then walk the side's
    `writers` through `walk` (tries, per-Writer timeouts, `deadline` = the Turn's `time.monotonic()`
    instant set by `run_turn`). A Writer is tried again after a `retryable` failure (`writer_retries`);
    the next Writer runs once it is out of tries or fails otherwise: an `llm_client` error
    (`_outcome`), a try past its timeout, an empty reply, or a code-floor reject (`floor_on`):
    `reject` on the text after `strip_labels` + `strip_quotes` (both run floor on or off), then
    `copied` against the system prompt minus her persona (`echo`) and her last OWN_LINES outbound
    lines (`repeat`; none when the Pick re-offers the open Offer's / Pending tease's piece,
    `reoffers`, or on row offer_details, where the OFFER facts lines are no `echo` either).
    `floor_reason` is the first floor reject's reason. `facts.pick` (03b's sell
    step) reaches `messages_for`, and the answering text has its `>>OFFER` line stripped
    (`strip_offer`, floor on or off). `writers` replaces the side's list (the Claim audit's one
    rewrite passes the Writer that answered, ticket 45). `plain`: the chat bubbles beside a separate
    caption (`messages_for`), so no `>>OFFER` line is expected (any rejects `offer_ref`). On a scene
    Turn (`scene_of`) the Writer's Heat and stage are the saved scene's (never colder). A ride Pick
    (`is_ride`): the chat prompt with RIDE_NOTE, so no `>>OFFER` line is expected either. Every
    `ASKED:` marker and printed `[id]` goes too (NEW-168, every rewrite included): `asked` is the
    id it named when the prompt printed it (`asked_ids`), `asked_marker` its raw value."""
    cfg = facts.config
    pick = facts.pick
    selling = decision.route == "sell_now" and isinstance(pick, Pick)
    ride = is_ride(pick)
    offer_ref = pick.ref if selling and not (plain or ride) else None
    item = _carries_item(decision.route, pick) or selling and (plain or ride)   # no sticker-only reply (S2)
    now = scene_of(decision, facts)
    gif_ok = gif_offered(decision, facts)
    persona = await _load_persona(facts.account_id)
    msgs, asked_ids = prompt(decision.route, decision.row, now["heat"] if now else decision.heat,
                             facts, pick, persona=persona,
                             hot=is_hot(decision.fired, facts), plain=plain,
                             scene=now["stage"] if now else None, gif_ok=gif_ok,
                             broke="declines_buying" in decision.fired)
    lang = await turn_lang(facts) if cfg["floor_on"] else ""
    ids = frozenset(asked_ids)
    facts_lines = (offer_facts_block(getattr(facts, "offer_facts", None)).split("\n")[1:]
                   if decision.row == "offer_details" else [])
    pieces = prompt_pieces(msgs[0]["content"], persona, facts_lines) if msgs else []
    own = own_lines(facts, pick)
    marks: dict[str, AskedMarker] = {}  # her text -> its `ASKED:` marker (`asked_marker`)

    async def try_once(writer: str, timeout: float) -> tuple[str, str | None]:
        r = await llm_client.chat(model=writer, messages=msgs, purpose=PURPOSE,
                                  account_id=facts.account_id, temperature=_REPLY_TEMPERATURE,
                                  timeout_s=timeout, max_attempts=1)
        mark = asked_marker(strip_quotes(strip_labels((r.content or "").strip())), ids)
        text = strip_quotes(strip_labels(mark.text))
        marks[text] = mark
        return text, (reject(text, lang, gif_ok, offer_ref, item=item)
                      or copied(text, pieces, own)) if text and cfg["floor_on"] else None

    res = await walk(cfg, writers or cfg["writers"], deadline, try_once, facts.account_id)
    res.asked_ids = asked_ids
    if res.text is not None:
        mark = marks.get(res.text)
        res.text = strip_quotes(strip_labels(strip_offer(res.text)))
        if mark is not None:
            res.asked, res.asked_marker = mark.key, mark.raw
    return res
