from __future__ import annotations

import json
import logging
import random
import re
import time
from html import escape
from collections.abc import Collection
from typing import Any, NamedTuple

from sqlalchemy import select

import platforms
import run_slot
import vault_ai_brief
from automations import _reply_shape, _voice
from automations._common import scan_offplatform
from automations._model_wait import freed_chat
from automations._outbound import finalize_draft
from automations.rhythm import INLINE_MAX_S
from db.engine import get_session
from db.models import VaultFolder, VaultFolderItem, VaultItem
from vault_ai_effective import effective_value

from . import wcfi_offers

HEAD_STYLE, COUNTS_STYLE = "m-editor-fs__l", "m-editor-fc__blue-1"

log = logging.getLogger("of-relay.automation.wcfi_bundle")

PURPOSE = "welcome_bundle_caption"
TEASE_TIERS = wcfi_offers.TEASE_TIERS
ALL_TIERS = vault_ai_brief.EXPLICITNESS_LADDER
PHOTOS_DEFAULT, VIDEOS_DEFAULT = 25, 7
PHOTOS_MAX, VIDEOS_MAX, MEDIA_MAX = 40, 10, 40
SHORT_PHOTOS, SHORT_VIDEOS = 10, 2
NOTES_MAX, NOTE_CHARS = 8, 160
LINES_MIN, LINES_MAX, LINE_CHARS = 2, 3, 70
TEMPERATURE = 0.6
_CHUNK = 500
VAULT_TTL_S = 300

AS_HER = ("The notes describe her as she/her; turn that into I/my (\"she looks back over her shoulder\" -> "
          "\"me looking back over my shoulder\"). Never write she, her or herself.")
RULES = (
    "You write the teaser lines of a paid chat set a creator sends one fan. You ARE her: write as I, me, my, "
    "in her lowercase texting voice. " + AS_HER + " The set is a tease: sfw and suggestive photos and videos, a lil sneak peek.\n"
    "Write {lo} or {hi} short lines (each at most {chars} characters) that tease what is inside, from the "
    "item notes below (they are the facts); tie one line to what he likes when it fits.\n"
    "Never call it explicit, nude, naked, uncensored or exclusive. Never name a price, a count or a number, "
    "and never say pics, vids, photos or videos: the counts line above your lines already says what is inside. "
    "At most one emoji per line.\n")
RULES_EXPLICIT = (
    "You write the teaser lines of a paid chat set a creator sends one fan. You ARE her: write as I, me, my, "
    "in her lowercase texting voice. " + AS_HER + " The set is explicit: some of it shows more than a tease, as the item notes say.\n"
    "Write {lo} or {hi} short lines (each at most {chars} characters) that tease what is inside, from the "
    "item notes below (they are the facts); you may say plainly what the set is, never more than the notes show; "
    "tie one line to what he likes when it fits.\n"
    "Never call it exclusive. Never name a price, a count or a number, "
    "and never say pics, vids, photos or videos: the counts line above your lines already says what is inside. "
    "At most one emoji per line.\n")
JSON_CONTRACT = 'Respond with STRICT JSON only: {"lines": ["...", "..."]}.'
NOTES_HEAD = "WHAT IS IN THE SET (one note per item)"
FALLBACK_LINES = ("a lil sneak peek of me 🙈", "picked these with u in mind 😘")

_THIRD = re.compile(r"\b(?:she|she's|shes|her|hers|herself)\b", re.I)
_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)
_BULLET = re.compile(r"^[\s•\-*·]+")
_NUMBER = re.compile(
    r"[\d$€£]|\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty"
    r"|dozens?|hundreds?|bucks?|dollars?|euros?)\b", re.I)
_CLAIM = re.compile(
    r"\b(nudes?|naked|topless|bottomless|explicit|uncensored|nsfw|xxx|porn\w*|pussy|nipples?|full[\s-]?frontal"
    r"|exclusive|pics?|pictures?|vids?|videos?|photos?|clips?|images?|selfies?|shots?)\b", re.I)


class Tease(NamedTuple):
    kind: str
    note: str
    tier: str = ""


class Bundle(NamedTuple):
    photos: list[int]
    videos: list[int]
    notes: list[str]
    topped: bool = False
    tiers: tuple[str, ...] = TEASE_TIERS
    wide: tuple[int, ...] = ()
    explicit: bool = False

    @property
    def media_ids(self) -> list[int]:
        return [*self.photos, *self.videos]


class Lead(NamedTuple):
    fit: int
    total: int
    skips: dict[str, int]

    def __str__(self) -> str:
        why = ", ".join(f"{n} {r}" for r, n in sorted(self.skips.items(), key=lambda kv: (-kv[1], kv[0])))
        return f"{self.fit} fit of {self.total}" + (f" ({why})" if why else "")


class Vault(NamedTuple):
    items: dict[int, str]
    offers: tuple[wcfi_offers.Offer, ...]


_vault: dict[str, tuple[float, Vault]] = {}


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


def tiers_of(explicit: bool) -> tuple[str, ...]:
    return ALL_TIERS if explicit else TEASE_TIERS


def tiers_from(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, list) or not raw or not all(isinstance(t, str) and t in ALL_TIERS for t in raw):
        return TEASE_TIERS
    return tuple(t for t in ALL_TIERS if t in raw)


def drop_of(row: Any, tiers: tuple[str, ...] = TEASE_TIERS) -> str | None:
    if row.kind not in ("photo", "video"):
        return "not media"
    fields = vault_ai_brief.load_fields(row.ai_fields_json)
    tier = effective_value(row, "explicitness_tier")
    if tier not in tiers:
        return str(tier) if isinstance(tier, str) and tier else "no tier" if fields else "no AI fields"
    if not fields:
        return "no AI fields"
    sellability = vault_ai_brief.sellability(fields)
    if sellability["tier"] in ALL_TIERS and sellability["tier"] not in tiers:
        return sellability["tier"]
    if sellability["solo"] is not True:
        return "not solo"
    if sellability["sellable_flag"] is False:
        return "not sellable"
    return None


def _tease(row: Any) -> Tease:
    note = effective_value(row, "description")
    tier = effective_value(row, "explicitness_tier")
    return Tease(row.kind, note.strip()[:NOTE_CHARS] if isinstance(note, str) else "",
                 tier if isinstance(tier, str) else "")


async def tease_items(account_id: str, ids: list[int], tiers: tuple[str, ...] = TEASE_TIERS,
                      drops: dict[int, str] | None = None) -> dict[int, Tease]:
    out: dict[int, Tease] = {}
    want = sorted(set(ids))
    async with get_session() as s:
        for i in range(0, len(want), _CHUNK):
            for row in (await s.execute(select(
                    VaultItem.media_id, VaultItem.kind, VaultItem.explicitness_tier, VaultItem.description,
                    VaultItem.ai_fields_json, VaultItem.operator_overrides_json).where(
                    VaultItem.account_id == str(account_id), VaultItem.removed_at.is_(None),
                    VaultItem.media_id.in_(want[i:i + _CHUNK])))).all():
                if (why := drop_of(row, tiers)) is None:
                    out[int(row.media_id)] = _tease(row)
                elif drops is not None:
                    drops[int(row.media_id)] = why
    return out


def pick(pools: list[list[int]], items: dict[int, Tease], groups: list[list[int]], gone: set[int],
         photos: int, videos: int, seed: str, pool_tiers: list[tuple[str, ...]] | None = None) -> Bundle | None:
    from .full_ai_sell import expand_owned
    out_of = expand_owned(gone, groups)
    group_of = {int(m): i for i, g in enumerate(groups) for m in g}
    want = {"photo": photos, "video": videos}
    got: dict[str, list[int]] = {"photo": [], "video": []}
    taken: set[Any] = set()
    used: set[str] = set()
    wide: set[int] = set()
    rng = random.Random(seed)
    for i, pool in enumerate(pools):
        cands = [m for m in sorted(set(pool)) if m in items and m not in out_of]
        rng.shuffle(cands)
        for m in cands:
            kind, g = items[m].kind, group_of.get(m, ("solo", m))
            if len(got[kind]) < want[kind] and g not in taken:
                taken.add(g)
                got[kind].append(m)
                used.update(pool_tiers[i] if pool_tiers else TEASE_TIERS)
                if pool_tiers and pool_tiers[i] != TEASE_TIERS:
                    wide.add(m)
    short = len(got["photo"]) < min(photos, SHORT_PHOTOS) if photos else len(got["video"]) < min(videos, SHORT_VIDEOS)
    if short:
        return None
    picked = [*got["photo"], *got["video"]]
    notes = list(dict.fromkeys(n for m in picked if (n := items[m].note)))[:NOTES_MAX]
    return Bundle(sorted(got["photo"]), sorted(got["video"]), notes, tiers=tiers_from(sorted(used)),
                  wide=tuple(sorted(wide)), explicit=any(items[m].tier in ALL_TIERS
                                                         and items[m].tier not in TEASE_TIERS for m in picked))


async def still_eligible(account_id: str, fan_id: int, ids: list[int], *, tiers: tuple[str, ...] = TEASE_TIERS,
                         wide: list[int] | None = None, exclude_message_ids: Collection[int] = ()) -> bool:
    from .full_ai_sell import expand_owned
    parts = [(tiers, ids)] if wide is None else [
        (tiers, [m for m in ids if m in set(wide)]), (TEASE_TIERS, [m for m in ids if m not in set(wide)])]
    try:
        for t, part in parts:
            if part and set(await tease_items(account_id, part, t)) != set(part):
                return False
        groups = await wcfi_offers.dupe_groups(account_id)
        gone = await wcfi_offers.gone_media(account_id, fan_id, exclude_message_ids=exclude_message_ids)
    except Exception:
        log.exception("bundle recheck failed account=%s fan=%s", account_id, fan_id)
        return False
    return set(ids).isdisjoint(expand_owned(gone, groups))


async def still_explicit(account_id: str, ids: list[int]) -> bool:
    try:
        items = await tease_items(account_id, ids, ALL_TIERS)
    except Exception:
        log.exception("explicit recheck failed account=%s", account_id)
        return False
    return any(x.tier not in TEASE_TIERS for x in items.values())


async def _secondary_media(account_id: str, ref: str) -> list[int]:
    try:
        return await wcfi_offers.folder_media(account_id, ref)
    except Exception:  # noqa: BLE001 — an unreadable top-up folder only drops its items; read errors are not shortages
        log.exception("bundle top-up folder unreadable account=%s ref=%s", account_id, ref)
        return []


def _of_name(raw: str | None, lid: int) -> str:
    try:
        states = json.loads(raw or "{}").get("listStates") or []
    except (AttributeError, ValueError):
        states = []
    return next((str(ls.get("name") or "") for ls in states if isinstance(ls, dict) and str(ls.get("id")) == str(lid)),
                "")


async def _scan_vault(account_id: str) -> Vault:
    from vault_of_folders_decide import parse_folder_ids
    aid = str(account_id)
    async with get_session() as s:
        rows = (await s.execute(select(
            VaultItem.media_id, VaultItem.kind, VaultItem.explicitness_tier, VaultItem.ai_fields_json,
            VaultItem.operator_overrides_json, VaultItem.of_folder_ids).where(
            VaultItem.account_id == aid, VaultItem.removed_at.is_(None),
            VaultItem.kind.in_(("photo", "video"))))).all()
        items = {int(r.media_id): "video" if r.kind == "video" else "photo" for r in rows if drop_of(r) is None}
        counts: dict[str, int] = {}
        names: dict[str, str] = {}
        first: dict[int, int] = {}
        for r in rows:
            if int(r.media_id) in items:
                for lid in parse_folder_ids(r.of_folder_ids):
                    counts[f"of:{lid}"] = counts.get(f"of:{lid}", 0) + 1
                    first.setdefault(lid, int(r.media_id))
        for fid, name, mid in (await s.execute(
                select(VaultFolder.id, VaultFolder.name, VaultFolderItem.media_id)
                .join(VaultFolderItem, VaultFolderItem.folder_id == VaultFolder.id)
                .where(VaultFolder.account_id == aid, VaultFolderItem.account_id == aid,
                       VaultFolder.deleted_at.is_(None)))).all():
            if int(mid) in items:
                counts[f"vf:{fid}"] = counts.get(f"vf:{fid}", 0) + 1
                names[f"vf:{fid}"] = name
        raw = dict((await s.execute(select(VaultItem.media_id, VaultItem.raw_json).where(
            VaultItem.account_id == aid, VaultItem.media_id.in_(sorted(set(first.values())))))).all())
    for lid, mid in first.items():
        names[f"of:{lid}"] = _of_name(raw.get(mid), lid) or f"OF list {lid}"
    offers: dict[str, wcfi_offers.Offer] = {}
    for ref in sorted(counts, key=lambda r: (-counts[r], r)):
        label = (names.get(ref) or "").strip()[:wcfi_offers.LABEL_MAX].strip()
        if not label:
            continue
        if (o := offers.get(label.lower())) is not None:
            offers[label.lower()] = o._replace(refs=(*o.refs, ref))
        elif len(offers) < wcfi_offers.OFFERS_MAX:
            offers[label.lower()] = wcfi_offers.Offer(label, (ref,), "")
    return Vault(items, tuple(offers.values()))


async def vault_pool(account_id: str) -> Vault:
    hit, now = _vault.get(str(account_id)), time.monotonic()
    if hit is not None and now - hit[0] < VAULT_TTL_S:
        return hit[1]
    try:
        v = await _scan_vault(account_id)
    except Exception:  # noqa: BLE001 — an unreadable vault only drops the whole-vault offers and top-up
        log.exception("whole-vault scan failed account=%s", account_id)
        return Vault({}, ())
    _vault[str(account_id)] = (now, v)
    return v


async def auto_offers(account_id: str) -> list[wcfi_offers.Offer]:
    return list((await vault_pool(account_id)).offers)


async def assemble(account_id: str, fan_id: int, offers: list[wcfi_offers.Offer], lead: int,
                   photos: int, videos: int, vault: dict[int, str] | None = None) -> tuple[Bundle | None, Lead | None]:
    from .full_ai_sell import expand_owned
    if photos + videos == 0 or not offers:
        return None, None
    order = [offers[lead], *(o for i, o in enumerate(offers) if i != lead)]
    pool_tiers = [tiers_of(o.explicit) for o in order for _ in o.refs]
    n_lead, lead_tiers = len(offers[lead].refs), tiers_of(offers[lead].explicit)
    drops: dict[tuple[str, ...], dict[int, str]] = {}
    try:
        raw = [await wcfi_offers.folder_media(account_id, ref) for ref in offers[lead].refs]
        raw += [await _secondary_media(account_id, ref) for o in order[1:] for ref in o.refs]
        wanted: dict[tuple[str, ...], set[int]] = {}
        for tiers, pool in zip(pool_tiers, raw):
            wanted.setdefault(tiers, set()).update(pool)
        fit = {tiers: await tease_items(account_id, sorted(ids), tiers, drops.setdefault(tiers, {}))
               for tiers, ids in wanted.items()}
        pools = [[m for m in pool if m in fit[tiers]] for tiers, pool in zip(pool_tiers, raw)]
        items = {m: t for got in fit.values() for m, t in got.items()}
        if vault:
            pools.append(list(vault))
            pool_tiers.append(TEASE_TIERS)
            items = {**{m: Tease(k, "") for m, k in vault.items()}, **items}
        groups = await wcfi_offers.dupe_groups(account_id) if items else []
    except Exception:  # noqa: BLE001 — unreadable folder or dupes: the standard close, never an unchecked bundle
        log.exception("bundle folders unreadable account=%s fan=%s", account_id, fan_id)
        return None, None
    gone = await wcfi_offers.gone_media(account_id, fan_id) if items else set()
    out_of = expand_owned(gone, groups)
    lead_ids = {m for p in raw[:n_lead] for m in p}
    skips: dict[str, int] = {}
    for m in lead_ids:
        why = drops[lead_tiers].get(m, None if m in fit[lead_tiers] else "not in vault")
        if why is None and m in out_of:
            why = "already sent"
        if why is not None:
            skips[why] = skips.get(why, 0) + 1
    info = Lead(len(lead_ids) - sum(skips.values()), len(lead_ids), skips)
    if not items:
        return None, info
    b = pick(pools, items, groups, gone, photos, videos, f"bundle:{account_id}:{int(fan_id)}", pool_tiers)
    if b is None:
        return None, info
    own = {m for p in pools[:n_lead] for m in p}
    return b._replace(topped=any(m not in own for m in b.media_ids)), info


def _esc(s: str) -> str:
    return escape(s, quote=False)


def counts_line(photos: int, videos: int) -> str:
    parts = [f"{n} {word}{'s' * (n != 1)}" for n, word in ((photos, "pic"), (videos, "vid")) if n]
    return " + ".join(parts) + " inside 👀"


def render(head: str, photos: int, videos: int, lines: list[str]) -> str:
    body = "<br>".join([f'<span class="{COUNTS_STYLE}"><strong>{_esc(counts_line(photos, videos))}</strong></span>',
                        *(f"• {_esc(ln)}" for ln in lines)])
    top = f'<p><span class="{HEAD_STYLE}"><strong>{_esc(head.strip())}</strong></span></p>' if head.strip() else ""
    return f"{top}<p>{body}</p>"


def third_person(line: str) -> bool:
    return bool(_THIRD.search(line))


def him_lines(name: str, fetishes: str, likes: str) -> list[str]:
    return [ln for ln in (name and f"his name: {name[:40]}", fetishes and f"into: {fetishes[:160]}",
                          likes and f"likes: {likes}") if ln]


def system(explicit: bool = False) -> str:
    from automations.full_ai_caption import GROUND_TRUTH
    return (RULES_EXPLICIT if explicit else RULES).format(lo=LINES_MIN, hi=LINES_MAX, chars=LINE_CHARS) + GROUND_TRUTH + JSON_CONTRACT


def messages(notes: list[str], him: list[str], explicit: bool = False) -> list[dict[str, str]]:
    from automations.full_ai_caption import FAN_HEAD, STEER_RULE
    user = NOTES_HEAD + "\n" + "\n".join(f"  - {n}" for n in notes)
    if him:
        user += "\n\n" + FAN_HEAD + "\n" + "\n".join(f"  - {ln}" for ln in him) + "\n\n" + STEER_RULE
    return [{"role": "system", "content": system(explicit)}, {"role": "user", "content": user}]


def prices(line: str) -> bool:
    return bool(_NUMBER.search(line))


def claims(line: str) -> bool:
    return prices(line) or bool(_CLAIM.search(line))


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
                       v: _voice.VoiceBlocks, explicit: bool = False) -> tuple[list[str], str]:
    if not notes:
        return list(FALLBACK_LINES), "template: no item notes"
    try:
        res = await freed_chat(budget_s=INLINE_MAX_S, model=model, messages=messages(notes, him, explicit),
                               purpose=PURPOSE, account_id=account_id, fan_id=fan_id, temperature=TEMPERATURE)
    except run_slot.SlotLost:
        raise
    except Exception as e:  # noqa: BLE001 — any writer failure keeps the PPV on the template lines
        log.info("welcome bundle caption failed account=%s fan=%s: %s", account_id, fan_id, e)
        return list(FALLBACK_LINES), "template: writer failed"
    lines = parse_lines(getattr(res, "content", "") or "")
    if lines is None:
        return list(FALLBACK_LINES), "template: bad writer reply"
    if not explicit and any(claims(ln) for ln in lines):
        return list(FALLBACK_LINES), "template: content claim"
    if any(prices(ln) for ln in lines):
        return list(FALLBACK_LINES), "template: number"
    if any(third_person(ln) for ln in lines):
        return list(FALLBACK_LINES), "template: third person"
    if scan_offplatform("\n".join(lines), rivals=platforms.for_account(account_id).offplatform_rivals):
        return list(FALLBACK_LINES), "template: outbound guard"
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
