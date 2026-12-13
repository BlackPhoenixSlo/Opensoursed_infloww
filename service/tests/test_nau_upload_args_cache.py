#!/usr/bin/env python3
import _harness  # noqa: F401

_harness.bootstrap()

from types import SimpleNamespace  # noqa: E402

import of_client  # noqa: E402
import relay_cache  # noqa: E402

GEO_A = {"preset": "of_beta", "needThumbs": True, "additional": {"user": "1001"}}
GEO_B = {"preset": "of_beta", "needThumbs": True, "additional": {"user": "2002"}}


def _make_client(account_id: str, geo: dict | None, me_calls: list[str]) -> of_client.OFClient:
    c = of_client.OFClient.__new__(of_client.OFClient)
    c.account_id = account_id
    c.user_id = account_id
    c.timeout_s = 30
    c.user_agent = "test-agent"
    body = {"id": int(account_id), "upload": {"geoUploadArgs": dict(geo)}} if geo is not None else {"id": int(account_id)}
    c.me = lambda: (me_calls.append(account_id), body)[1]
    return c


def _clear(aids: tuple[str, ...]) -> None:
    for aid in aids:
        relay_cache.invalidate("upload_args", aid)
        relay_cache.invalidate("users_me", aid)


def case_repeated_uploads_cache_geo_upload_args_per_account():
    _clear(("1001", "2002"))
    try:
        calls: list[str] = []
        c1 = _make_client("1001", GEO_A, calls)
        c2 = _make_client("2002", GEO_B, calls)

        for _ in range(6):
            got = c1._upload_args()
            assert got == GEO_A, got
            got["additional"]["customThumbSize"] = "avatar"

        assert c1._upload_args() == GEO_A, "mutating caller copy must not poison cache"
        assert calls == ["1001"], f"expected 1 /users/me across 7 calls, got {len(calls)}"

        assert c2._upload_args() == GEO_B
        assert c2._upload_args() == GEO_B
        assert calls == ["1001", "2002"], f"expected per-account isolation, got {calls}"
    finally:
        _clear(("1001", "2002"))


def case_reuses_60s_users_me_cache_and_ignores_1800s_key():
    _clear(("1001", "2002"))
    try:
        relay_cache.put("users_me", "1001", ("users_me",), {"id": 1001, "upload": {"geoUploadArgs": dict(GEO_A)}}, 60.0)
        relay_cache.put(
            "users_me", "2002", ("users_me", "max_age", 1800),
            {"id": 2002, "upload": {"geoUploadArgs": {"preset": "stale_1800"}}}, 1800.0,
        )
        calls: list[str] = []
        c1 = _make_client("1001", GEO_A, calls)
        c2 = _make_client("2002", GEO_B, calls)

        assert c1._upload_args() == GEO_A
        assert c2._upload_args() == GEO_B
        assert calls == ["2002"], f"expected 0 calls for 60s key and 1 call ignoring 1800s key, got {calls}"
    finally:
        _clear(("1001", "2002"))


def case_never_caches_hardcoded_fallback_args():
    _clear(("1001",))
    try:
        calls: list[str] = []
        c = _make_client("1001", None, calls)
        got1 = c._upload_args()
        got2 = c._upload_args()
        assert got1["preset"] == "of_beta" and got2["preset"] == "of_beta"
        assert calls == ["1001", "1001"], f"fallback args must not be cached, got {calls}"
        assert relay_cache.peek_fresh("upload_args", "1001", ("geo",)) is None
    finally:
        _clear(("1001",))


def case_claim_4xx_invalidates_cached_upload_args():
    _clear(("1001",))
    try:
        calls: list[str] = []
        c = _make_client("1001", GEO_A, calls)
        attempts = [0]

        def _convert(**_kw):
            attempts[0] += 1
            if attempts[0] == 2:
                raise of_client.OFAPIError(
                    "convert register failed: 403 stale token",
                    response=SimpleNamespace(status_code=403),
                )
            return {"processId": f"p{attempts[0]}", "host": "h"}

        c.convert_register = _convert

        r1 = c._claim_uploaded(upload_key="upload/1001/1/a.jpg", etag="e1", filename="a.jpg")
        assert r1["ready"] and calls == ["1001"]

        r2 = c._claim_uploaded(upload_key="upload/1001/2/b.jpg", etag="e2", filename="b.jpg")
        assert not r2["ready"]
        assert relay_cache.peek_fresh("upload_args", "1001", ("geo",)) is None

        r3 = c._claim_uploaded(upload_key="upload/1001/3/c.jpg", etag="e3", filename="c.jpg")
        assert r3["ready"] and calls == ["1001", "1001"], f"expected re-fetch after 4xx, got {calls}"
    finally:
        _clear(("1001",))


def case_claim_4xx_invalidates_warm_users_me_source_too():
    _clear(("1001",))
    try:
        relay_cache.put(
            "users_me", "1001", ("users_me",),
            {"id": 1001, "upload": {"geoUploadArgs": {"preset": "bad_from_me"}}}, 60.0,
        )
        calls: list[str] = []
        c = _make_client("1001", GEO_A, calls)
        seen_presets: list[str] = []

        def _convert(**kw):
            preset = (kw.get("upload_args") or {}).get("preset")
            seen_presets.append(preset)
            if preset == "bad_from_me":
                raise of_client.OFAPIError(
                    "convert register failed: 403 stale",
                    response=SimpleNamespace(status_code=403),
                )
            return {"processId": "p_ok", "host": "h"}

        c.convert_register = _convert
        r1 = c._claim_uploaded(upload_key="upload/1001/1/x.jpg", etag="e1", filename="x.jpg")
        assert not r1["ready"]
        assert relay_cache.peek_fresh("users_me", "1001", ("users_me",)) is None
        relay_cache.put("users_me", "1001", ("users_me",), {"id": 1001, "upload": {"geoUploadArgs": {"preset": "bad_from_me"}}}, 60.0)
        r2 = c._claim_uploaded(upload_key="upload/1001/2/x.jpg", etag="e2", filename="x.jpg")
        assert r2["ready"] and calls == ["1001"] and seen_presets == ["bad_from_me", "of_beta"]

        _clear(("1001",))
        c_race = _make_client("1001", GEO_A, calls)

        def _me_invalidated():
            relay_cache.invalidate("upload_args", "1001")
            return {"id": 1001, "upload": {"geoUploadArgs": {"preset": "bad_from_me"}}}

        c_race.me = _me_invalidated
        c_race._upload_args()
        assert relay_cache.peek_fresh("upload_args", "1001", ("geo",)) is None
    finally:
        _clear(("1001",))


def case_unscoped_client_calls_me_without_caching():
    calls: list[int] = []
    c = of_client.OFClient.__new__(of_client.OFClient)
    c.user_id = "4242"
    c.me = lambda: (calls.append(1), {"upload": {"geoUploadArgs": {"preset": f"p{len(calls)}"}}})[1]
    assert c._upload_args() == {"preset": "p1"}
    assert c._upload_args() == {"preset": "p2"}
    assert len(calls) == 2


if __name__ == "__main__":
    for fn in (
        case_repeated_uploads_cache_geo_upload_args_per_account,
        case_reuses_60s_users_me_cache_and_ignores_1800s_key,
        case_never_caches_hardcoded_fallback_args,
        case_claim_4xx_invalidates_cached_upload_args,
        case_claim_4xx_invalidates_warm_users_me_source_too,
        case_unscoped_client_calls_me_without_caching,
    ):
        fn()
        print(f"PASS {fn.__name__}")
