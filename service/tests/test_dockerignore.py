#!/usr/bin/env python3
import ast
import re
from pathlib import Path

import _harness

ROOT = Path(__file__).resolve().parents[2]


def _rules() -> list[tuple[bool, re.Pattern]]:
    out = []
    for raw in (ROOT / ".dockerignore").read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        neg, pat = line.startswith("!"), line.lstrip("!").rstrip("/")
        rx = (
            re.escape(pat)
            .replace(r"\*\*/", "(?:.*/)?")
            .replace(r"\*\*", ".*")
            .replace(r"\*", "[^/]*")
            .replace(r"\?", "[^/]")
        )
        out.append((neg, re.compile(rx + "(/.*)?")))
    return out


def _ignored(rel: str) -> bool:
    ignored = False
    for neg, rx in _rules():
        if rx.fullmatch(rel):
            ignored = not neg
    return ignored


def case_service_tests_and_test_trees_excluded_from_build_context():
    for rel in (
        "service/tests/test_server.py",
        "service/tests/_harness.py",
        "service/tests/_cell_probe/probe.py",
        "service/tests/fixtures/of_media_shapes.json",
        "slop/run.py",
        "soak/relay.py",
        ".scratch/notes.txt",
        "deploy/fleet/tests/test_fleet.py",
        "app/app/page.tsx",
    ):
        assert _ignored(rel), f"expected ignored: {rel}"


def case_runtime_service_files_kept_in_build_context():
    for rel in (
        "requirements.txt",
        "service/server.py",
        "service/.env",
        "service/scripts/promo_keep_restamp.py",
        "service/automations/full_ai_test.py",
        "service/welcome_chat_test_api.py",
        "service/db/migrations/env.py",
        "loginExtensionMulti/interceptor.js",
    ):
        assert not _ignored(rel), f"expected kept: {rel}"


def case_runtime_service_modules_do_not_import_service_tests():
    bad = []
    for path in (ROOT / "service").rglob("*.py"):
        rel = path.relative_to(ROOT / "service")
        if "tests" in rel.parts:
            continue
        tree = ast.parse(path.read_text(), str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "service.tests" or alias.name.startswith("service.tests."):
                        bad.append(f"{rel}:{node.lineno}:{alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "service.tests" or node.module.startswith("service.tests."):
                    bad.append(f"{rel}:{node.lineno}:{node.module}")
    assert not bad, f"runtime imports from service.tests: {bad}"


_harness.run()
