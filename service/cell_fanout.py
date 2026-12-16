from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

import httpx

import actor_token
import cell_mode
import toolbox_decide as td

log = logging.getLogger("of-relay.cell_fanout")

ASK_TIMEOUT = httpx.Timeout(60.0, connect=5.0)
SEND_TIMEOUT = httpx.Timeout(None, connect=5.0)
ACTOR_TTL_S = 120
_TIER = {"green": 0, "yellow": 1, "red": 2}
_SUBS = {"subscription_expires_at": 0, "transactions_31d": 1, "unavailable": 2}


class CellDown(Exception):
    pass


def on() -> bool:
    return cell_mode.is_control()


def _per_model(rows: list) -> list:
    rows = sorted(rows, key=lambda r: -(r.get("total_revenue_cents") or 0))
    return sorted(rows, key=lambda r: (r.get("currency") != "USD", r.get("currency") is None, r.get("currency") or ""))


def _rules(rows: list) -> list:
    return sorted(rows, key=lambda r: (str(r.get("kind") or ""), r.get("account_id") or "", r.get("id") or 0))


MERGED: dict[str, tuple[tuple[str, ...], Callable[[list], list] | None]] = {
    "/admin/accounts": (("accounts", "watchers", "partial"), None),
    "/admin/ingest/transactions/health": (("accounts",), None),
    "/admin/stats/per-model": (("per_model",), _per_model),
    "/admin/automation-rules": (("rules",), _rules),
}


def placement() -> dict:
    try:
        doc = cell_mode.read_placement()
        if isinstance(doc.get("cells"), dict) and isinstance(doc.get("accounts"), dict):
            return doc
    except (KeyError, OSError, ValueError, AttributeError):
        pass
    raise CellDown("placement unreadable")


def data_cells(doc: dict) -> list[str]:
    return sorted(c for c, row in doc["cells"].items() if isinstance(row, dict) and row.get("role") == "data")


def legacy(doc: dict, sid: str) -> bool:
    return doc["cells"][sid].get("legacy") is True


def owner(doc: dict, account_id: str) -> str | None:
    key = next((k for k in doc["accounts"] if k.partition(":")[2] == account_id), None)
    sid = doc["accounts"][key] if key is not None else doc.get("intake")
    row = doc["cells"].get(sid) if isinstance(sid, str) else None
    return sid if isinstance(row, dict) and row.get("role") == "data" else None


def _client(base: str, timeout: httpx.Timeout) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=base, timeout=timeout)


async def ask(doc: dict, sid: str, method: str, path: str, *, headers: dict[str, str],
              params: dict[str, Any] | None = None, json: Any = None,
              timeout: httpx.Timeout = ASK_TIMEOUT) -> httpx.Response:
    row = doc["cells"][sid]
    relay = str(row["relay"])
    base = relay if "://" in relay else f"http://{relay}"
    # X-Cell-Expect: a Creator moved since this placement was read is refused there, not served twice.
    pin = {"X-Cell-Id": sid, "X-Cell-Expect": f"{sid}.{row.get('epoch')}"}
    async with _client(base.rstrip("/"), timeout) as c:
        return await c.request(method, path, params=params or None, json=json, headers={**headers, **pin})


async def actor_cookie(doc: dict, tok: tuple[int, str, str] | None = None) -> dict[str, str]:
    import auth
    from db.engine import get_session
    user, imp = auth.get_request_user(), auth.get_impersonation()
    if user is None:
        raise CellDown("no signed-in user to act for")
    async with get_session() as s:
        gen = int(await actor_token.grant_gen(s) or 0)
    until = int(time.time()) + ACTOR_TTL_S
    olds = {sid for sid in doc["cells"] if legacy(doc, sid)}
    held = frozenset(user.account_ids) & frozenset(a.partition(":")[2] for a, sid in doc["accounts"].items() if sid in olds)
    token = (actor_token.mint("user", imp.real_user_id, ggen=gen, eff_id=imp.impersonated_user_id, until=until,
                              accounts=held)
             if imp is not None else actor_token.mint("user", user.id, ggen=gen, until=until, accounts=held, tok=tok))
    return {"Cookie": f"{actor_token.COOKIE}={token}"}


async def _identity(creds, doc: dict, sids: list[str], method: str) -> dict[str, str] | httpx.Response:
    import auth
    import toolbox
    if creds.authorization and not any(legacy(doc, sid) for sid in sids):
        return {"Authorization": creds.authorization}
    if creds.authorization:
        tok = auth.get_request_token() if (doc.get("min_cell_proto") or 1) >= actor_token.TOKEN_CLAIM_PROTO else None
        # A legacy Cell refuses bearers; without the `tok` claim an Actor cookie would drop the token's write limits.
        if method != "GET" and tok is None:
            return _fail(503, "legacy_cell_token_write", cells=[s for s in sids if legacy(doc, s)])
        try:
            return await actor_cookie(doc, tok)
        except CellDown as e:
            return _fail(401, "session_required", why=str(e))
    r = await toolbox.raw(td.Request("POST", "/auth/actor", {}, None, {}), creds)
    prefix = f"{actor_token.COOKIE}="
    token = next((v.split(";", 1)[0][len(prefix):] for v in r.headers.get_list("set-cookie") if v.startswith(prefix)), "")
    return {"Cookie": prefix + token} if r.status_code == 200 and token else r


def _fail(status: int, error: str, **extra: Any) -> httpx.Response:
    return httpx.Response(status, json={"detail": {"error": error, **extra}})


async def send(t: td.Tool, req: td.Request, creds) -> httpx.Response:
    import toolbox
    aid = req.headers.get("X-Account-Id")
    scope = (cell_mode.scope_rows().get(f"{t.method} {t.path}") or {}).get("scope")
    single = bool(aid) and scope != "agency"
    if not single and not (t.method == "GET" and t.path in MERGED):
        return await toolbox.raw(req, creds)
    try:
        doc = placement()
    except CellDown:
        return _fail(503, "placement_unavailable")
    targets = [owner(doc, aid)] if single else data_cells(doc)
    if None in targets:
        return await toolbox.raw(req, creds)
    ident = await _identity(creds, doc, targets, req.method)
    if isinstance(ident, httpx.Response):
        return ident
    headers = {**ident, **req.headers}
    for k, v in (("X-Forwarded-Host", creds.forwarded_host), ("X-Forwarded-Proto", creds.forwarded_proto)):
        if v:
            headers[k] = v
    if single:
        try:
            return await ask(doc, targets[0], req.method, req.path, headers=headers, params=req.query, json=req.json,
                             timeout=SEND_TIMEOUT)
        except httpx.HTTPError as e:
            log.warning("Cells: Cell %s did not answer %s %s (%s)", targets[0], req.method, req.path, e)
            return _fail(503, "cell_unavailable", cells=[targets[0]])
    got = await asyncio.gather(*(ask(doc, sid, req.method, req.path, headers=headers, params=req.query)
                                 for sid in targets), return_exceptions=True)
    return merge(t.path, list(zip(targets, got)))


def merge(path: str, answers: list[tuple[str, Any]]) -> httpx.Response:
    keys, order = MERGED[path]
    ok: list[dict] = []
    unavailable: list[dict[str, Any]] = []
    first_refusal = None
    for sid, r in answers:
        body = None
        if isinstance(r, httpx.Response) and r.status_code == 200:
            try:
                body = r.json()
            except ValueError:
                pass
        if isinstance(body, dict):
            ok.append(body)
            continue
        if isinstance(r, httpx.Response):
            first_refusal = first_refusal or r
        log.warning("Cells: Cell %s left out of %s (%s)", sid, path, r.status_code if isinstance(r, httpx.Response) else r)
        unavailable.append({"cell": sid, "status": r.status_code if isinstance(r, httpx.Response) else None})
    if not ok:
        return first_refusal if first_refusal is not None and first_refusal.status_code < 500 else _fail(
            503, "cell_unavailable", cells=[u["cell"] for u in unavailable])
    out = dict(ok[0])
    for key in keys:
        rows: list = []
        seen: set = set()
        for body in ok:
            for row in body.get(key) or []:
                ident = row.get("id") if key == "watchers" and isinstance(row, dict) else None
                if ident is not None and ident in seen:
                    continue
                seen.add(ident)
                rows.append(row)
        if key in out or rows:
            out[key] = order(rows) if order else rows
    if path == "/admin/accounts":
        ids = [a.get("id") for a in out.get("accounts") or []]
        actives = [b.get("active_account_id") for b in ok if b.get("active_account_id") in ids]
        out["active_account_id"] = actives[0] if actives else (ids[0] if ids else None)
    if "active_subs_source" in out:
        out["active_subs_source"] = min((b.get("active_subs_source") for b in ok), key=lambda s: _SUBS.get(s, 2))
    if "overall_status" in out:
        worst = max((b.get("overall_status") for b in ok), key=lambda s: _TIER.get(s, 2))
        out["overall_status"] = "red" if unavailable else worst
    if unavailable:
        out["unavailable"] = unavailable
    return httpx.Response(200, json=out)
