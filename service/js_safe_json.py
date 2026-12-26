from __future__ import annotations

import json
from typing import Any

from fastapi.responses import JSONResponse

JS_MAX_SAFE_INT = (1 << 53) - 1
_DIGIT_MASK = bytes(0x30 if 0x30 <= c <= 0x39 else 0x2E for c in range(256))
_SIXTEEN_DIGITS = b"0" * 16
_MAX_SAFE_DIGITS = str(JS_MAX_SAFE_INT).encode()


def js_safe_ints(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return str(int(value)) if abs(value) > JS_MAX_SAFE_INT else value
    if isinstance(value, dict):
        out: dict[Any, Any] | None = None
        for k, v in value.items():
            nv = js_safe_ints(v)
            if nv is not v:
                if out is None:
                    out = dict(value)
                out[k] = nv
        return value if out is None else out
    if isinstance(value, list):
        out_list: list[Any] | None = None
        for i, v in enumerate(value):
            nv = js_safe_ints(v)
            if nv is not v:
                if out_list is None:
                    out_list = list(value)
                out_list[i] = nv
        return value if out_list is None else out_list
    if isinstance(value, tuple):
        items = tuple(js_safe_ints(v) for v in value)
        return items if any(a is not b for a, b in zip(items, value)) else value
    return value


def _may_hold_unsafe_int(raw: bytes) -> bool:
    masked = raw.translate(_DIGIT_MASK)
    i = masked.find(_SIXTEEN_DIGITS)
    while i != -1:
        end = i + 16
        while end < len(masked) and masked[end] == 0x30:
            end += 1
        if end - i > 16 or raw[i:end] > _MAX_SAFE_DIGITS:
            return True
        i = masked.find(_SIXTEEN_DIGITS, end)
    return False


def js_safe_dumps(value: Any, **kwargs: Any) -> bytes:
    raw = json.dumps(value, **kwargs).encode("utf-8")
    if not _may_hold_unsafe_int(raw):
        return raw
    if encode := kwargs.get("default"):
        kwargs["default"] = lambda rich: js_safe_ints(encode(rich))
    return json.dumps(js_safe_ints(value), **kwargs).encode("utf-8")


class JsSafeJSONResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return js_safe_dumps(content, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":"))
