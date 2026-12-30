#!/usr/bin/env python3
from __future__ import annotations

import fcntl
import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

PYTHON = "3.12"
LOCKS = {"venv": "requirements.txt", "app/node_modules": "app/pnpm-lock.yaml", "web/node_modules": "web/pnpm-lock.yaml"}
MARKER = ".built"


def store_dir() -> Path:
    return Path(os.environ.get("WT_DEPS_DIR") or Path.home() / ".cache/infloww-wt-deps")


def installed(tree: Path) -> str:
    lock = tree / ".pnpm/lock.yaml"
    if lock.is_file():
        return hashlib.sha256(lock.read_bytes()).hexdigest()
    return "\n".join(sorted(p.name for p in tree.glob("lib/python*/site-packages/*.dist-info")))


def build(rel: str, root: Path, home: Path) -> Path:
    run = lambda *cmd: subprocess.run(cmd, cwd=home, check=True, stdout=sys.stderr)
    lock = root / LOCKS[rel]
    shutil.copy(lock, home)
    if rel == "venv":
        run("uv", "venv", "-q", "--python", PYTHON, "venv")
        run("uv", "pip", "install", "-q", "-p", "venv/bin/python", "-r", lock.name, "pytest", "pytest-xdist")
    else:
        shutil.copy(lock.with_name("package.json"), home)
        run("pnpm", "install", "--frozen-lockfile", "--prefer-offline", "--reporter=silent")
    return home / Path(rel).name


def shared_tree(rel: str, root: Path) -> Path:
    salt = f"{sys.platform}-{platform.machine()}-{PYTHON if rel == 'venv' else ''}"
    digest = hashlib.sha256((root / LOCKS[rel]).read_bytes() + salt.encode()).hexdigest()[:12]
    name = f"{rel.split('/')[0]}-{digest}"
    store = store_dir()
    store.mkdir(parents=True, exist_ok=True)
    with (store / f"{name}.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        n = 0
        while True:
            home = store / f"{name}.{n}"
            tree, marker = home / Path(rel).name, home / MARKER
            if not marker.is_file():
                break
            if tree.is_dir() and installed(tree) == marker.read_text():
                return tree
            n += 1
        print(f"wt-deps: building {tree} once for every worktree with this {LOCKS[rel]}", file=sys.stderr)
        shutil.rmtree(home, ignore_errors=True)
        home.mkdir()
        build(rel, root, home)
        marker.write_text(installed(tree))
        return tree


def main() -> int:
    rel, root = sys.argv[1], Path(sys.argv[2])
    try:
        print(shared_tree(rel, root))
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"wt-deps: no shared {rel}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
