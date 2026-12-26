from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from html import unescape
from typing import Any, Mapping, Protocol

from brand import BRAND_ICON as ICON, BRAND_NAME
from events_decide import SUB_TOAST_TYPES, is_new_sub

BODY_MAX = 180
TITLE_MAX = 120
HREF_MAX = 512
MONEY = frozenset({"purchases", "tip"})
TYPES = frozenset({"api2_chat_message", "purchase_notified", "toasts"})


@dataclass(frozen=True, slots=True)
class Notice:
    id: str
    account_id: str
    type_key: str | None
    title: str
    body: str
    href: str | None
    raw_type: str = ""
    fan_id: Any = None
    sender: Mapping[str, Any] | None = None
    creator: str | None = None
    at_ms: int | None = None
    new_sub: bool = False

    @property
    def tag(self) -> str:
        return f"{self.account_id}:{self.id}" if self.account_id else self.id



def type_key_of(raw: Any) -> str | None:
    if not raw or not isinstance(raw, str):
        return None
    t = raw.lower()
    if t in ("message", "messages", "chatmessage"):
        return "message"
    if t in ("tip", "tips"):
        return "tip"
    if t in ("purchase", "purchases", "paided_message", "paided_post"):
        return "purchases"
    if t in SUB_TOAST_TYPES:
        return "subscribed"
    if t in ("commented", "comment"):
        return "commented"
    if t in ("mentioned", "mention"):
        return "mentioned"
    if t in ("favorited", "favorite", "like", "liked"):
        return "favorited"
    return None


_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")


def render_text(raw: Any, replace_pairs: Any = None) -> str:
    s = raw if isinstance(raw, str) else ""
    if isinstance(replace_pairs, Mapping):
        for k, v in replace_pairs.items():
            s = s.replace(str(k), _js_str(v))
    return _WS.sub(" ", _TAG.sub(" ", s)).strip()


def _round_half_up(x: float) -> int:
    return math.floor(x + 0.5)


_SIGNS = {"USD": "$", "BRL": "R$", "EUR": "€", "GBP": "£", "MXN": "MX$"}


def fmt_price(cents: Any, currency: str | None = "USD") -> str:
    n = _js_number(cents)
    if n is None:
        return "—"
    c = int(math.copysign(_round_half_up(abs(n)), n))
    a = abs(c)
    s = f"{a // 100:,}" if a % 100 == 0 and currency in (None, "USD") else f"{a / 100:,.2f}"
    sign = _SIGNS.get(currency, f"{currency} ") if currency else ""
    return f"{'-' if c < 0 else ''}{sign}{s}"


def money_row(frame: Mapping[str, Any]) -> Mapping[str, Any] | None:
    msg = frame.get("api2_chat_message")
    row = msg if isinstance(msg, Mapping) and msg.get("isTip") else frame.get("purchase_notified")
    return row if isinstance(row, Mapping) else None


_COMPONENT_SAFE = "!~*'()"


def _enc_component(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe=_COMPONENT_SAFE)


def _form_enc(s: str) -> str:
    out = []
    for b in s.encode("utf-8"):
        c = chr(b)
        if c.isascii() and (c.isalnum() or c in "*-._"):
            out.append(c)
        elif c == " ":
            out.append("+")
        else:
            out.append(f"%{b:02X}")
    return "".join(out)


def notification_href(account_id: str, user: Mapping[str, Any], *, refresh: bool = False) -> str | None:
    acc = _enc_component(account_id)
    uid, name, username = user.get("id"), user.get("name"), user.get("username")
    if uid:
        path = f"/messages-pro/{acc}/{_js_str(uid)}"
    elif username:
        path = f"/messages-pro/{acc}/u/{_enc_component(_js_str(username))}"
    else:
        return None
    q = [("refresh", "media")] if refresh else []
    q.append(("fanTab", _js_str(name or username or f"fan {_js_str(uid)}")))
    return path + "?" + "&".join(f"{_form_enc(k)}={_form_enc(v)}" for k, v in q)



def _js_str(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e21:
        return str(int(v))
    return "" if v is None else str(v)


def _js_number(v: Any) -> float | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return 0.0
        try:
            n = float(s)
        except ValueError:
            return None
        return n if math.isfinite(n) and s.lower() not in ("nan", "inf", "-inf", "+inf", "infinity") else None
    return None


def _first(*vals: Any) -> Any:
    for v in vals:
        if v:
            return v
    return vals[-1] if vals else None


def is_fan_id(v: Any) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return False
    if isinstance(v, float):
        if not v.is_integer() or abs(v) > 2 ** 53 - 1:
            return False
        v = int(v)
    if isinstance(v, int) and abs(v) > 2 ** 53 - 1:
        return False
    s = str(v)
    return bool(re.fullmatch(r"\d+", s)) and not re.fullmatch(r"0+", s)


def _cap(s: str, n: int = BODY_MAX) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _notice(aid: str, nid: str, type_key: str | None, raw_type: str, user: Mapping[str, Any],
            text: str, href: str | None, at_ms: int | None = None) -> Notice:
    title = _js_str(_first(user.get("name"), user.get("username"), BRAND_NAME))
    body = _js_str(_first(text, raw_type, "New activity"))
    return Notice(nid, aid, type_key, title, _cap(body), href, raw_type, user.get("id"), at_ms=at_ms)



class FanNames(Protocol):
    custom_nickname: str | None
    of_display_name: str | None
    of_username: str | None


def _named_user(sender: Mapping[str, Any], fan: FanNames | None = None) -> dict[str, Any]:
    name = _first(sender.get("displayName"), fan.custom_nickname if fan else None,
                  sender.get("name"), fan.of_display_name if fan else None,
                  sender.get("username"), fan.of_username if fan else None)
    return {"id": sender["id"], "name": unescape(_js_str(name)) if name else None}


def resolve_sender(notice: Notice, fan: FanNames | None) -> Notice:
    if notice.sender is None:
        return notice
    user = _named_user(notice.sender, fan)
    return replace(notice, sender=None, title=user["name"] or BRAND_NAME,
                   href=notification_href(notice.account_id, user, refresh=notice.type_key in MONEY))


def _dm(aid: str, frame: Mapping[str, Any], currency: str | None) -> list[Notice]:
    msg = frame.get("api2_chat_message")
    if not isinstance(msg, Mapping) or msg.get("id") is None:
        return []
    fu = msg.get("fromUser")
    if not isinstance(fu, Mapping) or not is_fan_id(fu.get("id")):
        return []
    from_id = fu.get("id")
    if _js_str(from_id) == aid:
        return []
    user = _named_user(fu)
    if msg.get("isTip"):
        amt = next((n for n in (_js_number(msg.get("tipAmount")), _js_number(msg.get("price")))
                    if n is not None and n > 0), None)
        text = f"Tipped you {fmt_price(_round_half_up(amt * 100), currency)}" if amt is not None else "Sent you a tip"
        type_key = "tip"
    else:
        text = render_text(msg.get("text").strip() if isinstance(msg.get("text"), str) else "")
        if not text:
            media = _js_number(msg.get("mediaCount"))
            text = "Sent you media" if media is not None and media > 0 else "Sent you a message"
        type_key = "message"
    href = notification_href(aid, user, refresh=type_key in MONEY)
    at_ms = _at_ms(msg.get("createdAt"), frame) if type_key == "tip" else None
    return [replace(_notice(aid, "m" + _js_str(msg.get("id")), type_key, type_key, user, text, href, at_ms), sender=fu)]


def _purchase(aid: str, frame: Mapping[str, Any], currency: str | None) -> list[Notice]:
    p = frame.get("purchase_notified")
    if not isinstance(p, Mapping) or not p.get("notif_id") or not is_fan_id(p.get("fan_id")):
        return []
    sender = {**p, "id": p["fan_id"]}
    user = _named_user(sender)
    cents = _js_number(p.get("amount_cents"))
    text = f"Unlocked your PPV — {fmt_price(cents, currency)}" if cents is not None and cents > 0 else "Unlocked your PPV"
    href = notification_href(aid, user, refresh=True)
    at_ms = _at_ms(p.get("created_at"), frame)
    return [replace(_notice(aid, _js_str(p.get("notif_id")), "purchases", "purchases", user, text, href, at_ms),
                    sender=sender)]


_HTML_AVATAR_USER = re.compile(r"""href=["']https?://(?:www\.)?onlyfans\.com/([A-Za-z0-9._-]+)["']""", re.I)


def _toast(aid: str, t: Any, frame: Mapping[str, Any]) -> Notice | None:
    if not isinstance(t, Mapping) or t.get("id") is None:
        return None
    raw_type = t.get("type") if isinstance(t.get("type"), str) else ""
    type_key = type_key_of(raw_type)
    raw_text = _first(*(t.get(k) if isinstance(t.get(k), str) else "" for k in ("text", "description", "title")))
    data = t.get("data") if isinstance(t.get("data"), Mapping) else {}
    related = data.get("relatedUser") if isinstance(data.get("relatedUser"), Mapping) else {}
    repl = data.get("replacements") if isinstance(data.get("replacements"), Mapping) else None
    repl_get = repl.get if repl is not None else (lambda _k: None)
    from_user = t.get("fromUser") if isinstance(t.get("fromUser"), Mapping) else {}
    recipient = t.get("user") if isinstance(t.get("user"), Mapping) else {}
    m = _HTML_AVATAR_USER.search(raw_text) if raw_text else None

    rel_raw = related.get("id")
    if rel_raw is None:
        rel_raw = _js_number(repl_get("{RELATED_USER_ID}")) if repl_get("{RELATED_USER_ID}") else None
    rel_id = rel_raw if isinstance(rel_raw, (int, float)) and not isinstance(rel_raw, bool) \
        and math.isfinite(rel_raw) else None
    if isinstance(rel_id, float) and rel_id.is_integer():
        rel_id = int(rel_id)
    user = {
        "id": rel_id if rel_id is not None else from_user.get("id"),
        "name": _first(related.get("name") if isinstance(related.get("name"), str) else None,
                       repl_get("{RELATED_USER_NAME}"), from_user.get("name"), recipient.get("name")),
        "username": _first(related.get("username") if isinstance(related.get("username"), str) else None,
                           repl_get("{RELATED_USER_LOGIN}"), from_user.get("username"),
                           m.group(1) if m else None, recipient.get("username")),
    }
    pairs = repl if repl is not None else t.get("replacePairs")
    text = render_text(raw_text, pairs)
    href = notification_href(aid, user, refresh=type_key in MONEY)
    mid = t.get("messageId") if type_key == "tip" else None
    nid = "m" + _js_str(mid) if isinstance(mid, int) and not isinstance(mid, bool) else _js_str(t.get("id"))
    n = _notice(aid, nid, type_key, raw_type, user, text, href, _at_ms(t.get("createdAt"), frame))
    return replace(n, new_sub=True) if is_new_sub(t) else n


def notices_for(frame: Mapping[str, Any], currency: str | None = "USD") -> list[Notice]:
    if not isinstance(frame, Mapping) or frame.get("__agency") is not None:
        return []
    aid = frame.get("__account_id")
    if not aid:
        return []
    aid = str(aid)
    if "api2_chat_message" in frame:
        return _dm(aid, frame, currency)
    if "purchase_notified" in frame:
        return _purchase(aid, frame, currency)
    toasts = frame.get("toasts")
    if isinstance(toasts, list):
        return [n for t in toasts if (n := _toast(aid, t, frame)) is not None]
    return []


def _at_ms(created: Any, frame: Mapping[str, Any]) -> int | None:
    if isinstance(created, str) and created:
        try:
            d = datetime.fromisoformat(created.replace("Z", "+00:00"))
            return int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp() * 1000)
        except ValueError:
            pass
    st = frame.get("__st")
    return int(st) if isinstance(st, (int, float)) and not isinstance(st, bool) and math.isfinite(st) else None


def payload(n: Notice) -> dict[str, Any]:
    href = n.href if n.href is None or len(n.href) <= HREF_MAX else None
    title = f"{n.title} · {n.creator}" if n.creator else n.title
    out = {"v": 1, "tag": n.tag, "title": _cap(title, TITLE_MAX), "body": _cap(n.body), "href": href,
           "type": n.raw_type, "account_id": n.account_id, "icon": ICON}
    if not n.account_id:
        del out["account_id"]
    if n.at_ms is not None:
        out["at"] = n.at_ms
    if n.new_sub:
        out["sub"] = 1
    return out


def creator_marks(creators: list[tuple[str, str, str]]) -> dict[str, str]:
    seen: dict[str, int] = {}
    for _aid, name, _plat in creators:
        seen[name] = seen.get(name, 0) + 1
    return {aid: f"{name} · {plat}" for aid, name, plat in creators if seen[name] > 1}


def urgency(n: Notice) -> str:
    return "high" if n.type_key in MONEY else "normal"
