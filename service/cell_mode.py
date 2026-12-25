from __future__ import annotations

import contextlib
import contextvars
import json
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.requests import HTTPConnection, Request
from starlette.routing import Match

import etag_wire
from capped_body import capped_body
from platform_metadata import PASTED_SESSION_PLATFORMS

CELL_PROTO = 3
LEGACY_PLACEMENT_PATH = Path("/oi/cell/placement.json")


def _refuse(msg: str) -> None:
    raise SystemExit(f"Cells: refusing to start: {msg}")


def read_placement() -> dict:
    with open(os.environ["OI_CELL_MAP"], "rb") as fh:
        return json.load(fh)


_placed_cache: tuple[tuple[int, int], dict] | None = None


def _cached_placement() -> dict:
    global _placed_cache
    path = os.environ.get("OI_CELL_MAP", "")
    if not path:
        return {}
    try:
        st = os.stat(path)
        stamp = (st.st_mtime_ns, st.st_ino)
        if _placed_cache is None or _placed_cache[0] != stamp:
            _placed_cache = (stamp, read_placement())
        return _placed_cache[1]
    except (OSError, ValueError):
        return {}


def is_intake() -> bool:
    cell = os.environ.get("OI_CELL_ID", "")
    return bool(cell) and _cached_placement().get("intake") == cell


def _placed_accounts() -> dict[str, str]:
    raw = _cached_placement().get("accounts")
    return raw if isinstance(raw, dict) else {}


def _intake_extra() -> dict[str, str]:
    if not is_intake():
        return {}
    import accounts
    import creator_reservations
    cell = os.environ.get("OI_CELL_ID", "")
    placed_map = _placed_accounts()
    placed_elsewhere = {k.partition(":")[2] for k, c in placed_map.items() if c != cell}
    placed_here: dict[str, set[str]] = {}
    for k, c in placed_map.items():
        if c == cell and ":" in k:
            p, _, aid = k.partition(":")
            placed_here.setdefault(aid, set()).add(p)
    mine = {a.strip().partition(":")[2] for a in os.environ.get("OI_ACCOUNTS", "").split(",") if ":" in a}
    refused = creator_reservations.refused_intake_ids()
    out = {}
    for aid in accounts.account_ids() - placed_elsewhere - mine - refused:
        try:
            plat = accounts.get_platform(aid)
        except Exception:
            continue
        if aid in placed_here and plat not in placed_here[aid]:
            continue
        out[aid] = plat
    return out


def boot_check() -> None:
    path = os.environ.get("OI_CELL_MAP", "")
    try:
        doc = read_placement()
    except (KeyError, OSError, ValueError) as e:
        _refuse(f"OI_CELL_MAP {path} is unreadable ({e})")
    proto = doc.get("min_cell_proto") if isinstance(doc, dict) else None
    if (not isinstance(doc, dict) or doc.get("schema") != 1 or not isinstance(doc.get("cells"), dict)
            or not isinstance(proto, int) or isinstance(proto, bool)):
        _refuse(f"OI_CELL_MAP {path} is not Placement v1")
    agency = doc.get("agency")
    if not isinstance(agency, str) or not agency.strip():
        _refuse(f"OI_CELL_MAP {path} has no agency")
    cell_id = os.environ.get("OI_CELL_ID", "")
    if not cell_id:
        _refuse("OI_CELL_ID is unset")
    cell = doc["cells"].get(cell_id)
    if not isinstance(cell, dict):
        _refuse(f"Cell {cell_id} is not in {path}")
    local_role = role() or ""
    if local_role != cell.get("role"):
        _refuse(f"OI_CELL_ROLE={local_role!r} but Placement gives Cell {cell_id} role {cell.get('role')!r}")
    if proto > CELL_PROTO:
        _refuse(f"Placement needs min_cell_proto {proto}; this Relay speaks {CELL_PROTO}")
    try:
        scope_rows()
    except (OSError, ValueError, KeyError) as e:
        _refuse(f"Cell scope {SCOPE_PATH} is unreadable ({e})")
    import actor_token
    actor_token.configure(agency)


_front: contextvars.ContextVar[bool] = contextvars.ContextVar("oi_cell_front", default=False)


def front() -> bool:
    return _front.get()


def cells_on() -> bool:
    return bool(os.environ.get("OI_CELL_MAP")) or _front.get()


def legacy_boot() -> None:
    if os.environ.get("OI_CELL_MAP"):
        _refuse("OI_LEGACY_CELL and OI_CELL_MAP are exclusive (a legacy Cell is the old relay, not a Placement Cell)")
    if os.environ.get("OI_CELL_ROLE") or os.environ.get("OI_CELL_ACTOR_KEY_FILE"):
        _refuse("a legacy Cell takes no OI_CELL_ROLE / OI_CELL_ACTOR_KEY_FILE")
    missing = [k for k in ("OI_CELL_ID", "OI_EPOCH", "OI_ACCOUNTS", "OI_CELL_ACTOR_PUBKEY") if not os.environ.get(k, "").strip()]
    if missing:
        _refuse(f"OI_LEGACY_CELL needs {', '.join(missing)}")
    try:
        scope_rows()
    except (OSError, ValueError, KeyError) as e:
        _refuse(f"Cell scope {SCOPE_PATH} is unreadable ({e})")
    import actor_token
    actor_token.configure(os.environ["OI_LEGACY_CELL"])


class LegacyFront:
    # Only the front door's Caddy sets X-Cell-Expect; a forged one only narrows the request to the data-Cell auth path.
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or not any(k == b"x-cell-expect" for k, _ in scope.get("headers", ())):
            return await self.app(scope, receive, send)
        token = _front.set(True)
        try:
            await self.app(scope, receive, send)
        finally:
            _front.reset(token)


SCOPE_PATH = Path(__file__).resolve().with_name("cell_scope.json")
_doc: dict | None = None


def _scope() -> dict:
    global _doc
    if _doc is None:
        doc = json.loads(SCOPE_PATH.read_bytes())
        _doc = {"routes": doc["routes"], "jobs": doc["jobs"]}
    return _doc


def scope_rows() -> dict:
    return _scope()["routes"]


def role() -> str | None:
    if os.environ.get("OI_CELL_MAP"):
        return os.environ.get("OI_CELL_ROLE")
    return "data" if _front.get() else None


def is_control() -> bool:
    return role() == "control"


def runs_job(name: str) -> bool:
    row = _scope()["jobs"].get(name)
    return isinstance(row, dict) and (row.get("scope") != "agency" or is_control())


def owned(platform: str, account_id: str) -> bool:
    key = f"{platform}:{account_id}"
    if _assigned_here(key):
        return True
    if not is_intake():
        return False
    placed = _placed_accounts()
    if key in placed:
        return placed[key] == os.environ.get("OI_CELL_ID", "")
    return all(k.partition(":")[2] != account_id for k in placed)


def _assigned_here(key: str) -> bool:
    return key in {a.strip() for a in os.environ.get("OI_ACCOUNTS", "").split(",")}


def placement_owner(placement: dict, key: str) -> tuple[str | None, bool]:
    assigned = placement["accounts"]
    if placement["schema"] != 1 or not isinstance(assigned, dict) or not isinstance(placement["cells"], dict):
        raise ValueError("incomplete placement")
    intake = key not in assigned
    if intake and "intake" not in placement:
        return None, False
    target = placement["intake"] if intake else assigned[key]
    if not isinstance(target, str) or not target:
        raise ValueError("invalid placement owner")
    return target, intake


def live_owner(platform: str, account_id: str, *, intake: bool | None = None) -> bool:
    if not os.environ.get("OI_CELL_MAP"):
        return intake is not True and (owned(platform, account_id) if cells_on() or os.environ.get("OI_LEGACY_CELL") else True)
    placement = _cached_placement()
    sid = os.environ.get("OI_CELL_ID")
    key = f"{platform}:{account_id}"
    try:
        target, via_intake = placement_owner(placement, key)
        return bool(sid and sid == target and (intake is None or via_intake == intake)
                    and placement["cells"][sid]["role"] == "data" and _cell_is_live(placement, sid)
                    and (via_intake or _assigned_here(key)))
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def live_intake() -> bool:
    placement = _cached_placement()
    sid = os.environ.get("OI_CELL_ID")
    return bool(sid and sid == placement.get("intake") and _cell_is_live(placement, sid))


def live_legacy_owner(platform: str, account_id: str) -> bool:
    agency = os.environ.get("OI_LEGACY_CELL")
    sid = os.environ.get("OI_CELL_ID")
    if not agency or not sid or not owned(platform, account_id):
        return False
    try:
        placement = json.loads(LEGACY_PLACEMENT_PATH.read_bytes())
        cell = placement["cells"][sid]
        return (placement["schema"] == 1 and placement["agency"] == agency
                and placement["accounts"].get(f"{platform}:{account_id}") == sid
                and cell["legacy"] is True and cell["role"] == "data" and cell["state"] == "live"
                and str(cell["epoch"]) == os.environ.get("OI_EPOCH"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _cell_is_live(placement: dict, sid: str) -> bool:
    cell = placement.get("cells", {}).get(sid, {})
    box = os.environ.get("OI_CELL_INSTANCE", "").partition(":")[0]
    return (cell.get("state") == "live" and str(cell.get("epoch")) == os.environ.get("OI_EPOCH")
            and cell.get("box") == box)


def owned_platform(account_id: str) -> str | None:
    return _owned_platforms().get(str(account_id))


_STATE_KEY = "oi_cell_gen"
_data_gen: int | None = None


def owned_ids() -> frozenset[str]:
    ids = frozenset(a.strip().partition(":")[2] for a in os.environ.get("OI_ACCOUNTS", "").split(",") if ":" in a)
    return ids | frozenset(_intake_extra())


def owned_only(account_ids):
    ids = owned_ids()
    return [a for a in account_ids if str(a) in ids]


def data_gen() -> int | None:
    return _data_gen


def owned_set() -> frozenset[str] | None:
    return owned_ids() if cells_on() else None


def read_scope(ids):
    owned = owned_set()
    if owned is None:
        return ids
    return owned if ids is None else frozenset(ids) & owned


def clamp(ids):
    # Control keeps the full set: its /auth/* and /chatter/* routes list a person's Creators from it.
    return ids if ids is None or is_control() else read_scope(ids)


def install_meta(sync_url: str) -> int:
    global _data_gen
    path = sync_url.split("sqlite:///", 1)[1]
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS cell_meta (data_gen INTEGER NOT NULL DEFAULT 1, copy_epoch INTEGER,"
                   " copy_version INTEGER, section_sha TEXT, applied_at TEXT, confirmed_at TEXT, grant_gen INTEGER)")
        db.execute("INSERT INTO cell_meta (data_gen) SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM cell_meta)")
        _data_gen = int(db.execute("SELECT data_gen FROM cell_meta").fetchone()[0])
    return _data_gen


def refusal(status_code: int, error: str, **extra) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": error, **extra})


def track_writes():
    if not (cells_on() or os.environ.get("OI_LEGACY_CELL")):
        return contextlib.nullcontext()
    from cell_hold import writing

    return writing()


def writes_paused() -> bool:
    if not (cells_on() or os.environ.get("OI_LEGACY_CELL")):
        return False
    from cell_hold import writes_held

    return writes_held() is not None


def assert_owned_here(account_ids) -> None:
    if cells_on() and (stray := sorted({str(a) for a in account_ids} - owned_ids())):
        raise refusal(409, "not_owner", accounts=stray)


_BODY_INSPECT_MAX_BYTES = 32 * 1024 * 1024


async def _body_account(conn: HTTPConnection) -> str | None:
    if not isinstance(conn, Request) or conn.method in _SAFE or _route_key(conn) in _CAPPED_BODY_ROUTES:
        return None
    ct = conn.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if ct.startswith("multipart/") or ct == "application/x-www-form-urlencoded":
        return None
    raw = await capped_body(conn, _BODY_INSPECT_MAX_BYTES)
    if raw is None:
        raise refusal(413, "body_too_large")
    conn._body = raw
    if not raw:
        return None
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    field = "accountId" if _route_key(conn) in PASTED_SESSION_PLATFORMS else "account_id"
    v = body.get(field) if isinstance(body, dict) else None
    return str(v) if isinstance(v, (str, int)) and not isinstance(v, bool) and str(v) else None


_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_CONTROL_ROWS_OF_ANY_CREATOR = frozenset({"GET /admin/audit"})
_CAPPED_BODY_ROUTES = frozenset({"POST /admin/perflog/ingest"})


def _assert_paste_owner(platform: str, account_id: str) -> None:
    import accounts
    from auth import assert_account_owned

    assigned = _cached_placement().get("accounts", {})
    target = f"{platform}:{account_id}"
    if any(key != target and key.partition(":")[2] == account_id for key in assigned):
        assert_account_owned(account_id)
        raise refusal(409, "platform_collision")
    if not (live_legacy_owner(platform, account_id) if front() else live_owner(platform, account_id)):
        raise refusal(409, "not_owner")
    local = accounts.is_account(account_id)
    if target in assigned or local or front():
        assert_account_owned(account_id)
    if local:
        stored_platform = accounts.get_platform(account_id, strict=True)
        if stored_platform != platform:
            raise refusal(409, "platform_collision")


def _route_key(conn: HTTPConnection) -> str | None:
    path = getattr(conn.scope.get("route"), "path", None)
    if path is None:
        return None
    return f"{'WS' if conn.scope['type'] == 'websocket' else conn.scope['method']} {path}"


async def route_creator(conn: HTTPConnection) -> str | None:
    query = conn.query_params
    path_account = conn.path_params.get("account_id") if _route_key(conn) else None
    return (conn.headers.get("x-account-id") or query.get("account_id") or query.get("account")
            or path_account or await _body_account(conn))


_FANIN_KEY = "oi_cell_fanin"


def _scope_check(conn: HTTPConnection) -> tuple[str, dict, str]:
    key = _route_key(conn)
    row = scope_rows().get(key) if key else None
    scope = row.get("scope") if isinstance(row, dict) else None
    if key is None or scope in (None, "closed") or (scope == "fanin" and key not in FANIN and row.get("partial") != "fail"):
        raise refusal(403, "cell_scope_closed", route=key)
    if scope == "agency" and conn.scope.get("method", "GET") not in _SAFE and not is_control():
        raise refusal(403, "agency_write_on_data_cell", route=key)
    return key, row, scope


def account_path_param(conn: HTTPConnection) -> str | None:
    for route in conn.app.router.routes:
        match, scope = route.matches(conn.scope)
        if match == Match.FULL:
            return scope.get("path_params", {}).get("account_id")
    return None


async def route_guard(conn: HTTPConnection) -> None:
    if not cells_on():
        return
    key, row, scope = _scope_check(conn)
    if key == "POST /webhooks/fanvue":
        return
    if conn.scope["type"] == "http" and conn.scope["method"] not in _SAFE and os.environ.get("OI_CELL_MAP"):
        import cell_hold
        from starlette.concurrency import run_in_threadpool
        await run_in_threadpool(cell_hold.refuse_writes)

    q = conn.query_params
    header_account = conn.headers.get("x-account-id")
    body_account = await _body_account(conn)
    named = {v for v in (header_account, *q.getlist("account_id"), *q.getlist("account"),
                         conn.path_params.get("account_id"), body_account) if v}
    if len(named) > 1:
        raise refusal(400, "account_conflict", accounts=sorted(named))
    expect = conn.headers.get("x-cell-expect")
    cell_id = os.environ.get("OI_CELL_ID", "")
    if expect is not None and expect != f"{cell_id}.{os.environ.get('OI_EPOCH', '')}":
        raise refusal(409, "not_owner", expected=expect)
    target = row.get("target")
    if target == "creator" and not is_control() and not {"header": header_account, "body": body_account}.get(row["key"]):
        raise refusal(403, "cell_scope_creator_required", route=key)
    if target == "explicit" and not header_account and (expect is None or conn.headers.get("x-cell-id") != cell_id):
        raise refusal(403, "cell_scope_target_required")
    if scope == "fanin" and key in FANIN:
        conn.scope.setdefault("state", {})[_FANIN_KEY] = key
    for raw in q.getlist("accounts"):
        named.update(a.strip() for a in raw.split(",") if a.strip())
    if not named:
        return
    if (platform := PASTED_SESSION_PLATFORMS.get(key)) and body_account:
        _assert_paste_owner(platform, body_account)
        named.discard(body_account)
    if named and not (is_control() and (scope == "agency" or key in _CONTROL_ROWS_OF_ANY_CREATOR)):
        if stray := sorted(named - owned_ids()):
            raise refusal(409, "not_owner", accounts=stray)
    conn.scope.setdefault("state", {})[_STATE_KEY] = _data_gen
    gen = conn.headers.get("x-cell-gen")
    if gen is not None and getattr(conn, "method", "GET") not in _SAFE and (
            not gen.isdigit() or _data_gen is None or int(gen) < _data_gen):
        raise refusal(409, "stale_cell_gen", cell_gen=_data_gen)


NO_PROXY_MESSAGE = "This Creator needs a proxy before it can connect here. Ask the owner to assign one in Proxies."


async def no_proxy_refused(request, exc) -> JSONResponse:  # noqa: ANN001
    return JSONResponse({"detail": {"error": "no_proxy_refused", "account_id": exc.account_id,
                                    "message": NO_PROXY_MESSAGE}}, status_code=409)


class CellGenHeader:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope.setdefault("state", {})

        async def stamp(msg):
            if msg["type"] == "http.response.start" and state.get(_STATE_KEY) is not None:
                msg["headers"] = [*msg.get("headers", []), (b"x-cell-gen", str(state[_STATE_KEY]).encode())]
            await send(msg)
        if scope["method"] in _SAFE:
            return await self.app(scope, receive, stamp)
        from cell_hold import writing
        with writing():
            await self.app(scope, receive, stamp)


def _owned_platforms() -> dict[str, str]:
    out = {}
    for a in os.environ.get("OI_ACCOUNTS", "").split(","):
        platform, sep, aid = a.strip().partition(":")
        if sep:
            out[aid] = platform
    return {**_intake_extra(), **out}


class _Tagger:
    def __init__(self, query: dict[str, str]):
        self.plat = _owned_platforms()
        self.as_of = int(time.time() * 1000)
        self.bad: set[str] = set()
        named = query.get("accounts") or query.get("account_id") or ""
        self.asked = {a.strip() for a in named.split(",") if a.strip()} or set(self.plat)

    def rows(self, rows, aid_of, ok_of=lambda r: True) -> list:
        out = []
        for r in rows if isinstance(rows, list) else ():
            aid = aid_of(r) if isinstance(r, dict) else None
            platform = self.plat.get(str(aid)) if aid is not None else None
            if platform is None or r.get("platform", platform) != platform:
                continue
            ok = bool(ok_of(r))
            if not ok:
                self.bad.add(str(aid))
            out.append({**r, "platform": platform, "account_id": str(aid), "as_of": self.as_of, "ok": ok})
        return out

    def roster(self, body) -> None:
        if isinstance(body, dict) and "accounts" in body:
            body["accounts"] = self.rows(body["accounts"], lambda r: r.get("id"))

    def partial(self) -> list[str]:
        import accounts as account_registry
        from auth import require_actor_account_ids
        authorized = read_scope(require_actor_account_ids())
        here = {str(a.get("id")) for a in account_registry.list_accounts()}
        missing = ((self.asked - here) | self.bad) & self.plat.keys() & authorized
        return sorted(f"{self.plat[a]}:{a}" for a in missing)


def _tag_recent(t: _Tagger, body: dict) -> None:
    body["list"] = t.rows(body.get("list"), lambda r: r.get("__accountId"))


def _tag_inbox(t: _Tagger, body: dict) -> None:
    answers = body.get("answers")
    out = []
    for a in answers if isinstance(answers, list) else ():
        if isinstance(a, dict) and a.get("accountId") is None:
            if a.get("read") == "accounts":
                t.roster(a.get("body"))
            out.append(a)
        else:
            out += t.rows([a], lambda r: r.get("accountId"), lambda r: "status" not in r)
    body["answers"] = out


def _unstamped(v, stamp: int):
    if isinstance(v, dict):
        return {k: _unstamped(x, stamp) for k, x in v.items() if not (k == "as_of" and x == stamp)}
    if isinstance(v, list):
        return [_unstamped(x, stamp) for x in v]
    return v


FANIN = {
    "GET /admin/accounts": lambda t, body: t.roster(body),
    "GET /admin/chats/recent": _tag_recent,
    "GET /admin/screens/inbox": _tag_inbox,
}


class FaninTags:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        state = scope.setdefault("state", {})
        held: dict = {}

        async def tag(msg):
            key = state.get(_FANIN_KEY)
            if msg["type"] == "http.response.start" and key and msg.get("status") == 200:
                held["start"], held["body"] = msg, []
                return
            if "start" not in held or msg["type"] != "http.response.body":
                return await send(msg)
            held["body"].append(msg.get("body", b""))
            if msg.get("more_body"):
                return
            raw = b"".join(held["body"])
            try:
                body = json.loads(raw)
            except ValueError:
                body = None
            if isinstance(body, dict):
                t = _Tagger(dict(parse_qsl(scope.get("query_string", b"").decode("latin-1"))))
                FANIN[key](t, body)
                body["partial"] = t.partial()
                raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            start = held.pop("start")
            headers = [(k, v) for k, v in start.get("headers", []) if k.lower() != b"content-length"]
            if isinstance(body, dict) and any(k.lower() == b"etag" for k, _ in headers):
                basis = _unstamped({k: v for k, v in body.items() if k != "asOf"}, t.as_of)
                headers = [(k, v) for k, v in headers if k.lower() != b"etag"] + [
                    (b"etag", etag_wire.json_etag(basis).encode())]
            start["headers"] = headers + [(b"content-length", str(len(raw)).encode())]
            await send(start)
            await send({"type": "http.response.body", "body": raw})
        await self.app(scope, receive, tag)
