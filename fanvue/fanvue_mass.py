from __future__ import annotations

import json as jsonlib
import sqlite3
import time
from collections.abc import Callable
from datetime import timedelta, timezone
from typing import TYPE_CHECKING, Any

import fanvue_ids
from accounts import UUID_SHAPE
from fanvue_client import (FanvueAPIError, FanvueAuthDead, FanvueBlocked, FanvueNotFound, FanvueRateLimited,
                           FanvueRefused, FanvueUnavailable)
from fanvue_lists import LIST_FIELDS, list_kind
import relay_shim

if TYPE_CHECKING:
    from side_effect_gate import BroadcastCheck, ListAudience

MASS_PATH = "/v1/chats/mass-messages"
SMART_LIST_IDS = frozenset({"subscribers", "auto_renewing", "non_renewing", "followers", "free_trial_subscribers",
                            "expired_subscribers", "spent_more_than_50", "muted", "creators"})
_MASS_LIVE_CHECK_WHY = "Fan-facing Fanvue broadcast: refuses until a PLATFORM_LIVE_CHECK list grant covers its members"


def _obj(text: str | None) -> dict:
    try:
        got = jsonlib.loads(text or "{}")
    except ValueError:
        return {}
    return got if isinstance(got, dict) else {}


class FanvueBroadcastPreparationFailed(FanvueAPIError, relay_shim.BroadcastPreparationFailed):
    pass


class FanvueMassNotSent(FanvueRateLimited, relay_shim.BroadcastPreparationFailed):
    pass


class MassMixin:

    @staticmethod
    def _mass_ref(account_id: str, list_id: Any) -> tuple[str, str]:
        from fanvue_shim import _NOT_BUILT_WHY

        kind, key = list_kind(account_id, list_id)
        if kind == "smart" and key not in SMART_LIST_IDS:
            raise FanvueBlocked("send_mass_message:list_kind", _NOT_BUILT_WHY)
        return kind, key

    @classmethod
    def _wire_lists(cls, account_id: str, list_ids: Any) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for kind, key in dict.fromkeys(cls._mass_ref(account_id, x) for x in list_ids):
            out.setdefault(LIST_FIELDS[kind], []).append(key)
        return out

    BROADCAST_BRANCHES_ALLOWED = frozenset({"media", "exclude_lists", "unsend"})

    @classmethod
    def mass_wire_body(cls, account_id: str, text: str, user_lists: Any, *, excluded_user_lists: Any = (),
                       price: Any = 0, media_files: Any = None, previews: Any = None) -> tuple[bytes, str]:
        from fanvue_dm import _media_ids, _price_cents, refusal

        lists = list(user_lists or [])
        if len(lists) != 1:
            raise fanvue_ids.UnknownAlias(f"no single Fanvue list alias in {lists!r}")
        asked = {"media_files": media_files}
        if reason := cls.paid_refusal(media_files, price, previews) or cls.alias_refusal(account_id, asked):
            raise refusal(reason)
        media, shown, cents = _media_ids(media_files), _media_ids(previews), _price_cents(price)
        body: dict[str, Any] = {"text": relay_shim.outbound_text(text)}
        if media:
            body["mediaUuids"] = [fanvue_ids.to_uuid(account_id, "media", m) for m in media]
        if cents:
            body["price"] = cents
        if shown:
            body["mediaPreviewUuid"] = body["mediaUuids"][media.index(shown[0])]
        body["includedLists"] = cls._wire_lists(account_id, lists)
        if dropped := cls._wire_lists(account_id, excluded_user_lists or ()):
            body["excludedLists"] = dropped
        return jsonlib.dumps(body, separators=(",", ":")).encode(), next(iter(body["includedLists"].values()))[0]

    def list_audience(self, list_id: str | int) -> ListAudience:
        from fanvue_shim import PAGE_MAX

        kind, key = self._mass_ref(self._account_id, list_id)
        if kind == "smart":
            return self._members_audience(str(list_id), "/v1/chats/lists/smart/{slug}", {"size": PAGE_MAX}, slug=key)
        if kind == "dynamic":
            return self._members_audience(str(list_id), "/v1/chats/lists/dynamic/{list_uuid}/members", {},
                                          self._dynamic_get, list_uuid=key)
        return self._custom_audience(str(list_id), key)

    def _custom_audience(self, list_id: str, key: str) -> ListAudience:
        from fanvue_shim import PAGE_MAX

        return self._members_audience(list_id, "/v1/chats/lists/custom/{list_uuid}", {"size": PAGE_MAX},
                                      list_uuid=key)

    def _members_audience(self, list_id: str, path: str, query: dict[str, Any], get: Callable | None = None,
                          **path_params: str) -> ListAudience:
        from fanvue_shim import WALK_PAGE_CAP
        from side_effect_gate import ListAudience

        members: set[str] = set()
        incomplete = ListAudience(list_id, frozenset(), False)
        query = {**query}
        seen: set[str] = set()
        for _ in range(WALK_PAGE_CAP):
            try:
                page = (get or self._get)(path, query, **path_params)
            except FanvueNotFound:
                if seen:
                    return incomplete
                raise relay_shim.ListGone(f"list {list_id} is not on Fanvue") from None
            data = page.get("data") if isinstance(page, dict) else None
            if not isinstance(data, list) or "nextCursor" not in page:
                return incomplete
            for row in data:
                fan = row.get("uuid") if isinstance(row, dict) else None
                if not isinstance(fan, str) or not UUID_SHAPE.fullmatch(fan.lower()):
                    return incomplete
                members.add(str(self._person(fan)))
            cursor = page["nextCursor"]
            if cursor is None:
                return ListAudience(list_id, frozenset(members), True)
            if not isinstance(cursor, str) or not cursor or cursor in seen:
                return incomplete
            seen.add(cursor)
            query["cursor"] = cursor
        return incomplete

    @relay_shim.platform_live_check(_MASS_LIVE_CHECK_WHY)
    def send_mass_message(self, text: str = "", *, user_lists: Any = None, included_users: Any = None,
                          excluded_users: Any = None, excluded_user_lists: Any = None, price: Any = 0,
                          locked_text: bool = False, media_files: Any = None, previews: Any = None,
                          tagged_users: Any = None, giphy_id: str | None = None, filters: Any = None,
                          online_only: bool = False,
                          _before_broadcast: BroadcastCheck) -> dict:
        import send_ops
        import send_tripwire
        from fanvue_dm import _media_ids
        from fanvue_shim import _iso, _refusal
        from side_effect_gate import broadcast_branch_refusal

        method = "send_mass_message"
        branch = {"user_lists": user_lists, "included_users": included_users, "excluded_users": excluded_users,
                  "excluded_user_lists": excluded_user_lists, "price": price, "locked_text": locked_text,
                  "media_files": media_files, "previews": previews, "tagged_users": tagged_users,
                  "giphy_id": giphy_id, "filters": filters, "online_only": online_only}
        if reason := broadcast_branch_refusal(branch, None, method=method, allowed=self.BROADCAST_BRANCHES_ALLOWED):
            raise _refusal(reason)

        def prepared(step: Callable[[], Any]) -> Any:
            try:
                return step()
            except (FanvueRefused, FanvueAuthDead):
                raise
            except Exception as e:
                raise FanvueBroadcastPreparationFailed("POST", MASS_PATH, None, "preparation_failed") from e

        wire, key = prepared(lambda: self.mass_wire_body(
            self._account_id, text, user_lists, excluded_user_lists=excluded_user_lists, price=price,
            media_files=media_files, previews=previews))
        if reason := self.send_refusal({"text": jsonlib.loads(wire)["text"], "media_files": media_files}):
            raise _refusal(reason)
        for m in _media_ids(media_files) or ():
            prepared(lambda m=m: self._ready_media(m))
        claim = send_tripwire.budget()
        if claim is None:
            raise send_tripwire.UnclaimedSend(f"fanvue.{method}")
        if claim.digest != send_ops.digest(wire):
            raise FanvueBroadcastPreparationFailed("POST", MASS_PATH, None, "op_body_mismatch")

        pinned: frozenset[str] | None = None

        def recheck() -> None:
            nonlocal pinned
            if reason := prepared(lambda: _before_broadcast(key)):
                raise _refusal(reason)
            pinned = prepared(lambda: send_ops.pin_mass_proof(self._account_id, claim.op_id,
                                                              _before_broadcast.recipients))

        try:
            sent = self._request("POST", MASS_PATH, raw=wire, delivery=True, idempotency_key=claim.op_id,
                                 before_attempt=recheck)
        except FanvueRateLimited as e:
            if claim.sent:
                raise
            raise FanvueMassNotSent(e.method, e.path_template, e.status, e.code, e.retry_after) from e
        uuid = sent.get("uuid") if isinstance(sent, dict) else None
        if not isinstance(uuid, str) or not uuid:
            raise FanvueUnavailable("POST", MASS_PATH, 201, "no_mass_uuid")
        return {"success": True, "id": fanvue_ids.to_alias(self._account_id, "mass", uuid),
                "price": (jsonlib.loads(wire).get("price") or 0) / 100, "media": list(_media_ids(media_files) or ()),
                "createdAt": sent.get("publishedAt") or _iso(time.time_ns() // 1_000_000),
                "status": sent.get("status"), "recipientCount": sent.get("recipientCount"),
                "recipients": None if pinned is None else sorted(pinned)}

    def _sent_runs(self, skip: int, take: int) -> list[Any]:
        import sqlalchemy as sa
        from db.models import FanvueId, MassRun

        ids = FanvueId.__table__
        query = (sa.select(MassRun.queue_id, MassRun.body, MassRun.sent_at, MassRun.unsent_at, MassRun.audience_filter,
                           ids.c.uuid)
                 .join(ids, sa.and_(ids.c.account_id == MassRun.account_id, ids.c.alias == MassRun.queue_id,
                                    ids.c.kind == "mass", ~ids.c.uuid.startswith(fanvue_ids._RETIRED)))
                 .where(MassRun.account_id == self._account_id, MassRun.sent_at.is_not(None))
                 .order_by(MassRun.sent_at.desc(), MassRun.id.desc()).offset(skip).limit(take))
        with fanvue_ids._db().connect() as con:
            return con.execute(query).all()

    def _sent_rows(self, runs: list[Any], upstream: dict[str, dict]) -> list[dict]:
        import send_ops

        try:
            ledger = send_ops.mass_ledger(self._account_id, [r.queue_id for r in runs])
        except sqlite3.Error:
            ledger = {}
        return [self._sent_row(r, upstream, ledger.get(r.queue_id, [])) for r in runs]

    def _sent_row(self, run: Any, upstream: dict[str, dict], ops: list[tuple]) -> dict:
        from fanvue_shim import _EPOCH, _iso
        from send_ops import SENT_STATES, sent_proof

        mass = upstream.get(run.uuid)
        sent = run.sent_at.replace(tzinfo=timezone.utc)
        row = {"id": str(run.queue_id), "responseType": "message", "date": _iso((sent - _EPOCH) // timedelta(milliseconds=1)),
               "text": run.body or "", "rawText": run.body or "", "isCanceled": run.unsent_at is not None,
               "canUnsend": run.unsent_at is None and sent_proof(ops) is not None}
        if mass is not None:
            return {**row, **self._mass_fields(mass), "sentCount": mass.get("recipientCount") or 0,
                    "viewedCount": mass.get("viewCount") or 0}
        asked, out = _obj(run.audience_filter), _obj(next((r for _, st, r in ops if st in SENT_STATES), None))
        row |= {"userLists": [str(x) for x in asked.get("user_lists") or []],
                "excludedLists": [str(x) for x in asked.get("excluded_user_lists") or []]}
        media, price = out.get("media"), out.get("price")
        if isinstance(media, list) and isinstance(price, (int, float)):
            row |= {"price": price, "isFree": not price, "mediaCount": len(media), "media": [{"id": m} for m in media],
                    "sentCount": out.get("recipientCount") or 0}
        return row

    @relay_shim.platform_live_check(_MASS_LIVE_CHECK_WHY)
    def unsend_mass_message(self, queue_id: str | int) -> dict:
        from side_effect_gate import mass_unsend_refusal

        def recheck() -> None:
            if reason := mass_unsend_refusal(self._account_id, queue_id):
                raise relay_shim.LiveCheckRefused(reason)

        recheck()
        mass = fanvue_ids.to_uuid(self._account_id, "mass", int(queue_id))
        self._request("DELETE", MASS_PATH + "/{message_uuid}", path_params={"message_uuid": mass},
                      before_attempt=recheck)
        return {"success": True}
