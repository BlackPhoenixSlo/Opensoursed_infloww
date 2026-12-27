from __future__ import annotations

import hashlib
from typing import Any

from fastapi.encoders import jsonable_encoder
from js_safe_json import js_safe_dumps
from starlette.datastructures import Headers, MutableHeaders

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

_VARY = "Cookie, X-Account-Id, X-Employee-Id"


def is_eligible_path(path: str) -> bool:
    return path == "/health" or (path.startswith(ELIGIBLE_PREFIXES) and not path.startswith(EXCLUDED_PREFIXES))


def weak_etag(body: bytes) -> str:
    return f'W/"{hashlib.blake2b(body, digest_size=12).hexdigest()}"'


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


def _bare(tag: str) -> str:
    tag = tag.strip()
    return tag[2:] if tag[:2] in ("W/", "w/") else tag


def if_none_match_hits(header: str | None, etag: str) -> bool:
    tags = filter(None, map(str.strip, (header or "").split(",")))
    return any(tag == "*" or _bare(tag) == _bare(etag) for tag in tags)


def _tag(start: dict, body: bytes) -> str | None:
    headers = MutableHeaders(raw=start["headers"])
    if (headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json"
            or "set-cookie" in headers or "content-disposition" in headers or "content-encoding" in headers):
        return None
    if not headers.get("etag"):
        if "cache-control" in headers:
            return None
        headers["etag"] = weak_etag(body)
    headers.add_vary_header(_VARY)
    return headers["etag"]


class JsonEtag:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "GET" or not is_eligible_path(scope["path"]):
            return await self.app(scope, receive, send)
        start = None

        async def tag(msg):
            nonlocal start
            if msg["type"] == "http.response.start" and msg["status"] == 200:
                start = {**msg, "headers": list(msg["headers"])}
                return
            if start is not None:
                first, start = start, None
                whole = msg["type"] == "http.response.body" and not msg.get("more_body")
                if (whole and (etag := _tag(first, msg.get("body", b"")))
                        and if_none_match_hits(Headers(scope=scope).get("if-none-match"), etag)):
                    kept = [(k, v) for k, v in first["headers"] if k.lower() not in (b"content-length", b"content-type")]
                    first, msg = {**first, "status": 304, "headers": kept}, {**msg, "body": b""}
                await send(first)
            await send(msg)
        await self.app(scope, receive, tag)
