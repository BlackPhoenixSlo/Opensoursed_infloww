from __future__ import annotations

import re
from typing import Any

KEEP = 4
_MASKED = re.compile(r"^.{0,4}\*\*\*$")
_COOKIE_HEADER = re.compile(r"(?i)((?:set-)?cookie[\"']?\s*:\s*)(\"(?:\\.|[^\"\\\r\n])*\"|'(?:\\.|[^'\\\r\n])*'|[^\r\n]+)")
_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)([^\s\"',;]+)"),
    re.compile(r"(?i)((?<![A-Za-z0-9_/-])[\"']?(?:privacy_jwt|access_token|refresh_token|id_token|token|jwt)[\"']?"
               r"\s*[=:]\s*[\"']?)([^\s\"',;&}]+)"),
    re.compile(r"()((?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{6,}(?:\.[A-Za-z0-9_-]*)+)"),
)


def mask(value: Any) -> str:
    s = "" if value is None else str(value)
    return f"{s[:KEEP]}***" if s else ""


def _keep_or_mask(v: str) -> str:
    return v if _MASKED.match(v) else mask(v.strip("\"'\\"))


def _sub(m: re.Match) -> str:
    return m.group(1) + _keep_or_mask(m.group(2))


def _pairs(header: str) -> str:
    out = []
    for seg in header.split(";"):
        name, eq, value = seg.partition("=")
        if eq:
            out.append(f"{name}={_keep_or_mask(value.strip())}" if value.strip() else seg)
        else:
            lead = seg[: len(seg) - len(seg.lstrip())]
            out.append(lead + _keep_or_mask(seg.strip()) if seg.strip() else seg)
    return ";".join(out)


def _cookies(m: re.Match) -> str:
    v = m.group(2)
    if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0]:
        return m.group(1) + v[0] + _pairs(v[1:-1]) + v[0]
    return m.group(1) + _pairs(v)


def mask_text(text: Any) -> str:
    s = _COOKIE_HEADER.sub(_cookies, "" if text is None else str(text))
    for pat in _PATTERNS:
        s = pat.sub(_sub, s)
    return s


_TOKEN_KEYS = {"privacy_jwt", "access_token", "refresh_token", "id_token", "token", "jwt", "authorization"}
_COOKIE_KEYS = {"cookie", "set-cookie"}


def _by_key(key: Any, value: Any) -> Any:
    k = str(key).lower()
    if isinstance(value, str) and k in _COOKIE_KEYS:
        return _pairs(value)
    if isinstance(value, str) and k in _TOKEN_KEYS and value:
        return _keep_or_mask(value)
    return mask_data(value)


def mask_data(obj: Any) -> Any:
    if isinstance(obj, str):
        return mask_text(obj)
    if isinstance(obj, dict):
        return {k: _by_key(k, v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mask_data(v) for v in obj]
    return obj
