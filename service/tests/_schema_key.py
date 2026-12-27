from __future__ import annotations

import functools
import hashlib
import sqlite3
from pathlib import Path


@functools.cache
def schema_key(service: Path) -> str:
    import aiosqlite
    import sqlalchemy

    h = hashlib.sha256(f"{sqlite3.sqlite_version}:{sqlalchemy.__version__}:{aiosqlite.__version__}".encode())
    paths = {p for p in service.rglob("*.py") if p.relative_to(service).parts[0] != "tests"}
    paths |= {p for p in (service / "db").rglob("*") if p.is_file()}
    paths |= {service / "tests" / "_harness.py", service / "tests" / "_schema_key.py"}
    for p in sorted(p for p in paths if "__pycache__" not in p.parts):
        h.update(str(p.relative_to(service)).encode())
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:16]
