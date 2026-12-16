from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime
from typing import Any

import httpx

import actor_token
import cell_fanout
import report_recipe as rr
import report_recipe_decide as rd
import tx_rollup
from agency_context import AgencyContext
from db.engine import get_session

log = logging.getLogger("of-relay.report_cells")

PATH = "/admin/reports/run"
INTERNAL_HEADER = "X-Cell-Internal"
INTERNAL_SCOPE = "report_parts"


def encode(p: rr.Parts) -> dict[str, Any]:
    return {"frm": p.frm.isoformat(), "to": p.to.isoformat(), "tz": p.tz, "ids": p.ids, "currency": p.currency,
            "native_currency": p.native_currency, "mixed": p.mixed, "cells": p.cells, "notes": p.notes,
            "subtotals": p.subtotals,
            "names": {dim: [[list(k) if isinstance(k, tuple) else k, v] for k, v in m.items()]
                      for dim, m in p.names.items()}}


def _key(v: Any) -> Any:
    return tuple(v) if isinstance(v, list) else v


def _gaps(note: str) -> int | None:
    head = note.split(" ", 1)[0]
    return int(head) if head.isdigit() and note == rr.history_note(int(head)) else None


def _notes(answers: list[dict[str, Any]], down: list[str]) -> list[str]:
    out = [f"Cell {sid} did not answer: its Creators are missing from this report" for sid in down]
    gaps, at = 0, None
    for a in answers:
        for n in a["notes"]:
            if (g := _gaps(n)) is not None:
                gaps += g
                at = len(out) if at is None else at
            elif n not in out:
                out.append(n)
    if gaps:
        out.insert(at, rr.history_note(gaps))
    return out


async def _ask(doc: dict, sid: str, raw: Any, headers: dict[str, str], *, merge: bool,
               tz: str | None = None, week_start: str | None = None) -> dict[str, Any]:
    hdrs = {**headers, INTERNAL_HEADER: actor_token.mint_service(INTERNAL_SCOPE)}
    if tz is not None:
        hdrs["X-Cell-Report-Tz"] = tz
    if week_start is not None:
        hdrs["X-Cell-Report-Week-Start"] = week_start
    r = await cell_fanout.ask(doc, sid, "POST", PATH, headers=hdrs,
                              json={"recipe": raw, "format": "parts", "merge": merge})
    try:
        body = r.json()
    except ValueError:
        body = None
    if r.status_code == 200 and isinstance(body, dict):
        return body
    if 400 <= r.status_code < 500 and isinstance(body, dict) and isinstance(body.get("errors"), dict):
        raise rr.RecipeError(body["errors"], r.status_code)
    raise cell_fanout.CellDown(f"{sid} answered {r.status_code}")


def _bounds(body: dict[str, Any]) -> tuple[str, str, str]:
    return (str(body.get("frm") or ""), str(body.get("to") or ""), str(body.get("tz") or ""))


def _needs_native(body: dict[str, Any]) -> bool:
    if body.get("native_currency", tx_rollup.USD) != tx_rollup.USD or body.get("mixed"):
        return True
    return any(s.get("currency") != tx_rollup.USD for s in (body.get("subtotals") or []) if isinstance(s, dict))


async def _pin(ctx: AgencyContext, recipe: rd.Recipe, raw: Any,
               now: datetime | None) -> tuple[Any, str, str, tuple[str, str, str], list[str]]:
    async with get_session() as s:
        ag = await rr.agency_scope(s, ctx.agency_user_id, now or datetime.utcnow())
    days, err = rd.resolve_window(recipe, ag.today, ag.week_start)
    if days is None:
        raise rr.RecipeError({"window": err})
    ids, err = rd.clamp_creators(recipe.creators, rr.allowed_creators(ag.nicknames), co_owned=ag.co_owned,
                                 refuse_co_owned=rd.CATALOGUE[recipe.dataset].refuses_co_owned)
    if ids is None:
        raise rr.RecipeError({"creators": err})
    if foreign := [e for e in recipe.employees if e not in ag.employees]:
        raise rr.RecipeError({"employees": f"not one of your Employees: {foreign[0]}"})
    frm, to = days
    tz = ag.zone.key if ag.zone else "UTC"
    pinned = {**raw, "window": {"from": frm.isoformat(), "to": to.isoformat()}}
    return pinned, tz, ag.week_start, (frm.isoformat(), to.isoformat(), tz), ids


def _partition(doc: dict, ids: list[str], ctl_id: str) -> dict[str, list[str]]:
    by_cell: dict[str, list[str]] = {}
    for aid in ids:
        sid = cell_fanout._owner_sid(doc, str(aid))
        row = doc["cells"].get(sid) if isinstance(sid, str) else None
        if isinstance(row, dict) and (row.get("role") == "data" or (sid == ctl_id and cell_fanout.control_owns(doc, str(aid)))):
            by_cell.setdefault(sid, []).append(str(aid))
    return by_cell


async def merged(raw: Any, ctx: AgencyContext | None = None, *, now: datetime | None = None) -> rr.Parts:
    recipe = rr.parse(raw)
    pinned, tz, week_start, expected, authorized = (raw, None, None, None, None)
    if ctx is not None:
        pinned, tz, week_start, expected, authorized = await _pin(ctx, recipe, raw, now)
        if not authorized:
            return rr.Parts(recipe=recipe, frm=date.fromisoformat(expected[0]), to=date.fromisoformat(expected[1]),
                            tz=expected[2], ids=[], currency=tx_rollup.USD, mixed=False, cells=[],
                            names={"creator": {}, "employee": {}}, notes=[], subtotals=None)
    ctl_id = os.environ.get("OI_CELL_ID", "control")
    extra = {k: v for k, v in (("tz", tz), ("week_start", week_start)) if v is not None}
    one = (authorized[0] if authorized and len(authorized) == 1
           else (recipe.creators[0] if recipe.creators and len(recipe.creators) == 1 else None))
    try:
        doc = cell_fanout.placement()
        on_ctl = one is not None and ctx is not None and cell_fanout.control_owns(doc, str(one))
        home = cell_fanout.owner(doc, str(one)) if one is not None and not on_ctl else None
        by_cell = _partition(doc, authorized, ctl_id) if authorized is not None else None
    except cell_fanout.CellDown as e:
        raise rr.RecipeError({"cells": str(e)}, 503) from None
    if on_ctl and ctx is not None:
        one_raw = {**pinned, "creators": [str(one)]} if authorized is not None else pinned
        return await rr.parts(ctx, one_raw, now=now, merge=False, tz_override=tz,
                              week_start_override=week_start, local_only=True)
    if home is not None:
        one_raw = {**pinned, "creators": [str(one)]} if authorized is not None else pinned
        try:
            headers = await cell_fanout.actor_cookie(doc)
            body = await _ask(doc, home, one_raw, headers, merge=False, **extra)
            if expected is not None and _bounds(body) != expected:
                raise cell_fanout.CellDown(f"{home} returned window {_bounds(body)}, expected {expected}")
            if authorized is not None and not set(body.get("ids") or ()).issubset({str(one)}):
                raise cell_fanout.CellDown(f"{home} returned unauthorized Creators")
            return _parts(recipe, [body], [])
        except (cell_fanout.CellDown, httpx.HTTPError) as e:
            raise rr.RecipeError({"cells": f"Cell {home} did not answer ({e})"}, 503) from None
    if by_cell is not None:
        local = ctx is not None and ctl_id in by_cell
        sids = sorted(sid for sid in by_cell if sid != ctl_id)
    else:
        sids = cell_fanout.data_cells(doc)
        local = ctx is not None and cell_fanout.control_owns(doc)
    if not sids and not local:
        raise rr.RecipeError({"cells": "no data Cell answered (none placed)"}, 503)
    headers: dict[str, str] = {}
    if sids:
        try:
            headers = await cell_fanout.actor_cookie(doc)
        except cell_fanout.CellDown as e:
            raise rr.RecipeError({"cells": str(e)}, 503) from None
    def _raw_for(sid: str) -> Any:
        return {**pinned, "creators": by_cell[sid]} if by_cell is not None else pinned
    pairs: list[tuple[str, Any]] = []
    if local and ctx is not None:
        try:
            pairs.append((ctl_id, encode(await rr.parts(ctx, _raw_for(ctl_id), now=now, merge=True, tz_override=tz,
                                                        week_start_override=week_start, local_only=True))))
        except rr.RecipeError:
            raise
        except Exception as e:
            pairs.append((ctl_id, e))
    got = await asyncio.gather(*(_ask(doc, sid, _raw_for(sid), headers, merge=True, **extra) for sid in sids),
                               return_exceptions=True)
    pairs.extend(zip(sids, got))
    answers: list[tuple[str, dict[str, Any]]] = []
    down: list[str] = []
    want = expected
    for sid, g in pairs:
        if isinstance(g, rr.RecipeError):
            raise g
        if isinstance(g, (cell_fanout.CellDown, httpx.HTTPError)):
            log.warning("Cells: Cell %s left out of the report (%s)", sid, g)
            down.append(sid)
        elif isinstance(g, BaseException):
            raise g
        else:
            b = _bounds(g)
            if want is None:
                want = b
            if b != want:
                log.warning("Cells: Cell %s left out of the report (window %s != %s)", sid, b, want)
                down.append(sid)
            elif by_cell is not None and not set(g.get("ids") or ()).issubset(set(by_cell[sid])):
                log.warning("Cells: Cell %s returned Creators outside Control grants", sid)
                down.append(sid)
            else:
                answers.append((sid, g))
    if not answers:
        raise rr.RecipeError({"cells": f"no data Cell answered ({', '.join(down) or 'none placed'})"}, 503)
    holders = [(sid, a) for sid, a in answers if a["ids"]]
    if not down and sum(len(a["ids"]) for _, a in holders) == 1:
        sole_sid, sole_body = holders[0]
        # One Creator in all: its own currency and no subtotals, as on a Box.
        try:
            if local and ctx is not None and sole_sid == ctl_id:
                native = encode(await rr.parts(ctx, _raw_for(ctl_id), now=now, merge=False, tz_override=tz,
                                               week_start_override=week_start, local_only=True))
            else:
                native = await _ask(doc, sole_sid, _raw_for(sole_sid), headers, merge=False, **extra)
            if want is not None and _bounds(native) != want:
                raise cell_fanout.CellDown(f"{sole_sid} returned window {_bounds(native)}, expected {want}")
            if by_cell is not None and not set(native.get("ids") or ()).issubset(set(by_cell[sole_sid])):
                raise cell_fanout.CellDown(f"{sole_sid} returned unauthorized Creators")
            answers = [(sole_sid, native)]
        except (cell_fanout.CellDown, httpx.HTTPError) as e:
            if _needs_native(sole_body):
                raise rr.RecipeError({"cells": f"Cell {sole_sid} did not answer ({e})"}, 503) from None
            log.warning("Cells: Cell %s did not answer the one-Creator re-ask (%s)", sole_sid, e)
    return _parts(recipe, [a for _, a in answers], down)


def _parts(recipe: Any, bodies: list[dict[str, Any]], down: list[str]) -> rr.Parts:
    names: dict[str, dict[Any, str]] = {}
    for a in bodies:
        held = set(a["ids"])
        for dim, pairs in a["names"].items():
            names.setdefault(dim, {}).update((_key(k), v) for k, v in pairs if dim != "creator" or k in held)
    ids = [i for a in bodies for i in a["ids"]]
    subs = [a["subtotals"] for a in bodies if a["subtotals"] is not None]
    solo = len(bodies) == 1 and len(ids) == 1
    first = bodies[0]
    return rr.Parts(recipe=recipe, frm=date.fromisoformat(first["frm"]), to=date.fromisoformat(first["to"]),
                    tz=first["tz"], ids=ids, currency=first["currency"] if solo else tx_rollup.USD,
                    mixed=any(a["mixed"] for a in bodies),
                    cells=[{k: _key(v) for k, v in c.items()} for a in bodies for c in a["cells"]],
                    names=names, notes=_notes(bodies, down),
                    subtotals=first["subtotals"] if solo else (tx_rollup.merge(*subs) if subs else None))
