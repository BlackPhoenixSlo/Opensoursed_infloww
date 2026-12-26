import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))
import path_lanes as pl


@pytest.mark.parametrize(
    ("touched", "expected"),
    [
        ("desktop/main.js", ["desktop"]),
        ("desktop/lib/sse.js", ["desktop"]),
        ("mobile/package.json", ["mobile"]),
        ("mobile/scripts/brand.mjs", ["mobile"]),
        ("slop/lib/cli.py", ["slop-lib"]),
        ("scripts/proxy-health/watch.py", ["proxy-health"]),
        ("deploy/fleet/fleet.py", ["deploy-fleet"]),
        ("deploy/fleet/bin/disk-sweep", ["deploy-fleet"]),
        ("app/lib/cellRoute.ts", ["cell-route-mirror"]),
        ("service/platforms.py", ["cell-route-mirror"]),
        ("service/platform_metadata.py", ["cell-route-mirror"]),
    ],
)
def test_each_target_dir_selects_its_lane(touched, expected):
    assert pl.select_lanes([touched]) == expected


@pytest.mark.parametrize(
    "touched",
    [
        "README.md",
        "app/app/page.tsx",
        "app/lib/cellRouteNotes.md",
        "service/server.py",
        "service/platforms_extra/a.py",
        "slop/run.py",
        "deploy/tests/test_compose.py",
        "scripts/run-tests.sh",
        "desktop_extra/a.js",
        "mobile_extra/a.mjs",
    ],
)
def test_unrelated_paths_select_zero_lanes(touched):
    assert pl.select_lanes([touched]) == []


def test_dedup_order_and_normalization():
    paths = [
        "./deploy/fleet/a.py",
        ".\\./desktop\\main.js",
        "desktop/preload.js",
        "scripts/proxy-health/x.py",
        "mobile/scripts/brand.mjs",
        "slop/lib/a.py",
    ]
    assert pl.select_lanes(paths) == ["desktop", "mobile", "slop-lib", "proxy-health", "deploy-fleet"]


def test_lane_commands(monkeypatch, tmp_path):
    cmd, cwd = pl.lane_command("desktop", tmp_path, "/py", 4, 300)
    assert cmd == ["node", "--test", "test/**/*.test.js", "brands/*/*.test.js"]
    assert cwd == tmp_path / "desktop"

    assert pl.lane_command("mobile", tmp_path, "/py", 4, 300) is None

    (tmp_path / "mobile/node_modules").mkdir(parents=True)
    monkeypatch.setattr(pl.sys, "platform", "darwin")
    cmd, cwd = pl.lane_command("mobile", tmp_path, "/py", 4, 300)
    assert cmd == ["node", "--test", "scripts/*.test.mjs"]
    assert cwd == tmp_path / "mobile"

    (tmp_path / "mobile/scripts").mkdir(parents=True)
    (tmp_path / "mobile/scripts/brand.test.mjs").write_text("")
    (tmp_path / "mobile/scripts/build-ios.test.mjs").write_text("")
    monkeypatch.setattr(pl.sys, "platform", "linux")
    cmd, cwd = pl.lane_command("mobile", tmp_path, "/py", 4, 300)
    assert cmd == ["node", "--test", "scripts/brand.test.mjs"]
    assert cwd == tmp_path / "mobile"

    cmd, cwd = pl.lane_command("slop-lib", tmp_path, "/py", 4, 300)
    assert cmd == ["/py", str(tmp_path / "scripts/run_tests_parallel.py"), "--pytest", str(tmp_path / "slop/lib"), "-j", "4", "--timeout", "300"]
    assert cwd == tmp_path

    cmd, cwd = pl.lane_command("proxy-health", tmp_path, "/py", 4, 300)
    assert cmd == ["/py", str(tmp_path / "scripts/run_tests_parallel.py"), "--pytest", str(tmp_path / "scripts/proxy-health"), "-j", "4", "--timeout", "300"]
    assert cwd == tmp_path

    monkeypatch.setattr(pl.importlib.util, "find_spec", lambda name: object() if name == "xdist" else None)
    cmd, cwd = pl.lane_command("deploy-fleet", tmp_path, "/py", 4, 300)
    assert cmd == ["/py", "-m", "pytest", "-q", "-n", "4", "--dist", "loadscope", str(tmp_path / "deploy/fleet/tests"), str(tmp_path / "deploy/fleet/bin")]
    assert cwd == tmp_path

    monkeypatch.setattr(pl.importlib.util, "find_spec", lambda _name: None)
    cmd, _ = pl.lane_command("deploy-fleet", tmp_path, "/py", 4, 300)
    assert cmd == ["/py", "-m", "pytest", "-q", str(tmp_path / "deploy/fleet/tests"), str(tmp_path / "deploy/fleet/bin")]

    cmd, cwd = pl.lane_command("cell-route-mirror", tmp_path, "/py", 4, 300)
    assert cmd == ["/py", "-m", "pytest", "-q", str(tmp_path / "deploy/fleet/tests/test_cell_route_mirror.py")]
    assert cwd == tmp_path

    with pytest.raises(ValueError):
        pl.lane_command("nope", tmp_path, "/py", 4, 300)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


def test_git_diff_and_run_tests_list_lanes(tmp_path):
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "README.md").write_text("base\n")
    _git(tmp_path, "add", "README.md")
    _git(tmp_path, "commit", "-m", "base")
    _git(tmp_path, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(tmp_path, "checkout", "-b", "feat")

    res = subprocess.run(
        ["bash", str(REPO / "scripts/run-tests.sh"), "--list-lanes", "--root", str(tmp_path)],
        capture_output=True, text=True, check=True,
    )
    assert res.stdout.strip() == ""

    samples = [
        ("desktop/main.js", "desktop"),
        ("mobile/scripts/brand.mjs", "mobile"),
        ("slop/lib/cli.py", "slop-lib"),
        ("scripts/proxy-health/watch.py", "proxy-health"),
        ("deploy/fleet/fleet.py", "deploy-fleet"),
    ]
    for rel, lane in samples:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x\n")
        r = subprocess.run(
            ["bash", str(REPO / "scripts/run-tests.sh"), "--list-lanes", "--root", str(tmp_path)],
            capture_output=True, text=True, check=True,
        )
        assert r.stdout.splitlines() == [lane], (rel, r.stdout)
        p.unlink()

    committed = tmp_path / "desktop" / "main.js"
    committed.parent.mkdir(parents=True, exist_ok=True)
    committed.write_text("console.log(1)\n")
    _git(tmp_path, "add", "desktop/main.js")
    _git(tmp_path, "commit", "-m", "touch desktop")
    r = subprocess.run(
        ["bash", str(REPO / "scripts/run-tests.sh"), "--list-lanes", "--root", str(tmp_path)],
        capture_output=True, text=True, check=True,
    )
    assert r.stdout.splitlines() == ["desktop"]


def test_run_mode_runs_all_selected_lanes_without_short_circuit(monkeypatch, tmp_path):
    (tmp_path / "mobile/node_modules").mkdir(parents=True)
    ran = []

    def fake_run(cmd, cwd=None):
        ran.append((cmd, cwd))
        rc = 1 if len(ran) == 1 else 0
        return subprocess.CompletedProcess(cmd, rc)

    monkeypatch.setattr(pl.subprocess, "run", fake_run)
    rc = pl.main(["--root", str(tmp_path), "--paths", "desktop/a.js", "mobile/b.mjs", "--run"])
    assert rc == 1
    assert len(ran) == 2
    assert ran[0][1] == tmp_path / "desktop"
    assert ran[1][1] == tmp_path / "mobile"


def test_run_mode_skips_mobile_without_node_modules(capsys, tmp_path):
    rc = pl.main(["--root", str(tmp_path), "--paths", "mobile/b.mjs", "--run"])
    assert rc == 0
    assert "skipping path lane (mobile): mobile/node_modules not installed" in capsys.readouterr().out


def test_git_failure_fails_run_instead_of_selecting_no_lanes(capsys, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    rc = pl.main(["--root", str(tmp_path), "--base", "origin/main", "--run"])
    assert rc == 1
    assert "cannot diff against origin/main" in capsys.readouterr().err


def test_run_tests_sh_wires_path_lanes():
    text = (REPO / "scripts/run-tests.sh").read_text()
    assert 'if [ "$PATTERN" = "--list-lanes" ]' in text
    assert 'if [ "$PATTERN" = "--lanes" ]' in text
    m = re.search(r"checks\(\)\s*\{(.*?)\n\}", text, re.S)
    assert m is not None
    checks_body = m.group(1)
    assert "test_path_lanes.py" in checks_body
    assert any("scripts/path_lanes.py" in line and "--run" in line for line in checks_body.splitlines())
