from __future__ import annotations

import contextlib
import dataclasses
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import platforms
from db.engine import null_pool_sync_engine
from db.models import FanvueId
from fake_fanvue import _uuid
from _kind_verdict_seeds import FAN, LAPSED, SEEDS as _BASE_SEEDS

VERDICTS = {
    "fansly": {
        "birthday_message": {"run": "same"},
        "expired_message": {"run": "gated:platform_lacks:lapse_detection",
                            "forced": "gated:platform_lacks:lapse_detection",
                            "dry": "gated:platform_lacks:lapse_detection"},
        "expiry_message": {"run": "gated:platform_lacks:renewal_state",
                           "forced": "gated:platform_lacks:renewal_state",
                           "dry": "gated:platform_lacks:renewal_state"},
        "resubscribe_message": {"run": "gated:platform_lacks:return_detection",
                                "forced": "gated:platform_lacks:return_detection",
                                "dry": "gated:platform_lacks:return_detection"},
    },
    "onlyfans": {
        "birthday_message": {"run": "same"},
        "expired_message": {"run": "same", "forced": "same", "dry": "same"},
        "expiry_message": {"run": "same", "forced": "same", "dry": "same"},
        "resubscribe_message": {"run": "same", "forced": "same", "dry": "same"},
    },
    "fanvue": {
        "birthday_message": {"run": "same"},
        "expired_message": {"run": "gated:platform_lacks:lapse_detection",
                            "forced": "gated:platform_lacks:lapse_detection",
                            "dry": "gated:platform_lacks:lapse_detection"},
        "expiry_message": {"run": "gated:platform_lacks:renewal_state",
                           "forced": "gated:platform_lacks:renewal_state",
                           "dry": "gated:platform_lacks:renewal_state"},
        "resubscribe_message": {"run": "gated:platform_lacks:return_detection",
                                "forced": "gated:platform_lacks:return_detection",
                                "dry": "gated:platform_lacks:return_detection"},
    },
    "privacy": {"birthday_message": {"run": "same"},
                "expired_message": {"run": "gated:platform_lacks:lapse_detection",
                                    "forced": "gated:platform_lacks:lapse_detection",
                                    "dry": "gated:platform_lacks:lapse_detection"},
                "expiry_message": {"run": "gated:platform_lacks:renewal_state",
                                   "forced": "gated:platform_lacks:renewal_state",
                                   "dry": "gated:platform_lacks:renewal_state"},
                "resubscribe_message": {"run": "gated:platform_lacks:return_detection",
                                        "forced": "gated:platform_lacks:return_detection",
                                        "dry": "gated:platform_lacks:return_detection"}},
}


def _paths(fan: int) -> dict:
    return {"run": {}, "forced": {"force_ids": [fan]}, "dry": {"dry_run": True}}


PAYLOADS = {
    "birthday_message": {"run": {}},
    "expired_message": _paths(LAPSED),
    "expiry_message": _paths(int(FAN)),
    "resubscribe_message": _paths(int(FAN)),
}

_SENT = ("table:chats", "table:fans", "table:lifecycle_message_claims", "table:messages")
_FOLLOWED = ("follow_user", "table:follow_log", "table:follow_ping_state")
_CRAWLED = ("table:subscriber_crawl", "table:subscriber_snapshot")


def _effects(*parts: str) -> tuple[str, ...]:
    return tuple(sorted(parts))


_SENT_OF = _effects("send_message", *_SENT)
ONE_SEND = {"fansly": _effects("POST /message", *_SENT), "onlyfans": _SENT_OF,
            "fanvue": _effects("POST /v1/chats/{uuid}/message", *_SENT)}

SAME_EFFECTS = {
    "fansly": {"birthday_message": {"run": ONE_SEND["fansly"]}},
    "fanvue": {"birthday_message": {"run": ONE_SEND["fanvue"]}},
    "privacy": {"birthday_message": {"run": _effects("socket message", *_SENT, "table:send_ops")}},
    "onlyfans": {
        "birthday_message": {"run": _SENT_OF},
        "expired_message": {"run": _effects(*_SENT_OF, *_FOLLOWED, *_CRAWLED),
                            "forced": _effects(*_SENT_OF, *_FOLLOWED),
                            "dry": _CRAWLED},
        **{kind: {"run": _effects(*_SENT_OF, *_CRAWLED), "forced": _SENT_OF,
                  "dry": _CRAWLED}
           for kind in ("expiry_message", "resubscribe_message")},
    },
}


SEEDS = {(kind, branch): _BASE_SEEDS[(kind, "run")] for kind, branches in PAYLOADS.items() for branch in branches if branch != "run"}


def _fanvue_ending(fake, aid) -> None:
    now = datetime.now(timezone.utc)
    fake.subscribe(aid, _uuid(0xF, 0x900), now - timedelta(days=29), now + timedelta(hours=12), auto_renew=False)


FANVUE_FAKE_STATE = {("expiry_message", b): _fanvue_ending for b in ("run", "dry")}

_LIFTED = {"expiry_message": {"run": "same", "forced": "same", "dry": "same"}}
_LIFTED_SAME_EFFECTS = {"expiry_message": {"run": _effects(*ONE_SEND["fanvue"], *_CRAWLED), "forced": ONE_SEND["fanvue"],
                                           "dry": _CRAWLED}}


@contextlib.contextmanager
def renewal_state_lifted():
    fv = dataclasses.replace(platforms.FANVUE, lacks=platforms.FANVUE.lacks - {platforms.Lack.RENEWAL_STATE})
    with patch.dict(platforms._BY_KEY, {"fanvue": fv}), patch.object(platforms, "FANVUE", fv):
        yield fv


@contextlib.contextmanager
def lapse_return_lifted(*, confirm_empty: bool = True):
    fv = dataclasses.replace(platforms.FANVUE, confirms_empty_active_roster=confirm_empty,
                             lacks=platforms.FANVUE.lacks - {platforms.Lack.LAPSE_DETECTION,
                                                             platforms.Lack.RETURN_DETECTION})
    with patch.dict(platforms._BY_KEY, {"fanvue": fv}), patch.object(platforms, "FANVUE", fv):
        yield fv


_FANVUE_LAPSED = _uuid(0xF, 0x907)


def _fanvue_lapsed(fake, aid) -> None:
    fake.add_fan(aid, _FANVUE_LAPSED, "lapsed", "Lapsed")
    with null_pool_sync_engine().begin() as con:
        con.execute(FanvueId.__table__.insert().values(account_id=aid, kind="fan", uuid=_FANVUE_LAPSED, alias=LAPSED))


def _fanvue_back(fake, aid) -> None:
    now = datetime.now(timezone.utc)
    fake.subscribe(aid, _uuid(0xF, 0x900), now - timedelta(hours=1), now + timedelta(days=30))


FANVUE_FAKE_STATE.update({**{("expired_message", b): _fanvue_lapsed for b in ("run", "forced", "dry")},
                          **{("resubscribe_message", b): _fanvue_back for b in ("run", "dry")}})

_LAPSE_LIFTED = {"expired_message": {"run": "same", "forced": "same", "dry": "same"}}
_LAPSE_LIFTED_SAME_EFFECTS = {"expired_message": {"run": _effects(*ONE_SEND["fanvue"], "table:subscriber_crawl"),
                                                  "forced": ONE_SEND["fanvue"], "dry": ("table:subscriber_crawl",)}}
_RETURN_LIFTED = {"resubscribe_message": {"run": "same", "forced": "same", "dry": "same"}}
_RETURN_LIFTED_SAME_EFFECTS = {"resubscribe_message": {"run": _effects(*ONE_SEND["fanvue"], *_CRAWLED),
                                                       "forced": ONE_SEND["fanvue"], "dry": _CRAWLED}}


@contextlib.contextmanager
def lapse_detection_lifted():
    fv = dataclasses.replace(platforms.FANVUE, confirms_empty_active_roster=True,
                             lacks=platforms.FANVUE.lacks - {platforms.Lack.LAPSE_DETECTION})
    with patch.dict(platforms._BY_KEY, {"fanvue": fv}), patch.object(platforms, "FANVUE", fv):
        yield fv
