from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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
