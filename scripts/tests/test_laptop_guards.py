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
