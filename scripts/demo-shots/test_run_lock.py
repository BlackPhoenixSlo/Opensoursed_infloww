import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ORIGINAL = "original config"
REWRITTEN = "next dev"


@pytest.fixture
def checkout(tmp_path):
    scripts = tmp_path / "scripts" / "demo-shots"
    scripts.mkdir(parents=True)
    shutil.copy(Path(__file__).with_name("run.sh"), scripts / "run.sh")
    (scripts / "relay_guarded.py").write_text("import signal; signal.pause()\n")
    (scripts / "capture.py").write_text(f"""
import os, time
from pathlib import Path
config = Path(os.environ["DEMO_SHOTS_ROOT"]) / "app" / "tsconfig.json"
deadline = time.monotonic() + 10
while config.read_text() != "{REWRITTEN}":
    assert time.monotonic() < deadline
    time.sleep(0.05)
""")
    app = tmp_path / "app"
    app.mkdir()
    (app / "tsconfig.json").write_text(ORIGINAL)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "python").symlink_to(sys.executable)
    for name in ("curl", "magick", "cwebp"):
        (bin_dir / name).symlink_to("/usr/bin/true")
    node = bin_dir / "node"
    node.write_text(
        f"#!/bin/bash\nprintf '{REWRITTEN}' > tsconfig.json\nprintf '{REWRITTEN}' > next-env.d.ts\n"
        f"exec {sys.executable} -c 'import signal; signal.pause()'\n"
    )
    node.chmod(0o755)
    return tmp_path


def _env(root, slot):
    return {**os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}", "DEMO_SHOTS_SLOT": slot}


def _run(root, slot, timeout=20):
    return subprocess.run(
        ["bash", root / "scripts/demo-shots/run.sh"], env=_env(root, slot),
        capture_output=True, text=True, timeout=timeout,
    )


def _wait(cond, what):
    deadline = time.monotonic() + 10
    while not cond():
        assert time.monotonic() < deadline, what()
        time.sleep(0.05)


class _Serve:
    def __init__(self, root, slot):
        self.log = root / f"serve{slot or '-default'}.log"
        self.out = self.log.open("w")
        self.proc = subprocess.Popen(
            ["bash", root / "scripts/demo-shots/run.sh", "serve"], env=_env(root, slot),
            stdout=self.out, stderr=self.out,
        )
        config = root / "app" / "tsconfig.json"
        _wait(
            lambda: "demo-shots: serving." in self.log.read_text() and config.read_text() == REWRITTEN,
            self._fail,
        )

    def _fail(self):
        return f"rc={self.proc.poll()} {self.log.read_text()}"

    def stop(self):
        if self.proc.poll() is None:
            self.proc.send_signal(signal.SIGTERM)
            self.proc.wait(timeout=15)
        self.out.close()
        assert self.proc.returncode == 143, self.log.read_text()


def _assert_restored(root, declarations):
    assert (root / "app" / "tsconfig.json").read_text() == ORIGINAL
    path = root / "app" / "next-env.d.ts"
    if declarations is None:
        assert not path.exists()
    else:
        assert path.read_text() == declarations


@pytest.mark.parametrize("declarations", [None, "original declarations"])
def test_suffixed_alone_restores_config(checkout, declarations):
    if declarations is not None:
        (checkout / "app" / "next-env.d.ts").write_text(declarations)
    result = _run(checkout, "-b")
    assert result.returncode == 0, result.stderr
    _assert_restored(checkout, declarations)


def test_suffixed_before_default_restores_after_last_stack(checkout):
    suffixed = _Serve(checkout, "-b")
    try:
        default = _run(checkout, "")
        assert default.returncode == 0, default.stderr
        assert suffixed.proc.poll() is None
    finally:
        suffixed.stop()
    _assert_restored(checkout, None)


def test_default_and_suffixed_run_together_and_restore(checkout):
    default = _Serve(checkout, "")
    try:
        second = _run(checkout, "-second")
        assert second.returncode == 0, second.stderr
        assert default.proc.poll() is None
    finally:
        default.stop()
    _assert_restored(checkout, None)


@pytest.mark.parametrize("slot", ["", "-b"])
def test_duplicate_slot_refused(checkout, slot):
    first = _Serve(checkout, slot)
    try:
        duplicate = _run(checkout, slot)
        assert duplicate.returncode == 3 and "another stack" in duplicate.stderr
        assert first.proc.poll() is None
    finally:
        first.stop()
    _assert_restored(checkout, None)

def test_config_slot_runs(checkout):
    result = _run(checkout, "-config", timeout=5)
    assert result.returncode == 0, result.stderr
    _assert_restored(checkout, None)


def _orphan_config(root):
    scratch = root / ".scratch"
    config = scratch / "demo-shots.config"
    holders = config / "holders"
    holders.mkdir(parents=True, exist_ok=True)
    (config / "tsconfig.json.orig").write_text(ORIGINAL)
    (config / "next-env.absent").touch()
    (root / "app" / "tsconfig.json").write_text(REWRITTEN)
    (root / "app" / "next-env.d.ts").write_text(REWRITTEN)
    dead = subprocess.Popen(["/usr/bin/true"])
    dead.wait()
    (holders / "slot-dead").write_text(str(dead.pid))


def test_last_live_holder_restores_with_dead_holder(checkout):
    server = _Serve(checkout, "")
    try:
        _orphan_config(checkout)
    finally:
        server.stop()
    _assert_restored(checkout, None)


def test_next_join_recovers_orphan_backup(checkout):
    _orphan_config(checkout)
    result = _run(checkout, "")
    assert result.returncode == 0, result.stderr
    _assert_restored(checkout, None)
