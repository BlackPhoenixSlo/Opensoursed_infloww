from __future__ import annotations

import logging
import threading

import platforms
import relay_coalesce
from of_client import OFClient

log = logging.getLogger("of-relay.client_pool")

_POOL: dict[str, OFClient] = {}
_LOCK = threading.Lock()
# Per-account build lock: from_account() does disk I/O and get() is reached via to_thread, so a cold-pool stampede would build N clients and orphan N-1 unclosed; other accounts build in parallel.
_ACCT_LOCKS: dict[str, threading.Lock] = {}
_GEN: dict[str, int] = {}
_ALL_GEN = 0


def _acct_lock(account_id: str) -> threading.Lock:
    with _LOCK:
        lock = _ACCT_LOCKS.get(account_id)
        if lock is None:
            lock = _ACCT_LOCKS[account_id] = threading.Lock()
        return lock


class NotOnlyFans(ValueError):
    pass


def _require_onlyfans(account_id: str) -> None:
    p = platforms.require_account(account_id)
    if p.backend is not None:
        raise NotOnlyFans(f"{p.label} account {account_id} has no OnlyFans client")


def get(account_id: str) -> OFClient:
    _require_onlyfans(account_id)
    c = _POOL.get(account_id)
    if c is not None:
        return c
    with _acct_lock(account_id):
        while True:
            with _LOCK:
                c = _POOL.get(account_id)
                if c is not None:
                    return c
                gen = (_ALL_GEN, _GEN.get(account_id, 0))
            _require_onlyfans(account_id)
            built = OFClient.from_account(account_id)
            # Built outside _LOCK: an evict() during the build bumps the generation, so a client that may hold the old proxy is closed, never published, and rebuilt.
            with _LOCK:
                if (_ALL_GEN, _GEN.get(account_id, 0)) == gen and account_id not in _POOL:
                    _POOL[account_id] = built
                    log.info("OFClient ready (account=%s user_id=%s rev=%s)",
                             account_id, built.user_id, built.x_of_rev)
                    return built
            built.close_signed_sessions()


def peek(account_id: str) -> OFClient | None:
    return _POOL.get(account_id)


_SESSION_CACHE_NAMESPACES = ("users_me", "health_probe")


def _invalidate_session_caches(account_id: str | None) -> None:
    import relay_cache
    if account_id is None:
        for ns in _SESSION_CACHE_NAMESPACES:
            aids = {
                k[1]
                for k in (
                    *list(relay_cache._cache),
                    *list(relay_cache._held),
                    *list(relay_cache._active_fetches.values()),
                )
                if k[0] == ns
            }
            for aid in aids:
                relay_cache.invalidate(ns, aid)
    else:
        sid = str(account_id)
        for ns in _SESSION_CACHE_NAMESPACES:
            relay_cache.invalidate(ns, sid)


# `only`: evict only while the pool still holds that exact client, so a failure on an already-replaced client can't retire the fresh one. `is None`, not truthiness: a falsy typo must not dump every account's client.
def evict(account_id: str | None = None, *, only: object | None = None) -> bool:
    owner = next((b for b in platforms.backends() if only is not None and isinstance(only, b.Shim)), None)
    if owner is not None:
        if not owner.drop(account_id, only=only):
            return False
        relay_coalesce.forget(account_id)
        if account_id is not None:
            _invalidate_session_caches(account_id)
        return True
    global _ALL_GEN
    with _LOCK:
        if account_id is None:
            _ALL_GEN += 1
            retired = list(_POOL.values())
            _POOL.clear()
        elif only is not None and _POOL.get(account_id) is not only:
            return _POOL.get(account_id) is None
        else:
            _GEN[account_id] = _GEN.get(account_id, 0) + 1
            old = _POOL.pop(account_id, None)
            retired = [old] if old is not None else []
        # Under _LOCK so no replacement is published while the old client can still lease or holds idle sockets on the old IP.
        for client in retired:
            client.close_signed_sessions()
    relay_coalesce.forget(account_id)
    _invalidate_session_caches(account_id)
    for backend in platforms.backends():
        backend.drop(account_id)
    return True
