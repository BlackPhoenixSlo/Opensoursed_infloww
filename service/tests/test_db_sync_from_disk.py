#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

_TMP = Path(tempfile.gettempdir()) / f"chatterly_syncdisk_{uuid.uuid4().hex}"
_TMP.mkdir()
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP / 'db.sqlite'}"
os.environ["CHATTERLY_DB_URL"] = f"sqlite:///{_TMP / 'db.sqlite'}"
os.environ["SHARE_TOKEN"] = ""
os.environ.setdefault("SESSION_SECRET", "test-session-secret-do-not-use-in-prod")
os.environ.setdefault("CHATTER_SESSION_SECRET", "test-chatter-secret-do-not-use-in-prod")
os.environ.setdefault("ADMIN_PASSWORD", "test-admin-password")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from db import import_legacy, repo  # noqa: E402
from db.engine import init_db  # noqa: E402


# Overlapping syncs both inserted the new proxy label and the second died on UNIQUE proxies.label.
def _slow_accounts(_s, dry_run: bool):
    time.sleep(0.3)
    return 0, 0


async def case_two_syncs_at_once_both_succeed() -> None:
    await init_db()
    f = _TMP / "proxies.json"
    f.write_text(json.dumps({"proxies": [{"label": "custom-a", "scheme": "socks5", "host": "127.0.0.1",
                                          "port": 1080}]}))
    import_legacy.PROXIES_FILE = f
    with patch.object(import_legacy, "import_accounts_and_sessions", _slow_accounts):
        a, b = await asyncio.gather(repo.sync_from_disk(), repo.sync_from_disk())
    assert a["proxies"] == 1 and b["proxies"] == 1, (a, b)


async def case_disk_sync_excludes_purge_before_reading_session_files() -> None:
    registry = _TMP / "accounts"
    creator = registry / "sync-creator"
    creator.mkdir(parents=True)
    metadata = creator / "meta.json"
    metadata.write_text(json.dumps({"nickname": "sync"}))
    read = Path.read_text
    purge_excluded = None

    def read_meta(path, *args, **kwargs):
        nonlocal purge_excluded
        if path == metadata:
            with closing(sqlite3.connect(_TMP / "db.sqlite", timeout=0)) as conn:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    assert exc.sqlite_errorcode == sqlite3.SQLITE_BUSY
                    purge_excluded = True
                else:
                    purge_excluded = False
        return read(path, *args, **kwargs)

    with patch.object(import_legacy, "ACCOUNTS_DIR", registry), \
            patch.object(import_legacy, "PROXIES_FILE", _TMP / "no-proxies.json"), \
            patch.object(Path, "read_text", read_meta):
        result = await repo.sync_from_disk()
    assert result["accounts"] == 1, result
    assert purge_excluded, "purge could start after the sync began reading the directory"


async def main() -> None:
    await case_two_syncs_at_once_both_succeed()
    await case_disk_sync_excludes_purge_before_reading_session_files()
    print("all cases passed")


if __name__ == "__main__":
    asyncio.run(main())
