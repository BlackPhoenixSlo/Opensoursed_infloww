import json
import os
import sqlite3
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

TOOL = Path(__file__).with_name("oi-host-backup")
FAKE_RCLONE = r"""
import hashlib, json, os, shutil, sys, time
from pathlib import Path
root = Path(os.environ["FAKE_DRIVE"])
def local(r): return root / r.split(":", 1)[1]
cmd, *args = sys.argv[1:]
if cmd == "config":
    print('{"gdrive":{"token":"x"}}')
elif cmd == "copy":
    src, dst = args[-2:]
    local(dst).mkdir(parents=True, exist_ok=True); shutil.copy(src, local(dst))
elif cmd == "lsjson":
    p = local(args[-1]); b = p.read_bytes()
    print(json.dumps({"Size": len(b), "Hashes": {"md5": hashlib.md5(b).hexdigest()}}))
elif cmd == "lsf":
    for p in sorted(local(args[-1]).iterdir()):
        if time.time() - p.stat().st_mtime > 7 * 86400: print(p.name)
elif cmd == "deletefile":
    local(args[-1]).unlink()
"""


def make_db(p: Path, rows: int) -> None:
    with sqlite3.connect(p) as c:
        c.execute("PRAGMA journal_mode=wal")
        c.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER)")
        c.executemany("INSERT INTO messages VALUES (?)", [(i,) for i in range(rows)])


@pytest.fixture
def env(tmp_path):
    stack = tmp_path / "stack"
    (stack / "service" / "data").mkdir(parents=True)
    (stack / "service" / "secrets").mkdir()
    (stack / "service" / "secrets" / "k").write_text("s")
    (stack / ".env").write_text("A=1\n")
    (stack / "service" / "data" / "lane_config.json").write_text("{}")
    (stack / "service" / "data" / "scenarios").mkdir()
    (stack / "service" / "data" / "scenarios" / "big.json").write_text("x")
    make_db(stack / "service" / "data" / "chatterly.db", 5)
    make_db(stack / "service" / "data" / "chatterly.perf_events.db", 2)
    (stack / "service" / "data" / "empty.db").write_bytes(b"")
    conf = tmp_path / "conf"
    conf.mkdir()
    (conf / "pub.env").write_text(f"STACK_DIR={stack}\n")
    rc = tmp_path / "bin" / "rclone"
    rc.parent.mkdir()
    rc.write_text(f"#!{sys.executable}\n{FAKE_RCLONE}")
    rc.chmod(0o755)
    e = dict(os.environ, OI_HB_CONF=str(conf), OI_HB_OUT=str(tmp_path / "out"), OI_HB_STATE=str(tmp_path / "state"),
             OI_HB_LOCK=str(tmp_path / "lock"), OI_HB_SPARE_GB="0", RCLONE=str(rc),
             FAKE_DRIVE=str(tmp_path / "drive"))
    return tmp_path, stack, e


def run(e, *args):
    return subprocess.run([sys.executable, str(TOOL), *args], env=e, capture_output=True, text=True)


def count(db: Path) -> int:
    with sqlite3.connect(db) as c:
        return c.execute("select count(*) from messages").fetchone()[0]


def test_hourly_copies_every_db_and_stamps(env):
    tmp, _, e = env
    r = run(e, "hourly", "pub")
    assert r.returncode == 0, r.stdout + r.stderr
    out = tmp / "out" / "pub"
    assert sorted(p.name for p in out.iterdir()) == ["chatterly.db", "chatterly.perf_events.db"]
    assert count(out / "chatterly.db") == 5
    assert (tmp / "state" / "pub-hourly-ok").read_text().strip()


def test_bad_copy_keeps_previous_good_copy(env):
    tmp, stack, e = env
    assert run(e, "hourly", "pub").returncode == 0
    (tmp / "state" / "pub-hourly-ok").unlink()
    make_db(stack / "service" / "data" / "chatterly.db", 3)
    shim = tmp / "shim.py"
    shim.write_text(f"import runpy, sqlite3, sys\nsys.argv = [{str(TOOL)!r}] + sys.argv[1:]\n"
                    "g = runpy.run_path(sys.argv[0], run_name='x')\n"
                    "g['check'].__globals__['check'] = lambda db: 'row 1 missing from index'\n"
                    "sys.exit(g['main'](sys.argv))\n")
    r = subprocess.run([sys.executable, str(shim), "hourly", "pub"], env=e, capture_output=True, text=True)
    assert r.returncode == 1 and "FAIL pub integrity_check" in r.stdout
    assert count(tmp / "out" / "pub" / "chatterly.db") == 5
    assert not (tmp / "state" / "pub-hourly-ok").exists()
    assert not list((tmp / "out" / "pub").glob(".*"))


def test_daily_uploads_verified_bundle_and_prunes_only_old_own_files(env):
    tmp, _, e = env
    drive = tmp / "drive" / "Inflowwww-backups" / "pub"
    drive.mkdir(parents=True)
    old, other, recent = drive / "pub-20261101T031000Z.tar.zst", drive / "notes.txt", drive / "pub-20261211T031000Z.tar.zst"
    for p in (old, other, recent):
        p.write_text("x")
    week_ago = time.time() - 8 * 86400
    os.utime(old, (week_ago, week_ago))
    os.utime(other, (week_ago, week_ago))
    r = run(e, "daily", "pub")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not old.exists() and other.exists() and recent.exists()
    new = [p for p in drive.glob("pub-*.tar.zst") if p != recent]
    assert len(new) == 1
    names = subprocess.run(["sh", "-c", f"zstd -dc {new[0]} | tar -tf -"], capture_output=True, text=True).stdout
    got = set(names.split())
    assert {"manifest.json", "chatterly.db", "chatterly.perf_events.db", ".env",
            "service/secrets/k", "service/data/lane_config.json"} <= got
    assert not any("scenarios" in n or n.endswith("-wal") for n in got)
    assert (tmp / "state" / "pub-drive-ok").exists()
    assert not list((tmp / "out" / "pub").glob(".drive-*"))


def test_daily_skips_while_drive_copy_fresh_and_retries_when_stale(env):
    tmp, _, e = env
    drive = tmp / "drive" / "Inflowwww-backups" / "pub"
    assert run(e, "daily", "pub").returncode == 0
    assert len(list(drive.glob("pub-*.tar.zst"))) == 1
    r = run(e, "daily", "pub")
    assert r.returncode == 0 and "skipped" in r.stdout
    assert len(list(drive.glob("pub-*.tar.zst"))) == 1
    (tmp / "state" / "pub-drive-ok").write_text("20261101T031000Z\n")
    time.sleep(1)
    assert run(e, "daily", "pub").returncode == 0
    assert len(list(drive.glob("pub-*.tar.zst"))) == 2


def test_bad_name_refused(env):
    _, _, e = env
    assert run(e, "hourly", "../x").returncode == 1
    assert run(e, "weekly", "pub").returncode == 2
