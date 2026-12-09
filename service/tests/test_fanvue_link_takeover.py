#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import os
import threading
from urllib.parse import parse_qs, urlsplit

import test_fanvue_consent_link as base  # noqa: E402

import _harness  # noqa: E402
import accounts as account_registry  # noqa: E402
import creator_reservations  # noqa: E402
import fanvue_backend  # noqa: E402
import fanvue_link_api  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import User, UserAccount  # noqa: E402
from fanvue_grant import GrantStore  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

FAKE, HTTP_A, HTTP_B = base.FAKE, base.HTTP_A, base.HTTP_B
_ids = iter(range(0x100, 0x200))


def _account(handle: str, roles: tuple[str, ...] = ("creator",)) -> str:
    uid = f"00000000-0000-4000-8000-{next(_ids):012x}"
    FAKE.add_creator(uid, handle, handle.title(), f"{handle}@example.invalid", roles)
    return uid


def _q(r) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(r.json()["authorize_url"]).query).items()}


def _link(creator: str, http=HTTP_A, **start) -> tuple[str, dict]:
    r = base._start(http, **start)
    assert r.status_code == 200, r.text
    link_id = r.json()["link_id"]
    q = _q(r)
    base._callback(http, state=q["state"], code=base._consent(q, creator))
    return link_id, base._poll(link_id, http).json()


def _owners(account_id: str) -> set[str]:
    async def read() -> set[str]:
        async with get_session() as s:
            rows = (await s.execute(select(User.username).join(UserAccount, UserAccount.user_id == User.id)
                                    .where(UserAccount.account_id == account_id))).scalars().all()
        return set(rows)
    return asyncio.run(read())


def _grant_bytes(account_id: str) -> tuple[bytes, bytes]:
    return ((account_registry.account_dir(account_id) / "meta.json").read_bytes(),
            fanvue_backend.session_path(account_id).read_bytes())


def _no_debris(account_id: str) -> None:
    base._nothing_saved(account_id)
    assert not account_registry.account_dir(account_id).exists(), account_registry.account_dir(account_id)
    assert _owners(account_id) == set(), _owners(account_id)


DIRECT = {"state": "error", "error": "not_a_creator", "status": 400}
TAKEN = {"state": "error", "error": "creator_taken", "status": 409}
NOT_YOURS = {"state": "error", "error": "not_your_creator", "status": 403}
UNOWNED = {"state": "error", "error": "creator_unowned", "status": 409}


def case_fan_account_is_told_to_connect_each_creator_directly() -> None:
    fan = _account("plain_fan", roles=())
    _, got = _link(fan)
    assert got == DIRECT, got
    _no_debris(fan)


def case_team_member_is_told_to_connect_each_creator_directly() -> None:
    for roles in (("agency",), ("agency_admin",)):
        member = _account(f"team_{roles[0]}", roles=roles)
        _, got = _link(member)
        assert got == DIRECT, (roles, got)
        _no_debris(member)


def case_creator_who_also_runs_an_agency_links() -> None:
    both = _account("creator_and_agency", roles=("creator", "agency"))
    _, got = _link(both)
    assert got == {"state": "linked", "account_id": both}, got
    assert _owners(both) == {"fv_link_a"}


def case_foreign_uuid_refused_409_and_owner_keeps_grant() -> None:
    held = _account("held_by_a")
    assert _link(held)[1] == {"state": "linked", "account_id": held}
    before = _grant_bytes(held)
    _, got = _link(held, HTTP_B)
    assert got == TAKEN, got
    assert _grant_bytes(held) == before
    assert _owners(held) == {"fv_link_a"}, _owners(held)
    assert HTTP_B.get("/api/of/v2/users/me", headers={"X-Account-Id": held}).status_code == 403


def case_orphan_grant_is_not_free_for_another_agency() -> None:
    orphan = _account("orphan_grant")
    real, fanvue_link_api.post_bootstrap_hooks = fanvue_link_api.post_bootstrap_hooks, lambda _aid: None
    try:
        assert _link(orphan)[1] == {"state": "linked", "account_id": orphan, "warning": "agency_link_missing"}
    finally:
        fanvue_link_api.post_bootstrap_hooks = real
    before = _grant_bytes(orphan)
    _, got = _link(orphan, HTTP_B)
    assert got == UNOWNED, got
    assert _grant_bytes(orphan) == before and _owners(orphan) == set()


def case_foreign_relink_refused_403_at_start() -> None:
    held = _account("relink_target")
    assert _link(held)[1]["state"] == "linked"
    r = base._start(HTTP_B, expected_account_id=held)
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["error"] == "not_your_creator", r.text


def case_relink_refused_403_when_ownership_left_before_the_callback() -> None:
    held = _account("ownership_moves")
    assert _link(held)[1]["state"] == "linked"
    before = _grant_bytes(held)
    r = base._start(HTTP_A, expected_account_id=held)
    assert r.status_code == 200, r.text
    q = _q(r)

    async def unlink() -> None:
        async with get_session() as s:
            await s.execute(delete(UserAccount).where(UserAccount.account_id == held))
    asyncio.run(unlink())
    base._callback(HTTP_A, state=q["state"], code=base._consent(q, held))
    got = base._poll(r.json()["link_id"]).json()
    assert got == NOT_YOURS, got
    assert _grant_bytes(held) == before


def case_mismatched_relink_refused() -> None:
    held, other = _account("relinked_one"), _account("other_consent")
    assert _link(held)[1]["state"] == "linked"
    before = _grant_bytes(held)
    _, got = _link(other, expected_account_id=held)
    assert got == {"state": "error", "error": "account_mismatch"}, got
    assert _grant_bytes(held) == before
    _no_debris(other)


def case_own_relink_still_links() -> None:
    held = _account("own_relink")
    assert _link(held)[1]["state"] == "linked"
    _, got = _link(held, expected_account_id=held)
    assert got == {"state": "linked", "account_id": held}, got
    assert GrantStore(fanvue_backend.session_path(held)).load().generation == 2


def case_two_agencies_racing_for_one_uuid_get_one_owner_one_grant_one_409() -> None:
    raced = _account("raced")
    meet = threading.Barrier(2, timeout=1.0)
    real = fanvue_link_api._ownership

    def both_checked(*a, **kw):
        out = real(*a, **kw)
        try:
            meet.wait()
        except threading.BrokenBarrierError:
            pass
        return out

    starts = [(http, base._start(http)) for http in (HTTP_A, HTTP_B)]
    results: dict[str, dict] = {}

    def callback(http, r) -> None:
        q = _q(r)
        base._callback(http, state=q["state"], code=base._consent(q, raced))
        results[r.json()["link_id"]] = base._poll(r.json()["link_id"], http).json()

    fanvue_link_api._ownership = both_checked
    try:
        threads = [threading.Thread(target=callback, args=s) for s in starts]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
    finally:
        fanvue_link_api._ownership = real
    got = sorted(results.values(), key=lambda d: d["state"])
    assert got == [TAKEN, {"state": "linked", "account_id": raced}], got
    assert len(_owners(raced)) == 1, _owners(raced)
    assert GrantStore(fanvue_backend.session_path(raced)).load().generation == 1


def case_refused_links_never_reach_reservation_meta_or_dir() -> None:
    held = _account("reservation_held")
    assert _link(held)[1]["state"] == "linked"
    touched: list[tuple] = []
    spied = {(creator_reservations, "admit"), (creator_reservations, "claim_on_control"),
             (account_registry, "upsert_account"), (account_registry, "ensure_platform"),
             (account_registry, "save_meta")}
    saved = {(m, n): getattr(m, n) for m, n in spied}
    for m, n in spied:
        setattr(m, n, lambda *a, _n=n, **k: touched.append((_n, a)))
    try:
        fan = _account("reservation_fan", roles=())
        assert _link(fan)[1] == DIRECT
        assert _link(held, HTTP_B)[1] == TAKEN
    finally:
        for (m, n), f in saved.items():
            setattr(m, n, f)
    assert touched == [], touched
    _no_debris(fan)


def _anonymous_start() -> tuple[str, dict[str, str]]:
    os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
    try:
        r = base._start(base.NO_SESSION)
    finally:
        os.environ.pop("ALLOW_ANONYMOUS_ADMIN")
    assert r.status_code == 200, r.text
    return r.json()["link_id"], _q(r)


def case_anonymous_start_is_refused_while_auth_is_on() -> None:
    assert base._start(base.NO_SESSION).status_code == 401


def case_callback_without_a_user_never_links_while_auth_is_on() -> None:
    stray = _account("no_principal")
    link_id, q = _anonymous_start()
    base._callback(base.NO_SESSION, state=q["state"], code=base._consent(q, stray))
    got = dict(fanvue_link_api._by_id[link_id].result)
    assert got == {"state": "error", "error": "sign_in_required", "status": 401}, got
    _no_debris(stray)


def case_anonymous_dev_admin_still_links_while_auth_is_off() -> None:
    dev = _account("dev_admin_link")
    os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
    try:
        r = base._start(base.NO_SESSION)
        q = _q(r)
        base._callback(base.NO_SESSION, state=q["state"], code=base._consent(q, dev))
        got = base._poll(r.json()["link_id"], base.NO_SESSION).json()
    finally:
        os.environ.pop("ALLOW_ANONYMOUS_ADMIN")
    assert got == {"state": "linked", "account_id": dev}, got


if __name__ == "__main__":
    _harness.run()
