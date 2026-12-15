#!/usr/bin/env python3
import _harness

_harness.bootstrap()

import asyncio  # noqa: E402
from unittest.mock import patch  # noqa: E402

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from sqlalchemy import select  # noqa: E402

import _agency_fixtures as fx  # noqa: E402
import actor_token  # noqa: E402
import auth  # noqa: E402
import system_diagnostics_api as diagnostics  # noqa: E402
from db.engine import get_session  # noqa: E402
from db.models import Action  # noqa: E402

IDS = fx.seed_two_agencies()


async def _unlock_audit_payload():
    async with get_session() as session:
        return (await session.execute(
            select(Action.payload_json).where(Action.action == f"POST {diagnostics.PATH}")
        )).scalar_one()


def case_about_unlock_grants_only_diagnostics_to_the_current_session():
    guest = _harness.make_client()
    owner = fx.login_owner("agency_a_owner")
    other_owner = fx.login_owner("agency_b_owner")
    path = diagnostics.PATH
    with patch.dict("os.environ", {"ADMIN_PASSWORD": "diagnostics-fixture"}):
        assert guest.post(path, json={"password": "diagnostics-fixture"}).status_code == 401
        assert owner.get(path).status_code == 403
        assert owner.post(path, json={"password": "wrong"}).status_code == 403
        response = owner.post(path, json={"password": "diagnostics-fixture"})
        assert response.status_code == 200, response.text
        assert "HttpOnly" in response.headers["set-cookie"]
        assert asyncio.run(_unlock_audit_payload()) is None
        response = owner.get(path, params={"hours": 24})
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["parts"][0]["throughput"]["hours"] == 24
        assert response.json()["parts"][0]["errors"] == []
        assert owner.get("/admin/system/throughput").status_code == 403
        assert owner.get("/admin/errors/groups").status_code == 403
        other_owner.cookies.set(diagnostics.COOKIE, owner.cookies.get(diagnostics.COOKIE), path=path)
        assert other_owner.get(path).status_code == 403
        with patch.dict("os.environ", {"ADMIN_PASSWORD": "changed"}):
            assert owner.get(path).status_code == 403


def case_cell_snapshot_requires_a_control_call_for_that_cell():
    key = Ed25519PrivateKey.generate()
    with patch.dict("os.environ", {"OI_CELL_ID": "s02", "OI_EPOCH": "7"}), \
            patch("system_diagnostics_api.cell_mode.role", return_value="data"), \
            patch("server._effective_share_token", return_value="fixture-share"), \
            patch.multiple(actor_token, _private=key, _public=key.public_key()):
        client = _harness.make_client()
        path = diagnostics.CELL_PATH
        assert client.get(path).status_code == 403
        token = actor_token.mint_call("system-diagnostics:s03:7")
        assert client.get(path, headers={"Authorization": f"Bearer {token}"}).status_code == 403
        token = actor_token.mint_call("system-diagnostics:s02:7")
        response = client.get(path, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200, response.text
        assert response.json()["throughput"]["hours"] == 1


def case_about_unlock_requires_a_configured_password():
    owner = fx.login_owner("agency_a_owner")
    with patch.dict("os.environ", {"ADMIN_PASSWORD": ""}), \
            patch("auth.dotenv_values", return_value={}), patch("auth.secrets_store.stored", return_value=""):
        response = owner.post(diagnostics.PATH, json={"password": auth.DEFAULT_ADMIN_PASSWORD})
        assert response.status_code == 503


def case_chatter_cannot_unlock_or_read_diagnostics():
    chatter = fx.login_chatter("chatter_a")
    with patch.dict("os.environ", {"ADMIN_PASSWORD": "diagnostics-fixture"}):
        assert chatter.post(diagnostics.PATH, json={"password": "diagnostics-fixture"}).status_code == 403
        assert chatter.get(diagnostics.PATH).status_code == 403


def case_non_master_owner_cannot_delete_or_impersonate_even_with_default_password():
    owner_a = fx.login_owner("agency_a_owner")
    owner_b_id = IDS["agency_b_owner"]
    with patch.dict("os.environ", {"ADMIN_PASSWORD": ""}), \
            patch("auth.dotenv_values", return_value={}), patch("auth.secrets_store.stored", return_value=""):
        r_del = owner_a.request("DELETE", f"/admin/users/{owner_b_id}",
                                json={"confirm": "delete", "admin_password": auth.DEFAULT_ADMIN_PASSWORD})
        assert r_del.status_code == 403, (r_del.status_code, r_del.text)
        r_imp = owner_a.post("/admin/impersonate",
                             json={"user_id": owner_b_id, "admin_password": auth.DEFAULT_ADMIN_PASSWORD})
        assert r_imp.status_code == 403, (r_imp.status_code, r_imp.text)


_harness.run()
