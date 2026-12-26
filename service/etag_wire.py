from __future__ import annotations

import gzip
import hashlib
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import Response
from js_safe_json import js_safe_dumps

MAX_ETAG_BYTES = 2 * 1024 * 1024

ELIGIBLE_EXACT = frozenset({"/health"})
ELIGIBLE_PREFIXES = (
    "/api/of/",
    "/admin/accounts",
    "/admin/agency-notifications",
    "/admin/employees",
    "/admin/settings/",
    "/admin/messages/",
    "/admin/fans/",
    "/admin/vault-ai/",
    "/admin/vault/",
    "/admin/stats/",
    "/admin/saved-replies",
    "/admin/sensitive-words",
    "/admin/scripts",
    "/admin/automations",
    "/admin/chats/",
    "/admin/customs",
    "/admin/templates",
    "/admin/screens/",
    "/admin/split-inbox",
)
EXCLUDED_PREFIXES = (
    "/admin/stats/chat-export",
    "/admin/vault-ai/download",
)

_VARY_TOKENS = ("Cookie", "X-Account-Id", "X-Employee-Id")
_STRIP_ON_304 = frozenset({"content-length", "content-type", "content-encoding"})


def is_eligible_path(path: str) -> bool:
    if path in ELIGIBLE_EXACT:
        return True
    if any(path.startswith(p) for p in EXCLUDED_PREFIXES):
        return False
    return any(path.startswith(p) for p in ELIGIBLE_PREFIXES)


def weak_etag(body: bytes, encoding: str = "") -> str:
    h = hashlib.blake2b(digest_size=12)
    if encoding:
        h.update(encoding.lower().encode("ascii", "ignore"))
        h.update(b"\0")
    h.update(body)
    return f'W/"{h.hexdigest()}"'


def json_etag_sized(value: Any) -> tuple[str, int]:
    raw = js_safe_dumps(
        value,
        default=jsonable_encoder,
        ensure_ascii=False,
        allow_nan=False,
        indent=None,
        separators=(",", ":"),
    )
    return weak_etag(raw), len(raw)


def json_etag(value: Any) -> str:
    return json_etag_sized(value)[0]


def _strip_weak(tag: str) -> str:
    t = tag.strip()
    if len(t) >= 2 and t[:2] in ("W/", "w/"):
        return t[2:]
    return t


def if_none_match_hits(header: str | None, etag: str) -> bool:
    if not header:
        return False
    target = _strip_weak(etag)
    for part in header.split(","):
        tok = part.strip()
        if not tok:
            continue
        if tok == "*" or _strip_weak(tok) == target:
            return True
    return False


def merge_vary(existing: str | None) -> str:
    tokens: list[str] = []
    seen: set[str] = set()
    for src in (existing or "").split(","):
        tok = src.strip()
        if tok and tok.lower() not in seen:
            seen.add(tok.lower())
            tokens.append(tok)
    for tok in _VARY_TOKENS:
        if tok.lower() not in seen:
            seen.add(tok.lower())
            tokens.append(tok)
    return ", ".join(tokens)


def _response_headers_list(response: Any) -> list[tuple[str, str]]:
    if hasattr(response, "raw_headers"):
        return [(k.decode("latin-1"), v.decode("latin-1")) for k, v in response.raw_headers]
    return list(response.headers.items())


async def apply_json_etag(request: Request, response: Any) -> Any:
    if request.method != "GET" or response.status_code != 200:
        return response
    if not is_eligible_path(request.url.path):
        return response
    hdrs = response.headers
    ct = (hdrs.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ct != "application/json":
        return response
    if "set-cookie" in hdrs or "content-disposition" in hdrs:
        return response
    preset = hdrs.get("etag")
    if preset:
        vary = merge_vary(hdrs.get("vary"))
        if if_none_match_hits(request.headers.get("if-none-match"), preset):
            out_304 = Response(status_code=304)
            for k, v in _response_headers_list(response):
                kl = k.lower()
                if kl in _STRIP_ON_304 or kl in ("vary", "etag"):
                    continue
                out_304.headers.append(k, v)
            out_304.headers["etag"] = preset
            out_304.headers["vary"] = vary
            return out_304
        response.headers["vary"] = vary
        return response
    if "cache-control" in hdrs:
        return response
    cl_raw = hdrs.get("content-length")
    if cl_raw is None:
        return response
    try:
        cl = int(cl_raw)
    except ValueError:
        return response
    if cl < 0 or cl > MAX_ETAG_BYTES:
        return response

    body_iter = getattr(response, "body_iterator", None)
    if body_iter is not None:
        chunks: list[bytes] = []
        size = 0
        async for chunk in body_iter:
            b = chunk if isinstance(chunk, bytes) else bytes(chunk)
            size += len(b)
            chunks.append(b)
        body = b"".join(chunks)
    else:
        raw_body = getattr(response, "body", b"")
        body = raw_body if isinstance(raw_body, bytes) else bytes(raw_body)

    encoding = (hdrs.get("content-encoding") or "").strip().lower()
    if encoding == "gzip":
        try:
            etag = weak_etag(gzip.decompress(body))
        except (OSError, EOFError):
            etag = weak_etag(body, encoding=encoding)
    else:
        etag = weak_etag(body, encoding=encoding)
    vary = merge_vary(hdrs.get("vary"))
    orig_items = _response_headers_list(response)

    if if_none_match_hits(request.headers.get("if-none-match"), etag):
        out_304 = Response(status_code=304)
        for k, v in orig_items:
            kl = k.lower()
            if kl in _STRIP_ON_304 or kl in ("vary", "etag"):
                continue
            out_304.headers.append(k, v)
        out_304.headers["etag"] = etag
        out_304.headers["vary"] = vary
        return out_304

    out_200 = Response(content=body, status_code=200)
    out_200.headers.raw[:] = []
    for k, v in orig_items:
        kl = k.lower()
        if kl in ("vary", "etag", "content-length"):
            continue
        out_200.headers.append(k, v)
    out_200.headers["content-length"] = str(len(body))
    out_200.headers["etag"] = etag
    out_200.headers["vary"] = vary
    return out_200
