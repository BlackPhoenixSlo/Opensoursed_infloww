#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first

_harness.bootstrap()

import asyncio  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402

import of_wire_slim as slim  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FIX = ROOT / "app/lib/__fixtures__/of"


def case_slim_money_notifications_shrinks_user_bloat():
    user = next(iter(json.loads((FIX / "messages-users-list.json").read_text()).values()))
    user_with_lists = {
        **user,
        "listsStates": [{"id": 7, "type": "custom", "name": "Whales", "hasUser": True, "extra": "drop"}],
    }
    raw = {
        "list": [{"id": f"n{i}", "type": "purchases", "text": "<b>Fan</b> bought $25",
                  "createdAt": "2026-12-10T00:00:00+00:00", "price": 25, "user": user_with_lists,
                  "unusedBlob": "x" * 200} for i in range(10)],
        "hasMore": True,
    }
    out = slim.slim_notification_list(raw)
    assert len(json.dumps(out)) < len(json.dumps(raw)) * 0.35
    assert out["hasMore"] is True
    assert len(out["list"]) == 10
    assert out["list"][0]["user"]["id"] == user["id"]
    assert out["list"][0]["user"]["username"] == user["username"]
    assert out["list"][0]["user"]["listsStates"] == [{"id": 7, "type": "custom", "name": "Whales", "hasUser": True}]
    assert "headerThumbs" not in out["list"][0]["user"]


def case_slim_transactions_keeps_statement_fields_slims_user():
    raw = json.loads((FIX / "statistics-transactions.json").read_text())
    raw["list"][0] = {
        **raw["list"][0],
        "payoutPendingDays": 7,
        "user": {**(raw["list"][0].get("user") or {"id": 99}), "isDeleted": True, "isActive": False, "headerThumbs": {"w480": "x"}},
    }
    out = slim.slim_transactions(raw)
    assert len(json.dumps(out)) < len(json.dumps(raw)) * 0.75
    assert out["hasMore"] == raw["hasMore"]
    assert out["nextMarker"] == raw["nextMarker"]
    t0 = out["list"][0]
    for k in ("id", "amount", "net", "fee", "currency", "status", "description", "createdAt", "payoutPendingDays"):
        assert t0[k] == raw["list"][0][k]
    assert t0["user"]["isDeleted"] is True
    assert t0["user"]["isActive"] is False
    assert "headerThumbs" not in t0["user"]
    assert set(t0["user"]) <= set(slim._USER_MINI_KEYS) | {"avatarThumbs", "listsStates"}


def case_slim_users_list_and_profile_preserve_required_fields():
    raw_map = json.loads((FIX / "messages-users-list.json").read_text())
    out_map = slim.slim_users_list(raw_map)
    assert len(json.dumps(out_map)) < len(json.dumps(raw_map)) * 0.65
    k0, u0 = next(iter(raw_map.items()))
    assert out_map[k0]["id"] == u0["id"]
    assert out_map[k0]["username"] == u0["username"]
    u_active = slim.slim_users_list({"1": {**u0, "isActive": False, "isDeleted": True}})["1"]
    assert u_active["isActive"] is False and u_active["isDeleted"] is True

    prof_in = {
        **u0, "isBlocked": False, "canTrialSend": True, "subscribedOn": True,
        "header": "https://cdn.example/h.jpg", "about": "<p>Hi</p>", "rawAbout": "Hi",
        "location": "LA", "website": "https://example.com", "wishlist": "https://wish.example",
        "postsCount": 42, "mediasCount": 30, "photosCount": 20, "videosCount": 10,
        "favoritedCount": 100, "subscribersCount": 5, "subscribePrice": 9.99,
        "isPerformer": True, "canChat": True, "isFree": False,
        "subscribedOnData": {"status": "active", "totalSumm": 125, "subscribes": [{"big": 1}] * 50},
        "listsStates": [{"id": 1, "type": "custom", "name": "VIP", "hasUser": True, "extra": "drop"}],
    }
    prof = slim.slim_user_profile(prof_in)
    assert len(json.dumps(prof)) < len(json.dumps(prof_in)) * 0.50
    assert prof["canTrialSend"] is True
    assert prof["header"] == "https://cdn.example/h.jpg"
    assert prof["about"] == "<p>Hi</p>" and prof["postsCount"] == 42 and prof["subscribePrice"] == 9.99
    assert prof["subscribedOnData"]["totalSumm"] == 125
    assert "subscribes" not in prof["subscribedOnData"]
    assert prof["listsStates"] == [{"id": 1, "type": "custom", "name": "VIP", "hasUser": True}]
    removed = {"id": 1, "avatar": None, "avatarThumbs": None}
    for out in (slim.slim_user_profile(removed), slim.slim_users_list({"1": removed})["1"], slim.slim_identity_me(removed)):
        assert out["avatar"] is None and out["avatarThumbs"] is None, out


def case_slim_dashboard_helpers():
    me = json.loads((FIX / "profile-me.json").read_text())
    sme = slim.slim_identity_me(me)
    assert len(json.dumps(sme)) < len(json.dumps(me)) * 0.45
    assert sme["id"] == me["id"] and sme["username"] == me["username"]

    sc = slim.slim_sub_counts({"subscribers": {"active": 10, "all": 20, "expired": 10, "extra": 1},
                               "subscriptions": {"active": 5}})
    assert sc == {"subscribers": {"active": 10, "all": 20, "expired": 10}}

    chart = json.loads((FIX / "statistics-subscribers-chart.json").read_text())
    nf = slim.slim_new_fans(chart)
    assert len(json.dumps(nf)) < 40
    assert isinstance(nf["subscribers"], (int, float))
    assert slim.slim_new_fans({"subscribes": [{"count": 2}, {"count": 5}]}) == {"subscribers": 7}


def case_wire_bytes_stay_at_the_measured_floor():
    fix = lambda name: json.loads((FIX / name).read_text())  # noqa: E731
    users = fix("messages-users-list.json")
    feed = {"list": [{"id": 1, "type": "purchases", "user": u, "fromUser": u} for u in users.values()]}
    for what, out, ceiling in (
        ("notifications", slim.slim_notification_list(feed), 65_934),
        ("transactions", slim.slim_transactions(fix("statistics-transactions.json")), 2_161),
        ("users list", slim.slim_users_list(users), 37_538),
        ("me", slim.slim_identity_me({**next(iter(users.values())), **fix("profile-me.json"), "listsStates": [{"id": 1}]}), 388),
    ):
        size = len(json.dumps(out, separators=(",", ":")))
        assert size <= ceiling, f"{what}: {size} B, was {ceiling}"


def case_an_avatar_thumb_that_is_not_text_never_becomes_the_avatar():
    for odd in (0, False, [], {}, "", 7, ["x"]):
        u = {"id": 1, "avatar": None, "avatarThumbs": {"c144": odd, "c50": "a"}}
        got = slim.slim_notification_list({"list": [{"user": u}]})["list"][0]["user"]
        assert got == {"id": 1, "avatar": "a", "avatarThumbs": {"c50": "a"}}, (odd, got)
        assert slim.slim_users_list({"1": u})["1"]["avatarThumbs"] == {"c50": "a"}, odd


def _ts_interface_keys(rel_path: str, name: str) -> set[str]:
    src = (ROOT / rel_path).read_text()
    m = re.search(rf"export interface {name}\b[^{{]*\{{(.*?)\n\}}", src, re.S)
    assert m, f"interface {name} not found in {rel_path}"
    keys: set[str] = set()
    depth = 0
    for ln in m.group(1).splitlines():
        s = ln.strip()
        if depth == 0:
            km = re.match(r"^([A-Za-z_]\w*)\??\s*:", s)
            if km:
                keys.add(km.group(1))
        depth += s.count("{") - s.count("}")
    return keys


def case_kept_keys_cover_app_readers():
    tx_iface = _ts_interface_keys("app/lib/ofMirrorFeedsStatements.ts", "Transaction")
    tx_row = _ts_interface_keys("app/hooks/useLastPurchases.ts", "TransactionRow")
    assert (tx_iface | tx_row) - {"user"} <= set(slim._TX_KEYS)
    assert {"isDeleted", "isActive", "id"} <= set(slim._USER_MINI_KEYS)

    mirror_notif = _ts_interface_keys("app/lib/ofMirrorFeedsNotifications.ts", "MirrorNotification")
    rail_notif = _ts_interface_keys("app/lib/moneyRailStorage.ts", "NotificationItem")
    assert (mirror_notif | rail_notif) - {"user", "fromUser"} <= set(slim._NOTIF_KEYS)
    pro_row_src = (ROOT / "app/components/NotificationProRow.tsx").read_text()
    assert "listsStates" in pro_row_src
    notif_out = slim.slim_notification_list({
        "list": [{"id": "1", "user": {"id": 1, "listsStates": [{"id": 2, "name": "VIP", "hasUser": True}]}}]
    })
    assert notif_out["list"][0]["user"]["listsStates"] == [{"id": 2, "name": "VIP", "hasUser": True}]

    avatar_user = _ts_interface_keys("app/lib/ofMirrorAvatar.ts", "AvatarUser")
    assert avatar_user - {"avatarThumbs"} <= set(slim._USER_LIST_KEYS)
    assert avatar_user - {"avatarThumbs"} <= set(slim._USER_MINI_KEYS)

    of_profile = _ts_interface_keys("app/hooks/useStats.ts", "OfProfile")
    acct_avatar = _ts_interface_keys("app/hooks/useAccountAvatar.ts", "AccountAvatar")
    assert (of_profile | acct_avatar) - {"avatarThumbs"} <= set(slim._IDENTITY_ME_KEYS)

    sub_data = _ts_interface_keys("app/hooks/useOFUser.ts", "OFSubscribedOnData")
    assert sub_data <= set(slim._SUB_ON_DATA_KEYS)
    list_state = _ts_interface_keys("app/hooks/useOFUser.ts", "OFListState")
    mirror_list_state = _ts_interface_keys("app/lib/ofMirrorChatTools.ts", "ListState")
    assert (list_state | mirror_list_state) <= set(slim._LIST_STATE_KEYS)
    discount_fan = _ts_interface_keys("app/lib/fanDiscount.ts", "DiscountFan")
    of_user = _ts_interface_keys("app/hooks/useOFUser.ts", "OFUser")
    fan_state = _ts_interface_keys("app/lib/ofMirrorChatTools.ts", "FanState")
    assert (discount_fan | of_user | fan_state) - {"subscribedOnData", "listsStates"} <= set(slim._USER_PROFILE_KEYS)
    assert (discount_fan | of_user | fan_state) - {"subscribedOnData", "listsStates"} <= set(slim._USER_LIST_KEYS)
    ul_with_lists = slim.slim_users_list({"1": {"id": 1, "listsStates": [{"id": 3, "type": "custom", "name": "VIP", "hasUser": True, "extra": 1}]}})
    assert ul_with_lists["1"]["listsStates"] == [{"id": 3, "type": "custom", "name": "VIP", "hasUser": True}]

    sub_counts = _ts_interface_keys("app/hooks/useStats.ts", "OfSubscriberCounts")
    assert set(slim.slim_sub_counts({"subscribers": {k: 1 for k in sub_counts}})["subscribers"]) == sub_counts

    bundle_src = (ROOT / "app/lib/screenBundle.ts").read_text()
    assert 'maxAge != null && exactly(params, { max_age: maxAge })' in bundle_src


def case_notifications_read_slims_warm_cached_body():
    import relay_cache
    import server

    aid = "acct-warm-notif"
    extras = (20, 0, "purchases")
    raw_cached = {
        "list": [{
            "id": "n1", "type": "purchases", "text": "Bought", "createdAt": "2026-12-10T00:00:00Z",
            "user": {"id": 5, "username": "fan5", "headerThumbs": {"w480": "bloat"},
                     "listsStates": [{"id": 1, "name": "VIP", "hasUser": True, "bloat": 1}]},
            "extraBlob": "x" * 100,
        }],
        "hasMore": False,
    }
    relay_cache._cache[("notifications", aid, extras)] = (raw_cached, 9e18)
    try:
        out = asyncio.run(server._notifications_read(aid, 20, 0, "purchases", None, False))
        assert "extraBlob" not in out["list"][0]
        assert "headerThumbs" not in out["list"][0]["user"]
        assert out["list"][0]["user"]["listsStates"] == [{"id": 1, "name": "VIP", "hasUser": True}]
    finally:
        relay_cache._cache.pop(("notifications", aid, extras), None)


_harness.run()
