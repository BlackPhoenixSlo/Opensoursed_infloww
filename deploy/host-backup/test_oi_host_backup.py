import datetime as dt
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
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
        if "--min-age" not in args or time.time() - p.stat().st_mtime > 7 * 86400: print(p.name)
elif cmd == "copyto":
    hit("copyto")
    shutil.copy(local(args[-2]), args[-1])
elif cmd == "deletefile":
    hit("deletefile")
    local(args[-1]).unlink()
"""


def make_db(p: Path, rows: int) -> None:
    with closing(sqlite3.connect(p)) as c, c:
        c.execute("PRAGMA journal_mode=wal")
        c.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER)")
        c.executemany("INSERT INTO messages VALUES (?)", [(i,) for i in range(rows)])


@pytest.fixture
def env(tmp_path):
    stack = tmp_path / "stack"
    (stack / "service" / "data").mkdir(parents=True)
    (stack / "service" / "secrets").mkdir()
    (stack / "service" / "secrets" / "k").write_text("s")
    (stack / "service/sessions/nested").mkdir(parents=True)
    (stack / "service/sessions/nested/user.json").write_text("{}")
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


def snapshot(d: Path) -> dict:
    return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in sorted(d.rglob("*")) if p.is_file()}


def restore(e, tmp, *args):
    return run({**e, "TMPDIR": str(tmp / "rt")}, "restore-test", "pub", *args)


def drive_arc(tmp) -> Path:
    return max((tmp / "drive" / "Inflowwww-backups" / "pub").glob("pub-*.tar.zst"))


@pytest.fixture
def backed_up(env):
    tmp, stack, e = env
    assert run(e, "daily", "pub").returncode == 0
    (tmp / "rt").mkdir()
    return tmp, stack, e


def test_restore_test_downloads_newest_and_leaves_stack_and_temp_untouched(backed_up):
    tmp, stack, e = backed_up
    drive = tmp / "drive" / "Inflowwww-backups" / "pub"
    (drive / "pub-20200101T000000Z.tar.zst").write_text("old junk")
    before = snapshot(stack)
    log_file = tmp / "rclone.log"
    r = restore({**e, "FAKE_RCLONE_LOG": str(log_file)}, tmp)
    assert r.returncode == 0, r.stdout + r.stderr
    assert snapshot(stack) == before
    assert list((tmp / "rt").iterdir()) == []
    assert drive_arc(tmp).name in (tmp / "state" / "pub-restore-ok").read_text()
    assert not (tmp / "state" / "pub-restore-fail").exists()
    assert not any(c[0] in ("copy", "deletefile") for c in map(json.loads, log_file.read_text().splitlines()))


def _rewrite(arc: Path, work: Path, mutate) -> None:
    work.mkdir()
    subprocess.run(["sh", "-c", f'zstd -dc "{arc}" | tar -xf - -C "{work}"'], check=True)
    mutate(work)
    arc.unlink()
    subprocess.run(["sh", "-c", f'COPYFILE_DISABLE=1 tar -cf - -C "{work}" . | zstd -q -o "{arc}"'], check=True)


def _corrupt_db(w):
    db = w / "chatterly.db"
    b = bytearray(db.read_bytes())
    b[4096 + 8:4096 + 200] = b"\xff" * 192
    db.write_bytes(bytes(b))


def _wrong_stack(w):
    m = json.loads((w / "manifest.json").read_text())
    m["stack"] = "other"
    (w / "manifest.json").write_text(json.dumps(m))


@pytest.mark.parametrize("damage", ["truncated", "garbage", "bad_db", "no_db", "no_config", "wrong_stack", "symlink"])
def test_restore_test_rejects_bad_copy_with_fail_stamp(backed_up, damage):
    tmp, stack, e = backed_up
    arc = drive_arc(tmp)
    if damage == "truncated":
        arc.write_bytes(arc.read_bytes()[: arc.stat().st_size // 2])
    elif damage == "garbage":
        arc.write_bytes(b"\x28\xb5\x2f\xfd" + os.urandom(4000))
    else:
        _rewrite(arc, tmp / "w", {
            "bad_db": _corrupt_db,
            "no_db": lambda w: (w / "chatterly.perf_events.db").unlink(),
            "no_config": lambda w: (w / ".env").unlink(),
            "wrong_stack": _wrong_stack,
            "symlink": lambda w: (w / "evil").symlink_to("/etc/passwd"),
        }[damage])
    before = snapshot(stack)
    r = restore(e, tmp)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "FAIL pub restore-test" in r.stdout
    assert (tmp / "state" / "pub-restore-fail").read_text().strip()
    assert not (tmp / "state" / "pub-restore-ok").exists()
    assert snapshot(stack) == before
    assert list((tmp / "rt").iterdir()) == []


def test_restore_test_from_local_file_never_calls_rclone(backed_up):
    tmp, stack, e = backed_up
    stack.rename(tmp / "lost")
    local = tmp / "copy.tar.zst"
    local.write_bytes(drive_arc(tmp).read_bytes())
    rc = tmp / "bin" / "rclone"
    rc.write_text(f"#!{sys.executable}\nimport sys, pathlib\npathlib.Path({str(tmp / 'called')!r}).write_text('1')\nsys.exit(9)\n")
    r = restore(e, tmp, "--from", str(local))
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (tmp / "called").exists()
    assert "copy.tar.zst" in (tmp / "state" / "pub-restore-ok").read_text()


def test_restore_test_usage_and_no_drive_copy(backed_up):
    tmp, _, e = backed_up
    assert restore(e, tmp, "--from").returncode == 2
    assert restore(e, tmp, "--bogus", "x").returncode == 2
    assert run(e, "restore-test").returncode == 2
    drive_arc(tmp).unlink()
    r = restore(e, tmp)
    assert r.returncode == 1 and (tmp / "state" / "pub-restore-fail").exists()


def _edit_manifest(w, edit):
    path = w / "manifest.json"
    man = json.loads(path.read_text())
    edit(man)
    path.write_text(json.dumps(man))


def _omit_lane_config(w):
    lane = "service/data/lane_config.json"
    (w / lane).unlink()
    _edit_manifest(w, lambda m: (m["config"].remove(lane), m.get("config_sha256", {}).pop(lane, None)))


def _replace_db(w, data):
    (w / "chatterly.db").write_bytes(data)
    _edit_manifest(w, lambda m: m["dbs"]["chatterly.db"].update(bytes=len(data)))


@pytest.mark.parametrize("damage", {
    "empty": lambda w: _replace_db(w, b""),
    "non_sqlite": lambda w: _replace_db(w, b"x"),
    "wrong_size": lambda w: _edit_manifest(w, lambda m: m["dbs"]["chatterly.db"].update(bytes=1)),
    "list": lambda w: (w / "manifest.json").write_text("[]"),
    "dbs": lambda w: _edit_manifest(w, lambda m: m.update(dbs=list(m["dbs"]))),
    "db_meta": lambda w: _edit_manifest(w, lambda m: m["dbs"].update({"chatterly.db": None})),
    "config": lambda w: _edit_manifest(w, lambda m: m.update(config=[{}])),
    "inventory": lambda w: _edit_manifest(w, lambda m: m.update(config_sha256=None)),
    "missing_live_config": _omit_lane_config,
    "file_as_dir": lambda w: ((w / ".env").unlink(), (w / ".env").mkdir()),
    "dir_as_file": lambda w: ((w / "service/secrets/k").unlink(), (w / "service/secrets").rmdir(),
                              (w / "service/secrets").touch()),
}.items(), ids=lambda item: item[0])
def test_restore_rejects_bad_manifest_or_contents(backed_up, damage):
    tmp, stack, e = backed_up
    _rewrite(drive_arc(tmp), tmp / "w", damage[1])
    before = snapshot(stack)
    r = restore(e, tmp)
    assert r.returncode == 1 and "FAIL pub restore-test" in r.stdout, r.stdout + r.stderr
    assert (tmp / "state/pub-restore-fail").read_text().strip()
    assert snapshot(stack) == before and not list((tmp / "rt").iterdir())


@pytest.mark.parametrize("rel", ["service/secrets/k", "service/sessions/nested/user.json"])
@pytest.mark.parametrize("remove", [True, False])
def test_restore_rejects_missing_or_changed_nested_file_offline(backed_up, rel, remove):
    tmp, _, e = backed_up
    (tmp / "conf/pub.env").unlink()
    arc = drive_arc(tmp)

    def damage(w):
        p = w / rel
        if remove:
            p.unlink()
        else:
            p.write_text("!" * p.stat().st_size)

    _rewrite(arc, tmp / "w", damage)
    r = restore(e, tmp, "--from", str(arc))
    assert r.returncode == 1 and "FAIL pub restore-test" in r.stdout, r.stdout + r.stderr
    assert (tmp / "state/pub-restore-fail").read_text().strip()


def test_restore_accepts_legacy_daily_offline(backed_up):
    tmp, _, e = backed_up
    (tmp / "conf/pub.env").unlink()
    arc = drive_arc(tmp)
    _rewrite(arc, tmp / "w", lambda w: _edit_manifest(w, lambda m: m.pop("config_sha256", None)))
    r = restore(e, tmp, "--from", str(arc))
    assert r.returncode == 0, r.stdout + r.stderr
    limited = "ok-limited (manifest paths only, no config_sha256)"
    assert limited in r.stdout and limited in (tmp / "state/pub-restore-ok").read_text()


def test_restore_full_proof_is_not_marked_limited(backed_up):
    tmp, _, e = backed_up
    r = restore(e, tmp)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "ok-limited" not in r.stdout + (tmp / "state/pub-restore-ok").read_text()


def test_daily_hashes_the_same_config_snapshot_it_archives(env):
    tmp, stack, e = env
    live = stack / "service/sessions/nested/user.json"
    tar = tmp / "bin/tar"
    tar.write_text(f'#!/bin/sh\necho changed > "{live}"\nexec "{shutil.which("tar")}" "$@"\n')
    tar.chmod(0o755)
    r = run({**e, "PATH": f"{tar.parent}:{e['PATH']}"}, "daily", "pub")
    assert r.returncode == 0 and live.read_text() == "changed\n", r.stdout + r.stderr
    (tmp / "rt").mkdir()
    r = restore(e, tmp)
    assert r.returncode == 0, r.stdout + r.stderr
