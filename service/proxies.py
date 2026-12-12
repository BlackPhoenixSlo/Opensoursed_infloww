from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import statistics
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import AbstractSet, Any, Callable, Mapping

from brand import BRAND_NAME
from proxy_group import failover_group, is_pool
from speed_probe import QUALITY_KINDS

HERE = Path(__file__).resolve().parent
REGISTRY_PATH = HERE / "proxies.json"

_lock = threading.Lock()
log = logging.getLogger(__name__)


def _empty() -> dict[str, Any]:
    return {"proxies": []}


# Last good proxies.json text: a torn read (another process mid-write) falls back on it; `_gen` stops an older read overtaking a save.
_last_good_text: str | None = None
_gen = 0
_good_lock = threading.Lock()
_torn_logged = False


@dataclass(frozen=True)
class Ok:
    data: dict[str, Any]


@dataclass(frozen=True)
class Torn:
    last_good: dict[str, Any] | None


Registry = Ok | Torn


def registry() -> Registry:
    global _last_good_text, _torn_logged
    if not REGISTRY_PATH.exists():
        return Ok(_empty())
    gen = _gen
    try:
        text = REGISTRY_PATH.read_text()
        data = json.loads(text)
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("proxies"), list):
        if not _torn_logged:
            _torn_logged = True
            log.warning("proxies_registry_torn fallback=%s", "last_good" if _last_good_text else "none")
        return Torn(json.loads(_last_good_text) if _last_good_text else None)
    if _torn_logged:
        _torn_logged = False
        log.info("proxies_registry_recovered")
    with _good_lock:
        if _gen == gen:
            _last_good_text = text
    return Ok(data)


def load() -> dict[str, Any]:
    data = _known(registry())
    return data if data is not None else _empty()


def _known(reg: Registry) -> dict[str, Any] | None:
    return reg.data if isinstance(reg, Ok) else reg.last_good


class RegistryUnreadable(RuntimeError):
    pass


def _load_for_write() -> dict[str, Any]:
    # Writers read whole or not at all: saving the last good copy plus our edit would drop another process's mid-write.
    r = registry()
    if isinstance(r, Ok):
        return r.data
    raise RegistryUnreadable(f"{REGISTRY_PATH.name} does not parse; not written")


@dataclass(frozen=True)
class Proxy:
    entry: dict[str, Any]


@dataclass(frozen=True)
class Direct:
    pass


@dataclass(frozen=True)
class Refuse:
    reason: str


class EgressRefused(RegistryUnreadable):
    pass


def egress(reg: Registry, account_id: str, session_filename: str | None = None) -> Proxy | Direct | Refuse:
    # No good read and no way to tell if the account is proxied: Refuse, since going direct would show OF the host IP for a proxied Creator.
    data = _known(reg)
    if data is None:
        return Refuse("proxies.json is unreadable and was never read whole: egress unknown")
    p = _account_entry(data, account_id) or _session_entry(data, session_filename)
    if p is not None:
        return Proxy(p)
    return Direct()


CELLS = bool(os.environ.get("OI_CELL_MAP"))


class NoProxyRefused(Exception):
    def __init__(self, account_id: str, where: str):
        super().__init__(f"Creator {account_id} has no proxy: a Cell never reaches the platform direct ({where})")
        self.account_id = str(account_id)
        self.where = where


def no_proxy(account_id: str, where: str) -> NoProxyRefused:
    log.warning("no_proxy_refused account=%s at=%s", account_id, where)
    return NoProxyRefused(account_id, where)


def require_proxy(account_id: str, where: str, session_filename: str | None = None) -> None:
    if not isinstance(egress(registry(), str(account_id), session_filename), Proxy):
        raise no_proxy(account_id, where)


def save(data: dict[str, Any]) -> None:
    # Write in place (same inode): proxies.json is bind-mounted as a single file, where a temp-file rename fails (EXDEV/EBUSY).
    global _last_good_text, _gen, _last_egress
    if _last_egress is None:
        try:
            _last_egress = _egress_by_account(load())
        except Exception:
            pass
    text = json.dumps(data, indent=2, sort_keys=False)
    with open(REGISTRY_PATH, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    with _good_lock:
        _last_good_text = text
        _gen += 1
    _pool_tokens_cache.clear()
    if _last_egress is None:
        return
    try:
        _announce(_egress_by_account(data))
    except Exception:
        log.warning("proxy_switched_announce_failed", exc_info=True)


# What this process last announced; diffing against it (not the file before a save) keeps an un-polled external write from being swallowed.
_last_egress: dict[str, tuple] | None = None
_external_sig: tuple | None = None


def _announce(after: dict[str, tuple]) -> None:
    global _last_egress
    before = _last_egress or {}
    _last_egress = after
    switched = sorted(a for a in before.keys() | after.keys() if before.get(a) != after.get(a))
    if not switched:
        return
    import events
    for aid in switched:
        events.publish_state("proxy_switched", account_id=aid, proxied=aid in after)
    for fn in _switch_listeners:
        fn(switched)


def _registry_sig() -> tuple | None:
    try:
        st = REGISTRY_PATH.stat()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def seed_external() -> None:
    global _external_sig, _last_egress
    with _lock:
        _external_sig = _registry_sig()
        _last_egress = _egress_by_account(load())


def poll_external() -> None:
    global _external_sig, _last_egress
    sig = _registry_sig()
    if sig is None or sig == _external_sig:
        return
    with _lock:
        reg = registry()
        if not isinstance(reg, Ok):
            return
        _external_sig = sig
        _pool_tokens_cache.clear()
        after = _egress_by_account(reg.data)
        if _last_egress is None:
            _last_egress = after
            return
        _announce(after)


# Runs under `_lock`: a listener must not call back into this module's writers.
_switch_listeners: list[Callable[[list[str]], None]] = []


def on_switch(fn: Callable[[list[str]], None]) -> None:
    _switch_listeners.append(fn)


def _egress_by_account(data: dict[str, Any]) -> dict[str, tuple]:
    out: dict[str, tuple] = {}
    for p in data.get("proxies", []):
        endpoint = tuple(p.get(k) for k in ("label", "scheme", "host", "port", "username", "password"))
        for aid in ids_on(p):
            out[aid] = endpoint
    return out


def list_proxies() -> list[dict[str, Any]]:
    return load().get("proxies", [])


def by_label(data: dict[str, Any], label: str) -> dict[str, Any] | None:
    return next((p for p in data["proxies"] if p.get("label") == label), None)


def get_by_label(label: str) -> dict[str, Any] | None:
    return by_label(load(), label)


def _session_entry(data: dict[str, Any], session_filename: str | None) -> dict[str, Any] | None:
    if not session_filename:
        return None
    return next((p for p in data.get("proxies", []) if p.get("assigned_session") == session_filename), None)


def ids_on(p: dict[str, Any]) -> list[str]:
    ids = p.get("assigned_account_ids")
    if isinstance(ids, list) and ids:
        return [str(x) for x in ids]
    legacy = p.get("assigned_account_id")
    return [str(legacy)] if legacy else []



def get_for_account(account_id: str) -> dict[str, Any] | None:
    return _account_entry(load(), account_id)


def _account_entry(data: dict[str, Any], account_id: str | None) -> dict[str, Any] | None:
    if not account_id:
        return None
    aid = str(account_id)
    return next((p for p in data.get("proxies", []) if aid in ids_on(p)), None)


def proxy_url(p: dict[str, Any]) -> str:
    scheme = p.get("scheme", "http")
    host, port = p["host"], p["port"]
    user, pw = p.get("username"), p.get("password")
    if user and pw:
        return f"{scheme}://{user}:{pw}@{host}:{port}"
    return f"{scheme}://{host}:{port}"


def same_endpoint(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    return bool(a and b) and (proxy_url(a), a.get("user_id"), is_pool(a)) == (proxy_url(b), b.get("user_id"), is_pool(b))


def proxies_dict_for_requests(p: dict[str, Any]) -> dict[str, str]:
    u = proxy_url(p)
    return {"http": u, "https": u}


def upsert(entry: dict[str, Any]) -> dict[str, Any]:
    return _upsert(entry)[0]


def upsert_entry(entry: dict[str, Any], owner: str | None = None) -> tuple[dict[str, Any], bool, bool]:
    return _upsert(entry, check=lambda p: check_owned(p, owner))


def _upsert(entry: dict[str, Any], keep: tuple[str, ...] = (),
            check: Callable[[dict[str, Any] | None], None] = lambda _p: None) -> tuple[dict[str, Any], bool, bool]:
    label = entry.get("label")
    if not label:
        raise ValueError("proxy entry needs a 'label'")
    for required in ("host", "port"):
        if not entry.get(required):
            raise ValueError(f"proxy entry missing '{required}'")
    for k, v in {"scheme": "http", "notes": "", "assigned_session": None, "assigned_account_id": None,
                 "assigned_account_ids": [], "user_id": None, "verified_ip": None, "verified_at": None,
                 "verified_geo": None}.items():
        entry.setdefault(k, v)

    with _lock:
        data = _load_for_write()
        p = by_label(data, label)
        check(p)
        if p is None:
            if is_reserved_label(label):
                raise ValueError(f"label {label!r} is reserved for the {BRAND_NAME} proxy pool")
            data["proxies"].append(entry)
            save(data)
            return entry, True, False
        merged = {**p, **{k: v for k, v in entry.items() if v is not None or k in _EXPLICIT}}
        merged.update({k: p[k] for k in keep if k in p})
        moved = not same_endpoint(p, merged)
        if moved:
            merged = {k: v for k, v in merged.items() if k not in ("quality", "quality_since")}
            merged.update(verified_ip=None, verified_geo=None, verified_at=None)
        data["proxies"][data["proxies"].index(p)] = merged
        save(data)
    return merged, False, moved


SCHEMES = ("http", "https", "socks5")
_EXPLICIT = ("assigned_session", "username", "password")


def parse_proxy_line(line: str, default_scheme: str = "http") -> dict[str, Any]:
    parts = (line or "").strip().split(None, 1)
    if not parts:
        raise ValueError("empty line")
    spec = parts[0]
    label = parts[1].strip() if len(parts) > 1 else ""
    scheme = default_scheme
    if "://" in spec:
        scheme, spec = spec.split("://", 1)
    scheme = scheme.lower()
    if scheme not in SCHEMES:
        raise ValueError(f"unsupported scheme {scheme!r} (use http, https or socks5)")
    auth = None
    if "@" in spec:
        left, right = spec.rsplit("@", 1)
        lh, _, lp = left.rpartition(":")
        rh, _, rp = right.rpartition(":")
        if rp.isdigit() and not (lp.isdigit() and "." in lh and "." not in rh):
            auth, hostport = left, right
        else:
            hostport, auth = spec.split("@", 1)
        host, _, port_s = hostport.rpartition(":")
    else:
        bits = spec.split(":")
        if len(bits) == 2:
            host, port_s = bits
        elif len(bits) >= 4:
            host, port_s = bits[0], bits[1]
            auth = ":".join(bits[2:])
        else:
            raise ValueError("unrecognised format (expected host:port, host:port:user:pass, user:pass@host:port or host:port@user:pass)")
    if not host:
        raise ValueError("no host")
    if not port_s.isdigit():
        raise ValueError("port must be a number")
    port = int(port_s)
    if not 1 <= port <= 65535:
        raise ValueError("port out of range (1-65535)")
    out: dict[str, Any] = {"label": label or f"{host}:{port}", "host": host,
                           "port": port, "scheme": scheme, "username": None, "password": None}
    if auth is not None:
        user, _, pw = auth.partition(":")
        if not user or not pw:
            raise ValueError("auth must be user:pass")
        out["username"], out["password"] = user, pw
    return out


def redact_line(line: str) -> str:
    parts = (line or "").strip().split(None, 1)
    if not parts:
        return ""
    spec = parts[0]
    prefix = ""
    if "://" in spec:
        scheme, spec = spec.split("://", 1)
        prefix = scheme + "://"
    if "@" in spec:
        spec = re.sub(r":[^@:]+", ":***", spec)
    else:
        bits = spec.split(":")
        if len(bits) >= 3:
            keep = 3 if len(bits) >= 4 else 2
            spec = ":".join(bits[:keep] + ["***"])
    return prefix + spec + (" " + parts[1].strip() if len(parts) > 1 else "")


def upsert_from_line(line: str, default_scheme: str = "http",
                     owner: str | None = None) -> dict[str, Any]:
    return upsert_line(line, default_scheme, owner)[0]


_BINDING_KEYS = ("notes", "assigned_session", "assigned_account_id", "assigned_account_ids")


def upsert_line(line: str, default_scheme: str = "http",
                owner: str | None = None) -> tuple[dict[str, Any], bool, bool]:
    return upsert_owned(parse_proxy_line(line, default_scheme), owner)


def upsert_owned(entry: dict[str, Any], owner: str | None = None, new: bool = False) -> tuple[dict, bool, bool]:
    return _upsert({**entry, **({"user_id": owner} if owner is not None else {})}, keep=_BINDING_KEYS,
                   check=lambda p: check_owned(p, owner, new))


def check_owned(existing: dict[str, Any] | None, owner: str | None, new: bool = False) -> None:
    if new and existing is not None:
        raise PermissionError("a proxy with this label was added meanwhile; not saved")
    if existing is not None and is_pool(existing):
        raise PermissionError(f"{BRAND_NAME} proxy is read-only")
    if owner is not None and existing is not None and existing.get("user_id") is None:
        raise PermissionError("shared default proxy is read-only")
    if owner is not None and existing is not None and existing.get("user_id") != owner:
        raise PermissionError("not your proxy")


def parse_owned_line(line: str, default_scheme: str = "http", owner: str | None = None) -> dict[str, Any]:
    entry = parse_proxy_line(line, default_scheme)
    check_owned(get_by_label(entry["label"]), owner)
    return entry


def remove(label: str, seen: list[str] | None = None, check: Callable[[dict], None] = lambda _p: None) -> bool:
    with _lock:
        data = _load_for_write()
        p = by_label(data, label)
        if p is None:
            return False
        check(p)
        if seen is not None and set(ids_on(p)) - set(seen):
            raise ValueError("a Creator was bound to this proxy meanwhile")
        data["proxies"] = [x for x in data["proxies"] if x.get("label") != label]
        save(data)
        return True


def assign(label: str, session_filename: str | None) -> dict[str, Any]:
    with _lock:
        data = _load_for_write()
        target = None
        for p in data["proxies"]:
            if p.get("label") == label:
                target = p
            elif session_filename and p.get("assigned_session") == session_filename:
                p["assigned_session"] = None
        if target is None:
            raise KeyError(f"no proxy with label {label!r}")
        target["assigned_session"] = session_filename
        save(data)
        return target


def _sync_legacy_singular(p: dict[str, Any]) -> None:
    ids = p.get("assigned_account_ids") or []
    p["assigned_account_id"] = str(ids[0]) if ids else None


def assign_account(label: str, account_id: str | None) -> dict[str, Any]:
    # Each account belongs to at most one proxy (OF can correlate same-IP accounts); binding moves it.
    if account_id is None:
        p = get_by_label(label)
        if p is not None:
            return p
        raise KeyError(f"no proxy with label {label!r}")

    with _lock:
        data = _load_for_write()
        target = _bind(data, label, str(account_id))
        save(data)
        return target


def _bind(data: dict[str, Any], label: str, aid: str) -> dict[str, Any]:
    target = None
    for p in data["proxies"]:
        # Lift the legacy singular binding into the list first so a second account does not drop it.
        ids = ids_on(p)
        if p.get("label") == label:
            target = p
            if aid not in ids:
                ids.append(aid)
        else:
            # Account moves: drop it from every other proxy (one proxy per account).
            ids = [x for x in ids if x != aid]
        p["assigned_account_ids"] = ids
        _sync_legacy_singular(p)
    if target is None:
        raise KeyError(f"no proxy with label {label!r}")
    target["assigned_session"] = None
    return target


def unbind_account(label: str, account_id: str) -> dict[str, Any]:
    aid = str(account_id)
    with _lock:
        data = _load_for_write()
        target = by_label(data, label)
        if target is None:
            raise KeyError(f"no proxy with label {label!r}")
        ids = ids_on(target)
        target["assigned_account_ids"] = [x for x in ids if x != aid]
        _sync_legacy_singular(target)
        save(data)
        return target


def unbind_all_for_account(account_id: str) -> None:
    with _lock:
        data = _load_for_write()
        changed = False
        for proxy in data["proxies"]:
            ids = ids_on(proxy)
            if account_id in ids:
                proxy["assigned_account_ids"] = [aid for aid in ids if aid != account_id]
                _sync_legacy_singular(proxy)
                changed = True
        if changed:
            save(data)


def migrate_legacy_assignments(filename_to_account: dict[str, str]) -> int:
    rebound = 0
    with _lock:
        data = _load_for_write()
        for p in data["proxies"]:
            ids = list(p.get("assigned_account_ids") or [])
            legacy = p.get("assigned_account_id")
            if legacy and str(legacy) not in [str(x) for x in ids]:
                ids.append(str(legacy))
                p["assigned_account_ids"] = ids
            if ids:
                _sync_legacy_singular(p)
                continue
            sf = p.get("assigned_session")
            if sf and sf in filename_to_account and _account_entry(data, filename_to_account[sf]) is None:
                aid = str(filename_to_account[sf])
                p["assigned_account_ids"] = [aid]
                _sync_legacy_singular(p)
                rebound += 1
        if rebound:
            save(data)
    return rebound


def record_verification(label: str, *, ip: str | None, geo: str | None, ok: bool, expected: dict | None = None) -> None:
    with _lock:
        data = _load_for_write()
        p = by_label(data, label)
        if p is None or (expected is not None and not same_endpoint(p, expected)):
            return
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if ok and ip:
            p.update(verified_ip=ip, verified_geo=geo, verified_at=stamp)
        elif ok:
            p.update(verified_at=stamp)
        else:
            p.update(verified_at=stamp, verified_ip=None)
        save(data)


def quality_marks(data: dict[str, Any] | None = None) -> dict[str, str]:
    data = load() if data is None else data
    return {p["label"]: p["quality"] for p in data.get("proxies", [])
            if p.get("label") and p.get("quality") in QUALITY_KINDS}


def set_quality_marks(changes: Mapping[str, str | None],
                      probed: Mapping[str, dict[str, Any]] | None = None) -> dict[str, str | None]:
    with _lock:
        data = _load_for_write()
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        applied: dict[str, str | None] = {}
        for p in data["proxies"]:
            label = p.get("label")
            if label not in changes:
                continue
            was = (probed or {}).get(label)
            if was is not None and not same_endpoint(p, was):
                continue
            kind = changes[label]
            if kind in QUALITY_KINDS:
                if p.get("quality") != kind:
                    p.update(quality=kind, quality_since=stamp)
                    applied[label] = kind
            elif "quality" in p or "quality_since" in p:
                p.pop("quality", None)
                p.pop("quality_since", None)
                applied[label] = None
        if applied:
            save(data)
        return applied



POOL_ENV = "INFLOWW_PROXIES"
POOL_CLEAR = "none"
POOL_LABEL_PREFIX = "infloww-"
POOL_TIER_BREAK = "|"


_POOL_LABEL_RE = re.compile(r"^infloww-[0-9a-f]{8}$")


def is_reserved_label(label: str) -> bool:
    return bool(_POOL_LABEL_RE.match(label or ""))


def pool_entries(reg: Registry | None = None) -> list[dict[str, Any]]:
    data = load() if reg is None else _known(reg)
    return [p for p in (data or {}).get("proxies", []) if is_pool(p)]


def label_identity(p: dict[str, Any]) -> str | None:
    if not p.get("host"):
        return None
    return f"{p.get('scheme') or 'http'}://{p.get('username') or ''}@{p['host']}:{p.get('port')}"


def parse_pool(text: str | None) -> tuple[list[dict[str, Any]], list[str]]:
    entries: list[dict[str, Any]] = []
    errors: list[str] = []
    tier = 0
    for raw in re.split(r"[\n,]", text or ""):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == POOL_TIER_BREAK:
            tier += 1
            continue
        if POOL_TIER_BREAK in line:
            errors.append(f"{redact_line(line)}: a tier break `{POOL_TIER_BREAK}` must be an item of its own")
            continue
        try:
            e = parse_proxy_line(line)
        except ValueError as exc:
            errors.append(f"{redact_line(line)}: {exc}")
            continue
        e["label"] = POOL_LABEL_PREFIX + hashlib.sha256(label_identity(e).encode()).hexdigest()[:8]
        e["tier"] = tier
        if any(x["label"] == e["label"] for x in entries):
            continue
        entries.append(e)
    return entries, errors


def sync_pool(text: str | None, rng: random.Random | None = None) -> dict[str, Any]:
    rng = rng or random
    clear = (text or "").strip().lower() == POOL_CLEAR
    wanted, errors = ([], []) if clear else parse_pool(text)
    result: dict[str, Any] = {"size": 0, "errors": errors, "rebound": 0,
                              "dropped": 0, "changed": False, "skipped": None}
    with _lock:
        try:
            data = _load_for_write()
        except RegistryUnreadable:
            log.error("%s: %s exists but does not parse; pool sync skipped", POOL_ENV, REGISTRY_PATH)
            result["skipped"] = "registry unreadable"
            return result
        current = [p for p in data["proxies"] if is_pool(p)]
        if current and not clear and (errors or not wanted):
            why = "has a bad line" if errors else "is unset or empty"
            log.warning("%s %s; keeping the %d existing Inflowwww proxies and their bindings "
                        "(set it to 'none' to clear the pool)", POOL_ENV, why, len(current))
            result.update(size=len(current), skipped=why)
            return result
        want = {e["label"]: e for e in wanted}
        before = json.dumps(data, sort_keys=True)
        orphans: list[tuple[str, dict[str, Any]]] = []
        kept: list[dict[str, Any]] = []
        seen: set[str] = set()
        for p in data["proxies"]:
            label = p.get("label")
            if not is_pool(p):
                if label in want:
                    log.warning("%s: label %s is held by a custom proxy; that pool proxy is skipped",
                                POOL_ENV, label)
                    seen.add(label)
                kept.append(p)
            elif label in want and label not in seen:
                e = want[label]
                p.update({k: e.get(k) for k in ("host", "port", "scheme", "username", "password", "tier")})
                p.update({"pool": True, "user_id": None})
                seen.add(label)
                kept.append(p)
            else:
                orphans.extend((aid, p) for aid in ids_on(p))
        for label, e in want.items():
            if label not in seen:
                kept.append({**e, "pool": True, "user_id": None, "notes": "", "assigned_session": None,
                             "assigned_account_id": None, "assigned_account_ids": [],
                             "verified_ip": None, "verified_at": None, "verified_geo": None})
        pool = [p for p in kept if is_pool(p)]
        rebound = 0
        if pool and orphans:
            for aid, gone in orphans:
                if any(aid in ids_on(p) for p in kept):
                    continue
                data_for_pick = {"proxies": kept}
                key, used = _loads(data_for_pick, frozenset(), skip=aid)
                tiers = _tiers(pool, tier(gone))
                idle = next((free for rank in tiers if (free := [p for p in rank if not used.get(key(p))])), None)
                target = _pick_pool(idle or tiers[0], data_for_pick, aid, rng,
                                    like=gone, geo=lambda _: None, deactivated=frozenset())
                target["assigned_account_ids"] = ids_on(target) + [aid]
                _sync_legacy_singular(target)
                rebound += 1
        data["proxies"] = kept
        changed = json.dumps(data, sort_keys=True) != before
        if changed:
            save(data)
    result.update(size=len(pool), rebound=rebound, dropped=len(orphans) - rebound, changed=changed)
    return result


def _endpoint(p: dict[str, Any]) -> str:
    return f"{p.get('host') or ''}:{p.get('port') or ''}"


def _egress_key(entries: list[dict[str, Any]]) -> Callable[[dict[str, Any]], str]:
    ip_of: dict[str, str] = {}
    for p in entries:
        if p.get("verified_ip"):
            ip_of.setdefault(_endpoint(p), str(p["verified_ip"]))
    return lambda p: str(p.get("verified_ip") or ip_of.get(_endpoint(p)) or _endpoint(p))


def egress_identity(proxy_url: str | None, reg: Registry) -> str:
    if not proxy_url:
        return "direct"
    host, _, port = proxy_url.rsplit("@", 1)[-1].split("://", 1)[-1].rpartition(":")
    return _egress_key((_known(reg) or {}).get("proxies") or [])({"host": host, "port": port})


Geo = Callable[[dict[str, Any]], str | None]
Verify = Callable[[dict[str, Any]], bool]
Speed = Callable[[dict[str, Any]], float | None]


def _country(p: dict[str, Any] | None, geo: Geo) -> str | None:
    return (geo(p) or p.get("verified_geo") or None) if p else None


def _near(p: dict[str, Any], want_geo: str | None, geo: Geo) -> bool:
    return not want_geo or _country(p, geo) in (want_geo, None)


def _loads(data: dict[str, Any], deactivated: frozenset[str],
           skip: str | None = None) -> tuple[Callable[[dict[str, Any]], str], dict[str, int]]:
    entries = data.get("proxies", [])
    key = _egress_key(entries)
    used: dict[str, int] = {}
    for p in entries:
        used[key(p)] = used.get(key(p), 0) + sum(1 for x in ids_on(p) if x != skip and x not in deactivated)
    return key, used


SPEED_BAND = 1.5
FAST_ENOUGH_MS = 400
SLOW_MS = 600


def _pick_pool(candidates: list[dict[str, Any]], data: dict[str, Any], aid: str,
               rng: random.Random, *, like: dict[str, Any] | None, geo: Geo,
               deactivated: frozenset[str], speed: Speed = lambda _p: None) -> dict[str, Any]:
    key, used = _loads(data, deactivated, skip=aid)
    _, held = _loads(data, frozenset(), skip=aid)
    want_geo = _country(like, geo)
    same = [p for p in candidates if _near(p, want_geo, geo)]
    candidates = same or candidates

    def rank(p: dict[str, Any]) -> tuple[int, int]:
        return used.get(key(p), 0), held.get(key(p), 0)
    least = min(map(rank, candidates))
    ms = [speed(p) for p in candidates]
    known = [m for m in ms if m is not None]
    mid = statistics.median(known) if known else None
    tied = [(p, m, mid if m is None else m) for p, m in zip(candidates, ms) if rank(p) == least]
    if not known:
        return rng.choice([p for p, _, _ in tied])
    # A band, not the exact fastest: concurrent failovers/logins would otherwise all herd onto one IP.
    cut = max(min(m for _, _, m in tied) * SPEED_BAND, FAST_ENOUGH_MS)
    fast = [p for p, raw, _ in tied if raw is not None and raw <= min(cut, SLOW_MS)]
    if len(fast) >= 2:
        return rng.choice(fast)
    return rng.choice([p for p, raw, _ in tied if raw is None or raw <= min(cut, SLOW_MS)] or [p for p, _, m in tied if m <= cut])


def pick_answering(candidates: list[dict[str, Any]], data: dict[str, Any], aid: str,
                    rng: random.Random, *, like: dict[str, Any] | None, geo: Geo,
                    verify: Verify, checked: dict[str, bool], deactivated: frozenset[str],
                    probes: int | None = None, first_tier: int | None = None,
                    avoid: AbstractSet[str] = frozenset(), speed: Speed = lambda _p: None) -> dict[str, Any] | None:
    want_geo = _country(like, geo)

    for rank in _tiers(candidates, first_tier):
        fresh = [p for p in rank if (p.get("label") or "") not in avoid]
        avoided = [p for p in rank if (p.get("label") or "") in avoid]
        reserve = int(any((p.get("label") or "") not in checked for p in avoided))
        for left, reserved in ((fresh, reserve), (avoided, 0)):
            spare = None
            while left:
                if probes is not None and probes <= reserved:
                    left = [p for p in left if checked.get(p.get("label") or "")]
                if not left or (spare and not any(_near(p, want_geo, geo) for p in left)):
                    break
                pick = _pick_pool(left, data, aid, rng, like=like, geo=geo, deactivated=deactivated, speed=speed)
                label = pick.get("label") or ""
                if label not in checked:
                    checked[label] = bool(verify(pick))
                    if probes is not None:
                        probes -= 1
                if checked[label]:
                    if _near(pick, want_geo, geo):
                        return pick
                    spare = spare or pick
                left = [p for p in left if (p.get("label") or "") != label]
            if spare:
                return spare
    return None


ATTACH_PROBES = 2


def tier(p: dict[str, Any]) -> int:
    return int(p.get("tier") or 0)


def _tiers(entries: list[dict[str, Any]], first: int | None = None) -> list[list[dict[str, Any]]]:
    return [[p for p in entries if tier(p) == t]
            for t in sorted({tier(p) for p in entries}, key=lambda t: (t != first, t))]


def _pool_entry_of(data: dict[str, Any], aid: str) -> dict[str, Any] | None:
    return next((p for p in data["proxies"] if is_pool(p) and aid in ids_on(p)), None)


def assign_pool(account_id: str, *, bad: set[str], dead: set[str], due: set[str], geo: Geo, verify: Verify,
                deactivated: frozenset[str], held: AbstractSet[str] = frozenset(),
                hold: Callable[[str], bool] = lambda _label: False, braked: frozenset[str] = frozenset(),
                avoid: AbstractSet[str] = frozenset(), speed: Speed = lambda _p: None,
                rng: random.Random | None = None) -> tuple[dict[str, Any], bool]:
    aid = str(account_id)
    rng = rng or random
    data = load()
    current = _pool_entry_of(data, aid)
    cur = current.get("label") if current else None
    if current and (cur not in due or (cur not in dead and aid in braked)):
        return current, True
    pool = [p for p in data["proxies"] if is_pool(p)]
    if not pool:
        raise LookupError(f"no {BRAND_NAME} proxies are set up on this relay")
    candidates = [p for p in pool if p.get("label") not in bad and p.get("label") != cur]
    checked: dict[str, bool] = {}
    pick = pick_answering(candidates, data, aid, rng, avoid=avoid, like=current, geo=geo, verify=verify, checked=checked,
                          deactivated=deactivated, speed=speed,
                          probes=ATTACH_PROBES, first_tier=tier(current) if current else None)
    if pick is None:
        if current:
            return current, True
        untried = [p for p in candidates if (p.get("label") or "") not in checked]
        alive = [p for p in pool if p.get("label") not in dead]
        usable = [p for p in alive if p.get("label") not in held]
        pick = _pick_pool(_tiers(untried or candidates or usable or alive or pool)[0], data, aid, rng,
                          like=None, geo=geo, deactivated=deactivated, speed=speed)
    with _lock:
        data = _load_for_write()
        now = _pool_entry_of(data, aid)
        if now is not None and (now.get("label") != cur or hold(cur)):
            return now, True
        target = _bind(data, pick["label"], aid)
        save(data)
    return target, False


def park_pool(account_id: str, *, slow: AbstractSet[str], bad: AbstractSet[str],
              foreign: AbstractSet[str] = frozenset(), keep_custom: bool = True,
              rng: random.Random | None = None) -> tuple[dict[str, Any] | None, bool]:
    aid = str(account_id)
    rng = rng or random
    with _lock:
        data = _load_for_write()
        if keep_custom and any(aid in ids_on(p) and not is_pool(p) for p in data["proxies"]):
            return None, True
        current = _pool_entry_of(data, aid)
        if current is not None and current.get("label") in slow and current.get("label") not in bad:
            return current, True
        spots = [p for p in data["proxies"]
                 if is_pool(p) and p.get("label") in slow and p.get("label") not in bad]
        if not spots:
            if current is None:
                return None, True
            current["assigned_account_ids"] = [x for x in ids_on(current) if x != aid]
            _sync_legacy_singular(current)
            save(data)
            return None, False
        key, used = _loads(data, frozenset(), skip=aid)

        def rank(p: dict[str, Any]) -> tuple[bool, int]:
            return p.get("label") in foreign, used.get(key(p), 0)
        least = min(map(rank, spots))
        target = _bind(data, rng.choice([p for p in spots if rank(p) == least])["label"], aid)
        save(data)
        return target, False


REBALANCE_PROBES = 2


def rebalance_step(*, bad: set[str], due: set[str], geo: Geo, verify: Verify, deactivated: frozenset[str],
                   tiers: tuple[int, ...] = (0,), braked: frozenset[str] = frozenset(),
                   avoid: AbstractSet[str] = frozenset(), speed: Speed = lambda _p: None,
                   rng: random.Random | None = None) -> tuple[str, str, str] | None:
    rng = rng or random
    data = load()
    pool = [p for p in data["proxies"] if is_pool(p)]
    if any(p.get("label") in bad or p.get("label") in due for p in pool):
        return None
    key, used = _loads(data, deactivated)
    for t in tiers:
        same = [p for p in pool if tier(p) == t]
        idle_peers = [p for p in same if not used.get(key(p), 0) and p.get("label") not in avoid]
        stacked = [p for p in same if used.get(key(p), 0) >= 2]
        for source in sorted(stacked, key=lambda p: -used.get(key(p), 0)):
            want_geo = _country(source, geo)
            idle = [p for p in idle_peers if _near(p, want_geo, geo)]
            mover = next((a for a in reversed(ids_on(source)) if a not in deactivated and a not in braked), None)
            if idle and mover is not None:
                break
        else:
            continue
        target = pick_answering(idle, data, mover, rng, like=source, geo=geo, verify=verify, checked={},
                                 deactivated=deactivated, probes=REBALANCE_PROBES, speed=speed)
        if target is None or not _near(target, want_geo, geo):
            continue
        src, dst = source["label"], target["label"]
        with _lock:
            data = _load_for_write()
            key, used = _loads(data, deactivated)
            now_src, now_dst = by_label(data, src), by_label(data, dst)
            if not (is_pool(now_src) and mover in ids_on(now_src) and used.get(key(now_src), 0) >= 2
                    and is_pool(now_dst)
                    and not used.get(key(now_dst), 0)):
                return None
            _bind(data, dst, mover)
            save(data)
        return mover, src, dst
    return None


def commit_failover(source: dict[str, Any], plan: Mapping[str, str], probed: Mapping[str, dict[str, Any]], *,
                    hold: Callable[[], bool], keep: Callable[[str, str], bool]) -> dict[str, str] | None:
    with _lock:
        data = _load_for_write()
        now = by_label(data, source["label"])
        if not same_endpoint(now, source) or hold():
            return None
        group = {p.get("label") for p in failover_group(data, now) if same_endpoint(p, probed.get(p.get("label")))}
        moved = {aid: plan[aid] for aid in ids_on(now) if aid in plan and plan[aid] in group and keep(aid, plan[aid])}
        if not moved:
            return {}
        for aid, to in moved.items():
            _bind(data, to, aid)
        save(data)
    return moved


POOL_PLACEHOLDER = "[inflowwww-proxy]"
_SCRUB_MIN_LEN = 4
_pool_tokens_cache: dict[tuple, tuple[str, ...]] = {}


def _pool_tokens() -> tuple[str, ...]:
    try:
        st = REGISTRY_PATH.stat()
    except OSError:
        return ()
    key = (str(REGISTRY_PATH), st.st_mtime_ns, st.st_size)
    hit = _pool_tokens_cache.get(key)
    if hit is not None:
        return hit
    toks: set[str] = set()
    for p in pool_entries():
        host = str(p.get("host") or "")
        for t in (f"{host}:{p.get('port')}", host, p.get("username"), p.get("password")):
            if t and len(str(t)) >= _SCRUB_MIN_LEN:
                toks.add(str(t))
    out = tuple(sorted(toks, key=len, reverse=True))
    _pool_tokens_cache.clear()
    _pool_tokens_cache[key] = out
    return out


def scrub_pool_secrets(text: str | None) -> str | None:
    if not text:
        return text
    toks = _pool_tokens()
    for t in toks:
        if t in text:
            text = text.replace(t, POOL_PLACEHOLDER)
    return text


def unbind_pool(account_id: str) -> bool:
    current = get_for_account(account_id)
    if not is_pool(current):
        return False
    unbind_account(current["label"], account_id)
    return True
