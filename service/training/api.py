from __future__ import annotations

import asyncio
import json
import logging
import random
from contextlib import asynccontextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, update

from auth import assert_account_owned, get_request_user
from chatters import get_request_chatter
from db.engine import get_session
from db.training_models import (TrainingAssignment, TrainingEvaluation, TrainingMessage, TrainingNote,
                                 TrainingSession, TrainingSupervisor)

from . import calibration as cal
from . import agency, coach, custom, demo, engine, fan_writer, meter, practice, reader, realfan, scoring, shadow, store
from .catalog import (FAN_TYPES, PRESET_BY_ID, SCENARIOS, clamp_difficulty, fan_of, min_ready, partial_dials, public,
                      required_heat, scenario_of)
from .features import Line, read_turn

log = logging.getLogger("of-relay.training.api")

MAX_TEXT = 1000
PRICE_MIN, PRICE_MAX = 300, 20000
PRACTICE_MSG_CAP = 200
DAILY_SESSION_CAP = 60
SCORING_LEASE = timedelta(minutes=3)
HIRING_CLAIM_LEASE = timedelta(minutes=3)
TRAINER_ROLES = {"trainer", "admin"}
_locks: dict[int, list] = {}
_req_actor: ContextVar[Actor | None] = ContextVar("training_req_actor", default=None)


@dataclass(frozen=True)
class Actor:
    agency: str
    key: str
    name: str
    role: str

    @property
    def trainer(self) -> bool:
        return self.role in ("owner", "trainer")


async def _training_on(agency_id: str) -> None:
    from settings_api import applied_blob
    async with get_session() as s:
        if (await applied_blob(s, agency_id, "flags")).get("training", True) is not True:
            raise HTTPException(403, "Training is not available for this account")


async def gate():
    a = await _who()
    await _training_on(a.agency)
    agency.use(a.agency)
    await _config(a.agency)
    tok = _req_actor.set(a)
    try:
        yield
    finally:
        _req_actor.reset(tok)


router = APIRouter(dependencies=[Depends(gate)])


async def actor() -> Actor:
    if (ap := applicant.get()) is not None:
        await _training_on(ap.agency)
        agency.use(ap.agency)
        await _config(ap.agency)
        return ap
    if (cached := _req_actor.get()) is not None:
        return cached
    a = await _who()
    await _training_on(a.agency)
    agency.use(a.agency)
    await _config(a.agency)
    return a


applicant: ContextVar[Actor | None] = ContextVar("training_applicant", default=None)


async def _who() -> Actor:
    if (ap := applicant.get()) is not None:
        return ap
    user = get_request_user()
    if user is not None:
        return Actor(user.id, f"owner:{user.id}", user.username or "Owner", "owner")
    chatter = get_request_chatter()
    if chatter is None:
        raise HTTPException(401, "sign in required")
    if not chatter.owner_user_ids:
        raise HTTPException(403, "chatter is not linked to an agency")
    from agency_context import agency_contexts
    from auth import split_account_ids
    from permissions import _role, require_permission
    from relay_host import request_account_header
    from settings_api import applied_blob
    ctxs = {}
    for one in split_account_ids(request_account_header()) or [None]:
        for ctx in await agency_contexts(account_id=one):
            ctxs.setdefault(ctx.agency_user_id, ctx)
    picked, refusal = None, None
    async with get_session() as s:
        for ctx in ctxs.values():
            roles = await applied_blob(s, ctx.agency_user_id, "roles")
            try:
                require_permission(ctx, roles, ("/training",), "/admin/training")
            except HTTPException as exc:
                refusal = refusal or exc
                continue
            if (await applied_blob(s, ctx.agency_user_id, "flags")).get("training", True) is not True:
                refusal = refusal or HTTPException(403, "Training is not available for this account")
                continue
            rid = ((_role(roles, ctx.employee_id) or {}).get("id") or "")
            if rid in TRAINER_ROLES:
                picked = (ctx, "trainer")
                break
            if picked is None:
                picked = (ctx, "trainee")
    if picked is None:
        raise refusal or HTTPException(403, "Training is not available for this account")
    ctx, role = picked
    return Actor(ctx.agency_user_id, f"chatter:{chatter.id}", chatter.display_name or chatter.username, role)


def _now() -> datetime:
    return datetime.utcnow()


def _iso(d: datetime | None) -> str | None:
    return d.isoformat(timespec="milliseconds") + "Z" if d else None


async def _config(agency: str) -> dict:
    stored = await store.read(agency)
    demo.use(stored.get("full_version"))
    return practice.merged(stored)


async def _session(sid: int, a: Actor, *, write: bool = False) -> TrainingSession:
    async with get_session() as s:
        row = await s.get(TrainingSession, sid)
    if row is None or row.agency_user_id != a.agency:
        raise HTTPException(404, "no such practice chat")
    if row.trainee_key != a.key and (write or not a.trainer):
        raise HTTPException(404 if not a.trainer else 403, "not your practice chat")
    return row


async def _lines(sid: int) -> list[TrainingMessage]:
    async with get_session() as s:
        return list((await s.execute(select(TrainingMessage).where(TrainingMessage.session_id == sid)
                                     .order_by(TrainingMessage.visible_at, TrainingMessage.id))).scalars())


def _as_dict(m: TrainingMessage, row: TrainingSession | None = None) -> dict:
    turn = m.turn
    if (turn == 0 and row is not None and row.scenario == "scam_refund" and m.visible_at and row.created_at
            and m.visible_at < row.created_at - timedelta(minutes=1)):
        turn = -1
    return {"id": m.id, "side": m.side, "text": m.text or "", "media": json.loads(m.media_json or "[]"),
            "price_cents": m.price_cents or 0, "ppv_status": m.ppv_status,
            "block": json.loads(m.block_json) if m.block_json else None, "created_at": m.visible_at,
            "visible_at": m.visible_at, "turn": turn}


def _wire_msg(d: dict, *, reveal: bool) -> dict:
    status = d["ppv_status"]
    if status == "ignored" and not reveal:
        status = "locked"
    return {"id": d["id"], "side": d["side"], "text": d["text"], "media": d["media"],
            "price_cents": d["price_cents"], "ppv_status": status, "block": d["block"],
            "created_at": _iso(d["created_at"])}


async def _wire(row: TrainingSession, a: Actor) -> dict:
    now = _now()
    scored = row.status == "scored"
    lines = [_as_dict(m) for m in await _lines(row.id)]
    shown = [d for d in lines if scored or d["visible_at"] <= now]
    hidden = [d for d in lines if not scored and d["visible_at"] > now]
    st = json.loads(row.state_json)
    out = {
        "id": row.id, "trainee": row.trainee_name, "scenario": row.scenario, "fan_type": row.fan_type,
        **_labels(row, st),
        "difficulty": clamp_difficulty(json.loads(row.difficulty_json)), "status": row.status, "writer": row.writer,
        "fan_name": st.get("name"), "created_at": _iso(row.created_at),
        "messages": [_wire_msg(d, reveal=scored) for d in shown],
        "fan_pending": bool(hidden), "next_visible_at": _iso(min(d["visible_at"] for d in hidden)) if hidden else None,
        "fan_left": st.get("mood") == "gone",
        "score": json.loads(row.score_json) if row.score_json else None,
        "mine": row.trainee_key == a.key,
        "hints_used": len(st.get("hints") or []),
        "scoring_stalled": bool(row.status in ("scoring", "ending") and row.updated_at and row.updated_at < now - SCORING_LEASE),
    }
    if a.trainer and not demo.on() and (row.trainee_key != a.key or scored):
        _add_mood(out["messages"], [d for d in shown], st)
    live = _live_meter(st, shown, trainer=a.trainer)
    if live and not (st.get("meter_hidden") and row.trainee_key == a.key and row.status != "scored"):
        out["meter"] = live
    if st.get("meter_hidden"):
        out["meter_hidden"] = True
    if st.get("assignment_id"):
        out["assignment_id"] = st["assignment_id"]
    if st.get("shift"):
        out["shift"] = {"id": st["shift"]["id"], "ends_at": st["shift"]["ends_at"] + "Z"}
    if st.get("hiring"):
        out["hiring"] = True
    if st.get("live_fan"):
        out["live_fan"] = st["live_fan"]["name"]
        out["plays_fan"] = st["live_fan"]["key"] == a.key
    if scored:
        out["goal"] = scenario_of(st).goal if st else ""
        async with get_session() as s:
            evs = list((await s.execute(select(TrainingEvaluation).where(TrainingEvaluation.session_id == row.id)
                                        .order_by(TrainingEvaluation.id))).scalars())
        out["evaluations"] = [{"id": e.id, "rubric_version": e.rubric_version, "total": e.score_total,
                               "created_at": _iso(e.created_at), "score": json.loads(e.score_json)} for e in evs]
    if scored and a.trainer:
        out["fan_state"] = {"log": st.get("log"), "budget": st.get("budget"), "spent": st.get("spent")}
    return out


def _add_mood(wired: list[dict], lines: list[dict], st: dict) -> None:
    by_turn = {e.get("turn"): e for e in st.get("log") or []}
    diff = st.get("difficulty") or {}
    need_ready, need_heat = min_ready(diff, meter_on=meter.active(st)), required_heat(diff)
    seen: set = set()
    metered = [e for e in st.get("log") or [] if e.get("bars") and "ready" in e["bars"]]
    prev_of = {e["turn"]: p for p, e in zip([None] + metered, metered)}
    for w, d in zip(wired, lines):
        e = by_turn.get(d.get("turn"))
        if w["side"] != "fan" or e is None or d.get("turn") in seen:
            continue
        seen.add(d.get("turn"))
        after = e.get("after") or {}
        w["mood"] = {"earned_buy": (after.get("readiness") or 0) >= need_ready and (after.get("heat") or 0) >= need_heat,
                     "moves": [m.get("move") for m in e.get("moves") or [] if m.get("move")]}
        if e.get("bars"):
            w["mood"]["point"] = coach.line_point(e)
            p = prev_of.get(e.get("turn"))
            w["mood"]["moved"] = meter.moved(p.get("why_meter") or {}, e.get("why_meter") or {}) if p else []


def _live_meter(st: dict, shown: list[dict], *, trainer: bool) -> dict | None:
    if demo.on() or not meter.active(st):
        return None
    turns = {d.get("turn") for d in shown if d["side"] == "fan" and d.get("turn")}
    seen = [e for e in st.get("log") or [] if e.get("bars") and "ready" in e["bars"] and e.get("turn") in turns]
    if not seen:
        b = meter.bars(st)
        out = {k: b[k] for k in ("mood", "ready", "staying", "desire", "trust")}
        out["turn"] = 0
        if trainer:
            out.update({"chance": b["chance"], "moved": [], "line": []})
        return out
    e = seen[-1]
    out = {k: e["bars"][k] for k in ("mood", "ready", "staying", "desire", "trust")}
    out["turn"] = e["turn"]
    if trainer:
        prev = seen[-2] if len(seen) > 1 else None
        out["chance"] = e["bars"]["chance"]
        out["moved"] = meter.moved((prev or {}).get("why_meter") or {}, e.get("why_meter") or {}) if prev else []
        out["line"] = [{"turn": x["turn"], "mood": x["bars"]["mood"], "chance": x["bars"]["chance"]} for x in seen]
    return out


def _labels(row: TrainingSession, st: dict) -> dict:
    try:
        return {"scenario_label": scenario_of(st).label, "fan_label": fan_of(st).label}
    except (KeyError, TypeError):
        sc, ft = SCENARIOS.get(row.scenario), FAN_TYPES.get(row.fan_type)
        return {"scenario_label": sc.label if sc else row.scenario, "fan_label": ft.label if ft else row.fan_type}


async def _save(row_id: int, *, db=None, **vals) -> None:
    async with nullcontext(db) if db is not None else get_session() as s:
        row = await s.get(TrainingSession, row_id)
        for k, v in vals.items():
            setattr(row, k, v)
        row.updated_at = _now()


async def _add_fan_lines(sid: int, turn: int, lines: list[str], start: datetime, st: dict,
                         *, system: str | None = None, fixed_delay: float | None = None,
                         db=None) -> datetime | None:
    r = random.Random(f"{st['seed']}:{st['turn']}:delay")
    t = start
    last = None
    async with nullcontext(db) if db is not None else get_session() as s:
        if system:
            t0 = start + timedelta(seconds=(fixed_delay or 0) - 0.05)
            s.add(TrainingMessage(session_id=sid, side="system", text=system, price_cents=0, turn=turn,
                                  visible_at=t0, created_at=_now()))
        for i, text in enumerate(lines):
            if fixed_delay is not None and i == 0:
                t = start + timedelta(seconds=fixed_delay)
            else:
                t = t + timedelta(seconds=cal.reply_delay_s(r.random(), len(text)) if i == 0
                                  else cal.TYPING_S_PER_CHAR * len(text) + 1.0)
            s.add(TrainingMessage(session_id=sid, side="fan", text=text, price_cents=0, turn=turn,
                                  visible_at=t, created_at=_now()))
            last = t
    return last


@router.get("/admin/training/catalog")
async def get_catalog() -> dict[str, Any]:
    a = await actor()
    cfg = await _config(a.agency)
    return {"me": {"role": a.role, "name": a.name, "key": a.key}, "persona": cfg["persona"], **public(cfg, trainer=a.trainer),
            "scripts": cfg["scripts"], "vault": cfg["vault"],
            "writer": fan_writer.mode(), "demo": demo.info(), "shadow": "jev" if await shadow.agency_key(a.agency) else "fan_state"}


class _PracticeBody(BaseModel):
    persona: dict | None = None
    scripts: list | None = None


@router.put("/admin/training/practice")
async def put_practice(body: _PracticeBody = Body(...)) -> dict[str, Any]:
    a = await actor()
    if not a.trainer:
        raise HTTPException(403, "only a trainer can change the practice creator")
    persona = None
    if body.persona is not None:
        name = str(body.persona.get("name") or "").strip()[:40]
        if not name:
            raise HTTPException(422, "persona.name is required")
        persona = {"name": name, "bio": str(body.persona.get("bio") or "")[:600]}

    def change(cur: dict) -> dict:
        if persona is not None:
            cur["persona"] = persona
        if body.scripts is not None:
            norm = practice.copy_scripts(body.scripts, [], cur["persona"]["name"])
            if body.scripts and not norm:
                raise HTTPException(422, "scripts must contain valid blocks")
            cur["scripts"] = norm
        return {"persona": cur["persona"], "scripts": cur["scripts"]}
    return await _edit(a.agency, change)


async def _edit(agency: str, change) -> Any:
    def run(d: dict) -> Any:
        cur = practice.merged(d)
        out = change(cur)
        d.update(persona=cur["persona"], scripts=cur["scripts"], fans=cur["fans"], scenarios=cur["scenarios"])
        return out
    return await store.edit(agency, run)


class _CopyBody(BaseModel):
    account_id: str


@router.post("/admin/training/practice/copy-scripts")
async def copy_scripts(body: _CopyBody = Body(...)) -> dict[str, Any]:
    """Practice copies of one Creator's Full AI scripts (Live side), her name and media swapped out.
    Reads that Creator's config only; writes only the Agency's training config."""
    a = await actor()
    if not a.trainer:
        raise HTTPException(403, "only a trainer can copy scripts")
    await _require_live_pages(a, ("/full-ai-chatter",), "/admin/training/practice/copy-scripts", body.account_id)
    assert_account_owned(body.account_id)
    from automations import full_ai_turn
    from db.models import Account, UserAccount
    if get_request_user() is None:
        async with get_session() as s:
            held = await s.scalar(select(UserAccount.account_id).where(
                UserAccount.user_id == a.agency, UserAccount.account_id == body.account_id))
            allowed = await _granted_in(s, a.agency)
        if held is None or not allowed(body.account_id):
            raise HTTPException(403, "not your account")
    stored = await full_ai_turn.stored_config(body.account_id)
    scripts = ((stored or {}).get("checkpoint") or {}).get("scripts") or []
    async with get_session() as s:
        acct = await s.get(Account, body.account_id)
    names = [n for n in (getattr(acct, "nickname", None), getattr(acct, "username", None)) if n]

    def change(cur: dict) -> list:
        copied = practice.copy_scripts(scripts, names, cur["persona"]["name"])
        if not copied:
            raise HTTPException(422, "that creator has no Full AI scripts to copy")
        cur["scripts"] = copied
        return copied
    return {"scripts": await _edit(a.agency, change)}


async def _trainer(what: str) -> Actor:
    a = await actor()
    if not a.trainer:
        raise HTTPException(403, f"only a trainer can change custom {what}")
    return a


@router.post("/admin/training/fans")
async def put_fan(body: dict = Body(...)) -> dict[str, Any]:
    """Create a custom fan, or update the one with this `id`."""
    a = await _trainer("fans")

    def change(cur: dict) -> dict:
        try:
            fan = custom.fan(body, cur["fans"])
        except ValueError as e:
            raise HTTPException(422, str(e))
        if fan["id"].startswith(realfan.ID_PREFIX):
            managed = str(body.get("id") or "").startswith(realfan.ID_PREFIX)
            raise HTTPException(403 if managed else 422,
                                "real-fan fans are managed by the operator" if managed else "pick another name")
        cur["fans"] = custom.upsert(cur["fans"], fan)
        return fan
    return {"fan": await _edit(a.agency, change)}


@router.delete("/admin/training/fans/{fid}")
async def delete_fan(fid: str) -> dict[str, Any]:
    """Existing sessions keep their snapshot; custom scenarios pointing at him lose their default fan."""
    a = await _trainer("fans")
    if fid.startswith(realfan.ID_PREFIX):
        raise HTTPException(403, "real-fan fans are managed by the operator")

    def change(cur: dict) -> None:
        if fid not in {f["id"] for f in cur["fans"]}:
            raise HTTPException(404, "no such custom fan")
        cur["fans"] = [f for f in cur["fans"] if f["id"] != fid]
        cur["scenarios"] = [{**s, "fan_type": None} if s.get("fan_type") == fid else s for s in cur["scenarios"]]
    await _edit(a.agency, change)
    return {"deleted": fid}


@router.post("/admin/training/scenarios")
async def put_scenario(body: dict = Body(...)) -> dict[str, Any]:
    """Create a custom scenario, or update the one with this `id`."""
    a = await _trainer("scenarios")

    def change(cur: dict) -> dict:
        try:
            sc = custom.scenario(body, cur["scenarios"], {f["id"] for f in cur["fans"]})
        except ValueError as e:
            raise HTTPException(422, str(e))
        if sc["id"].startswith(realfan.ID_PREFIX):
            managed = str(body.get("id") or "").startswith(realfan.ID_PREFIX)
            raise HTTPException(403 if managed else 422,
                                "real-fan scenarios are managed by the operator" if managed else "pick another name")
        cur["scenarios"] = custom.upsert(cur["scenarios"], sc)
        return sc
    return {"scenario": await _edit(a.agency, change)}


@router.delete("/admin/training/scenarios/{sid}")
async def delete_scenario(sid: str) -> dict[str, Any]:
    a = await _trainer("scenarios")
    if sid.startswith(realfan.ID_PREFIX):
        raise HTTPException(403, "real-fan scenarios are managed by the operator")

    def change(cur: dict) -> None:
        if sid not in {s["id"] for s in cur["scenarios"]}:
            raise HTTPException(404, "no such custom scenario")
        cur["scenarios"] = [s for s in cur["scenarios"] if s["id"] != sid]
    await _edit(a.agency, change)
    return {"deleted": sid}


class _NewBody(BaseModel):
    scenario: str = ""
    fan_type: str | None = None
    difficulty: dict | None = None
    preset: str | None = None
    meter_hidden: bool = False
    assignment: int | None = None
    live_for: str | None = None


async def _assert_session_quota_in_tx(s, a: Actor, count: int = 1) -> None:
    if a.role == "owner" or applicant.get() is not None:
        return
    since = _now() - timedelta(hours=24)
    recent = await s.scalar(select(func.count()).select_from(TrainingSession).where(
        TrainingSession.agency_user_id == a.agency, TrainingSession.trainee_key == a.key,
        TrainingSession.created_at >= since))
    if (recent or 0) + count > DAILY_SESSION_CAP:
        raise HTTPException(429, "Daily practice chat limit reached. Try again tomorrow")


async def _has_pending_hiring(a: Actor) -> bool:
    if a.trainer or applicant.get() is not None:
        return False
    entries, _ = await _hiring(a.agency)
    mine = next((x for x in entries if x.get("trainee_key") == a.key), None)
    if mine is None:
        return False
    sid = mine.get("session_id")
    if not sid:
        return True
    async with get_session() as s:
        row = await s.get(TrainingSession, sid)
    return row is None or row.status != "scored"


@router.post("/admin/training/sessions")
async def new_session(body: _NewBody = Body(...)) -> dict[str, Any]:
    """Built-in or custom (this Agency's) scenario and fan. Difficulty = defaults, then the `preset`, then a
    custom scenario's dials, then the explicit `difficulty` keys."""
    return await _create_session(body, for_hiring=False)


async def _write_opener_safely(sid: int, a: Actor, c_sc: dict | None, st: dict, now: datetime,
                               cfg: dict, live: dict | None) -> None:
    opening = (c_sc or {}).get("opening_line")
    if live is not None:
        lines, writer = ([opening] if opening else []), "live"
    elif opening:
        lines, writer = [opening], fan_writer.mode()
    else:
        lines, writer = await fan_writer.write(st, engine.opener_moves(st), [], cfg["persona"])
    async with _lock(sid):
        row = await _session(sid, a)
        cur_st = _state(row)
        if row.status != "active" or cur_st.get("answered_id", 0) > 0 or cur_st.get("log"):
            return
        existing_lines = await _lines(sid)
        if any(m.side == "fan" or (m.side == "trainee" and m.turn >= 0) for m in existing_lines):
            return
        if lines:
            await _add_fan_lines(sid, 0, lines, now, st, fixed_delay=1.5)
        if meter.active(st):
            meter.observe_fan(st, lines)
        await _save(sid, state_json=json.dumps(st), writer=writer)


async def _create_session(body: _NewBody, *, for_hiring: bool = False,
                          shift_meta: dict | None = None) -> dict[str, Any]:
    a = await actor()
    if not for_hiring and body.live_for is None:
        if await _has_pending_hiring(a):
            raise HTTPException(403, "finish your hiring test first")
    cfg = await _config(a.agency)
    owner_key, owner_name, live = a.key, a.name, None
    if body.live_for is not None:
        _need_trainer(a)
        person = next((p for p in await _team(a) if p["key"] == body.live_for), None)
        if person is None or body.live_for == a.key:
            raise HTTPException(422, "pick someone in this Agency to chat with")
        owner_key, owner_name, live = person["key"], person["name"], {"key": a.key, "name": a.name}
    asg_id = body.assignment
    if asg_id is not None:
        _need_full()
    from db.of_writer import immediate_session
    now = _now()
    async with immediate_session() as s:
        if not for_hiring and body.live_for is None:
            await _assert_session_quota_in_tx(s, a, 1)
        if asg_id is not None:
            assignment = await s.get(TrainingAssignment, asg_id)
            if assignment is None or assignment.agency_user_id != a.agency or assignment.trainee_key != a.key:
                raise HTTPException(404, "no such drill for you")
            if assignment.status == "done":
                raise HTTPException(409, "this drill is done")
            if assignment.status == "started" and assignment.session_id:
                existing = await s.get(TrainingSession, assignment.session_id)
                if existing is not None and existing.agency_user_id == a.agency:
                    return await _wire(existing, a)
            eff = _NewBody(scenario=assignment.scenario, fan_type=assignment.fan_type,
                           difficulty=json.loads(assignment.difficulty_json) if assignment.difficulty_json else None,
                           meter_hidden=bool(assignment.meter_hidden))
            c_sc, fan_id, diff, st = _prepare_session_state(eff, cfg, live=live, asg_id=asg_id,
                                                            for_hiring=for_hiring, shift_meta=shift_meta)
            sid = await _insert_session_row(s, a.agency, owner_key, owner_name, eff.scenario, fan_id, diff, st, now)
            assignment.status, assignment.session_id = "started", sid
        else:
            c_sc, fan_id, diff, st = _prepare_session_state(body, cfg, live=live, asg_id=None,
                                                            for_hiring=for_hiring, shift_meta=shift_meta)
            sid = await _insert_session_row(s, a.agency, owner_key, owner_name, body.scenario, fan_id, diff, st, now)
    await _write_opener_safely(sid, a, c_sc, st, now, cfg, live)
    return await _wire(await _session(sid, a), a)


def _prepare_session_state(body: _NewBody, cfg: dict, *, live: dict | None, asg_id: int | None,
                           for_hiring: bool = False, shift_meta: dict | None = None):
    c_sc = next((s for s in cfg["scenarios"] if s["id"] == body.scenario), None)
    if body.scenario not in SCENARIOS and c_sc is None:
        raise HTTPException(422, "unknown scenario")
    fan_id = body.fan_type or (c_sc or {}).get("fan_type")
    c_fan = next((f for f in cfg["fans"] if f["id"] == fan_id), None)
    if fan_id not in FAN_TYPES and c_fan is None:
        raise HTTPException(422, "unknown fan type")
    if body.preset is not None and body.preset not in PRESET_BY_ID:
        raise HTTPException(422, "unknown preset")
    diff = clamp_difficulty({**(PRESET_BY_ID[body.preset]["values"] if body.preset else {}),
                             **partial_dials((c_sc or {}).get("dials")), **partial_dials(body.difficulty)})
    seed = random.randrange(1, 2**31 - 1)
    st = engine.init_state(fan_id, body.scenario, diff, seed, custom_fan=c_fan, custom_scenario=c_sc)
    if reader.enabled() and live is None:
        meter.init(st)
    realfan.start(st)
    if meter.active(st):
        st["readiness"] = engine._readiness(st)
    if body.meter_hidden and not demo.on():
        st["meter_hidden"] = True
    if asg_id is not None:
        st["assignment_id"] = asg_id
    if live is not None:
        st["live_fan"] = live
    if shift_meta is not None:
        st["shift"] = shift_meta
    if for_hiring:
        st["hiring"] = True
    st["answered_id"] = 0
    return c_sc, fan_id, diff, st


async def _insert_session_row(s, agency_id: str, owner_key: str, owner_name: str, scenario: str,
                              fan_id: str, diff: dict, st: dict, now: datetime) -> int:
    row = TrainingSession(agency_user_id=agency_id, trainee_key=owner_key, trainee_name=owner_name,
                          scenario=scenario, fan_type=fan_id, difficulty_json=json.dumps(diff),
                          seed=st["seed"], state_json=json.dumps(st), status="active", created_at=now, updated_at=now)
    s.add(row)
    await s.flush()
    sid = row.id
    if st["scenario"] == "scam_refund":
        t0 = now - timedelta(minutes=50)
        s.add(TrainingMessage(session_id=sid, side="system", text="Earlier today", price_cents=0,
                              turn=-1, visible_at=t0, created_at=t0))
        s.add(TrainingMessage(session_id=sid, side="trainee", text="just for you 😘", price_cents=2000,
                              media_json=json.dumps(["v1"]), ppv_status="unlocked", turn=-1,
                              visible_at=t0 + timedelta(seconds=1), created_at=t0))
    return sid


@router.get("/admin/training/sessions")
async def list_sessions(trainee: str | None = Query(None), scenario: str | None = Query(None),
                        fan_type: str | None = Query(None), status: str | None = Query(None),
                        supervised: bool = Query(False)) -> dict[str, Any]:
    """A trainer's Results list filters by trainee key, scenario, fan type, status (active | scored) and
    `supervised` (only the trainees this trainer supervises). A trainee always gets only their own chats."""
    a = await actor()
    q = select(TrainingSession).where(TrainingSession.agency_user_id == a.agency)
    sup: dict[str, str] = {}
    full = a.trainer and not demo.on()
    if not a.trainer:
        q = q.where(TrainingSession.trainee_key == a.key)
    elif full:
        sup = await _supervisors(a.agency)
        if trainee:
            q = q.where(TrainingSession.trainee_key == trainee)
        if supervised:
            mine = [k for k, v in sup.items() if v == a.key]
            q = q.where(TrainingSession.trainee_key.in_(mine or [""]))
    if scenario:
        q = q.where(TrainingSession.scenario == scenario)
    if fan_type:
        q = q.where(TrainingSession.fan_type == fan_type)
    if status in ("active", "scored"):
        q = q.where(TrainingSession.status == status)
    async with get_session() as s:
        rows = list((await s.execute(q.order_by(TrainingSession.created_at.desc()).limit(200))).scalars())
        notes: dict[int, int] = dict((await s.execute(
            select(TrainingNote.session_id, func.count()).where(TrainingNote.session_id.in_([r.id for r in rows]))
            .group_by(TrainingNote.session_id))).all()) if rows and full else {}
        msgs = (await s.execute(select(TrainingMessage.session_id, TrainingMessage.side, TrainingMessage.text,
                                       TrainingMessage.price_cents, TrainingMessage.media_json,
                                       TrainingMessage.visible_at, TrainingMessage.ppv_status)
                                .where(TrainingMessage.session_id.in_([r.id for r in rows]))
                                .order_by(TrainingMessage.visible_at, TrainingMessage.id))).all() if rows else []
    now = _now()
    last: dict[int, Any] = {}
    pending: set[int] = set()
    sales: dict[int, int] = {}
    for m in msgs:
        if m.ppv_status == "unlocked":
            sales[m.session_id] = sales.get(m.session_id, 0) + (m.price_cents or 0)
        if m.visible_at <= now:
            last[m.session_id] = m
        elif m.side == "fan":
            pending.add(m.session_id)
    out = []
    for r in rows:
        st = _state(r)
        m = last.get(r.id)
        out.append({"id": r.id, "trainee": r.trainee_name, "scenario": r.scenario, "fan_type": r.fan_type,
                    **_labels(r, st), "status": r.status, "score_total": r.score_total,
                    "created_at": _iso(r.created_at), "mine": r.trainee_key == a.key, "fan_name": st.get("name"),
                    "last_text": _preview(m) if m else None, "last_side": m.side if m else None,
                    "last_at": _iso(m.visible_at) if m else None, "sales_cents": sales.get(r.id, 0),
                    "fan_pending": r.id in pending and r.status != "scored"})
        if full:
            out[-1].update(trainee_key=r.trainee_key, supervisor_key=sup.get(r.trainee_key),
                           note_count=notes.get(r.id, 0))
    return {"sessions": out}


def _state(r: TrainingSession) -> dict:
    try:
        st = json.loads(r.state_json or "{}")
    except ValueError:
        return {}
    return st if isinstance(st, dict) else {}


def _preview(m) -> str:
    if (m.text or "").strip():
        return m.text
    if m.price_cents:
        return f"PPV ${m.price_cents / 100:g}"
    return "Media" if m.media_json and m.media_json != "[]" else ""


@router.get("/admin/training/sessions/{sid}")
async def get_one(sid: int) -> dict[str, Any]:
    a = await actor()
    return await _wire(await _session(sid, a), a)


class _MsgBody(BaseModel):
    text: str | None = None
    media: list | None = None
    price_cents: int | None = None
    block: dict | None = None


@router.post("/admin/training/sessions/{sid}/messages")
async def add_message(sid: int, body: _MsgBody = Body(...)) -> dict[str, Any]:
    a = await actor()
    row = await _session(sid, a, write=True)
    if row.status != "active":
        raise HTTPException(409, "this practice chat is finished")
    st_head = _state(row)
    shift = st_head.get("shift")
    if shift and _now() > datetime.fromisoformat(shift["ends_at"]):
        raise HTTPException(409, "the shift is over")
    text = (body.text or "").strip()
    if len(text) > MAX_TEXT:
        raise HTTPException(422, f"message over {MAX_TEXT} characters")
    media = practice.valid_media(body.media)
    if body.media and len(media) != len(body.media):
        raise HTTPException(422, "media must be practice vault items")
    price = int(body.price_cents or 0)
    if price and not media:
        raise HTTPException(422, "a priced message needs media")
    if price and not PRICE_MIN <= price <= PRICE_MAX:
        raise HTTPException(422, f"price must be ${PRICE_MIN // 100} to ${PRICE_MAX // 100}")
    if not text and not media:
        raise HTTPException(422, "empty message")
    block = None
    if body.block is not None:
        cfg = await _config(a.agency)
        if not isinstance(body.block.get("n"), int) or \
                practice.find_block(cfg, str(body.block.get("script")), body.block["n"]) is None:
            raise HTTPException(422, "unknown script block")
        block = {"script": str(body.block["script"]), "n": body.block["n"]}
    now = _now()
    from db.of_writer import immediate_session
    from . import hire
    async with immediate_session() as s:
        if (await s.scalar(select(TrainingSession.status).where(TrainingSession.id == sid))) != "active":
            raise HTTPException(409, "this practice chat is finished")
        sent = await s.scalar(select(func.count()).select_from(TrainingMessage).where(
            TrainingMessage.session_id == sid, TrainingMessage.side == "trainee", TrainingMessage.turn >= 0))
        if demo.on() and sent >= demo.MSG_CAP:
            raise HTTPException(409, demo.LIMIT_DETAIL)
        if (row.trainee_key.startswith("applicant:") or st_head.get("hiring")) and sent >= hire.MSG_CAP:
            raise HTTPException(409, hire.CAP_DETAIL)
        if sent >= PRACTICE_MSG_CAP:
            raise HTTPException(409, f"That's the {PRACTICE_MSG_CAP}-message limit for one practice chat. End and score it when ready")
        m = TrainingMessage(session_id=sid, side="trainee", text=text, media_json=json.dumps(media) if media else None,
                            price_cents=price, ppv_status="locked" if price else None,
                            block_json=json.dumps(block) if block else None, turn=0, visible_at=now, created_at=now)
        s.add(m)
        await s.flush()
        out = _as_dict(m)
    return {"message": _wire_msg(out, reveal=False)}


@asynccontextmanager
async def _lock(sid: int):
    slot = _locks.get(sid)
    if slot is None:
        slot = [asyncio.Lock(), 0]
        _locks[sid] = slot
    slot[1] += 1
    try:
        async with slot[0]:
            yield
    finally:
        slot[1] -= 1
        if slot[1] <= 0 and _locks.get(sid) is slot:
            _locks.pop(sid, None)


async def _run_fan_turn_locked(sid: int, row: TrainingSession, a: Actor, *, immediate_visible: bool = False,
                               allow_ending: bool = False) -> dict[str, Any]:
    if row.status != "active" and not (allow_ending and row.status == "ending"):
        return {"scheduled": 0, "next_visible_at": None}
    st = _state(row)
    if not st or st.get("live_fan"):
        return {"scheduled": 0, "next_visible_at": None}
    lines = [_as_dict(m, row) for m in await _lines(sid)]
    answered = st.get("answered_id", 0)
    new = [d for d in lines if d["side"] == "trainee" and d["turn"] >= 0 and d["id"] > answered]
    if not new:
        return {"scheduled": 0, "next_visible_at": None}
    now = _now()
    fl = st["flags"]
    away_until = fl.get("away_until")
    fl["away"] = bool(away_until and now < datetime.fromisoformat(away_until))
    before = [d for d in lines if d["id"] not in {x["id"] for x in new}]
    tail = []
    for d in reversed(before):
        if d["side"] == "trainee":
            break
        if d["side"] == "fan":
            tail.append(d["text"])
    fan_last = "\n".join(reversed(tail))
    turn = read_turn([Line(d["id"], d["text"], d["price_cents"], d["media"], d["block"]) for d in new],
                     [d["text"] for d in before if d["side"] == "trainee" and d["turn"] >= 0], fan_last)
    used_facts = None
    if meter.active(st):
        facts = await reader.read(before, new)
        if facts is not None:
            turn = reader.merge(turn, facts)
        used_facts = facts if facts is not None else reader.facts_from_turn(turn)
        meter.observe_her_turn(st, used_facts)
        st["readiness"] = engine._readiness(st)
    st, moves = engine.step(st, turn, fan_last=fan_last)
    if used_facts is not None and st["log"]:
        st["log"][-1]["facts"] = used_facts
    st["answered_id"] = max(d["id"] for d in new)
    res = (st["log"][-1].get("ppv") or []) if st["log"] else []
    if meter.active(st):
        for p in res:
            meter.observe_set(st, p.get("outcome") == "unlocked")
    cfg = await _config(a.agency)
    history = [d for d in lines if d["visible_at"] <= now or d["side"] != "fan"]
    texts, writer = await fan_writer.write(st, moves, history, cfg["persona"])
    ghost = any(m["move"] == "ghost" for m in moves) and not immediate_visible
    back = (await fan_writer.write(st, [{"move": "return"}], history, cfg["persona"]))[0] if ghost else []
    if meter.active(st):
        meter.observe_fan(st, texts + back)
    async with get_session() as s:
        for p in res:
            m = await s.get(TrainingMessage, p["id"])
            if m is not None and m.session_id == sid:
                m.ppv_status = p["outcome"]
        if immediate_visible:
            last = None
            for i, text in enumerate(texts):
                t = now - timedelta(milliseconds=len(texts) - i)
                s.add(TrainingMessage(session_id=sid, side="fan", text=text, price_cents=0, turn=st["turn"],
                                      visible_at=t, created_at=now))
                last = t
        else:
            last = await _add_fan_lines(sid, st["turn"], texts, now, st, db=s) if texts else None
            if ghost:
                last = await _add_fan_lines(sid, st["turn"], back, now, st, system="A few hours later",
                                            fixed_delay=cal.RETURN_DELAY_S, db=s)
                fl["away_until"] = (now + timedelta(seconds=cal.RETURN_DELAY_S)).isoformat()
        st["log"][-1]["writer"] = writer
        await _save(sid, db=s, state_json=json.dumps(st), writer=writer if writer != "none" else row.writer)
    return {"scheduled": len(texts) + (1 if ghost else 0), "next_visible_at": _iso(last)}


@router.post("/admin/training/sessions/{sid}/fan-turn")
async def fan_turn(sid: int) -> dict[str, Any]:
    """The fan answers everything the trainee sent since he last spoke. Idempotent."""
    a = await actor()
    await _session(sid, a, write=True)
    async with _lock(sid):
        row = await _session(sid, a, write=True)
        return await _run_fan_turn_locked(sid, row, a, immediate_visible=False)


@router.post("/admin/training/sessions/{sid}/skip-wait")
async def skip_wait(sid: int) -> dict[str, Any]:
    a = await actor()
    await _session(sid, a, write=True)
    async with _lock(sid):
        row = await _session(sid, a, write=True)
        now = _now()
        async with get_session() as s:
            pend = list((await s.execute(select(TrainingMessage).where(
                TrainingMessage.session_id == sid, TrainingMessage.visible_at > now)
                .order_by(TrainingMessage.visible_at))).scalars())
            for i, m in enumerate(pend):
                m.visible_at = now - timedelta(milliseconds=(len(pend) - i))
        st = json.loads(row.state_json)
        if st.get("flags", {}).get("away_until"):
            st["flags"]["away_until"] = now.isoformat()
            await _save(sid, state_json=json.dumps(st))
    return await _wire(await _session(sid, a), a)


async def _evaluate(sid: int, row: TrainingSession, agency_id: str) -> dict:
    st = json.loads(row.state_json)
    lines = [d for d in (_as_dict(m, row) for m in await _lines(sid))
             if row.status == "scored" or d["visible_at"] <= _now()]
    turns = shadow.turns_of(lines)
    fallback = shadow.state_routes(turns, st.get("log") or [])
    routes = await shadow.jev_routes(turns, agency_id)
    source = "jev" if routes is not None else "fan_state"
    routes = (routes or []) + fallback[len(routes or []):]
    cfg = await _config(agency_id)
    sc = await scoring.score(lines, st, cfg["persona"], routes, source)
    if not demo.on():
        try:
            coaching = await coach.build(st, cfg["persona"], lines, sc["revenue_cents"])
        except Exception:
            log.exception("training coach failed; the score stands without it")
            coaching = None
        if coaching:
            sc["coach"] = coaching
            top = scoring.top_from_coach(coaching, sc["feedback"])
            if top:
                sc["top_moment"] = top
    return sc


async def _close_and_finish_locked(sid: int, a: Actor) -> dict | None:
    from db.of_writer import immediate_session
    now = _now()
    stale = now - SCORING_LEASE
    async with immediate_session() as s:
        claimed = (await s.execute(update(TrainingSession).where(
            TrainingSession.id == sid,
            or_(TrainingSession.status == "active",
                (TrainingSession.status.in_(("ending", "scoring"))) & (TrainingSession.updated_at < stale)),
        ).values(status="ending", updated_at=now))).rowcount
    if not claimed:
        return None
    try:
        row = await _session(sid, a)
        await _run_fan_turn_locked(sid, row, a, immediate_visible=True, allow_ending=True)
        row = await _session(sid, a)
        async with immediate_session() as s:
            await s.execute(update(TrainingSession).where(
                TrainingSession.id == sid, TrainingSession.status == "ending",
            ).values(status="scoring", updated_at=_now()))
        sc = await _evaluate(sid, row, a.agency)
        aid = _state(row).get("assignment_id")
        done_at = _now()
        async with get_session() as s:
            await _save(sid, db=s, status="scored", score_json=json.dumps(sc), score_total=sc["total"], ended_at=done_at)
            if aid:
                asg = await s.get(TrainingAssignment, aid)
                if asg is not None and asg.session_id == sid:
                    asg.status, asg.score_total, asg.done_at = "done", sc["total"], done_at
    except BaseException:
        try:
            await _save(sid, status="active")
        except Exception:
            log.exception("training: failed to restore active status after scoring error (sid=%s)", sid)
        raise
    return sc


@router.post("/admin/training/sessions/{sid}/end")
async def end_session(sid: int) -> dict[str, Any]:
    a = await actor()
    pre = await _session(sid, a)
    if pre.trainee_key != a.key and _live_fan_key(pre) != a.key and not (a.trainer and pre.status in ("scoring", "ending")):
        raise HTTPException(403, "not your practice chat")
    async with _lock(sid):
        row = await _session(sid, a)
        if row.trainee_key != a.key and _live_fan_key(row) != a.key and not (a.trainer and row.status in ("scoring", "ending")):
            raise HTTPException(403, "not your practice chat")
        if row.status == "active" or (row.status in ("scoring", "ending") and row.updated_at < _now() - SCORING_LEASE):
            await _close_and_finish_locked(sid, a)
    return await _wire(await _session(sid, a), a)


@router.post("/admin/training/sessions/{sid}/evaluate")
async def reevaluate(sid: int) -> dict[str, Any]:
    """Trainer: evaluate a scored chat again on the current rubric. The original score stays as it was (a
    historical record); the new one is its own `training_evaluations` row."""
    a = await actor()
    if not a.trainer:
        raise HTTPException(403, "only a trainer can re-evaluate a chat")
    row = await _session(sid, a)
    if row.status != "scored":
        raise HTTPException(409, "end and score the chat first")
    sc = await _evaluate(sid, row, a.agency)
    async with get_session() as s:
        s.add(TrainingEvaluation(session_id=sid, rubric_version=sc["rubric_version"], score_total=sc["total"],
                                 score_json=json.dumps(sc), created_by=a.key, created_at=_now()))
    return await _wire(await _session(sid, a), a)


MAX_NOTE = 1000


def _need_trainer(a: Actor) -> None:
    if not a.trainer:
        raise HTTPException(403, "trainers only")
    _need_full()


def _need_full() -> None:
    if demo.on():
        raise HTTPException(403, "part of the full version of Training")


async def _supervisors(agency: str) -> dict[str, str]:
    async with get_session() as s:
        rows = (await s.execute(select(TrainingSupervisor).where(TrainingSupervisor.agency_user_id == agency))).scalars()
        return {r.trainee_key: r.supervisor_key for r in rows}


def _note_wire(n: TrainingNote, a: Actor) -> dict:
    return {"id": n.id, "message_id": n.message_id, "text": n.text, "author": n.author_name,
            "mine": n.author_key == a.key, "created_at": _iso(n.created_at)}


@router.get("/admin/training/sessions/{sid}/notes")
async def list_notes(sid: int) -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    row = await _session(sid, a)
    async with get_session() as s:
        rows = (await s.execute(select(TrainingNote).where(TrainingNote.session_id == row.id)
                                .order_by(TrainingNote.id))).scalars()
        return {"notes": [_note_wire(n, a) for n in rows]}


class _NoteBody(BaseModel):
    text: str
    message_id: int | None = None


@router.post("/admin/training/sessions/{sid}/notes")
async def add_note(sid: int, body: _NoteBody = Body(...)) -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    row = await _session(sid, a)
    text = (body.text or "").strip()
    if not text or len(text) > MAX_NOTE:
        raise HTTPException(422, f"a note is 1 to {MAX_NOTE} characters")
    async with get_session() as s:
        if body.message_id is not None:
            m = await s.get(TrainingMessage, body.message_id)
            if m is None or m.session_id != row.id:
                raise HTTPException(422, "that message is not in this practice chat")
        n = TrainingNote(session_id=row.id, message_id=body.message_id, author_key=a.key, author_name=a.name,
                         text=text, created_at=_now())
        s.add(n)
        await s.flush()
        return {"note": _note_wire(n, a)}


@router.delete("/admin/training/sessions/{sid}/notes/{nid}")
async def delete_note(sid: int, nid: int) -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    row = await _session(sid, a)
    async with get_session() as s:
        n = await s.get(TrainingNote, nid)
        if n is None or n.session_id != row.id:
            raise HTTPException(404, "no such note")
        if n.author_key != a.key:
            raise HTTPException(403, "only its author can delete a note")
        await s.delete(n)
    return {"deleted": nid}


async def _team(a: Actor) -> list[dict]:
    from db.models import Employee, User
    from permissions import _role
    from settings_api import applied_blob
    people: dict[str, dict] = {}
    async with get_session() as s:
        owner = await s.get(User, a.agency)
        people[f"owner:{a.agency}"] = {"key": f"owner:{a.agency}", "name": (owner.username if owner else None) or "Owner",
                                       "role": "owner"}
        roles = await applied_blob(s, a.agency, "roles")
        emps = (await s.execute(select(Employee).where(Employee.user_id == a.agency, Employee.chatter_id.is_not(None),
                                                       Employee.is_active.is_(True)))).scalars()
        for e in emps:
            rid = ((_role(roles, e.id) or {}).get("id") or "")
            role = "trainer" if rid in TRAINER_ROLES else "trainee" if rid == "trainee" else "chatter"
            people[f"chatter:{e.chatter_id}"] = {"key": f"chatter:{e.chatter_id}", "name": e.display_name, "role": role}
        seen = (await s.execute(select(TrainingSession.trainee_key, TrainingSession.trainee_name)
                                .where(TrainingSession.agency_user_id == a.agency).distinct())).all()
    for key, name in seen:
        if not key.startswith("applicant:"):
            people.setdefault(key, {"key": key, "name": name, "role": "trainee"})
    sup = await _supervisors(a.agency)
    for p in people.values():
        p["supervisor_key"] = sup.get(p["key"])
    order = {"owner": 0, "trainer": 1, "trainee": 2, "chatter": 3}
    return sorted(people.values(), key=lambda p: (order.get(p["role"], 9), p["name"].lower()))


@router.get("/admin/training/team")
async def get_team() -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    return {"me": a.key, "people": await _team(a)}


class _SupervisorBody(BaseModel):
    trainee_key: str
    supervisor_key: str | None = None


@router.put("/admin/training/team/supervisor")
async def put_supervisor(body: _SupervisorBody = Body(...)) -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    people = {p["key"]: p for p in await _team(a)}
    if body.trainee_key not in people:
        raise HTTPException(422, "not someone in this Agency")
    if body.supervisor_key is not None:
        sv = people.get(body.supervisor_key)
        if sv is None or sv["role"] not in ("owner", "trainer"):
            raise HTTPException(422, "a supervisor must be the Owner or a trainer")
        if body.supervisor_key == body.trainee_key:
            raise HTTPException(422, "nobody supervises themselves")
    async with get_session() as s:
        row = await s.get(TrainingSupervisor, (a.agency, body.trainee_key))
        if body.supervisor_key is None:
            if row is not None:
                await s.delete(row)
        elif row is None:
            s.add(TrainingSupervisor(agency_user_id=a.agency, trainee_key=body.trainee_key,
                                     supervisor_key=body.supervisor_key, updated_at=_now()))
        else:
            row.supervisor_key, row.updated_at = body.supervisor_key, _now()
    return {"trainee_key": body.trainee_key, "supervisor_key": body.supervisor_key}


@router.post("/admin/training/sessions/{sid}/hint")
async def get_hint(sid: int) -> dict[str, Any]:
    """"Stuck? Get a hint": one line on what to do next, from the fan's state and his last moves (in code, no
    model, so it is instant and free). Each hint is counted on the chat and shown in the report."""
    a = await actor()
    _need_full()
    async with _lock(sid):
        row = await _session(sid, a, write=True)
        if row.status != "active":
            raise HTTPException(409, "this practice chat is finished")
        st = json.loads(row.state_json)
        if st.get("hiring"):
            raise HTTPException(409, "no hints in a hiring test")
        last = (st.get("log") or [{}])[-1].get("moves") or engine.opener_moves(st)
        route = shadow.route_for(st.get("heat", 1), st.get("readiness", 0), {m.get("move") for m in last})
        hints = st.setdefault("hints", [])
        hints.append({"route": route, "turn": st.get("turn", 0), "at": _iso(_now())})
        await _save(sid, state_json=json.dumps(st))
        return {"hint": shadow.HINTS[route], "route": route, "hints_used": len(hints)}


MISTAKE_MAX = 6


class _AssignBody(BaseModel):
    trainee_key: str
    scenario: str
    fan_type: str | None = None
    difficulty: dict | None = None
    meter_hidden: bool = False
    note: str | None = None
    recheck_of: int | None = None


def _asg_wire(x: TrainingAssignment, labels: dict) -> dict:
    return {"id": x.id, "trainee_key": x.trainee_key, "scenario": x.scenario, "scenario_label": labels.get(x.scenario, x.scenario),
            "fan_type": x.fan_type, "meter_hidden": bool(x.meter_hidden), "note": x.note, "recheck_of": x.recheck_of,
            "status": x.status, "session_id": x.session_id, "score_total": x.score_total,
            "created_at": _iso(x.created_at), "done_at": _iso(x.done_at)}


async def _scenario_labels(agency: str) -> dict:
    cfg = await _config(agency)
    out = {k: v.label for k, v in SCENARIOS.items()}
    out.update({x["id"]: x["label"] for x in cfg["scenarios"]})
    return out


@router.post("/admin/training/assignments")
async def assign_drill(body: _AssignBody = Body(...)) -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    people = {p["key"]: p for p in await _team(a)}
    if body.trainee_key not in people:
        raise HTTPException(422, "not someone in this Agency")
    labels = await _scenario_labels(a.agency)
    if body.scenario not in labels:
        raise HTTPException(422, "unknown scenario")
    cfg = await _config(a.agency)
    if body.fan_type is not None:
        custom_fans = {f["id"] for f in cfg["fans"]}
        if body.fan_type not in FAN_TYPES and body.fan_type not in custom_fans:
            raise HTTPException(422, "unknown fan type")
    diff = partial_dials(body.difficulty) if body.difficulty else None
    async with get_session() as s:
        if body.recheck_of is not None:
            prev = await s.get(TrainingAssignment, body.recheck_of)
            if prev is None or prev.agency_user_id != a.agency:
                raise HTTPException(422, "no such drill to recheck")
        x = TrainingAssignment(agency_user_id=a.agency, trainee_key=body.trainee_key, scenario=body.scenario,
                               fan_type=body.fan_type, difficulty_json=json.dumps(diff) if diff else None,
                               meter_hidden=1 if body.meter_hidden else 0, note=(body.note or "").strip()[:300] or None,
                               recheck_of=body.recheck_of, status="assigned", created_by=a.key, created_at=_now())
        s.add(x)
        await s.flush()
        return {"assignment": _asg_wire(x, labels)}


@router.get("/admin/training/assignments")
async def list_assignments(trainee: str | None = Query(None)) -> dict[str, Any]:
    """A trainee gets their own drills; a trainer every drill (or one trainee's). A recheck carries the score of the
    drill it repeats, so the two sit side by side."""
    a = await actor()
    _need_full()
    q = select(TrainingAssignment).where(TrainingAssignment.agency_user_id == a.agency)
    if not a.trainer:
        q = q.where(TrainingAssignment.trainee_key == a.key)
    elif trainee:
        q = q.where(TrainingAssignment.trainee_key == trainee)
    async with get_session() as s:
        rows = list((await s.execute(q.order_by(TrainingAssignment.id.desc()).limit(200))).scalars())
        prev_ids = {r.recheck_of for r in rows if r.recheck_of}
        prev = {x.id: x for x in (await s.execute(select(TrainingAssignment).where(TrainingAssignment.id.in_(prev_ids or {-1})))).scalars()}
    labels = await _scenario_labels(a.agency)
    out = []
    for r in rows:
        w = _asg_wire(r, labels)
        if r.recheck_of and r.recheck_of in prev:
            w["recheck_of_score"] = prev[r.recheck_of].score_total
        out.append(w)
    return {"assignments": out}


def _mistake_key(f: dict) -> str:
    t = f.get("text") or ""
    head = t.split(":", 1)[0].strip()
    return head if ":" in t and 3 <= len(head) <= 40 else {"grammar": "Grammar", "natural": "Sounds robotic or salesy",
                                                           "authenticity": "Breaks character"}.get(f.get("category"), f.get("category") or "Other")


def _chatter_summary(key: str, name: str, rows: list[TrainingSession], *, real_fan_required: bool = True) -> dict:
    scored = [r for r in rows if r.status == "scored" and r.score_json]
    scored.sort(key=lambda r: r.ended_at or r.created_at)
    totals = [r.score_total or 0 for r in scored]
    last5 = totals[-5:]
    skills: dict[str, dict] = {}
    mistakes: dict[str, dict] = {}
    real_good: set[str] = set()
    beaten = 0
    recent_bad = 0
    for i, r in enumerate(scored):
        sc = json.loads(r.score_json)
        for k, v in (sc.get("skills") or {}).items():
            agg = skills.setdefault(k, {"label": v.get("label", k), "opportunities": 0, "met": 0})
            agg["opportunities"] += v.get("opportunities", 0)
            agg["met"] += v.get("met", 0)
        for f in sc.get("feedback") or []:
            if f.get("severity") != "major":
                continue
            mk = _mistake_key(f)
            m = mistakes.setdefault(mk, {"mistake": mk, "times": 0, "chats": set(), "last_session": r.id})
            m["times"] += 1
            m["chats"].add(r.id)
            m["last_session"] = r.id
            if i >= len(scored) - 3 and f.get("category") == "sales":
                recent_bad += 1
        if r.scenario.startswith("custom_rf_") and (r.score_total or 0) >= 65:
            real_good.add(r.scenario)
        if ((sc.get("coach") or {}).get("real") or {}).get("beat"):
            beaten += 1
    repeat = sorted(({**m, "chats": len(m["chats"])} for m in mistakes.values() if len(m["chats"]) >= 2),
                    key=lambda m: (-m["chats"], -m["times"]))[:MISTAKE_MAX]
    checks = {"five_scored_chats": len(scored) >= 5,
              "average_70_last_five": bool(last5) and sum(last5) / len(last5) >= 70,
              "two_real_fans_passed": len(real_good) >= 2,
              "no_selling_mistakes_last_three": recent_bad == 0}
    ready = all(v for k, v in checks.items() if k != "two_real_fans_passed" or real_fan_required)
    return {"key": key, "name": name, "chats": len(rows), "scored": len(scored),
            "average_last_five": round(sum(last5) / len(last5)) if last5 else None, "best": max(totals) if totals else None,
            "skills": skills, "repeat_mistakes": repeat, "ready_checks": checks, "real_fan_required": real_fan_required,
            "ready_for_live": ready,
            "real_chatter_beaten": beaten,
            "last_active": _iso(max((r.updated_at or r.created_at) for r in rows)) if rows else None,
            "recent": [{"id": r.id, "scenario": r.scenario, "score": r.score_total, "at": _iso(r.ended_at or r.created_at)}
                       for r in scored[-10:]][::-1]}


async def _has_real_fans(agency_id: str) -> bool:
    cfg = await _config(agency_id)
    return sum(1 for s in cfg["scenarios"] if str(s.get("id", "")).startswith("custom_rf_")) >= 2


@router.get("/admin/training/chatters/{key}")
async def chatter_page(key: str) -> dict[str, Any]:
    """One trainee's page: chats, scores, skills over all chats, the mistakes they repeat, ready for live chats.
    A trainee may read their own; a trainer anyone's."""
    a = await actor()
    _need_full()
    if not a.trainer and key != a.key:
        raise HTTPException(403, "you can only see your own page")
    async with get_session() as s:
        rows = list((await s.execute(select(TrainingSession).where(TrainingSession.agency_user_id == a.agency,
                                                                   TrainingSession.trainee_key == key))).scalars())
    people = {p["key"]: p for p in await _team(a)} if a.trainer else {}
    name = people.get(key, {}).get("name") or (rows[0].trainee_name if rows else a.name)
    out = _chatter_summary(key, name, rows, real_fan_required=await _has_real_fans(a.agency))
    labels = await _scenario_labels(a.agency)
    for r in out["recent"]:
        r["scenario_label"] = labels.get(r["scenario"], r["scenario"])
    return out


@router.get("/admin/training/team/report")
async def team_report() -> dict[str, Any]:
    """Every trainee in one table (trainers): chats, scores, ready for live, top repeat mistake, supervisor."""
    a = await actor()
    _need_trainer(a)
    people = await _team(a)
    real_req = await _has_real_fans(a.agency)
    async with get_session() as s:
        rows = list((await s.execute(select(TrainingSession).where(TrainingSession.agency_user_id == a.agency))).scalars())
    by: dict[str, list] = {}
    for r in rows:
        by.setdefault(r.trainee_key, []).append(r)
    names = {p["key"]: p["name"] for p in people}
    out = []
    for p in people:
        if p["role"] in ("owner", "trainer") and p["key"] not in by:
            continue
        sm = _chatter_summary(p["key"], p["name"], by.get(p["key"], []), real_fan_required=real_req)
        out.append({"key": p["key"], "name": p["name"], "role": p["role"], "supervisor": names.get(p.get("supervisor_key")),
                    "supervisor_key": p.get("supervisor_key"), "chats": sm["chats"], "scored": sm["scored"],
                    "average_last_five": sm["average_last_five"], "best": sm["best"], "ready_for_live": sm["ready_for_live"],
                    "top_mistake": sm["repeat_mistakes"][0]["mistake"] if sm["repeat_mistakes"] else None,
                    "last_active": sm["last_active"]})
    return {"rows": out}


def _live_fan_key(row: TrainingSession) -> str | None:
    return (json.loads(row.state_json or "{}").get("live_fan") or {}).get("key")


class _LiveBody(BaseModel):
    text: str | None = None
    ppv: dict | None = None


@router.post("/admin/training/sessions/{sid}/fan-line")
async def live_fan_line(sid: int, body: _LiveBody = Body(...)) -> dict[str, Any]:
    """The trainer playing him: send one of his lines (shown at once), or buy or pass on one of her locked sets."""
    a = await actor()
    _need_full()
    await _session(sid, a)
    async with _lock(sid):
        row = await _session(sid, a)
        st = json.loads(row.state_json)
        if (st.get("live_fan") or {}).get("key") != a.key:
            raise HTTPException(403, "only the trainer playing the fan can write as him")
        if row.status != "active":
            raise HTTPException(409, "this practice chat is finished")
        text = (body.text or "").strip()
        if not text and not body.ppv:
            raise HTTPException(422, "empty message")
        if len(text) > MAX_TEXT:
            raise HTTPException(422, f"message over {MAX_TEXT} characters")
        now = _now()
        async with get_session() as s:
            if body.ppv:
                outcome = body.ppv.get("outcome")
                if outcome not in ("unlocked", "ignored"):
                    raise HTTPException(422, "outcome must be unlocked or ignored")
                m = await s.get(TrainingMessage, body.ppv.get("message_id"))
                if m is None or m.session_id != sid or m.side != "trainee" or not m.price_cents:
                    raise HTTPException(422, "not one of her locked sets in this chat")
                if m.ppv_status == "unlocked":
                    raise HTTPException(409, "he already bought this one")
                m.ppv_status = outcome
                if outcome == "unlocked":
                    st["spent"] = st.get("spent", 0) + m.price_cents
                    media = json.loads(m.media_json or "[]")
                    st["unlocked_media"] = st.get("unlocked_media", []) + [x for x in media if x not in st.get("unlocked_media", [])]
                    st["budget"] = max(st.get("budget", 0), st["spent"])
            if text:
                st["turn"] = st.get("turn", 0) + 1
                s.add(TrainingMessage(session_id=sid, side="fan", text=text, price_cents=0, turn=st["turn"],
                                      visible_at=now, created_at=now))
                last_her = await s.scalar(select(func.max(TrainingMessage.id)).where(
                    TrainingMessage.session_id == sid, TrainingMessage.side == "trainee"))
                st["answered_id"] = max(st.get("answered_id", 0), last_her or 0)
            await _save(sid, db=s, state_json=json.dumps(st))
    return await _wire(await _session(sid, a), a)


SHIFT_FANS = (2, 4)
SHIFT_MINUTES = (5, 30)


class _ShiftBody(BaseModel):
    fans: int = 3
    minutes: int = 15
    preset: str | None = None


async def _shift_rows(a: Actor, shift_id: str, *, trainee: str | None = None) -> list[TrainingSession]:
    q = select(TrainingSession).where(TrainingSession.agency_user_id == a.agency,
                                      TrainingSession.state_json.contains(f'"id": "{shift_id}"'))
    if trainee:
        q = q.where(TrainingSession.trainee_key == trainee)
    async with get_session() as s:
        rows = list((await s.execute(q.order_by(TrainingSession.id))).scalars())
    return [r for r in rows if (json.loads(r.state_json or "{}").get("shift") or {}).get("id") == shift_id]


@router.post("/admin/training/shifts")
async def start_shift(body: _ShiftBody = Body(...)) -> dict[str, Any]:
    """Start a shift: 2-4 fans (different built-in fan types, an open chat each) answering at once, ending together
    after 5-30 minutes. Each chat is an ordinary practice chat; ending the shift scores them all."""
    a = await actor()
    _need_full()
    if await _has_pending_hiring(a):
        raise HTTPException(403, "finish your hiring test first")
    if not SHIFT_FANS[0] <= body.fans <= SHIFT_FANS[1] or not SHIFT_MINUTES[0] <= body.minutes <= SHIFT_MINUTES[1]:
        raise HTTPException(422, f"a shift has {SHIFT_FANS[0]}-{SHIFT_FANS[1]} fans and lasts {SHIFT_MINUTES[0]}-{SHIFT_MINUTES[1]} minutes")
    cfg = await _config(a.agency)
    shift_id = f"{random.randrange(16**8):08x}"
    now = _now()
    ends = now + timedelta(minutes=body.minutes)
    shift_meta = {"id": shift_id, "ends_at": ends.isoformat(), "n": body.fans}
    fans = random.sample(sorted(FAN_TYPES), body.fans)
    prepared = [_prepare_session_state(_NewBody(scenario="open", fan_type=fan, preset=body.preset),
                                       cfg, live=None, asg_id=None, shift_meta=shift_meta) for fan in fans]
    from db.of_writer import immediate_session
    created = []
    async with immediate_session() as s:
        await _assert_session_quota_in_tx(s, a, len(prepared))
        for c_sc, fan_id, diff, st in prepared:
            sid = await _insert_session_row(s, a.agency, a.key, a.name, "open", fan_id, diff, st, now)
            created.append((sid, c_sc, st))
    for sid, c_sc, st in created:
        await _write_opener_safely(sid, a, c_sc, st, now, cfg, None)
    return {"shift": shift_id, "ends_at": _iso(ends), "sessions": [sid for sid, _, _ in created]}


@router.get("/admin/training/shifts/{shift_id}")
async def get_shift(shift_id: str) -> dict[str, Any]:
    a = await actor()
    _need_full()
    rows = await _shift_rows(a, shift_id, trainee=None if a.trainer else a.key)
    if not rows:
        raise HTTPException(404, "no such shift")
    return _shift_wire(shift_id, rows)


def _shift_wire(shift_id: str, rows: list[TrainingSession]) -> dict:
    st0 = json.loads(rows[0].state_json)
    chats = [{"id": r.id, "fan_type": r.fan_type, "fan_name": json.loads(r.state_json).get("name"), "status": r.status,
              "score": r.score_total, "earned_cents": (json.loads(r.score_json).get("revenue_cents") if r.score_json else None)}
             for r in rows]
    scored = [c for c in chats if c["score"] is not None]
    return {"shift": shift_id, "ends_at": st0["shift"]["ends_at"] + "Z", "trainee": rows[0].trainee_name, "chats": chats,
            "average": round(sum(c["score"] for c in scored) / len(scored)) if scored else None,
            "earned_cents": sum(c["earned_cents"] or 0 for c in scored)}


@router.post("/admin/training/shifts/{shift_id}/end")
async def end_shift(shift_id: str) -> dict[str, Any]:
    """End the shift: every chat still open is scored (the trainee's own; time up or ended early)."""
    a = await actor()
    _need_full()
    rows = await _shift_rows(a, shift_id, trainee=a.key)
    if not rows:
        raise HTTPException(404, "no such shift")
    for r in rows:
        if r.status == "active":
            await end_session(r.id)
    return _shift_wire(shift_id, await _shift_rows(a, shift_id, trainee=a.key))


async def _agency_accounts(a: Actor) -> dict[str, str]:
    from agency_scope import agency_account_ids
    from db.models import Account
    async with get_session() as s:
        ids = await agency_account_ids(s, a.agency)
        rows = (await s.execute(select(Account.id, Account.nickname).where(Account.id.in_(ids or {"-"})))).all()
        allowed = await _granted_in(s, a.agency)
    return {i: (n or f"Creator {i[-4:]}") for i, n in rows if allowed(i)}


async def _granted_in(s, agency_id: str):
    from chatters import _account_restrictions_for, _allowed
    from permissions import agency_chatter
    chatter = agency_chatter()
    limits = await _account_restrictions_for(s, chatter.id) if chatter is not None else {}

    def allowed(account_id: str) -> bool:
        try:
            assert_account_owned(account_id)
        except HTTPException:
            return False
        return chatter is None or _allowed(limits, agency_id, account_id)
    return allowed


async def _require_live_pages(a: Actor, pages: tuple[str, ...], path: str, account_id: str | None = None) -> None:
    if get_request_user() is not None:
        return
    from agency_context import agency_contexts
    from permissions import _trainee_refusal, agency_chatter, require_permission
    from settings_api import applied_blob
    chatter = agency_chatter()
    if chatter is not None:
        if (refusal := await _trainee_refusal(chatter, "/admin/messages")) is not None:
            raise refusal
    ctxs = [c for c in await agency_contexts(account_id=account_id) if c.agency_user_id == a.agency]
    if not ctxs:
        raise HTTPException(403, "not your account")
    async with get_session() as s:
        roles = await applied_blob(s, a.agency, "roles")
    require_permission(ctxs[0], roles, pages, path)


@router.get("/admin/training/creators")
async def real_chat_creators() -> dict[str, Any]:
    """Trainers: the Agency's Creators to pick a real chat from."""
    a = await actor()
    _need_trainer(a)
    await _require_live_pages(a, ("/messages-pro", "/of-manager/messages"), "/admin/training/creators")
    accounts = await _agency_accounts(a)
    return {"accounts": [{"id": k, "name": v} for k, v in sorted(accounts.items(), key=lambda kv: kv[1].lower())]}


@router.get("/admin/training/real-chats")
async def real_chats(account_id: str = Query(...)) -> dict[str, Any]:
    """Trainers: one Creator's fans with the newest chats."""
    a = await actor()
    _need_trainer(a)
    await _require_live_pages(a, ("/messages-pro", "/of-manager/messages"), "/admin/training/real-chats", account_id)
    if account_id not in await _agency_accounts(a):
        raise HTTPException(404, "not one of this Agency's Creators")
    from . import review
    return {"fans": await review.recent_fans(account_id)}


class _ReviewBody(BaseModel):
    account_id: str
    fan_id: str


@router.post("/admin/training/real-review")
async def real_review(body: _ReviewBody = Body(...)) -> dict[str, Any]:
    """Trainers: the teaching report (mood line, turning points, a better reply for each drop) on one real chat.
    Stores nothing; the AI calls are billed to the Agency's own keys."""
    a = await actor()
    _need_trainer(a)
    await _require_live_pages(a, ("/messages-pro", "/of-manager/messages"), "/admin/training/real-review", body.account_id)
    accounts = await _agency_accounts(a)
    if body.account_id not in accounts:
        raise HTTPException(404, "not one of this Agency's Creators")
    try:
        fan_id = int(body.fan_id)
    except ValueError:
        raise HTTPException(422, "fan_id must be a number") from None
    from . import review
    rep = await review.review(body.account_id, fan_id, {"name": accounts[body.account_id], "bio": ""})
    if rep is None:
        raise HTTPException(404, "no chat with both sides to read")
    return {"coach": rep}


class _TraineeLoginBody(BaseModel):
    username: str
    password: str
    display_name: str
    hiring: bool = False


@router.post("/admin/training/trainees")
async def create_trainee_login(body: _TraineeLoginBody = Body(...)) -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    if get_request_user() is None:
        raise HTTPException(403, "sign in as the agency owner")
    import uuid
    from sqlalchemy.exc import IntegrityError
    from auth import _normalize_username, _validate_password, _validate_username
    from db.models import Chatter, ChatterUser, Employee
    from db.of_writer import immediate_session
    import employees
    import events
    from settings_api import read_blob, write_blob
    username = _normalize_username(body.username)
    _validate_username(username)
    _validate_password(body.password)
    name = body.display_name.strip()[:64]
    if not name:
        raise HTTPException(422, "display_name is required")
    await employees.validate_employee_setup(a.agency, {"display_name": name, "role_id": "trainee"})
    await employees._refuse_while_floor_pending()
    now = _now()
    cid = uuid.uuid4().hex
    async with get_session() as s:
        s.add(Chatter(id=cid, username=username, password=body.password, display_name=name,
                      is_active=False, created_at=now, last_seen_at=now))
        try:
            await s.flush()
        except IntegrityError:
            raise HTTPException(409, "username already taken")
        s.add(ChatterUser(chatter_id=cid, user_id=a.agency, created_at=now))
    applicant_entry = None
    try:
        emp_id = await employees.get_or_create_mirror_employee(cid, a.agency, display_name=name, color=None)
        if emp_id is None:
            raise HTTPException(500, "could not create trainee employee record")
        if body.hiring:
            e = {"id": f"h{random.randrange(16**8):08x}", "trainee_key": f"chatter:{cid}", "name": name,
                 "created_at": _iso(_now()), "session_id": None}

            def add_hire(d: dict) -> None:
                entries = d.setdefault("hiring", [])
                if any(x["trainee_key"] == e["trainee_key"] for x in entries):
                    raise HTTPException(409, "already on the hiring test")
                entries.append(e)
            await store.edit(a.agency, add_hire)
            applicant_entry = e
        async with immediate_session() as s:
            emp = await s.get(Employee, emp_id)
            if emp is not None and emp.deleted_at is not None:
                emp.deleted_at, emp.is_active = None, True
            blob = await read_blob(s, a.agency, "roles")
            assignments = dict(blob.get("assignments") or {})
            assignments[str(emp_id)] = "trainee"
            await write_blob(s, a.agency, "roles", {"version": 1, **blob, "assignments": assignments})
            ch = await s.get(Chatter, cid)
            if ch is None:
                raise HTTPException(500, "trainee login missing")
            ch.is_active = True
            events.on_commit(s, "permissions_changed", agency=a.agency)
    except BaseException:
        if applicant_entry is not None:
            try:
                await store.edit(a.agency, lambda d: d.update(
                    hiring=[x for x in d.get("hiring") or [] if x.get("id") != applicant_entry["id"]]))
            except Exception:
                log.exception("create_trainee_login: failed to remove hiring entry (cid=%s)", cid)
        async with get_session() as s:
            await s.execute(delete(ChatterUser).where(ChatterUser.chatter_id == cid))
            await s.execute(delete(Chatter).where(Chatter.id == cid))
        raise
    return {"ok": True, "employee_id": emp_id, "chatter_id": cid, "username": username, "applicant": applicant_entry}


HIRING_MINUTES = 15
HIRING_SETUP = {"scenario": "open", "fan_type": "big_spender", "preset": "normal"}


async def _hiring(agency_id: str) -> tuple[list[dict], dict]:
    data = await store.read(agency_id)
    return list(data.get("hiring") or []), data


class _HireBody(BaseModel):
    trainee_key: str
    name: str


@router.post("/admin/training/hiring")
async def add_applicant(body: _HireBody = Body(...)) -> dict[str, Any]:
    """Trainers: put an applicant (a login just made with the Trainee role) on the hiring test."""
    a = await actor()
    _need_trainer(a)
    if not body.trainee_key.startswith("chatter:") or not body.name.strip():
        raise HTTPException(422, "an applicant needs a name and a login")
    e = {"id": f"h{random.randrange(16**8):08x}", "trainee_key": body.trainee_key, "name": body.name.strip()[:64],
         "created_at": _iso(_now()), "session_id": None}

    def add(d: dict) -> None:
        entries = d.setdefault("hiring", [])
        if any(x["trainee_key"] == body.trainee_key for x in entries):
            raise HTTPException(409, "already on the hiring test")
        entries.append(e)
    await store.edit(a.agency, add)
    return {"applicant": e}


HIRING_GRACE = timedelta(minutes=2)
FINALIZE_BATCH_MAX = 5


def _is_expired_hiring(r: TrainingSession | None, now: datetime) -> bool:
    if r is None:
        return False
    if r.status in ("scoring", "ending"):
        return bool(r.updated_at and r.updated_at < now - SCORING_LEASE)
    if r.status != "active":
        return False
    shift = _state(r).get("shift")
    return bool(shift and now > datetime.fromisoformat(shift["ends_at"]) + HIRING_GRACE)


async def _hiring_rows(a: Actor, entries: list[dict]) -> list[dict]:
    ids = [e["session_id"] for e in entries if e.get("session_id")]
    async with get_session() as s:
        rows = {r.id: r for r in (await s.execute(select(TrainingSession).where(TrainingSession.id.in_(ids or [-1])))).scalars()}
    now = _now()
    out = []
    for e in entries:
        r = rows.get(e.get("session_id"))
        sc = json.loads(r.score_json) if r is not None and r.score_json else None
        e = {k: v for k, v in e.items() if k not in ("token_sha", "ip_sha")}
        out.append({**e, "status": "not started" if r is None else ("done" if r.status == "scored" else "in progress"),
                    "expired": _is_expired_hiring(r, now),
                    "score": r.score_total if r is not None else None,
                    "earned_cents": sc.get("revenue_cents") if sc else None})
    return sorted(out, key=lambda x: (x["score"] is None, -(x["score"] or 0)))


@router.get("/admin/training/hiring")
async def list_applicants() -> dict[str, Any]:
    """Trainers: every applicant with their hiring-test score, best first. An applicant: their own test."""
    a = await actor()
    _need_full()
    entries, _ = await _hiring(a.agency)
    if not a.trainer:
        entries = [e for e in entries if e["trainee_key"] == a.key]
    return {"applicants": await _hiring_rows(a, entries), "minutes": HIRING_MINUTES}


@router.post("/admin/training/hiring/finalize")
async def finalize_expired_hiring() -> dict[str, Any]:
    a = await actor()
    _need_trainer(a)
    entries, _ = await _hiring(a.agency)
    ids = [e["session_id"] for e in entries if e.get("session_id")]
    async with get_session() as s:
        rows = list((await s.execute(select(TrainingSession).where(
            TrainingSession.id.in_(ids or [-1]), TrainingSession.agency_user_id == a.agency))).scalars())
    now = _now()
    finalized = 0
    for r in rows:
        if finalized >= FINALIZE_BATCH_MAX:
            break
        if _is_expired_hiring(r, now):
            async with _lock(r.id):
                if await _close_and_finish_locked(r.id, a) is not None:
                    finalized += 1
    return {"applicants": await _hiring_rows(a, entries), "finalized": finalized, "minutes": HIRING_MINUTES}


@router.post("/admin/training/hiring/start")
async def start_hiring_test() -> dict[str, Any]:
    """The applicant starts their test: the same chat for everyone (open chat, big spender, normal), no meter, no
    hints, {HIRING_MINUTES} minutes. Once only."""
    a = await actor()
    _need_full()
    now = _now()

    def claim(d: dict) -> dict:
        x = next((x for x in d.get("hiring") or [] if x["trainee_key"] == a.key), None)
        if x is None:
            raise HTTPException(404, "no hiring test for you")
        if x.get("session_id"):
            raise HTTPException(409, "your hiring test has started already")
        if x.get("started_at"):
            try:
                started = datetime.fromisoformat(str(x["started_at"]).rstrip("Z"))
            except ValueError:
                started = now
            if now - started < HIRING_CLAIM_LEASE:
                raise HTTPException(409, "your hiring test has started already")
        x["started_at"] = _iso(now)
        return dict(x)
    e = await store.edit(a.agency, claim)
    try:
        w = await begin_hiring_session(e)
    except BaseException:
        def unclaim(d: dict) -> None:
            for x in d.get("hiring") or []:
                if x["id"] == e["id"] and not x.get("session_id"):
                    x.pop("started_at", None)
        await store.edit(a.agency, unclaim)
        raise

    def keep(d: dict) -> None:
        for x in d.get("hiring") or []:
            if x["id"] == e["id"]:
                x["session_id"] = w["id"]
    await store.edit(a.agency, keep)
    return w


async def begin_hiring_session(e: dict) -> dict:
    shift_meta = {"id": e["id"], "ends_at": (_now() + timedelta(minutes=HIRING_MINUTES)).isoformat(), "n": 1}
    return await _create_session(_NewBody(meter_hidden=True, **HIRING_SETUP), for_hiring=True, shift_meta=shift_meta)

