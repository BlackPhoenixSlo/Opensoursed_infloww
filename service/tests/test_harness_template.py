#!/usr/bin/env python3
from __future__ import annotations

import _harness

import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import textwrap  # noqa: E402
from pathlib import Path  # noqa: E402

_HERE = Path(__file__).resolve().parent


def _child(code: str, **env: str) -> str:
    full_env = {k: v for k, v in os.environ.items()
                if k not in ("DATABASE_URL", "CHATTERLY_DB_URL", "CHATTERLY_NO_TEMPLATE_DB", "CHATTERLY_DB_NO_LOOP_POOL")}
    full_env.update(env)
    p = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=_HERE, env=full_env,
                       capture_output=True, text=True, timeout=120)
    assert p.returncode == 0, p.stderr[-3000:]
    return p.stdout.strip().splitlines()[-1]


_SEQ_FLAG = """
import sys
import _harness
_harness.bootstrap()
print(sys.modules["db.engine"].perf_doc_seq_index)
"""


def case_template_copy_sets_the_same_engine_state_as_a_fresh_build():
    built = _child(_SEQ_FLAG, CHATTERLY_NO_TEMPLATE_DB="1")
    _child(_SEQ_FLAG)
    copied = _child(_SEQ_FLAG)
    assert built == copied == "True", (built, copied)


def case_a_template_pruned_before_copy_is_rebuilt_and_a_used_one_is_touched():
    _child(_SEQ_FLAG)
    out = _child("""
        import os, shutil, tempfile, time
        from pathlib import Path
        import _harness
        tpl = Path(tempfile.gettempdir()) / f"chatterly_tpl_{_harness._schema_key()}.db"
        assert tpl.exists()
        os.utime(tpl, (time.time() - 3600,) * 2)
        real, hit = shutil.copyfile, []
        def copyfile(src, dst, *a, **k):
            if Path(src) == tpl and not hit:
                hit.append(1)
                raise FileNotFoundError(src)
            return real(src, dst, *a, **k)
        shutil.copyfile = copyfile
        _harness.bootstrap()
        print(bool(hit), time.time() - tpl.stat().st_mtime < 600)
    """)
    assert out == "True True", out


def case_every_db_file_swap_drops_pooled_connections_to_the_old_file():
    out = _child("""
        import asyncio, sqlite3
        import _harness
        _harness.bootstrap()
        from sqlalchemy import text
        from db.engine import engine

        async def version():
            async with engine.connect() as c:
                return (await c.execute(text("PRAGMA user_version"))).scalar()

        async def main():
            await version()
            got = []
            for n in (1, 2, 3):
                _harness.cleanup_db(_harness.DB_PATH)
                con = sqlite3.connect(_harness.DB_PATH)
                con.execute(f"PRAGMA user_version={n}")
                con.close()
                got.append(await version())
            print(got)
        asyncio.run(main())
    """)
    assert out == "[1, 2, 3]", out


if __name__ == "__main__":
    _harness.run()
