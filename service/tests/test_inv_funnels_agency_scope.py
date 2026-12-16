import _harness

_harness.bootstrap()

from fastapi import HTTPException

import auth
from db.engine import get_session
from db.models import Account, MassMessageFunnel, User, UserAccount
from automations import send_mass_message as smm
from funnels_api import (
    FunnelCreate, FunnelMediaBody, FunnelUpdate,
    create_funnel, delete_funnel, delete_funnel_media,
    get_funnel, get_funnel_media, list_funnels, put_funnel_media, update_funnel,
)

_STEP = {"step": 1, "check_intervals_min": [2], "messages": ["hey there"]}


async def _seed_owner(uid: str, aid: str) -> auth.AuthedUser:
    async with get_session() as s:
        s.add(User(id=uid, username=f"owner_{uid}", password="x", is_admin=False))
        s.add(Account(id=aid))
        s.add(UserAccount(user_id=uid, account_id=aid))
    return auth.AuthedUser(uid, f"owner_{uid}", frozenset({aid}), is_admin=False)


async def case_funnels_are_scoped_per_agency_owner():
    u_a = await _seed_owner("ag_a", "acc_fa")
    u_b = await _seed_owner("ag_b", "acc_fb")

    tok = auth._request_user.set(u_a)
    try:
        created = await create_funnel(FunnelCreate(
            name="shared_name_funnel",
            opening_message="hi from A",
            steps=[_STEP],
        ))
        fid = created["id"]
        listed_a = await list_funnels()
        assert any(f["id"] == fid for f in listed_a["funnels"])
        assert (await get_funnel(fid))["id"] == fid
    finally:
        auth._request_user.reset(tok)

    tok = auth._request_user.set(u_b)
    try:
        listed_b = await list_funnels()
        assert all(f["id"] != fid for f in listed_b["funnels"]), listed_b

        created_b = await create_funnel(FunnelCreate(
            name="shared_name_funnel",
            opening_message="hi from B",
            steps=[_STEP],
        ))
        assert created_b["id"] != fid

        for fn in (
            lambda: get_funnel(fid),
            lambda: update_funnel(fid, FunnelUpdate(opening_message="hijack")),
            lambda: delete_funnel(fid),
            lambda: get_funnel_media(fid, "acc_fb"),
            lambda: put_funnel_media(fid, "acc_fb", FunnelMediaBody(opening_media_ids=[1])),
            lambda: delete_funnel_media(fid, "acc_fb"),
        ):
            try:
                await fn()
                raise AssertionError("cross-agency funnel access must raise 404")
            except HTTPException as exc:
                assert exc.status_code == 404, exc
    finally:
        auth._request_user.reset(tok)

    async with get_session() as s:
        assert await smm._resolve_funnel(s, {"funnel_id": fid}, "acc_fb") is None
        resolved_a = await smm._resolve_funnel(s, {"funnel_id": fid}, "acc_fa")
        assert resolved_a is not None and resolved_a.id == fid

    async with get_session() as s:
        shared = MassMessageFunnel(user_id=None, name="global_template", opening_message="hi", steps_json="[]")
        s.add(shared)
        await s.flush()
        shared_id = shared.id

    tok = auth._request_user.set(u_b)
    try:
        assert (await get_funnel(shared_id))["id"] == shared_id
        for fn in (
            lambda: update_funnel(shared_id, FunnelUpdate(opening_message="vandal")),
            lambda: delete_funnel(shared_id),
            lambda: put_funnel_media(shared_id, "acc_fb", FunnelMediaBody(opening_media_ids=[1])),
            lambda: delete_funnel_media(shared_id, "acc_fb"),
        ):
            try:
                await fn()
                raise AssertionError("non-admin write on ownerless funnel must raise 403")
            except HTTPException as exc:
                assert exc.status_code == 403, exc
    finally:
        auth._request_user.reset(tok)


_harness.run()
