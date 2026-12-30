from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import tokenize
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from comment_lang import (
    EXTS,
    JS_EXTS,
    REGULAR_MODES,
    ROOT,
    PyContext,
    _analyze_tree,
    _build_py_context,
    _facts,
    _first_line,
    _keeps_doc,
    _maybe_py,
    _split_bom,
    _workers,
    all_docs_protected,
    blobs,
    decode,
    docstring_node,
    git,
    is_candidate,
    js_run,
    js_scan_entry,
    lang_of,
    name_keeps_doc,
    owners,
    pmap,
    py_comment_allowed,
    read_text,
    sh_scan,
    tracked,
)

_CACHE_VER = "v2"
_DEFAULT_MAX_FPS = 8
_D_TS_RE = re.compile(r"\.d\.[mc]?ts$")
_SHFMT_CACHE: dict[str, str] = {}


def js_flavor(path: str) -> str:
    m = _D_TS_RE.search(path)
    return m.group(0) if m else Path(path).suffix


def git_blob_sha1(raw: bytes) -> str:
    return hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest()


def _read_hashed(path: str) -> tuple[str, str]:
    raw = (ROOT / path).read_bytes()
    return git_blob_sha1(raw), decode(raw)


def _main_checkout_root() -> Path | None:
    try:
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    except subprocess.CalledProcessError:
        return None
    return Path(common).parent if common else None


def _ts_fingerprint() -> bytes:
    env_ts = os.environ.get("COMMENT_TOOLS_TS")
    if env_ts:
        p = Path(env_ts)
        if not p.is_absolute():
            p = ROOT / p
        parts = [f"env:{env_ts}".encode()]
        if p.is_file():
            parts.append(p.read_bytes())
        elif (p / "package.json").is_file():
            parts.append((p / "package.json").read_bytes())
        else:
            parts.append(b"missing")
        return b"\0".join(parts)
    candidates = [ROOT / "app" / "node_modules" / "typescript" / "package.json"]
    main_root = _main_checkout_root()
    if main_root and main_root != ROOT:
        candidates.append(main_root / "app" / "node_modules" / "typescript" / "package.json")
    for pkg in candidates:
        if pkg.is_file():
            try:
                ver = json.loads(pkg.read_text()).get("version", "")
                return f"pkg:{ver}".encode()
            except (OSError, ValueError):
                return b"pkg-raw\0" + pkg.read_bytes()
    return b"ts:ambient"


def _shfmt_fingerprint() -> bytes:
    exe = shutil.which("shfmt")
    if not exe:
        return b"shfmt:missing"
    resolved = str(Path(exe).resolve())
    ver = _SHFMT_CACHE.get(resolved)
    if ver is None:
        try:
            r = subprocess.run([resolved, "--version"], capture_output=True, text=True, timeout=5)
            ver = (r.stdout or r.stderr).strip()
        except Exception:
            ver = "err"
        _SHFMT_CACHE[resolved] = ver
    return f"shfmt:{ver}".encode()


def scanner_fingerprint() -> str:
    h = hashlib.sha256()
    h.update(f"{_CACHE_VER}:{sys.version_info[0]}.{sys.version_info[1]}".encode())
    for rel in (
        "scripts/comment_budget.py",
        "scripts/comment_cache.py",
        "scripts/comment_lang.py",
        "scripts/comment_tools.mjs",
    ):
        p = ROOT / rel
        if p.is_file():
            h.update(b"\0" + rel.encode() + b"\0" + p.read_bytes())
    h.update(b"\0" + _ts_fingerprint())
    h.update(b"\0" + _shfmt_fingerprint())
    return h.hexdigest()[:24]


def _cache_path() -> Path | None:
    if os.environ.get("COMMENT_BUDGET_NO_CACHE") == "1":
        return None
    override = os.environ.get("COMMENT_BUDGET_CACHE")
    if override:
        return Path(override)
    try:
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    except subprocess.CalledProcessError:
        return None
    return Path(common) / "comment-budget-cache.sqlite" if common else None


def _unlink_cache(db_path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        try:
            Path(f"{db_path}{suffix}").unlink(missing_ok=True)
        except OSError:
            pass


def _is_corrupt_sqlite_error(exc: BaseException) -> bool:
    if not isinstance(exc, sqlite3.DatabaseError):
        return False
    msg = str(exc).lower()
    if "locked" in msg or "busy" in msg:
        return False
    return any(k in msg for k in ("not a database", "malformed", "corrupt", "encrypted", "unsupported file format"))


class ScanCache:
    def __init__(self) -> None:
        self.path = _cache_path()
        self.fp = scanner_fingerprint() if self.path else ""
        self._data: dict[tuple[str, str], dict | list] = {}
        if self.path:
            self._load()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        timeout = float(os.environ.get("COMMENT_BUDGET_LOCK_TIMEOUT", "5.0"))
        con = sqlite3.connect(str(self.path), timeout=timeout)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute(
            "CREATE TABLE IF NOT EXISTS entries ("
            "fp TEXT NOT NULL, kind TEXT NOT NULL, blob TEXT NOT NULL, val TEXT NOT NULL, "
            "PRIMARY KEY (fp, kind, blob))"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS fp_meta ("
            "fp TEXT PRIMARY KEY, used_at INTEGER NOT NULL)"
        )
        return con

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            with self._connect() as con:
                rows = con.execute("SELECT kind, blob, val FROM entries WHERE fp = ?", (self.fp,)).fetchall()
                if rows:
                    try:
                        con.execute("INSERT OR REPLACE INTO fp_meta (fp, used_at) VALUES (?, ?)", (self.fp, time.time_ns()))
                    except sqlite3.Error:
                        pass
            self._data = {(k, b): json.loads(v) for k, b, v in rows}
        except sqlite3.DatabaseError as exc:
            if _is_corrupt_sqlite_error(exc):
                _unlink_cache(self.path)
            self._data = {}
        except (sqlite3.Error, ValueError, OSError):
            self._data = {}

    def get(self, kind: str, blob: str):
        return self._data.get((kind, blob))

    def put_many(self, items: list[tuple[str, str, dict | list]]) -> None:
        if not items:
            return
        for k, b, v in items:
            self._data[(k, b)] = v
        if not self.path:
            return
        max_fps = max(1, int(os.environ.get("COMMENT_BUDGET_MAX_FPS", _DEFAULT_MAX_FPS)))
        now = time.time_ns()
        rows = [(self.fp, k, b, json.dumps(v, separators=(",", ":"))) for k, b, v in items]
        for attempt in range(2):
            try:
                with self._connect() as con:
                    con.executemany(
                        "INSERT OR REPLACE INTO entries (fp, kind, blob, val) VALUES (?, ?, ?, ?)",
                        rows,
                    )
                    con.execute("INSERT OR REPLACE INTO fp_meta (fp, used_at) VALUES (?, ?)", (self.fp, now))
                    stale = [
                        r[0]
                        for r in con.execute(
                            "SELECT fp FROM fp_meta ORDER BY used_at DESC LIMIT -1 OFFSET ?",
                            (max_fps,),
                        ).fetchall()
                    ]
                    if stale:
                        marks = ",".join("?" * len(stale))
                        con.execute(f"DELETE FROM entries WHERE fp IN ({marks})", stale)
                        con.execute(f"DELETE FROM fp_meta WHERE fp IN ({marks})", stale)
                    con.execute("DELETE FROM entries WHERE fp NOT IN (SELECT fp FROM fp_meta)")
                return
            except sqlite3.DatabaseError as exc:
                if _is_corrupt_sqlite_error(exc):
                    _unlink_cache(self.path)
                    if attempt == 0:
                        continue
                return
            except (sqlite3.Error, OSError):
                return


def _facts_to_json(f: dict) -> dict:
    return {
        "doc": sorted(f["doc"]),
        "self_doc": f["self_doc"],
        "unresolved": f["unresolved"],
        "classes": [[c, bs] for c, bs in f["classes"]],
        "aliases": [[s, d] for s, d in f["aliases"]],
        "endpoints": sorted(f["endpoints"]),
        "src": sorted(f["src"]),
        "src_unresolved": f["src_unresolved"],
        "doc_modules": sorted(f["doc_modules"]),
    }


def _facts_from_json(j: dict) -> dict:
    return {
        "doc": set(j["doc"]),
        "self_doc": j["self_doc"],
        "unresolved": j["unresolved"],
        "classes": [(c, bs) for c, bs in j["classes"]],
        "aliases": [(s, d) for s, d in j["aliases"]],
        "endpoints": set(j["endpoints"]),
        "src": set(j["src"]),
        "src_unresolved": j["src_unresolved"],
        "doc_modules": set(j["doc_modules"]),
    }


def _py_blob_worker(item: tuple[str, str]):
    blob, text = item
    try:
        _, body = _split_bom(text)
        if "\r" in body.replace("\r\n", ""):
            raise ValueError("bare CR line endings")
        tree = ast.parse(body)
        tf, facts = _analyze_tree(tree, need_facts=True)
        docs = []
        doc_keys: set[str] = set()
        owner_list = list(owners(tree))
        for key, owner in owner_list:
            doc = docstring_node(owner.body)
            if doc is not None:
                docs.append([key, doc.lineno, doc.end_lineno])
                doc_keys.add(key)
        keep_static: set[str] = set()
        checks: list[list[str]] = []
        if doc_keys:
            for key, n in owner_list:
                if key not in doc_keys:
                    continue
                if isinstance(n, ast.ClassDef):
                    checks.append([key, "c", n.name])
                elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if any(_keeps_doc(d) for d in n.decorator_list):
                        keep_static.add(key)
                    else:
                        checks.append([key, "f", n.name])
        comment_lines: set[int] = set()
        if "#" in body:
            for tok in tokenize.generate_tokens(io.StringIO(body).readline):
                if tok.type != tokenize.COMMENT:
                    continue
                (l, _), (el, _) = tok.start, tok.end
                if not py_comment_allowed(l, tok.string):
                    comment_lines.update(range(l, el + 1))
        entry = {
            "f": _facts_to_json(facts),
            "c": sorted(comment_lines),
            "rd": tf.reads_docs,
            "d": docs,
            "k": sorted(keep_static),
            "x": checks,
        }
        return blob, entry, None
    except Exception as e:
        return blob, None, f"{type(e).__name__}: {e}"


def _sh_blob_worker(item: tuple[str, str, str]):
    p, blob, text = item
    try:
        return p, blob, sh_scan(p, text).lines, None
    except Exception as e:
        return p, blob, None, f"{type(e).__name__}: {e}"


def py_lines_from_entry(path: str, entry: dict, ctx: PyContext) -> list[int]:
    out: set[int] = set(entry["c"])
    docs = entry["d"]
    if not docs:
        return sorted(out)
    if all_docs_protected(path, ctx, entry["rd"]):
        return sorted(out)
    keep: set[str] = set(entry["k"])
    for key, kind, name in entry["x"]:
        if name_keeps_doc(kind == "c", name, ctx):
            keep.add(key)
    for key, lineno, end_lineno in docs:
        if key not in keep:
            out.update(range(lineno, end_lineno + 1))
    return sorted(out)


def working_hashes(paths: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    index_sha: dict[str, str] = {}
    for row in git("ls-files", "-s", "-z").split("\0"):
        if not row:
            continue
        meta, _, p = row.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and parts[2] == "0" and parts[0] in REGULAR_MODES:
            index_sha[p] = parts[1]
    dirty = {p for p in git("diff-files", "--name-only", "-z").split("\0") if p}
    hashes: dict[str, str] = {}
    texts: dict[str, str] = {}
    for p in paths:
        if "\n" in p:
            continue
        full = ROOT / p
        if p in index_sha and p not in dirty and not full.is_symlink():
            hashes[p] = index_sha[p]
        else:
            h, t = _read_hashed(p)
            hashes[p] = h
            texts[p] = t
    return hashes, texts


def _tree_py_hashes(rev: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for row in git("ls-tree", "-r", "-z", rev).split("\0"):
        meta, _, p = row.partition("\t")
        parts = meta.split()
        if p and "\n" not in p and len(parts) >= 3 and parts[0] in REGULAR_MODES and is_candidate(p) and _maybe_py(p):
            out[p] = parts[2]
    return out


def _resolve_py_entries_rev(blob_to_text, hashes: dict[str, str], cache: ScanCache,
                            pending: list[tuple[str, str, dict | list]] | None = None
                            ) -> tuple[dict[str, dict], dict[str, str]]:
    entries: dict[str, dict] = {}
    errors: dict[str, str] = {}
    missing_blobs: dict[str, str] = {}
    for p, h in hashes.items():
        hit = cache.get("py", h)
        if hit is not None:
            entries[h] = hit
        elif h not in missing_blobs:
            missing_blobs[h] = p
    if missing_blobs:
        fetched = blob_to_text(missing_blobs)
        work = [(h, fetched[h]) for h in missing_blobs if h in fetched]
        new_rows: list[tuple[str, str, dict | list]] = []
        for h, entry, err in pmap(_py_blob_worker, work):
            if err:
                errors[h] = err
            else:
                entries[h] = entry
                new_rows.append(("py", h, entry))
        if pending is not None:
            pending.extend(new_rows)
        else:
            cache.put_many(new_rows)
    return entries, errors


def _resolve_py_entries_work(py_paths: list[str], hashes: dict[str, str], texts: dict[str, str],
                             cache: ScanCache,
                             pending: list[tuple[str, str, dict | list]] | None = None
                             ) -> tuple[dict[str, dict], dict[str, str]]:
    entries: dict[str, dict] = {}
    errors: dict[str, str] = {}
    missing_work: dict[str, str] = {}
    for p in py_paths:
        h = hashes[p]
        hit = cache.get("py", h)
        if hit is not None:
            entries[h] = hit
            continue
        if p not in texts:
            actual_h, text = _read_hashed(p)
            hashes[p] = actual_h
            texts[p] = text
            h = actual_h
            hit = cache.get("py", h)
            if hit is not None:
                entries[h] = hit
                continue
        missing_work.setdefault(h, texts[p])
    if missing_work:
        new_rows: list[tuple[str, str, dict | list]] = []
        for h, entry, err in pmap(_py_blob_worker, list(missing_work.items())):
            if err:
                errors[h] = err
            else:
                entries[h] = entry
                new_rows.append(("py", h, entry))
        if pending is not None:
            pending.extend(new_rows)
        else:
            cache.put_many(new_rows)
    return entries, errors


def py_context_cached(rev: str | None, cache: ScanCache, *, untracked: bool = False,
                      pre_hashes: dict[str, str] | None = None,
                      pre_texts: dict[str, str] | None = None,
                      pending: list[tuple[str, str, dict | list]] | None = None
                      ) -> tuple[PyContext, dict[str, dict], dict[str, str]]:
    if rev is None:
        py_paths = [p for p in tracked(untracked=untracked) if _maybe_py(p) and "\n" not in p]
        if pre_hashes is not None and pre_texts is not None and all(p in pre_hashes for p in py_paths):
            hashes = pre_hashes
            texts = pre_texts
        else:
            hashes, texts = working_hashes(py_paths)
        py_only_paths = [p for p in py_paths
                         if p.endswith(".py") or lang_of(p, texts[p] if p in texts else _first_line(p)) == "py"]
        entries, blob_errs = _resolve_py_entries_work(py_only_paths, hashes, texts, cache, pending=pending)
        facts = [_facts_from_json(entries[hashes[p]]["f"]) if hashes[p] in entries
                 else _facts(texts[p] if p in texts else read_text(p))
                 for p in py_only_paths]
        return _build_py_context(facts), entries, blob_errs

    cand = _tree_py_hashes(rev)
    py_only: dict[str, str] = {}
    extless: list[str] = []
    for p, h in cand.items():
        if p.endswith(".py"):
            py_only[p] = h
        else:
            extless.append(p)
    ext_texts = blobs(rev, extless) if extless else {}
    for p, t in ext_texts.items():
        if lang_of(p, t) == "py":
            py_only[p] = cand[p]

    fetched_rev: dict[str, str] = {}

    def load_rev(missing: dict[str, str]) -> dict[str, str]:
        need_paths = [p for p in missing.values() if p not in ext_texts]
        by_path = blobs(rev, need_paths) if need_paths else {}
        out: dict[str, str] = {}
        for h, p in missing.items():
            t = ext_texts[p] if p in ext_texts else by_path[p]
            fetched_rev[h] = t
            out[h] = t
        return out

    entries, blob_errs = _resolve_py_entries_rev(load_rev, py_only, cache, pending=pending)
    facts = [_facts_from_json(entries[h]["f"]) if h in entries
             else _facts(fetched_rev[h])
             for p, h in py_only.items()]
    return _build_py_context(facts), entries, blob_errs


def count_paths_cached(paths: list[str], cache: ScanCache, *, rev: str | None = None
                       ) -> tuple[dict[str, int], dict[str, list[int]], dict[str, str]]:
    if rev is None:
        hashes, texts = working_hashes(paths)
    else:
        raw_tree = {}
        for row in git("ls-tree", "-r", "-z", rev).split("\0"):
            meta, _, p = row.partition("\t")
            parts = meta.split()
            if p and len(parts) >= 3 and parts[1] == "blob":
                raw_tree[p] = parts[2]
        hashes = {p: raw_tree[p] for p in paths if "\n" not in p and p in raw_tree}
        texts = {}

    langs: dict[str, str] = {}
    errors: dict[str, str] = {}
    extless_rev = [p for p in paths if "\n" not in p and p in hashes and not p.endswith(EXTS) and rev is not None]
    if extless_rev:
        texts.update(blobs(rev, extless_rev))
    for p in paths:
        if "\n" in p:
            errors[p] = "newline in path"
            continue
        if p not in hashes:
            continue
        if p.endswith(".py"):
            lang = "py"
        elif p.endswith(".sh"):
            lang = "sh"
        elif p.endswith(JS_EXTS):
            lang = "js"
        else:
            t = texts[p] if p in texts else _first_line(p)
            lang = lang_of(p, t)
        if lang:
            langs[p] = lang
        elif rev is None:
            errors[p] = "not a py/sh/js source"

    def _ensure_loaded(ps: list[str]) -> None:
        if rev is not None:
            need = [p for p in ps if p not in texts]
            if need:
                texts.update(blobs(rev, need))
            return
        for p in ps:
            if p not in texts:
                actual_h, text = _read_hashed(p)
                hashes[p] = actual_h
                texts[p] = text

    lines_by_file: dict[str, list[int]] = {}
    py_paths_in_req: list[str] = []
    miss_sh_paths: list[str] = []
    miss_js: dict[str, str] = {}
    for p, lang in langs.items():
        h = hashes[p]
        if lang == "py":
            py_paths_in_req.append(p)
        elif lang == "sh":
            hit = cache.get("sh", h)
            if hit is not None:
                lines_by_file[p] = hit
            else:
                miss_sh_paths.append(p)
        else:
            kind = "js:" + js_flavor(p)
            hit = cache.get(kind, h)
            if hit is not None:
                lines_by_file[p] = hit
            else:
                miss_js[p] = kind

    sh_scan_list: list[tuple[str, str, str]] = []
    js_scan_dict: dict[str, str] = {}
    if miss_sh_paths or miss_js:
        _ensure_loaded(miss_sh_paths + list(miss_js))
        for p in miss_sh_paths:
            h = hashes[p]
            hit = cache.get("sh", h)
            if hit is not None:
                lines_by_file[p] = hit
            else:
                sh_scan_list.append((p, h, texts[p]))
        for p, kind in miss_js.items():
            h = hashes[p]
            hit = cache.get(kind, h)
            if hit is not None:
                lines_by_file[p] = hit
            else:
                js_scan_dict[p] = texts[p]

    new_cache: list[tuple[str, str, dict | list]] = []
    js_items = list(js_scan_dict.items())
    workers = _workers()
    n_js_batches = min(workers, 8, max(1, (len(js_items) + 299) // 300)) if js_items else 0
    batches = [dict(js_items[i::n_js_batches]) for i in range(n_js_batches)] if n_js_batches else []

    py_entries: dict[str, dict] = {}
    py_blob_errs: dict[str, str] = {}
    ctx = PyContext()
    sh_res = []
    with ThreadPoolExecutor(max(1, n_js_batches)) as tp:
        js_futs = [tp.submit(js_run, b, "count") for b in batches]
        if py_paths_in_req:
            ctx, py_entries, py_blob_errs = py_context_cached(
                rev, cache, untracked=True, pre_hashes=hashes if rev is None else None,
                pre_texts=texts if rev is None else None, pending=new_cache)
            ctx = PyContext(ctx.doc_names, ctx.model_names, ctx.endpoint_names, False,
                            ctx.src_names, ctx.all_src, ctx.doc_modules)
            miss_py_paths: list[str] = []
            for p in py_paths_in_req:
                h = hashes[p]
                if h in py_entries:
                    lines_by_file[p] = py_lines_from_entry(p, py_entries[h], ctx)
                elif h in py_blob_errs:
                    errors[p] = py_blob_errs[h]
                else:
                    miss_py_paths.append(p)
            if miss_py_paths:
                _ensure_loaded(miss_py_paths)
                to_scan_py: dict[str, str] = {}
                for p in miss_py_paths:
                    h = hashes[p]
                    if h in py_entries or h in py_blob_errs:
                        continue
                    hit = cache.get("py", h)
                    if hit is not None:
                        py_entries[h] = hit
                    else:
                        to_scan_py.setdefault(h, texts[p])
                if to_scan_py:
                    for h, entry, err in pmap(_py_blob_worker, list(to_scan_py.items())):
                        if err:
                            py_blob_errs[h] = err
                        else:
                            py_entries[h] = entry
                            new_cache.append(("py", h, entry))
                for p in miss_py_paths:
                    h = hashes[p]
                    if h in py_entries:
                        lines_by_file[p] = py_lines_from_entry(p, py_entries[h], ctx)
                    else:
                        errors[p] = py_blob_errs[h]
        if sh_scan_list:
            sh_res = pmap(_sh_blob_worker, sh_scan_list)
        for b, f in zip(batches, js_futs):
            try:
                out = f.result()
            except Exception as ex:
                out = {p: {"error": f"{type(ex).__name__}: {str(ex)[:300]}"} for p in b}
            for p in b:
                out.setdefault(p, {"error": "no result from comment_tools.mjs"})
            for p, e in out.items():
                if e.get("error"):
                    errors[p] = e["error"]
                else:
                    ls = js_scan_entry(e).lines
                    lines_by_file[p] = ls
                    new_cache.append((miss_js[p], hashes[p], ls))
        for p, h, ls, err in sh_res:
            if err:
                errors[p] = err
            else:
                lines_by_file[p] = ls
                new_cache.append(("sh", h, ls))
    cache.put_many(new_cache)

    ordered = {p: lines_by_file[p] for p in sorted(lines_by_file)}
    return {p: len(ls) for p, ls in ordered.items()}, ordered, errors
