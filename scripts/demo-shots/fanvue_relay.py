from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import threading
import time
import uuid as uuidlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fanvue"))

import accounts  # noqa: E402
import fanvue_backend  # noqa: E402
from fanvue_demo import CALLS, DEMO, INJECT, LLM_CALLS, TIMED  # noqa: E402
from fake_fanvue import FakeFanvue  # noqa: E402

_REDIRECT = "http://127.0.0.1/api/fanvue/callback"
NICKNAME = "Nova Rae (Fanvue fake)"


class _LoggedTransport:
    def __init__(self, inner: Any, log: Path) -> None:
        self._inner, self._log, self._lock = inner, log, threading.Lock()

    def request(self, method: str, url: str, **kw: Any) -> Any:
        path, query = urlsplit(url).path, urlencode(kw.get("params") or {})
        with self._lock:
            with self._log.open("a") as f:
                f.write(f"{method.upper()} {path}\n")
            with self._log.with_name(TIMED).open("a") as f:
                f.write(f"{time.time():.3f} {method.upper()} {path}{'?' + query if query else ''}\n")
        return self._inner.request(method, url, **kw)


def install(tmp: Path) -> str:
    os.environ.setdefault("FANVUE_TOKEN_KEY_FILE", str(tmp / "fanvue_token_key"))
    from fanvue_grant import GrantStore

    fake = FakeFanvue.seeded()
    token = fake._token
    fake._token = lambda form, auth: fake.take_fail("/oauth2/token", any_path=False) or token(form, auth)
    os.environ.setdefault("FANVUE_CLIENT_ID", fake.client_id)
    os.environ.setdefault("FANVUE_CLIENT_SECRET", fake.client_secret)
    creator = sorted(fake.creators)[0]
    verifier = "verify-app-" + "v" * 40
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    basic = base64.b64encode(f"{fake.client_id}:{fake.client_secret}".encode()).decode()
    tokens = fake.transport().request(
        "POST", "https://auth.fanvue.com/oauth2/token", headers={"Authorization": f"Basic {basic}"},
        data={"grant_type": "authorization_code", "code": fake.consent(creator, challenge, _REDIRECT),
              "code_verifier": verifier, "redirect_uri": _REDIRECT}).json()
    if os.environ.get("VERIFY_APP_FANVUE_EXPIRE"):
        tokens["expires_in"] = 1
    accounts.save_meta(creator, {"id": creator, "platform": "fanvue", "nickname": NICKNAME,
                                 "name": NICKNAME})
    GrantStore(fanvue_backend.session_path(creator)).write_new(tokens, fake.client_id, 1)
    fanvue_backend.transport = _LoggedTransport(fake.transport(), tmp / CALLS)
    fanvue_backend.cdn = fake.cdn
    fan = next(iter(fake.creators[creator].fans.values()))
    (tmp / DEMO).write_text(json.dumps({"creator": creator, "nickname": NICKNAME, "fan_name": fan["displayName"]}))
    threading.Thread(target=_inject_loop, args=(fake, creator, fan["uuid"], tmp / INJECT), daemon=True,
                     name="fanvue-fake-inject").start()
    if os.environ.get("VERIFY_APP_FANVUE_BANK"):
        import fanvue_revenue
        fanvue_revenue.BANKING_SOURCES = frozenset(os.environ["VERIFY_APP_FANVUE_BANK"].split(","))
        print(f"fanvue-fake: Banking set overridden by VERIFY_APP_FANVUE_BANK -> {sorted(fanvue_revenue.BANKING_SOURCES)}",
              file=sys.stderr, flush=True)
    if os.environ.get("VERIFY_APP_FANVUE_RENEWAL_JOIN"):
        import fanvue_revenue
        fanvue_revenue.RENEWAL_JOIN = os.environ["VERIFY_APP_FANVUE_RENEWAL_JOIN"]
        print(f"fanvue-fake: renewal join overridden by VERIFY_APP_FANVUE_RENEWAL_JOIN -> {fanvue_revenue.RENEWAL_JOIN}",
              file=sys.stderr, flush=True)
    if os.environ.get("VERIFY_APP_FANVUE_ROSTER_LIFT"):
        import dataclasses

        import platforms
        lift = {platforms.Lack.RENEWAL_STATE, platforms.Lack.LAPSE_DETECTION, platforms.Lack.RETURN_DETECTION}
        platforms._BY_KEY["fanvue"] = dataclasses.replace(
            platforms.FANVUE, confirms_empty_active_roster=True, lacks=platforms.FANVUE.lacks - lift)
    if os.environ.get("VERIFY_APP_FANVUE_CONFIRM_EMPTY"):
        import dataclasses

        import platforms
        platforms._BY_KEY["fanvue"] = dataclasses.replace(platforms._BY_KEY["fanvue"], confirms_empty_active_roster=True)
    if os.environ.get("VERIFY_APP_FANVUE_LIFT"):
        import dataclasses

        import platforms
        held = platforms._BY_KEY["fanvue"]
        lift = {platforms.Lack[x] for x in os.environ["VERIFY_APP_FANVUE_LIFT"].split(",")}
        platforms._BY_KEY["fanvue"] = dataclasses.replace(held, lacks=held.lacks - lift)
    if os.environ.get("VERIFY_APP_FANVUE_REVOKE"):
        fake.revoke(creator)
    if os.environ.get("VERIFY_APP_FANVUE_FORBID_DYNAMIC"):
        fake.fail(403, {"error": "FORBIDDEN"}, path="/v1/chats/lists/dynamic", times=1000)
    if os.environ.get("VERIFY_APP_FANVUE_LLM"):
        _stand_in_llm(os.environ["VERIFY_APP_FANVUE_LLM"], tmp / LLM_CALLS)
    if os.environ.get("VERIFY_APP_FANVUE_GIF"):
        from automations import full_ai_turn
        full_ai_turn.gif_offered = lambda decision, facts: bool(facts.config.get("gifs"))
    if os.environ.get("VERIFY_APP_FANVUE_FORBID_DYNAMIC_MEMBERS"):
        for key in fake.creators[creator].dynamic_lists:
            fake.fail(403, {"error": "FORBIDDEN"}, path=f"/v1/chats/lists/dynamic/{key}/members", times=1000)
    return creator


def _stand_in_llm(reply: str, log: Path) -> None:
    import llm_client

    async def key(*_a: Any, **_k: Any) -> str:
        return "verify-app-stand-in"

    async def available(*_a: Any, **_k: Any) -> bool:
        return True

    async def fire(url: str, headers: dict, body: dict, *, model: str, purpose: str, **_k: Any) -> tuple[dict, int]:
        with log.open("a") as f:
            f.write(json.dumps({"purpose": purpose, "model": model, "reply": reply}) + "\n")
        if url.endswith("/messages"):
            return {"content": [{"type": "text", "text": reply}], "stop_reason": "end_turn",
                    "usage": {"input_tokens": 1, "output_tokens": 1}}, 1
        return {"choices": [{"message": {"role": "assistant", "content": reply}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}, 1

    class _NoRouter:
        async def system_one(self, *_a: Any, model: str, **_k: Any) -> Any:
            with log.open("a") as f:
                f.write(json.dumps({"purpose": "jev", "model": model, "reply": None}) + "\n")
            raise RuntimeError("verify-app stand-in has no Router")

    import tenant_keys
    from automations import _jev
    llm_client._tenant_api_key, llm_client._user_api_key = key, key
    llm_client.llm_key_available, llm_client._fire = available, fire
    tenant_keys.typesafe_key_for, _jev.client = key, lambda *_a, **_k: _NoRouter()


def _inject_loop(fake: FakeFanvue, creator: str, fan: str, path: Path) -> None:
    done, restart = 0, True
    while True:
        lines = path.read_text().splitlines() if path.exists() else []
        for line in lines[done:]:
            m = json.loads(line)
            if restart and "from" not in m:
                continue
            if "consent" in m:
                q = {k: v[0] for k, v in parse_qs(urlsplit(m["consent"]).query).items()}
                who = m.get("creator") or sorted(fake.creators)[-1]
                Path(m["out"]).write_text(fake.consent(who, q["code_challenge"], q["redirect_uri"]))
                continue
            if "expire" in m:
                fake.expire(m["expire"] or creator)
                continue
            if "chat" in m:
                Path(m["out"]).write_text(json.dumps({"isRead": fake.chat_read(creator, fan),
                                                      "unreadMessagesCount": fake.unread_count(creator, fan),
                                                      "isMuted": fan in fake.creators[creator].muted}))
                continue
            if "note" in m:
                f = fake.creators[creator].fans[fan]
                if m["note"] is not None:
                    f["notes"] = m["note"]
                Path(m["out"]).write_text(json.dumps({"notes": f.get("notes"), "nickname": f["nickname"]}))
                continue
            if "fail" in m:
                status, what, times = m["fail"]
                if what == "token":
                    fake.fail(status, {"access_token": "bad token", "refresh_token": "bad token", "expires_in": 3600,
                                       "token_type": "Bearer"}, path="/oauth2/token", times=times)
                    continue
                if what == "earnings":
                    fake.fail(status, {"error": "rate_limited", "message": "FEED-BODY-SECRET",
                                       "user": {"uuid": fan, "handle": "buyer_fan"}},
                              path="/v1/insights/earnings", times=times)
                    continue
                if what == "promotions":
                    fake.fail(status, {"error": "fault"}, path=f"/v1/creators/{creator}/promotions", times=times)
                    continue
                tail = {"notes": "/notes", "messages": "/messages"}.get(what, "")
                fake.fail(status, {"error": "fault"}, path=f"/v1/chats/{fan}{tail}", times=times)
                continue
            if "earn" in m:
                source, gross, net, *total = m["earn"]
                fake.add_earning(creator, datetime.now(timezone.utc), source, gross, net, fan=fan,
                                 total=total[0] if total else None)
                if m.get("pending"):
                    fake.creators[creator].earnings[-1]["transactionOrderStatus"] = "pendingBalance"
                row = fake.creators[creator].earnings[-1]
                row.update(m.get("extra") or {})
                if code := {"message": 9, "post": 9, "tip": 11}.get(row["source"]):
                    data = {"price": row["gross"]} | ({"purchase_type": row["source"]} if code == 9 else {})
                    fake.add_notification(creator, str(uuidlib.uuid4()),
                                          datetime.fromisoformat(row["date"].replace("Z", "+00:00")), code,
                                          originator=(row.get("user") or {}).get("uuid") or fan, data=data,
                                          is_read=False)
                if source == "message" and isinstance(row.get("messageUuid"), str) and not m.get("unbought"):
                    fake.buy(creator, fan, row["messageUuid"], datetime.now(timezone.utc))
                continue
            if "roster" in m:
                who, now = m.get("fan") or fan, datetime.now(timezone.utc)
                if m["roster"] == "lapse":
                    fake.lapse(creator, who)
                elif m["roster"] == "back":
                    fake.subscribe(creator, who, now, now + timedelta(days=30))
                elif m["roster"] == "ends":
                    fake.renew(creator, who, now - timedelta(days=29), now + timedelta(hours=m["hours"]))
                else:
                    fake.set_auto_renew(creator, who, m["roster"] == "renew-on")
                continue
            if "native" in m:
                fake.set_native(creator, *m["native"])
                continue
            if "unread" in m:
                fake.creators[creator].marked_unread.add(fan)
                continue
            if "clear" in m:
                for row in fake.creators[creator].earnings:
                    row["transactionOrderStatus"] = "availableForPayout"
                continue
            msg, mine = m.get("uuid") or str(uuidlib.uuid4()), m["from"] == "creator"
            now = datetime.fromisoformat(m["at"]) if m.get("at") else datetime.now(timezone.utc)
            to = m.get("fan") or fan
            if m.get("photo"):
                fake.add_chat_media(creator, to, str(uuidlib.uuid5(uuidlib.NAMESPACE_URL, msg)), msg,
                                    creator if mine else to, now)
            if mine and m.get("type") == "BROADCAST":
                fake.add_mass(creator, str(uuidlib.uuid5(uuidlib.NAMESPACE_OID, msg)), now, text=m["text"])
                fake._append(creator, to, msg, now, from_creator=True, text=m["text"], type="BROADCAST",
                             extra=m.get("extra"))
                continue
            fake.add_message(creator, to, msg, now, from_creator=mine, text=m["text"], extra=m.get("extra"),
                             **({"type": m["type"]} if m.get("type") else {}))
        done, restart = len(lines), False
        time.sleep(0.5)
