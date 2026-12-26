from __future__ import annotations

import sys
from pathlib import Path

import pytest

_TESTS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TESTS_DIR.parents[1]


def _invoked_from_service_test_script() -> bool:
    main_mod = sys.modules.get("__main__")
    main_file = getattr(main_mod, "__file__", None)
    if not main_file:
        return False
    try:
        return Path(main_file).resolve().parent == _TESTS_DIR
    except OSError:
        return False


def _service_test_targets(raw_args: tuple[str, ...]) -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for a in raw_args:
        if a.startswith("-"):
            continue
        path_part = a.split("::", 1)[0]
        if not path_part:
            continue
        p = Path(path_part)
        if not p.exists():
            continue
        try:
            rp = p.resolve()
        except OSError:
            continue
        if rp != _TESTS_DIR and _TESTS_DIR not in rp.parents:
            continue
        if rp in seen:
            continue
        seen.add(rp)
        try:
            display = rp.relative_to(_REPO_ROOT).as_posix()
        except ValueError:
            display = path_part
        out.append((display, rp))
    return out


def _uses_pytest_main(p: Path) -> bool:
    if not p.is_file():
        return False
    try:
        return "pytest.main(" in p.read_text(errors="ignore")
    except OSError:
        return False


def pytest_configure(config: pytest.Config) -> None:
    if _invoked_from_service_test_script():
        return
    targets = _service_test_targets(config.invocation_params.args)
    if targets and all(_uses_pytest_main(rp) for _, rp in targets):
        return
    file_hints = [disp for disp, rp in targets if rp.is_file()]
    sample = file_hints[0] if file_hints else "service/tests/<file>.py"
    many = " ".join(file_hints) if len(file_hints) > 1 else "service/tests/test_a.py service/tests/test_b.py"
    raise pytest.UsageError(
        "service/tests/test_*.py are standalone scripts, not pytest.\n"
        f"  One file:  venv/bin/python {sample}\n"
        f"  Many:      venv/bin/python scripts/run_tests_parallel.py {many} -j 4\n"
        "  Dir/pat:   venv/bin/python scripts/run_tests_parallel.py service/tests [pattern] -j 4"
    )
