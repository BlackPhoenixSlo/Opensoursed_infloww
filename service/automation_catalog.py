from __future__ import annotations

import copy
from typing import Any

from automation_registry import load_automation_plugins, registered_kinds
from automations import _customs, wcfi_settings

_CATALOG: dict[str, dict[str, Any]] = {
    "welcome_chatter_for_info": {
        "label": "Get to know fans (AI info-gather)", "recurring": True, "surface": "rules",
        "cadence_default_s": 60,
        "summary": "Opens and continues conversations to learn about a fan and "
                   "build his profile (one gentle question at a time; feeds "
                   "Generate fan profiles). It never pitches. When the chat ends "
                   "— his info is gathered or he hits the message cutoff, "
                   "whichever comes first — it can send ONE closing PPV (the "
                   "caption and price below, the media you pick), then your team "
                   "takes over. Leave media empty to just stop when the chat ends.",
        "example": "every 60s · limit 200 · max_replies 25",
        "knobs": [
            {"key": "limit", "type": "int", "min": 1, "hint": "Chats scanned per tick"},
            {"key": "max_replies", "type": "int", "min": 1, "hint": "Max replies sent per tick"},
            {"key": "model", "type": "str", "hint": "LLM override (else account default)"},
            {"key": "dry_run", "type": "bool", "hint": "generate but don't send"},
            {"key": "force_ids", "type": "ids", "hint": "[fan_id,…] target specific fans (bypasses gates)"},
            {"key": "only_fan_ids", "type": "ids", "hint": "[fan_id,…] scope the sweep to these fans (gates still apply)"},
            {"key": "max_fan_messages", "type": "int", "min": 3, "max": 100, "default": 10,
             "hint": "Message cutoff: stop after this many fan messages if his info is still not gathered"},
            {"key": "closing_ppv_media_ids", "type": "ids", "widget": "vault_media",
             "hint": "Closing PPV media from the vault. Leave media empty to just stop when the chat ends."},
            {"key": "closing_ppv_text", "type": "str", "prefill": True,
             "default": "loved getting to know u 🙈 made u a lil something, open it when ur alone 😘",
             "hint": "Closing PPV caption, sent word-for-word as his last message from this chat"},
            {"key": "closing_ppv_price_cents", "type": "int", "min": 300, "max": 20_000,
             "default": 1000, "prefill": True,
             "hint": "Closing PPV price in cents, $3-$200 (1000 = $10)"},
            {"key": "closing_offers", "type": "json",
             "hint": "Up to 6 closing offers [{label, refs: [vf:<id>|of:<id>, ...], caption, explicit}]: at the "
                     "close Jev picks the one he is most into and sends a tease bundle from its folders (topped up "
                     "from the other offers'); explicit: true = that offer's folders give all tiers, not only "
                     "sfw / suggestive; too few photos for a bundle: 3 items from the picked offer at the price "
                     "above, then the media above (none saved: the next offer with items), else no closing PPV"},
            {"key": "closing_all_folders", "type": "bool", "default": False, "nullable": False,
             "hint": "All folders: a short tease bundle tops up from the whole vault (sfw / suggestive) after the "
                     "offers' folders; no offers listed: the 6 folders with the most tease items become the offers"},
            {"key": "closing_prices", "type": "json", "default": [95, 145],
             "hint": "Bundle price arms in whole dollars, default [95, 145]: each fan gets one at random "
                     "([] = the price above)"},
            {"key": "bundle_photos", "type": "int", "min": 0, "max": 40, "default": 25,
             "hint": "Photos in the closing tease bundle (sfw / suggestive only)"},
            {"key": "bundle_videos", "type": "int", "min": 0, "max": 10, "default": 7,
             "hint": "Videos in the closing tease bundle, added when the folders have them; photos + videos "
                     "at most 40, both 0 = no bundle"},
            {"key": "tuning", "type": "json", "default": wcfi_settings.DEFAULTS.to_json(),
             "limits": wcfi_settings.limits_json(),
             "hint": "Welcome chat settings: questions, style and breather lines, reply limits"},
        ],
    },
    "autoreply": {
        "label": "Auto-reply (reply when the team is slow)", "recurring": True, "surface": "rules",
        "cadence_default_s": 180,
        "summary": "Continue the chat with a known low-spend fan when nobody answered his message in time. Never-PPV, no info-gather. Gates (silence window, spend caps, info-complete) live on the Auto-reply page (/growth/auto-reply).",
        "example": "every 3m · limit 200 · max_sends 25",
        "knobs": [
            {"key": "limit", "type": "int", "min": 1, "default": 200, "hint": "candidate sweep ceiling per tick"},
            {"key": "max_sends", "type": "int", "min": 1, "default": 25, "hint": "replies sent per tick"},
            {"key": "model", "type": "str", "hint": "LLM override (else account default)"},
            {"key": "dry_run", "type": "bool", "hint": "generate but don't send"},
            {"key": "only_fan_ids", "type": "ids", "hint": "[fan_id,…] scope the sweep to these fans (gates still apply)"},
        ],
    },
    # surface internal on purpose (raw-JSON only), but catalogued so knobs are TYPED at save: untyped, money_gate "false" saved as a truthy string and left the gate on.
    "auto_follow": {
        "label": "Auto-follow", "recurring": True, "surface": "internal",
        "cadence_default_s": 14400,
        "summary": "Notification-only nudge: follow / re-follow fans so OF pushes "
                   "a 'started following you'. Never sends a DM.",
        "example": "every 4h · action follow · daily_cap 30 · dry_run off",
        "knobs": [
            # The only action; the engine skips any other and never defaults to follow, which can buy a priced profile.
            {"key": "action", "type": "str", "default": "follow", "enum": ["follow"],
             "hint": "the nudge to fire (follow is the only one)"},
            {"key": "daily_cap", "type": "int", "min": 0, "max": 1000, "default": 50,
             "hint": "max notifications this RUN (0 = the operator's stop switch)"},
            {"key": "dry_run", "type": "bool", "default": True,
             "hint": "plan only, no OF mutation — the preview runs the gate too"},
            {"key": "money_gate", "type": "bool", "default": True,
             "hint": "⚠️ MONEY: price-check before following. "
                     "FALSE follows blind and BUYS every priced profile in the "
                     "pool (~3% of a stored audience, ≈$177 per 711 fans)"},
            {"key": "min_days_between_pings", "type": "int", "min": 1, "max": 365, "default": 14,
             "hint": "per-fan notification cooldown in days — one shared ledger, "
                     "and the backfill pool's only progress marker"},
            {"key": "targets", "type": "json",
             "hint": '{"source": "all_stored"|"expired"|"recent_active"|"smart_list"|"fan_ids"} '
                     "or a list of those"},
        ],
    },
    "smart_list_sync": {
        "label": "Smart list sync", "recurring": True, "surface": "internal",
        "cadence_default_s": 1800,
        "summary": "Mirrors every active Smart List into its OnlyFans list "
                   "(full crawl, diff, paced writes under a per-run budget). "
                   "Created by Growth → Smart Lists → Sync to OnlyFans.",
        "example": "every 30m · list membership only, never a message",
        "knobs": [],
    },
    "auto_mute_never_buyers": {
        "label": "Auto-mute never-buyers", "recurring": True, "surface": "internal",
        "cadence_default_s": 21600,
        "summary": "OnlyFans-mutes fans sent many manual PPVs who never bought or tipped, "
                   "unmutes them once they buy, never re-mutes a fan a chatter unmuted. "
                   "Settings → Messaging.",
        "example": "every 6h · 50 manual PPVs, 0 bought, $0 spent · ≤20 mutes per run",
        "knobs": [],
    },
    "send_welcome": {
        "label": "Welcome new subscribers", "recurring": True, "surface": "brain",
        "summary": "Send a generated welcome to fans who haven't been welcomed.",
        "example": "every 60s · limit 30 · max_welcomes 25 · with image",
        "knobs": [
            {"key": "limit", "type": "int", "min": 1, "default": 30, "hint": "fans scanned per tick"},
            {"key": "max_welcomes", "type": "int", "min": 1, "default": 25, "hint": "cap sends per tick"},
            {"key": "with_image", "type": "bool", "default": True, "hint": "attach the time-of-day welcome image"},
            {"key": "time_only", "type": "bool", "default": True, "hint": "2nd bubble says only the day/time + location (no activity)"},
            {"key": "skip_time_bubble", "type": "bool", "default": False, "hint": "drop the 2nd bubble entirely — greeting, then the question, then the GIF (outranks time_only and any pinned line)"},
            {"key": "human_pace", "type": "bool", "default": True, "hint": "pace the burst like a person (quiet gaps before the bubbles) and welcome several fans at once — a UI 'send test' is exempt and stays instant"},
            {"key": "stop_on_reply", "type": "bool", "default": True, "hint": "stop the welcome as soon as he replies — she finishes the bubble she's typing, and the chat engine answers him instead"},
            {"key": "follow_back", "type": "bool", "default": True, "hint": "follow each new sub back in the same tick — OF pushes them a 'started following you' on top of the welcome"},
            {"key": "follow_back_gate", "type": "bool", "default": True, "hint": "⚠️ MONEY: price-check each fan before following back and SKIP the ones who charge. ON by default (costs +1 read per sub); OFF follows blind, so a new sub who is themself a PAID creator charges you their price"},
            {"key": "message", "type": "json", "hint": "your own welcome, sent as ONE message instead of the whole burst (no image, question or GIF): \"text\", or [\"text\",…] variants, one picked per fan; {name} = the fan's name (blank = the generated burst)"},
            {"key": "question", "type": "str", "default": "what's yours?", "hint": "3rd bubble: this exact question, sent word-for-word (blank = off)"},
            {"key": "gif_id", "type": "str", "hint": "4th bubble: giphy id of a GIF sent after the question (blank = off)"},
            {"key": "dry_run", "type": "bool", "hint": "generate but don't send"},
            {"key": "follow_ups", "type": "json", "hint": '[{"text": "…", "delay_minutes": 30},…] sent after the welcome, each that long after the last; any reply from the fan ends them'},
            {"key": "after_of_welcome", "type": "bool", "default": False, "hint": "OnlyFans' own welcome is message 1: while it is on, send no welcome, only the follow-ups"},
        ],
    },
    "send_followup": {
        "label": "Follow up quiet fans", "recurring": True, "surface": "rules",
        "cadence_default_s": 3600,
        "summary": "Re-engage fans who went silent after a prior message.",
        "example": "every 1h · with_image on · limit 100",
        "knobs": [
            {"key": "limit", "type": "int", "min": 1, "hint": "fans scanned per tick"},
            {"key": "with_image", "type": "bool", "default": True, "hint": "attach an image"},
            {"key": "step_hours", "type": "json", "hint": "[h1,h2,…] override per-step silence thresholds (hours); must be under 168 — the drip stops at a week of silence"},
            {"key": "exclude_replied_hours", "type": "int", "min": 0, "default": 12, "hint": "contact guard: hold a due step while ANY automation/chatter touched the fan in the last N hours (0 = off)"},
            {"key": "model", "type": "str", "hint": "LLM override"},
            {"key": "dry_run", "type": "bool", "hint": "generate but don't send"},
        ],
    },
    "gen_info": {
        "label": "Generate fan profiles", "recurring": True, "surface": "rules",
        "cadence_default_s": 86400,
        "summary": "Build/refresh fan profiles from chat history via the LLM; writes the OF nickname + Fan notes.",
        "example": "daily · limit 200",
        "knobs": [
            {"key": "limit", "type": "int", "min": 1, "default": 200, "hint": "fans per tick"},
            {"key": "model", "type": "str", "hint": "LLM override"},
            {"key": "force_ids", "type": "ids", "hint": "[fan_id,…] re-profile specific fans"},
            {"key": "refill_ids", "type": "ids", "hint": "[fan_id,…] refresh just these (still gated by staleness)"},
            {"key": "lazy_profiling", "type": "bool", "default": True, "hint": "Lazy profiling: free fans once after 2 days of chatting; payers until named (max 3 tries), then at most weekly on 50+ new messages"},
        ],
    },
    "apply_profiles": {
        "label": "Apply profiles (nick + notes)", "recurring": True, "surface": "rules",
        "cadence_default_s": 3600,
        "summary": "Materialise generated nickname + sticky note onto fans; optionally push to OF.",
        "example": "every 1h · limit 200 · push_to_of on",
        "knobs": [
            {"key": "limit", "type": "int", "min": 1, "hint": "fans swept per tick"},
            {"key": "force_ids", "type": "ids", "hint": "[fan_id,…] bypass the 24h cooldown"},
            {"key": "push_to_of", "type": "bool", "hint": "write nickname + note onto OnlyFans (not just our DB)"},
        ],
    },
    "customs_watch": {
        "label": "Customs owed (tip → voice note)", "recurring": True, "surface": "rules",
        "cadence_default_s": 900,
        "summary": ("Tag fans who tipped for a custom and haven't got it yet, and "
                    "stop the AI selling to them until it ships."),
        "example": f"every 15 min · min_cents {_customs.MIN_CENTS} · lookback 72h",
        "knobs": [
            # What a big DM tip means is per-account; default is the engine's own fallback floor, imported so they can't drift apart.
            {"key": "min_cents", "type": "int", "min": 1, "default": _customs.MIN_CENTS,
             "hint": ("cents — a tip BURST totalling at least this counts as a custom "
                      f"order (${_customs.MIN_CENTS // 100} = {_customs.MIN_CENTS}). "
                      f"On an account that SELLS customs keep it ≤ {_customs.ASK_MIN_CENTS} "
                      f"(${_customs.ASK_MIN_CENTS // 100}, the bottom of the quoted band) "
                      "or a fan can pay the quoted price and never be marked — the "
                      "watch warns every run while that holds")},
            {"key": "lookback_hours", "type": "int", "min": 1, "default": 72,
             "hint": "how far back to scan for tips; keep short so switching on doesn't mark old ones"},
            {"key": "limit", "type": "int", "min": 1,
             "hint": ("tips scanned per tick — EVERY settled DM tip counts "
                      "(sub-floor burst halves too), so a tip-heavy account "
                      "covers fewer hours per tick than the number suggests")},
            {"key": "only_fan_ids", "type": "ids", "hint": "[fan_id,…] restrict to these fans"},
            {"key": "dry_run", "type": "bool", "hint": "report what it would mark, write nothing"},
        ],
    },
    "scrape_chats": {
        "label": "Backfill chat history", "recurring": True, "surface": "rules",
        "cadence_default_s": 86400, "group": "advanced",
        "summary": "Fill message/chat gaps from OF (complements the WS pump).",
        "example": "daily · limit 50 · max_pages 40",
        "knobs": [
            {"key": "fan_ids", "type": "ids", "hint": "[fan_id,…] limit to these chats"},
            {"key": "limit", "type": "int", "min": 1, "default": 50, "hint": "Chats to backfill per run"},
            {"key": "max_pages", "type": "int", "min": 1, "default": 40, "hint": "History pages pulled per chat"},
        ],
    },
    "scrape_fan": {
        "label": "Backfill one chat (internal)", "recurring": False, "surface": "internal",
        "summary": "Internal one-shot: scrape_chats for one fan (a blast reply, a deferred chat's open, a gen_info pick). Runs beside the sweep, not behind it. Not scheduled directly.",
        "example": "internal · fan_ids set by the trigger",
        "knobs": [
            {"key": "fan_ids", "type": "ids", "hint": "[fan_id] the chat to scrape (set by the trigger)"},
        ],
    },
    "process_old_fans": {
        "label": "Onboard pre-AI fans", "recurring": False, "surface": "rules",
        "group": "advanced",
        "summary": "Flag old fans out of the AI chatter, then profile + apply them.",
        "example": "one-shot · fan_ids [..] · flag_only off",
        "knobs": [
            {"key": "fan_ids", "type": "ids", "hint": "[fan_id,…] the old-fan batch"},
            {"key": "usernames", "type": "json", "hint": '["@user",…] resolved via of_username'},
            {"key": "recent_limit", "type": "int", "min": 1, "hint": "no fan_ids/usernames → take the N most-recent fans"},
            {"key": "recent_by", "type": "str", "enum": ["subscribed", "messaged"],
             "hint": "order the recent_limit fallback: subscribed | messaged"},
            {"key": "flag_only", "type": "bool", "hint": "--no-scrape: only flip flags"},
            {"key": "reprocess", "type": "bool", "hint": "re-run already-onboarded fans"},
            {"key": "push_to_of", "type": "bool", "hint": "also write nicknames + notes onto OnlyFans"},
            {"key": "limit", "type": "int", "min": 1, "hint": "cap batch size (forwarded to gen_info + apply_profiles)"},
            {"key": "model", "type": "str", "hint": "LLM override forwarded to gen_info"},
        ],
    },
    "send_mass_message": {
        "label": "Mass message", "recurring": False, "surface": "ready_made",
        "summary": "Send one message to an audience. Usually driven from the composer.",
        "example": "one-shot · text + media · price 0 (free) · → list ids",
        "composer": "mass_message",
        "knobs": [
            {"key": "text", "type": "str", "hint": "message body"},
            {"key": "price", "type": "int", "min": 0, "hint": "PPV price (cents); 0 = free"},
            {"key": "list_ids", "type": "json", "hint": "audience OF list ids"},
        ],
    },
    # The reply-walker: funnel steps advance only while an enabled rule of this kind polls; blank mass_run_id walks every active funnel broadcast.
    "reply_mass_funnel": {
        "label": "Walk mass-funnel replies", "recurring": True, "surface": "rules",
        "cadence_default_s": 120, "group": "advanced",
        "summary": "Poll fans who replied to a funnel broadcast and advance them "
                   "through the funnel's reply / PPV steps. Funnels need this enabled "
                   "to move past the opener. Leave mass_run_id blank to walk every "
                   "active funnel broadcast.",
        "example": "every 2m · all active funnels · max_chats 40",
        "knobs": [
            {"key": "mass_run_id", "type": "int", "min": 1, "hint": "limit to ONE mass run (blank = all active funnel broadcasts)"},
            {"key": "max_chats", "type": "int", "min": 1, "default": 40, "hint": "max fans advanced per tick"},
            {"key": "model", "type": "str", "hint": "LLM override"},
            {"key": "dry_run", "type": "bool", "hint": "generate but don't send"},
        ],
    },
    "unsend_messages": {
        "label": "Unsend messages", "recurring": False, "surface": "ready_made",
        "summary": "Unsend targeted messages or sweep per-policy.",
        "example": 'one-shot · policy {"mass_text_hours": 4}',
        "knobs": [
            {"key": "targets", "type": "json", "hint": "[{message_id, fan_id}|{queue_id, mass_run_id}|{post_id}|{story_id}]"},
            {"key": "policy", "type": "json", "hint": '{"text_hours": N} sweep window'},
        ],
    },
    "auto_posts": {
        "label": "Auto posts (self-cleaning feed)", "recurring": False, "surface": "ready_made",
        "summary": "Post a list of ready posts one by one; each optionally auto-deletes after N hours.",
        "example": "one-shot · posts [..] · hours_to_live 24 · resend_count 0",
        "composer": "premade",
        "knobs": [
            {"key": "posts", "type": "json",
             "hint": '[{text|texts:[..], media_files:[id]|media_folder_id, media_count, price, hours_to_live, delay_minutes}] — random text+image(s) per fire'},
            {"key": "resend_after_hours", "type": "int", "min": 1, "hint": "re-post the whole list this long after it finishes"},
            {"key": "resend_count", "type": "int", "min": 0, "hint": "extra full cycles (0 = post the list once)"},
            {"key": "dry_run", "type": "bool", "hint": "plan only — no post, no delete"},
        ],
    },
    "auto_stories": {
        "label": "Auto stories (from a vault folder)", "recurring": True, "surface": "settings",
        "summary": "On a schedule, post random photos from a vault folder as stories, auto-deleting each after N hours.",
        "example": "daily · folder_id 99 · per_run 1 · hours_to_live 24",
        "knobs": [
            {"key": "folder_id", "type": "int", "min": 1, "hint": "vault folder/list id to pull photos from"},
            {"key": "per_run", "type": "int", "min": 1, "default": 1, "hint": "stories to post per trigger"},
            {"key": "hours_to_live", "type": "int", "min": 0, "hint": "auto-delete each story after N hours (0 = keep)"},
            {"key": "watermark_text", "type": "str", "hint": "optional watermark stamped on re-upload"},
            {"key": "dry_run", "type": "bool", "hint": "resolve picks, post nothing"},
        ],
    },
    "nudge_online": {
        "label": "Nudge online (message a fan when they come online)", "recurring": True, "surface": "ready_made",
        "summary": "Every ~60s, detect fans who just came online and send a personalized nudge after a short delay. Rich config (delays, caps, quiet hours, tease pools) lives in the Settings → Nudge online tab.",
        "example": "every 60s · limit 200 · with_image on",
        "knobs": [
            {"key": "limit", "type": "int", "min": 1, "default": 200, "hint": "online fans to scan per tick"},
            {"key": "with_image", "type": "bool", "default": True, "hint": "attach the per-slot image"},
        ],
    },
    "nudge_online_fire": {
        "label": "Nudge online — fire (internal)", "recurring": False, "surface": "internal",
        "summary": "Internal one-shot enqueued by nudge_online; re-validates the fan is still online and sends. Not scheduled directly.",
        "example": "internal · fan_id set by the detector",
        "knobs": [
            {"key": "fan_id", "type": "int", "min": 1, "hint": "the fan to nudge (set by the detector)"},
        ],
    },
    # Driven from the Full AI page; jobs come from the inbound-DM hook, the rule is the on/off switch. The bare interval job does nothing, so the longest cadence writes the fewest no-op runs.
    "full_ai_chat": {
        "label": "Full AI Chat", "recurring": False, "surface": "internal",
        "cadence_default_s": 86400,
        "summary": "Set Off or Live on the Full AI Chat page. Live: replies to the Fans on its Fans "
                   "list on OnlyFans, one Decision row (ai_decisions) per Turn. A legacy rule with "
                   "no Mode records rows only.",
        "example": "internal · one job per inbound DM, anchored on it",
        "knobs": [],
    },
    "mass_premade": {
        "label": "Premade mass (send / resend / unsend)", "recurring": False, "surface": "ready_made",
        "summary": "Send ready-made broadcasts on a timer — resend later and/or auto-unsend.",
        "example": "one-shot · messages [..] · resend_after_hours 24 · unsend_after_hours 6",
        "composer": "premade",
        "knobs": [
            {"key": "messages", "type": "json",
             "hint": '[{text|texts:[..], media_files|media_folder_id, media_count, online_only, unsend_after_hours, resend_after_hours, resend_count, delay_minutes}] — random text+image(s) per fire'},
            {"key": "dry_run", "type": "bool", "hint": "plan only — no send, no enqueue"},
        ],
    },
}

_WIDGET_FOR_TYPE: dict[str, str] = {
    "int": "number",
    "bool": "switch",
    "str": "text",
    "ids": "ids",
    "json": "json",
}


def _decorate_knob(kn: dict[str, Any]) -> dict[str, Any]:
    widget = kn.get("widget") or _WIDGET_FOR_TYPE.get(kn["type"], "text")
    return {**kn, "widget": widget}


# Create-only, not a knob default: the editor applies defaults when it opens a rule, so a row created without the key would acquire it on the next unrelated save.
_CREATE_PAYLOAD: dict[str, dict[str, Any]] = {
    "apply_profiles": {"push_to_of": True},
    "auto_follow": {"action": "follow", "targets": {"source": "expired"}, "dry_run": False},
    "welcome_chatter_for_info": {"closing_all_folders": True},
}


def create_payload(kind: str) -> dict[str, Any]:
    return copy.deepcopy(_CREATE_PAYLOAD.get(kind, {}))


def _kind_catalog() -> list[dict[str, Any]]:
    load_automation_plugins()
    out: list[dict[str, Any]] = []
    for kind in registered_kinds():
        meta = _CATALOG.get(kind)
        if meta is None:
            out.append({"kind": kind, "label": kind, "recurring": True,
                        "summary": "", "surface": "internal", "knobs": []})
        else:
            knobs = [_decorate_knob(kn) for kn in meta.get("knobs", [])]
            out.append({"kind": kind, **meta, "knobs": knobs})
    return out
