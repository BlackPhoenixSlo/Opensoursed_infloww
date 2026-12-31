#!/usr/bin/env python3
"""Page the owner's own Telegram Saved Messages when a site is down. Nothing else is ever sent there.

  check          one probe round (systemd timer, every minute)
  test           send one test message
  login-start    ask Telegram for a login code (stdin: phone)
  login-finish   finish the login (stdin: code, then the 2FA password or an empty line)
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

DOWN_AFTER_S = 180
REPEAT_S = 1800
TOUCH_S = 86400
REMINDER_S = 15
GAP_S = 240
STATE_DIR = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/site-alarm"))


def sites(raw: str) -> dict[str, list[str]]:
    """`AE=https://a/login|https://a/livez App=https://b/login` → name → urls; one bad url = site down."""
    return {name: urls.split("|") for name, urls in (part.split("=", 1) for part in raw.split())}


def probe(url: str) -> str | None:
    req = urllib.request.Request(url, headers={"User-Agent": "site-alarm"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return None if r.status < 400 else f"error {r.status}"
    except urllib.error.HTTPError as e:
        return f"error {e.code}"
    except Exception:
        return "no answer"


def mins(seconds: float) -> str:
    m = max(1, round(seconds / 60))
    return f"{m} min" if m < 120 else f"{m // 60} h {m % 60} min"


def step(site: dict, name: str, error: str | None, now: float) -> tuple[dict, str | None]:
    """(new state, message to send). A blip under DOWN_AFTER_S says nothing."""
    if error is None:
        if site.get("paged"):
            return {}, f"✅ {name} is back. It was down {mins(now - site['since'])}."
        return {}, None
    site = {**site, "since": site.get("since", now)}
    down = now - site["since"]
    paged = site.get("paged")
    if down < DOWN_AFTER_S or (paged is not None and now - paged < REPEAT_S):
        return site, None
    word = "IS DOWN" if paged is None else "STILL DOWN"
    return {**site, "paged": now}, f"🚨 {name} {word} for {mins(down)} ({error})."


def client():
    from telethon.sync import TelegramClient
    return TelegramClient(str(STATE_DIR / "owner"), int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"],
                          device_model="Site alarm")


def send(text: str | None) -> None:
    c = client()
    c.connect()
    try:
        if not c.is_user_authorized():
            raise RuntimeError("Telegram login is gone, run login-start and login-finish again")
        if text:
            # Telegram never notifies you about your own message; a scheduled one arrives as a reminder and does.
            c.send_message("me", text, schedule=timedelta(seconds=REMINDER_S))
    finally:
        c.disconnect()


def run_round(state: dict, errors: dict[str, str | None], online: bool, now: float, deliver, save) -> Exception | None:
    """A failed `deliver` keeps the old state for that site, so the next round sends it again."""
    if not online:
        return None
    gap = not 0 <= now - state.get("at", 0) <= GAP_S
    seen = {name: {} if gap and "paged" not in site else site for name, site in state.get("sites", {}).items()}
    steps = {name: step(seen.get(name, {}), name, error, now) for name, error in errors.items()}
    out = {"at": now, "touched": state.get("touched", 0),
           "sites": {**seen, **{name: new for name, (new, text) in steps.items() if not text}}}
    save(out)
    failed = None
    for name, (new, text) in steps.items():
        if not text:
            continue
        try:
            deliver(text)
        except Exception as e:
            failed = e
            continue
        out["sites"][name] = new
        out["touched"] = now
        save(out)
    if not failed and now - out["touched"] >= TOUCH_S:
        try:
            deliver(None)
        except Exception as e:
            return e
        out["touched"] = now
        save(out)
    return failed


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text()) if path.exists() else {}
    except ValueError as e:
        print(f"site-alarm: {path} is unreadable, starting from an empty state: {e}", file=sys.stderr)
        return {}


def store(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    tmp.replace(path)


def check() -> int:
    online_check = os.environ.get("ONLINE_CHECK", "").split()
    if not online_check:
        raise SystemExit("site-alarm: ONLINE_CHECK is empty, set it in /etc/site-alarm.env")
    path = STATE_DIR / "state.json"
    todo = sites(os.environ["SITES"])
    with ThreadPoolExecutor(16) as pool:
        found = {name: [pool.submit(probe, u) for u in urls] for name, urls in todo.items()}
        errors = {name: next((e for f in fs if (e := f.result())), None) for name, fs in found.items()}
    online = not all(errors.values()) or any(probe(u) is None for u in online_check)
    failed = run_round(load(path), errors, online, time.time(), send, lambda state: store(path, state))
    print(json.dumps({"errors": errors, "online": online, "failed": repr(failed) if failed else None}))
    return 1 if failed else 0


def login_start() -> int:
    phone = sys.stdin.readline().strip()
    c = client()
    c.connect()
    sent = c.send_code_request(phone)
    (STATE_DIR / "login.json").write_text(json.dumps({"phone": phone, "hash": sent.phone_code_hash}))
    c.disconnect()
    print("code sent:", type(sent.type).__name__)
    return 0


def login_finish() -> int:
    from telethon.errors import SessionPasswordNeededError
    code, password = sys.stdin.readline().strip(), sys.stdin.readline().rstrip("\n")
    pending = STATE_DIR / "login.json"
    p = json.loads(pending.read_text())
    c = client()
    c.connect()
    try:
        try:
            c.sign_in(p["phone"], code, phone_code_hash=p["hash"])
        except SessionPasswordNeededError:
            if not password:
                print("2FA password needed")
                return 2
            c.sign_in(password=password)
        print("logged in:", c.is_user_authorized())
    finally:
        c.disconnect()
    pending.unlink()
    return 0


def main(argv: list[str]) -> int:
    os.umask(0o077)
    cmd = argv[1] if len(argv) == 2 else ""
    if cmd == "test":
        send("🔔 Test: this is how it looks when a site goes down. Nothing is broken.")
        return 0
    run = {"check": check, "login-start": login_start, "login-finish": login_finish}.get(cmd)
    if not run:
        print(__doc__, file=sys.stderr)
        return 2
    return run()


if __name__ == "__main__":
    sys.exit(main(sys.argv))
