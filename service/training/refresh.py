from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from datetime import datetime, timedelta

from sqlalchemy import func, select

from db.engine import get_session
from db.models import Message

from . import agency, custom, practice, realfan, review, store

MODELS = ("deepseek-v4-pro-openrouter", "deepseek-v4-flash-openrouter")
PURPOSE = "training_refresh_card"
SOURCE = "weekly"
MIN_FAN_LINES = 6
MAX_LINES = 90
COMPLAINT = re.compile(r"\b(refund|scam|ripped? off|rip ?off|waste of money|not worth|money back)\b", re.I)
TYPE_HINTS = {
    "big_spender": "a fan who buys several sets in a row and keeps going",
    "angry_refund": "a fan who gets angry, feels ripped off, or asks for a refund",
    "sad_lonely": "a fan who is sad, lonely or going through something, and wants comfort",
    "haggler": "a fan who pushes back on price, asks for cheaper or a deal",
    "already_paid": "a fan who says he already paid, or a purchase won't open",
    "quiet_after_set": "a fan who goes quiet after a locked set is sent and doesn't buy",
    "bot_test": "a fan who suspects he's talking to a bot, a script or a management team",
    "time_waster": "a fan who chats a lot, flirts, but never buys",
    "custom_request": "a fan who asks for a custom or personal video or request",
    "first_buyer": "a fan who had never bought before and makes his first purchase",
}
PROMPT = (
    "You turn a real OnlyFans chat (creator = CREATOR, fan = FAN) into a training card: a description of THIS fan so an "
    "actor can play him exactly as he really was, for chatters to practise on.\n"
    "RULES:\n"
    "1. Invent nothing. Every fact must be stated or plainly shown in the chat. If the chat doesn't say his job, age, "
    "home or situation, leave it out. An empty list is fine.\n"
    "2. Privacy: never write a name of any person, pet, business, team, show or place (no city, state or country), no "
    "usernames, handles, links, numbers or contact details. Use a made-up first name for him.\n"
    "3. The TRUE OUTCOME below comes from the payment records and is correct. Your card must agree with it.\n"
    "4. sample_lines: write NEW lines in his style (length, slang, emoji, typos, what he talks about). Never copy his "
    "real lines.\n"
    "5. best_type: which ONE of the listed types fits him best, judged only from the chat.\n"
    "Return JSON only:\n"
    "{\"best_type\": \"one key from TYPES\", \"why_type\": \"one sentence\",\n"
    " \"title\": \"5-8 words a trainer recognises, no real details\",\n"
    " \"fan_name\": \"made-up first name\",\n"
    " \"who_he_is\": [\"0-6 short facts stated in the chat\"],\n"
    " \"what_he_wants\": \"one or two sentences\",\n"
    " \"how_he_writes\": {\"length\": \"short|medium|long\", \"case\": \"lowercase|normal|mixed\", \"emoji\": \"none|some|lots\", "
    "\"habits\": [\"2-4 writing habits\"], \"sample_lines\": [\"3-5 NEW lines in his style\"]},\n"
    " \"opening_line\": \"a NEW first message in his style that opens the way he did (empty if she wrote first)\",\n"
    " \"mood_changes\": [{\"after\": \"what the creator said or did, in a few words\", \"his_mood\": \"warmer|turned on|bored|annoyed|sad|suspicious|happy|cold\", \"why\": \"one sentence\"}],\n"
    " \"what_made_him_buy\": \"one sentence, empty if he bought nothing\",\n"
    " \"what_stopped_him\": \"one sentence, or empty\",\n"
    " \"how_it_ended\": \"one sentence\",\n"
    " \"lesson\": \"one sentence: the skill a chatter practises on this fan\"}")
BOUGHT_WORDS = re.compile(r"\b(bought|buys|buying|purchased|paid for|unlocked)\b", re.I)
NEVER = re.compile(r"\b(never (bought|paid|purchased)|didn'?t buy|did not buy|bought nothing|no purchase)\b", re.I)


async def candidates(agency_id: str, days: int, limit: int) -> list[dict]:
    from agency_scope import agency_account_ids
    since = datetime.utcnow() - timedelta(days=days)
    async with get_session() as s:
        accounts = await agency_account_ids(s, agency_id)
        rows = list((await s.execute(
            select(Message).where(Message.account_id.in_(accounts or {"-"}), Message.created_at >= since,
                                  Message.is_unsent.is_(False), Message.is_tip.is_(False), Message.mass_run_id.is_(None))
            .order_by(Message.account_id, Message.fan_id, Message.message_id))).scalars())
        by: dict[tuple, list] = {}
        for m in rows:
            if review.from_queue(m):
                continue
            by.setdefault((m.account_id, m.fan_id), []).append(m)
        out = []
        for (acct, fan), ms in by.items():
            ms = ms[-MAX_LINES:]
            fan_lines = [m for m in ms if m.direction == "in" and (m.body or "").strip()]
            sets = [m for m in ms if m.direction == "out" and m.price_cents]
            if len(fan_lines) < MIN_FAN_LINES or not sets:
                continue
            bought = [m for m in sets if m.is_paid or m.purchased_at]
            prior = (await s.execute(
                select(func.count(), func.coalesce(func.sum(Message.price_cents), 0))
                .where(Message.account_id == acct, Message.fan_id == fan, Message.message_id < ms[0].message_id,
                       Message.direction == "out", Message.price_cents > 0,
                       (Message.is_paid.is_(True)) | (Message.purchased_at.is_not(None))))).one()
            out.append({
                "conv": f"{acct}:{fan}:{ms[0].message_id}",
                "lines": [{"side": "fan" if m.direction == "in" else "her", "text": (m.body or "")[:400],
                           "price": m.price_cents or 0, "bought": bool(m.price_cents and (m.is_paid or m.purchased_at))}
                          for m in ms],
                "history": {"spent_before_cents": int(prior[1] or 0), "bought_before": bool(prior[0]),
                            "purchases_before": int(prior[0] or 0)},
                "outcome": {"bought_sets": len(bought), "spent_here_cents": sum(m.price_cents for m in bought),
                            "ended": "he went quiet" if ms[-1].direction == "out" else "he wrote last",
                            "complained": any(COMPLAINT.search(m.body or "") for m in fan_lines),
                            "fan_msgs": len(fan_lines)},
            })
    buyers = sorted((c for c in out if c["outcome"]["bought_sets"]), key=lambda c: -c["outcome"]["fan_msgs"])
    others = sorted((c for c in out if not c["outcome"]["bought_sets"]), key=lambda c: -c["outcome"]["fan_msgs"])
    picked = buyers[: (limit + 1) // 2] + others[: limit // 2]
    return picked + [c for c in buyers + others if c not in picked][: limit - len(picked)]


_CONTACT_SCRUB = re.compile(
    r"https?://\S+|www\.\S+|\b[\w.+-]+@[\w-]+\.[\w.]+\b|@\w{2,}|\+?\d[\d\s().-]{7,}\d|"
    r"\b(?:snap(?:chat)?|insta(?:gram)?|telegram|whatsapp|cash ?app|venmo|paypal)\b[^.!?\n]{0,40}",
    re.I,
)


def _chat_text(lines: list[dict]) -> str:
    out = []
    for ln in lines:
        t = _CONTACT_SCRUB.sub("[redacted]", ln["text"])
        if realfan.LEAK.search(t):
            t = "[redacted]"
        if ln["price"]:
            t = f"{t} [LOCKED SET ${ln['price'] // 100}, {'BOUGHT' if ln['bought'] else 'not bought'}]"
        out.append(f"{'CREATOR' if ln['side'] == 'her' else 'FAN'}: {t}")
    return "\n".join(out)


async def build_card(c: dict) -> dict | None:
    import llm_client
    o, h = c["outcome"], c["history"]
    truth = (f"TRUE OUTCOME (payment records): in this chat he bought {o['bought_sets']} locked set(s) for "
             f"${o['spent_here_cents'] / 100:.0f} in total; the chat ended: {o['ended']}; he complained: "
             f"{'yes' if o['complained'] else 'no'}. Before this chat he had made {h['purchases_before']} purchase(s), "
             f"${h['spent_before_cents'] / 100:.0f} in total.")
    types = "\n".join(f"- {k}: {v}" for k, v in TYPE_HINTS.items())
    msg = f"TYPES:\n{types}\n\n{truth}\n\nCHAT:\n{_chat_text(c['lines'])}"
    for model in MODELS:
        try:
            r = await llm_client.chat(model=model, purpose=PURPOSE, account_id=None, user_id=agency.current(),
                                      messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": msg}],
                                      temperature=0.2, timeout_s=150, max_attempts=1, response_format={"type": "json_object"})
            body = (r.content or "").strip()
            return json.loads(body[body.index("{"): body.rindex("}") + 1])
        except Exception:
            continue
    return None


def _toks(s: str) -> set[str]:
    return set(re.findall(r"[a-z']+", (s or "").lower()))


def _copied(line: str, reals: list[str]) -> bool:
    a = _toks(line)
    if len(a) < 3:
        return False
    return any(b and len(a & b) / len(a | b) >= 0.6 for b in map(_toks, reals))


def _allowed(t: str, o: dict, h: dict) -> bool:
    return {"big_spender": o["bought_sets"] >= 3 or o["spent_here_cents"] >= 15000,
            "first_buyer": o["bought_sets"] >= 1 and h.get("purchases_before", 0) == 0,
            "time_waster": o["bought_sets"] == 0, "quiet_after_set": o["bought_sets"] == 0,
            "angry_refund": True, "sad_lonely": True, "haggler": True, "already_paid": True,
            "bot_test": True, "custom_request": True}.get(t, False)


def _scrub(v):
    if isinstance(v, str):
        return realfan.PLACES.sub("where he lives", v)
    if isinstance(v, list):
        return [_scrub(x) for x in v]
    if isinstance(v, dict):
        return {k: _scrub(x) for k, x in v.items()}
    return v


def check(c: dict, cd: dict) -> tuple[dict | None, list[str]]:
    o, h = c["outcome"], c["history"]
    why = []
    typ = cd.get("best_type")
    if typ not in realfan.TYPES or not _allowed(typ, o, h):
        why.append("type")
    buy = cd.get("what_made_him_buy") or ""
    if o["bought_sets"] > 0 and (not buy.strip() or NEVER.search(buy + " " + (cd.get("how_it_ended") or ""))):
        why.append("outcome")
    if o["bought_sets"] == 0 and BOUGHT_WORDS.search(buy) and not NEVER.search(buy):
        why.append("outcome")
    cd = _scrub(cd)
    if realfan.leaks(cd):
        why.append("leak")
    w = cd.setdefault("how_he_writes", {})
    reals = [ln["text"] for ln in c["lines"] if ln["side"] == "fan"]
    w["sample_lines"] = [x for x in (w.get("sample_lines") or []) if not _copied(x, reals)]
    if _copied(cd.get("opening_line") or "", reals):
        cd["opening_line"] = ""
    if len(w["sample_lines"]) < 2:
        why.append("sample lines")
    if why:
        return None, why
    return {"type": typ, "card": cd, "history": c["history"], "outcome": c["outcome"]}, []


async def add(agency_id: str, recs: list[dict], stamp: str) -> list[str]:
    if not recs:
        return []
    from db.training_models import TrainingAssignment
    async with get_session() as s:
        asg_rows = (await s.execute(select(TrainingAssignment.scenario, TrainingAssignment.fan_type).where(
            TrainingAssignment.agency_user_id == agency_id, TrainingAssignment.status != "done"))).all()
    keep_sc = {sc for sc, _ in asg_rows if sc}
    keep_asg_fans = {ft for _, ft in asg_rows if ft}

    def change(data: dict) -> list[str]:
        cfg = practice.merged(data)
        old = {x["id"] for x in cfg["scenarios"]
               if ((x.get("real") or {}).get("source") or "").startswith(SOURCE) and x["id"] not in keep_sc}
        keep_fans = {x.get("fan_type") for x in cfg["scenarios"] if x["id"] not in old} | keep_asg_fans
        old_fans = {x.get("fan_type") for x in cfg["scenarios"] if x["id"] in old and x.get("fan_type") not in keep_fans}
        scs = [x for x in cfg["scenarios"] if x["id"] not in old]
        fans = [f for f in cfg["fans"] if f["id"] not in old_fans]
        added = []
        for i, rec in enumerate(recs, start=1):
            rec["source"] = f"{SOURCE} {stamp}"
            fan, sc = realfan.build(rec, int(f"{stamp.replace('-', '')[2:]}{i:02d}"), fans, scs)
            fans, scs = custom.upsert(fans, fan), custom.upsert(scs, sc)
            added.append(sc["id"])
        data.update(fans=fans, scenarios=scs)
        return added
    return await store.edit(agency_id, change)


async def run(agency_id: str, *, days: int = 7, limit: int = 8, force: bool = False, dry: bool = False) -> dict:
    import cell_mode
    from settings_api import applied_blob
    if cell_mode.cells_on() or cell_mode.role() is not None or any(
        os.environ.get(k) for k in ("OI_CELL_MAP", "OI_CELL_ROLE", "OI_LEGACY_CELL", "OI_CELL_ID")
    ):
        return {"ran": False, "why": "real-chat refresh is disabled in Cells mode"}
    async with get_session() as s:
        if (await applied_blob(s, agency_id, "flags")).get("training", True) is not True:
            return {"ran": False, "why": "Training is disabled for this Agency"}
    on = bool((await store.read(agency_id)).get("weekly_refresh"))
    if not on and not force:
        return {"ran": False, "why": "weekly refresh is off for this Agency (config weekly_refresh); use --force"}
    agency.use(agency_id)
    cands = await candidates(agency_id, days, limit)
    recs, failed = [], {}
    for c in cands:
        cd = await build_card(c)
        if cd is None:
            failed["no card"] = failed.get("no card", 0) + 1
            continue
        rec, why = check(c, cd)
        for w in why:
            failed[w] = failed.get(w, 0) + 1
        if rec:
            recs.append(rec)
    added = [] if (dry or not recs) else await add(agency_id, recs, datetime.utcnow().strftime("%Y-%m-%d"))
    return {"ran": bool(recs) or dry, "chats": len(cands), "cards": len(recs), "added": added, "failed": failed, "dry_run": dry}


def main(argv: list[str]) -> int:
    if not argv or argv[0].startswith("-"):
        print("python -m training.refresh <agency_user_id> [--days 7] [--max 8] [--force] [--dry-run]")
        return 2
    days = int(argv[argv.index("--days") + 1]) if "--days" in argv else 7
    limit = int(argv[argv.index("--max") + 1]) if "--max" in argv else 8
    print(json.dumps(asyncio.run(run(argv[0], days=days, limit=limit, force="--force" in argv, dry="--dry-run" in argv))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
