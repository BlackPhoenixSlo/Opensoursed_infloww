#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

from types import SimpleNamespace  # noqa: E402

import audience_include as ai  # noqa: E402
import auto_exclude  # noqa: E402
from of_client import OFAPIError  # noqa: E402


class _BatchAudienceOF:
    def __init__(self, lists: dict[int, set[int]], *, unlistable: set[int] = frozenset()):
        self.lists = {k: set(v) for k, v in lists.items()}
        self.unlistable = set(unlistable)
        self.list_reads = 0
        self.batch_adds = 0
        self.single_adds = 0

    def list_users_in(self, list_id: int, *, limit: int = 100, offset: int = 0):
        if offset == 0:
            self.list_reads += 1
        rows = [{"id": uid} for uid in sorted(self.lists.get(int(list_id), set()))]
        page = rows[offset:offset + limit]
        return {"list": page, "hasMore": offset + len(page) < len(rows)}

    def add_users_to_lists(self, body: dict[str, list[int]]):
        self.batch_adds += 1
        out = {}
        for lid_s, uids in body.items():
            lid = int(lid_s)
            ok = [u for u in uids if u not in self.unlistable]
            self.lists.setdefault(lid, set()).update(ok)
            out[lid_s] = ok
        return out

    def add_user_to_list(self, list_id: int, user_id: int):
        self.single_adds += 1
        if user_id in self.unlistable:
            raise OFAPIError("404 User not found", response=SimpleNamespace(status_code=404))
        self.lists.setdefault(int(list_id), set()).add(int(user_id))
        return {"ok": True}

    def remove_user_from_list(self, list_id: int, user_id: int):
        self.lists.setdefault(int(list_id), set()).discard(int(user_id))
        return {"ok": True}


def case_auto_exclude_batches_adds_into_one_post():
    fake = _BatchAudienceOF({700: {1}}, unlistable={55})
    members = {1}
    target = set(range(10, 60))
    auto_exclude._add_missing_blocking(fake, 700, members, target)
    assert members == ({1} | target) - {55}, len(members)
    assert fake.batch_adds == 1, f"expected 1 batch add for 50 fans, got {fake.batch_adds}"
    assert fake.single_adds == 1, f"expected 1 fallback single add for unlistable id 55, got {fake.single_adds}"


def case_autofence_batches_adds_and_skips_verify_crawl_when_unchanged():
    fake = _BatchAudienceOF({701: set()})
    target = set(range(200, 250))
    built = ai._build_autofence_blocking(fake, 701, target, list_page=None)
    assert built == {"size": 50, "unaddable": 0}, built
    assert fake.batch_adds == 1 and fake.single_adds == 0, (fake.batch_adds, fake.single_adds)
    assert fake.list_reads == 2, fake.list_reads

    fake.list_reads = 0
    built2 = ai._build_autofence_blocking(fake, 701, target, list_page=None)
    assert built2 == {"size": 50, "unaddable": 0}, built2
    assert fake.list_reads == 1, f"expected 1 crawl when fence already matches target, got {fake.list_reads}"


def case_auto_exclude_empty_batch_response_falls_back_and_429_aborts():
    fake = _BatchAudienceOF({702: set()})
    fake.add_users_to_lists = lambda _body: (setattr(fake, "batch_adds", fake.batch_adds + 1), None)[1]
    members: set[int] = set()
    auto_exclude._add_missing_blocking(fake, 702, members, {10, 11, 12})
    assert members == {10, 11, 12} and fake.batch_adds == 1 and fake.single_adds == 3

    fake429 = _BatchAudienceOF({703: set()})
    err = OFAPIError("429 too many", response=SimpleNamespace(status_code=429))
    def _boom(_body):
        fake429.batch_adds += 1
        raise err
    fake429.add_users_to_lists = _boom
    try:
        auto_exclude._add_missing_blocking(fake429, 703, set(), set(range(1, 150)))
        assert False, "expected 429 to propagate"
    except OFAPIError as caught:
        assert caught is err
    assert fake429.batch_adds == 1 and fake429.single_adds == 0


def case_autofence_verifies_multi_page_crawl_even_when_unchanged():
    target = set(range(1000, 1120))
    fake = _BatchAudienceOF({704: set(target)})
    built = ai._build_autofence_blocking(fake, 704, target, list_page=None)
    assert built == {"size": 120, "unaddable": 0}, built
    assert fake.list_reads == 2, f"expected verify crawl on multi-page read, got {fake.list_reads}"

    class _BareListOF(_BatchAudienceOF):
        def list_users_in(self, list_id: int, *, limit: int = 100, offset: int = 0):
            if offset == 0:
                self.list_reads += 1
            rows = [{"id": uid} for uid in sorted(self.lists.get(int(list_id), set()))]
            return rows[offset:offset + limit]

    small_target = set(range(2000, 2050))
    bare_small = _BareListOF({705: set(small_target)})
    built_small = ai._build_autofence_blocking(bare_small, 705, small_target, list_page=None)
    assert built_small == {"size": 50, "unaddable": 0}, built_small
    assert bare_small.list_reads == 1, f"expected 1 crawl for <100 bare-list fence, got {bare_small.list_reads}"

    boundary_target = set(range(3000, 3100))
    bare_100 = _BareListOF({706: set(boundary_target)})
    built_100 = ai._build_autofence_blocking(bare_100, 706, boundary_target, list_page=None)
    assert built_100 == {"size": 100, "unaddable": 0}, built_100
    assert bare_100.list_reads == 2, f"expected verify crawl for full 100-item bare-list page, got {bare_100.list_reads}"

    class _ShortHasMoreDictOF(_BatchAudienceOF):
        def list_users_in(self, list_id: int, *, limit: int = 100, offset: int = 0):
            if offset == 0:
                self.list_reads += 1
                rows = [{"id": uid} for uid in sorted(self.lists.get(int(list_id), set()))]
                return {"list": rows, "hasMore": True}
            return {"list": [], "hasMore": False}

    has_more_short = _ShortHasMoreDictOF({707: set(small_target)})
    built_hm = ai._build_autofence_blocking(has_more_short, 707, small_target, list_page=None)
    assert built_hm == {"size": 50, "unaddable": 0}, built_hm
    assert has_more_short.list_reads == 2, f"expected verify crawl when hasMore=True, got {has_more_short.list_reads}"

    class _TailRepeatBareOF(_BatchAudienceOF):
        def list_users_in(self, list_id: int, *, limit: int = 100, offset: int = 0):
            if offset == 0:
                self.list_reads += 1
            return [{"id": uid} for uid in sorted(self.lists.get(int(list_id), set()))]

        def get_list(self, list_id: int):
            return {"id": list_id, "usersCount": len(self.lists.get(int(list_id), set()))}

    tail_bare = _TailRepeatBareOF({708: set(small_target)})
    built_tail = ai._build_autofence_blocking(tail_bare, 708, small_target, list_page=None)
    assert built_tail == {"size": 50, "unaddable": 0}, built_tail
    assert tail_bare.list_reads == 1, f"expected 1 crawl for <100 tail-repeat bare list, got {tail_bare.list_reads}"


if __name__ == "__main__":
    _harness.run(
        case_auto_exclude_batches_adds_into_one_post,
        case_autofence_batches_adds_and_skips_verify_crawl_when_unchanged,
        case_auto_exclude_empty_batch_response_falls_back_and_429_aborts,
        case_autofence_verifies_multi_page_crawl_even_when_unchanged,
    )
