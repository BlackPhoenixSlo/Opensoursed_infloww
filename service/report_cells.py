from __future__ import annotations

import asyncio
import logging
from datetime import date
from typing import Any

import httpx

import cell_fanout
import report_recipe as rr
import tx_rollup

log = logging.getLogger("of-relay.report_cells")

PATH = "/admin/reports/run"


def encode(p: rr.Parts) -> dict[str, Any]:
    return {"frm": p.frm.isoformat(), "to": p.to.isoformat(), "tz": p.tz, "ids": p.ids, "currency": p.currency,
            "mixed": p.mixed, "cells": p.cells, "notes": p.notes, "subtotals": p.subtotals,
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


async def _ask(doc: dict, sid: str, raw: Any, headers: dict[str, str], *, merge: bool) -> dict[str, Any]:
    r = await cell_fanout.ask(doc, sid, "POST", PATH, headers=headers,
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


async def merged(raw: Any) -> rr.Parts:
    recipe = rr.parse(raw)
    try:
        doc = cell_fanout.placement()
        headers = await cell_fanout.actor_cookie(doc)
    except cell_fanout.CellDown as e:
        raise rr.RecipeError({"cells": str(e)}, 503) from None
    one = recipe.creators[0] if recipe.creators and len(recipe.creators) == 1 else None
    if one is not None and (home := cell_fanout.owner(doc, str(one))) is not None:
        try:
            return _parts(recipe, [await _ask(doc, home, raw, headers, merge=False)], [])
        except (cell_fanout.CellDown, httpx.HTTPError) as e:
            raise rr.RecipeError({"cells": f"Cell {home} did not answer ({e})"}, 503) from None
    sids = cell_fanout.data_cells(doc)
    got = await asyncio.gather(*(_ask(doc, sid, raw, headers, merge=True) for sid in sids), return_exceptions=True)
    answers: list[tuple[str, dict[str, Any]]] = []
    down: list[str] = []
    for sid, g in zip(sids, got):
        if isinstance(g, rr.RecipeError):
            raise g
        if isinstance(g, (cell_fanout.CellDown, httpx.HTTPError)):
            log.warning("Cells: Cell %s left out of the report (%s)", sid, g)
            down.append(sid)
        elif isinstance(g, BaseException):
            raise g
        else:
            answers.append((sid, g))
    if not answers:
        raise rr.RecipeError({"cells": f"no data Cell answered ({', '.join(down) or 'none placed'})"}, 503)
    holders = [(sid, a) for sid, a in answers if a["ids"]]
    if not down and sum(len(a["ids"]) for _, a in holders) == 1:
        # One Creator in all: its own currency and no subtotals, as on a Box.
        try:
            answers = [(holders[0][0], await _ask(doc, holders[0][0], raw, headers, merge=False))]
        except (cell_fanout.CellDown, httpx.HTTPError) as e:
            log.warning("Cells: Cell %s did not answer the one-Creator re-ask (%s)", holders[0][0], e)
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
