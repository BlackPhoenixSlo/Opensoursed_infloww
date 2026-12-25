#!/usr/bin/env python3
from __future__ import annotations

import argparse
import collections
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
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


def inspect_post_setup(root: Path = ROOT) -> list[dict]:
    rows = []
    for rel in POST_SETUP_PATHS:
        p = root / rel
        if not p.exists() and not p.is_symlink():
            rows.append({"path": rel, "kind": "absent", "bytes": 0})
            continue
        if p.is_symlink():
            rows.append({"path": rel, "kind": "symlink", "target": os.readlink(p), "bytes": 0})
            continue
        out = subprocess.check_output(["du", "-sk", str(p)], text=True)
        kb = int(out.split()[0])
        rows.append({"path": rel, "kind": "dir", "bytes": kb * 1024})
    return rows


def print_report(summary: dict, post_setup: list[dict], ref: str) -> None:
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
    print("\nPost-checkout setup:")
    for row in post_setup:
        if row["kind"] == "symlink":
            print(f"  {row['path']:20s} symlink -> {row['target']} (0 MB extra)")
        elif row["kind"] == "dir":
            print(f"  {row['path']:20s} dir     {row['bytes'] / 1e6:8.2f} MB")
        else:
            print(f"  {row['path']:20s} absent")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Measure git worktree footprint.")
    ap.add_argument("--ref", default="HEAD", help="Git ref to measure (default: HEAD)")
    ap.add_argument("--top", type=int, default=15, help="Rows per section")
    ap.add_argument("--json", action="store_true", help="Emit JSON report")
    args = ap.parse_args(argv)

    raw = _git(["ls-tree", "-r", "-l", "-z", args.ref])
    summary = summarize_tree(parse_ls_tree(raw), top_n=args.top)
    post = inspect_post_setup(ROOT)
    if args.json:
        print(json.dumps({"ref": args.ref, "summary": summary, "post_setup": post}, indent=2))
    else:
        print_report(summary, post, args.ref)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
