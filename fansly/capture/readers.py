from __future__ import annotations

import json
import re
import time
import urllib.parse

from store import write_json


def unread_from_groups(body: dict):
    if not isinstance(body, dict) or not body.get("success"):
        return None
    resp = body.get("response") or {}
    data = resp.get("data") if isinstance(resp, dict) else None
    if not isinstance(data, list):
        return None
    counts = {}
    for group in data:
        if not isinstance(group, dict) or not group.get("groupId"):
            continue
        count = group.get("unreadCount")
        if type(count) is int and count >= 0 or isinstance(count, str) and re.fullmatch(r"[0-9]{1,15}", count):
            counts[str(group["groupId"])] = int(count)
    return {"groups": counts, "dropped": len(data) - len(counts)}


def _identity(role: str, acct: dict) -> dict:
    return {"role": role, "username": str(acct.get("username") or ""),
            "displayName": str(acct.get("displayName") or ""), "accountId": str(acct.get("id") or "")}


def identity_from_me(body: dict):
    acct = ((body or {}).get("response") or {}).get("account") if isinstance(body, dict) else None
    return _identity("creator", acct) if isinstance(acct, dict) and acct.get("id") else None


def identity_from_accounts(body: dict, fan_id):
    if not fan_id or not isinstance(body, dict):
        return None
    for acct in body.get("response") or []:
        if isinstance(acct, dict) and str(acct.get("id")) == str(fan_id):
            return _identity("fan", acct)
    return None


def privacy_creator(body):
    name = body.get("profileName") if isinstance(body, dict) else None
    if not isinstance(name, str) or not name:
        return None
    return {"role": "creator", "username": name, "displayName": str(body.get("nickname") or ""), "accountId": ""}


def privacy_wallet_id(body):
    uid = body.get("userId") if isinstance(body, dict) else None
    return str(uid) if type(uid) is int and uid > 0 else None


def privacy_fan(body, fan_id):
    rooms = body.get("rooms") if isinstance(body, dict) else None
    if not fan_id or not isinstance(rooms, list):
        return None
    for room in rooms:
        r = room.get("recipient") if isinstance(room, dict) else None
        if isinstance(r, dict) and type(r.get("id")) is int and str(r["id"]) == str(fan_id) \
                and isinstance(r.get("profileName"), str) and r["profileName"]:
            return {"role": "fan", "username": r["profileName"], "displayName": str(r.get("name") or ""),
                    "accountId": str(r["id"])}
    return None


def rooms_rows(body):
    rooms = body.get("rooms") if isinstance(body, dict) else None
    if not isinstance(rooms, list):
        return None
    counts, dropped = {}, 0
    for room in rooms:
        rid = room.get("roomId") if isinstance(room, dict) else None
        count = room.get("unreadCount") if isinstance(room, dict) else None
        if isinstance(rid, str) and rid and type(count) is int and count >= 0 and rid not in counts:
            counts[rid] = count
        else:
            dropped += 1
    return counts, dropped


def _one(q: dict, key: str, default=None):
    vals = q.get(key)
    return default if vals is None else vals[0] if len(vals) == 1 else None


SWEEP_KEYS = {"page", "filter", "online", "sort"}


class RoomsLedger:
    """Fence input: page 1 and a server-wide zero total nothing raised since; unread or malformed rows need an empty page."""

    def __init__(self):
        self.extra: dict[str, int] = {}
        self.pages: dict[int, dict[str, int]] = {}
        self.dropped = 0
        self.bad_total = 0
        self.total: int | None = None
        self.polled = False
        self.sweep_key: tuple | None = None
        self.pending = 0
        self.gen = 0

    def page(self, body, query: str) -> dict:
        q = urllib.parse.parse_qs(query, keep_blank_values=True)
        n = _one(q, "page") or ""
        key = tuple(sorted((k, tuple(v)) for k, v in q.items() if k != "page"))
        canonical = (set(q) <= SWEEP_KEYS and _one(q, "filter") == "all" and _one(q, "online", "false") == "false"
                     and re.fullmatch(r"[1-9][0-9]{0,5}", n))
        rows = rooms_rows(body)
        if canonical and n == "1":
            if rows and 1 in self.pages and set(self.pages[1]) != set(rows[0]):
                self.stale()
            self.extra, self.pages, self.dropped, self.sweep_key = {}, {}, 0, key
        canonical = canonical and key == self.sweep_key
        if rows is None:
            self.dropped += 1
            return self.stale()
        counts, dropped = rows
        self.dropped += dropped
        if dropped or any(counts.values()):
            self.stale()
        p = int(n) if canonical else 0
        if p in self.pages and set(self.pages[p]) != set(counts):
            self.extra, self.pages, p = self.obs()["groups"], {}, 0
            self.stale()
        if p == 0 or p > 1 and not self.pages.get(p - 1):
            for rid, c in counts.items():
                self.extra[rid] = max(c, self.extra.get(rid, 0))
        else:
            old = self.pages.get(p, {})
            self.pages[p] = {rid: max(c, old.get(rid, 0)) for rid, c in counts.items()}
        return self.obs()

    def unread_total(self, body, started: int) -> dict:
        total = body.get("total") if isinstance(body, dict) else None
        listed = body.get("summaryList") if isinstance(body, dict) else None
        ok = type(total) is int and total >= 0 and isinstance(listed, list) and (total == 0) == (not listed)
        self.bad_total = 0 if ok else 1
        if ok:
            self.total, self.polled = total, started == self.gen
        if not ok or total:
            self.stale()
        return self.obs()

    def stale(self) -> dict:
        self.polled, self.gen = False, self.gen + 1
        return self.obs()

    def swept(self) -> tuple[dict, int]:
        groups, dups = {}, 0
        for counts in self.pages.values():
            for rid, c in counts.items():
                dups += rid in groups
                groups[rid] = max(c, groups.get(rid, 0))
        return groups, dups

    def complete(self, groups: dict, swept: dict) -> bool:
        return (not self.pending and self.polled and self.total == 0 and 1 in self.pages and not set(self.extra) - set(swept)
                and (any(not c for c in self.pages.values()) or not self.dropped and not any(groups.values())))

    def obs(self) -> dict:
        swept, dups = self.swept()
        groups = {rid: max(self.extra.get(rid, 0), swept.get(rid, 0)) for rid in {*self.extra, *swept}}
        return {"groups": groups, "dropped": self.dropped + self.bad_total + dups,
                "complete": self.complete(groups, swept)}


def write_unread(g, obs) -> None:
    with (g.sdir / "unread.jsonl").open("a") as f:
        f.write(json.dumps({"ts": round(time.time(), 3), **obs}) + "\n")
    g.counts["groups_observations"] += 1


def _set_identity(g, role: str, ident: dict) -> None:
    g.found[role] = ident
    g._write_identities()


def _fansly_groups(g, body, url) -> None:
    obs = unread_from_groups(body)
    if obs is not None:
        write_unread(g, obs)


def _fansly_me(g, body, url) -> None:
    ident = identity_from_me(body)
    if ident:
        g.found["creator"] = ident
        write_json(g.sdir / "account-me.shape.json", value_shape((body.get("response") or {}).get("account")))
        g._write_identities()


def _fansly_accounts(g, body, url) -> None:
    ident = identity_from_accounts(body, g.fan_id)
    if ident:
        _set_identity(g, "fan", ident)


def _privacy_context(g, body, url) -> None:
    ident = privacy_creator(body)
    if ident:
        _set_identity(g, "creator", {**ident, "accountId": g.creator_id or ""})


def _privacy_wallet(g, body, url) -> None:
    creator_id = privacy_wallet_id(body)
    if not creator_id:
        return
    g.creator_id = creator_id
    if "creator" in g.found:
        _set_identity(g, "creator", {**g.found["creator"], "accountId": g.creator_id})


def _privacy_rooms(g, body, url) -> None:
    ident = privacy_fan(body, g.fan_id)
    if ident:
        _set_identity(g, "fan", ident)
    write_unread(g, g.rooms.page(body, urllib.parse.urlsplit(url).query))


def _privacy_unread_total(g, body, url, started: int) -> None:
    write_unread(g, g.rooms.unread_total(body, -1 if urllib.parse.urlsplit(url).query else started))


def privacy_stale(g, body, url) -> None:
    polled, obs = g.rooms.polled, g.rooms.stale()
    if polled:
        write_unread(g, obs)


FANSLY_READERS = (
    ("/api/v1/account/me", "/api/v1/account/me*", _fansly_me),
    ("/api/v1/account", "/api/v1/account?ids=*", _fansly_accounts),
    ("/api/v1/messaging/groups", "/api/v1/messaging/groups*", _fansly_groups),
)
PRIVACY_READERS = (
    ("/profile/users/me/context", "/profile/users/me/context*", _privacy_context),
    ("/walletcore/accounts/me", "/walletcore/accounts/me*", _privacy_wallet),
    ("/chat/rooms", "/chat/rooms*", _privacy_rooms),
    ("/chat/rooms/unread-count", None, _privacy_unread_total),
)
FRAME_READERS = {"privacy": privacy_stale}
FENCE_READERS = {_privacy_rooms, _privacy_unread_total, privacy_stale}
POLL_READER = _privacy_unread_total
READERS = {"fansly": FANSLY_READERS, "fanvue": FANSLY_READERS, "mym": FANSLY_READERS, "privacy": PRIVACY_READERS}


def response_patterns(site: str) -> list[str]:
    return [pattern for _, pattern, _ in READERS.get(site, ()) if pattern]


def reader_for(site: str, path: str):
    return next((read for p, _, read in READERS.get(site, ()) if p == path), None)


def value_shape(v):
    if isinstance(v, dict):
        return {k: value_shape(x) for k, x in v.items()}
    if isinstance(v, list):
        return [value_shape(v[0])] if v else []
    if v is None:
        return "null"
    return {bool: "bool", int: "int", float: "float", str: "str"}.get(type(v), type(v).__name__)
