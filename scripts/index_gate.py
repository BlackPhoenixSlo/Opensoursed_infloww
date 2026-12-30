#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

from comment_lang import ROOT, git

BASELINE = ROOT / "scripts" / "index_gate_baseline.json"
BASELINE_REL = "scripts/index_gate_baseline.json"
RAW = re.compile(
    r'CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?([\w.]+)["`\]]?\s+ON\s+["`\[]?([\w.]+)["`\]]?',
    re.I,
)
TEACHER = ("{key}: new index {name} on big table {table}. SQLite builds it under the write lock "
           "(live writers wait busy_timeout 30 s; prebuild caps 15 s/index). Make it partial/small or "
           "measure it with prebuild on an AE copy, then "
           "`scripts/index_gate.py --allow {key} --reason \"partial/small\" | \"prebuild-measured N s on AE copy\"`.")


def _str_val(node: ast.AST | None, env: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return env.get(node.id)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr == "f" and node.args):
        return _str_val(node.args[0], env)
    return None


def _seq_val(node: ast.AST | None, env: dict[str, object]) -> list | None:
    if isinstance(node, (ast.Tuple, ast.List)):
        out = []
        for el in node.elts:
            if (sv := _str_val(el, env)) is not None:
                out.append(sv)
            elif (lv := _seq_val(el, env)) is not None:
                out.append(tuple(lv))
            else:
                out.append(None)
        return out
    if isinstance(node, ast.Name) and isinstance(env.get(node.id), list):
        return env[node.id]
    return None


def _collect_assigns(stmts: list[ast.stmt], env: dict[str, object]) -> dict[str, object]:
    out = dict(env)
    for st in stmts:
        if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name):
            if (v := _str_val(st.value, out)) is not None:
                out[st.targets[0].id] = v
            elif (lv := _seq_val(st.value, out)) is not None:
                out[st.targets[0].id] = lv
        elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name) and st.value is not None:
            if (v := _str_val(st.value, out)) is not None:
                out[st.target.id] = v
            elif (lv := _seq_val(st.value, out)) is not None:
                out[st.target.id] = lv
    return out


def _bind_target(target: ast.AST, val: object, env: dict[str, object]) -> dict[str, object]:
    out = dict(env)
    if isinstance(target, ast.Name) and isinstance(val, str):
        out[target.id] = val
    elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(val, tuple) and len(target.elts) == len(val):
        for t_el, v_el in zip(target.elts, val):
            if isinstance(t_el, ast.Name) and isinstance(v_el, str):
                out[t_el.id] = v_el
    return out


def _ast_indexes(text: str) -> set[tuple[str, str]]:
    if "create_index" not in text and (text.isascii() or "create_index" not in unicodedata.normalize("NFKC", text)):
        return set()
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return set()
    found: set[tuple[str, str]] = set()
    mod_env = _collect_assigns(tree.body, {})

    def walk(stmts: list[ast.stmt], env: dict[str, object], batches: dict[str, str]) -> None:
        cur = _collect_assigns(stmts, env)
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if st.name != "downgrade":
                    walk(st.body, cur, batches)
                continue
            if isinstance(st, ast.For):
                seq = _seq_val(st.iter, cur)
                if seq is not None:
                    for item in seq:
                        walk(st.body, _bind_target(st.target, item, cur), batches)
                else:
                    walk(st.body, cur, batches)
                if st.orelse:
                    walk(st.orelse, cur, batches)
                continue
            if isinstance(st, (ast.With, ast.AsyncWith)):
                nb = dict(batches)
                for item in st.items:
                    call = item.context_expr
                    if (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "batch_alter_table"
                            and isinstance(item.optional_vars, ast.Name)):
                        tbl_node = call.args[0] if call.args else next(
                            (kw.value for kw in call.keywords if kw.arg == "table_name"), None)
                        if (tbl := _str_val(tbl_node, cur)) is not None:
                            nb[item.optional_vars.id] = tbl
                walk(st.body, cur, nb)
                continue
            for node in ast.walk(st):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "create_index" and isinstance(node.func.value, ast.Name)):
                    recv = node.func.value.id
                    kw = {k.arg: k.value for k in node.keywords}
                    name_node = node.args[0] if node.args else kw.get("index_name")
                    name = _str_val(name_node, cur)
                    if recv in batches:
                        table = batches[recv]
                    elif recv == "op":
                        tbl_node = node.args[1] if len(node.args) > 1 else kw.get("table_name")
                        table = _str_val(tbl_node, cur)
                    else:
                        continue
                    if table and name:
                        found.add((table.split(".")[-1], name.split(".")[-1]))
            for child in (getattr(st, "body", None), getattr(st, "orelse", None), getattr(st, "finalbody", None)):
                if isinstance(child, list):
                    walk(child, cur, batches)
            for handler in getattr(st, "handlers", ()):
                walk(handler.body, cur, batches)

    walk(tree.body, mod_env, {})
    return found


def raw_indexes(text: str) -> set[tuple[str, str]]:
    raw = {(t.split(".")[-1], n.split(".")[-1]) for n, t in RAW.findall(text)} if "index" in text.lower() else set()
    return raw | _ast_indexes(text)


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
