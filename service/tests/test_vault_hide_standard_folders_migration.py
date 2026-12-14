#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402

MIGRATIONS = Path(__file__).resolve().parents[1] / "db/migrations"
PREV, REV = "0189_throughput_minutes", "0190_vault_hide_standard_folders"
TWIN_REV = "0125_vault_folder_visibility"
TWIN = {
    "twin_0125.py": f'''revision = "{TWIN_REV}"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
''',
    "twin_merge.py": f'''revision = "twin_merge_public"
down_revision = ("{TWIN_REV}", "{REV}")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
''',
}


def _alembic(url: str, extra: Path | None, fn, rev: str) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    if extra is not None:
        cfg.set_main_option("version_locations", f"{MIGRATIONS / 'versions'} {extra}")
    prior = os.environ["CHATTERLY_DB_URL"]
    os.environ["CHATTERLY_DB_URL"] = url
    try:
        fn(cfg, rev)
    finally:
        os.environ["CHATTERLY_DB_URL"] = prior


def _run(tmp: str, *, twin: bool, had_column: bool) -> set[str]:
    db = Path(tmp) / f"{twin}-{had_column}.db"
    extra = None
    if twin:
        extra = Path(tmp) / "twin"
        extra.mkdir(exist_ok=True)
        for name, body in TWIN.items():
            (extra / name).write_text(body)
    url = f"sqlite:///{db}"
    engine = sa.create_engine(url)
    with engine.begin() as con:
        hide = ", hide_standard_folders BOOLEAN NOT NULL DEFAULT 0" if had_column else ""
        con.execute(sa.text(f"CREATE TABLE vault_account_settings (account_id VARCHAR PRIMARY KEY{hide})"))
        con.execute(sa.text("CREATE TABLE alembic_version (version_num VARCHAR NOT NULL)"))
        for rev in (PREV, TWIN_REV) if twin else (PREV,):
            con.execute(sa.text(f"INSERT INTO alembic_version VALUES ('{rev}')"))
    _alembic(url, extra, command.upgrade, "heads" if twin else REV)
    assert "hide_standard_folders" in {c["name"] for c in sa.inspect(engine).get_columns("vault_account_settings")}
    _alembic(url, extra, command.downgrade, PREV)
    with engine.connect() as con:
        versions = {r[0] for r in con.execute(sa.text("SELECT version_num FROM alembic_version"))}
    assert versions == ({PREV, TWIN_REV} if twin else {PREV}), versions
    cols = {c["name"] for c in sa.inspect(engine).get_columns("vault_account_settings")}
    engine.dispose()
    return cols


def case_single_head():
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    script = ScriptDirectory.from_config(cfg)
    heads = script.get_heads()
    assert len(heads) == 1 and REV in {r.revision for r in script.iterate_revisions(heads[0], PREV)}, heads
    assert script.get_revision(REV).down_revision == PREV


def case_private_downgrade_drops_the_column():
    with tempfile.TemporaryDirectory(prefix="vault_hide_migration_") as tmp:
        assert "hide_standard_folders" not in _run(tmp, twin=False, had_column=False)


def case_twin_downgrade_keeps_its_0125_column():
    with tempfile.TemporaryDirectory(prefix="vault_hide_migration_") as tmp:
        assert "hide_standard_folders" in _run(tmp, twin=True, had_column=True)


_harness.run()
