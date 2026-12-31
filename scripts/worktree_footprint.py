#!/usr/bin/env python3
from __future__ import annotations

import argparse
import collections
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wt_share_blocks import disk_bytes, private_total

ROOT = Path(__file__).resolve().parents[1]
MAX_TREE_MB = 215
MAX_TREE_FILES = 12_000
MAX_FILE_MB = 1
BIG_FILES = {"slop/map.json"}
BLOCK_SIZE = 4096
POST_SETUP_PATHS = (
    "venv",
    "app/node_modules",
    "app/.next",
    "node_modules",
    "web/node_modules",
)


def _git(args: list[str], cwd: Path = ROOT) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True, errors="replace")


def parse_ls_tree(raw: str) -> list[tuple[str, int, str]]:
    entries: list[tuple[str, int, str]] = []
    for line in raw.split("\0"):
        if not line or "\t" not in line:
            continue
        meta, path = line.split("\t", 1)
        parts = meta.split()
        if len(parts) < 4 or parts[1] != "blob":
            continue
        entries.append((parts[2], int(parts[3]), path))
    return entries


def apfs_blocks_bytes(size: int) -> int:
    if size <= 0:
        return 0
    return ((size + BLOCK_SIZE - 1) // BLOCK_SIZE) * BLOCK_SIZE


def summarize_tree(entries: list[tuple[str, int, str]], top_n: int = 15) -> dict:
    total_bytes = 0
    total_apfs = 0
    by_top: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    by_sub: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    by_ext: dict[str, list[int]] = collections.defaultdict(lambda: [0, 0])
    by_hash: dict[tuple[str, int], list[str]] = collections.defaultdict(list)
    largest: list[tuple[int, str]] = []

    for sha, size, path in entries:
        total_bytes += size
        total_apfs += apfs_blocks_bytes(size)
        parts = path.split("/")
        top = parts[0] if len(parts) > 1 else "(root)"
        sub = "/".join(parts[:2]) if len(parts) > 2 else top
        ext = os.path.splitext(path)[1].lower() or "(none)"
        by_top[top][0] += size
        by_top[top][1] += 1
        by_sub[sub][0] += size
        by_sub[sub][1] += 1
        by_ext[ext][0] += size
        by_ext[ext][1] += 1
        by_hash[(sha, size)].append(path)
        largest.append((size, path))

    dup_bytes = sum(sz * (len(ps) - 1) for (_, sz), ps in by_hash.items() if len(ps) > 1)
    dup_files = sum(len(ps) - 1 for ps in by_hash.values() if len(ps) > 1)

    return {
        "total_files": len(entries),
        "total_bytes": total_bytes,
        "estimated_apfs_bytes": total_apfs,
        "duplicate_blob_files": dup_files,
        "duplicate_blob_bytes": dup_bytes,
        "top_dirs": [
            {"path": k, "bytes": v[0], "files": v[1]}
            for k, v in sorted(by_top.items(), key=lambda x: -x[1][0])[:top_n]
        ],
        "second_level_dirs": [
            {"path": k, "bytes": v[0], "files": v[1]}
            for k, v in sorted(by_sub.items(), key=lambda x: -x[1][0])[:top_n]
        ],
        "extensions": [
            {"ext": k, "bytes": v[0], "files": v[1]}
            for k, v in sorted(by_ext.items(), key=lambda x: -x[1][0])[:top_n]
        ],
        "largest_files": [
            {"path": p, "bytes": s}
            for s, p in sorted(largest, reverse=True)[:top_n]
        ],
    }


def over_budget(entries: list[tuple[str, int, str]]) -> list[str]:
    mb, files = sum(size for _, size, _ in entries) / 1e6, len(entries)
    problems = [
        f"{path} is {size / 1e6:.1f} MB (limit {MAX_FILE_MB} MB per file)"
        for _, size, path in entries if size > MAX_FILE_MB * 1e6 and path not in BIG_FILES
    ]
    if mb > MAX_TREE_MB:
        problems.append(f"tracked files total {mb:.0f} MB (limit {MAX_TREE_MB} MB)")
    if files > MAX_TREE_FILES:
        problems.append(f"{files:,} tracked files (limit {MAX_TREE_FILES:,})")
    return problems


def dir_disk_bytes(top: Path) -> tuple[int, int, int]:
    files = allocated = private = 0
    for folder, _, names in os.walk(top):
        for name in names:
            try:
                alloc, own = disk_bytes(os.path.join(folder, name))
            except OSError:
                continue
            files, allocated, private = files + 1, allocated + alloc, private + own
    return files, allocated, private


def inspect_post_setup(root: Path = ROOT) -> list[dict]:
    rows = []
    for rel in POST_SETUP_PATHS:
        p = root / rel
        if not p.exists() and not p.is_symlink():
            rows.append({"path": rel, "kind": "absent", "bytes": 0, "private_bytes": 0})
            continue
        if p.is_symlink():
            rows.append({"path": rel, "kind": "symlink", "target": os.readlink(p), "bytes": 0, "private_bytes": 0})
            continue
        files, allocated, private = dir_disk_bytes(p)
        rows.append({"path": rel, "kind": "dir", "bytes": allocated, "private_bytes": private, "files": files})
    return rows


def worktree_rows() -> list[dict]:
    roots = [line[9:] for line in _git(["worktree", "list", "--porcelain"]).splitlines() if line.startswith("worktree ")]
    rows = []
    for root in filter(os.path.isdir, roots):
        try:
            paths = [p for p in _git(["ls-files", "-z"], Path(root)).split("\0") if p]
        except subprocess.CalledProcessError:
            continue
        own_deps = [rel for rel in POST_SETUP_PATHS if (Path(root) / rel).is_dir() and not (Path(root) / rel).is_symlink()]
        rows.append({"path": root, "files": len(paths), "private_bytes": private_total(root, paths), "own_deps": own_deps})
    return sorted(rows, key=lambda r: -r["private_bytes"])


def print_worktrees(rows: list[dict]) -> None:
    for r in rows:
        print(f"{r['private_bytes'] / 1e6:9.1f} MB {r['files']:7,d} files  {r['path']}  own deps: {', '.join(r['own_deps']) or 'none'}")
    print(f"{sum(r['private_bytes'] for r in rows) / 1e6:9.1f} MB {sum(r['files'] for r in rows):7,d} files  total in {len(rows)} checkouts")


def print_report(summary: dict, post_setup: list[dict], ref: str, checkout_private: int) -> None:
    tot_mb = summary["total_bytes"] / 1e6
    apfs_mb = summary["estimated_apfs_bytes"] / 1e6
    dup_mb = summary["duplicate_blob_bytes"] / 1e6
    print(
        f"ref={ref} files={summary['total_files']:,} "
        f"logical={tot_mb:.2f} MB est_apfs={apfs_mb:.2f} MB "
        f"dup_blobs={summary['duplicate_blob_files']:,} ({dup_mb:.2f} MB)"
    )
    print("\nTop directories:")
    for row in summary["top_dirs"]:
        pct = (row["bytes"] / summary["total_bytes"] * 100) if summary["total_bytes"] else 0.0
        print(f"  {row['path']:28s} {row['bytes'] / 1e6:8.2f} MB ({pct:5.1f}%)  {row['files']:6,d} files")
    print("\nSecond-level directories:")
    for row in summary["second_level_dirs"]:
        pct = (row["bytes"] / summary["total_bytes"] * 100) if summary["total_bytes"] else 0.0
        print(f"  {row['path']:40s} {row['bytes'] / 1e6:8.2f} MB ({pct:5.1f}%)  {row['files']:6,d} files")
    print(f"\nThis checkout's tracked files hold {checkout_private / 1e6:.2f} MB that no other file shares")
    print("\nPost-checkout setup:")
    for row in post_setup:
        if row["kind"] == "symlink":
            print(f"  {row['path']:20s} symlink -> {row['target']} (0 MB extra)")
        elif row["kind"] == "dir":
            print(f"  {row['path']:20s} dir     {row['bytes'] / 1e6:8.2f} MB, {row['private_bytes'] / 1e6:.2f} MB not shared, {row['files']:,} files")
        else:
            print(f"  {row['path']:20s} absent")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Measure git worktree footprint.")
    ap.add_argument("--ref", default="HEAD", help="Git ref to measure (default: HEAD)")
    ap.add_argument("--top", type=int, default=15, help="Rows per section")
    ap.add_argument("--json", action="store_true", help="Emit JSON report")
    ap.add_argument("--worktrees", action="store_true", help="Disk each checkout holds alone (about 1 s per checkout)")
    args = ap.parse_args(argv)

    if args.worktrees:
        rows = worktree_rows()
        print(json.dumps(rows, indent=2)) if args.json else print_worktrees(rows)
        return 0
    raw = _git(["ls-tree", "-r", "-l", "-z", args.ref])
    summary = summarize_tree(parse_ls_tree(raw), top_n=args.top)
    checkout_private = private_total(str(ROOT), _git(["ls-files", "-z"]).split("\0")[:-1])
    post = inspect_post_setup(ROOT)
    if args.json:
        print(json.dumps({"ref": args.ref, "summary": summary, "post_setup": post, "checkout_private_bytes": checkout_private}, indent=2))
    else:
        print_report(summary, post, args.ref, checkout_private)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
