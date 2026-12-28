from __future__ import annotations

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "slim-worktree.sh"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True)


def test_slim_worktree_excludes_heavy_dirs_and_links_deps(tmp_path: Path):
    main = tmp_path / "main"
    wt = tmp_path / "wt"
    main.mkdir()
    _git(main, "init", "-b", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")

    (main / "README.md").write_text("hi\n")
    (main / "app/public/of-mirror").mkdir(parents=True)
    (main / "app/public/of-mirror/big.html").write_bytes(b"a" * 50_000)
    (main / "app/public/privacy-mirror").mkdir(parents=True)
    (main / "app/public/privacy-mirror/big.html").write_bytes(b"b" * 50_000)
    (main / "app/public/fansly-mirror").mkdir(parents=True)
    (main / "app/public/fansly-mirror/big.html").write_bytes(b"c" * 50_000)
    (main / "app/public/loyalfans-mirror").mkdir(parents=True)
    (main / "app/public/loyalfans-mirror/big.html").write_bytes(b"e" * 50_000)
    (main / "web/public").mkdir(parents=True)
    (main / "web/public/img.webp").write_bytes(b"d" * 50_000)
    (main / "docs/screenshots").mkdir(parents=True)
    (main / "docs/screenshots/shot.png").write_bytes(b"g" * 50_000)
    (main / "app/lib").mkdir(parents=True)
    (main / "app/lib/keep.ts").write_text("export const x = 1;\n")
    (main / ".gitignore").write_text("venv\nnode_modules\n")

    _git(main, "add", "-A")
    _git(main, "commit", "-m", "init")

    (main / "venv/bin").mkdir(parents=True)
    (main / "venv/bin/python").write_text("")
    (main / "app/node_modules/pkg").mkdir(parents=True)

    _git(main, "worktree", "add", "-b", "feat", str(wt), "main")
    assert (wt / "app/public/of-mirror/big.html").exists()

    refused = subprocess.run(["bash", str(SCRIPT), str(main)], capture_output=True, text=True)
    assert refused.returncode == 2

    res = subprocess.run(["bash", str(SCRIPT), str(wt)], capture_output=True, text=True, check=True)
    assert "slim-worktree (slim):" in res.stdout
    assert "need --full" in res.stderr

    assert (wt / "README.md").exists()
    assert (wt / "app/lib/keep.ts").exists()
    assert not (wt / "app/public/of-mirror/big.html").exists()
    assert not (wt / "app/public/privacy-mirror/big.html").exists()
    assert not (wt / "app/public/fansly-mirror/big.html").exists()
    assert not (wt / "app/public/loyalfans-mirror/big.html").exists()
    assert not (wt / "web/public/img.webp").exists()
    assert not (wt / "docs/screenshots/shot.png").exists()

    assert (wt / "venv").is_symlink()
    assert (wt / "app/node_modules").is_symlink()
    assert _git(wt, "status", "--porcelain") == ""

    assert (main / "app/public/of-mirror/big.html").exists()

    subprocess.run(["bash", str(SCRIPT), "--full", str(wt)], capture_output=True, text=True, check=True)
    assert (wt / "app/public/of-mirror/big.html").exists()
