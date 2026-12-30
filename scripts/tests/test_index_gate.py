import importlib
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
index_gate = importlib.import_module("index_gate")


@pytest.fixture(scope="module")
def tree_indexes():
    return index_gate.collect()


@pytest.fixture
def gate(tmp_path, monkeypatch, tree_indexes):
    baseline = tmp_path / "index_gate_baseline.json"
    shutil.copy(index_gate.BASELINE, baseline)
    monkeypatch.setattr(index_gate, "BASELINE", baseline)
    extra: set[tuple[str, str]] = set()
    monkeypatch.setattr(index_gate, "collect", lambda: tree_indexes | extra)
    return extra


def test_index_gate_check_passes_on_tree():
    assert index_gate.main(["--check"]) == 0


def test_index_gate_new_big_index_fails_until_allowed(gate, capsys):
    gate.add(("messages", "ix_messages_new_thing"))
    assert index_gate.main(["--check"]) == 1
    err = capsys.readouterr().err
    assert "messages" in err and "ix_messages_new_thing" in err
    with pytest.raises(SystemExit):
        index_gate.main(["--allow", "messages.ix_messages_new_thing", "--reason", "  "])
    assert index_gate.main(["--allow", "messages.ix_messages_new_thing",
                            "--reason", "prebuild-measured 3 s on AE copy"]) == 0
    assert index_gate.main(["--check"]) == 0
    allow = json.loads(index_gate.BASELINE.read_text())["allow"]
    assert allow["messages.ix_messages_new_thing"] == "prebuild-measured 3 s on AE copy"


def test_index_gate_new_small_table_index_passes(gate):
    gate.add(("shifts", "ix_shifts_new_thing"))
    assert index_gate.main(["--check"]) == 0


def test_index_gate_rebaselined_big_index_still_needs_reason(gate, monkeypatch):
    base = json.loads(index_gate.BASELINE.read_text())
    gate.add(("transactions", "ix_tx_sneaky"))
    head = dict(base, indexes=sorted(base["indexes"] + ["transactions.ix_tx_sneaky"]))
    index_gate.BASELINE.write_text(json.dumps(head))
    monkeypatch.setattr(index_gate, "base_baseline", lambda rev: base)
    assert index_gate.main(["--check"]) == 1


def test_index_gate_dropped_big_table_still_needs_reason(gate, monkeypatch):
    base = json.loads(index_gate.BASELINE.read_text())
    gate.add(("messages", "ix_messages_sneaky"))
    head = dict(base, big_tables=[t for t in base["big_tables"] if t != "messages"])
    index_gate.BASELINE.write_text(json.dumps(head))
    monkeypatch.setattr(index_gate, "base_baseline", lambda rev: base)
    assert index_gate.main(["--check"]) == 1


def test_index_gate_fails_when_base_ref_missing(gate, monkeypatch, capsys):
    monkeypatch.setenv("INDEX_GATE_BASE", "refs/heads/index-gate-no-such-ref")
    assert index_gate.main(["--check"]) == 1
    assert "cannot resolve merge base" in capsys.readouterr().err


def test_index_gate_base_without_baseline_passes(gate, monkeypatch):
    root = index_gate.git("rev-list", "--max-parents=0", "HEAD").split()[0]
    monkeypatch.setenv("INDEX_GATE_BASE", root)
    assert index_gate.base_baseline(root) is None
    assert index_gate.main(["--check"]) == 0


def test_index_gate_reads_raw_sql():
    src = ('X = "CREATE UNIQUE INDEX IF NOT EXISTS perf.ux_p ON perf.perf_events (a)"\n'
           'Y = """\nCREATE INDEX ix_m\n  ON messages(account_id)\n"""\n')
    assert index_gate.raw_indexes(src) == {("perf_events", "ux_p"), ("messages", "ix_m")}


def test_index_gate_reads_alembic_create_index():
    src = (
        '_TABLE = "perf_events"\n'
        '_INDEX = "ix_perf_c"\n'
        '_INDEXES = (("ix_perf_e", ["a"]), ("ix_perf_f", ["b"]))\n'
        'def upgrade():\n'
        '    op.create_index("ix_a", "messages", ["x"])\n'
        "    op.create_index(\n        op.f('ix_b'),\n        'fans',\n        ['y'],\n    )\n"
        '    op.create_index(_INDEX, _TABLE, ["z"])\n'
        '    for name, cols in _INDEXES:\n'
        '        op.create_index(name, _TABLE, cols)\n'
        '    with op.batch_alter_table("chats") as batch_op:\n'
        '        batch_op.create_index("ix_d", ["w"], unique=False)\n'
        'def downgrade():\n'
        '    op.create_index("ix_old_downgrade", "chats", ["w"])\n'
    )
    assert index_gate.raw_indexes(src) == {
        ("messages", "ix_a"),
        ("fans", "ix_b"),
        ("perf_events", "ix_perf_c"),
        ("perf_events", "ix_perf_e"),
        ("perf_events", "ix_perf_f"),
        ("chats", "ix_d"),
    }
