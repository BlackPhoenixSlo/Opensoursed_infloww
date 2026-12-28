from __future__ import annotations

import contextlib
import contextvars
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from atomic_json import write_atomic
from platform_metadata import ONLYFANS

HERE = Path(__file__).resolve().parent
SESSIONS_DIR = HERE / "sessions"
ACCOUNTS_DIR = SESSIONS_DIR / "accounts"
ACTIVE_FILE = SESSIONS_DIR / "active.json"
MIGRATED_MARKER = SESSIONS_DIR / ".migrated"
_CELLS = bool(os.environ.get("OI_CELL_MAP"))

log = logging.getLogger("of-relay.accounts")
_lock = threading.RLock()

UUID_SHAPE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

_COLORS = ["#7C5CFF", "#22C55E", "#F59E0B", "#EF4444", "#06B6D4",
           "#EC4899", "#84CC16", "#A855F7", "#0EA5E9", "#F97316"]


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ensure_dirs() -> None:
    SESSIONS_DIR.mkdir(exist_ok=True)
    ACCOUNTS_DIR.mkdir(exist_ok=True)


class NotAnAccountId(ValueError):
    # Only this is "no such account": a ValueError from below the guard (JSONDecodeError, NUL, lone surrogate) must not be mistaken for it.
    pass


def _validate_account_id(account_id: str) -> str:
    # An id is one dir NAME: NAME_MAX counts bytes; NUL/lone surrogate are legal in str, illegal in a filename.
    aid = str(account_id)
    try:
        raw = aid.encode()
    except UnicodeEncodeError:
        raw = None
    if (raw is None or len(raw) > 255 or b"\x00" in raw
            or aid in ("", ".", "..") or "/" in aid or "\\" in aid):
        raise NotAnAccountId(f"not an account id: {aid[:40]!r}")
    if "-" in aid and _uuid_form(aid) not in (None, aid):
        raise NotAnAccountId(f"not a canonical uuid account id: {aid[:40]!r}")
    return aid


def account_dir(account_id: str) -> Path:
    return ACCOUNTS_DIR / _validate_account_id(account_id)


def _uuid_form(aid: str) -> str | None:
    try:
        return str(uuid.UUID(aid))
    except ValueError:
        return None


def _account_path(account_id: str, *parts: str) -> Path | None:
    try:
        return account_dir(account_id).joinpath(*parts)
    except NotAnAccountId:
        return None



def migrate_legacy() -> dict[str, Any]:
    _ensure_dirs()
    with _lock:
        if MIGRATED_MARKER.exists():
            return {"migrated": False, "reason": "already-migrated"}

        legacy_sessions = sorted(SESSIONS_DIR.glob("session_*.json"))
        if not legacy_sessions:
            MIGRATED_MARKER.write_text(_utc_now())
            return {"migrated": False, "reason": "no-legacy-sessions"}

        moved: list[dict[str, str]] = []
        for sp in legacy_sessions:
            try:
                s = json.loads(sp.read_text())
            except Exception:
                continue
            uid = (s.get("headers") or {}).get("user_id")
            if not uid:
                continue
            uid = str(uid)
            adir = account_dir(uid)
            adir.mkdir(parents=True, exist_ok=True)
            target = adir / sp.name
            if not target.exists():
                shutil.move(str(sp), str(target))
            else:
                sp.unlink(missing_ok=True)
            moved.append({"file": sp.name, "account": uid})

            chunk_name = (s.get("signing") or {}).get("chunk_2313_file")
            if chunk_name:
                ch = SESSIONS_DIR / chunk_name
                if ch.exists():
                    ct = adir / chunk_name
                    if not ct.exists():
                        shutil.move(str(ch), str(ct))

        seen_accounts: set[str] = set()
        for entry in moved:
            uid = entry["account"]
            if uid in seen_accounts:
                continue
            seen_accounts.add(uid)
            _initialise_account_from_sessions(uid)

        newest: tuple[Path, str] | None = None
        for adir in ACCOUNTS_DIR.iterdir():
            if not adir.is_dir():
                continue
            for sp in adir.glob("session_*.json"):
                if newest is None or sp.stat().st_mtime > newest[0].stat().st_mtime:
                    newest = (sp, adir.name)
        if newest:
            _write_active_unlocked(newest[1])

        MIGRATED_MARKER.write_text(_utc_now())
        return {"migrated": True, "moved": moved, "active": newest[1] if newest else None}


def _initialise_account_from_sessions(account_id: str) -> None:
    adir = account_dir(account_id)
    sessions = sorted(adir.glob("session_*.json"), key=lambda p: p.stat().st_mtime)
    if not sessions:
        return
    newest = sessions[-1]
    try:
        s = json.loads(newest.read_text())
    except Exception:
        return

    meta_path = adir / "meta.json"
    if not meta_path.exists():
        meta = {
            "id": account_id,
            "nickname": f"Account {account_id}",
            "color": _COLORS[abs(hash(account_id)) % len(_COLORS)],
            "created_at": _utc_now(),
            "last_used_at": s.get("captured_at"),
        }
        meta_path.write_text(json.dumps(meta, indent=2))

    latest_path = adir / ONLYFANS.session_file
    if not latest_path.exists():
        latest_path.write_text(json.dumps({
            "session": newest.name,
            "ts": newest.stem.removeprefix("session_"),
        }, indent=2))



_RACY_NS = 2_000_000_000
_meta_cache: dict[str, tuple[tuple[int, ...], dict[str, Any]]] = {}


def load_meta(account_id: str, *, strict: bool = False) -> dict[str, Any] | None:
    p = _account_path(account_id, "meta.json")
    if p is None:
        return None
    key = str(p)
    try:
        st = os.stat(key)
    except (FileNotFoundError, NotADirectoryError):
        _meta_cache.pop(key, None)
        return None
    now = time.time_ns()
    stamp = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    cached = _meta_cache.get(key)
    if cached is not None and cached[0] == stamp:
        return dict(cached[1])
    try:
        meta = json.loads(p.read_text())
    except Exception:
        if strict:
            raise
        return None
    if strict and not isinstance(meta, dict):
        raise ValueError(f"meta.json of {account_id} is not an object")
    if not isinstance(meta, dict):
        return None
    if now - st.st_mtime_ns >= _RACY_NS:
        _meta_cache[key] = (stamp, meta)
    return dict(meta)


def save_meta(account_id: str, meta: dict[str, Any]) -> None:
    with _lock:
        adir = account_dir(account_id)
        adir.mkdir(parents=True, exist_ok=True)
        (adir / "meta.json").write_text(json.dumps(meta, indent=2))


READ_BEFORE_FILE = "read_before.json"


def _read_before_ms(account_id: str) -> int | None:
    p = _account_path(account_id, READ_BEFORE_FILE)
    try:
        ms = json.loads(p.read_text()) if p is not None else None
    except (OSError, ValueError):
        return None
    return ms if isinstance(ms, int) else None


def keep_read_before(account_id: str, ms: int) -> None:
    with _lock:
        if load_meta(account_id) is not None and ms > (_read_before_ms(account_id) or 0):
            write_atomic(account_dir(account_id) / READ_BEFORE_FILE, ms)


def read_before(account_id: str) -> datetime | None:
    ms = _read_before_ms(account_id)
    return None if ms is None else datetime.fromtimestamp(ms / 1000, timezone.utc).replace(tzinfo=None)


# role "watcher" = fan account, no Creator: left out of every roster (no pump/scrape/ingest).
ROLE_WATCHER = "watcher"
ROLES = (ROLE_WATCHER,)


def get_role(account_id: str) -> str | None:
    meta = load_meta(account_id) or {}
    role = meta.get("role")
    return role if role in ROLES else None


def is_watcher(account_id: str) -> bool:
    return get_role(account_id) == ROLE_WATCHER


def set_role(account_id: str, role: str | None) -> dict[str, Any]:
    if role is not None and role not in ROLES:
        raise ValueError(f"unknown role {role!r}")
    return upsert_account(account_id, role=role or "")


def _has_session(adir: Path) -> bool:
    import platforms
    return any((adir / f).exists() for f in platforms.SESSION_FILES)


def list_accounts(include_watchers: bool = False) -> list[dict[str, Any]]:
    from auth import get_request_token, get_request_user

    tok = get_request_token()
    ro = tok is not None and tok[2] != "full"
    user = get_request_user()
    if not ro:
        _ensure_dirs()
    out: list[dict[str, Any]] = []
    if not ACCOUNTS_DIR.is_dir():
        return out
    for adir in ACCOUNTS_DIR.iterdir():
        if not adir.is_dir():
            continue
        meta = load_meta(adir.name)
        if not meta:
            if ro or (user is not None and adir.name not in user.account_ids):
                continue
            _initialise_account_from_sessions(adir.name)
            meta = load_meta(adir.name)
            if not meta:
                continue
        if not include_watchers and meta.get("role") == ROLE_WATCHER:
            continue
        meta["has_session"] = _has_session(adir)
        meta.setdefault("platform", "onlyfans")
        meta.setdefault("name", None)
        meta["translate"] = _translate_live(meta)
        out.append(meta)
    out.sort(key=lambda m: m.get("last_used_at") or "", reverse=True)
    return out


def is_account(account_id: str) -> bool:
    # OSError must propagate: a falsy answer on error is fail-open for the isolation gate.
    p = _account_path(account_id)
    return p is not None and p.is_dir()


_IDS_CACHE: tuple[tuple[int, int, int, int], frozenset[str]] | None = None


def account_ids() -> frozenset[str]:
    # Keyed on ACCOUNTS_DIR identity, never a TTL (a TTL keeps a DELETED account authorised); errors propagate, empty set would fail-open; a stamp younger than _RACY_NS is not cached (mkdir+rmdir in one coarse Linux timestamp tick leaves it unchanged).
    global _IDS_CACHE
    try:
        st = ACCOUNTS_DIR.stat()
    except FileNotFoundError:
        return frozenset()
    now = time.time_ns()
    stamp = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns)
    cached = _IDS_CACHE
    if cached is not None and cached[0] == stamp:
        return cached[1]
    ids = frozenset(d.name for d in ACCOUNTS_DIR.iterdir() if d.is_dir())
    _IDS_CACHE = (stamp, ids) if now - st.st_mtime_ns >= _RACY_NS else None
    return ids


def get_account(account_id: str) -> dict[str, Any] | None:
    return load_meta(account_id)


def upsert_account(account_id: str, *,
                   nickname: str | None = None,
                   color: str | None = None,
                   platform: str | None = None,
                   name: str | None = None,
                   role: str | None = None,
                   translate: bool | None = None,
                   translate_days: int | None = None) -> dict[str, Any]:
    import platforms
    with _lock:
        existing = load_meta(account_id) or {}
        meta = {
            "id": account_id,
            "nickname": nickname if nickname is not None else existing.get("nickname") or f"Account {account_id}",
            "color": color if color is not None else existing.get("color") or _COLORS[abs(hash(account_id)) % len(_COLORS)],
            "platform": (platform if platform is not None
                         else existing.get("platform") or "onlyfans"),
            "name": name if name is not None else existing.get("name"),
            "created_at": existing.get("created_at") or _utc_now(),
            "last_used_at": existing.get("last_used_at"),
        }
        kept_role = existing.get("role") if role is None else role
        if kept_role:
            meta["role"] = kept_role
        if translate is None:
            kept_translate, kept_until = existing.get("translate") is True, existing.get("translate_until")
        else:
            kept_translate = translate
            kept_until = (datetime.now(timezone.utc) + timedelta(days=translate_days)).strftime("%Y-%m-%dT%H:%M:%SZ") \
                if translate and translate_days else None
        if kept_translate:
            meta["translate"] = True
            if kept_until:
                meta["translate_until"] = kept_until
        meta["platform"] = platforms.require(meta["platform"]).key
        save_meta(account_id, meta)
    return meta


@contextlib.contextmanager
def session_metadata(account_id: str, *, platform: str, name: str | None, nickname: str):
    path = account_dir(account_id) / "meta.json"
    previous = path.read_bytes() if path.exists() else None
    try:
        upsert_account(account_id, platform=platform, name=name, nickname=nickname)
        yield
    except Exception:
        if previous is None:
            path.unlink(missing_ok=True)
        elif not path.exists() or path.read_bytes() != previous:
            path.write_bytes(previous)
        raise


def _translate_live(meta: dict[str, Any]) -> bool:
    until = meta.get("translate_until")
    return meta.get("translate") is True and (not until or until > _utc_now())


def translate_on(account_id: str) -> bool:
    return _translate_live(load_meta(account_id) or {})


def get_platform(account_id: str, *, strict: bool = False) -> str:
    meta = (load_meta(account_id, strict=True) if strict else load_meta(account_id)) or {}
    return meta.get("platform") or "onlyfans"


class AccountConflict(Exception):
    pass


class PlatformCollision(AccountConflict):
    pass


_admitted_platform: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "admitted_platform", default=None,
)


@contextlib.contextmanager
def platform_admission(account_id: str, key: str):
    ensure_platform(account_id, key)
    token = _admitted_platform.set((account_id, key))
    try:
        yield
    finally:
        _admitted_platform.reset(token)


def ensure_platform(account_id: str, key: str) -> None:
    import platforms
    from db import account_purge
    account_purge.check_write(account_id, require_registered=False)
    wanted = platforms.require(key)
    meta = load_meta(account_id)
    meta_platform = platforms.get(meta.get("platform")) if meta is not None else None
    if isinstance(meta_platform, platforms.UnknownPlatform):
        raise PlatformCollision(
            f"account {account_id} has the unknown Platform key {meta_platform.key!r}; "
            f"a {wanted.label} session can't be linked to it until the key is fixed")
    adir = _account_path(account_id)
    if adir is not None and adir.is_dir():
        for held in platforms.ALL:
            if held is wanted:
                continue
            if (held is meta_platform
                    or (adir / held.session_file).exists()
                    or (held is platforms.ONLYFANS and any(adir.glob("session_*.json")))):
                raise PlatformCollision(
                    f"account {account_id} is already a {held.label} Creator; "
                    f"a {wanted.label} session can't be linked to it")
    if _CELLS and _admitted_platform.get() != (account_id, wanted.key):
        import creator_reservations
        creator_reservations.admit(account_id, wanted.key)


def delete_account(account_id: str) -> bool:
    with _lock:
        adir = account_dir(account_id)
        if not adir.is_dir():
            return False
        shutil.rmtree(adir)
        if _read_active_unlocked() == account_id:
            _write_active_unlocked(None)
        return True



def session_live(meta: dict, off: set[str], dead: dict) -> bool:
    from db import account_purge

    aid = meta["id"]
    return (
        bool(meta.get("has_session"))
        and aid not in off and aid not in dead and not account_purge.pending(aid)
    )


def in_reports(meta: dict, off: set[str], dead: dict) -> bool:
    return meta.get("role") != ROLE_WATCHER and session_live(meta, off, dead)


def remove_pending_session(account_id: str) -> None:
    if not delete_account(account_id) and account_dir(account_id).exists():
        raise OSError(f"could not remove Creator {account_id}")


def _clear_creator_files(account_id: str) -> None:
    account_id = _validate_account_id(account_id)
    import proxies
    import vault_stills

    proxies.unbind_all_for_account(account_id)
    for root in (vault_stills.THUMB_DIR, vault_stills.POSTER_DIR, vault_stills.IMAGE_DIR):
        folder = root / account_id
        if folder.exists():
            shutil.rmtree(folder)


async def clear_creator_files(account_id: str) -> None:
    import asyncio

    from bio_pages import files

    await asyncio.to_thread(_clear_creator_files, account_id)
    await files.discard_for_account(account_id)


async def resume_removals(ids: list[str], *, wait: bool = False) -> None:
    import asyncio
    from db import account_purge
    from of_client import OFClient

    delay = 1
    attempt = 0
    max_wait_attempts = 3
    while ids:
        attempt += 1
        retry = []
        for aid in ids:
            try:
                async with account_purge.purge_lock(aid):
                    if not await account_purge.still_marked(aid):
                        log.info("account purge of %s skipped: no longer marked for removal", aid)
                        continue
                    import leak_tracker
                    await leak_tracker.drop_watches(account_id=aid)
                    remove_pending_session(aid)
                    await clear_creator_files(aid)
                    if await account_purge.purge_account(aid, final_sweep_delay=OFClient.SIGNED_WAIT_S + 1) is None:
                        raise RuntimeError(f"Creator {aid} cleanup is already running")
            except Exception:
                log.exception("account purge of %s failed", aid)
                if wait and attempt == max_wait_attempts:
                    raise
                retry.append(aid)
        if retry:
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)
        ids = [aid for aid in retry if account_purge.pending(aid)]


def spawn_removal(account_id: str) -> None:
    import relay_host
    relay_host.spawn_bg(resume_removals([account_id]), f"account-purge:{account_id}")


async def tear_down(account_id: str, *, wait: bool = False, tell_control: bool = True,
                    keep_mark: bool = False, drop_sales_left_at=None, spawn_purge: bool = True) -> bool:
    import leak_tracker
    import notifications_api
    import of_ws
    import relay_cache
    import relay_host
    import vault_cache
    from db import account_purge

    watches_ready = False
    try:
        async with leak_tracker.removing_watches(account_id, tell_control=tell_control):
            watches_ready = True
            relay_host.stop_account_pump(account_id)
            of_ws.forget_account(account_id)
            relay_host.invalidate_client(account_id)
            # Purge caches so a re-added account can't read the prior session's chats/vault; best-effort.
            try:
                relay_cache.invalidate_account(account_id)
            except Exception as e:  # noqa: BLE001
                log.warning("relay_cache: invalidate-on-delete failed for %s: %s", account_id, e)
            try:
                await vault_cache.invalidate(account_id)
            except Exception as e:  # noqa: BLE001
                log.warning("vault_cache: invalidate-on-delete failed for %s: %s", account_id, e)
            try:
                await notifications_api.drop_pinned(account_id)
            except Exception as e:  # noqa: BLE001
                log.warning("notifications: drop-pinned-on-delete failed for %s: %s", account_id, e)
            remove_pending_session(account_id)
    finally:
        if not watches_ready and not keep_mark:
            async with account_purge.purge_lock(account_id):
                if drop_sales_left_at is not None:
                    from sqlalchemy import text as sa_text
                    from db.engine import engine as db_engine
                    from db.models import CreatorSalesArchive

                    async with db_engine.begin() as conn:
                        await conn.execute(sa_text(f"DELETE FROM {account_purge.TOMBSTONE} WHERE account_id = :a"),
                                           {"a": account_id})
                        await conn.execute(CreatorSalesArchive.__table__.delete().where(
                            CreatorSalesArchive.account_id == account_id,
                            CreatorSalesArchive.left_at == drop_sales_left_at,
                        ))
                    account_purge._pending.discard(account_id)
                else:
                    await account_purge.clear_mark(account_id)
        elif wait:
            await resume_removals([account_id], wait=True)
        elif spawn_purge:
            spawn_removal(account_id)
    return watches_ready and not wait and not spawn_purge


def _read_active_unlocked() -> str | None:
    if not ACTIVE_FILE.exists():
        return None
    try:
        return json.loads(ACTIVE_FILE.read_text()).get("active_account_id")
    except Exception:
        return None


def _write_active_unlocked(account_id: str | None) -> None:
    ACTIVE_FILE.write_text(json.dumps({"active_account_id": account_id}, indent=2))


def get_stored_active_account_id() -> str | None:
    with _lock:
        return _read_active_unlocked()


def get_active_account_id() -> str | None:
    with _lock:
        active = _read_active_unlocked()
    if active and is_watcher(active):
        active = None
    if active and (d := _account_path(active)) is not None and _has_session(d):
        return active

    candidates = [a for a in list_accounts() if a.get("has_session")]
    if not candidates:
        return None
    fallback = candidates[0]["id"]
    set_active_account_id(fallback)
    return fallback


def set_active_account_id(account_id: str | None) -> bool:
    # A watcher is never the default: a route without X-Account-Id would act as it.
    if account_id is not None and is_watcher(account_id):
        return False
    _ensure_dirs()
    with _lock:
        _write_active_unlocked(account_id)
    return True



def latest_session_path(account_id: str) -> Path | None:
    latest = _account_path(account_id, ONLYFANS.session_file)
    if latest is None or not latest.exists():
        return None
    try:
        sp = latest.parent / json.loads(latest.read_text())["session"]
    # Not `except Exception`: OSError (fd exhaustion) must propagate, else a healthy account reads as having no session.
    except (json.JSONDecodeError, KeyError, TypeError):
        return None
    return sp if sp.exists() else None


def session_saved_at(account_id: str, platform: str) -> float | None:
    import platforms
    known = platforms.get(platform)
    if isinstance(known, platforms.UnknownPlatform):
        return None
    path = _account_path(account_id, known.session_file)
    if known is platforms.ONLYFANS and latest_session_path(account_id) is None:
        return None
    try:
        return path.stat().st_mtime if path is not None else None
    except FileNotFoundError:
        return None


def record_session(account_id: str, session_path: Path) -> None:
    with _lock:
        adir = account_dir(account_id)
        adir.mkdir(parents=True, exist_ok=True)
        ts = session_path.stem.removeprefix("session_")
        (adir / ONLYFANS.session_file).write_text(json.dumps({
            "session": session_path.name, "ts": ts,
        }, indent=2))
        meta = load_meta(account_id) or {
            "id": account_id,
            "nickname": f"Account {account_id}",
            "color": _COLORS[abs(hash(account_id)) % len(_COLORS)],
            "platform": "onlyfans",
            "name": None,
            "created_at": _utc_now(),
        }
        meta["last_used_at"] = _utc_now()
        (adir / "meta.json").write_text(json.dumps(meta, indent=2))
