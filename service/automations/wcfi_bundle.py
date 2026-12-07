from __future__ import annotations

import json
import logging
import random
import re
from typing import Any, NamedTuple

from sqlalchemy import select

import run_slot
import vault_ai_brief
from automations import _reply_shape, _voice
from automations._model_wait import freed_chat
from automations._outbound import finalize_draft
from automations.rhythm import INLINE_MAX_S
from db.engine import get_session
from db.models import VaultItem
from vault_ai_effective import effective_value

from . import wcfi_offers

log = logging.getLogger("of-relay.automation.wcfi_bundle")

PURPOSE = "welcome_bundle_caption"
TEASE_TIERS = ("sfw", "suggestive")
PHOTOS_DEFAULT, VIDEOS_DEFAULT = 25, 7
PHOTOS_MAX, VIDEOS_MAX, MEDIA_MAX = 40, 10, 40
SHORT_PHOTOS, SHORT_VIDEOS = 10, 2
NOTES_MAX, NOTE_CHARS = 8, 160
LINES_MIN, LINES_MAX, LINE_CHARS = 2, 3, 70
TEMPERATURE = 0.6
_CHUNK = 500

RULES = (
    "You write the teaser lines of a paid chat set a creator sends one fan, first person, in her "
    "lowercase texting voice. The set is a tease: sfw and suggestive photos and videos, a lil sneak peek.\n"
    "Write {lo} or {hi} short lines (each at most {chars} characters) that tease what is inside, from the "
    "item notes below (they are the facts); tie one line to what he likes when it fits.\n"
    "Never call it explicit, nude, naked, uncensored or exclusive. Never name a price, a count or a number, "
    "and never say pics, vids, photos or videos: the counts line above your lines already says what is inside. "
    "At most one emoji per line.\n")
JSON_CONTRACT = 'Respond with STRICT JSON only: {"lines": ["...", "..."]}.'
NOTES_HEAD = "WHAT IS IN THE SET (one note per item)"
FALLBACK_LINES = ("a lil sneak peek of me 🙈", "picked these with u in mind 😘")

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)
_BULLET = re.compile(r"^[\s•\-*·]+")
_CLAIM = re.compile(
    r"\b(nudes?|naked|topless|bottomless|explicit|uncensored|nsfw|xxx|porn\w*|pussy|nipples?|full[\s-]?frontal"
    r"|exclusive|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty"
    r"|dozens?|hundreds?|pics?|pictures?|vids?|videos?|photos?|clips?|images?|selfies?|shots?)\b", re.I)


class Tease(NamedTuple):
    kind: str
    note: str


class Bundle(NamedTuple):
    photos: list[int]
    videos: list[int]
    notes: list[str]
    topped: bool = False

    @property
    def media_ids(self) -> list[int]:
        return [*self.photos, *self.videos]


def _count_ok(v: Any, hi: int) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= hi


def validate_counts(steps: dict[str, Any]) -> dict[str, str]:
    errors: dict[str, str] = {}
    for key, hi in (("bundle_photos", PHOTOS_MAX), ("bundle_videos", VIDEOS_MAX)):
        if key in steps and not _count_ok(steps[key], hi):
            errors[key] = f"a whole number, 0 to {hi}"
    if not errors and sum(counts_of(steps, strict=True)) > MEDIA_MAX:
        errors["bundle_photos"] = f"photos + videos at most {MEDIA_MAX}"
    return errors


def counts_of(steps: dict[str, Any], *, strict: bool = False) -> tuple[int, int]:
    p, v = steps.get("bundle_photos", PHOTOS_DEFAULT), steps.get("bundle_videos", VIDEOS_DEFAULT)
    p = p if _count_ok(p, PHOTOS_MAX) else PHOTOS_DEFAULT
    v = v if _count_ok(v, VIDEOS_MAX) else VIDEOS_DEFAULT
    if not strict and p + v > MEDIA_MAX:
        return PHOTOS_DEFAULT, VIDEOS_DEFAULT
    return p, v


def tease_of(row: Any) -> Tease | None:
    if row.kind not in ("photo", "video") or effective_value(row, "explicitness_tier") not in TEASE_TIERS:
        return None
    sellability = vault_ai_brief.sellability(vault_ai_brief.load_fields(row.ai_fields_json))
    if sellability["solo"] is not True or sellability["sellable_flag"] is False:
        return None
    note = effective_value(row, "description")
    return Tease(row.kind, note.strip()[:NOTE_CHARS] if isinstance(note, str) else "")


async def tease_items(account_id: str, ids: list[int]) -> dict[int, Tease]:
    out: dict[int, Tease] = {}
    want = sorted(set(ids))
    async with get_session() as s:
        for i in range(0, len(want), _CHUNK):
            for row in (await s.execute(select(
                    VaultItem.media_id, VaultItem.kind, VaultItem.explicitness_tier, VaultItem.description,
                    VaultItem.ai_fields_json, VaultItem.operator_overrides_json).where(
                    VaultItem.account_id == str(account_id), VaultItem.removed_at.is_(None),
                    VaultItem.media_id.in_(want[i:i + _CHUNK])))).all():
                if (t := tease_of(row)) is not None:
                    out[int(row.media_id)] = t
    return out


def pick(pools: list[list[int]], items: dict[int, Tease], groups: list[list[int]], gone: set[int],
         photos: int, videos: int, seed: str) -> Bundle | None:
    from .full_ai_sell import expand_owned
    out_of = expand_owned(gone, groups)
    group_of = {int(m): i for i, g in enumerate(groups) for m in g}
    want = {"photo": photos, "video": videos}
    got: dict[str, list[int]] = {"photo": [], "video": []}
    taken: set[Any] = set()
    rng = random.Random(seed)
    for pool in pools:
        cands = [m for m in sorted(set(pool)) if m in items and m not in out_of]
        rng.shuffle(cands)
        for m in cands:
            kind, g = items[m].kind, group_of.get(m, ("solo", m))
            if len(got[kind]) < want[kind] and g not in taken:
                taken.add(g)
                got[kind].append(m)
    if len(got["photo"]) < min(photos, SHORT_PHOTOS) or len(got["video"]) < min(videos, SHORT_VIDEOS):
        return None
    notes = list(dict.fromkeys(n for m in [*got["photo"], *got["video"]] if (n := items[m].note)))[:NOTES_MAX]
    return Bundle(sorted(got["photo"]), sorted(got["video"]), notes)


async def still_eligible(account_id: str, fan_id: int, ids: list[int], *,
                         exclude_message_id: int | None = None) -> bool:
    from .full_ai_sell import expand_owned
    try:
        if set(await tease_items(account_id, ids)) != set(ids):
            return False
        groups = await wcfi_offers.dupe_groups(account_id)
        gone = await wcfi_offers.gone_media(account_id, fan_id, exclude_message_id=exclude_message_id)
    except Exception:
        log.exception("bundle recheck failed account=%s fan=%s", account_id, fan_id)
        return False
    return set(ids).isdisjoint(expand_owned(gone, groups))


async def assemble(account_id: str, fan_id: int, offers: list[wcfi_offers.Offer], lead: int,
                   photos: int, videos: int) -> Bundle | None:
    if photos + videos == 0 or not offers:
        return None
    order = [offers[lead], *(o for i, o in enumerate(offers) if i != lead)]
    try:
        pools = [await wcfi_offers.folder_media(account_id, ref) for o in order for ref in o.refs]
        items = await tease_items(account_id, [m for p in pools for m in p])
        groups = await wcfi_offers.dupe_groups(account_id) if items else []
    except Exception:  # noqa: BLE001 — unreadable folder or dupes: the standard close, never an unchecked bundle
        log.exception("bundle folders unreadable account=%s fan=%s", account_id, fan_id)
        return None
    if not items:
        return None
    gone = await wcfi_offers.gone_media(account_id, fan_id)
    b = pick(pools, items, groups, gone, photos, videos, f"bundle:{account_id}:{int(fan_id)}")
    if b is None:
        return None
    own = {m for p in pools[:len(offers[lead].refs)] for m in p}
    return b._replace(topped=any(m not in own for m in b.media_ids))


def counts_line(photos: int, videos: int) -> str:
    parts = [f"{n} {word}{'s' * (n != 1)}" for n, word in ((photos, "pic"), (videos, "vid")) if n]
    return " + ".join(parts) + " inside 👀"


def render(head: str, photos: int, videos: int, lines: list[str]) -> str:
    body = "\n".join([counts_line(photos, videos), *(f"• {ln}" for ln in lines)])
    return f"{head}\n\n{body}" if head.strip() else body


def him_lines(name: str, fetishes: str, likes: str) -> list[str]:
    return [ln for ln in (name and f"his name: {name[:40]}", fetishes and f"into: {fetishes[:160]}",
                          likes and f"likes: {likes}") if ln]


def system() -> str:
    from automations.full_ai_caption import GROUND_TRUTH
    return RULES.format(lo=LINES_MIN, hi=LINES_MAX, chars=LINE_CHARS) + GROUND_TRUTH + JSON_CONTRACT


def messages(notes: list[str], him: list[str]) -> list[dict[str, str]]:
    from automations.full_ai_caption import FAN_HEAD, STEER_RULE
    user = NOTES_HEAD + "\n" + "\n".join(f"  - {n}" for n in notes)
    if him:
        user += "\n\n" + FAN_HEAD + "\n" + "\n".join(f"  - {ln}" for ln in him) + "\n\n" + STEER_RULE
    return [{"role": "system", "content": system()}, {"role": "user", "content": user}]


def claims(line: str) -> bool:
    return bool(re.search(r"[\d$]", line) or _CLAIM.search(line))


def parse_lines(text: str) -> list[str] | None:
    m = _JSON_OBJ_RE.search(text or "")
    try:
        raw = json.loads(m.group(0))["lines"] if m else None
    except (TypeError, ValueError, KeyError):
        return None
    if not isinstance(raw, list):
        return None
    lines = [_BULLET.sub("", x).strip() for x in raw if isinstance(x, str)]
    lines = [ln for ln in lines if ln][:LINES_MAX]
    if len(lines) < LINES_MIN or any(len(ln) > LINE_CHARS for ln in lines):
        return None
    return lines


async def teaser_lines(account_id: str, fan_id: int, model: str, notes: list[str], him: list[str], *,
                       banned_words: list[str], restrict_lang: str | None,
                       v: _voice.VoiceBlocks) -> tuple[list[str], str]:
    if not notes:
        return list(FALLBACK_LINES), "template: no item notes"
    try:
        res = await freed_chat(budget_s=INLINE_MAX_S, model=model, messages=messages(notes, him), purpose=PURPOSE,
                               account_id=account_id, fan_id=fan_id, temperature=TEMPERATURE)
    except run_slot.SlotLost:
        raise
    except Exception as e:  # noqa: BLE001 — any writer failure keeps the PPV on the template lines
        log.info("welcome bundle caption failed account=%s fan=%s: %s", account_id, fan_id, e)
        return list(FALLBACK_LINES), "template: writer failed"
    lines = parse_lines(getattr(res, "content", "") or "")
    if lines is None:
        return list(FALLBACK_LINES), "template: bad writer reply"
    if any(claims(ln) for ln in lines):
        return list(FALLBACK_LINES), "template: content claim"
    ctx = _reply_shape.ShapeCtx(
        seed_id=fan_id, max_bubbles=1, max_chars=LINE_CHARS, lang=restrict_lang or "en",
        restrict_lang=restrict_lang, echo_of=None, style_on=False, recent_out=(), allow_empty=False,
        banned_words=banned_words, banned_mode="block", nonnative_on=False, spacing_on=False,
        name_protect=(), split="single")
    drafts = []
    for line in lines:
        draft, leak = await finalize_draft(line, account_id=account_id, fan_id=fan_id, purpose=PURPOSE, v=v)
        if leak:
            return list(FALLBACK_LINES), "template: outbound guard"
        drafts.append(draft)
    shaped = _reply_shape.shape_lines(drafts, ctx, require_all=True)
    if shaped.dropped_reason:
        return list(FALLBACK_LINES), f"template: {'banned word' if shaped.banned_hits else 'empty line'}"
    return shaped.parts, "writer"
