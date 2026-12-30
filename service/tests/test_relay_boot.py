#!/usr/bin/env python3
from __future__ import annotations

import _harness

import contextlib  # noqa: E402
import os  # noqa: E402
import sqlite3  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import _relay_boot  # noqa: E402


def case_inherit_env_preserves_ld_preload():
    with patch.dict(os.environ, {"LD_PRELOAD": "libeatmydata.so"}, clear=False):
        got = _relay_boot.inherit_env({"PATH": "/usr/bin:/bin"})
        assert got["LD_PRELOAD"] == "libeatmydata.so", got
        explicit = _relay_boot.inherit_env({"PATH": "/usr/bin:/bin", "LD_PRELOAD": "custom.so"})
        assert explicit["LD_PRELOAD"] == "custom.so", explicit
    with patch.dict(os.environ, {}, clear=True):
        got = _relay_boot.inherit_env({"PATH": "/usr/bin:/bin"})
        assert "LD_PRELOAD" not in got, got


def case_seed_db_copies_template_without_clobbering_existing():
    with tempfile.TemporaryDirectory() as td:
        dst = Path(td) / "s01" / "relay.db"
        assert _relay_boot.seed_db(dst) is True
        assert dst.is_file() and _relay_boot.perf_db_path(dst).is_file()
        with contextlib.closing(sqlite3.connect(dst)) as c:
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"accounts", "users", "agency_notifications"} <= tables, tables
        assert "cell_holds" not in tables and "cell_meta" not in tables
        assert _relay_boot.seed_db(dst) is False

        skipped = Path(td) / "s02" / "relay.db"
        with patch.dict(os.environ, {"CHATTERLY_NO_TEMPLATE_DB": "1"}):
            assert _relay_boot.seed_db(skipped) is False
        assert not skipped.exists()


def case_seed_db_raises_when_the_built_template_is_not_where_it_looks():
    with tempfile.TemporaryDirectory() as td, patch.object(_harness, "_schema_key", lambda: "no_such_schema"):
        try:
            got = _relay_boot.seed_db(Path(td) / "relay.db")
        except RuntimeError as exc:
            assert "chatterly_tpl_no_such_schema.db" in str(exc), exc
        else:
            raise AssertionError(f"seed_db returned {got}")


if __name__ == "__main__":
    _harness.run()
