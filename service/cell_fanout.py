from __future__ import annotations

import asyncio
import logging
import os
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


def _owner_sid(doc: dict, account_id: str) -> str | None:
    hits = [(k.partition(":")[0], sid) for k, sid in doc["accounts"].items() if k.partition(":")[2] == account_id]
    if len(hits) == 1:
        sid = hits[0][1]
    elif len(hits) > 1:
        import accounts
        sid = doc["accounts"].get(f"{accounts.get_platform(account_id)}:{account_id}")
        if sid is None:
            raise CellDown(f"ambiguous placement for account {account_id}")
    else:
        sid = doc.get("intake")
    return sid if isinstance(sid, str) and isinstance(doc["cells"].get(sid), dict) else None


def owner(doc: dict, account_id: str) -> str | None:
    sid = _owner_sid(doc, account_id)
    row = doc["cells"].get(sid) if isinstance(sid, str) else None
    return sid if isinstance(row, dict) and row.get("role") == "data" else None


def control_owns(doc: dict, account_id: str | None = None) -> bool:
    cid = os.environ.get("OI_CELL_ID", "")
    if not cid:
        return False
    if account_id is not None:
        return _owner_sid(doc, account_id) == cid
    return cid in doc["accounts"].values()


def _client(base: str, timeout: httpx.Timeout) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=base, timeout=timeout)


async def ask(doc: dict, sid: str, method: str, path: str, *, headers: dict[str, str],
              params: dict[str, Any] | None = None, json: Any = None,
              timeout: httpx.Timeout = ASK_TIMEOUT) -> httpx.Response:
    row = doc["cells"][sid]
    relay = str(row.get("control_relay") or row["relay"])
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


async def _identities(creds, doc: dict, sids: list[str], method: str) -> dict[str, dict[str, str]] | httpx.Response:
    import auth
    import toolbox
    if creds.authorization:
        olds = [sid for sid in sids if legacy(doc, sid)]
        legacy_hdr: dict[str, str] | None = None
        if olds:
            tok = auth.get_request_token() if (doc.get("min_cell_proto") or 1) >= actor_token.TOKEN_CLAIM_PROTO else None
            # A legacy Cell refuses bearers; without the `tok` claim an Actor cookie would drop the token's write limits.
            if method != "GET" and tok is None:
                return _fail(503, "legacy_cell_token_write", cells=olds)
            try:
                legacy_hdr = await actor_cookie(doc, tok)
            except CellDown as e:
                return _fail(401, "session_required", why=str(e))
        return {sid: (legacy_hdr if legacy(doc, sid) else {"Authorization": creds.authorization}) for sid in sids}
    r = await toolbox.raw(td.Request("POST", "/auth/actor", {}, None, {}), creds)
    prefix = f"{actor_token.COOKIE}="
    token = next((v.split(";", 1)[0][len(prefix):] for v in r.headers.get_list("set-cookie") if v.startswith(prefix)), "")
    if not (r.status_code == 200 and token):
        return r
    cookie = {"Cookie": prefix + token}
    return {sid: cookie for sid in sids}


def _fail(status: int, error: str, **extra: Any) -> httpx.Response:
    return httpx.Response(status, json={"detail": {"error": error, **extra}})


async def send(t: td.Tool, req: td.Request, creds) -> httpx.Response:
    import auth
    import toolbox
    aid = req.headers.get("X-Account-Id")
    scope = (cell_mode.scope_rows().get(f"{t.method} {t.path}") or {}).get("scope")
    single = bool(aid) and scope != "agency"
    if not single and not (t.method == "GET" and t.path in MERGED):
        return await toolbox.raw(req, creds)
    user = auth.get_request_user()
    if single and user is not None and aid not in user.account_ids:
        return _fail(403, "not your account")
    try:
        doc = placement()
        targets = [owner(doc, aid)] if single else data_cells(doc)
    except CellDown as e:
        return _fail(503, "placement_unavailable", why=str(e))
    if None in targets:
        return await toolbox.raw(req, creds)
    local = not single and control_owns(doc)
    idents = await _identities(creds, doc, targets, req.method) if targets else {}
    if isinstance(idents, httpx.Response):
        return idents
    extra_hdrs = {k: v for k, v in (("X-Forwarded-Host", creds.forwarded_host), ("X-Forwarded-Proto", creds.forwarded_proto)) if v}
    if single:
        headers = {**idents[targets[0]], **req.headers, **extra_hdrs}
        timeout = SEND_TIMEOUT if t.effect == "send" else ASK_TIMEOUT
        try:
            return await ask(doc, targets[0], req.method, req.path, headers=headers, params=req.query, json=req.json,
                             timeout=timeout)
        except httpx.HTTPError as e:
            log.warning("Cells: Cell %s did not answer %s %s (%s)", targets[0], req.method, req.path, e)
            if t.effect in ("write", "send") and not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
                return _fail(503, "cell_outcome_uncertain", cells=[targets[0]])
            return _fail(503, "cell_unavailable", cells=[targets[0]])
    local_ans: list[tuple[str, Any]] = []
    if local:
        try:
            local_ans.append((os.environ.get("OI_CELL_ID", "control"), await toolbox.raw(req, creds)))
        except Exception as e:
            local_ans.append((os.environ.get("OI_CELL_ID", "control"), e))
    got = await asyncio.gather(*(ask(doc, sid, req.method, req.path,
                                     headers={**idents[sid], **req.headers, **extra_hdrs}, params=req.query)
                                 for sid in targets), return_exceptions=True)
    return merge(t.path, [*local_ans, *zip(targets, got)],
                 allowed=user.account_ids if user is not None else None)


def merge(path: str, answers: list[tuple[str, Any]], *, allowed: frozenset[str] | None = None) -> httpx.Response:
    keys, order = MERGED[path]
    primary = keys[0]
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
        if isinstance(body, dict) and isinstance(body.get(primary), list):
            ok.append(body)
            continue
        if isinstance(r, httpx.Response) and 400 <= r.status_code < 500:
            first_refusal = first_refusal or r
        log.warning("Cells: Cell %s left out of %s (%s)", sid, path, r.status_code if isinstance(r, httpx.Response) else r)
        unavailable.append({"cell": sid, "status": r.status_code if isinstance(r, httpx.Response) else None})
    if not ok:
        return first_refusal if first_refusal is not None else _fail(
            503, "cell_unavailable", cells=[u["cell"] for u in unavailable])
    out = dict(ok[0])
    best_subs = (min((b.get("active_subs_source") for b in ok), key=lambda s: _SUBS.get(s, 2))
                 if "active_subs_source" in out else None)
    id_field = "id" if path == "/admin/accounts" else "account_id"
    for key in keys:
        rows: list = []
        seen: set = set()
        for body in ok:
            drop_fallback = (key == "per_model" and best_subs == "subscription_expires_at"
                             and body.get("active_subs_source") != best_subs)
            for row in body.get(key) or []:
                if allowed is not None and isinstance(row, dict) and key != "partial":
                    aid = row.get(id_field)
                    if aid is not None and str(aid) not in allowed:
                        continue
                ident = row.get("id") if key == "watchers" and isinstance(row, dict) else None
                if ident is not None and ident in seen:
                    continue
                seen.add(ident)
                if drop_fallback and isinstance(row, dict):
                    row = {**row, "active_subs_count": 0, "arpu_cents": None}
                rows.append(row)
        if key in out or rows:
            out[key] = order(rows) if order else rows
    if path == "/admin/accounts":
        ids = [a.get("id") for a in out.get("accounts") or []]
        actives = [b.get("active_account_id") for b in ok if b.get("active_account_id") in ids]
        out["active_account_id"] = actives[0] if actives else (ids[0] if ids else None)
    if best_subs is not None:
        out["active_subs_source"] = best_subs
    if "overall_status" in out:
        worst = max((b.get("overall_status") for b in ok), key=lambda s: _TIER.get(s, 2))
        out["overall_status"] = "red" if unavailable else worst
    if unavailable:
        out["unavailable"] = unavailable
    return httpx.Response(200, json=out)
