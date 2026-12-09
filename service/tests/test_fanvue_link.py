#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import accounts as account_registry  # noqa: E402

_TMP = tempfile.TemporaryDirectory(prefix="fanvue_link_")
account_registry.SESSIONS_DIR = Path(_TMP.name)
account_registry.ACCOUNTS_DIR = Path(_TMP.name) / "accounts"
account_registry.ACTIVE_FILE = Path(_TMP.name) / "active.json"
account_registry.MIGRATED_MARKER = Path(_TMP.name) / ".migrated"

os.environ["ALLOW_ANONYMOUS_ADMIN"] = "1"
_harness.bootstrap()
client = _harness.make_client()

import remote_login  # noqa: E402


def case_remote_login_has_no_fanvue_driver():
    try:
        remote_login.driver("fanvue")
    except ValueError as e:
        assert str(e) == "fanvue links by consent", str(e)
    else:
        raise AssertionError("remote login found a Fanvue driver")


def case_default_remote_login_start_refuses_fanvue():
    r = client.post("/admin/login/remote/start",
                    json={"email": "creator@example.test", "password": "pw", "platform": "fanvue"})
    assert r.status_code == 400, (r.status_code, r.text)
    assert r.json() == {"detail": "fanvue links by consent"}, r.json()


if __name__ == "__main__":
    _harness.run()
