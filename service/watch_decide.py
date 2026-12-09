from __future__ import annotations

from typing import Any, AbstractSet, Iterable, Mapping

import unread_total_decide as utd

OPEN, BADGES, NONE = "open", "badges", "none"

Tab = tuple[str, "frozenset[str] | None", bool]


# model:X tab accounts = the person's whole Cell set, not X; the asker's own tabs badge all theirs, so only on-screen counts.
def states(tabs: Iterable[Tab], ids: Iterable[str]) -> dict[str, str]:
    ids = list(ids)
    on, badge = set(), set()
    for scope, accounts, own in tabs:
        reach = set(ids) if accounts is None else set(accounts)
        if scope == "all":
            on |= reach
        elif scope.startswith("model:"):
            one = scope[len("model:"):]
            if accounts is None or one in accounts:
                on.add(one)
            if accounts is not None and not own:
                badge |= reach
        elif scope == "badges" and not own:
            badge |= reach
    return {a: OPEN if a in on else BADGES if a in badge else NONE for a in ids}


def waiting_since(rows: Any, events: Mapping[int, Mapping[str, int]] | None, asked_at: int | None,
                  exclude: AbstractSet[int]) -> int | None:
    out, seen = None, set()
    for row in rows or ():
        fan = utd.window_fan_id(row)
        if fan is None or fan in seen:
            continue
        if len(seen) >= utd.WINDOW:
            break
        seen.add(fan)
        if utd.excluded_from_badges(fan, row, exclude) or row.get("isMutedNotifications") is True:
            continue
        since = utd.created_ms(row) if utd._row_unread(row) else None
        late = sorted(((k, at) for k, at in ((events or {}).get(fan) or {}).items()
                       if asked_at is not None and at > asked_at), key=utd.arrival_order)
        for kind, at in late:
            if kind in (utd.ECHO, utd.READ):
                since = None
            elif since is None:
                since = at
        if since is not None and (out is None or since < out):
            out = since
    return out


def unreached(owners: Iterable[tuple[str, str]], links: Iterable[tuple[str, str]],
              grants: Iterable[tuple[str, str, str]]) -> set[str]:
    limits: dict[tuple[str, str], set[str]] = {}
    for c, u, a in grants:
        limits.setdefault((c, u), set()).add(a)
    by_owner: dict[str, list[str]] = {}
    for c, u in links:
        by_owner.setdefault(u, []).append(c)
    reached, accounts = set(), set()
    for u, a in owners:
        accounts.add(a)
        if any((lim := limits.get((c, u))) is None or a in lim for c in by_owner.get(u, ())):
            reached.add(a)
    return accounts - reached
