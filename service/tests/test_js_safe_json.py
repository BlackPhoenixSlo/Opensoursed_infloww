#!/usr/bin/env python3
import _harness  # noqa: F401

_harness.bootstrap()

import datetime  # noqa: E402
import decimal  # noqa: E402
import enum  # noqa: E402
import json  # noqa: E402
from unittest.mock import patch  # noqa: E402

import etag_wire  # noqa: E402
import events_wire  # noqa: E402
import js_safe_json  # noqa: E402
import server  # noqa: E402
from fastapi.encoders import jsonable_encoder  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

client = _harness.make_client()


BIG = 900539700124344321


class Color(str, enum.Enum):
    RED = "red"


class Fan(int, enum.Enum):
    WHALE = BIG


class Sale(BaseModel):
    fan_id: int


def case_js_safe_ints_unit():
    assert js_safe_json.js_safe_ints(0) == 0 and isinstance(js_safe_json.js_safe_ints(0), int)
    assert js_safe_json.js_safe_ints(1) == 1 and isinstance(js_safe_json.js_safe_ints(1), int)
    top = (1 << 53) - 1
    assert js_safe_json.js_safe_ints(top) == top and isinstance(js_safe_json.js_safe_ints(top), int)
    assert js_safe_json.js_safe_ints(-top) == -top and isinstance(js_safe_json.js_safe_ints(-top), int)
    assert js_safe_json.js_safe_ints(top + 1) == str(top + 1)
    assert js_safe_json.js_safe_ints(-(top + 1)) == str(-(top + 1))
    assert js_safe_json.js_safe_ints(900539700124344321) == "900539700124344321"
    assert js_safe_json.js_safe_ints(True) is True
    assert js_safe_json.js_safe_ints(False) is False
    assert js_safe_json.js_safe_ints(3.14) == 3.14
    assert js_safe_json.js_safe_ints("hello") == "hello"
    safe_dict = {"a": 1, "b": [2, 3], "c": (4, 5)}
    assert js_safe_json.js_safe_ints(safe_dict) is safe_dict
    nested = {"fan_id": 900539700124344321, "items": [{"id": 900539700124344401}, 7], "pair": (900539700124344402, 1)}
    assert js_safe_json.js_safe_ints(nested) == {
        "fan_id": "900539700124344321",
        "items": [{"id": "900539700124344401"}, 7],
        "pair": ("900539700124344402", 1),
    }


def case_dumps_bytes_match_the_full_walk():
    big = 900539700124344321
    kw = {"ensure_ascii": False, "allow_nan": False, "indent": None, "separators": (",", ":")}
    payloads = {
        "no_big": {"id": 123456789, "ms": 1766000000000, "name": "Ánna", "xs": [1, 2.5, None]},
        "nested_big": {"chats": [{"withUser": {"id": 7}}, {"withUser": {"id": big}, "ids": [1, big]}]},
        "negative_big": [{"v": -big}, -((1 << 53) - 1)],
        "bool_true": {"ok": True, "n": [False, big]},
        "false_positive": {"s": "1234567890123456", "f": 1234567890123456.5, "u": "x/9007199254740993.jpg"},
        "placeholder_ids": {"mass": 5000000000000123, "tip": 6000000000000001, "edge": [(1 << 53) - 1, -((1 << 53) - 1)]},
        "edge_big": [1 << 53, 12345678901234567, "a", 5000000000000123],
    }
    for name, x in payloads.items():
        want = json.dumps(js_safe_json.js_safe_ints(x), **kw).encode("utf-8")
        assert js_safe_json.js_safe_dumps(x, **kw) == want, name
        assert js_safe_json.JsSafeJSONResponse(x).body == JSONResponse(js_safe_json.js_safe_ints(x)).body, name
    assert b'"id":"900539700124344321"' in js_safe_json.JsSafeJSONResponse(payloads["nested_big"]).body
    assert b'"v":"-900539700124344321"' in js_safe_json.JsSafeJSONResponse(payloads["negative_big"]).body
    assert b'"ok":true' in js_safe_json.JsSafeJSONResponse(payloads["bool_true"]).body
    assert not js_safe_json._may_hold_unsafe_int(json.dumps(payloads["placeholder_ids"]).encode())
    assert js_safe_json._may_hold_unsafe_int(b"[9007199254740992]")
    assert js_safe_json._may_hold_unsafe_int(b'{"a":5000000000000123,"b":-9007199254740993}')
    assert js_safe_json._may_hold_unsafe_int(b"[12345678901234567]")
    assert b'["9007199254740992","12345678901234567","a",5000000000000123]' == js_safe_json.JsSafeJSONResponse(payloads["edge_big"]).body
    assert etag_wire.json_etag(payloads["nested_big"]) == etag_wire.weak_etag(
        js_safe_json.JsSafeJSONResponse(payloads["nested_big"]).body)


def case_js_safe_ints_copies_only_changed_containers():
    safe = [1, {"a": 2}]
    assert js_safe_json.js_safe_ints(safe) is safe
    inner = {"a": 1}
    mixed = [inner, 900539700124344321, 3]
    out = js_safe_json.js_safe_ints(mixed)
    assert out == [inner, "900539700124344321", 3] and out is not mixed and out[0] is inner
    assert mixed == [inner, 900539700124344321, 3]
    d = {"a": 1, "b": 900539700124344321, "c": 2}
    assert list(js_safe_json.js_safe_ints(d).items()) == [("a", 1), ("b", "900539700124344321"), ("c", 2)]
    assert d["b"] == 900539700124344321


def case_http_response_and_etag_match():
    r_reg = client.post("/auth/register", json={"username": "js_safe_owner", "password": "test-password-123"})
    assert r_reg.status_code < 300, r_reg.text

    payload = {
        "fan_id": 900539700124344321,
        "safe": 42,
        "ok": True,
        "nested": [{"message_id": 900539700124344401}],
    }

    @server.app.get("/admin/accounts/__js_safe_test")
    def _js_safe_test():
        return payload

    r = client.get("/admin/accounts/__js_safe_test")
    assert r.status_code == 200, r.text
    assert r.json() == {
        "fan_id": "900539700124344321",
        "safe": 42,
        "ok": True,
        "nested": [{"message_id": "900539700124344401"}],
    }, r.text
    want_etag, _ = etag_wire.json_etag_sized(payload)
    assert r.headers.get("etag") == want_etag, (r.headers.get("etag"), want_etag)


def case_a_tag_walks_plain_json_once_and_still_encodes_rich_values():
    rich = {"at": datetime.datetime(2026, 12, 26), "ids": {7}, "price": decimal.Decimal("4.5"), 3: Color.RED, "t": (1, None)}
    plain = {"answers": [{"body": {"id": 900539700124344321, "text": "é"}}] * 50}
    want = {id(v): etag_wire.weak_etag(js_safe_json.JsSafeJSONResponse(jsonable_encoder(v)).body) for v in (rich, plain)}
    with patch.object(etag_wire, "jsonable_encoder", wraps=jsonable_encoder) as walk:
        assert etag_wire.json_etag(plain) == want[id(plain)] and walk.call_count == 0, walk.call_count
        assert etag_wire.json_etag(rich) == want[id(rich)]


def case_big_ints_inside_rich_values_hash_as_the_body_sent():
    for name, rich in {"set": {BIG}, "model": Sale(fan_id=BIG), "int enum": Fan.WHALE, "decimal": decimal.Decimal(BIG)}.items():
        value = {"id": BIG, "rich": rich}
        body = js_safe_json.JsSafeJSONResponse(jsonable_encoder(value)).body
        assert body.count(b'"900539700124344321"') == 2, (name, body)
        assert etag_wire.json_etag(value) == etag_wire.weak_etag(body), name


def case_events_wire_encodes_big_ints_as_strings():
    raw = events_wire.frame_json({"x": {"fan_id": 900539700124344321, "n": 3}}, "x")
    assert '"fan_id":"900539700124344321"' in raw, raw
    assert '"n":3' in raw, raw


_harness.run()
