#!/usr/bin/env python3
import ast
import os
import re
import tempfile
from pathlib import Path

import _harness

ROOT = Path(__file__).resolve().parents[2]
PLATFORMS = ("fanvue", "loyalfans")
KEY_VARS = ("FANVUE_CLIENT_ID", "FANVUE_CLIENT_SECRET", "FANVUE_REDIRECT_URIS", "FANVUE_TOKEN_KEY")


def _imported(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def _relay_modules(platform: str) -> set[str]:
    todo = [p for p in (ROOT / "service").rglob("*.py") if "tests" not in p.relative_to(ROOT / "service").parts]
    seen: set[str] = set()
    while todo:
        for name in _imported(todo.pop()):
            if name not in seen and (ROOT / platform / f"{name}.py").is_file():
                seen.add(name)
                todo.append(ROOT / platform / f"{name}.py")
    return seen


def _dockerfile(platform: str) -> list[str]:
    copies = [ln for ln in re.sub(r"\\\n\s*", " ", (ROOT / "Dockerfile").read_text()).splitlines()
              if ln.startswith("COPY ") and f"{platform}/" in ln]
    assert len(copies) == 1, copies
    *srcs, dest = copies[0].split()[1:]
    assert dest == f"{platform}/", dest
    return srcs


def _demo(platform: str) -> list[str]:
    return re.findall(rf"(?<![\w/]){platform}/\w+\.py", (ROOT / "demo" / "deploy.sh").read_text())


def _dockerignore() -> list[str]:
    return [ln.strip() for ln in (ROOT / ".dockerignore").read_text().splitlines() if ln.strip() and not ln.startswith("#")]


def case_the_image_ships_every_platform_module_the_relay_imports_by_name():
    for platform in PLATFORMS:
        srcs = _dockerfile(platform)
        assert all(re.fullmatch(rf"{platform}/{platform}_\w+\.py", s) for s in srcs), srcs
        missing = sorted({f"{platform}/{m}.py" for m in _relay_modules(platform)} - set(srcs))
        assert not missing, f"Dockerfile lacks {missing}: the relay would die on ModuleNotFoundError in the image"
        assert len(srcs) == len(set(srcs)), srcs


def case_the_build_context_sends_only_the_copied_platform_modules_and_no_secrets():
    lines = _dockerignore()
    assert "service/secrets/" in lines
    for platform in PLATFORMS:
        assert f"{platform}/*" in lines
        allowed = sorted(ln[1:] for ln in lines if ln.startswith(f"!{platform}/"))
        assert allowed == sorted(_dockerfile(platform)), (allowed, _dockerfile(platform))
        assert not any("fake" in a for a in allowed), allowed


def case_the_demo_tree_carries_every_copied_platform_module():
    for platform in PLATFORMS:
        assert sorted(_demo(platform)) == sorted(_dockerfile(platform)), (_demo(platform), _dockerfile(platform))


def case_compose_hands_the_relay_the_four_fanvue_env_vars():
    relay = (ROOT / "docker-compose.yml").read_text().split("\n  openinflowwww-app:")[0]
    for var in KEY_VARS:
        assert re.search(rf'\n      {var}: "\$\{{{var}:-\}}"', relay), var


def _ignored(rel: str) -> bool:
    out = False
    for pat in _dockerignore():
        neg, pat = pat.startswith("!"), pat.lstrip("!").rstrip("/")
        rx = re.escape(pat).replace(r"\*\*/", "(.*/)?").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
        if re.fullmatch(rx + "(/.*)?", rel):
            out = not neg
    return out


def case_the_build_context_keeps_service_env_and_drops_env_and_compose_files_anywhere():
    for rel in ("service/.env", "service/llm_providers.py", "fanvue/fanvue_poll.py", "requirements.txt"):
        assert not _ignored(rel), rel
    for rel in (".env", ".env.prod", "relay.env", "service/relay.env", "service/.env.local", "docker-compose.yml",
                "docker-compose.override.yml", "service/docker-compose.override.yaml", "service/x/docker-compose.k.yml",
                "service/secrets/fanvue_token_key", "fanvue/fake_fanvue.py"):
        assert _ignored(rel), rel


def case_a_key_file_inside_the_repo_outside_secrets_is_refused():
    import fanvue_backend  # noqa: F401
    import fanvue_grant
    old = os.environ.get("FANVUE_TOKEN_KEY_FILE")
    try:
        for path, ok in ((ROOT / "service" / "keys" / "ring", False), (ROOT / "fanvue" / "k", False),
                         (ROOT / "service" / "secrets" / "ring", True), (Path(tempfile.gettempdir()) / "k", True),
                         (ROOT / "service" / "secrets" / ".." / "ring", False)):
            os.environ["FANVUE_TOKEN_KEY_FILE"] = str(path)
            try:
                fanvue_grant.key_path()
                refused = False
            except ValueError:
                refused = True
            assert refused != ok, (path, ok)
    finally:
        if old is None:
            os.environ.pop("FANVUE_TOKEN_KEY_FILE", None)
        else:
            os.environ["FANVUE_TOKEN_KEY_FILE"] = old


_harness.run()
