from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import wt_share_blocks as wsb

BLOCK = b"x" * 5000


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True)


@pytest.fixture
def trees(tmp_path: Path) -> tuple[Path, Path]:
    main, wt = tmp_path / "main", tmp_path / "wt"
    main.mkdir()
    _git(main, "init", "-qb", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")
    for name in ("same.txt", "café notes.md", "edited-here.txt", "edited-there.txt", "run.sh"):
        (main / name).write_bytes(BLOCK + name.encode())
    (main / "run.sh").chmod(0o755)
    (main / "link").symlink_to("same.txt")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "init")
    _git(main, "worktree", "add", "-q", "--detach", str(wt))
    (wt / "edited-here.txt").write_bytes(b"y" * 5015)
    (main / "edited-there.txt").write_bytes(b"z" * 5016)
    return main, wt


def _copy_where_clones_are_missing(monkeypatch) -> None:
    if sys.platform != "darwin":
        monkeypatch.setattr(wsb, "clone", lambda src, dst: bool(shutil.copyfile(src, dst, follow_symlinks=False)))


def _snapshot(root: Path) -> dict[str, tuple]:
    return {p.name: (p.read_bytes(), p.lstat().st_mode, p.lstat().st_mtime_ns) for p in root.iterdir() if p.name != ".git"}


def test_sharing_changes_no_content_mode_or_status(trees, monkeypatch):
    main, wt = trees
    _copy_where_clones_are_missing(monkeypatch)
    before, main_before, status = _snapshot(wt), _snapshot(main), _git(wt, "status", "--porcelain")
    inodes = {n: (wt / n).lstat().st_ino for n in before}

    assert wsb.share(str(wt))["shared"] == 3

    assert _snapshot(wt) == before
    assert _snapshot(main) == main_before
    assert _git(wt, "status", "--porcelain") == status == " M edited-here.txt\n"
    swapped = {n for n in before if (wt / n).lstat().st_ino != inodes[n]}
    assert len(swapped) == 3 and {"same.txt", "run.sh"} < swapped


@pytest.mark.skipif(sys.platform != "darwin", reason="APFS clones")
def test_shared_files_hold_no_private_blocks_and_writes_stay_local(trees):
    main, wt = trees
    result = wsb.share(str(wt))
    if result["shared"] == 0:
        pytest.skip("tmp dir is not on APFS")
    assert result["before"] >= 5 * 8192
    assert wsb.disk_bytes(wt / "same.txt")[1] == 0
    assert result["after"] == sum(wsb.disk_bytes(wt / n)[1] for n in ("edited-here.txt", "edited-there.txt"))
    assert wsb.share(str(wt))["shared"] == 0
    with open(wt / "same.txt", "ab") as fh:
        fh.write(b"mine")
    assert (main / "same.txt").read_bytes() == BLOCK + b"same.txt"


def test_a_file_edited_during_the_swap_is_kept(trees, monkeypatch):
    main, wt = trees

    def clone_then_edit(src, dst):
        shutil.copyfile(src, dst)
        os.utime(wt / "same.txt", ns=(1, 1))
        return True

    monkeypatch.setattr(wsb, "clone", clone_then_edit)
    ino = (wt / "same.txt").lstat().st_ino
    assert wsb.share_file(str(main / "same.txt"), str(wt / "same.txt")) is False
    assert (wt / "same.txt").lstat().st_ino == ino
    assert not list(wt.glob("*.wtshare.*"))


@pytest.mark.parametrize("swapped_in_before_the_clone", [False, True])
def test_a_sibling_symlink_never_replaces_a_file(trees, monkeypatch, swapped_in_before_the_clone):
    main, wt = trees
    _copy_where_clones_are_missing(monkeypatch)
    for name in ("note", "twin"):
        (main / name).write_text("same")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "short files")
    _git(wt, "checkout", "-q", "-f", "--detach", "main")
    (wt / "note").chmod(0o600)
    os.utime(wt / "twin", ns=(1, 1))
    link = lambda: ((main / "note").unlink(), (main / "note").symlink_to("twin"))
    if swapped_in_before_the_clone:
        real = wsb.clone
        monkeypatch.setattr(wsb, "clone", lambda src, dst: bool(link()) and real(src, dst))
    else:
        link()
    before = _snapshot(wt)
    assert wsb.share_file(str(main / "note"), str(wt / "note")) is False
    assert not (wt / "note").is_symlink()
    assert _snapshot(wt) == before
    assert _git(wt, "status", "--porcelain") == ""


def test_a_hard_linked_file_stays_linked(trees, monkeypatch, tmp_path):
    main, wt = trees
    _copy_where_clones_are_missing(monkeypatch)
    os.link(wt / "same.txt", tmp_path / "other-name")
    assert wsb.share(str(wt))["shared"] == 2
    assert (wt / "same.txt").samefile(tmp_path / "other-name")
