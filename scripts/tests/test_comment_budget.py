import os
import subprocess
import sys

from comment_gate_common import JS, OTHER, PY, PY_PRUNED, commit, git, repo, run, write


def test_budget_check_teaches_and_allow_raises(repo):
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    write(repo, "a.py", PY + "# new note\n")
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1
    assert "Rename/extract instead" in r.stderr and "src/a.py" in r.stderr
    assert run(repo, "comment_budget.py", "--allow", "src/a.py").returncode == 2
    assert run(repo, "comment_budget.py", "--allow", "src/a.py", "--reason", "   ").returncode == 2
    assert run(repo, "comment_budget.py", "--check").returncode == 1
    assert run(repo, "comment_budget.py", "--allow", "src/a.py", "--reason", "OF quirk").returncode == 0
    assert run(repo, "comment_budget.py", "--check").returncode == 0


def test_budget_counts(repo):
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    import json
    files = json.loads((repo / "scripts" / "comment-budget.json").read_text())["files"]
    assert files["src/a.py"] == 6
    assert files["src/c.sh"] == 2
    assert files["src/d.mjs"] == 1


def test_check_fails_on_unparsed_and_new_file_with_comments(repo):
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    commit(repo, {"bad.py": "def (:\n", "new.py": "# hi\nx = 1\n"})
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1
    assert "unparsed: src/bad.py" in r.stderr
    assert "Comment added in src/new.py:1" in r.stderr


def test_lower_never_raises_and_drops_deleted(repo):
    import json
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    budget = repo / "scripts" / "comment-budget.json"
    before = json.loads(budget.read_text())["files"]
    write(repo, "a.py", PY + "# more\n")
    git(repo, "rm", "-q", "src/c.sh")
    assert run(repo, "comment_budget.py", "--lower", "src/a.py", "src/c.sh").returncode == 0
    after = json.loads(budget.read_text())["files"]
    assert after["src/a.py"] == before["src/a.py"]
    assert "src/c.sh" not in after
    write(repo, "a.py", PY_PRUNED)
    assert run(repo, "comment_budget.py", "--lower").returncode == 0
    assert json.loads(budget.read_text())["files"].get("src/a.py", 0) < before["src/a.py"]


def test_growth_needs_new_allow_reason(repo):
    import json
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    budget = repo / "scripts" / "comment-budget.json"
    b = json.loads(budget.read_text())
    b["files"]["src/a.py"] += 1
    budget.write_text(json.dumps(b))
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "src/a.py" in r.stderr
    write(repo, "a.py", PY + "# why\n")
    assert run(repo, "comment_budget.py", "--allow", "src/a.py", "--reason", "OF quirk").returncode == 0
    assert run(repo, "comment_budget.py", "--check").returncode == 0


def test_jsx_text_slashes_not_counted(repo):
    commit(repo, {"q.tsx": "export const Q = () => <p>// not /* a */ comment</p>;\n"})
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    import json
    files = json.loads((repo / "scripts" / "comment-budget.json").read_text())["files"]
    assert "src/q.tsx" not in files


def test_growth_passes_without_base_budget_and_fails_cleanly_on_bad_rev(repo, monkeypatch):
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 0 and "growth check passes" in r.stdout
    monkeypatch.setenv("COMMENT_BASE", "missing")
    for args in (("--check",), ("--check", "--changed")):
        r = run(repo, "comment_budget.py", *args)
        assert r.returncode == 1 and "cannot resolve merge base" in r.stderr and "Traceback" not in r.stderr


def test_growth_needs_changed_reason_and_exact_count(repo):
    import json
    write(repo, "a.py", PY + "# why\n")
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    assert run(repo, "comment_budget.py", "--allow", "src/a.py", "--reason", "OF quirk").returncode == 0
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    budget = repo / "scripts" / "comment-budget.json"
    base = json.loads(budget.read_text())
    write(repo, "a.py", PY + "# why\n# more\n")
    for files, reason, why in [(base["files"]["src/a.py"] + 2, " of  QUIRK ", "without a new --allow reason"),
                               (base["files"]["src/a.py"] + 5, "other quirk", "current count")]:
        b = json.loads(json.dumps(base))
        b["files"]["src/a.py"], b["allow"]["src/a.py"] = files, reason
        budget.write_text(json.dumps(b))
        r = run(repo, "comment_budget.py", "--check")
        assert r.returncode == 1 and why in r.stderr, r.stderr
    assert run(repo, "comment_budget.py", "--allow", "src/a.py", "--reason", "second quirk").returncode == 0
    assert run(repo, "comment_budget.py", "--check").returncode == 0


def test_growth_accepts_exact_recount_of_unchanged_file_only(repo):
    import json
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    budget = repo / "scripts" / "comment-budget.json"
    true = json.loads(budget.read_text())
    low = json.loads(json.dumps(true))
    low["files"]["src/a.py"] -= 2
    budget.write_text(json.dumps(low))
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "b")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    budget.write_text(json.dumps(true))
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 0 and "recount src/a.py" in r.stdout, r.stdout + r.stderr
    over = json.loads(json.dumps(true))
    over["files"]["src/a.py"] += 1
    budget.write_text(json.dumps(over))
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "current count" in r.stderr, r.stderr
    write(repo, "a.py", PY + "# new\n")
    changed = json.loads(json.dumps(true))
    changed["files"]["src/a.py"] += 1
    budget.write_text(json.dumps(changed))
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "src/a.py" in r.stderr and "without a new --allow reason" in r.stderr, r.stderr
    write(repo, "a.py", PY)
    write(repo, "n.py", "# new\nx = 1\n")
    fresh = json.loads(json.dumps(true))
    fresh["files"]["src/n.py"] = 1
    budget.write_text(json.dumps(fresh))
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "src/n.py" in r.stderr and "without a new --allow reason" in r.stderr, r.stderr


def test_check_uses_merge_base_and_rejects_growth(repo, monkeypatch):
    import json
    write(repo, "a.py", PY + "# allowance slack\n")
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    commit(repo, {"a.py": PY})
    git(repo, "switch", "-qc", "comparison")
    commit(repo, {"a.py": PY + "# comparison tip\n"})
    git(repo, "switch", "-q", "-")
    commit(repo, {"a.py": PY + "# extra\n"})
    monkeypatch.setenv("COMMENT_BASE", "comparison")
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "grew from 6 to 7" in r.stderr, r.stderr

    budget = repo / "scripts" / "comment-budget.json"
    manifest = json.loads(budget.read_text())
    manifest["files"]["src/a.py"] += 1
    budget.write_text(json.dumps(manifest))
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "without a new --allow reason" in r.stderr, r.stderr

    assert run(repo, "comment_budget.py", "--allow", "src/a.py", "--reason", "OF quirk").returncode == 0
    assert run(repo, "comment_budget.py", "--check").returncode == 0


def test_check_counts_untracked_and_skips_ignored(repo):
    (repo / ".gitignore").write_text("__pycache__/\nignored.py\n")
    write(repo, "ignored.py", "# ignored\n")
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    write(repo, "new.py", "# new\n")
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "src/new.py" in r.stderr and "ignored.py" not in r.stderr, r.stderr


def test_budget_modes_agree_with_untracked_doc_reader(repo):
    import json
    commit(repo, {"other.py": OTHER})
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    commit(repo, {})
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, "other.py", OTHER + "# one\n# two\n")
    write(repo, "reader.py", "from other import g\nhelp(g)\n")
    r = run(repo, "comment_budget.py", "--report", "--json")
    assert json.loads(r.stdout)["src/other.py"] == 2
    budget = repo / "scripts" / "comment-budget.json"
    manifest = json.loads(budget.read_text())
    manifest["files"]["src/other.py"] = 3
    manifest["allow"]["src/other.py"] = "OF quirk"
    budget.write_text(json.dumps(manifest))
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "≠ current count 2; use --allow" in r.stderr, r.stderr
    r = run(repo, "comment_budget.py", "--allow", "src/other.py", "--reason", "OF quirk")
    assert r.returncode == 0 and "budget 2" in r.stdout, r.stderr
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 0, r.stderr


def test_growth_uses_renamed_file_baseline(repo):
    import json
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    assert run(repo, "comment_budget.py", "--allow", "src/a.py", "--reason", "OF quirk").returncode == 0
    commit(repo, {})
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "mv", "src/a.py", "src/renamed.py")
    budget = repo / "scripts" / "comment-budget.json"
    manifest = json.loads(budget.read_text())
    for key in ("files", "allow"):
        manifest[key]["src/renamed.py"] = manifest[key].pop("src/a.py")
    budget.write_text(json.dumps(manifest))
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    write(repo, "renamed.py", PY + "# extra\n")
    assert run(repo, "comment_budget.py", "--allow", "src/renamed.py", "--reason", "OF quirk").returncode == 0
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "without a new --allow reason" in r.stderr, r.stderr


def test_rebaseline_needs_force_to_replace_manifest(repo):
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    write(repo, "a.py", PY + "# extra\n")
    budget = repo / "scripts" / "comment-budget.json"
    before = budget.read_bytes()
    r = run(repo, "comment_budget.py", "--rebaseline")
    assert r.returncode == 1 and "--force" in r.stderr, r.stderr
    assert budget.read_bytes() == before
    assert run(repo, "comment_budget.py", "--rebaseline", "--force").returncode == 0
    assert budget.read_bytes() != before


def _based(repo):
    assert run(repo, "comment_budget.py", "--rebaseline").returncode == 0
    commit(repo, {})
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def _changed(repo):
    return run(repo, "comment_budget.py", "--check", "--changed")


def test_changed_skips_python_when_none_changed(repo):
    import json
    _based(repo)
    r = _changed(repo)
    assert r.returncode == 0 and "0 changed file(s)" in r.stdout, r.stdout + r.stderr

    write(repo, "new.sh", "#!/bin/sh\n# hi\necho 1\n")
    r = _changed(repo)
    assert r.returncode == 1 and "Comment added in src/new.sh" in r.stderr, r.stderr
    (repo / "src" / "new.sh").unlink()

    commit(repo, {"d.mjs": JS + "// extra\n"})
    r = _changed(repo)
    assert r.returncode == 1 and "src/d.mjs" in r.stderr, r.stderr
    commit(repo, {"d.mjs": JS})

    budget = repo / "scripts" / "comment-budget.json"
    b = json.loads(budget.read_text())
    b["files"]["src/c.sh"] -= 1
    budget.write_text(json.dumps(b))
    r = _changed(repo)
    assert r.returncode == 1 and "src/c.sh" in r.stderr, r.stderr
    assert run(repo, "comment_budget.py", "--report", "--changed").returncode == 2


def test_changed_scans_everything_when_python_or_scanner_changed(repo):
    commit(repo, {"other.py": OTHER, "reader.py": "from other import g\nhelp(g)\n"})
    _based(repo)
    (repo / "src" / "reader.py").unlink()
    commit(repo, {})
    full = run(repo, "comment_budget.py", "--check")
    r = _changed(repo)
    assert full.returncode == r.returncode == 1 and "src/other.py" in r.stderr, r.stderr

    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD~1")
    commit(repo, {"reader.py": "from other import g\nhelp(g)\n"})
    tool = repo / "scripts" / "comment_tools.mjs"
    tool.write_text(tool.read_text() + "\n")
    r = _changed(repo)
    assert r.returncode == 0 and "changed file(s)" not in r.stdout, r.stdout + r.stderr


def test_scanner_changed_uses_shared_path_rule(repo):
    base = git(repo, "rev-parse", "HEAD").strip()
    commit(repo, {"ordinary.py": "x = 1\n"})
    r = run(repo, "comment_budget.py", "--scanner-changed", base)
    assert r.returncode == 0 and r.stdout == "0\n"
    (repo / "scripts" / "comment_tools.mjs").write_text("\n")
    r = run(repo, "comment_budget.py", "--scanner-changed", base)
    assert r.returncode == 0 and r.stdout == "1\n"


def test_cache_matches_uncached_and_handles_ctx_and_invalidation(repo, monkeypatch):
    import json
    import sqlite3
    commit(repo, {"other.py": OTHER})
    _based(repo)
    cache_file = repo / ".git" / "comment-budget-cache.sqlite"
    assert cache_file.exists()
    with sqlite3.connect(cache_file) as con:
        rows = con.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    assert rows >= 5

    cached = json.loads(run(repo, "comment_budget.py", "--report", "--json").stdout)
    monkeypatch.setenv("COMMENT_BUDGET_NO_CACHE", "1")
    uncached = json.loads(run(repo, "comment_budget.py", "--report", "--json").stdout)
    monkeypatch.delenv("COMMENT_BUDGET_NO_CACHE")
    assert cached == uncached

    monkeypatch.setenv("COMMENT_TOOLS_TS", "/nonexistent/ts.js")
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "comment_tools.mjs failed" in r.stderr
    monkeypatch.delenv("COMMENT_TOOLS_TS")

    write(repo, "reader.py", "from other import g\nhelp(g)\n")
    after_reader = json.loads(run(repo, "comment_budget.py", "--report", "--json").stdout)
    assert after_reader["src/other.py"] == 0
    (repo / "src" / "reader.py").unlink()
    after_unlink = json.loads(run(repo, "comment_budget.py", "--report", "--json").stdout)
    assert after_unlink["src/other.py"] == cached["src/other.py"]

    tool = repo / "scripts" / "comment_tools.mjs"
    tool.write_text(tool.read_text() + "\n")
    monkeypatch.setenv("COMMENT_TOOLS_TS", "/nonexistent/ts.js")
    r = run(repo, "comment_budget.py", "--check")
    assert r.returncode == 1 and "comment_tools.mjs failed" in r.stderr


def test_cache_no_toctou_poisoning_when_file_edited_after_hash(repo, monkeypatch):
    import importlib
    import sqlite3
    import sys

    _based(repo)
    cache_file = repo / ".git" / "comment-budget-cache.sqlite"
    cache_file.unlink(missing_ok=True)
    scripts_dir = str(repo / "scripts")
    sys.path.insert(0, scripts_dir)
    try:
        for mod in ("comment_cache", "comment_lang"):
            sys.modules.pop(mod, None)
        monkeypatch.setenv("COMMENT_BUDGET_CACHE", str(cache_file))
        cl = importlib.import_module("comment_lang")
        cc = importlib.import_module("comment_cache")
        cl.ROOT = repo
        cc.ROOT = repo

        orig_working_hashes = cc.working_hashes
        old_py = (repo / "src" / "a.py").read_bytes()
        old_py_sha = cc.git_blob_sha1(old_py)
        old_sh = (repo / "src" / "c.sh").read_bytes()
        old_sh_sha = cc.git_blob_sha1(old_sh)
        mutated = False

        def racing_working_hashes(paths):
            nonlocal mutated
            hashes, texts = orig_working_hashes(paths)
            if not mutated:
                assert "src/a.py" in hashes and "src/a.py" not in texts
                assert "src/c.sh" in hashes and "src/c.sh" not in texts
                (repo / "src" / "a.py").write_text("x = 1\n# added1\n# added2\n# added3\n")
                (repo / "src" / "c.sh").write_text("#!/bin/sh\n# s1\n# s2\n# s3\n# s4\necho 1\n")
                mutated = True
            return hashes, texts

        monkeypatch.setattr(cc, "working_hashes", racing_working_hashes)
        counts, _, errs = cc.count_paths_cached(cc.tracked(untracked=True), cc.ScanCache())
        assert not errs
        assert counts["src/a.py"] == 3
        assert counts["src/c.sh"] == 4
        with sqlite3.connect(cache_file) as con:
            old_py_row = con.execute("SELECT val FROM entries WHERE kind = 'py' AND blob = ?", (old_py_sha,)).fetchone()
            old_sh_row = con.execute("SELECT val FROM entries WHERE kind = 'sh' AND blob = ?", (old_sh_sha,)).fetchone()
        assert old_py_row is None, "old py blob hash must not be poisoned with edited content"
        assert old_sh_row is None, "old sh blob hash must not be poisoned with edited content"

        (repo / "src" / "a.py").write_bytes(old_py)
        (repo / "src" / "c.sh").write_bytes(old_sh)
        monkeypatch.setattr(cc, "working_hashes", orig_working_hashes)
        reverted, _, errs2 = cc.count_paths_cached(["src/a.py", "src/c.sh"], cc.ScanCache())
        assert not errs2 and reverted["src/a.py"] != 3 and reverted["src/c.sh"] != 4
    finally:
        sys.path.remove(scripts_dir)
        for mod in ("comment_cache", "comment_lang"):
            sys.modules.pop(mod, None)


def test_cache_keeps_multiple_fps_tracks_shfmt_and_heals_corrupt_db(repo, tmp_path, monkeypatch):
    import os
    import shutil
    import sqlite3

    _based(repo)
    cache_file = repo / ".git" / "comment-budget-cache.sqlite"
    assert cache_file.exists()

    with sqlite3.connect(cache_file) as con:
        fp1 = con.execute("SELECT DISTINCT fp FROM entries").fetchone()[0]

    tool = repo / "scripts" / "comment_tools.mjs"
    tool.write_text(tool.read_text() + "\n")
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    with sqlite3.connect(cache_file) as con:
        fps = {r[0] for r in con.execute("SELECT DISTINCT fp FROM entries").fetchall()}
    assert len(fps) == 2 and fp1 in fps

    real_shfmt = shutil.which("shfmt")
    assert real_shfmt
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    fake_shfmt = fake_bin / "shfmt"
    fake_shfmt.write_text(f"#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then echo v9.9.9-fake; exit 0; fi\nexec \"{real_shfmt}\" \"$@\"\n")
    fake_shfmt.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}:{os.environ['PATH']}")
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    with sqlite3.connect(cache_file) as con:
        fps_after_shfmt = {r[0] for r in con.execute("SELECT DISTINCT fp FROM entries").fetchall()}
    assert len(fps_after_shfmt) == 3

    cache_file.write_bytes(b"corrupt garbage bytes not sqlite")
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    with sqlite3.connect(cache_file) as con:
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] >= 5


def test_cache_ts_version_only_locked_db_preserved_and_warm_lru_refresh(repo, tmp_path, monkeypatch):
    import sqlite3

    _based(repo)
    cache_file = repo / ".git" / "comment-budget-cache.sqlite"
    with sqlite3.connect(cache_file) as con:
        fp_main = con.execute("SELECT DISTINCT fp FROM entries").fetchone()[0]

    wt = tmp_path / "wt-own-ts"
    git(repo, "worktree", "add", "-q", "-b", "wt-own-ts", str(wt))
    own_ts = wt / "app" / "node_modules" / "typescript"
    if (wt / "app" / "node_modules").is_symlink():
        (wt / "app" / "node_modules").unlink()
    own_ts.mkdir(parents=True)
    main_ts_pkg = repo / "app" / "node_modules" / "typescript" / "package.json"
    (own_ts / "package.json").write_bytes(main_ts_pkg.read_bytes())
    assert run(wt, "comment_budget.py", "--check").returncode == 0
    with sqlite3.connect(cache_file) as con:
        fps_after_wt = {r[0] for r in con.execute("SELECT DISTINCT fp FROM entries").fetchall()}
    assert fps_after_wt == {fp_main}

    ino_before = cache_file.stat().st_ino
    with sqlite3.connect(cache_file) as con:
        rows_before = con.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
    locker = sqlite3.connect(cache_file, isolation_level=None)
    monkeypatch.setenv("COMMENT_BUDGET_LOCK_TIMEOUT", "0.05")
    try:
        locker.execute("BEGIN EXCLUSIVE")
        assert run(repo, "comment_budget.py", "--check").returncode == 0
    finally:
        locker.execute("ROLLBACK")
        locker.close()
    monkeypatch.delenv("COMMENT_BUDGET_LOCK_TIMEOUT")
    assert cache_file.exists() and cache_file.stat().st_ino == ino_before
    with sqlite3.connect(cache_file) as con:
        assert con.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == rows_before

    monkeypatch.setenv("COMMENT_BUDGET_MAX_FPS", "2")
    tool = repo / "scripts" / "comment_tools.mjs"
    orig_tool = tool.read_text()
    tool.write_text(orig_tool + "\n")
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    with sqlite3.connect(cache_file) as con:
        fps_2 = {r[0] for r in con.execute("SELECT DISTINCT fp FROM entries").fetchall()}
    fp_two = next(f for f in fps_2 if f != fp_main)

    tool.write_text(orig_tool)
    assert run(repo, "comment_budget.py", "--check").returncode == 0

    tool.write_text(orig_tool + "\n\n")
    assert run(repo, "comment_budget.py", "--check").returncode == 0
    with sqlite3.connect(cache_file) as con:
        fps_final = {r[0] for r in con.execute("SELECT DISTINCT fp FROM entries").fetchall()}
    assert fp_main in fps_final and fp_two not in fps_final and len(fps_final) == 2


def test_comment_tools_falls_back_to_main_checkout_typescript(repo, tmp_path, monkeypatch):
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "wt-ts-fallback", str(wt))
    nm = wt / "app" / "node_modules"
    if nm.is_symlink() or nm.exists():
        nm.unlink()
    assert not nm.exists()
    monkeypatch.setenv("COMMENT_BUDGET_NO_CACHE", "1")
    r = run(wt, "comment_budget.py", "--rebaseline")
    assert r.returncode == 0, r.stdout + r.stderr
    r = run(wt, "comment_budget.py", "--check")
    assert r.returncode == 0, r.stdout + r.stderr


PARITY = {
    "tool.py": '#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n"""Mod."""\nimport x  # type: ignore\n# plain\n\n\n'
               '@agent.tool\ndef t():\n    """Tool doc."""\n\n\n@tool\ndef u():\n    """Bare tool doc."""\n\n\n'
               'def v():\n    """Plain doc."""\n',
    "routes.py": 'def handler():\n    """Endpoint doc."""\n\n\nclass View:\n    """Endpoint class doc."""\n\n\n'
                 'def other():\n    """Other doc."""\n\n\napp.add_api_route("/h", handler)\nRoute("/v", View)\n',
    "other.py": OTHER + '\n\nclass Named:\n    """Named doc."""\n\n\ndef h():\n    """H doc."""\n',
    "reader.py": 'from other import g, Named\nhelp(g)\nhelp(Named)\nhelp("pkg.docmod")\n',
    "pkg/docmod.py": '"""Doc module."""\n\n\ndef k():\n    """K doc."""\n',
    "clicky.py": 'import click\n\n\ndef c():\n    """Click doc."""\n',
    "named_mod.py": '"""Self doc."""\n\n\ndef n():\n    """N doc."""\n',
    "mod_reader.py": 'import named_mod\nhelp(named_mod)\n',
    "dc.py": 'from dataclasses import dataclass\n\n\n@dataclass\nclass D:\n    """Dataclass doc."""\n    a: int\n',
}

PARITY_SCRIPT = '''
import json, sys
from dataclasses import replace
sys.path.insert(0, "scripts")
import comment_cache as C
import comment_lang as L
paths = [p for p in L.tracked(untracked=True) if p.startswith("src/") and p.endswith(".py")]
ctx = replace(L.py_context_at(None, untracked=True), all_docs=False)
ref = {p: L.py_scan(p, L.read_text(p), ctx).lines for p in paths}
out = []
for _ in range(2):
    _, lines, errs = C.count_paths_cached(paths, C.ScanCache())
    out.append({p: lines.get(p) for p in paths})
print(json.dumps({"ref": ref, "cached": out}))
'''


def test_cached_python_counts_match_comment_lang_scan(repo):
    import json
    (repo / "src" / "pkg").mkdir()
    commit(repo, PARITY)
    r = subprocess.run([sys.executable, "-c", PARITY_SCRIPT], cwd=repo, capture_output=True, text=True,
                       env={**os.environ, "COMMENT_BUDGET_CACHE": str(repo / ".git" / "parity.sqlite")})
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got["cached"][0] == got["ref"]
    assert got["cached"][1] == got["ref"]
    ref = got["ref"]
    assert ref["src/tool.py"] == [3, 5, 19]
    assert ref["src/routes.py"] == [10]
    assert ref["src/other.py"] == [11]
    assert ref["src/pkg/docmod.py"] == ref["src/clicky.py"] == ref["src/named_mod.py"] == ref["src/dc.py"] == []


def test_fast_ast_and_ts_comment_scanner_avoid_redundant_walks_with_full_parity(repo, monkeypatch):
    import ast
    import importlib
    import json

    scripts_dir = str(repo / "scripts")
    sys.path.insert(0, scripts_dir)
    try:
        sys.modules.pop("comment_lang", None)
        cl = importlib.import_module("comment_lang")
        src = (
            "from pathlib import Path\n"
            "ROOT = Path(__file__).resolve().parent\n"
            "class Box:\n"
            "    def run(self, x):\n"
            "        if x:\n"
            "            def inner():\n"
            "                return x + 1\n"
            "            return inner()\n"
            "        return 0\n"
        )
        tree = ast.parse(src)
        walk_calls = 0
        orig_walk = ast.walk

        def counting_walk(node):
            nonlocal walk_calls
            walk_calls += 1
            return orig_walk(node)

        monkeypatch.setattr(ast, "walk", counting_walk)
        tf = cl.tree_facts(tree)
        assert not tf.self_read and not tf.reads_docs and not tf.unresolved
        assert walk_calls == 0, f"tree_facts walked AST redundantly ({walk_calls} ast.walk calls)"
        owner_keys = [k for k, _ in cl.owners(tree)]
        assert owner_keys == ["<module>", "Box", "Box.run", "Box.run.inner"]
    finally:
        sys.path.remove(scripts_dir)
        sys.modules.pop("comment_lang", None)

    edge_tsx = (
        'export const s = "https://a.test // not /* a */ comment";\n'
        'export const re = /a\\/\\*b\\/\\/c/;\n'
        'export const tpl = `head // not ${/* inner */ 1} tail /* not */`;\n'
        'export const View = () => (\n'
        '  <div>\n'
        '    <p>// jsx text /* not comment */</p>\n'
        '    {/* real jsx comment */}\n'
        '  </div>\n'
        '); // trailing\n'
    )
    commit(repo, {"edge.tsx": edge_tsx})
    r = run(repo, "comment_budget.py", "--report", "--json")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["src/edge.tsx"] == 3
    r = run(repo, "comment_strip.py", "--no-pr-skip", "src/edge.tsx")
    assert r.returncode == 0, r.stderr
    r = run(repo, "comment_equality.py", "HEAD")
    assert r.returncode == 0, r.stderr

