from __future__ import annotations

import hashlib
import re
import secrets
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import fake_fanvue_base

if TYPE_CHECKING:
    from fake_fanvue import _Creator
    from fake_fanvue_base import _Response

UPLOAD_MAX = 1610612736
UPLOAD_TYPES = {"image", "video", "audio", "document"}
SIGNED_HOST = "uploads.fanvue.test"
_ROUTE = re.compile(r"/v1/creators/([0-9a-f-]{36})(/.*)")
_UPLOAD = re.compile(r"/media/uploads(?:/([^/]+)(?:/parts/(\d+)/url)?)?")
_FOLDER = re.compile(r"/vault/folders(?:/([^/]+)(/media(?:/([0-9a-f-]{36}))?)?)?")
_POST = re.compile(r"/posts(?:/([0-9a-f-]{36}))?")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


class FakeVaultMixin:
    upload_part_size = 5 * 1024 * 1024
    upload_status = "ready"
    upload_ready_after = 0

    uploads: dict[str, dict]
    _ripening: dict[str, int]

    def _ripen(self, c: _Creator, uuid: str) -> None:
        if uuid not in self._ripening:
            return
        self._ripening[uuid] -= 1
        if self._ripening[uuid] <= 0:
            del self._ripening[uuid]
            next(v for v in c.vault if v["uuid"] == uuid)["status"] = "ready"

    def _creator_route(self, c: _Creator, method: str, path: str, body: Any,
                       query: dict[str, Any] | None = None) -> _Response:
        m = _ROUTE.fullmatch(path)
        if m is None or m[1] != c.uuid:
            return fake_fanvue_base._Response(403, {"error": "forbidden"})
        rest, body = m[2], body if isinstance(body, dict) else {}
        if (method, rest) == ("GET", "/posts"):
            return self._posts_page(c, query or {})
        if rest == "/promotions" and method in ("GET", "POST"):
            return self._promos_route(c, method, path, body)
        if (method, rest) == ("GET", "/account"):
            return fake_fanvue_base._Response(200, self._account(c))
        if (method, rest) == ("GET", "/chats/automated-messages"):
            return self._automated(c)
        if u := _UPLOAD.fullmatch(rest):
            return self._upload_route(c, method, path, u, body)
        if f := _FOLDER.fullmatch(rest):
            return self._folder_route(c, method, path, f, body)
        if (p := _POST.fullmatch(rest)) and (method, bool(p[1])) == ("GET", True):
            hit = next((x for x in c.posts if x["uuid"] == p[1]), None)
            return fake_fanvue_base._Response(*((200, hit) if hit else (404, {"error": "not_found"})))
        if p and (method, bool(p[1])) in (("POST", False), ("DELETE", True)):
            return self._post_route(c, p[1], body)
        return self._unmodelled(method, path)

    def _upload_route(self, c: _Creator, method: str, path: str, m: re.Match, body: dict) -> _Response:
        if (method, m[1]) == ("POST", None):
            size = body.get("sizeBytes")
            if (body.get("mediaType") not in UPLOAD_TYPES or not body.get("name") or not body.get("filename")
                    or type(size) is not int or not 0 < size <= UPLOAD_MAX):
                return fake_fanvue_base._Response(400, {"error": "validation_failed"})
            upload, total = secrets.token_hex(8), -(-size // self.upload_part_size)
            self.uploads[upload] = {"creator": c.uuid, "mediaUuid": str(uuid4()), "body": body, "parts": {},
                                    "done": False}
            return fake_fanvue_base._Response(200, {"mediaUuid": self.uploads[upload]["mediaUuid"], "uploadId": upload,
                                   "partSize": self.upload_part_size, "maxParts": 10000, "totalParts": total})
        up = self.uploads.get(m[1] or "")
        if up is None or up["creator"] != c.uuid or up["done"]:
            return fake_fanvue_base._Response(404, {"error": "not_found"})
        if method == "GET" and m[2]:
            url = f"https://{SIGNED_HOST}/{m[1]}/{m[2]}?X-Amz-Signature=fake"
            return fake_fanvue_base._Response(200, raw=url.encode(), headers={"Content-Type": "text/plain"})
        if method == "PATCH" and not m[2]:
            return self._complete(c, up, body)
        return self._unmodelled(method, path)

    def _complete(self, c: _Creator, up: dict, body: dict) -> _Response:
        sent = {p.get("PartNumber"): p.get("ETag") for p in body.get("parts") or [] if isinstance(p, dict)}
        if not up["parts"] or sent != {n: etag for n, (etag, _) in up["parts"].items()}:
            return fake_fanvue_base._Response(400, {"error": "validation_failed"})
        up["done"] = True
        meta = up["body"]
        status = "processing" if self.upload_ready_after else self.upload_status
        if self.upload_ready_after:
            self._ripening[up["mediaUuid"]] = self.upload_ready_after
        self.add_vault_media(c.uuid, up["mediaUuid"], _now(), media_type=meta["mediaType"], status=status,
                             name=meta["filename"])
        return fake_fanvue_base._Response(200, {"status": status})

    def _signed_put(self, url: str, *, data: bytes, **_kw: Any) -> _Response:
        parts = urlsplit(url)
        self.calls.append(("PUT", parts.path, None, {}))
        self.requests.append({"method": "PUT", "host": parts.hostname, "path": parts.path, "headers": {},
                              "query": {}, "body": data})
        m = re.fullmatch(r"/([^/]+)/(\d+)", parts.path)
        up = self.uploads.get(m[1]) if m and parts.hostname == SIGNED_HOST else None
        if up is None or up["done"]:
            return fake_fanvue_base._Response(403, raw=b"")
        if (failed := self.take_fail(f"part:{m[2]}", any_path=False)) is not None:
            return failed
        etag = f'"{hashlib.md5(data).hexdigest()}"'
        up["parts"][int(m[2])] = (etag, bytes(data))
        return fake_fanvue_base._Response(200, raw=b"", headers={"ETag": etag})

    def _folder_route(self, c: _Creator, method: str, path: str, m: re.Match, body: dict) -> _Response:
        name = body.get("name")
        bad = not isinstance(name, str) or not 1 <= len(name) <= 255
        if (method, m[1]) == ("POST", None):
            if bad or name in c.folders:
                return fake_fanvue_base._Response(400 if bad else 409, {"error": "validation_failed" if bad else "conflict"})
            self.add_vault_folder(c.uuid, name, _now())
            return fake_fanvue_base._Response(201, {"name": name, "createdAt": c.folders[name]["createdAt"], "mediaCount": 0})
        folder = c.folders.get(unquote(m[1] or ""))
        if folder is None or (m[3] and m[3] not in folder["media"]):
            return fake_fanvue_base._Response(404, {"error": "not_found"})
        if (method, m[2]) == ("PATCH", None):
            if bad or (name in c.folders and name != folder["name"]):
                return fake_fanvue_base._Response(400 if bad else 409, {"error": "validation_failed" if bad else "conflict"})
            del c.folders[folder["name"]]
            c.folders[name] = {**folder, "name": name}
            return fake_fanvue_base._Response(204)
        if (method, m[2]) == ("DELETE", None):
            del c.folders[folder["name"]]
            return fake_fanvue_base._Response(204)
        if (method, bool(m[2]), bool(m[3])) == ("POST", True, False):
            uuids = body.get("mediaUuids")
            vault = {v["uuid"] for v in c.vault}
            if not isinstance(uuids, list) or not 1 <= len(uuids) <= 100 or not set(uuids) <= vault:
                return fake_fanvue_base._Response(400, {"error": "validation_failed"})
            added = [u for u in dict.fromkeys(uuids) if u not in folder["media"]]
            folder["media"] += added
            return fake_fanvue_base._Response(201, {"addedCount": len(added)})
        if method == "DELETE" and m[3]:
            folder["media"].remove(m[3])
            return fake_fanvue_base._Response(204)
        return self._unmodelled(method, path)

    def _posts_page(self, c: _Creator, q: dict[str, Any]) -> _Response:
        start, end = (_at(q[k]) if q.get(k) else None for k in ("startDate", "endDate"))
        rows = [p for p in c.posts if (q.get("includeUnpublished", "true") == "true" or p["publishedAt"])
                and (start is None or _at(p["createdAt"]) >= start) and (end is None or _at(p["createdAt"]) < end)]
        return self._cursor_page(rows, fake_fanvue_base.q_size(q), q, key=lambda r: (
            r["isPinned"], r["publishedAt"] or r["publishAt"] or r["createdAt"]), total=True)

    def _post_route(self, c: _Creator, uuid: str | None, body: dict) -> _Response:
        if uuid is not None:
            hit = next((p for p in c.posts if p["uuid"] == uuid), None)
            if hit is None:
                return fake_fanvue_base._Response(404, {"error": "not_found"})
            c.posts.remove(hit)
            return fake_fanvue_base._Response(204)
        text, media, price = body.get("text"), body.get("mediaUuids") or [], body.get("price")
        if (not isinstance(text, str) or len(text) > 5000 or (price is not None and (price < 300 or not media))
                or not set(media) <= {v["uuid"] for v in c.vault}):
            return fake_fanvue_base._Response(400, {"error": "validation_failed"})
        self.add_post(c.uuid, uuid := str(uuid4()), _now(), text=text, published_at=_now(), price_cents=price)
        c.posts[-1].update(mediaUuids=list(media), mediaPreviewUuid=body.get("mediaPreviewUuid"),
                           audience=body.get("audience", "subscribers"))
        return fake_fanvue_base._Response(201, {k: c.posts[-1][k] for k in ("uuid", "createdAt", "text", "price", "audience")})
