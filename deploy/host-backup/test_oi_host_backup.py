import datetime as dt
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
def hit(cmd):
    flag = os.environ.get(f"FAKE_RCLONE_FAIL_{cmd.upper()}")
    if flag and (flag == "1" or not Path(flag).exists()):
        if flag != "1":
            Path(flag).write_text("1")
        sys.exit(1)
cmd, *args = sys.argv[1:]
if log_path := os.environ.get("FAKE_RCLONE_LOG"):
    with open(log_path, "a") as lf:
        lf.write(json.dumps([cmd, *args]) + "\n")
if cmd == "config":
    print('{"gdrive":{"token":"x"}}')
elif cmd == "copy":
    hold = os.environ.get("FAKE_RCLONE_HOLD")
    if hold:
        Path(hold + ".started").write_text("1")
        for _ in range(200):
            if Path(hold + ".release").exists():
                break
            time.sleep(0.05)
    hit("copy")
    src, dst = args[-2:]
    local(dst).mkdir(parents=True, exist_ok=True); shutil.copy(src, local(dst))
elif cmd == "lsjson":
    hit("lsjson")
    p = local(args[-1]); b = p.read_bytes()
    h = "0" * 32 if os.environ.get("FAKE_RCLONE_BAD_MD5") else hashlib.md5(b).hexdigest()
    print(json.dumps({"Size": len(b), "Hashes": {"md5": h}}))
elif cmd == "lsf":
    hit("lsf")
    for p in sorted(local(args[-1]).iterdir()):
        if time.time() - p.stat().st_mtime > 7 * 86400: print(p.name)
elif cmd == "deletefile":
    hit("deletefile")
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
    stamp_file = tmp / "state" / "pub-drive-ok"
    assert run(e, "daily", "pub").returncode == 0
    assert len(list(drive.glob("pub-*.tar.zst"))) == 1
    r = run(e, "daily", "pub")
    assert r.returncode == 0 and "skipped" in r.stdout
    assert len(list(drive.glob("pub-*.tar.zst"))) == 1
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    stamp_file.write_text((now - dt.timedelta(hours=16, minutes=20)).strftime("%Y%m%dT%H%M%SZ") + "\n")
    assert "skipped" in run(e, "daily", "pub").stdout
    stamp_file.write_text((now - dt.timedelta(hours=16, minutes=35)).strftime("%Y%m%dT%H%M%SZ") + "\n")
    time.sleep(1)
    assert run(e, "daily", "pub").returncode == 0
    assert len(list(drive.glob("pub-*.tar.zst"))) == 2
    for bad in ("not-a-stamp\n", (now + dt.timedelta(hours=1)).strftime("%Y%m%dT%H%M%SZ") + "\n"):
        stamp_file.write_text(bad)
        time.sleep(1)
        assert run(e, "daily", "pub").returncode == 0
    assert len(list(drive.glob("pub-*.tar.zst"))) == 4


def test_failed_drive_copy_or_bad_md5_leaves_stamp_unwritten_and_retries(env):
    tmp, _, e = env
    drive = tmp / "drive" / "Inflowwww-backups" / "pub"
    stamp_file = tmp / "state" / "pub-drive-ok"
    assert run({**e, "FAKE_RCLONE_FAIL_COPY": "1"}, "daily", "pub").returncode == 1
    assert not stamp_file.exists()
    assert run({**e, "FAKE_RCLONE_BAD_MD5": "1"}, "daily", "pub").returncode == 1
    assert not stamp_file.exists()
    assert run(e, "daily", "pub").returncode == 0
    s = stamp_file.read_text().strip()
    assert s and (drive / f"pub-{s}.tar.zst").exists()


def test_failed_prune_retries_on_next_fire_without_reuploading(env):
    tmp, _, e = env
    drive = tmp / "drive" / "Inflowwww-backups" / "pub"
    drive.mkdir(parents=True)
    old = drive / "pub-20261101T031000Z.tar.zst"
    old.write_text("x")
    week_ago = time.time() - 8 * 86400
    os.utime(old, (week_ago, week_ago))
    r1 = run({**e, "FAKE_RCLONE_FAIL_LSF": "1"}, "daily", "pub")
    assert r1.returncode == 1
    assert old.exists() and (tmp / "state" / "pub-drive-ok").exists()
    assert len(list(drive.glob("pub-*.tar.zst"))) == 2
    r2 = run(e, "daily", "pub")
    assert r2.returncode == 0 and "prune" in r2.stdout
    assert not old.exists() and len(list(drive.glob("pub-*.tar.zst"))) == 1


def test_pending_prune_does_not_prune_new_destination_if_drive_changed(env):
    tmp, _, e = env
    r1 = run({**e, "FAKE_RCLONE_FAIL_LSF": "1"}, "daily", "pub")
    assert r1.returncode == 1 and (tmp / "state" / "pub-drive-prune").exists()
    other = tmp / "drive" / "Other-backups" / "pub"
    other.mkdir(parents=True)
    other_old = other / "pub-20261101T031000Z.tar.zst"
    other_old.write_text("x")
    week_ago = time.time() - 8 * 86400
    os.utime(other_old, (week_ago, week_ago))
    r_fail = run({**e, "OI_HB_DRIVE": "gdrive:Other-backups", "FAKE_RCLONE_FAIL_COPY": "1"}, "daily", "pub")
    assert r_fail.returncode == 1 and other_old.exists()
    r2 = run({**e, "OI_HB_DRIVE": "gdrive:Other-backups"}, "daily", "pub")
    assert r2.returncode == 0 and "prune" not in r2.stdout
    s = (tmp / "state" / "pub-drive-ok").read_text().strip()
    assert (other / f"pub-{s}.tar.zst").exists() and not other_old.exists()


def test_hourly_runs_while_daily_drive_upload_is_in_flight(env):
    tmp, _, e = env
    hold = tmp / "hold"
    p = subprocess.Popen([sys.executable, str(TOOL), "daily", "pub"],
                         env={**e, "FAKE_RCLONE_HOLD": str(hold)}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 10
        while not (tmp / "hold.started").exists():
            assert time.monotonic() < deadline and p.poll() is None
            time.sleep(0.05)
        r = subprocess.run([sys.executable, str(TOOL), "hourly", "pub"], env=e, capture_output=True, text=True, timeout=5)
        assert r.returncode == 0, r.stdout + r.stderr
    finally:
        (tmp / "hold.release").write_text("1")
        out, err = p.communicate(timeout=10)
    assert p.returncode == 0, out + err


def test_bad_name_and_removed_stack_refused_even_with_fresh_stamp(env):
    tmp, _, e = env
    assert run(e, "daily", "pub").returncode == 0
    fresh = (tmp / "state" / "pub-drive-ok").read_text()
    (tmp / "x-drive-ok").write_text(fresh)
    assert run(e, "hourly", "../x").returncode == 1
    assert run(e, "daily", "../x").returncode == 1
    assert run(e, "weekly", "pub").returncode == 2
    (tmp / "conf" / "pub.env").unlink()
    assert run(e, "daily", "pub").returncode == 1


def test_copy_db_uses_chunked_read_snapshot_and_honors_tuning(tmp_path, monkeypatch):
    import runpy
    import threading

    src = tmp_path / "live.db"
    make_db(src, 300)
    mod = runpy.run_path(str(TOOL), run_name="oi_host_backup_mod")
    seen = []
    real_connect = sqlite3.connect

    class SpyConn(sqlite3.Connection):
        def backup(self, target, **kwargs):
            seen.append((kwargs.get("pages"), kwargs.get("sleep"), kwargs.get("progress") is not None, self.in_transaction))
            return super().backup(target, **kwargs)

    monkeypatch.setattr(mod["sqlite3"], "connect", lambda *a, **kw: real_connect(*a, factory=SpyConn, **kw))
    dst = tmp_path / "copy1.db"
    assert mod["copy_db"](src, dst) == "ok"
    assert seen == [(4096, 0.01, False, True)]
    assert count(dst) == 300
    with sqlite3.connect(dst) as c:
        assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"

    seen.clear()
    monkeypatch.setenv("OI_BACKUP_PAGES", "8")
    monkeypatch.setenv("OI_BACKUP_SLEEP", "0.02")
    monkeypatch.setenv("OI_BACKUP_YIELD_S", "0.001")
    stop = threading.Event()
    writes = [0]

    def writer():
        w = real_connect(src, timeout=30)
        w.execute("PRAGMA journal_mode=wal")
        while not stop.is_set():
            w.execute("INSERT INTO messages VALUES (?)", (writes[0],))
            w.commit()
            writes[0] += 1
            time.sleep(0.002)
        w.close()

    t = threading.Thread(target=writer)
    t.start()
    try:
        dst2 = tmp_path / "copy2.db"
        assert mod["copy_db"](src, dst2) == "ok"
    finally:
        stop.set()
        t.join(timeout=5)
    assert writes[0] > 0
    assert seen == [(8, 0.02, True, True)]
    assert count(dst2) >= 300

    monkeypatch.setenv("OI_BACKUP_PAGES", "0")
    with pytest.raises(ValueError, match="invalid backup tuning"):
        mod["copy_db"](src, tmp_path / "copy3.db")


def test_daily_paces_rclone_upload(env):
    tmp, _, e = env
    log_file = tmp / "rclone.log"
    r = run({**e, "FAKE_RCLONE_LOG": str(log_file)}, "daily", "pub")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = [json.loads(line) for line in log_file.read_text().splitlines()]
    copy_cmd = next(c for c in calls if c[0] == "copy")
    assert "--drive-chunk-size" in copy_cmd and copy_cmd[copy_cmd.index("--drive-chunk-size") + 1] == "128M"
    assert "--tpslimit" in copy_cmd and copy_cmd[copy_cmd.index("--tpslimit") + 1] == "2"
    assert "--tpslimit-burst" in copy_cmd and copy_cmd[copy_cmd.index("--tpslimit-burst") + 1] == "2"
    assert "--drive-pacer-min-sleep" in copy_cmd and copy_cmd[copy_cmd.index("--drive-pacer-min-sleep") + 1] == "200ms"
    assert "--low-level-retries" in copy_cmd and copy_cmd[copy_cmd.index("--low-level-retries") + 1] == "20"


def test_daily_fractional_tpslimit_uses_integer_burst(env):
    tmp, _, e = env
    log_file = tmp / "rclone.log"
    r = run({**e, "FAKE_RCLONE_LOG": str(log_file), "OI_HB_TPSLIMIT": "0.5"}, "daily", "pub")
    assert r.returncode == 0, r.stdout + r.stderr
    calls = [json.loads(line) for line in log_file.read_text().splitlines()]
    copy_cmd = next(c for c in calls if c[0] == "copy")
    assert copy_cmd[copy_cmd.index("--tpslimit") + 1] == "0.5"
    assert copy_cmd[copy_cmd.index("--tpslimit-burst") + 1] == "1"
