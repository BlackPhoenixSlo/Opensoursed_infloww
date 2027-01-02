from __future__ import annotations

import random
from typing import Any

from db.models import Fan

from . import _daylog, _language
from . import welcome_chatter_for_info as wc
from . import _info_jev as ij
from . import cat_stickers, wcfi_bot, wcfi_bundle, wcfi_early, wcfi_offers, wcfi_personal_ask as wpa
from . import _welcome_pace as wp
from . import pic_rating as pr, wcfi_rate as wr, wcfi_react, wcfi_signals as ws
from ._clock import clock_line
from .wcfi_settings import CONTENT_OFFER_LINES, DEFAULTS, DISCOUNT_ASK_LINES, HAGGLE_OFFER_LINES

_WC = "service/automations/welcome_chatter_for_info.py"
_WS = "service/automations/wcfi_settings.py"
_IJ = "service/automations/_info_jev.py"
_WB = "service/automations/wcfi_bundle.py"
_WP = "service/automations/_welcome_pace.py"
_PR = "service/automations/pic_rating.py"
_WR = "service/automations/wcfi_rate.py"
_WT = "service/automations/wcfi_bot.py"
_PA = "service/automations/wcfi_personal_ask.py"
_WST = "service/automations/wcfi_style.py"
SAMPLE_CHAT = (("out", "heyy thanks for subbing 🙈"), ("in", "hey gorgeous, just got off work, long day"))
SAMPLE_NOTE = ("Sample: a new fan with nothing on file, this two-line chat, no profile, no day log, "
               "no stickers. A real turn fills in his facts and the real chat.")
ORDER_NOTE = ("Jev picks the one question that flows from what he just said; on an ask turn the reply "
              "model gets only that line and it is the one marked as asked. With no pick (Jev said none "
              "or failed) the model gets every still-needed line and the first one in this order is "
              "marked. Asked twice and dodged, a question is dropped.")
OFFER_NOTE = ("No offers: the standard media at the standard price. Jev picks an offer: a tease bundle from its "
              "folders, topped up from the other offers' folders, at his price arm. Jev fails, says none_clear or "
              "is under the bar: the standard media (no standard media: the bundle led by the first offer). Too "
              "few tease items (under 10 photos or 2 videos, or under the set counts if lower): the standard media "
              "at the standard price, else no PPV. Bundle 0 + 0: up to 3 items from the picked offer's folders at "
              "the standard price. A held close is sent as held even if the settings changed; a send OF refuses "
              "for good, or that fails 3 times, ends the close.")
JEV_NOTE = ("One Jev call per fan turn, plus one on the draft when the consistency check is on and he did not "
            "ask about her (draft answer missing: the check runs). No Jev key or a Jev error: the fact extract "
            "runs on the last 8 messages while a fact is still unknown, no question is picked, no day line, and "
            "the think time uses the standard bucket.")


def _b(label: str, kind: str, source: str, doc: str | None = None, **body: Any) -> dict[str, Any]:
    return {"label": label, "kind": kind, "source": source, **({"doc": doc} if doc else {}), **body}


def _text(label: str, text: str, source: str, kind: str = "prompt", doc: str | None = None) -> dict[str, Any]:
    return _b(label, kind, source, doc, text=text)


def _list(label: str, items, source: str, doc: str | None = None) -> dict[str, Any]:
    return _b(label, "list", source, doc, items=[str(i) for i in items])


def _table(label: str, rows: list[list[Any]], source: str, doc: str | None = None) -> dict[str, Any]:
    return _b(label, "table", source, doc, rows=[[str(c) for c in r] for r in rows])


def _node(nid: str, title: str, group: str, summary: str, blocks: list[dict],
          flags: list[dict] | None = None) -> dict[str, Any]:
    return {"id": nid, "title": title, "group": group, "summary": summary, "flags": flags or [], "blocks": blocks}


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _flags(cfg) -> dict[str, dict[str, Any]]:
    s, d = cfg.settings, DEFAULTS
    on = [q.key for q in s.questions if q.on]
    closing = cfg.closing
    return {
        "max_fan_messages": {"key": "max_fan_messages", "label": f"Fan message cutoff {cfg.max_fan_messages}",
                             "default": wc._MAX_FAN_MESSAGES},
        "max_turns": {"key": "max_turns", "label": f"Max replies {s.max_turns}", "default": d.max_turns},
        "questions": {"key": "questions", "label": f"Questions {len(on)} on", "default": f"{len(d.questions)} on"},
        "style_variants": {"key": "style_variants", "label": f"Style variants {len(s.style_variants)}",
                           "default": f"{len(d.style_variants)} lines"},
        "breather_variants": {"key": "breather_variants", "label": f"Breathers {len(s.breather_variants)}",
                              "default": f"{len(d.breather_variants)} lines"},
        "reply_temperature": {"key": "reply_temperature", "label": f"Temperature {s.reply_temperature:g}",
                              "default": d.reply_temperature},
        "reply_max_chars": {"key": "reply_max_chars", "label": f"Max characters {s.reply_max_chars}",
                            "default": d.reply_max_chars},
        "history_tail": {"key": "history_tail", "label": f"History {s.history_tail} messages",
                         "default": d.history_tail},
        "closing_ppv": {"key": "closing_ppv", "label": "Closing PPV " + (
            f"${closing.price_cents / 100:g}, {len(closing.media_ids)} media" if closing else "off (no media)"),
            "default": "off"},
        "closing_offers": {"key": "closing_offers", "label": f"Offers {len(cfg.offers)}", "default": "none"},
        "closing_prices": {"key": "closing_prices", "label": "Prices " + (
            " / ".join(f"${c / 100:g}" for c in cfg.closing_prices) if cfg.closing_prices else "single"),
            "default": " / ".join(f"${p}" for p in wcfi_offers.DEFAULT_PRICES)},
        "bundle_photos": {"key": "bundle_photos", "label": "Bundle " + (
            wcfi_bundle.counts_line(*cfg.bundle_counts).removesuffix(" inside 👀") if sum(cfg.bundle_counts)
            else "off"), "default": wcfi_bundle.counts_line(
                wcfi_bundle.PHOTOS_DEFAULT, wcfi_bundle.VIDEOS_DEFAULT).removesuffix(" inside 👀")},
        "pace_on": {"key": "pace_on", "label": f"Reply timing {'on' if s.pace_on else 'off'}", "default": "on"},
        "read_wpm": {"key": "read_wpm", "label": f"Reads {s.read_wpm} wpm", "default": d.read_wpm},
        "think_s": {"key": "think_s", "label": "Think " + " / ".join(f"{lo:g}-{hi:g}" for lo, hi in s.think_s) + " s",
                    "default": " / ".join(f"{lo:g}-{hi:g}" for lo, hi in d.think_s) + " s"},
        "gifs_on": {"key": "gifs_on", "label": "GIFs " + _pct_label(s.gifs_on, s.gif_pct), "default": "on"},
        "gif_ladder": {"key": "gif_ladder", "label": "GIF ladder " + _ladder(s.gif_ladder) if s.gifs_on
                       else "GIF ladder off", "default": _ladder(d.gif_ladder)},
        "gif_only_pct": {"key": "gif_only_pct", "label": f"GIF-only {s.gif_only_pct}%" if s.gifs_on
                         else "GIF-only off", "default": f"{d.gif_only_pct}%"},
        "emojis_on": {"key": "emojis_on", "label": "Emojis " + _pct_label(s.emojis_on, s.emoji_pct),
                      "default": _pct_label(d.emojis_on, d.emoji_pct)},
        "rate_pic": {"key": "rate_pic", "label": "Rate his pic " + (
            "on" if cfg.rate_on else "off" if not s.rate_pic else "off (no closing PPV or no Qwen/Jev key)"),
            "default": "on"},
        "early_close": {"key": "early_close", "label": "Early close " + (
            f"from message {wcfi_early.window_start(cfg.max_fan_messages, s)}, tease {s.early_tease_turns}"
            if s.early_close else "off"), "default": f"on, {d.early_close_lead} before the cutoff, tease "
                                                       f"{d.early_tease_turns}"},
        "rate_after_exchanges": {"key": "rate_after_exchanges", "label": f"Ask after {s.rate_after_exchanges} turns",
                                 "default": d.rate_after_exchanges},
        "rate_discount_pct": {"key": "rate_discount_pct", "label": f"Discount {s.rate_discount_pct}%",
                              "default": f"{d.rate_discount_pct}%"},
        "rate_nopic_asks": {"key": "rate_nopic_asks", "label": (
            f"Discount anyway after {s.rate_nopic_asks} asks or {s.rate_nopic_wait_min} min quiet"
            if s.rate_nopic_asks else "No pic, no discount"),
            "default": f"{d.rate_nopic_asks} asks, {d.rate_nopic_wait_min} min"},
        "bot_max_fan_messages": {"key": "bot_max_fan_messages",
                                 "label": f"Bot stops chatting after his {_ordinal(s.bot_max_fan_messages)} message"
                                 if s.bot_max_fan_messages else "No bot chat after the discounts (asks and PPVs still go out)",
                                 "default": d.bot_max_fan_messages},
        "second_discount_when": {"key": "second_discount_when", "label": "2nd discount opens on " + _WHEN[
            s.second_discount_when], "default": _WHEN[d.second_discount_when]},
        "bot_opener_pct": {"key": "bot_opener_pct", "label": "Bot opener " + (
            f"{s.bot_opener_pct}% of new fans + fans who ask if they're talking to a bot"
            if wcfi_bot.bot_allowed(cfg)
            else "off (no Qwen/Jev key)" if not cfg.rate_keys
            else "off (persona or guardrail forbids admitting AI, or Jev had no answer)"), "default": f"{d.bot_opener_pct}%"},
        "bot_opener_lines": {"key": "bot_opener_lines", "label": f"Bot lines {len(s.bot_opener_lines)}",
                             "default": f"{len(d.bot_opener_lines)} lines"},
        "bot_rated_lines": {"key": "bot_rated_lines", "label": f"Rated-fan bot lines {len(s.bot_rated_lines)}"
                            if s.bot_rated_lines else "Rated-fan bot lines off",
                            "default": f"{len(d.bot_rated_lines)} lines"},
    }


_WHEN = {"any": "any message", "ask": "a price ask or bot question", "never": "nothing (off)"}


def _pct_label(on: bool, pct: int | None) -> str:
    return "off" if not on else "on" if pct is None else f"on, {pct}%"


def _ladder(steps) -> str:
    return " / ".join(f"{x:.2f}" for x in steps)


def _sample(cfg) -> tuple[Fan, Any]:
    f = Fan(account_id=cfg.account_id, fan_id=0)
    f.likes_boobs = f.likes_ass = False
    f.turn_counter = 0
    c = wc._Candidate(0)
    for d, body in SAMPLE_CHAT:
        c.messages.append((d, body))
        c.last_dir, c.last_body = d, body
    return f, c


def _reply_prompt(cfg, f: Fan, c) -> tuple[list[dict], list[str]]:
    lang = _language.resolve_language(cfg.account_lang, None)
    out = None
    for seed in range(64):
        out = wc._build_messages(
            cfg.persona, f, c, set(), cfg.settings.history_tail, style_on=cfg.style_on, nonnative_on=cfg.nonnative_on,
            painful_on=cfg.painful_on, lang=lang, clock=clock_line(cfg.clock_tz), sticker_mode="skip",
            day=_daylog.NO_DAY, v=cfg.voice_blocks, guardrail=cfg.guardrail, address=cfg.fan_address,
            settings=cfg.settings, rng=random.Random(seed))
        if out[1]:
            break
    return out


def _any_explicit(cfg) -> bool:
    return any(o.explicit for o in cfg.offers)


def _bundle_tiers(cfg) -> str:
    tease = " / ".join(wcfi_bundle.TEASE_TIERS)
    if not _any_explicit(cfg):
        return f"{tease} only"
    return f"{tease} from plain offers, every tier ({' / '.join(wcfi_bundle.ALL_TIERS)}) from offers marked explicit"


def nodes(cfg) -> list[dict[str, Any]]:
    s, fl = cfg.settings, _flags(cfg)
    f, c = _sample(cfg)
    (sys_msg, user_msg), _ = _reply_prompt(cfg, f, c)
    ext_sys, ext_user = wc._extract_messages(f, c, wc._EXTRACT_HISTORY_TAIL, cfg.persona)
    off = [q.key for q in s.questions if not q.on]
    lines = [s.line(k, city="<his city>", country="<his country>") for k in s.ask_order]
    ask_lines = [f"{k}: {line[2:]}" for k, line in zip(s.ask_order, lines)]
    closing = cfg.closing
    return [
        _node("fan_msg", "Fan message", "input",
              "Every tick the lane picks fans who spoke last and are still in it.",
              [_list("Skipped (first match wins)", [
                  "blacklist or skip list", "an Auto Funnel run owns him", "we spoke last",
                  "paused or a muted creator", "promo spam", "he bought content (graduates)"],
                  "service/automations/wcfi_decide.py:decide"),
               _list("Sample chat used for the prompts below",
                     [f"{'FAN' if d == 'in' else 'YOU'}: {b}" for d, b in SAMPLE_CHAT], "wcfi_rules.SAMPLE_CHAT"),
               _text("Sample", SAMPLE_NOTE, "wcfi_rules.SAMPLE_NOTE", kind="note")]),
        _node("jev", "Jev: new info, next question, reply kind", "decide",
              "One Jev call per fan turn: did he state a fact, which question to ask next, how hard the reply is.",
              [_list("Stated (one yes/no per fact)", [v["instructions"] for v in ij.STATED.values()],
                     f"{_IJ}:STATED", doc="NEW-115"),
               _list("Next question (pick one or none)",
                     [ij.NEXT_QUESTION["instructions"], *(f"{k}: {v}" for k, v in ij.NEXT_QUESTION["criteria"].items())],
                     f"{_IJ}:NEXT_QUESTION", doc="NEW-115"),
               _list("Reply kind (pick one)",
                     [ij.REPLY_KIND["instructions"], *(f"{k}: {v}" for k, v in ij.REPLY_KIND["criteria"].items())],
                     f"{_IJ}:REPLY_KIND", doc="NEW-177"),
               _list("Recent event (yes/no)",
                     [ij.STATED_RECENT["instructions"], *(f"{k}: {v}" for k, v in ij.STATED_RECENT["criteria"].items())],
                     f"{_IJ}:STATED_RECENT", doc="NEW-177"),
               _list("GIF (yes/no each, with GIFs on)", [ij.GIF_FITS["instructions"], ij.GIF_ALONE["instructions"]],
                     f"{_IJ}:GIF_QS", doc="NEW-179"),
               _list("GIF skip (yes/no each, with GIFs on; no GIF at "
                     f"{wc.GIF_UPSET_BAR:g}+ upset or {wc.GIF_SEXT_BAR:g}+ sexual)",
                     [v["instructions"] for v in ij.GIF_GUARDS.values()], f"{_IJ}:GIF_GUARDS", doc="NEW-195"),
               _table("Call", [["setting", "value"], ["model", ij.MODEL], ["timeout", f"{ij.TIMEOUT_S:g} s"],
                               ["extract gate", f"a stated score of {wc._GATE_MIN:g}+ on a fact we don't have"],
                               ["reads", "his new messages, her line before them, the 12 lines before"],
                               ["reply kind", "asked with reply timing or GIFs on"],
                               ["GIF", "asked only with GIFs on"],
                               ["recent event", "asked only while that question is on and nothing is known yet"]],
                      f"{_WC}:_ask_jev"),
               _text("Fallback", JEV_NOTE, f"{_WC}:_ask_jev", kind="note")],
              [fl["pace_on"], fl["gifs_on"]]),
        _node("extract", "Fact extract (LLM)", "llm",
              "Runs only when Jev says he stated a fact we don't have yet, on his new messages and her line before.",
              [_text("System", ext_sys["content"], f"{_WC}:_EXTRACT_SYSTEM", doc="OLD-CORE-44 · NEW-45"),
               _text("User (sample fan)", ext_user["content"], f"{_WC}:_extract_messages",
                     doc="OLD-CORE-45 · NEW-46"),
               _table("Call", [["setting", "value"], ["model", cfg.model], ["temperature", 0.2],
                               ["output", "JSON object"],
                               ["reads", "his new messages + her line before them (Jev down: last "
                                         f"{wc._EXTRACT_HISTORY_TAIL} messages)"],
                               ["skipped", "Jev saw no new fact from him and no fact she stated about herself; "
                                           "or every fact is known and Jev saw no fact of hers"]],
                      f"{_WC}:_extract_facts")]),
        _node("needed", "Questions still needed", "decide",
              "The questions that are on and not answered yet, in your order.",
              [_list("Ask lines, in order (priority hint)", ask_lines, f"{_WS}:QUESTION_WORDING",
                     doc="OLD-CORE-42"),
               _list("Off", off or ["(none)"], f"{_WS}:Settings.questions"),
               _text("Order", ORDER_NOTE, f"{_WC}:_primary_ask_target", kind="note")],
              [fl["questions"]]),
        _node("done", "Done?", "decide",
              "Before any reply: has the chat hit its cutoff, or is his info gathered?",
              [_table("Checks", [["check", "when", "then"],
                                 ["cutoff", f"he sent {cfg.max_fan_messages}+ messages and info is not gathered "
                                            "(checked before the extract)", "closing PPV, else stop"],
                                 ["early close", f"he asks for a pic/video from message "
                                                 f"{wcfi_early.window_start(cfg.max_fan_messages, s)} on "
                                                 f"(Jev wants_content on his new messages, p(true) ≥ "
                                                 f"{ws.THRESHOLDS[ws.CONTENT_BAR]:.2f}, checked first; an off-platform "
                                                 "line in them (contact, app, meetup) = no; no TypeSafe key, error, "
                                                 "timeout or WCFI_JEV_SIGNALS=0: off that turn)",
                                  f"tease {s.early_tease_turns} turn(s), then the closing PPV (reason early_ask)"],
                                 ["gathered", "no question line left after the extract", "closing PPV, then graduate"],
                                 ["max replies", f"we replied {s.max_turns}+ times", "closing PPV, then graduate"]],
                      f"{_WC}:_gather_done")],
              [fl["max_fan_messages"], fl["max_turns"], fl["early_close"]]),
        _node("offer_pick", "Jev: which offer + tease bundle", "decide",
              "At the close, one Jev call picks the offer he is most into; a tease bundle from its folders.",
              [_list("Offer (pick one or none_clear)",
                     [ij.OFFER_PICK["instructions"], *(f"{k}: {o.label} ({', '.join(o.refs)})" for k, o in
                                                       zip(ij.offer_keys([o.label for o in cfg.offers]), cfg.offers)),
                      f"none_clear: {ij.OFFER_PICK['none_clear']}"],
                     f"{_IJ}:OFFER_PICK", doc="NEW-178"),
               _table("Call", [["setting", "value"], ["model", ij.MODEL], ["timeout", f"{ij.TIMEOUT_S:g} s"],
                               ["bar", f"picked choice probability {ij.OFFER_MIN:g}+"],
                               ["reads", f"last {wc._OFFER_THREAD} chat lines, his fetishes, boobs / ass"],
                               ["bundle", f"{cfg.bundle_counts[0]} photos + {cfg.bundle_counts[1]} videos, "
                                          f"{_bundle_tiers(cfg)}, solo, not owned, never "
                                          "sent to him, one per duplicate group"],
                               ["price", "bundle: one of the price arms per fan (seeded by fan id), else the single "
                                         "price; any other close: the single price"]],
                      f"{_WC}:_closing_for"),
               _text("Bundle caption writer", wcfi_bundle.system(), f"{_WB}:RULES", doc="NEW-181"),
               *([_text("Bundle caption writer (explicit offer, explicit items picked)", wcfi_bundle.system(True),
                        f"{_WB}:RULES_EXPLICIT", doc="NEW-181")] if _any_explicit(cfg) else []),
               _list("Bundle caption layout", ["the offer's caption (else the standard one; topped up from "
                                               "other offers' folders: the standard one)",
                                               "counts line, e.g. " + wcfi_bundle.counts_line(25, 7),
                                               "2-3 writer lines as bullets; writer fails, a number or price, contact "
                                               "details, a banned word or, tease writer only, pics / vids or nudity: "
                                               + " / ".join(wcfi_bundle.FALLBACK_LINES)],
                     f"{_WB}:render"),
               _text("Fallback", OFFER_NOTE, f"{_WC}:_closing_for", kind="note")],
              [fl["closing_offers"], fl["closing_prices"], fl["bundle_photos"]]),
        _node("closing", "Closing PPV + graduate", "send",
              "One closing PPV, sent once, then your team takes over.",
              [_table("Closing PPV", [["setting", "value"],
                                      ["caption", closing.text if closing else "(no media: no PPV)"],
                                      ["price", f"${closing.price_cents / 100:g}" if closing else "-"],
                                      ["media", len(closing.media_ids) if closing else 0]],
                      f"{_WC}:_closing_ppv_of", doc="NEW-47"),
               _list("Graduate", ["skip list (reason info, or too_long at the cutoff with no PPV)",
                                  "nickname + notes pushed to OnlyFans", "Gen-Info profile queued"],
                     f"{_WC}:_graduate")],
              [fl["closing_ppv"]]),
        _node("rate", "Rate his pic", "decide",
              "After a sent closing PPV he stays: no buy → ask for a pic, rate it, resend the closing media "
              "at a discount, then graduate.",
              [_table("Step", [["when", "then"],
                               ["he bought the closing PPV, or no move for "
                                f"{int(wr.TTL.total_seconds() // 3600)} h", "graduate"],
                               [f"{s.rate_after_exchanges} of his turns after the PPV, no buy", "ask line, once"],
                               ["he asks for a lower price / discount after the PPV (one Jev call reads his words against "
                                "the PPV and its price, see Price objection; no TypeSafe key, error or "
                                "WCFI_JEV_SIGNALS=0: off), no rating, "
                                "no discount yet, before the ask line, Jev answered no to a bot question that turn "
                                "(no answer: no offer, no nudge)",
                                "the haggle offer instead of the ask line (it counts as the ask): his $ figure + "
                                "\"no 😂\" if under the PPV price, else \"lol no 😂\", then the dick-pic-for-% line "
                                "(the real % the discount PPV will give; it never costs more than that quote); needs the "
                                "pic screening keys; he buys before it lands: not sent; the first line lands: counts as "
                                "the ask"],
                               ["he asks for more content after the PPV (\"send me more\", \"send me more pics\", \"show me "
                                f"more\"; Jev wants_content, p(true) ≥ {ws.THRESHOLDS[ws.CONTENT_BAR]:.2f}; an off-platform "
                                "line in the same new messages (contact, app, meetup) = no; no TypeSafe "
                                "key, error, timeout or WCFI_JEV_SIGNALS=0: off), "
                                "same conditions as the haggle offer, no "
                                "haggle that turn (a haggle wins)",
                                "the content offer instead of the ask line, same lane: \"u want more? 😈\", then the "
                                "dick-pic-for-% line; counts as the ask"],
                               ["he has a rating already (bot opener or an earlier welcome)",
                                "never the ask line; a new photo is re-rated against the last one, no discount PPV, "
                                "then graduate"],
                               [f"rated and graduated, a new photo on his turn within "
                                f"{int(wr.TTL.total_seconds() // 3600)} h of the last rating",
                                "re-rated against the last one, no discount PPV, no ask (never past the blacklist)"],
                               ["his texts this turn hold a standalone 16 or 17 (\"im 16\", \"17\"; not \"17cm\", "
                                "\"$16\", \"16 bucks\", \"16:00\") or a younger age (\"im 15\", \"14 yo\"), in any of his "
                                "texts in the chat, or a saved age under 18; checked before every ask, offer or photo read",
                                f"no reply about it, paused {pr.FLAG_PAUSE.days} d, tagged '{pr.FLAG_TAG}', "
                                "nothing stored"],
                               ["a photo from him (asked or not)", "Qwen 235B reads it (description + fields), then "
                                "one Jev call buckets it"],
                               ["huge / big / nice / cute",
                                "written rating, then the discount PPV (first rating only), then graduate"],
                               ["unclear (Jev's top pick) but the read saw a penis (hard/soft, cut/uncut or length)",
                                "rated with the likeliest of huge / big / nice / cute "
                                f"({pr.FALLBACK} if Jev ranked none)"],
                               ["unclear (Jev's top pick), no penis in the read, first time, never rated",
                                "the clearer-pic line; only a newer photo counts"],
                               ["not a dick pic / someone else / unclear again or after a rating, or Qwen/Jev fails",
                                "normal reply, no rating"],
                               ["the rating repeats a prompt label, JSON or 8+ words of the description",
                                "dropped, no rating"],
                               ["it sent but the save failed", "the next tick resends nothing (send ledger) and saves "
                                "the same rating"],
                               [f"{s.rate_after_exchanges} more turns after an ask, no photo, fewer than "
                                f"{s.rate_nopic_asks} asks (haggle nudges count)", "the ask-again line"],
                               [f"he went quiet {s.rate_nopic_wait_min} min after our last message (close, ask), "
                                "no human reply since", "the ask, then the ask-again line, unprompted (at most 2)"],
                               [f"{s.rate_nopic_asks} asks with no photo (or quiet after the 2nd), no human reply, "
                                "not flagged / under 18", "the discount PPV anyway with the no-pic caption, then "
                                "graduate; a pic before it lands is rated instead"],
                               [f"{s.rate_after_exchanges} more turns after the ask, no photo, asks set to 0",
                                "graduate"]],
                      f"{_WR}:step"),
               _text("Ask line", s.rate_ask_line, f"{_WS}:RATE_ASK_LINE"),
               _table("Personal ask" + ("" if s.personal_ask_on else " (off)"),
                      [["his job or hobby matches", "scene"],
                       ["picked by", f"Jev Choice over these + none (kids, school, police, military, past or "
                        f"someone else's job), top p ≥ {wpa.SCENE_BAR:.2f}; no key, error or WCFI_JEV_SIGNALS=0: no "
                        "scene, the plain line"],
                       *([sid, line] for sid, line in wpa.SCENE_LINES.items()),
                       ["ask line (default only)", wpa.RATE_ASK], ["offer's last line", wpa.PIC_OFFER],
                       ["package ask's last line", wpa.PACKAGE_ASK], ["rated bot lines' last (default only)",
                                                                       wpa.PACKAGE_RATE]],
                      f"{_PA}:SCENE_LINES", doc="NEW-188"),
               _list("Haggle offer lines", list(HAGGLE_OFFER_LINES), f"{_WS}:HAGGLE_OFFER_LINES",
                     doc="NEW-183"),
               _table("Price reaction (Jev Choice" + ("" if ws.enabled() else ", off: WCFI_JEV_SIGNALS") + ")",
                      [["instructions", ws.QUESTIONS[ws.PRICE]["instructions"]],
                       *([k, v] for k, v in ws.QUESTIONS[ws.PRICE]["criteria"].items()),
                       ["state", "fan_new_messages, ppv, her_last_line, thread"],
                       ["asked when", "before the sweep, his turn has text, the PPV unpaid, and either no rate ask / "
                        "offer / discount yet (within " f"{int(wr.TTL.total_seconds() // 3600)} h of the close) or "
                        "exactly 1 discount with the 2nd still open (within that of the discount); one call per turn, "
                        "saved on the fan"],
                       ["counts as a price ask", f"p(wants_lower) ≥ {ws.THRESHOLDS[ws.PRICE_BAR]:.2f} and no bot "
                        "question that turn; no TypeSafe key, error, timeout or the switch off: off, no price ask"]],
                      "service/automations/wcfi_signals.py:QUESTIONS", doc="NEW-193"),
               _text("React first" + ("" if s.react_first_on else " (off)") + ": his text turn before an ask, offer, "
                     "re-ask or bot line gets one AI line first (own bubble), then the line as written; capped, "
                     "failed or empty → the line alone", wcfi_react.REACT,
                     "service/automations/wcfi_react.py:REACT", doc="NEW-191"),
               _text("PPV context (every AI turn after the close)", wcfi_react.CONTEXT_EXAMPLE,
                     "service/automations/wcfi_react.py:context", doc="NEW-192"),
               _list("Content offer lines", list(CONTENT_OFFER_LINES), f"{_WS}:CONTENT_OFFER_LINES",
                     doc="NEW-183"),
               _text("Clearer-pic line", s.rate_unclear_line, f"{_WS}:RATE_UNCLEAR_LINE"),
               _text("Ask-again line", s.rate_reask_line, f"{_WS}:RATE_REASK_LINE", doc="NEW-183"),
               _text("No-pic discount caption", s.rate_nopic_caption, f"{_WS}:RATE_NOPIC_CAPTION", doc="NEW-183"),
               _text("Qwen 235B read", pr.READ_PROMPT, f"{_PR}:READ_PROMPT", doc="NEW-185"),
               _list("Jev: rate the pic (pick one)",
                     [pr.RATE_PIC["instructions"], *(f"{k}: {v}" for k, v in pr.RATE_PIC["criteria"].items())],
                     f"{_PR}:RATE_PIC", doc="NEW-182"),
               _table("Jev call", [["setting", "value"], ["model", pr.JEV_MODEL],
                                   ["timeout", f"{pr.JEV_TIMEOUT_S:g} s"],
                                   ["reads", "the photo, Qwen's description, his words with it"]],
                      f"{_PR}:classify"),
               _table("Score", [["bucket", "score"], *([k, f"{v:g}/10"] for k, v in pr.SCORES.items())],
                      f"{_PR}:SCORES"),
               _text("Rating writer (system)", pr.RATE_SYSTEM, f"{_PR}:RATE_SYSTEM", doc="NEW-183"),
               _text("Rating writer (user)", pr.RATE_USER, f"{_PR}:RATE_USER"),
               _list("Rich style" + ("" if s.rich_rate_on else " (off)"),
                     ["OnlyFans only: the rating's score big blue bold, the discount caption's headline big blue "
                      "bold, \"N% off\" bold in offer lines",
                      "an emoji already in his last message from us or earlier in the same send is dropped"],
                     f"{_WST}:dress", doc="NEW-189"),
               _text("Re-rate writer (user, a pic after a rating)", pr.RERATE_USER, f"{_PR}:RERATE_USER",
                     doc="NEW-183"),
               _table("Discount PPV", [["setting", "value"],
                                       ["media", "the sent closing PPV (offer or tease bundle) as recorded"],
                                       ["price", f"its price {s.rate_discount_pct}% off (2nd: {s.rate_discount_pct}% off the 1st), never under "
                                                 f"${wr.PRICE_FLOOR_CENTS / 100:g}"],
                                       ["caption headline", s.rate_discount_headline + ("" if "{pct}" not in s.rate_discount_caption else " (left out: the caption has {pct})")],
                                       ["caption", s.rate_discount_caption]],
                      f"{_WR}:discount_offer"),
               _list("Saved", ["bucket, score, a short description and the read fields (est. length, girth, cut, "
                               "hard/soft, balls, pubes, stands out, photo quality) in our fan facts, fan drawer "
                               "\"Pic rating\" (never OnlyFans notes)",
                               f"one latest rating plus the last {pr.HISTORY_MAX} earlier ones, shared by both lanes",
                               "after the rated-fan bot lines: kind (package / dick) and the face read (visible, same "
                               "photo, expression, beard, hair); the age read is never saved"],
                     f"{_PR}:rating_patch")],
              [fl["rate_pic"], fl["rate_after_exchanges"], fl["rate_discount_pct"], fl["rate_nopic_asks"]]),
        _node("bot_opener", "Bot opener (\"im a bot\" + rate)", "send",
              "His first message gets either these lines as written, or the normal reply; split per fan to see which "
              "sells better. A fan who asks if he's talking to a bot / AI / real person gets them once, "
              "whatever the split.",
              [_table("Arm", [["when", "then"],
                              ["the lane's first reply to him, his first message, after our recorded welcome for "
                               "this subscription", f"{s.bot_opener_pct}% of fans "
                               "(seeded by fan id): the lines below; the rest: the normal reply"],
                              ["any turn where he asks if he's talking to a bot / AI / real person / automation "
                               f"(Jev asks_if_ai on his new messages, p(true) ≥ {ws.THRESHOLDS[ws.BOT_BAR]:.2f}; no "
                               "TypeSafe key, error, timeout or WCFI_JEV_SIGNALS=0: off, normal reply), the lines not "
                               "sent to him yet, welcome "
                               "lane still open, Qwen + Jev keys, and Jev answered that the persona and guardrail "
                               "do not forbid admitting AI",
                               "the lines below, whatever the %; saved with trigger \"asked\""],
                              ["Jev reads the persona or guardrail as forbidding admitting AI / automation, Jev "
                               "had no answer (error, bad answer or WCFI_JEV_SIGNALS=0), or no Qwen/Jev key",
                               "normal reply for all, no bot opener (each blocked fan logged with the reason)"],
                              ["he has a rating already and asks if he's talking to a bot", "the rated-fan lines "
                               "below once (none set: normal reply); saved with trigger \"asked_rated\", lane open "
                               f"{int(wr.TTL.total_seconds() // 3600)} h from his ask"],
                              ["2nd discount opens on nothing (off)", "no package ask and no 2nd discount PPV; a "
                               "bot question still gets the rated-fan lines"]
                              if s.second_discount_when == "never" else
                              ["he has a rating and exactly 1 discount PPV, the 2nd one still open, and "
                               + {"any": "sends any text, no human reply since the close (no TypeSafe key, Jev error or "
                                         "WCFI_JEV_SIGNALS=0: off; a bot question that turn takes the rated-fan lines "
                                         "when set)",
                                  "ask": "asks for another discount / a cheaper price (the Price objection Jev call in "
                                         "Rate his pic; no TypeSafe key, error or WCFI_JEV_SIGNALS=0: off; a bot "
                                         "question that turn takes the rated-fan lines)"}[s.second_discount_when]
                               + ", Qwen/Jev keys set, even if the persona forbids AI",
                               "the package ask lines below once ({pct} = the 2nd discount PPV's real %), same lane "
                               "as the rated-fan lines; its package rating sends that PPV (max 2 ever); a photo "
                               "that turn is screened and re-rated first, no ask"],
                              [f"no photo {s.rate_after_exchanges} turns after the package ask (or quiet "
                               f"{s.rate_nopic_wait_min} min), fewer than {s.rate_nopic_asks} asks (the face re-ask "
                               "counts), no human reply, not flagged / under 18", "the ask-again line"],
                              [f"{s.rate_nopic_asks} package asks with no photo", "the 2nd discount PPV anyway with "
                               "the no-pic caption; a pic before it lands is rated instead"],
                              ["a photo after the rated-fan lines", "face + dick in one photo, clearly adult: re-rated "
                               "against the last rating plus one line about his face (expression, beard, hair only), "
                               "no discount; dick only: re-rated; face only: one face line then the last rated-fan "
                               "line asking for the same pic with his dick in it too (default or personalized line), "
                               "once (a second face-only closes the lane); the default no-pic PPV after it says it "
                               "still wants the whole package"],
                              ["any photo read as maybe under 18 (looks_adult no; unsure with a face; \"a child\" "
                               "in the read), any lane", "paused + flagged before anything is saved"],
                              ["the lines did not all land", "next turn sends them again under the same send-op keys"],
                              ["a photo from him after the last line landed", "the Rate his pic read + Jev call, then the "
                               "rating; not a dick pic: normal reply; unclear with no penis in the read: the "
                               "clearer-pic line once (never once rated); a 16 or 17 in his texts: paused + flagged"],
                              ["another photo after the rating", "re-rated against the last one, no ask, no PPV"],
                              ["no photo", "normal welcome chat, then the closing PPV"],
                              ["rated here", "the rate step after the closing PPV never asks; a new photo there is "
                               "re-rated, no discount PPV"]],
                      f"{_WT}:pick"),
               _list("Lines (one bubble each, sent as written: no rewrite, typos or emoji strip)",
                     s.bot_opener_lines, f"{_WS}:BOT_OPENER_LINES", doc="NEW-184"),
               _list("Rated-fan lines (a rated fan who asks if he's talking to a bot; empty = off)",
                     s.bot_rated_lines or ["(off)"], f"{_WS}:BOT_RATED_LINES", doc="NEW-184"),
               _list("Package ask lines (a fan with 1 discount asks for another / cheaper)",
                     DISCOUNT_ASK_LINES, f"{_WS}:DISCOUNT_ASK_LINES", doc="NEW-184"),
               _text("Face line writer (system, face-only photo)", pr.FACE_SYSTEM, f"{_PR}:FACE_SYSTEM",
                     doc="NEW-183"),
               _text("Face line writer (user)", pr.FACE_USER, f"{_PR}:FACE_USER", doc="NEW-183"),
               _text("Package re-rate (added to the re-rate user prompt)", pr.PACKAGE_USER, f"{_PR}:PACKAGE_USER",
                     doc="NEW-183"),
               _text("Reply writer line on later turns (bot arm)", wcfi_bot.JOKE_LINE, f"{_WT}:JOKE_LINE",
                     doc="NEW-184"),
               _list("Saved", ["arm + time in fan_state `_welcome_opener` before the send, delivery time + message "
                               "ids once it lands (both arms), the rating there too; results card compares delivered "
                               "arms (fans who asked counted apart), pics = a photo from him after the opener landed"], f"{_WT}:assign")],
              [fl["bot_opener_pct"], fl["bot_opener_lines"], fl["bot_rated_lines"], fl["second_discount_when"],
               fl["bot_max_fan_messages"]]),
        _node("goal", "Goal slot", "decide",
              "Picks this message's goal: ask one question, take a breather, answer him, or just chat.",
              [_table("Pick", [["when", "goal"],
                               ["no question line left", "just chat"],
                               ["asked 3 turns in a row", "breather"],
                               ["he just asked something", "answer him"],
                               ["last turn was a breather", "ask"],
                               ["his message is 3 words or less", "ask 40%, else breather"],
                               ["else", "breather 55% with 2 or fewer questions left, else 33%"]],
                      f"{_WC}:_build_messages", doc="OLD-CORE-39"),
               _text("Ask (every line shown; a turn gets only the still-needed ones)",
                     wc.ASK_HEAD + "\n".join(lines), f"{_WC}:ASK_HEAD", doc="OLD-CORE-42"),
               _list("Breathers (one picked at random)", s.breather_variants, f"{_WS}:BREATHER_VARIANTS",
                     doc="OLD-CORE-39 · NEW-41"),
               _text("Answer him", wc.ANSWER_HIM, f"{_WC}:ANSWER_HIM"),
               _text("Just chat", wc.KNOW_ENOUGH, f"{_WC}:KNOW_ENOUGH")],
              [fl["questions"], fl["breather_variants"]]),
        _node("reply", "Reply (LLM)", "llm",
              "Writes her next message from the persona, the goal, one style line and the chat.",
              [_text("System (sample fan, ask turn)", sys_msg["content"], f"{_WC}:_build_messages",
                     doc="OLD-CORE-36 · NEW-44"),
               _text("User (sample fan)", user_msg["content"], f"{_WC}:_build_messages", doc="OLD-CORE-37"),
               _list("Style variants (one picked at random)", s.style_variants, f"{_WS}:STYLE_VARIANTS",
                     doc="OLD-CORE-38 · NEW-40"),
               _table("Call", [["setting", "value"], ["model", cfg.model], ["temperature", f"{s.reply_temperature:g}"],
                               ["history", f"last {s.history_tail} messages"]],
                      f"{_WC}:_turn_generate", doc="OLD-CORE-46"),
               _list("GIF cadence (with GIFs on)", [
                   f"GIF #n goes out when Jev's GIF fit reaches step n of {_ladder(s.gif_ladder)}; "
                   "that reply MUST end with a STICKER line; no tag from the writer → "
                   f"{cat_stickers.FALLBACK_TAG}; no GIFs after the last step",
                   f"from GIF #2: {s.gif_only_pct}% of them are the GIF alone, no text, only when "
                   "neither of you asked a question this turn",
                   "never on: a rating step, the closing PPV, Jev sensitive, "
                   "him upset or mid-sext"], f"{_WC}:_turn_gif_mode")],
              [fl["style_variants"], fl["reply_temperature"], fl["history_tail"],
               fl["gif_ladder"], fl["gif_only_pct"]]),
        _node("chain", "Reply chain", "write",
              "Every model reply goes through the one shared chain before he sees it.",
              [_list("Shared chain, in order", [
                  "finalize_draft: leak guard, consistency check, emoji strip",
                  f"_reply_shape.shape_parts: bubbles (max {s.reply_max_chars} characters), banned words, "
                  "echo drop, spacing, name protect",
                  "apply_typo_throttle: thumb typos + *fix",
                  "hold_with_typing: typing hold before each bubble"], f"{_WC}:_turn_shape"),
               _text("Docs", "Stages, order and gaps: docs/prompts/post-processing.md.", f"{_WC}:_turn_shape",
                     kind="note")],
              [fl["reply_max_chars"], fl["emojis_on"]]),
        _node("pace", "Reply timing", "send",
              "Seen at once, then a quiet read + think wait before the first bubble, then typing per bubble.",
              [_table("Before the first bubble", [["step", "time"],
                                                  ["read", f"his new words at {s.read_wpm} wpm, up to "
                                                           f"{wp.READ_MAX_S:g} s"],
                                                  *([f"think: {k}", f"{lo:g} to {hi:g} s"] for k, (lo, hi)
                                                    in s.think.items()),
                                                  ["minus", "time already spent on Jev, the extract and the reply"],
                                                  ["cap", f"wait + first bubble's typing under {wp.CEIL_S:g} s"]],
                      f"{_WP}:plan"),
               _list("Each bubble", ["typing indicator for its words at the account's typing speed",
                                     "he wrote again before a bubble: the rest is not sent and his new "
                                     "message gets a fresh turn"], f"{_WC}:_turn_send_bubbles")],
              [fl["pace_on"], fl["read_wpm"], fl["think_s"]]),
        _node("send", "Send + bookkeeping", "send",
              "Sends the bubbles and records what was asked.",
              [_list("After the send", ["the offered question is marked asked (Jev's pick, else the first in "
                                        "your order)",
                                        "reply count +1 (max replies), counted when the first bubble goes",
                                        "profile refresh queued when stale",
                                        "chat marked read when the turn starts, before the reply is written"],
                     f"{_WC}:_turn_bookkeep")],
              [fl["max_turns"]]),
    ]


def edges() -> list[dict[str, str]]:
    e = [("fan_msg", "jev", "his turn"), ("fan_msg", "offer_pick", "cutoff"),
         ("done", "bot_opener", "first reply"), ("bot_opener", "pace", "bot lines"),
         ("bot_opener", "rate", "his pic"),
         ("jev", "extract", "new fact"), ("jev", "goal", "next question"), ("jev", "pace", "reply kind"),
         ("extract", "needed", "facts"), ("needed", "done", "still needed"),
         ("done", "offer_pick", "gathered · max replies"), ("offer_pick", "closing", "offer or standard"),
         ("done", "goal", "keep chatting"),
         ("closing", "rate", "PPV sent, rate on"), ("rate", "chain", "rating"), ("rate", "goal", "normal reply"),
         ("goal", "reply", "goal line"), ("reply", "chain", "text"), ("chain", "pace", "bubbles"),
         ("pace", "send", "after the wait"), ("send", "fan_msg", "his next message")]
    return [{"from": a, "to": b, "label": lbl} for a, b, lbl in e]


def rules(cfg) -> dict[str, Any]:
    return {"mode": "welcome", "versions": {"model": cfg.model, "settings": "saved"},
            "nodes": nodes(cfg), "edges": edges(), "settings": cfg.settings.to_json()}
