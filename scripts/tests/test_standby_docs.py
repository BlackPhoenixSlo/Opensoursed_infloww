import json
import os
import re
import sqlite3
import subprocess
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "docs" / "two-box.md", ROOT / "deploy" / "README.md"]
REPO_PATH = re.compile(r"(?<![\w./-])(?:\./)?((?:scripts|deploy|docs|loginExtensionMulti)/[\w./-]*)")
LINK = re.compile(r"\]\(([^)#\s]+)\)")


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_standby_docs_name_only_files_this_tree_ships(doc):
    text = doc.read_text()
    paths = {m.rstrip(".,:") for m in REPO_PATH.findall(text)}
    links = {str((doc.parent / m).resolve().relative_to(ROOT)) for m in LINK.findall(text) if "://" not in m}
    for p in sorted(paths | links):
        assert not p.startswith(("deploy/fleet", "deploy/ae")), f"{doc.name} names a Fleet/AE-only path: {p}"
        assert (ROOT / p).exists(), f"{doc.name} names {p}, which this tree does not ship"


def test_standby_retention_keeps_the_newest_48_bundles(tmp_path):
    text = (ROOT / "docs" / "two-box.md").read_text()
    standby = text[text.index("On the standby, rotate"):]
    line = next(x for x in standby.splitlines() if x.startswith("ls -1t /root/backups/hourly/bundle-"))
    hourly = tmp_path / "hourly"
    hourly.mkdir()
    names = [f"bundle-202612{d:02d}T{h:02d}0000Z.tar.zst" for d in range(1, 4) for h in range(24)]
    for i, name in enumerate(names):
        (hourly / name).write_text("x")
        os.utime(hourly / name, (1_800_000_000 + i * 3600,) * 2)
    (hourly / "keep.txt").write_text("not a bundle")
    cmd = line.replace("/root/backups/hourly", str(hourly))
    subprocess.run(["bash", "-euo", "pipefail", "-c", cmd], check=True, timeout=30)
    assert sorted(p.name for p in hourly.glob("bundle-*")) == sorted(names[-48:])
    assert (hourly / "keep.txt").exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    subprocess.run(["bash", "-euo", "pipefail", "-c", line.replace("/root/backups/hourly", str(empty))],
                   check=False, timeout=30)


def _doc():
    return (ROOT / "docs" / "two-box.md").read_text()


def _block(text, start, end):
    lines = text.splitlines()
    i = next(n for n, x in enumerate(lines) if x.strip().startswith(start))
    j = next(n for n in range(i, len(lines)) if lines[n].strip() == end)
    return textwrap.dedent("\n".join(lines[i:j + 1]) + "\n")


def _seed_db(path, jobs=()):
    c = sqlite3.connect(path)
    c.execute("create table messages(id integer primary key, body text)")
    c.executemany("insert into messages(body) values (?)", [("hi",), ("yo",)])
    c.execute("create table scheduled_jobs(id integer primary key, kind text, status text, run_at text, last_error text)")
    c.executemany("insert into scheduled_jobs(kind, status, run_at) values (?,?,?)", jobs)
    c.commit()
    c.close()


def _verify(stage):
    block = _block(_doc(), "python3 - \"$B\" <<'VERIFY'", "VERIFY")
    body = block.split("\n", 1)[1].rsplit("VERIFY", 1)[0]
    return subprocess.run(["python3", "-", str(stage)], input=body, text=True, capture_output=True, timeout=60)


@pytest.mark.parametrize("journal_mode", ["delete", "wal"])
def test_bundle_stage_manifest_and_restore_verify_round_trip(tmp_path, journal_mode):
    app = tmp_path / "app"
    for d in ("service/sessions", "service/secrets", "proxy"):
        (app / d).mkdir(parents=True)
    (app / "service/sessions/a.json").write_text("{}")
    (app / "service/secrets/k").write_text("s")
    (app / "service/proxies.json").write_text("[]")
    (app / ".env").write_text("X=1")
    (app / "docker-compose.override.yml").write_text("services: {}")
    for f in ("route.yml", "cert.pem", "key.pem"):
        (app / "proxy" / f).write_text(f)
    subprocess.run("git init -q && git -c user.email=t@t -c user.name=t commit -q --allow-empty -m x",
                   shell=True, cwd=app, check=True)
    stage = tmp_path / "stage"
    stage.mkdir()
    _seed_db(stage / "chatterly.db")
    c = sqlite3.connect(stage / "chatterly.db")
    assert c.execute(f"pragma journal_mode={journal_mode}").fetchone()[0] == journal_mode
    c.close()
    script = _block(_doc(), 'mkdir -p "$T/service" "$T/proxy"', "MANIFEST")
    script = (script.replace("<PROXY_ROUTE_FILE>", "proxy/route.yml")
              .replace("<TLS_CERT>", "proxy/cert.pem").replace("<TLS_KEY>", "proxy/key.pem"))
    subprocess.run(["bash", "-euo", "pipefail", "-c", script], cwd=app, check=True, timeout=60,
                   env={**os.environ, "T": str(stage)})
    m = json.loads((stage / "manifest.json").read_text())
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=app, capture_output=True, text=True).stdout.strip()
    assert m["git_sha"] == sha
    assert {"chatterly.db", "GIT_SHA", ".env", "service/sessions/a.json", "proxy/route.yml",
            "proxy/cert.pem", "proxy/key.pem"} <= set(m["files"])
    assert m["row_counts"]["messages"] == 2
    ok = _verify(stage)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert not list(stage.glob("chatterly.db-*"))
    (stage / "proxy/key.pem").write_text("tampered")
    assert _verify(stage).returncode != 0
    (stage / "proxy/key.pem").write_text("key.pem")
    (stage / "proxy/extra").write_text("unlisted")
    assert _verify(stage).returncode != 0
    (stage / "proxy/extra").unlink()
    c = sqlite3.connect(stage / "chatterly.db")
    c.execute("delete from messages where id=1")
    c.commit()
    c.close()
    assert _verify(stage).returncode != 0


def test_failover_hold_catches_same_day_and_overdue_sends(tmp_path):
    now = datetime.now(timezone.utc).replace(microsecond=0, tzinfo=None)

    def ts(d):
        return d.strftime("%Y-%m-%d %H:%M:%S")

    jobs = [
        ("send_mass", "pending", ts(now - timedelta(hours=5))),
        ("send_mass", "pending", ts(now - timedelta(minutes=10))),
        ("send_mass", "running", ts(now - timedelta(minutes=2))),
        ("send_mass", "pending", ts(now + timedelta(hours=2))),
        ("scrape_chats", "pending", ts(now - timedelta(minutes=10))),
        ("send_mass", "done", ts(now - timedelta(minutes=10))),
    ]
    db = tmp_path / "chatterly.db"
    _seed_db(db, jobs)
    sql = _block(_doc(), "update scheduled_jobs set status='error'", "pragma wal_checkpoint(TRUNCATE);")
    stamp = (now - timedelta(hours=1)).strftime("%Y%m%dT%H%M%SZ")
    c = sqlite3.connect(db)
    c.executescript(sql.replace("<STAMP>", stamp).replace("<STAMP_ISO>", (now - timedelta(hours=1)).strftime("%FT%TZ"))
                    .replace("<NOW_ISO>", now.strftime("%FT%TZ")))
    rows = c.execute("select id, status from scheduled_jobs order by id").fetchall()
    assert rows == [(1, "error"), (2, "error"), (3, "error"), (4, "pending"), (5, "pending"), (6, "done")]


def test_runbook_needs_no_unshipped_tooling_and_never_two_senders():
    for doc in DOCS:
        for gone in ("boot fence", "`owner`", "active-here", "fence status", "Clear the fence"):
            assert gone not in doc.read_text(), f"{doc.name}: {gone}"
    text = _doc()
    failback = text[text.index("## 7. Failback"):text.index("## 8.")]
    assert failback.index("docker compose down") < failback.index("docker compose up")
    assert "systemctl disable docker.service docker.socket" in text and "section 5" in failback
    assert "umask 077" in text
