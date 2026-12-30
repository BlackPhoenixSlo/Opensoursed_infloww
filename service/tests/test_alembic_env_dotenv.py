#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
INI_DEFAULT = "sqlalchemy.url = sqlite:///service/chatterly.db"


def _alembic_current(root: Path, **env: str) -> str:
    r = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(root / "service/db/migrations/alembic.ini"), "current"],
        cwd=root, env={"PATH": os.environ["PATH"], "HOME": str(root), **env}, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return next(line for line in r.stderr.splitlines() if "using DB URL" in line)


def case_cli_reads_the_db_url_from_service_dotenv():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        shutil.copytree(SERVICE / "db", root / "service/db", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(SERVICE / "__init__.py", root / "service/__init__.py")
        ini = root / "service/db/migrations/alembic.ini"
        text = ini.read_text()
        assert text.count(INI_DEFAULT) == 1
        ini.write_text(text.replace(INI_DEFAULT, f"sqlalchemy.url = sqlite:///{root}/ini.db"))
        (root / "service/.env").write_text(f"CHATTERLY_DB_URL=sqlite:///{root}/dotenv.db\n")
        for name, env in (("dotenv", {}), ("shell", {"CHATTERLY_DB_URL": f"sqlite:///{root}/shell.db"})):
            used = _alembic_current(root, **env)
            assert f"{root}/{name}.db" in used, used


if __name__ == "__main__":
    _harness.run()
