from __future__ import annotations

import functools
import logging
import mimetypes
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

import fanvue_ids
from fanvue_client import (P3, FanvueAPIError, FanvueBlocked, FanvueRateLimited, FanvueUnreachable, FanvueUnsupported,
                           FanvueUnwanted, media_status)
import relay_shim
from send_tripwire import leave

log = logging.getLogger("of-relay.fanvue.vault")

CREATOR = "/v1/creators/{creator}"
UPLOADS = f"{CREATOR}/media/uploads"
UPLOAD = f"{UPLOADS}/{{upload_id}}"
PART_URL = f"{UPLOAD}/parts/{{part}}/url"
FOLDERS = f"{CREATOR}/vault/folders"
FOLDER = f"{FOLDERS}/{{name}}"
FOLDER_MEDIA = f"{FOLDER}/media"
FOLDER_MEDIA_ONE = f"{FOLDER_MEDIA}/{{media}}"
MEDIA = "/v1/media/{uuid}"
POSTS = f"{CREATOR}/posts"
POST = f"{POSTS}/{{post}}"
FOLDER_ADD_MAX = 100
PUT_TIMEOUT_S = 300
PART_RETRIES = 3
POLL_WAIT_MAX_S = 8.0
_MEDIA_TYPES = ("image", "video", "audio")
POSTS_WHY = "Fanvue wall posts stay refused until ADR-0069 grades them"
WALL_PAGE_MAX = 50
WALL_MARK = "fv:"
_OTHER_WALL = "only the Creator's own wall has a Fanvue API endpoint; web route barred by API policy §5.1.10"
_folder_locks: dict[str, threading.RLock] = {}
_folder_locks_guard = threading.Lock()


def folder_lock(account: str) -> threading.RLock:
    with _folder_locks_guard:
        return _folder_locks.setdefault(str(account), threading.RLock())


def _folder_write(fn: Any) -> Any:
    @functools.wraps(fn)
    def locked(self: Any, *args: Any, **kw: Any) -> Any:
        with folder_lock(self._account_id):
            return fn(self, *args, **kw)
    return locked


class VaultMixin:
    UNBUILT_FIELDS = {"create_post": ("posted_at", "save_for_later")}

    def _own(self, path: str, method: str = "GET", **kw: Any) -> Any:
        params = {"creator": self._account_id, **kw.pop("path_params", {})}
        return self._request(method, path, path_params=params, **kw)

    def _folder(self, list_id: str | int) -> str:
        with folder_lock(self._account_id):
            return fanvue_ids.to_uuid(self._account_id, "vault_folder", int(list_id))

    def _media_uuids(self, media_ids: Any) -> list[str]:
        return [fanvue_ids.to_uuid(self._account_id, "media", int(m)) for m in media_ids or []]

    def upload_media(self, file_path: Any, *, content_type: str | None = None, thumb_size: Any = None,
                     poll_timeout_s: float = 120.0, poll_interval_s: float = 1.0, **_ignored: Any) -> dict:
        if thumb_size is not None:
            raise FanvueUnsupported("update_profile", "a Fanvue profile image is not a vault upload")
        path = Path(str(file_path))
        size = path.stat().st_size
        ct = content_type or mimetypes.guess_type(path.name)[0] or ""
        kind = next((k for k in _MEDIA_TYPES if ct.startswith(f"{k}/")), None)
        if kind is None:
            raise FanvueUnsupported("document_upload", "Fanvue documents are not OF vault media")
        made = self._own(UPLOADS, "POST", json={"name": path.name, "filename": path.name, "mediaType": kind,
                                                 "sizeBytes": size})
        upload, part_size = made["uploadId"], int(made["partSize"])
        parts = []
        with path.open("rb") as fh:
            for n in range(1, max(1, -(-size // part_size)) + 1):
                parts.append({"PartNumber": n, "ETag": self._put_part(upload, n, fh.read(part_size))})
        status = self._own(UPLOAD, "PATCH", path_params={"upload_id": upload}, json={"parts": parts}).get("status")
        uuid = made["mediaUuid"]
        status = self._await_ready(uuid, status, poll_timeout_s, poll_interval_s)
        if status != "ready":
            raise self._tag(FanvueAPIError("GET", MEDIA, None, f"upload_{media_status(status)}"))
        alias = fanvue_ids.to_alias(self._account_id, "media", uuid)
        return {"ready": True, "vault_id": alias, "media_id": alias, "id": alias, "send_with": [alias],
                "deduped": False, "upload_id": upload, "filename": path.name, "size": size,
                "media": self.vault_media_by_id(alias)}

    def _await_ready(self, uuid: str, status: Any, timeout_s: float, interval_s: float) -> Any:
        clock = self.api.clock
        deadline, wait = clock() + timeout_s, interval_s
        while status not in ("ready", "error") and (left := deadline - clock()) > 0:
            self.api.sleep(min(wait, left))
            wait = min(wait * 2, POLL_WAIT_MAX_S)
            try:
                status = self._request("GET", MEDIA, path_params={"uuid": uuid}, prio=P3,
                                       deadline=deadline).get("status")
            except FanvueUnwanted:
                break
            except (FanvueRateLimited, FanvueUnreachable) as e:
                if e.code != "admission" and clock() < deadline:
                    raise
                break
        return status

    def _put_part(self, upload: str, n: int, chunk: bytes) -> str:
        url: str | None = None
        err: FanvueAPIError | None = None
        for attempt in range(PART_RETRIES + 1):
            if attempt:
                self.api.sleep(2.0 ** (attempt - 1))
            url = url or self._own(PART_URL, path_params={"upload_id": upload, "part": n}, plain=True)
            try:
                put = leave(lambda: self.http.put(url, data=chunk, timeout=PUT_TIMEOUT_S))
            except (requests.Timeout, requests.ConnectionError) as e:
                err = FanvueUnreachable("PUT", "signed_upload_part", None, "fanvue_unreachable")
                err.__cause__ = e
                continue
            if put.status_code < 300 and (etag := put.headers.get("ETag")):
                return etag
            err = FanvueAPIError("PUT", "signed_upload_part", put.status_code, "upload_part_failed")
            if put.status_code == 403:
                url = None
            elif put.status_code < 500:
                break
        raise self._tag(err)

    @_folder_write
    def create_vault_list(self, name: str) -> dict:
        made = self._own(FOLDERS, "POST", json={"name": name})
        name = made.get("name", name)
        return {"id": fanvue_ids.to_alias(self._account_id, "vault_folder", name), "name": name}

    @_folder_write
    def rename_vault_list(self, list_id: str | int, name: str) -> dict:
        old = self._folder(list_id)
        self._own(FOLDER, "PATCH", path_params={"name": old}, json={"name": name})
        return {"id": fanvue_ids.repoint(self._account_id, "vault_folder", old, name), "name": name}

    @_folder_write
    def delete_vault_list(self, list_id: str | int, clear_media: bool = False) -> dict:
        if clear_media:
            raise FanvueUnsupported("clear_media", "Fanvue folder delete keeps its media; vault media delete is not built")
        name = self._folder(list_id)
        self._own(FOLDER, "DELETE", path_params={"name": name})
        fanvue_ids.retire(self._account_id, "vault_folder", name)
        return {"success": True}

    @_folder_write
    def add_media_to_vault_list(self, list_id: str | int, media_ids: Any) -> dict:
        name, uuids = self._folder(list_id), self._media_uuids(media_ids)
        added = 0
        for i in range(0, len(uuids), FOLDER_ADD_MAX):
            got = self._own(FOLDER_MEDIA, "POST", path_params={"name": name},
                            json={"mediaUuids": uuids[i:i + FOLDER_ADD_MAX]})
            added += int(got.get("addedCount") or 0)
        return {"success": True, "added": added}

    @_folder_write
    def remove_media_from_vault_list(self, list_id: str | int, media_ids: Any) -> dict:
        name = self._folder(list_id)
        for uuid in self._media_uuids(media_ids):
            self._own(FOLDER_MEDIA_ONE, "DELETE", path_params={"name": name, "media": uuid})
        return {"success": True}

    def create_post(self, text: str = "", *, media_files: Any = None, price: Any = 0, previews: Any = None,
                    **fields: Any) -> dict:
        if unbuilt := next((f for f in self.UNBUILT_FIELDS["create_post"] if fields.get(f)), None):
            raise FanvueBlocked(unbuilt)
        body: dict[str, Any] = {"text": relay_shim.outbound_text(text or ""), "audience": "subscribers"}
        if media := self._media_uuids(media_files):
            body["mediaUuids"] = media
        if price:
            body["price"] = round(float(price) * 100)
        if previews := self._media_uuids(previews):
            body["mediaPreviewUuid"] = previews[0]
        made = self._own(POSTS, "POST", json=body)
        return {"success": True, "id": fanvue_ids.to_alias(self._account_id, "post", made["uuid"])}

    def user_posts(self, user_id: str | int, *, limit: int = 10, before_publish_time: str | None = None,
                   **_ignored: Any) -> dict:
        if str(user_id) not in ("me", self._account_id):
            raise FanvueUnsupported("user_posts", _OTHER_WALL)
        self._refuse_if_lacking("user_posts")
        query: dict[str, Any] = {"size": max(1, min(int(limit), WALL_PAGE_MAX)), "includeUnpublished": "false"}
        mark = str(before_publish_time or "")
        if mark.startswith(WALL_MARK):
            query["cursor"] = mark.removeprefix(WALL_MARK)
        elif mark:
            query["endDate"] = datetime.fromtimestamp(float(mark), timezone.utc).isoformat().replace("+00:00", "Z")
        page = self._own(POSTS, query=query)
        posts, nxt = list(page.get("data") or []), page.get("nextCursor")
        while nxt and posts and all(p.get("isPinned") for p in posts):
            page = self._own(POSTS, query={**query, "cursor": nxt})
            posts, nxt = posts + list(page.get("data") or []), page.get("nextCursor")
        return {"list": [self._wall_post(p) for p in posts], "hasMore": bool(nxt),
                "tailMarker": f"{WALL_MARK}{nxt}" if nxt else None}

    def _wall_post(self, post: dict) -> dict:
        media = [{"id": fanvue_ids.to_alias(self._account_id, "media", u)} for u in post.get("mediaUuids") or []]
        return {"id": fanvue_ids.to_alias(self._account_id, "post", post["uuid"]),
                "postedAt": post.get("publishedAt") or post.get("createdAt"), "price": (post.get("price") or 0) / 100,
                "text": post.get("text") or "", "isPinned": bool(post.get("isPinned")), "media": media}

    def post_media(self, post_id: str | int) -> dict:
        got = self._own(POST, path_params={"post": fanvue_ids.to_uuid(self._account_id, "post", int(post_id))})
        return {"media": [{"id": fanvue_ids.to_alias(self._account_id, "media", u)} for u in got.get("mediaUuids") or []]}

    def delete_post(self, post_id: str | int, **_ignored: Any) -> dict:
        uuid = fanvue_ids.to_uuid(self._account_id, "post", int(post_id))
        self._own(POST, "DELETE", path_params={"post": uuid})
        fanvue_ids.tombstone(self._account_id, "post", uuid)
        return {"success": True}
