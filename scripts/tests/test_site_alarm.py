import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "site-alarm"))
import site_alarm as sa

DOWN = {"AE": "error 502"}
OFFLINE = {"AE": "no answer"}


def play(rounds, deliver=None, online=True):
    said, saved, failed = [], ['{"touched": 0}'], None

    def ok(text):
        said.append(text)

    for minute, errors in rounds:
        up = online and errors != OFFLINE
        failed = sa.run_round(json.loads(saved[-1]), errors, up, minute * 60.0, deliver or ok,
                              lambda state: saved.append(json.dumps(state)))
    return said, json.loads(saved[-1]), failed


def test_blip_says_nothing():
    said, state, _ = play([(0, {"AE": None}), (1, {"AE": "error 502"}), (2, {"AE": "error 502"}), (3, {"AE": None})])
    assert said == [] and state["sites"] == {"AE": {}}


def test_down_pages_once_then_every_30_min_then_back():
    said, *_ = play([(m, {"AE": "error 502"}) for m in range(1, 66)] + [(66, {"AE": None}), (67, {"AE": None})])
    assert said == ["🚨 AE IS DOWN for 3 min (error 502).", "🚨 AE STILL DOWN for 33 min (error 502).",
                    "🚨 AE STILL DOWN for 63 min (error 502).", "✅ AE is back. It was down 65 min."]


def test_sites_are_independent():
    said, *_ = play([(m, {"AE": "no answer", "App": None}) for m in range(1, 6)])
    assert said == ["🚨 AE IS DOWN for 3 min (no answer)."]


def test_a_failed_send_is_sent_again_next_minute():
    tries = []

    def flaky(text):
        tries.append(text)
        if len(tries) == 1:
            raise OSError("telegram unreachable")

    down = [(m, {"AE": "error 502"}) for m in range(1, 5)]
    _, state, failed = play(down, flaky)
    assert str(failed) == "telegram unreachable" and "paged" not in state["sites"]["AE"]
    tries.clear()
    *_, failed = play([*down, (5, {"AE": "error 502"}), (6, {"AE": "error 502"})], flaky)
    assert len(tries) == 2 and failed is None


def test_own_internet_gone_is_not_a_site_down():
    said, state, _ = play([(m, {"AE": "no answer"}) for m in range(1, 30)], online=False)
    assert said == [] and "sites" not in state


def test_login_is_touched_once_a_day_without_a_message():
    said, *_ = play([(m, {"AE": None}) for m in range(0, 60 * 49, 60)])
    assert said == [None, None]


@pytest.mark.parametrize("between", [[], [(m, OFFLINE) for m in range(2, 61)]], ids=["host off", "offline"])
def test_one_bad_round_before_and_after_a_gap_is_not_an_outage(between):
    said, *_ = play([(0, {"AE": None}), (1, DOWN), *between, (61, DOWN), (62, {"AE": None})])
    assert said == []


def test_a_real_outage_after_a_gap_counts_from_the_first_round_after_it():
    said, *_ = play([(1, DOWN), *[(m, DOWN) for m in range(61, 66)]])
    assert said == ["🚨 AE IS DOWN for 3 min (error 502)."]


def test_a_paged_site_still_gets_its_back_message_after_a_gap():
    said, *_ = play([*[(m, DOWN) for m in range(1, 5)], (64, {"AE": None})])
    assert said == ["🚨 AE IS DOWN for 3 min (error 502).", "✅ AE is back. It was down 63 min."]


def test_a_clock_set_back_starts_the_count_again():
    said, *_ = play([(600, DOWN), *[(m, DOWN) for m in range(1, 6)]])
    assert said == ["🚨 AE IS DOWN for 3 min (error 502)."]


def test_a_hanging_send_does_not_lose_that_another_site_is_back():
    saved = []

    def hang(_text):
        raise KeyboardInterrupt

    before = {"at": 180, "touched": 180, "sites": {"AE": {"since": 0}, "App": {"since": 180}}}
    with pytest.raises(KeyboardInterrupt):
        sa.run_round(before, {**DOWN, "App": None}, True, 240, hang, lambda state: saved.append(json.dumps(state)))
    assert json.loads(saved[-1])["sites"] == {"AE": {"since": 0}, "App": {}}


def run_checks(tmp_path, monkeypatch, send, minutes=(1, 2, 3, 4)):
    monkeypatch.setattr(sa, "STATE_DIR", tmp_path)
    monkeypatch.setenv("SITES", "AE=https://ae.invalid App=https://app.invalid Up=https://up.invalid")
    monkeypatch.setenv("ONLINE_CHECK", "https://online.invalid")
    monkeypatch.setattr(sa, "probe", lambda url: None if "up." in url or "online." in url else "error 502")
    monkeypatch.setattr(sa, "send", send)
    for minute in minutes:
        monkeypatch.setattr(sa.time, "time", lambda m=minute: 1e9 + m * 60)
        rc = sa.check()
    return rc


def test_a_kill_between_two_messages_sends_only_the_second_one_again(tmp_path, monkeypatch):
    said = []

    def killed(text):
        if text and text.startswith("🚨 App"):
            raise KeyboardInterrupt
        said.append(text)

    with pytest.raises(KeyboardInterrupt):
        run_checks(tmp_path, monkeypatch, killed)
    assert run_checks(tmp_path, monkeypatch, said.append, [5]) == 0
    assert [t for t in said if t] == ["🚨 AE IS DOWN for 3 min (error 502).", "🚨 App IS DOWN for 4 min (error 502)."]


def test_an_unwritable_state_sends_nothing_and_fails(tmp_path, monkeypatch):
    said = []
    run_checks(tmp_path, monkeypatch, said.append, [1, 2, 3])
    said.clear()

    def full(_path, _state):
        raise OSError("No space left on device")

    monkeypatch.setattr(sa, "store", full)
    with pytest.raises(OSError):
        run_checks(tmp_path, monkeypatch, said.append, [4])
    assert said == []


@pytest.mark.parametrize("junk", [b"", b'{"sites": {"AE"', b"\0\0\xff"])
def test_a_torn_state_file_starts_fresh_and_says_so(tmp_path, monkeypatch, capsys, junk):
    (tmp_path / "state.json").write_bytes(junk)
    said = []
    assert run_checks(tmp_path, monkeypatch, said.append) == 0
    assert "state.json is unreadable" in capsys.readouterr().err
    assert [t for t in said if t] == ["🚨 AE IS DOWN for 3 min (error 502).", "🚨 App IS DOWN for 3 min (error 502)."]


@pytest.mark.parametrize("value", [None, " "])
def test_a_missing_online_check_fails_while_every_site_is_up(tmp_path, monkeypatch, value):
    monkeypatch.setattr(sa, "STATE_DIR", tmp_path)
    monkeypatch.setattr(sa, "probe", lambda _url: None)
    monkeypatch.setattr(sa, "send", lambda _text: None)
    monkeypatch.setenv("SITES", "AE=https://ae.invalid")
    monkeypatch.delenv("ONLINE_CHECK", raising=False)
    if value is not None:
        monkeypatch.setenv("ONLINE_CHECK", value)
    with pytest.raises(SystemExit, match="ONLINE_CHECK is empty"):
        sa.check()


def test_lost_login_is_reported_and_an_offline_round_does_not_repeat_it(tmp_path, monkeypatch, capsys):
    class LoggedOut:
        connect = disconnect = lambda self: None
        is_user_authorized = lambda self: False

    monkeypatch.setattr(sa, "client", LoggedOut)
    assert run_checks(tmp_path, monkeypatch, sa.send, [1]) == 1
    assert "login is gone" in json.loads(capsys.readouterr().out)["failed"]
    monkeypatch.setattr(sa, "probe", lambda _url: "no answer")
    assert sa.check() == 0
    assert json.loads(capsys.readouterr().out)["failed"] is None


SSH_STUB = """#!/usr/bin/env bash
cmd="$2"
for d in /etc/ /opt/ /var/lib/; do cmd="${cmd//"$d"/$BOX$d}"; done
exec bash -c "$cmd"
"""


@pytest.mark.parametrize("logged_in", [False, True])
def test_install_locks_the_env_file_and_needs_a_login_before_the_timer(tmp_path, logged_in):
    box, bins = tmp_path / "box", tmp_path / "bin"
    for d in ("etc", "opt/site-alarm/venv/bin", "var/lib/site-alarm"):
        (box / d).mkdir(parents=True)
    bins.mkdir()
    env_file = box / "etc" / "site-alarm.env"
    env_file.write_text("SITES=AE=https://a.invalid|https://b.invalid App=https://c.invalid\n")
    env_file.chmod(0o644)
    if logged_in:
        (box / "var/lib/site-alarm/owner.session").write_text("x")
    python = box / "opt/site-alarm/venv/bin/python"
    log = '#!/usr/bin/env bash\necho "${0##*/} $*" >> "$BOX/log"\n'
    for stub, body in ((python, "#!/usr/bin/env bash\n"), (bins / "ssh", SSH_STUB),
                       *((bins / n, log) for n in ("scp", "chown", "systemctl", "systemd-run"))):
        stub.write_text(body)
        stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{bins}:{os.environ['PATH']}", "BOX": str(box)}
    r = subprocess.run(["bash", str(Path(sa.__file__).with_name("install.sh")), "root@box.invalid"], capture_output=True,
                       text=True, timeout=30, env=env)
    ran = (box / "log").read_text()
    assert env_file.stat().st_mode & 0o777 == 0o600 and f"chown root:root {env_file}" in ran
    assert (r.returncode == 0) is logged_in, r.stderr
    assert ("enable --now site-alarm.timer" in ran) is logged_in
    for line in r.stderr.splitlines():
        if line.startswith("systemd-run "):
            subprocess.run(["bash", "-c", line], env=env, check=True, timeout=30)
    pasted = [line.split()[-1] for line in (box / "log").read_text().splitlines() if line.startswith("systemd-run ")]
    assert pasted == ([] if logged_in else ["login-start", "login-finish"])


def test_sites_parse():
    assert sa.sites("AE=https://a/login|https://a/livez App=https://b/?x=1") == {
        "AE": ["https://a/login", "https://a/livez"], "App": ["https://b/?x=1"]}
