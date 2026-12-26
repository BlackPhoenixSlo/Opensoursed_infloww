from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "wt-setup.sh"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True)


def _init_repo(main: Path) -> None:
    main.mkdir()
    _git(main, "init", "-b", "main")
    _git(main, "config", "user.email", "t@example.com")
    _git(main, "config", "user.name", "t")


def test_wt_setup_links_deps_copies_tsbuildinfo_and_keeps_full_tree(tmp_path: Path):
    main = tmp_path / "main"
    wt = tmp_path / "wt"
    _init_repo(main)

    (main / "app/public/of-mirror").mkdir(parents=True)
    (main / "app/public/of-mirror/keep.html").write_text("<p>ok</p>\n")
    (main / "app/pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    (main / "web").mkdir()
    (main / "web/index.html").write_text("<p>web</p>\n")
    (main / "web/pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n")
    (main / "requirements.txt").write_text("pytest==9.0.0\n")
    (main / ".gitignore").write_text("venv\nnode_modules\n*.tsbuildinfo\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "init")

    (main / "venv/bin").mkdir(parents=True)
    (main / "venv/bin/python").write_text("")
    (main / "app/node_modules/pkg").mkdir(parents=True)
    (main / "app/node_modules/pkg/index.d.ts").write_text("export {};\n")
    (main / "web/node_modules/pkg").mkdir(parents=True)
    (main / "app/tsconfig.tsbuildinfo").write_text(
        '{"version":"5.9.3","fileNames":["./node_modules/pkg/index.d.ts","./src/a.ts"],"fileInfos":{}}\n'
    )

    _git(main, "worktree", "add", "-q", "-b", "feat", str(wt), "main")

    help_r = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True, check=True)
    assert "writes into them" in help_r.stdout
    assert "only against main's requirements.txt" in help_r.stdout

    on_main = subprocess.run(["bash", str(SCRIPT), str(main)], capture_output=True, text=True, check=True)
    assert "main checkout" in on_main.stdout

    res = subprocess.run(["bash", str(SCRIPT), str(wt)], capture_output=True, text=True, check=True)
    assert "tsbuildinfo: copied" in res.stdout
    assert "writes into main's deps" in res.stderr
    assert (wt / "venv").is_symlink() and (wt / "venv").resolve() == (main / "venv").resolve()
    assert (wt / "app/node_modules").is_symlink()
    assert (wt / "web/node_modules").is_symlink()
    info = json.loads((wt / "app/tsconfig.tsbuildinfo").read_text())
    assert info["fileNames"][1] == "./src/a.ts"
    assert info["fileNames"][0].endswith("main/app/node_modules/pkg/index.d.ts")
    assert not (wt / "app/tsconfig.tsbuildinfo").is_symlink()
    assert (wt / "app/public/of-mirror/keep.html").exists()
    assert _git(wt, "status", "--porcelain") == ""

    (wt / "app/tsconfig.tsbuildinfo").write_text('{"local":true}\n')
    again = subprocess.run(["bash", str(SCRIPT), str(wt)], capture_output=True, text=True, check=True)
    assert "tsbuildinfo: kept" in again.stdout
    assert (wt / "app/tsconfig.tsbuildinfo").read_text() == '{"local":true}\n'

    refreshed = subprocess.run(["bash", str(SCRIPT), "--refresh-tsbuildinfo", str(wt)], capture_output=True, text=True, check=True)
    assert "tsbuildinfo: copied" in refreshed.stdout
    assert json.loads((wt / "app/tsconfig.tsbuildinfo").read_text())["version"] == "5.9.3"


def test_wt_setup_refuses_mismatched_locks_and_skips_truncated_tsbuildinfo(tmp_path: Path):
    main = tmp_path / "main"
    wt_mismatch = tmp_path / "wt-mismatch"
    wt_trunc = tmp_path / "wt-trunc"
    _init_repo(main)
    (main / "app").mkdir()
    (main / "web").mkdir()
    (main / "app/pnpm-lock.yaml").write_text("lock: v1\n")
    (main / "web/pnpm-lock.yaml").write_text("lock: v1\n")
    (main / "requirements.txt").write_text("a==1.0\n")
    (main / ".gitignore").write_text("venv\nnode_modules\n*.tsbuildinfo\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "init")
    (main / "venv/bin").mkdir(parents=True)
    (main / "app/node_modules/pkg").mkdir(parents=True)
    (main / "web/node_modules/pkg").mkdir(parents=True)
    (main / "app/tsconfig.tsbuildinfo").write_text('{"version":"5.9.3","fileNames":[],"fileInfos":{}}\n')

    _git(main, "worktree", "add", "-q", "-b", "mismatch", str(wt_mismatch), "main")
    (wt_mismatch / "app/pnpm-lock.yaml").write_text("lock: v2\n")
    (wt_mismatch / "web/pnpm-lock.yaml").write_text("lock: v2\n")
    (wt_mismatch / "requirements.txt").write_text("a==2.0\n")

    r_mis = subprocess.run(["bash", str(SCRIPT), str(wt_mismatch)], capture_output=True, text=True, check=True)
    assert not (wt_mismatch / "venv").exists()
    assert not (wt_mismatch / "app/node_modules").exists()
    assert not (wt_mismatch / "web/node_modules").exists()
    assert not (wt_mismatch / "app/tsconfig.tsbuildinfo").exists()
    assert "refusing to link venv" in r_mis.stderr
    assert "refusing to link app/node_modules" in r_mis.stderr
    assert "refusing to link web/node_modules" in r_mis.stderr
    assert "tsbuildinfo: skipped (lock mismatch)" in r_mis.stdout

    (main / "app/tsconfig.tsbuildinfo").write_text('{"version":"5.9.3","fileNames":[')
    _git(main, "worktree", "add", "-q", "-b", "trunc", str(wt_trunc), "main")
    r_tr = subprocess.run(["bash", str(SCRIPT), str(wt_trunc)], capture_output=True, text=True, check=True)
    assert not (wt_trunc / "app/tsconfig.tsbuildinfo").exists()
    assert "tsbuildinfo: skipped (invalid)" in r_tr.stdout
    assert "skipping invalid or truncated" in r_tr.stderr

    (main / "app/tsconfig.tsbuildinfo").write_text('{"version":"5.9.3","fileNames":[],"fileInfos":{}}\n')
    (main / "app/node_modules/.pnpm").mkdir(parents=True)
    (main / "app/node_modules/.pnpm/lock.yaml").write_text("lock: v1\n")
    wt_existing = tmp_path / "wt-existing"
    _git(main, "worktree", "add", "-q", "-b", "existing", str(wt_existing), "main")
    r_init = subprocess.run(["bash", str(SCRIPT), str(wt_existing)], capture_output=True, text=True, check=True)
    assert "tsbuildinfo: copied" in r_init.stdout
    (wt_existing / "requirements.txt").write_text("a==3.0\n")
    (wt_existing / "app/pnpm-lock.yaml").write_text("lock: v3\n")
    (wt_existing / "web/pnpm-lock.yaml").write_text("lock: v3\n")
    r_re = subprocess.run(
        ["bash", str(SCRIPT), "--refresh-tsbuildinfo", str(wt_existing)],
        capture_output=True, text=True, check=True,
    )
    assert "existing link venv" in r_re.stderr
    assert "existing link app/node_modules" in r_re.stderr
    assert "existing link web/node_modules" in r_re.stderr
    assert "installed lock" in r_re.stderr
    assert "tsbuildinfo: skipped (lock mismatch)" in r_re.stdout


def test_wt_setup_refuses_stale_installed_lock_and_lock_missing_in_main(tmp_path: Path):
    main = tmp_path / "main"
    _init_repo(main)
    (main / "app").mkdir()
    (main / "web").mkdir()
    (main / "app/pnpm-lock.yaml").write_text("lock: v1\n")
    (main / "web/pnpm-lock.yaml").write_text("lock: v1\n")
    (main / ".gitignore").write_text("venv\nnode_modules\n*.tsbuildinfo\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "init")
    (main / "venv/bin").mkdir(parents=True)
    for d in ("app", "web"):
        (main / d / "node_modules/.pnpm").mkdir(parents=True)
        (main / d / "node_modules/.pnpm/lock.yaml").write_text("lock: v1\n")
    (main / "app/tsconfig.tsbuildinfo").write_text('{"version":"5.9.3","fileNames":[],"fileInfos":{}}\n')

    clean = tmp_path / "wt-clean"
    _git(main, "worktree", "add", "-q", "-b", "clean", str(clean), "main")
    r_ok = subprocess.run(["bash", str(SCRIPT), str(clean)], capture_output=True, text=True, check=True)
    assert "refused: none" in r_ok.stdout and "tsbuildinfo: copied" in r_ok.stdout
    assert (clean / "venv").is_symlink() and (clean / "app/node_modules").is_symlink()

    for d in ("app", "web"):
        (main / d / "node_modules/.pnpm/lock.yaml").write_text("lock: v0\n")
    stale = tmp_path / "wt-stale"
    _git(main, "worktree", "add", "-q", "-b", "stale", str(stale), "main")
    (stale / "requirements.txt").write_text("a==1.0\n")
    r = subprocess.run(["bash", str(SCRIPT), str(stale)], capture_output=True, text=True, check=True)
    assert not (stale / "app/node_modules").exists()
    assert not (stale / "web/node_modules").exists()
    assert not (stale / "venv").exists()
    assert "refusing to link app/node_modules (installed lock" in r.stderr
    assert "refusing to link venv" in r.stderr
    assert "refused: venv app/node_modules web/node_modules" in r.stdout
    assert "tsbuildinfo: skipped (lock mismatch)" in r.stdout


def test_wt_setup_respects_no_tsbuildinfo(tmp_path: Path):
    main = tmp_path / "main"
    wt = tmp_path / "wt"
    _init_repo(main)
    (main / "app").mkdir()
    (main / "app/a.ts").write_text("export const a = 1;\n")
    (main / ".gitignore").write_text("venv\nnode_modules\n*.tsbuildinfo\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "init")
    (main / "app/tsconfig.tsbuildinfo").write_text('{"version":"5.9.3","fileNames":[],"fileInfos":{}}\n')
    _git(main, "worktree", "add", "-q", "-b", "feat", str(wt), "main")

    res = subprocess.run(["bash", str(SCRIPT), "--no-tsbuildinfo", str(wt)], capture_output=True, text=True, check=True)
    assert "tsbuildinfo: skipped" in res.stdout
    assert not (wt / "app/tsconfig.tsbuildinfo").exists()


def test_wt_setup_warm_tsc_has_no_false_green(tmp_path: Path):
    tsc = ROOT / "app" / "node_modules" / ".bin" / "tsc"
    if not tsc.exists():
        pytest.skip(f"tsc not found at {tsc}")
    main = tmp_path / "main"
    wt = tmp_path / "wt"
    _init_repo(main)
    (main / "app/src").mkdir(parents=True)
    (main / "app/tsconfig.json").write_text(json.dumps({
        "compilerOptions": {
            "target": "ES2020",
            "module": "ESNext",
            "moduleResolution": "bundler",
            "skipLibCheck": True,
            "strict": True,
            "noEmit": True,
            "incremental": True,
            "tsBuildInfoFile": "./tsconfig.tsbuildinfo",
        },
        "include": ["src/**/*.ts"],
    }))
    (main / "app/src/dep.ts").write_text("export function twice(n: number): number { return n * 2; }\n")
    (main / "app/src/caller.ts").write_text("import { twice } from './dep';\nexport const out: number = twice(21);\n")
    (main / ".gitignore").write_text("node_modules\n*.tsbuildinfo\n")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "init")
    (main / "app/node_modules").symlink_to((ROOT / "app/node_modules").resolve())

    r_main = subprocess.run([str(tsc), "--noEmit", "-p", str(main / "app/tsconfig.json")], capture_output=True, text=True, timeout=60)
    assert r_main.returncode == 0, r_main.stdout + r_main.stderr
    assert (main / "app/tsconfig.tsbuildinfo").is_file()

    _git(main, "worktree", "add", "-q", "-b", "feat", str(wt), "main")
    setup = subprocess.run(["bash", str(SCRIPT), str(wt)], capture_output=True, text=True, check=True)
    assert "tsbuildinfo: copied" in setup.stdout

    ok = subprocess.run([str(tsc), "--noEmit", "-p", str(wt / "app/tsconfig.json")], capture_output=True, text=True, timeout=60)
    assert ok.returncode == 0, ok.stdout + ok.stderr

    (wt / "app/src/caller.ts").write_text("import { twice } from './dep';\nexport const out: string = twice(21);\n")
    direct_err = subprocess.run([str(tsc), "--noEmit", "-p", str(wt / "app/tsconfig.json")], capture_output=True, text=True, timeout=60)
    assert direct_err.returncode != 0 and "caller.ts" in direct_err.stdout, direct_err.stdout + direct_err.stderr

    (wt / "app/src/caller.ts").write_text("import { twice } from './dep';\nexport const out: number = twice(21);\n")
    (wt / "app/src/dep.ts").write_text("export function twice(n: string): string { return n + n; }\n")
    importer_err = subprocess.run([str(tsc), "--noEmit", "-p", str(wt / "app/tsconfig.json")], capture_output=True, text=True, timeout=60)
    assert importer_err.returncode != 0 and "caller.ts" in importer_err.stdout, importer_err.stdout + importer_err.stderr
