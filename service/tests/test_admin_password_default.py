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
    import secrets_store
    auth._ENV_FILE = Path(tempfile.gettempdir()) / f"no-such-env-{uuid.uuid4().hex}"
    orig_stored = auth.secrets_store.stored
    try:
        auth.secrets_store.stored = lambda name: ""
        assert auth._read_admin_password() == "velvetvoice"
        os.environ["ADMIN_PASSWORD"] = "set-by-host"
        assert auth._read_admin_password() == "set-by-host"
    finally:
        auth.secrets_store.stored = orig_stored
        os.environ.pop("ADMIN_PASSWORD", None)

    corrupt = Path(tempfile.gettempdir()) / f"corrupt-secrets-{uuid.uuid4().hex}.json"
    corrupt.write_text("{not-json", encoding="utf-8")
    orig_path = secrets_store._PATH
    orig_cache = secrets_store._CACHE
    try:
        secrets_store._PATH = corrupt
        secrets_store._CACHE = None
        try:
            auth._read_admin_password()
            raise AssertionError("corrupt secrets.json must not fall back to default admin password")
        except secrets_store.SecretsStoreReadError:
            pass
    finally:
        secrets_store._PATH = orig_path
        secrets_store._CACHE = orig_cache
        corrupt.unlink(missing_ok=True)

    updated = Path(tempfile.gettempdir()) / f"unreadable-secrets-{uuid.uuid4().hex}.json"
    updated.write_text('{"OTHER_KEY": "x"}', encoding="utf-8")
    try:
        secrets_store._PATH = updated
        secrets_store._CACHE = None
        assert auth._read_admin_password() == "velvetvoice"
        updated.write_text('{"ADMIN_PASSWORD": "real-pw"}', encoding="utf-8")
        orig_open = open
        def fail_open(p, *a, **kw):
            if str(p) == str(updated):
                raise PermissionError("unreadable")
            return orig_open(p, *a, **kw)
        import builtins
        builtins_open = builtins.open
        builtins.open = fail_open
        try:
            try:
                auth._read_admin_password()
                raise AssertionError("unreadable updated secrets.json must not fall back to default")
            except secrets_store.SecretsStoreReadError:
                pass
        finally:
            builtins.open = builtins_open
    finally:
        secrets_store._PATH = orig_path
        secrets_store._CACHE = orig_cache
        updated.unlink(missing_ok=True)
    print("[ok] admin password default")


if __name__ == "__main__":
    main()
