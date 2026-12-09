#!/usr/bin/env python3
"""Read the Fanvue fake of a `drive.py up --fanvue` run.

    fanvue_demo.py creator-id     the synthetic Fanvue Creator's UUID
    fanvue_demo.py fan-name       a fan name only the fake holds
    fanvue_demo.py calls [--timed]
                                  METHOD /path of every call the Relay sent the fake, in order; --timed: each line
                                  starts with its wall time and the path carries its query
    fanvue_demo.py say fan|creator TEXT [--extra JSON] [--photo] [--fan UUID] [--type BROADCAST]
                                  add a message to the fake's first fan chat (--fan: that fan's), as the fan or as the
                                  Creator on Fanvue; --photo attaches one image to it
    fanvue_demo.py unread         the Creator marks the first fan chat unread on Fanvue
    fanvue_demo.py chat           the fake's own state of the first fan chat (isRead, unreadMessagesCount, isMuted)
    fanvue_demo.py note [TEXT]    the fake's note and nickname on the first fan chat; TEXT first sets that note, as the
                                  Creator on Fanvue
    fanvue_demo.py fail STATUS notes|nickname|messages|token|earnings|promotions [TIMES]
                                  the fake answers STATUS to the next TIMES (default 1) calls on the first fan chat's
                                  notes (GET and PUT), chat (nickname PATCH) or thread (GET messages) path, on the
                                  Creator's promotions, or on the Earnings feed (its body carries an error code, a
                                  message and a fan, none of which may reach the relay log or the dashboard); token:
                                  the next TIMES refreshes answer STATUS with a malformed token (pair with expire; 3 in
                                  a row kill the grant)
    fanvue_demo.py earn SOURCE GROSS NET [TOTAL] [--pending] [--unbought] [--extra JSON]
                                  add an Earnings feed row bought by that fan, now (cents); the relay banks it when
                                  VERIFY_APP_FANVUE_BANK names its kind; --pending: status pendingBalance; --extra:
                                  fields laid over the row (tipContext, experienceUuid, "user": null, ...); a `message`
                                  row with a messageUuid also sets that message's purchasedAt, unless --unbought
                                  (VERIFY_APP_FANVUE_RENEWAL_JOIN=FIELD on `up`: a `renewal` row with FIELD maps to rebill)
    fanvue_demo.py clear          every Earnings feed row of the Creator turns availableForPayout
    fanvue_demo.py llm-calls      every LLM call the Relay made, when `up` ran with VERIFY_APP_FANVUE_LLM=TEXT
                                  (each call answers TEXT, no key and no network)
    fanvue_demo.py roster lapse|back|renew-on|renew-off|ends HOURS [--fan UUID]
                                  the first fan's (or UUID's) subscription on the fake: drops off the roster, subscribes
                                  again now for 30 days, turns auto-renew on/off, or moves its period end to HOURS from now;
                                  VERIFY_APP_FANVUE_ROSTER_LIFT=1 on `up`
                                  lifts the three renewal Lacks and confirms an empty roster in that relay only;
                                  VERIFY_APP_FANVUE_CONFIRM_EMPTY=1 on `up` confirms an empty roster only (Lacks held);
                                  VERIFY_APP_FANVUE_LIFT=UNREAD_TOTAL,WALL_MEDIA,PROMOTION_TYPE on `up` lifts the named
                                  Lacks in that relay only
    fanvue_demo.py native [TRIGGER ...]
                                  the Creator's enabled Fanvue automated-message triggers (none: all off)
    fanvue_demo.py expire [UUID]  the fake forgets that Creator's access tokens (default: the pre-linked one); the
                                  next read answers 401 and the relay refreshes

A relay restarted on the same run replays every `say` with its own uuid and time; other injects are not replayed.

Run selection: --run <id>, else $VERIFY_APP_RUN, else the newest verify-app run.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dataset import Dataset

CALLS = "fanvue-calls.log"
TIMED = "fanvue-calls-timed.log"
DEMO = "fanvue-demo.json"
INJECT = "fanvue-inject.jsonl"
LLM_CALLS = "llm-calls.log"


def demo(tmp: Path) -> dict[str, str]:
    return json.loads((tmp / DEMO).read_text())


def add(d: Dataset, tmp: Path) -> str:
    x = demo(tmp)
    d.creators.append({
        "id": x["creator"], "name": x["nickname"], "username": "novarae", "nickname": x["nickname"],
        "color": "#6d28d9", "target_cents": 0, "created_at": d.now, "platform": "fanvue",
    })
    return x["creator"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["creator-id", "fan-name", "calls", "llm-calls", "say", "earn", "clear", "consent",
                                    "chat", "note", "fail", "roster", "expire", "unread", "native"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--extra")
    ap.add_argument("--photo", action="store_true")
    ap.add_argument("--pending", action="store_true")
    ap.add_argument("--unbought", action="store_true")
    ap.add_argument("--fan")
    ap.add_argument("--type")
    ap.add_argument("--timed", action="store_true")
    ap.add_argument("--run")
    a = ap.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "verify-app"))
    from drive import pick_run, state

    run = pick_run(a.run)
    tmp = Path(state(run).get("tmp") or "")
    if not (tmp / DEMO).exists():
        sys.exit(f"run {run.name} serves no Fanvue fake (stopped, or not `up --fanvue`)")
    if a.cmd == "say":
        who, text = a.args
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"from": who, "text": text, "extra": json.loads(a.extra) if a.extra else None,
                                "photo": a.photo, "fan": a.fan, "type": a.type, "uuid": str(uuid.uuid4()),
                                "at": datetime.now(timezone.utc).isoformat()}) + "\n")
    elif a.cmd == "fail":
        status, what, *times = a.args
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"fail": [int(status), what, int(times[0]) if times else 1]}) + "\n")
    elif a.cmd == "earn":
        source, *cents = a.args
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"earn": [source, *map(int, cents)], "pending": a.pending, "unbought": a.unbought,
                                "extra": json.loads(a.extra) if a.extra else None}) + "\n")
    elif a.cmd == "roster":
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"roster": a.args[0], "hours": float(a.args[1]) if a.args[1:] else None,
                                "fan": a.fan}) + "\n")
    elif a.cmd == "native":
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"native": a.args}) + "\n")
    elif a.cmd == "unread":
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"unread": True}) + "\n")
    elif a.cmd == "clear":
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"clear": True}) + "\n")
    elif a.cmd == "expire":
        with (tmp / INJECT).open("a") as f:
            f.write(json.dumps({"expire": a.args[0] if a.args else None}) + "\n")
    elif a.cmd in ("consent", "chat", "note"):
        out = tmp / f"fanvue-{a.cmd}-{time.time_ns()}.out"
        with (tmp / INJECT).open("a") as f:
            if a.cmd == "consent":
                ask = {"consent": a.args[0]}
            elif a.cmd == "note":
                ask = {"note": a.args[0] if a.args else None}
            else:
                ask = {"chat": True}
            f.write(json.dumps({**ask, "out": str(out)}) + "\n")
        for _ in range(40):
            if out.exists():
                print(out.read_text())
                return
            time.sleep(0.25)
        sys.exit(f"the fake never answered the {a.cmd}")
    elif a.cmd in ("calls", "llm-calls"):
        log = tmp / (LLM_CALLS if a.cmd == "llm-calls" else TIMED if a.timed else CALLS)
        print(log.read_text() if log.exists() else "", end="")
    else:
        print(demo(tmp)["creator" if a.cmd == "creator-id" else "fan_name"])


if __name__ == "__main__":
    main()
