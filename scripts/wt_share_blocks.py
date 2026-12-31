#!/usr/bin/env python3
"""Make a git worktree's files share disk blocks with sibling checkouts (APFS clones). File contents never change."""
from __future__ import annotations

import argparse
import ctypes
import filecmp
import itertools
import os
import stat
import struct
import subprocess
import sys
from pathlib import Path

MAX_SIBLINGS = 20
ATTR_BIT_MAP_COUNT = 5
ATTR_CMN_RETURNED_ATTRS = 0x80000000
ATTR_FILE_ALLOCSIZE = 0x4
ATTR_CMNEXT_PRIVATESIZE = 0x8
FSOPT_NOFOLLOW = 0x1
FSOPT_ATTR_CMN_EXTENDED = 0x20
CLONE_NOFOLLOW = 0x1


class _AttrList(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_ushort)] + [
        (name, ctypes.c_uint32) for name in ("common", "vol", "dir", "file", "fork")
    ]


_LIBC = ctypes.CDLL(None, use_errno=True) if sys.platform == "darwin" else None


def disk_bytes(path: str | Path) -> tuple[int, int]:
    """(allocated, private): private = blocks no other file shares, i.e. what deleting this file frees."""
    if _LIBC is not None:
        attrs = _AttrList(ATTR_BIT_MAP_COUNT, 0, ATTR_CMN_RETURNED_ATTRS, 0, 0, ATTR_FILE_ALLOCSIZE, ATTR_CMNEXT_PRIVATESIZE)
        buf = ctypes.create_string_buffer(64)
        opts = FSOPT_NOFOLLOW | FSOPT_ATTR_CMN_EXTENDED
        if _LIBC.getattrlist(os.fsencode(path), ctypes.byref(attrs), buf, 64, opts) == 0:
            _, _, _, _, got_file, got_fork = struct.unpack_from("<6I", buf.raw)
            if got_file & ATTR_FILE_ALLOCSIZE and got_fork & ATTR_CMNEXT_PRIVATESIZE:
                return struct.unpack_from("<qq", buf.raw, 24)
    allocated = os.lstat(path).st_blocks * 512
    return allocated, allocated


def clone(src: str, dst: str) -> bool:
    return _LIBC is not None and _LIBC.clonefile(os.fsencode(src), os.fsencode(dst), CLONE_NOFOLLOW) == 0


def _git(cwd: str, *args: str) -> str:
    return subprocess.check_output(["git", "-C", cwd, *args], encoding="utf-8", errors="surrogateescape")


def index_blobs(root: str) -> dict[str, str]:
    blobs = {}
    for line in _git(root, "ls-files", "-s", "-z").split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            mode, sha, _ = meta.split()
            if mode.startswith("100"):
                blobs[path] = f"{mode} {sha}"
    return blobs


def sibling_checkouts(root: str) -> list[str]:
    """Main checkout first, then the worktrees whose index changed last."""
    common = Path(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    worktrees = []
    for admin in (common / "worktrees").glob("*"):
        try:
            worktrees.append(((admin / "index").stat().st_mtime, str(Path((admin / "gitdir").read_text().strip()).parent)))
        except OSError:
            continue
    paths = [str(common.parent)] + [path for _, path in sorted(worktrees, reverse=True)]
    return [p for p in paths if os.path.isdir(p) and os.path.realpath(p) != root][:MAX_SIBLINGS]


def _identity(st: os.stat_result) -> tuple:
    return st.st_ino, st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def share_file(src: str, dst: str, tmp: str) -> bool:
    """Swap dst for a clone of src, made at tmp. The clone is compared with dst, so an edited src or dst is left alone."""
    try:
        before, source = os.lstat(dst), os.lstat(src)
        if not (stat.S_ISREG(before.st_mode) and stat.S_ISREG(source.st_mode)):
            return False
        if before.st_nlink > 1 or source.st_size != before.st_size or not clone(src, tmp):
            return False
        try:
            if not stat.S_ISREG(os.lstat(tmp).st_mode) or not filecmp.cmp(tmp, dst, shallow=False):
                return False
            os.chmod(tmp, stat.S_IMODE(before.st_mode))
            os.utime(tmp, ns=(before.st_atime_ns, before.st_mtime_ns))
            if _identity(os.lstat(dst)) != _identity(before):
                return False
            os.replace(tmp, dst)
            return True
        finally:
            if os.path.lexists(tmp):
                os.unlink(tmp)
    except OSError:
        return False


def private_total(root: str, paths) -> int:
    total = 0
    for rel in paths:
        try:
            total += disk_bytes(os.path.join(root, rel))[1]
        except OSError:
            pass
    return total


def share(root: str) -> dict:
    root = os.path.realpath(root)
    mine = index_blobs(root)
    before = private_total(root, mine)
    pending = {}
    for rel, blob in mine.items():
        full = os.path.join(root, rel)
        try:
            if os.path.isfile(full) and disk_bytes(full)[1] > 0:
                pending[rel] = blob
        except OSError:
            continue
    tmp = os.path.join(_git(root, "rev-parse", "--path-format=absolute", "--git-dir").strip(), f"wtshare.{os.getpid()}")
    tries = itertools.count()
    shared = 0
    for sibling in sibling_checkouts(root):
        if not pending:
            break
        try:
            theirs = index_blobs(sibling)
        except (OSError, subprocess.CalledProcessError):
            continue
        for rel in [r for r, blob in pending.items() if theirs.get(r) == blob]:
            if share_file(os.path.join(sibling, rel), os.path.join(root, rel), f"{tmp}.{next(tries)}"):
                del pending[rel]
                shared += 1
    if shared:
        subprocess.run(["git", "-C", root, "update-index", "-q", "--refresh"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return {"files": len(mine), "shared": shared, "before": before, "after": private_total(root, mine)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("worktree", nargs="?", default=".")
    root = _git(ap.parse_args().worktree, "rev-parse", "--show-toplevel").strip()
    if _LIBC is None:
        print("wt_share_blocks: skipped (APFS clones are macOS only)")
        return 0
    r = share(root)
    print(f"wt_share_blocks: {r['shared']:,} of {r['files']:,} files now share blocks; private {r['before'] / 1e6:.1f} -> {r['after'] / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
