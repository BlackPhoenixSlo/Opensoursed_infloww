from __future__ import annotations

import importlib

_ENGINE_EXPORTS = frozenset({"get_session", "init_db", "DATABASE_URL"})


def __getattr__(name: str):
    if name == "engine":
        return importlib.import_module(".engine", __name__)
    if name in _ENGINE_EXPORTS:
        mod = importlib.import_module(".engine", __name__)
        val = getattr(mod, name)
        globals()[name] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
