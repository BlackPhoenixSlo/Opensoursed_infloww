#!/usr/bin/env python3
from __future__ import annotations

import _harness

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from sqlalchemy import Boolean, ForeignKey, Integer, String  # noqa: E402
from sqlalchemy.orm import Mapped, mapped_column  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]


def _fresh_probe(code: str) -> dict:
    env = {**os.environ, "CHATTERLY_TEST_MODE": "1", "PYTHONPATH": str(SERVICE)}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
    assert proc.returncode == 0, f"probe failed ({proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


def case_db_models_import_skips_redundant_annotation_eval():
    probe = """
import collections, json
import sqlalchemy.util.typing as sa_typing
calls = collections.Counter()
orig = sa_typing.de_stringify_annotation
def counted(*a, **kw):
    calls["de_stringify"] += 1
    return orig(*a, **kw)
sa_typing.de_stringify_annotation = counted
import db.models as m
print(json.dumps({"de_stringify": calls["de_stringify"], "tables": len(m.Base.metadata.tables)}))
"""
    res = _fresh_probe(probe)
    assert res["tables"] >= 140, res
    assert res["de_stringify"] < 400, f"expected <400 de_stringify_annotation calls, got {res}"


def case_annotations_and_edge_case_nullability_are_preserved():
    from db.models import Account, Base, EmployeeAccountAccess, Fan, GrokDailyCost

    assert "id" in Account.__annotations__ and Account.__annotations__["id"] == "Mapped[str]"
    assert Fan.__table__.c.is_bot.nullable is False
    assert Fan.__table__.c.is_name_real.nullable is False
    assert Fan.__table__.c.likes_boobs.nullable is False
    assert Fan.__table__.c.likes_ass.nullable is False
    assert EmployeeAccountAccess.__table__.c.account_id.nullable is True
    assert GrokDailyCost.__table__.c.account_id.nullable is True

    class _Ncs3DynamicProbe(Base):
        __tablename__ = "_ncs3_dynamic_probe_tmp"
        id: Mapped[int] = mapped_column(primary_key=True)
        flag: Mapped[bool] = mapped_column(Boolean, default=False)
        opt: Mapped[str | None] = mapped_column(String)
        opt_pk: Mapped[str | None] = mapped_column(String, ForeignKey("accounts.id"), primary_key=True)

    try:
        t = _Ncs3DynamicProbe.__table__
        assert isinstance(t.c.id.type, Integer) and t.c.id.primary_key and not t.c.id.nullable
        assert t.c.flag.nullable is False
        assert t.c.opt.nullable is True
        assert t.c.opt_pk.nullable is True and t.c.opt_pk.primary_key
    finally:
        Base.metadata.remove(_Ncs3DynamicProbe.__table__)


_harness.run()
