#!/usr/bin/env python3
from __future__ import annotations

import os
import sys
import tempfile
import uuid
from pathlib import Path

_TMP_DB = Path(tempfile.gettempdir()) / f"chatterly_adminpw_{uuid.uuid4().hex}.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TMP_DB}"
os.environ["CHATTERLY_DB_URL"] = f"sqlite:///{_TMP_DB}"
os.environ["SHARE_TOKEN"] = ""
os.environ.setdefault("SESSION_SECRET", "test-session-secret-do-not-use-in-prod")
os.environ.setdefault("CHATTER_SESSION_SECRET", "test-chatter-secret-do-not-use-in-prod")
os.environ.pop("ADMIN_PASSWORD", None)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import auth  # noqa: E402


def main() -> None:
    auth._ENV_FILE = Path(tempfile.gettempdir()) / f"no-such-env-{uuid.uuid4().hex}"
    auth.secrets_store.stored = lambda name: ""
    assert auth._read_admin_password() == "velvetvoice"
    os.environ["ADMIN_PASSWORD"] = "set-by-host"
    assert auth._read_admin_password() == "set-by-host"
    print("[ok] admin password default")


if __name__ == "__main__":
    main()
