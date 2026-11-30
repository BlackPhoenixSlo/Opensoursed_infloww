import os
import subprocess
from pathlib import Path

import pytest

GUARDS = Path(__file__).resolve().parents[1] / "laptop-guards"
WATCH = GUARDS / "frontdoor-watch.sh"
APP = "https://app.agency.example/"
ROOT = "https://agency.example/"

CURL_STUB = r"""#!/usr/bin/env bash
url=""; cfg=""
for a in "$@"; do case "$a" in http*) url="$a" ;; -K) cfg=$(cat) ;; esac; done
if [ -n "$cfg" ]; then
  printf '%s\n' "$cfg" >> "$HOME/telegram.log"
  echo x >> "$HOME/sends"
  printf '{"ok":%s,"result":{"message_id":%s}}%s' "$(cat "$HOME/tg_ok")" "$(wc -l < "$HOME/sends" | tr -d ' ')" "$(cat "$HOME/tg_code")"
  exit 0
fi
line=$(grep -F "$url " "$HOME/codes" | tail -1)
[ -n "$line" ] || exit 7
set -- $line
printf '%s %s' "$2" "${3:-}"
if [ "$url" = https://app.agency.example/ ]; then exit "${APP_CURL_RC:-0}"; fi
"""


@pytest.fixture
def env(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    curl = bin_ / "curl"
    curl.write_text(CURL_STUB)
    curl.chmod(0o755)
    cfg = tmp_path / "watch.env"
    cfg.write_text("TELEGRAM_TOKEN=t\nTELEGRAM_CHAT_ID=1\n")
    (tmp_path / "tg_ok").write_text("true")
    (tmp_path / "tg_code").write_text("200")
    return {
        "HOME": str(tmp_path),
        "PATH": f"{bin_}:{os.environ['PATH']}",
        "FRONTDOOR_CONFIG": str(cfg),
        "FRONTDOOR_LOG": str(tmp_path / "watch.log"),
        "FRONTDOOR_STATE": str(tmp_path / "state"),
    }


def set_codes(env, app="200", root="200", control="302"):
    lines = [f"{APP} {app}", f"{ROOT} {root}"]
    if control:
        lines.append(f"https://api.telegram.org/ {control}")
    Path(env["HOME"], "codes").write_text("\n".join(lines) + "\n")


def run(env, *args):
    subprocess.run(["/bin/bash", str(WATCH), *args], env=env, check=True, capture_output=True, timeout=30)


def pages(env):
    p = Path(env["HOME"], "telegram.log")
    return [l for l in p.read_text().splitlines() if l.startswith("data-urlencode")] if p.exists() else []


def log(env):
    return Path(env["FRONTDOOR_LOG"]).read_text()


def test_pages_after_two_failures_once_then_recovery_once(env):
    set_codes(env, app="502")
    run(env)
    assert pages(env) == []
    run(env)
    assert len(pages(env)) == 1 and "Front door down" in pages(env)[0] and APP in pages(env)[0]
    run(env)
    run(env)
    assert len(pages(env)) == 1
    set_codes(env)
    run(env)
    assert len(pages(env)) == 2 and "RECOVERED" in pages(env)[1]
    run(env)
    assert len(pages(env)) == 2
    assert "msg=2 telegram ok" in log(env)


def test_single_blip_never_pages(env):
    set_codes(env, app="000")
    run(env)
    set_codes(env)
    run(env)
    run(env)
    assert pages(env) == []
    assert "no page sent" in log(env)


@pytest.mark.parametrize(
    "root,bad",
    [
        ("301 https://app.agency.example/", False),
        ("308 https://app.agency.example/login", False),
        ("302 https://app.agency.example", False),
        ("301 https://evil.example/", True),
        ("301 https://app.agency.example.evil/", True),
        ("404", True),
    ],
)
def test_root_redirect_rule(env, root, bad):
    set_codes(env, root=root)
    run(env)
    run(env)
    assert (len(pages(env)) == 1) is bad
    if bad:
        assert ROOT in pages(env)[0]


def test_app_redirect_is_a_failure(env):
    set_codes(env, app="302 https://app.agency.example/login")
    run(env)
    run(env)
    assert len(pages(env)) == 1


def test_laptop_offline_skips_without_counting(env):
    set_codes(env, app="000", root="000", control=None)
    for _ in range(3):
        run(env)
    assert pages(env) == []
    assert "laptop offline" in log(env)
    set_codes(env, app="502")
    run(env)
    assert pages(env) == []


def test_undelivered_page_retries_until_delivered(env):
    Path(env["HOME"], "tg_ok").write_text("false")
    set_codes(env, app="502")
    run(env)
    run(env)
    run(env)
    assert len(pages(env)) == 2
    assert "rc=3" in log(env)
    Path(env["HOME"], "tg_ok").write_text("true")
    run(env)
    run(env)
    assert len(pages(env)) == 3


def test_undelivered_recovery_retries(env):
    set_codes(env, app="502")
    run(env)
    run(env)
    Path(env["HOME"], "tg_code").write_text("500")
    set_codes(env)
    run(env)
    Path(env["HOME"], "tg_code").write_text("200")
    run(env)
    run(env)
    rec = [p for p in pages(env) if "RECOVERED" in p]
    assert len(rec) == 2


def test_test_page_flag(env):
    run(env, "--test-page", "test, ticket 77 outside check")
    assert len(pages(env)) == 1 and "ticket 77 outside check" in pages(env)[0]
    assert "msg=1 telegram ok" in log(env)


def test_site_response_counts_even_when_telegram_unreachable(env):
    set_codes(env, app="502", control=None)
    Path(env["HOME"], "tg_code").write_text("000")
    run(env)
    assert Path(env["FRONTDOOR_STATE"], "app").read_text() == "1 0 0\n"
    run(env)
    assert Path(env["FRONTDOOR_STATE"], "app").read_text() == "2 0 0\n"
    Path(env["HOME"], "tg_code").write_text("200")
    run(env)
    run(env)
    assert len(pages(env)) == 2
    assert Path(env["FRONTDOOR_STATE"], "app").read_text() == "4 1 0\n"


def test_page_status_with_message_id_survives_lost_exit_ack(env):
    notify = Path(env["HOME"], "notify")
    notify.write_text('#!/bin/bash\necho "http=200 msg=123 telegram ok" > "$NOTIFY_STATUS"\n'
                      'echo sent >> "$HOME/acks"\nexit 1\n')
    notify.chmod(0o755)
    env["NOTIFY"] = str(notify)
    set_codes(env, app="502")
    for _ in range(4):
        run(env)
    assert Path(env["HOME"], "acks").read_text() == "sent\n"
    assert Path(env["FRONTDOOR_STATE"], "app").read_text() == "4 1 0\n"


@pytest.fixture
def mirror_env(env):
    import socket
    import sys

    home = Path(env["HOME"])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    ssh = home / "bin" / "ssh"
    ssh.write_text(f"""#!{sys.executable}
import os, socket, sys
from pathlib import Path
if "-N" in sys.argv:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", int(os.environ["CELLS_PORT"])))
        sock.listen()
        while True:
            sock.accept()[0].close()
else:
    with (Path(os.environ["HOME"]) / "ssh-calls").open("a") as f:
        print(sys.argv[-1], file=f)
    print("MINIO_ROOT_USER=mirror")
    print("MINIO_ROOT_PASSWORD=" + os.environ["MIRROR_PASSWORD"])
""")
    rclone = home / "bin" / "rclone"
    rclone.write_text(r"""#!/bin/bash
case "$1" in
  sync)
    [ "$RCLONE_CONFIG_CELLS_SECRET_ACCESS_KEY" = "$MIRROR_PASSWORD" ] || exit 9
    ;;
  size)
    case "${FAULT:-}" in
      rclone_failed) echo '{"count": 2, "bytes": 9}'; exit 8 ;;
      invalid_json) echo '{'; exit 0 ;;
      null) echo '{"count": null, "bytes": null}'; exit 0 ;;
      fractional) echo '{"count": 1.5, "bytes": 2.5}'; exit 0 ;;
      negative) echo '{"count": 2, "bytes": -1}'; exit 0 ;;
      empty) echo '{"count": 0, "bytes": 0}'; exit 0 ;;
    esac
    if [[ "$3" != cells:* ]]; then
      case "${FAULT:-}" in
        count) echo '{"count": 1, "bytes": 9}'; exit 0 ;;
        bytes) echo '{"count": 2, "bytes": 8}'; exit 0 ;;
      esac
    fi
    echo '{"count": 2, "bytes": 9}'
    ;;
esac
""")
    for stub in (ssh, rclone):
        stub.chmod(0o755)
    return {**env, "CELLS_PORT": str(port), "RCLONE": str(rclone)}


@pytest.mark.parametrize("fault", [None, "missing", "rclone_failed", "invalid_json", "null", "fractional",
                                   "negative", "count", "bytes", "empty", "literal"])
def test_cells_mirror_requires_verified_nonempty_copy(mirror_env, fault):
    password = "$(touch should-not-exist)" if fault == "literal" else "plain=password"
    env = dict(mirror_env, FAULT=fault or "", MIRROR_PASSWORD=password)
    home = Path(env["HOME"])
    if fault == "missing":
        env["RCLONE"] += "-nonexistent"
    result = subprocess.run(["bash", str(GUARDS / "cells-mirror.sh")], cwd=home, env=env,
                            capture_output=True, text=True, timeout=8)
    last = home / "relay-state" / "cells-mirror" / "last-ok"
    if fault in (None, "literal"):
        assert result.returncode == 0, result.stderr
        assert "objects=2 bytes=9" in last.read_text()
        assert "/opt/oi/minio/env" in (home / "ssh-calls").read_text()
    else:
        assert result.returncode != 0, result.stdout
        assert not last.exists()
    assert not (home / "should-not-exist").exists()
    assert not (home / "relay-state" / "cells-mirror.env").exists()

def test_frontdoor_failed_curl_with_200_headers_pages(env):
    set_codes(env)
    env["APP_CURL_RC"] = "18"
    run(env)
    run(env)
    assert len(pages(env)) == 1 and "Front door down" in pages(env)[0]


def test_frontdoor_observed_recovery_rearms_even_when_notification_fails(env):
    set_codes(env, app="502")
    run(env)
    run(env)
    Path(env["HOME"], "tg_code").write_text("500")
    set_codes(env)
    run(env)
    Path(env["HOME"], "tg_code").write_text("200")
    set_codes(env, app="502")
    run(env)
    run(env)
    assert len([p for p in pages(env) if "Front door down" in p]) == 2
