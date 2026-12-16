#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from comment_lang import ROOT, git

BASELINE = ROOT / "scripts" / "index_gate_baseline.json"
BASELINE_REL = "scripts/index_gate_baseline.json"
RAW = re.compile(r"CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?([\w.]+)\s+ON\s+([\w.]+)", re.I)
ALEMBIC = re.compile(r"\bop\.create_index\(\s*(?:op\.f\(\s*)?[\"'](\w+)[\"']\s*\)?\s*,\s*[\"'](\w+)[\"']")
TEACHER = ("{key}: new index {name} on big table {table}. SQLite builds it under the write lock "
           "(live writers wait busy_timeout 30 s; prebuild caps 15 s/index). Make it partial/small or "
           "measure it with prebuild on an AE copy, then "
           "`scripts/index_gate.py --allow {key} --reason \"partial/small\" | \"prebuild-measured N s on AE copy\"`.")


def raw_indexes(text: str) -> set[tuple[str, str]]:
    return {(t.split(".")[-1], n.split(".")[-1]) for n, t in RAW.findall(text) + ALEMBIC.findall(text)}


def collect() -> set[tuple[str, str]]:
    sys.path.insert(0, str(ROOT / "service"))
    from db.models import Base
    found = {(t.name, str(ix.name)) for t in Base.metadata.tables.values() for ix in t.indexes}
    files = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", "service").split("\0")
    for p in files:
        if p.endswith(".py") and "/tests/" not in p and not Path(p).name.startswith("test_") and (ROOT / p).is_file():
            found |= raw_indexes((ROOT / p).read_text(errors="replace"))
    return found


def load(text: str | None = None) -> dict:
    b = json.loads(text if text is not None else BASELINE.read_text())
    bad = [k for k, r in b.get("allow", {}).items() if not isinstance(r, str) or not r.strip()]
    if bad:
        raise SystemExit(f"{BASELINE_REL}: allow reasons must be non-blank: {bad}")
    return {"big_tables": b["big_tables"], "indexes": b.get("indexes", []), "allow": b.get("allow", {})}


def save(b: dict) -> None:
    b["indexes"] = sorted(set(b["indexes"]))
    b["allow"] = dict(sorted(b["allow"].items()))
    BASELINE.write_text(json.dumps(b, indent=1) + "\n")


def base_baseline(rev: str) -> dict | None:
    if subprocess.run(["git", "cat-file", "-e", f"{rev}:{BASELINE_REL}"], cwd=ROOT,
                      capture_output=True).returncode != 0:
        return None
    return load(git("show", f"{rev}:{BASELINE_REL}"))


def check(found: set[tuple[str, str]], b: dict, base: dict | None) -> list[str]:
    known = set(b["indexes"]) & set(base["indexes"]) if base else set(b["indexes"])
    big = set(b["big_tables"]) | set(base["big_tables"] if base else ())
    return [TEACHER.format(key=f"{t}.{n}", name=n, table=t) for t, n in sorted(found)
            if t in big and f"{t}.{n}" not in known and f"{t}.{n}" not in b["allow"]]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="New indexes on big tables need an allow line with a reason.")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--allow", metavar="TABLE.INDEX")
    g.add_argument("--rebaseline", action="store_true", help="record today's big-table indexes")
    ap.add_argument("--reason")
    a = ap.parse_args(argv)
    if a.allow and not (a.reason or "").strip():
        ap.error("--allow needs a non-blank --reason")
    b = load()
    if a.allow:
        b["allow"][a.allow] = a.reason.strip()
        save(b)
        print(f"{a.allow}: allowed ({a.reason.strip()})")
        return 0
    found = collect()
    if a.rebaseline:
        b["indexes"] = [f"{t}.{n}" for t, n in found if t in set(b["big_tables"])]
        save(b)
        print(f"{BASELINE_REL}: {len(b['indexes'])} big-table indexes")
        return 0
    ref = os.environ.get("INDEX_GATE_BASE") or "origin/main"
    try:
        rev = git("merge-base", "--", "HEAD", ref).strip()
    except subprocess.CalledProcessError:
        print(f"index gate: cannot resolve merge base of HEAD and {ref!r}", file=sys.stderr)
        return 1
    fails = check(found, b, base_baseline(rev))
    if fails:
        print("\n".join(fails), file=sys.stderr)
        print(f"\nindex gate: {len(fails)} new big-table index(es) without a reason", file=sys.stderr)
        return 1
    print(f"index gate OK: {len(found)} indexes, none new on big tables")
    return 0


if __name__ == "__main__":
    sys.exit(main())
