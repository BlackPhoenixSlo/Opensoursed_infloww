from __future__ import annotations

from typing import TYPE_CHECKING, Any

import fanvue_ids
from accounts import UUID_SHAPE
from fanvue_client import FanvueAPIError, FanvueNotFound, FanvueUnsupported
import relay_shim

if TYPE_CHECKING:
    from side_effect_gate import ListAudience

CUSTOM_PATH = "/v1/chats/lists/custom"
LIST_PATH = "/v1/chats/lists/custom/{list_uuid}"
MEMBERS_PATH = "/v1/chats/lists/custom/{list_uuid}/members"
MEMBER_PATH = "/v1/chats/lists/custom/{list_uuid}/members/{user_uuid}"
DYNAMIC_PATH = "/v1/chats/lists/dynamic/{list_uuid}"
ADD_MAX = 100
LIST_FIELDS = {"smart": "smartListIds", "custom": "customListUuids", "dynamic": "dynamicSmartListUuids"}
DYNAMIC_REF = "dynamic/"
SMART_WHY = "Fanvue smart lists are computed, not edited"
DELETE_LIVE_CHECK_WHY = ("Fanvue list delete: callers refuse until a PLATFORM_LIVE_CHECK list grant names the list "
                         "and their re-read holds only granted Fans")


def list_ref(kind: str, key: str) -> str:
    return f"{DYNAMIC_REF}{key.lower()}" if kind == "dynamic" else key


def list_kind(account_id: str, list_id: str | int) -> tuple[str, str]:
    if not str(list_id).isdigit():
        raise fanvue_ids.UnknownAlias(f"no Fanvue list alias {list_id!r}")
    ref = fanvue_ids.to_uuid(account_id, "list", int(list_id))
    if ref.startswith(DYNAMIC_REF):
        return "dynamic", ref.removeprefix(DYNAMIC_REF)
    return ("custom", ref.lower()) if UUID_SHAPE.fullmatch(ref) else ("smart", ref)


class FanvueAddSkipped(FanvueAPIError):
    def __init__(self) -> None:
        super().__init__("POST", MEMBERS_PATH, None, "list_add_skipped")


class ListsMixin:

    def _custom_key(self, list_id: str | int) -> str:
        kind, key = list_kind(self._account_id, list_id)
        if kind != "custom":
            raise FanvueUnsupported("smart_list_write", SMART_WHY)
        return key

    @staticmethod
    def _gone(list_id: str | int) -> Exception:
        return relay_shim.ListGone(f"list {list_id} is not a Fanvue custom list")

    def _probe(self, list_id: str | int, key: str) -> None:
        try:
            self._get(LIST_PATH, {"size": 1}, list_uuid=key)
        except FanvueNotFound:
            raise self._gone(list_id) from None

    def _fan_uuid(self, user_id: str | int) -> str:
        if not str(user_id).isdigit():
            raise fanvue_ids.UnknownAlias(f"no Fanvue fan alias {user_id!r}")
        return fanvue_ids.to_uuid(self._account_id, "fan", int(user_id))

    def _list_write(self, method: str, path: str, list_id: str | int, key: str, user: str | None = None,
                    **kw: Any) -> dict:
        try:
            return self._request(method, path, path_params={"list_uuid": key, **({"user_uuid": user} if user else {})},
                                 **kw)
        except FanvueNotFound:
            if user is None:
                raise self._gone(list_id) from None
        self._probe(list_id, key)
        return {}

    def delete_audience(self, list_id: str | int) -> ListAudience:
        key = self._custom_key(list_id)
        try:
            return self._custom_audience(str(list_id), key)
        except relay_shim.ListGone:
            raise self._gone(list_id) from None

    def create_list(self, name: str) -> dict:
        made = self._request("POST", CUSTOM_PATH, json={"name": name})
        return {"id": fanvue_ids.to_alias(self._account_id, "list", made["uuid"]), "name": made.get("name", name)}

    def rename_list(self, list_id: str | int, name: str) -> dict:
        self._list_write("PATCH", LIST_PATH, list_id, self._custom_key(list_id), json={"name": name})
        return {"id": int(list_id), "name": name}

    def add_users_to_lists(self, body: dict) -> dict:
        plan = [(str(list_id), self._custom_key(list_id), [(int(u), self._fan_uuid(u)) for u in user_ids])
                for list_id, user_ids in body.items()]
        if len(plan) > 1:
            for list_id, key, _ in plan:
                self._probe(list_id, key)
        out: dict[str, list[int]] = {}
        for list_id, key, fans in plan:
            out[list_id], short = [], False
            for i in range(0, len(fans), ADD_MAX):
                chunk = fans[i:i + ADD_MAX]
                got = self._list_write("POST", MEMBERS_PATH, list_id, key, json={"userUuids": [u for _, u in chunk]})
                short |= got.get("added") != len(chunk)
            # Fanvue answers counts, not ids: a short count is settled by one membership read.
            members = self._custom_audience(list_id, key).member_ids if short else None
            out[list_id] = [a for a, _ in fans if members is None or str(a) in members]
        return out

    def add_user_to_list(self, list_id: str | int, user_id: str | int) -> dict:
        if not self.add_users_to_lists({str(list_id): [user_id]})[str(list_id)]:
            raise FanvueAddSkipped
        return {"success": True}

    def remove_user_from_list(self, list_id: str | int, user_id: str | int) -> dict:
        self._list_write("DELETE", MEMBER_PATH, list_id, self._custom_key(list_id), user=self._fan_uuid(user_id))
        return {"success": True}

    @relay_shim.platform_live_check(DELETE_LIVE_CHECK_WHY)
    def delete_list(self, list_id: str | int) -> dict:
        self._list_write("DELETE", LIST_PATH, list_id, self._custom_key(list_id))
        return {"success": True}
