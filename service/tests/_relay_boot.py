from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import _harness

_TESTS_DIR = Path(__file__).resolve().parent


def inherit_env(env: dict[str, str]) -> dict[str, str]:
    preload = os.environ.get("LD_PRELOAD")
    if preload and "LD_PRELOAD" not in env:
        return {**env, "LD_PRELOAD": preload}
    return env


def perf_db_path(db_path: Path | str) -> Path:
    p = Path(db_path)
    return p.with_name(f"{p.stem}.perf_events.db")


def _template_paths() -> tuple[Path, Path]:
    tpl = _harness.template_path()
    return tpl, perf_db_path(tpl)


def _ensure_template() -> tuple[Path, Path]:
    tpl, perf_tpl = _template_paths()
    if tpl.is_file() and perf_tpl.is_file():
        return tpl, perf_tpl
    env = inherit_env({
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", tempfile.gettempdir()),
        "TMPDIR": tempfile.gettempdir(),
    })
    subprocess.run(
        [sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import _harness; _harness.bootstrap()",
         str(_TESTS_DIR)],
        env=env,
        check=True,
        capture_output=True,
        timeout=120,
    )
    missing = [str(p) for p in (tpl, perf_tpl) if not p.is_file()]
    if missing:
        raise RuntimeError(f"_harness.bootstrap() built no template at {', '.join(missing)}")
    return tpl, perf_tpl


def seed_db(db_path: Path | str) -> bool:
    if os.environ.get("CHATTERLY_NO_TEMPLATE_DB") == "1":
        return False
    dst = Path(db_path)
    if dst.exists():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    tpl, perf_tpl = _ensure_template()
    perf_dst = perf_db_path(dst)
    try:
        shutil.copyfile(perf_tpl, perf_dst)
        shutil.copyfile(tpl, dst)
    except FileNotFoundError:
        for p in (dst, perf_dst):
            p.unlink(missing_ok=True)
        return False
    for p in (tpl, perf_tpl):
        with contextlib.suppress(OSError):
            os.utime(p)
    return True
