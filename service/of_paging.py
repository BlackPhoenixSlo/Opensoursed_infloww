from __future__ import annotations

import inspect
import logging
from collections.abc import Callable

import relay_shim
from side_effect_gate import ListAudience

log = logging.getLogger("of-relay.of_paging")

LIST_PAGE = 100
ROSTER_PAGE = 50  # OF caps subscriber pages low; offset math is len-based
MAX_PAGES = 200


def page_items(r) -> list:
    return (r.get("list") or []) if isinstance(r, dict) else (r or [])


def take_page(r, seen: set) -> tuple[list[dict], int, bool]:
    items = page_items(r)
    rows: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        iid = it.get("id")
        if iid is not None:
            if iid in seen:
                continue
            seen.add(iid)
        rows.append(it)
    more = bool(items) and not (isinstance(r, dict) and not r.get("hasMore"))
    return rows, len(items), more


def int_ids(rows) -> set[int]:
    ids: set[int] = set()
    for u in rows:
        uid = u.get("id")
        if uid is None:
            continue
        try:
            ids.add(int(uid))
        except (TypeError, ValueError):
            continue
    return ids


def page_all_checked(fetch, max_pages: int | None = None) -> tuple[list[dict], bool]:
    # Callers acting on "everyone else" must treat incomplete as a FAILED read: a silently short read would drop every unread member.
    cap = MAX_PAGES if max_pages is None else max_pages
    out: list[dict] = []
    seen_ids: set = set()
    offset = 0
    # Some OF endpoints ignore offset and report hasMore forever (measured on /users/me/stats/messages/group): dedup by id, stop on a page adding nothing, hard page ceiling.
    for page in range(cap):
        r = fetch(offset)
        rows, n, more = take_page(r, seen_ids)
        out.extend(rows)
        # /lists/{id}/users is a bare list with no hasMore: page until an empty page; /lists?format=infinite carries hasMore, trust it.
        if not n:
            if isinstance(r, dict) and r.get("hasMore"):
                log.warning("page_all_checked: page %d (offset %d) empty with hasMore (%d rows "
                            "read) — read marked incomplete", page, offset, len(out))
                return out, True
            return out, False
        if not rows:
            log.warning("page_all_checked: page %d (offset %d) added nothing new (%d rows "
                        "read) — repeated page, read marked incomplete", page, offset, len(out))
            return out, True
        if not more:
            return out, False
        offset += n
    log.warning("page_all_checked hit the %d-page backstop (%d rows) — result may be "
                "truncated", cap, len(out))
    return out, True


def page_all(fetch):
    return page_all_checked(fetch)[0]


def ids_from_pages(fetch, *, rows_out: list[dict] | None = None, **paging) -> tuple[set[int], bool]:
    rows, truncated = page_all_checked(fetch, **paging)
    if rows_out is not None:
        rows_out.extend(rows)
    return int_ids(rows), truncated


def users_count(meta) -> int | None:
    try:
        return int(meta.get("usersCount"))
    except (AttributeError, TypeError, ValueError):
        return None


def list_size(client, list_id) -> int | None:
    try:
        return users_count(client.get_list(list_id))
    except Exception as e:  # noqa: BLE001 — no count: the read stays as it was
        log.warning("list_size list=%s: no usersCount (%s)", list_id, e)
        return None


def _valid_raw_id(v) -> int | None:
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if isinstance(v, str) and v.isascii() and v.isdigit():
        return int(v)
    return None


def _valid_id(row) -> int | None:
    return _valid_raw_id(row.get("id")) if isinstance(row, dict) else None


def confirmed_batch_ids(resp, list_id: int, chunk: list[int]) -> set[int]:
    if not isinstance(resp, dict):
        return set()
    key_s = str(list_id)
    echoed = resp[key_s] if key_s in resp else resp.get(list_id)
    if not isinstance(echoed, list):
        return set()
    out: set[int] = set()
    for x in echoed:
        uid = _valid_raw_id(x.get("id") if isinstance(x, dict) else x)
        if uid is not None:
            out.add(uid)
    return out & set(chunk)


def _is_batch_fallback_error(e: Exception) -> bool:
    import account_health
    from of_client import OFDeniedError
    from send_tripwire import CellHeld
    if isinstance(e, (CellHeld, OFDeniedError)):
        return False
    if account_health.is_session_dead_error(e):
        return False
    code = getattr(getattr(e, "response", None), "status_code", None)
    return code in (400, 403, 404, 422)


def list_add_batch_size(client, default: int = LIST_PAGE) -> int:
    raw = inspect.getattr_static(client, "LIST_ADD_BATCH", None)
    return max(1, int(default if raw is None else raw))


def can_clear_list(account_id: str, client) -> bool:
    import platforms
    fn = inspect.getattr_static(client, "clear_list", None)
    return (
        (callable(fn) or isinstance(fn, (staticmethod, classmethod)))
        and platforms.lacks_reason(account_id, "clear_list") is None
    )


def _reason_text(v) -> str:
    if isinstance(v, list):
        return " ".join(str(x) for x in v)
    return str(v or "")


def _is_unlistable_reason(v) -> bool:
    text = _reason_text(v)
    return any(msg in text for msg in UNLISTABLE.values())


def split_rejected_ids(e: Exception, list_id: int, chunk: list[int]) -> tuple[set[int], set[int]]:
    resp = getattr(e, "response", None)
    if getattr(resp, "status_code", None) != 400:
        return set(), set()
    try:
        data = resp.json()
    except Exception:
        return set(), set()
    if not isinstance(data, dict):
        return set(), set()
    errs = data.get("errors")
    if not isinstance(errs, dict):
        return set(), set()
    by_list = errs.get(str(list_id))
    if not isinstance(by_list, dict):
        return set(), set()
    chunk_set = set(chunk)
    dead: set[int] = set()
    other: set[int] = set()
    for k, v in by_list.items():
        uid = _valid_raw_id(k)
        if uid is None or uid not in chunk_set:
            continue
        (dead if _is_unlistable_reason(v) else other).add(uid)
    return dead, other


def rejected_batch_ids(e: Exception, list_id: int, chunk: list[int]) -> set[int]:
    dead, other = split_rejected_ids(e, list_id, chunk)
    return dead | other


def batch_add_users(client, list_id: int, uids: list[int], *,
                    chunk_size: int | None = None) -> tuple[list[int], list[int]]:
    batch_fn = getattr(client, "add_users_to_lists", None)
    if len(uids) <= 1 or not callable(batch_fn):
        return [], list(uids)
    size = max(1, int(chunk_size)) if chunk_size is not None else list_add_batch_size(client)
    confirmed: list[int] = []
    fallback: list[int] = []
    for i in range(0, len(uids), size):
        chunk = uids[i:i + size]
        try:
            resp = batch_fn({str(list_id): chunk})
        except Exception as e:
            if not _is_batch_fallback_error(e):
                raise
            bad = rejected_batch_ids(e, list_id, chunk)
            survivors = [u for u in chunk if u not in bad]
            if bad and survivors:
                try:
                    resp = batch_fn({str(list_id): survivors})
                except Exception as e2:
                    if not _is_batch_fallback_error(e2):
                        raise
                    fallback.extend(chunk)
                    continue
                ok = confirmed_batch_ids(resp, list_id, survivors)
                confirmed.extend(uid for uid in chunk if uid in ok)
                fallback.extend(uid for uid in chunk if uid not in ok)
                continue
            fallback.extend(chunk)
            continue
        ok = confirmed_batch_ids(resp, list_id, chunk)
        confirmed.extend(uid for uid in chunk if uid in ok)
        fallback.extend(uid for uid in chunk if uid not in ok)
    return confirmed, fallback


def _one_page_member_ids(client, list_id, page: int, *, rows_out: list[dict] | None = None) -> tuple[set[int], bool]:
    r = client.list_users_in(list_id, limit=page, offset=0)
    items = page_items(r)
    if rows_out is not None:
        rows_out.extend(it for it in items if isinstance(it, dict))
    got = [_valid_id(it) for it in items]
    ids = {i for i in got if i is not None}
    complete = isinstance(r, dict) and r.get("hasMore") is False and None not in got
    return ids, not complete


def list_audience(client, list_id, *, list_page: int | None,
                  reraise: Callable[[Exception], bool] | None = None) -> ListAudience:
    try:
        ids, cut = list_member_ids(client, list_id, list_page=list_page)
    except relay_shim.ListGone:
        raise
    except Exception as e:  # noqa: BLE001 — an unreadable list is an incomplete audience
        if reraise is not None and reraise(e):
            raise
        log.info("list_audience list=%s: members unreadable (%s)", list_id, e)
        return ListAudience(str(list_id), frozenset(), False)
    return ListAudience(str(list_id), frozenset(str(i) for i in ids), not cut)


def list_member_ids(client, list_id, *, list_page: int | None,
                    stats: dict | None = None, rows_out: list[dict] | None = None,
                    **paging) -> tuple[set[int], bool]:
    if list_page is not None:
        if stats is not None:
            stats["single_page"] = True
        return _one_page_member_ids(client, list_id, list_page, rows_out=rows_out)
    pages: list = []
    calls = 0
    non_empty = 0
    first_len = 0
    first_is_dict = False

    def fetch(off):
        nonlocal calls, non_empty, first_len, first_is_dict
        calls += 1
        r = client.list_users_in(list_id, limit=LIST_PAGE, offset=off)
        items = page_items(r)
        if calls == 1:
            first_len = len(items)
            first_is_dict = isinstance(r, dict)
        if items:
            non_empty += 1
        pages[:] = [*pages[-1:], [it.get("id") for it in items if isinstance(it, dict)]]
        return r
    ids, incomplete = ids_from_pages(fetch, rows_out=rows_out, **paging)
    # OF answers an offset past a list's end with its last page again, not an empty one (measured).
    tail_repeat = (len(pages) == 2 and any(i is not None for i in pages[1])
                   and pages[0] == pages[1])
    if incomplete and tail_repeat:
        count = list_size(client, list_id)
        if count == len(ids):
            log.info("list_member_ids list=%s: all %d members read (usersCount) — complete", list_id, len(ids))
            incomplete = False
        else:
            log.warning("list_member_ids list=%s: tail repeat with usersCount=%s != %d read — staying incomplete",
                        list_id, count, len(ids))
    if stats is not None:
        bare_short = (
            not first_is_dict
            and first_len < LIST_PAGE
            and (non_empty <= 1 or (calls == 2 and tail_repeat))
        )
        stats["single_page"] = not incomplete and (calls <= 1 or bare_short)
    return ids, incomplete


# OF's answers to adding a fan it will not put on any list: left the audience (403), deleted account (404).
UNLISTABLE = {403: "Unable to add user to user list", 404: "User not found"}


def unlistable(e: Exception) -> bool:
    code = getattr(getattr(e, "response", None), "status_code", None)
    want = UNLISTABLE.get(code)
    return want is not None and want in str(e)


class ListLookupIncomplete(RuntimeError):
    pass


def find_list(client, name: str) -> dict | None:
    # A name missing from an INCOMPLETE read raises: a find-or-create caller that took it as absent would create a duplicate list.
    rows, incomplete = page_all_checked(
        lambda off: client.get_lists(limit=LIST_PAGE, offset=off))
    row = next((it for it in rows if (it.get("name") or "") == name and it.get("id") is not None), None)
    if row is not None:
        return row
    if incomplete:
        raise ListLookupIncomplete(
            f"OF lists read incomplete ({len(rows)} read), no {name!r} among them")
    return None


def find_list_id(client, name: str) -> int | None:
    row = find_list(client, name)
    return None if row is None else int(row["id"])


# /schedules honours the publishDate range but ignores offset/limit and sends no hasMore/total: walk date chunks, never offset pages.
SCHEDULE_PAGE = 100
SCHEDULE_CHUNK_DAYS = 7
# Assumed: 1 day before and 2 after cover time-zone skew between UTC dates here and OF's filter[timeZone].
SCHEDULE_PAD_BEFORE_DAYS = 1
SCHEDULE_PAD_AFTER_DAYS = 2


def schedule_chunks(days: int, *, chunk_days: int = SCHEDULE_CHUNK_DAYS,
                    today=None) -> list[tuple]:
    from datetime import datetime, timedelta, timezone
    today = today or datetime.now(timezone.utc).date()
    lo = today - timedelta(days=SCHEDULE_PAD_BEFORE_DAYS)
    hi = today + timedelta(days=days + SCHEDULE_PAD_AFTER_DAYS)
    # Neighbouring ranges share their boundary day so the walk is gap-free whether OF treats publishDateEnd as inclusive or not.
    out, start = [], lo
    while True:
        end = min(start + timedelta(days=chunk_days), hi)
        out.append((start, end))
        if end >= hi:
            return out
        start = end


def schedule_row_key(row) -> str:
    if not isinstance(row, dict):
        return repr(row)
    ent = row.get("entity")
    eid = ent.get("id") if isinstance(ent, dict) else None
    return f"{row.get('type')}:{row.get('id')}:{eid}"


def _has_text(row) -> bool:
    ent = row.get("entity") if isinstance(row, dict) else None
    return isinstance(ent, dict) and any(
        isinstance(ent.get(f), str) for f in ("rawText", "text"))


def _schedule_read(client, lo, hi, page: int) -> tuple[list, str | None, str | None]:
    # A reply that is not {list: [...]} or says OF is still syncing is NOT a complete range: reading it as one is how an orphan goes unlisted.
    resp = client.schedules(publish_date=lo.isoformat(),
                            publish_date_end=hi.isoformat(), limit=page)
    if not isinstance(resp, dict):
        return [], f"reply is {type(resp).__name__}, not an object", None
    batch = resp.get("list")
    if not isinstance(batch, list):
        return [], "reply has no list" if "list" not in resp else "list is not a list", None
    if resp.get("syncInProcess"):
        return batch, "OF says syncInProcess", None
    if resp.get("hasMore"):
        return batch, None, "OF says hasMore"
    return batch, None, f"{len(batch)} rows (maybe truncated)" if len(batch) >= page else None


def schedules_in_window(client, days: int, *, page: int = SCHEDULE_PAGE,
                        chunk_days: int = SCHEDULE_CHUNK_DAYS,
                        today=None) -> tuple[list, str | None]:
    # Every chunk is read even after one fails: a carrier sits days out in the LAST chunk, so stopping at the first bad chunk never reaches it.
    from datetime import timedelta
    rows: dict[str, object] = {}
    gaps: list[str] = []

    def add(batch):
        for r in batch:
            k = schedule_row_key(r)
            if k not in rows or (_has_text(r) and not _has_text(rows[k])):
                rows[k] = r

    def read(lo, hi):
        try:
            return _schedule_read(client, lo, hi, page)
        except Exception as e:  # noqa: BLE001 — one failed range is a gap, not the end
            return [], f"read failed: {e}", None

    for lo, hi in schedule_chunks(days, chunk_days=chunk_days, today=today):
        batch, why, cut = read(lo, hi)
        add(batch)
        if why:
            gaps.append(f"{lo}..{hi}: {why}")
            continue
        if not cut:
            continue
        log.warning("schedules_in_window: %s..%s %s — re-reading it day by day",
                    lo, hi, cut)
        d = lo
        while d < hi:
            day, why, cut = read(d, d + timedelta(days=1))
            add(day)
            if why or cut:
                gaps.append(f"{d}: {why or cut} in one day")
            d += timedelta(days=1)
    return list(rows.values()), "; ".join(gaps) or None
