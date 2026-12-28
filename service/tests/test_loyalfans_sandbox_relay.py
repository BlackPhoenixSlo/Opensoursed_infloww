#!/usr/bin/env python3
from __future__ import annotations

import _harness  # noqa: F401

import contextlib
import os
import re
import runpy
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "scripts" / "loyalfans-sandbox-relay.py"
sys.path.insert(0, str(ROOT / "scripts"))

from loyalfans_sandbox_proof import CREATOR, OUR_FAN, write_people  # noqa: E402

HOME = Path(tempfile.mkdtemp(prefix="lf-relay-"))
GOOD = write_people(HOME / "people.json")


def env(**over: str) -> dict[str, str]:
    kept = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "CHATTERLY_DB_URL", "LOYALFANS_SANDBOX_FILE")}
    return {**kept, "TMPDIR": str(HOME), "CHATTERLY_TEST_MODE": "1", **over}


def database(name: str) -> str:
    return f"sqlite+aiosqlite:///{HOME / name}"


def start(*args: str, **over: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(LAUNCHER), *args], env=env(**over), capture_output=True, text=True,
                          timeout=240, check=False)


def not_started(got: subprocess.CompletedProcess[str], why: str) -> None:
    said = got.stderr.strip().splitlines()[-1]
    assert got.returncode == 2 and said.startswith("not started: ") and why in said, (got.returncode, got.stderr[-600:])
    assert "Traceback" not in got.stderr
    assert not any(w in got.stdout + got.stderr for w in (OUR_FAN, CREATOR)), got.stderr


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as s:
        return s.getsockname()[1]


def case_a_bad_private_file_stops_the_start() -> None:
    db = database("bad.db")
    not_started(start("--port", "1", DATABASE_URL=db), "no private file")
    not_started(start("--port", "1", "--people", str(HOME / "missing"), DATABASE_URL=db), "missing")
    not_started(start("--port", "1", "--people", str(HOME), DATABASE_URL=db), "not a plain file")
    loose = write_people(HOME / "loose.json")
    loose.chmod(0o644)
    not_started(start("--port", "1", LOYALFANS_SANDBOX_FILE=str(loose), DATABASE_URL=db), "mode 0600")
    empty = write_people(HOME / "empty.json")
    empty.write_text("")
    not_started(start("--port", "1", "--people", str(empty), DATABASE_URL=db), "empty")
    same = write_people(HOME / "same.json", creator_uid=OUR_FAN)
    not_started(start("--port", "1", "--people", str(same), DATABASE_URL=db), "same uid twice")
    not_started(start("--people", str(GOOD), DATABASE_URL=db), "--port")
    assert not (HOME / "bad.db").exists()


def case_the_real_database_is_never_opened() -> None:
    for over in ({}, {"DATABASE_URL": ""}, {"DATABASE_URL": "nonsense"}, {"DATABASE_URL": database("chatterly.db")},
                 {"DATABASE_URL": f"sqlite+aiosqlite:///{ROOT}/service/chatterly.db"},
                 {"DATABASE_URL": "postgresql+asyncpg://h/x"},
                 {"DATABASE_URL": f"sqlite+aiosqlite:///file:{ROOT}/service/chatterly.db?uri=true"}):
        not_started(start("--port", "1", "--people", str(GOOD), **over), "throwaway")


def case_migrations_follow_the_throwaway_database() -> None:
    launcher = runpy.run_path(str(LAUNCHER), run_name="launcher")
    there = {"DATABASE_URL": "sqlite+aiosqlite:////tmp/madeup.db", "CHATTERLY_DB_URL": "sqlite:////tmp/elsewhere.db"}
    with patch.dict(os.environ, there):
        launcher["_throwaway_database"]()
        assert os.environ["CHATTERLY_DB_URL"] == "sqlite:////tmp/madeup.db"


def _held(first: str, why: str, **over: str) -> None:
    code = f"""
import pathlib, runpy, sys
sys.path[:0] = [{str(LAUNCHER.parent)!r}, {str(ROOT / "service")!r}]
import accounts
import loyalfans_sandbox_fence as f
def no(*a, **k): raise f.NoStart("made to fail")
def crash(*a, **k): raise RuntimeError({OUR_FAN!r})
{first}
sys.argv = ["x", "--port", "1", "--people", {str(GOOD)!r}]
try:
    runpy.run_path({str(LAUNCHER)!r}, run_name="__main__")
except SystemExit as e:
    code = e.code
assert "server" not in sys.modules and "uvicorn" not in sys.modules
sys.exit(code)
"""
    not_started(subprocess.run([sys.executable, "-c", code], env=env(**{"DATABASE_URL": database("held.db"), **over}),
                               capture_output=True, text=True, timeout=120, check=False), why)


def case_a_failed_check_never_imports_the_server() -> None:
    for target in ('f.Fence, "check"', 'f.Fence, "install"', 'f, "check_client"', 'f, "check_stored"'):
        _held(f"setattr({target}, no)", "made to fail")


def case_an_unforeseen_error_in_a_check_is_one_fixed_sentence() -> None:
    for target in ('f, "read_people"', 'f.Fence, "check"', 'f, "check_stored"'):
        _held(f"setattr({target}, crash)", "a check failed in a way nobody foresaw")


def case_stored_strangers_stop_the_start_before_the_server() -> None:
    folder = HOME / "stored" / "accounts"
    (folder / "MADEUP-other").mkdir(parents=True)
    here = f"accounts.ACCOUNTS_DIR = pathlib.Path({str(folder)!r})"
    _held(here, "another account is stored")
    shutil.rmtree(folder / "MADEUP-other")
    (folder.parent / "session_1.json").write_text("{}")
    _held(here, "loose session file")
    (folder.parent / "session_1.json").unlink()
    with contextlib.closing(sqlite3.connect(HOME / "strangers.db")) as db, db:
        db.execute("CREATE TABLE accounts (id TEXT)")
        db.execute("INSERT INTO accounts VALUES ('MADEUP-other')")
    _held(here, "the database holds another account", DATABASE_URL=database("strangers.db"))


def case_a_good_start_serves_on_loopback_behind_the_fence() -> None:
    port = free_port()
    log = HOME / "serve.log"
    empty = HOME / "good" / "accounts"
    empty.mkdir(parents=True)
    code = f"""
import pathlib, runpy, sys
sys.path[:0] = [{str(LAUNCHER.parent)!r}, {str(ROOT / "service")!r}]
import accounts
accounts.SESSIONS_DIR, accounts.ACCOUNTS_DIR = pathlib.Path({str(empty.parent)!r}), pathlib.Path({str(empty)!r})
sys.argv = ["x", "--port", {str(port)!r}, "--people", {str(GOOD)!r}]
runpy.run_path({str(LAUNCHER)!r}, run_name="__main__")
"""
    with log.open("w") as out:
        child = subprocess.Popen([sys.executable, "-c", code],
                                 env=env(DATABASE_URL=database("serve.db"),
                                         CHATTERLY_DB_URL=f"sqlite:///{HOME / 'elsewhere.db'}"),
                                 stdout=out, stderr=subprocess.STDOUT)
    try:
        end = time.monotonic() + 90
        while True:
            assert child.poll() is None and time.monotonic() < end, log.read_text()[-1500:]
            with contextlib.suppress(OSError):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/auth/me", timeout=2) as r:
                    assert r.status == 200
                    break
            time.sleep(0.2)
        said = log.read_text()
        assert said.index("fence up; allowed calls:") < said.index("Uvicorn running on http://127.0.0.1:"), said[:900]
        assert "send-message" not in said and not any(w in said for w in (OUR_FAN, CREATOR))
        assert (HOME / "serve.db").exists() and not (HOME / "elsewhere.db").exists()
    finally:
        child.terminate()
        child.wait(30)


def case_the_offline_proof_counts_nothing_for_other_fans() -> None:
    got = start("--offline-proof")
    assert got.returncode == 0, got.stderr[-1500:]
    for line in ("calls that reached the fake for another fan: 0", "rows of other fans in the database: 0"):
        assert line in got.stdout.splitlines(), got.stdout
    assert re.search(r"^calls that reached the fake: [1-9]\d*, not on the allowed list: 0$", got.stdout, re.M), got.stdout
    assert "made up" in got.stdout.splitlines()[0], got.stdout
    assert "platform entry: platforms.LOYALFANS" in got.stdout.splitlines(), got.stdout
    assert "Backfill scanned 1 chat, 0 failed" in got.stdout, got.stdout
    refusals = [line for line in got.stdout.splitlines() if line.startswith("refused ")]
    assert len(refusals) == 10 and all("(LoyalFans sandbox fence: " in line for line in refusals), got.stdout
    assert re.search(r"^rows of our fan in the database: [1-9]", got.stdout, re.M), got.stdout


def case_the_offline_proof_fails_without_the_second_fence() -> None:
    code = f"""
import runpy, sys
sys.path.insert(0, {str(LAUNCHER.parent)!r})
import loyalfans_sandbox_fence as f
f.Fence.adapter_send = lambda self, real, adapter, request, *a, **k: real(adapter, request, *a, **k)
f.Fence.check = lambda self: None
sys.argv = ["x", "--offline-proof"]
runpy.run_path({str(LAUNCHER)!r}, run_name="__main__")
"""
    got = subprocess.run([sys.executable, "-c", code], env=env(), capture_output=True, text=True, timeout=240, check=False)
    assert got.returncode == 1 and "the fence let it through" in got.stderr, (got.returncode, got.stderr[-800:])
    assert "past the one way out: refused" not in got.stdout, got.stdout


if __name__ == "__main__":
    try:
        _harness.run()
    finally:
        shutil.rmtree(HOME, ignore_errors=True)
