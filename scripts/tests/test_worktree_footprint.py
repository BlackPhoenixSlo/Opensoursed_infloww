from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import worktree_footprint as wf


def test_parse_ls_tree_and_summarize():
    raw = "\0".join([
        "100644 blob aaa111 1000\t.scratch/run/shot.png",
        "100644 blob aaa111 1000\tslop/evidence/run/shot.png",
        "100644 blob bbb222 5000\tapp/index.ts",
    ])
    entries = wf.parse_ls_tree(raw)
    assert len(entries) == 3
    summary = wf.summarize_tree(entries, top_n=5)
    assert summary["total_files"] == 3
    assert summary["total_bytes"] == 7000
    assert summary["estimated_apfs_bytes"] == 4096 + 4096 + 8192
    assert summary["duplicate_blob_files"] == 1
    assert summary["duplicate_blob_bytes"] == 1000
    assert summary["top_dirs"][0] == {"path": "app", "bytes": 5000, "files": 1}


def test_main_measures_non_ascii_and_spaced_paths(tmp_path: Path, monkeypatch, capsys):
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "café notes.md").write_bytes(b"x" * 123)
    git("add", "-A")
    git("commit", "-m", "init")
    monkeypatch.setattr(wf, "ROOT", tmp_path)
    monkeypatch.setattr(wf, "_git", lambda args, cwd=tmp_path: subprocess.check_output(
        ["git", *args], cwd=cwd, text=True, errors="replace"))
    assert wf.main(["--json", "--ref", "HEAD"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["largest_files"] == [{"path": "docs/café notes.md", "bytes": 123}]


def test_repo_stays_within_the_checkout_budget():
    try:
        entries = wf.parse_ls_tree(wf._git(["ls-tree", "-r", "-l", "-z", "HEAD"]))
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    problems = wf.over_budget(entries)
    assert not problems, (
        "every worktree pays for these files; keep captures, videos and run logs out of git, or raise the limit in "
        "scripts/worktree_footprint.py and say why: " + "; ".join(problems)
    )


def test_over_budget_names_each_problem(monkeypatch):
    ok = [("a", 10, "app/a.ts"), ("m", 4_400_000, "slop/map.json")]
    assert wf.over_budget(ok) == []
    assert wf.over_budget([*ok, ("v", 1_500_000, ".scratch/run/demo.mp4")]) == [
        ".scratch/run/demo.mp4 is 1.5 MB (limit 1 MB per file)"]
    monkeypatch.setattr(wf, "MAX_TREE_MB", 4)
    monkeypatch.setattr(wf, "MAX_TREE_FILES", 1)
    assert [p.split(" (")[0] for p in wf.over_budget(ok)] == ["tracked files total 4 MB", "2 tracked files"]


def test_worktree_rows_list_own_deps(tmp_path: Path, monkeypatch):
    def git(cwd: Path, *args: str) -> None:
        subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args], cwd=cwd, check=True, capture_output=True)

    main, wt = tmp_path / "main", tmp_path / "wt"
    main.mkdir()
    git(main, "init", "-b", "main")
    (main / "a.txt").write_bytes(b"x" * 5000)
    git(main, "add", "-A")
    git(main, "commit", "-m", "init")
    git(main, "worktree", "add", "--detach", str(wt))
    (main / "venv").mkdir()
    (wt / "venv").symlink_to(main / "venv")
    monkeypatch.setattr(wf, "ROOT", main)
    monkeypatch.setattr(wf, "_git", lambda args, cwd=main: subprocess.check_output(["git", *args], cwd=cwd, text=True))
    rows = {Path(r["path"]).name: r for r in wf.worktree_rows()}
    assert {n: (r["files"], r["own_deps"]) for n, r in rows.items()} == {"main": (1, ["venv"]), "wt": (1, [])}
    assert all(r["private_bytes"] >= 5000 for r in rows.values())
