from __future__ import annotations

import json
from pathlib import Path

import accounts
import platforms

MARKER = "twin_capture.json"


def _twin_capture(adir: Path, platform: str) -> bool:
    try:
        doc = json.loads((adir / MARKER).read_text())
    except (OSError, ValueError):
        return False
    return (isinstance(doc, dict) and doc.get("platform") == platform
            and isinstance(doc.get("account_id"), str) and doc["account_id"] == adir.name)


def copied_sessions(sessions_dir: Path, accounts_dir: Path) -> list[str]:
    bad = [f"legacy:{p.name}" for p in sorted(sessions_dir.glob("session_*.json"))] if sessions_dir.is_dir() else []
    if not accounts_dir.is_dir():
        return bad
    for adir in sorted(p for p in accounts_dir.iterdir() if p.is_dir()):
        for p in platforms.ALL:
            has_session = (adir / p.session_file).exists() or (
                p is platforms.ONLYFANS and any(adir.glob("session_*.json")))
            if has_session and not _twin_capture(adir, p.key):
                bad.append(f"{p.key}:{adir.name}")
    return bad


def boot_check() -> None:
    bad = copied_sessions(accounts.SESSIONS_DIR, accounts.ACCOUNTS_DIR)
    if bad:
        raise SystemExit(f"twin: refusing to start: session folder(s) {', '.join(bad)} are not twin-only captures "
                         f"(no matching {MARKER}); a twin never uses a live session")
