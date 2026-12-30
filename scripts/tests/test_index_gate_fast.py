import ast
import importlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
index_gate = importlib.import_module("index_gate")


def test_index_gate_skips_ast_parse_for_files_without_create_index(monkeypatch):
    orig_parse = ast.parse
    parse_calls = 0

    def counting_parse(*args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(*args, **kwargs)

    monkeypatch.setattr(ast, "parse", counting_parse)
    found = index_gate.collect()
    assert len(found) >= 150
    assert parse_calls < 200, f"expected AST prefilter to parse only create_index files, got {parse_calls}"


def test_index_gate_prefilter_preserves_raw_sql_and_nfkc_identifiers(monkeypatch):
    orig_parse = ast.parse
    parse_calls = 0

    def counting_parse(*args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse(*args, **kwargs)

    monkeypatch.setattr(ast, "parse", counting_parse)
    raw_sql = 'SQL = "CREATE UNIQUE INDEX IF NOT EXISTS ix_raw ON messages (account_id)"\n'
    assert index_gate.raw_indexes(raw_sql) == {("messages", "ix_raw")}
    assert parse_calls == 0

    nfkc_src = 'def upgrade():\n    op.\uff43\uff52\uff45\uff41\uff54\uff45\uff3f\uff49\uff4e\uff44\uff45\uff58("ix_nfkc", "fans", ["id"])\n'
    assert index_gate.raw_indexes(nfkc_src) == {("fans", "ix_nfkc")}
    assert parse_calls == 1
