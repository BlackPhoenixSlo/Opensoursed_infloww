from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse

log = logging.getLogger("of-relay.actor-token")

COOKIE = "oi_actor"
VERSION = 1
# A relay older than TOKEN_CLAIM_PROTO ignores `tok`; a new version makes it refuse the cookie instead of dropping the limits.
TOK_VERSION = 2
TTL_S = 86400
# A legacy Cell never sees Control's grant_gen and a stopped impersonation only drops its cookie, so expiry is their only revocation.
LEGACY_TTL_S = 900
SKEW_S = 60
TOKEN_CLAIM_PROTO = 3
# Only data cells hard-refuse a bad token; these stay as without a cookie so probes, share links and the Agency copy work.
_AGED_OPEN = ("/livez", "/readyz", "/fleet/", "/t/", "/share/", "/api/cell/hold", "/.well-known/")
_OPEN = (*_AGED_OPEN, "/auth/", "/chatter/")

ROLE = os.environ.get("OI_CELL_ROLE", "")
DATA = ROLE == "data"
_private: Ed25519PrivateKey | None = None
_public: Ed25519PublicKey | None = None
_agency = ""


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _raw_public(key: Ed25519PublicKey) -> str:
    return _b64(key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def configure(agency: str) -> None:
    global _private, _public, _agency, ROLE, DATA
    _agency, _private, _public = agency, None, None
    ROLE = os.environ.get("OI_CELL_ROLE", "")
    DATA = ROLE == "data"
    key_file = os.environ.get("OI_CELL_ACTOR_KEY_FILE", "").strip()
    pub = os.environ.get("OI_CELL_ACTOR_PUBKEY", "").strip()
    if key_file and ROLE != "control":
        raise SystemExit("Cells: refusing to start: only the Control cell may hold the Actor token private key"
                         " (unset OI_CELL_ACTOR_KEY_FILE on this Cell)")
    if key_file:
        try:
            key = serialization.load_pem_private_key(Path(key_file).read_bytes(), password=None)
        except (OSError, ValueError) as e:
            raise SystemExit(f"Cells: refusing to start: OI_CELL_ACTOR_KEY_FILE {key_file} is unreadable ({e})")
        if not isinstance(key, Ed25519PrivateKey):
            raise SystemExit(f"Cells: refusing to start: {key_file} is not an Ed25519 private key")
        if pub and pub != _raw_public(key.public_key()):
            raise SystemExit("Cells: refusing to start: OI_CELL_ACTOR_PUBKEY does not match OI_CELL_ACTOR_KEY_FILE")
        _private, _public = key, key.public_key()
    elif pub:
        try:
            _public = Ed25519PublicKey.from_public_bytes(_unb64(pub))
        except ValueError as e:
            raise SystemExit(f"Cells: refusing to start: OI_CELL_ACTOR_PUBKEY is not an Ed25519 public key ({e})")
    if _public is None:
        log.error("Cells: no Actor token key (OI_CELL_ACTOR_PUBKEY / OI_CELL_ACTOR_KEY_FILE): every oi_actor is refused")
    elif ROLE == "control" and _private is None:
        log.error("Cells: Control cell has no OI_CELL_ACTOR_KEY_FILE: it cannot mint oi_actor")


@dataclass(frozen=True)
class Claims:
    agency: str
    kind: str
    id: str
    eff_id: str
    ro: bool
    iat: int
    exp: int
    ggen: int
    accounts: frozenset[str] = frozenset()
    iat_ms: int = 0
    tok: tuple[int, str, str] | None = None


def mint(kind: str, pid: str, *, ggen: int, eff_id: str | None = None, now: float | None = None,
         until: int | None = None, accounts: frozenset[str] = frozenset(),
         tok: tuple[int, str, str] | None = None) -> str:
    if _private is None:
        raise RuntimeError("only the Control cell mints Actor tokens")
    iat_ms = int((now if now is not None else time.time()) * 1000)
    iat = iat_ms // 1000
    eff = eff_id or pid
    exp = iat + (LEGACY_TTL_S if accounts or eff != pid else TTL_S)
    body = {"v": VERSION if tok is None else TOK_VERSION, "agency": _agency, "kind": kind, "id": pid, "eff_id": eff, "ro": eff != pid,
            "iat": iat, "iat_ms": iat_ms, "exp": min(exp, until if until is not None else exp), "ggen": int(ggen)}
    if accounts:
        body["accounts"] = sorted(accounts)
    if tok is not None:
        body["tok"] = {"id": tok[0], "name": tok[1], "access": tok[2]}
    payload = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    return f"{_b64(payload)}.{_b64(_private.sign(payload))}"


def mint_service(scope: str, *, ttl: int = 120, now: float | None = None) -> str:
    if _private is None:
        raise RuntimeError("only the Control cell mints service tokens")
    iat = int(now if now is not None else time.time())
    body = {"v": VERSION, "agency": _agency, "svc": scope, "iat": iat, "exp": iat + ttl}
    payload = json.dumps(body, separators=(",", ":"), sort_keys=True).encode()
    return f"{_b64(payload)}.{_b64(_private.sign(payload))}"


def verify_service(raw: str, scope: str, now: float | None = None) -> bool:
    if _public is None or not raw:
        return False
    try:
        p64, s64 = raw.split(".")
        payload = _unb64(p64)
        _public.verify(_unb64(s64), payload)
        d = json.loads(payload)
    except (ValueError, InvalidSignature):
        return False
    t = now if now is not None else time.time()
    return (isinstance(d, dict) and d.get("v") == VERSION and d.get("agency") == _agency and d.get("svc") == scope
            and _int(d.get("iat")) and _int(d.get("exp")) and 0 < d["exp"] - d["iat"] <= LEGACY_TTL_S
            and d["iat"] <= t + SKEW_S and t < d["exp"])


def _int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def verify(raw: str, now: float | None = None) -> tuple[Claims | None, str]:
    if _public is None:
        return None, "actor_invalid"
    try:
        p64, s64 = raw.split(".")
        payload = _unb64(p64)
        _public.verify(_unb64(s64), payload)
        d = json.loads(payload)
    except (ValueError, InvalidSignature):
        return None, "actor_invalid"
    ok = (isinstance(d, dict) and d.get("v") == (VERSION if "tok" not in d else TOK_VERSION) and d.get("agency") == _agency
          and d.get("kind") in ("user", "chatter") and all(isinstance(d.get(k), str) and d[k] for k in ("id", "eff_id"))
          and isinstance(d.get("ro"), bool) and d["ro"] == (d["eff_id"] != d["id"])
          and (d["kind"] == "user" or not d["ro"])
          and isinstance(d.get("accounts", []), list)
          and all(isinstance(a, str) for a in d.get("accounts", []))
          and all(_int(d.get(k)) for k in ("iat", "exp", "ggen"))
          and ("tok" not in d or (d["kind"] == "user" and not d["ro"] and isinstance(d["tok"], dict)
                                  and _int(d["tok"].get("id"))
                                  and all(isinstance(d["tok"].get(k), str) for k in ("name", "access"))))
          and ("iat_ms" not in d or (_int(d["iat_ms"]) and d["iat_ms"] // 1000 == d["iat"]))
          and 0 < d["exp"] - d["iat"] <= (LEGACY_TTL_S if d.get("accounts") or d["ro"] else TTL_S))
    if not ok:
        return None, "actor_invalid"
    t = now if now is not None else time.time()
    if d["iat"] > t + SKEW_S:
        return None, "actor_invalid"
    if t >= d["exp"]:
        return None, "actor_expired"
    return Claims(d["agency"], d["kind"], d["id"], d["eff_id"], d["ro"], d["iat"], d["exp"], d["ggen"],
                  frozenset(d.get("accounts", [])), d.get("iat_ms", d["iat"] * 1000),
                  (d["tok"]["id"], d["tok"]["name"], d["tok"]["access"]) if "tok" in d else None), ""


_CALL_DOMAIN = b"oi-control-call\n"
CALL_TTL_S = 60


def mint_call(aud: str, now: float | None = None) -> str:
    if _private is None:
        raise RuntimeError("only the Control cell signs Cell calls")
    iat = int(now if now is not None else time.time())
    payload = json.dumps({"v": VERSION, "agency": _agency, "aud": aud, "iat": iat, "exp": iat + CALL_TTL_S},
                         separators=(",", ":"), sort_keys=True).encode()
    return f"{_b64(payload)}.{_b64(_private.sign(_CALL_DOMAIN + payload))}"


def _call(authorization: str | None, now: float | None = None) -> dict | None:
    if _public is None:
        return None
    try:
        p64, s64 = (authorization or "").removeprefix("Bearer ").strip().split(".")
        payload = _unb64(p64)
        _public.verify(_unb64(s64), _CALL_DOMAIN + payload)
        d = json.loads(payload)
    except (ValueError, InvalidSignature):
        return None
    t = now if now is not None else time.time()
    ok = (isinstance(d, dict) and d.get("v") == VERSION and d.get("agency") == _agency
          and _int(d.get("iat")) and _int(d.get("exp")) and 0 < d["exp"] - d["iat"] <= CALL_TTL_S
          and d["iat"] <= t + SKEW_S and t < d["exp"])
    return d if ok else None


def call_ok(authorization: str | None, aud: str, now: float | None = None) -> bool:
    d = _call(authorization, now)
    return d is not None and d.get("aud") == aud


async def _control_gen() -> int | None:
    from db.engine import get_session
    async with get_session() as s:
        return await grant_gen(s)


async def committed_gen() -> int | None:
    import commit_cache
    return await commit_cache.read(("grant_gen",), _control_gen, ("agency_copy_version",))


async def session_gen() -> int | None:
    return await committed_gen() if held_gen() is not None else None


async def grant_gen(s) -> int | None:
    from sqlalchemy import text
    return (await s.execute(text("SELECT grant_gen FROM agency_copy_version"))).scalar()


def aged_refusal(request):
    if not DATA or request.url.path.startswith(_AGED_OPEN):
        return None
    auth = request.headers.get("authorization")
    if COOKIE not in request.cookies and (not auth or _call(auth) is not None):
        return None
    import agency_copy
    if not agency_copy.aged():
        return None
    return JSONResponse({"detail": {"error": agency_copy.GRANT_AGE_MSG}}, status_code=503,
                        headers={"Cache-Control": "no-store"})


def held_gen() -> int | None:
    import agency_copy
    if DATA:
        return agency_copy.held_grant_gen()
    return agency_copy.control_grant_gen() if ROLE == "control" else None


def moved(ggen: int | None) -> bool:
    if ggen is None or not (DATA or ROLE == "control"):
        return False
    gen = held_gen()
    if gen is None:
        return not DATA
    return gen > ggen


def stream_refusal(claims: Claims | None):
    return refused("/events", "actor_stale") if claims is not None and moved(claims.ggen) else None


def is_open(path: str) -> bool:
    return path != "/chatter/me/accounts" and path.startswith(_OPEN)


def data() -> bool:
    import cell_mode
    return DATA or cell_mode.front()


def refused(path: str, reason: str):
    if not data() or is_open(path):
        return None
    return refusal_response(reason)


def refusal_response(reason: str) -> JSONResponse:
    return JSONResponse({"detail": {"error": reason}}, status_code=401, headers={"Cache-Control": "no-store"})


async def resolve(request):
    import cell_mode
    raw = request.cookies.get(COOKIE)
    if not raw:
        return None
    is_data, legacy = data(), cell_mode.front()
    if not is_data:
        import chatters
        c = request.cookies.get(chatters.COOKIE_NAME)
        if c and chatters.parse_cookie_issued(c):
            return None
    claims, why = verify(raw)
    if claims is None:
        return refused(request.url.path, why)
    if not is_data and (claims.kind == "user" or request.method not in ("GET", "HEAD", "OPTIONS")):
        return None
    if legacy and not claims.accounts:
        return refused(request.url.path, "actor_stale")
    if not legacy:
        if DATA:
            import agency_copy
            gen = request.state.grant_gen = agency_copy.held_grant_gen()
        else:
            gen = await committed_gen()
            request.state.grant_gen = gen if held_gen() is not None else None
        if gen is None or claims.ggen < gen:
            return refused(request.url.path, "actor_stale")
    if is_data and claims.kind == "user":
        import auth
        if not await auth.apply_actor(claims):
            return refused(request.url.path, "actor_revoked")
    request.state.oi_actor = claims
    return None


async def chatter_identity(claims: Claims):
    import cell_mode
    import chatters
    from session_stamps import actor_revoked
    entry = await chatters.cached_identity(claims.id)
    if entry is None or actor_revoked(claims.iat_ms, entry.sessions_valid_after, entry.actors_valid_after):
        return None
    return entry.identity.scoped(claims.accounts) if cell_mode.front() else entry.identity


def clear(response) -> None:
    import auth
    response.delete_cookie(COOKIE, samesite="lax", httponly=True, secure=auth.cookie_secure(), path="/")


def set_cookie(response, token: str, exp: int) -> None:
    import auth
    response.set_cookie(COOKIE, token, max_age=max(1, exp - int(time.time())), httponly=True, samesite="lax",
                        secure=auth.cookie_secure(), path="/")


def _placement() -> dict:
    from cell_mode import read_placement
    try:
        doc = read_placement()
        if (isinstance(doc, dict) and isinstance(doc.get("accounts"), dict) and isinstance(doc.get("cells"), dict)
                and all(isinstance(row, dict) for row in doc["cells"].values())
                and all(isinstance(sid, str) for sid in doc["accounts"].values())):
            return doc
    except (KeyError, OSError, ValueError):
        pass
    raise HTTPException(status_code=503, detail={"error": "placement_unreadable"})


def router() -> APIRouter:
    r = APIRouter()

    @r.post("/auth/actor")
    async def renew(request: Request, response: Response) -> dict:
        """Mint `oi_actor` for the signed-in session (control only). A token alone is no proof: renewal rides the
        long-lived session cookies so logout, sign-out-everywhere and the impersonation TTL apply."""
        import auth
        import chatters
        from db.engine import get_session
        # Absent on old browsers and non-browser clients, which hold no victim cookie to clear.
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            raise HTTPException(status_code=403, detail={"error": "cross_site"})
        if _private is None:
            raise HTTPException(status_code=503, detail={"error": "actor_key_missing"})
        user, chatter = auth.get_request_user(), chatters.get_request_chatter()
        if getattr(request.state, "oi_actor", None) is not None or auth.get_request_token() is not None or (
                user is None and chatter is None):
            clear(response)
            raise HTTPException(status_code=401, detail={"error": "session_required"})
        async with get_session() as s:
            gen = int(await grant_gen(s) or 0)
        if user is None and getattr(request.state, "chatter_gen", None) != gen:
            entry = await chatters.load_identity(chatter.id)
            if entry is None:
                clear(response)
                raise HTTPException(status_code=401, detail={"error": "session_required"})
            chatter = entry.identity
        placement = _placement()
        legacy_ids = {sid for sid, c in placement["cells"].items() if c.get("legacy")}
        scoped = frozenset(a.partition(":")[2] for a, sid in placement["accounts"].items() if sid in legacy_ids)
        imp = auth.get_impersonation()
        if imp is not None:
            until = auth.impersonation_expires(request)
            token = mint("user", imp.real_user_id, ggen=gen, eff_id=imp.impersonated_user_id, until=until,
                         accounts=user.account_ids & scoped)
        elif user is not None:
            token = mint("user", user.id, ggen=gen, accounts=user.account_ids & scoped)
        else:
            token = mint("chatter", chatter.id, ggen=gen, accounts=chatter.account_ids & scoped)
        claims, _ = verify(token)
        if claims is None:
            clear(response)
            raise HTTPException(status_code=401, detail={"error": "session_required"})
        set_cookie(response, token, claims.exp)
        return {"exp": claims.exp, "ggen": gen, "ro": claims.ro}

    @r.get("/auth/cells")
    async def cells(response: Response) -> dict:
        import auth
        import chatters
        from db.engine import get_session
        response.headers["Cache-Control"] = "no-store"
        user, chatter = auth.get_request_user(), chatters.get_request_chatter()
        if user is None and chatter is None:
            raise HTTPException(status_code=401, detail={"error": "session_required"})
        doc = _placement()
        data = sorted(c for c, row in doc["cells"].items() if row.get("role") == "data")
        async with get_session() as s:
            import creator_reservations
            gen = int(await grant_gen(s) or 0)
            placed = await creator_reservations.placed_with_intake(s, doc)
            def _placed_grants(account_ids: set[str] | frozenset[str]) -> list[tuple[str, str]]:
                from accounts import get_platform
                placed_platforms: dict[str, list[str]] = {}
                for key in placed:
                    platform, sep, aid = key.partition(":")
                    if sep and aid in account_ids:
                        placed_platforms.setdefault(aid, []).append(platform)
                return [(platforms[0] if len(platforms) == 1 else get_platform(aid), aid)
                        for aid, platforms in sorted(placed_platforms.items())]

            if user is not None:
                granted = _placed_grants(user.account_ids)
                restricted = False
                actor = f"user:{user.id}"
            else:
                chatter_ids = {a.account_id for a in await chatters._flat_accounts_for(chatter)}
                granted = _placed_grants(chatter_ids)
                restricted = bool(await chatters._account_restrictions_for(s, chatter.id))
                actor = f"chatter:{chatter.id}"
        rows = [{"platform": p, "account_id": a, "cell": placed[f"{p}:{a}"]} for p, a in granted if f"{p}:{a}" in placed]
        ask = sorted({row["cell"] for row in rows}) if restricted else data
        pgen = doc.get("generation")
        control = next((c for c, row in sorted(doc.get("cells", {}).items())
                        if isinstance(row, dict) and row.get("role") == "control"), None)
        return {"actor": actor, "grant_gen": gen, "placement_gen": pgen if _int(pgen) else None,
                "accounts": rows, "cells": ask, "control": control}

    return r


def new_key(out: Path) -> str:
    out.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.generate()
    path = out / "actor_ed25519.pem"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    os.chmod(path, 0o600)
    pub = _raw_public(key.public_key())
    (out / "actor_ed25519.pub").write_text(pub + "\n")
    return pub


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Actor token key pair: rotation = new pair, then restart every Cell.")
    ap.add_argument("--new-key", metavar="DIR", required=True,
                    help="write actor_ed25519.pem (Control cell only) and actor_ed25519.pub (OI_CELL_ACTOR_PUBKEY)")
    print(new_key(Path(ap.parse_args().new_key)))
    sys.exit(0)
