#!/usr/bin/env python3
import json
import re
from pathlib import Path, PurePosixPath

import _harness

ROOT = Path(__file__).resolve().parents[2]
STDLIB_STEP = r'''RUN python -m compileall -q "$(python -c 'import sysconfig; print(sysconfig.get_path("stdlib"))')"'''
TREE_STEP = "RUN python -m compileall -q ."


def _steps() -> list[str]:
    return [ln.strip() for ln in re.sub(r"\\\n\s*", " ", (ROOT / "Dockerfile").read_text()).splitlines()
            if ln.strip().split(" ", 1)[0].upper() in ("FROM", "COPY", "ADD", "RUN", "WORKDIR")]


def _copy_args(rest: str) -> list[str]:
    args = [a for a in rest.split() if not a.startswith("--")]
    joined = " ".join(args)
    return json.loads(joined) if joined.startswith("[") else args


def _carries_python(src: str) -> bool:
    suffix = PurePosixPath(src).suffix
    return not suffix or suffix == ".py"


def _uncompiled(steps: list[str]) -> set[str]:
    left: set[str] = set()
    workdir = "/"
    for step in steps:
        op, _, rest = step.partition(" ")
        op = op.upper()
        if op == "FROM":
            left, workdir = {"stdlib", "tree"}, "/"
        elif op == "WORKDIR":
            workdir = rest.strip()
        elif op in ("COPY", "ADD"):
            *srcs, dest = _copy_args(rest)
            if any(_carries_python(s) for s in srcs):
                left.add(dest.rstrip("/") or dest)
        elif step == STDLIB_STEP:
            left.discard("stdlib")
        elif step == TREE_STEP and workdir == "/app":
            left = {x for x in left if x == "stdlib"}
    return left


def case_every_python_file_in_the_image_is_compiled_after_its_last_copy():
    left = _uncompiled(_steps())
    assert not left, f"compiled from source on every relay start: {sorted(left)}"


def case_a_copy_after_the_compile_step_is_caught():
    steps = _steps()
    assert _uncompiled([*steps, "COPY extra/a.py extra/"]) == {"extra"}
    assert _uncompiled([*steps, "COPY service/ service/"]) == {"service"}
    assert _uncompiled([*steps, "COPY service service"]) == {"service"}
    assert _uncompiled([*steps, 'COPY ["service", "service"]']) == {"service"}
    assert _uncompiled([*steps, "COPY --chown=app:app extra extra"]) == {"extra"}
    assert _uncompiled([*steps, "ADD extra/a.py extra/"]) == {"extra"}
    assert _uncompiled([*steps, "add extra extra"]) == {"extra"}
    assert _uncompiled([*steps, "FROM python:3.13-slim"]) == {"stdlib", "tree"}
    assert _uncompiled([*steps, "COPY loginExtensionMulti/interceptor.js loginExtensionMulti/"]) == set()


def case_the_tree_compile_runs_from_the_app_root():
    steps = _steps()
    at = steps.index(TREE_STEP)
    assert _uncompiled([*steps[:at], "WORKDIR /tmp", *steps[at:]]) >= {"service"}


_harness.run()
