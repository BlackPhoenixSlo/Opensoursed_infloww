#!/usr/bin/env python3
from __future__ import annotations

import _harness
_harness.bootstrap()

import _agency_fixtures as fx  # noqa: E402

IDS = fx.seed_two_agencies()
AID1 = IDS["creator_a"]
AID2 = IDS["creator_b"]
O1 = fx.login_owner("agency_a_owner")
O2 = fx.login_owner("agency_b_owner")
URL = "/admin/mass-composer-settings"


def case_roundtrip_per_model_and_kind():
    r0 = O1.get(URL, params={"account_id": AID1, "kind": "standard"})
    assert r0.status_code == 200, r0.text
    assert r0.json()["settings"] is None

    std_cfg = {"includes": ["fans", "123"], "excludes": ["999"], "unsendAfterHours": "24", "funnelId": 7}
    r1 = O1.put(URL, params={"account_id": AID1}, json={"kind": "standard", "settings": std_cfg})
    assert r1.status_code == 200, r1.text
    assert r1.json()["settings"] == std_cfg

    pri_cfg = {"includes": ["following"], "excludes": ["888"]}
    r2 = O1.put(URL, params={"account_id": AID1}, json={"kind": "priority", "settings": pri_cfg})
    assert r2.status_code == 200, r2.text

    assert O1.get(URL, params={"account_id": AID1, "kind": "standard"}).json()["settings"] == std_cfg
    assert O1.get(URL, params={"account_id": AID1, "kind": "priority"}).json()["settings"] == pri_cfg

    assert O2.get(URL, params={"account_id": AID2, "kind": "standard"}).json()["settings"] is None
    other_cfg = {"includes": ["renew_on"], "excludes": []}
    assert O2.put(URL, params={"account_id": AID2}, json={"kind": "standard", "settings": other_cfg}).status_code == 200
    assert O1.get(URL, params={"account_id": AID1, "kind": "standard"}).json()["settings"] == std_cfg
    assert O2.get(URL, params={"account_id": AID2, "kind": "standard"}).json()["settings"] == other_cfg

    updated = {"includes": ["recent"], "excludes": []}
    assert O1.put(URL, params={"account_id": AID1}, json={"kind": "standard", "settings": updated}).status_code == 200
    assert O1.get(URL, params={"account_id": AID1, "kind": "standard"}).json()["settings"] == updated


def case_validation_and_scope():
    assert O1.get(URL, params={"account_id": AID1, "kind": "bogus"}).status_code == 422
    assert O1.put(URL, params={"account_id": AID1}, json={"kind": "bogus", "settings": {}}).status_code == 422
    big = {"pad": "x" * 20000}
    assert O1.put(URL, params={"account_id": AID1}, json={"kind": "standard", "settings": big}).status_code == 422
    assert O2.get(URL, params={"account_id": AID1, "kind": "standard"}).status_code == 403
    assert O2.put(URL, params={"account_id": AID1}, json={"kind": "standard", "settings": {}}).status_code == 403


_harness.run()
