#!/usr/bin/env python3
import ast
import base64
import json
import os
import secrets
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
from pathlib import Path

import _harness

ROOT = Path(__file__).resolve().parents[2]
FANVUE = ROOT / "fanvue"
KEY_VARS = ("FANVUE_CLIENT_ID", "FANVUE_CLIENT_SECRET", "FANVUE_REDIRECT_URIS", "FANVUE_TOKEN_KEY")


def _imported(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


def _relay_fanvue_modules() -> set[str]:
    todo = [p for p in (ROOT / "service").rglob("*.py") if "tests" not in p.relative_to(ROOT / "service").parts]
    seen: set[str] = set()
    while todo:
        for name in _imported(todo.pop()):
            if name not in seen and (FANVUE / f"{name}.py").is_file():
                seen.add(name)
                todo.append(FANVUE / f"{name}.py")
    return seen


def _dockerfile_fanvue() -> list[str]:
    copies = [ln for ln in re.sub(r"\\\n\s*", " ", (ROOT / "Dockerfile").read_text()).splitlines()
              if ln.startswith("COPY ") and "fanvue" in ln]
    assert len(copies) == 1, copies
    *srcs, dest = copies[0].split()[1:]
    assert dest == "fanvue/", dest
    return srcs


def _dockerignore() -> list[str]:
    return [ln.strip() for ln in (ROOT / ".dockerignore").read_text().splitlines() if ln.strip() and not ln.startswith("#")]


def case_the_image_ships_every_fanvue_module_the_relay_imports_by_name():
    srcs = _dockerfile_fanvue()
    assert all(re.fullmatch(r"fanvue/fanvue_\w+\.py", s) for s in srcs), srcs
    missing = sorted({f"fanvue/{m}.py" for m in _relay_fanvue_modules()} - set(srcs))
    assert not missing, f"Dockerfile lacks {missing}: the relay would die on ModuleNotFoundError in the image"
    assert len(srcs) == len(set(srcs)), srcs


def case_the_build_context_sends_only_the_copied_fanvue_modules_and_no_secrets():
    lines = _dockerignore()
    assert "service/secrets/" in lines
    assert "fanvue/*" in lines
    allowed = sorted(ln[1:] for ln in lines if ln.startswith("!fanvue/"))
    assert allowed == sorted(_dockerfile_fanvue()), (allowed, _dockerfile_fanvue())
    assert not any("fake" in a for a in allowed), allowed


def case_compose_hands_the_relay_the_four_fanvue_env_vars():
    relay = (ROOT / "docker-compose.yml").read_text().split("\n  openinflowwww-app:")[0]
    for var in KEY_VARS:
        assert re.search(rf'\n      {var}: "\$\{{{var}:-\}}"', relay), var


BACKUP = ROOT / "deploy" / "ae" / "ae-backup"
RESTORE = ROOT / "deploy" / "ae" / "ae-restore"
REAL_DOCKER = shutil.which("docker")


def _key() -> str:
    return secrets.token_hex(8) + ":" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")


def _bash(cmd: str, *args: str, stdin: str = "", env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f'source "$1"; shift; {cmd}', "_", str(BACKUP), *args], input=stdin,
                          capture_output=True, text=True, timeout=60, env={**os.environ, **(env or {})})


class _Stack:
    def __init__(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ae-t31-"))
        self.stack = self.tmp / "stack"
        k = {n: _key() for n in ("env", "map", "map2", "list", "block", "file", "default", "ctr", "ctr_prev", "ctr_file")}
        self.keys = k
        s = self.stack
        (s / "service" / "secrets").mkdir(parents=True)
        (s / "service" / "keys").mkdir()
        (s / "docker-compose.yml").write_text(
            'services:\n  relay:\n    image: busybox\n    environment:\n      FANVUE_TOKEN_KEY: "${FANVUE_TOKEN_KEY:-}"\n'
            '      OTHER: "1"\n  worker:\n    image: busybox\n    environment:\n      - PLAIN=1\n')
        self.unused = _key()
        (s / ".env").write_text(f"A=1\nFANVUE_TOKEN_KEY={k['env']}\nexport FANVUE_TOKEN_PREVIOUS_KEYS={self.unused}\n"
                                "FANVUE_CLIENT_ID=cid\n")
        (s / ".env").chmod(0o600)
        (s / "docker-compose.override.yml").write_text(
            f'services:\n  relay:\n    environment:\n      "FANVUE_TOKEN_PREVIOUS_KEYS": "{k["map"]},{k["map2"]}"\n'
            f'      FANVUE_TOKEN_KEY_FILE: /app/service/keys/ring\n  worker:\n    environment:\n'
            f'      - "FANVUE_TOKEN_KEY={k["list"]}"\n  blocky:\n    image: busybox\n    environment:\n'
            f'      KEEP: "2"\n      FANVUE_TOKEN_PREVIOUS_KEYS: |-\n        {k["block"]}\n')
        (s / "service" / "keys" / "ring").write_text(k["file"] + "\n")
        (s / "service" / "secrets" / "fanvue_token_key").write_text(k["default"] + "\n")
        (s / "service" / "secrets" / "ring2").write_text(k["ctr_file"] + "\n")
        (s / "service" / "secrets" / "other").write_text("keep\n")
        bindir = self.tmp / "bin"
        bindir.mkdir()
        (bindir / "docker").write_text(
            '#!/bin/bash\nif [ "$1" = compose ]; then exec "$REAL_DOCKER" "$@"; fi\n'
            'if [ "$1" = exec ]; then shift 2\n'
            '  if [ "$1" = cat ]; then exec cat -- "${3/#\\/app\\//$STUB_APP/}"; fi\n'
            '  exec env -i FANVUE_TOKEN_KEY="$STUB_KEY" FANVUE_TOKEN_PREVIOUS_KEYS="$STUB_PREV" FANVUE_TOKEN_KEY_FILE="$STUB_FILE" "$@"\n'
            'fi\nexit 9\n')
        (bindir / "docker").chmod(0o755)
        self.env = {"PATH": f"{bindir}:{os.environ['PATH']}", "REAL_DOCKER": REAL_DOCKER or "false",
                    "STUB_APP": str(s), "STUB_KEY": k["ctr"], "STUB_PREV": f" {k['ctr_prev']} ",
                    "STUB_FILE": "/app/service/secrets/ring2"}

    def collect(self) -> subprocess.CompletedProcess:
        return _bash('fanvue_key_values "$1" ae-relay', str(self.stack), env=self.env)

    def stage(self) -> Path:
        st = self.tmp / "stage"
        shutil.copytree(self.stack, st, symlinks=True)
        (st / "service" / "sessions" / "acc1").mkdir(parents=True)
        (st / "service" / "sessions" / "acc1" / "fanvue_session.json").write_text('{"kid": "x", "ct": "AAAA"}')
        return st

    def scrub(self, stage: Path, keys: str) -> subprocess.CompletedProcess:
        return _bash('scrub_fanvue_key "$1"', str(stage), stdin=keys, env=self.env)

    def holders(self, root: Path) -> list[str]:
        vals = [v.encode() for v in self.keys.values()] + [v.split(":", 1)[1].encode() for v in self.keys.values()]
        return [str(p.relative_to(root)) for p in root.rglob("*")
                if p.is_file() and not p.is_symlink() and any(v in p.read_bytes() for v in vals)]

    def close(self) -> None:
        shutil.rmtree(self.tmp)


def case_every_key_value_is_collected_from_env_every_compose_form_and_every_key_file():
    assert REAL_DOCKER, "docker compose renders the Compose forms"
    s = _Stack()
    try:
        r = s.collect()
        assert r.returncode == 0, r.stderr[-400:]
        got = json.loads(r.stdout)
        missing = [n for n, v in s.keys.items() if v not in got["values"] or v.split(":", 1)[1] not in got["values"]]
        assert not missing, missing
        assert set(got["files"]) >= {"service/secrets/fanvue_token_key", "service/keys/ring", "service/secrets/ring2"}, got["files"]
    finally:
        s.close()


def case_collection_fails_closed_when_compose_cannot_render():
    s = _Stack()
    try:
        (s.stack / "docker-compose.override.yml").write_text("services: [broken\n")
        assert s.collect().returncode != 0
    finally:
        s.close()


def case_the_scrubbed_stage_holds_no_key_value_and_still_renders():
    assert REAL_DOCKER
    s = _Stack()
    try:
        keys = s.collect().stdout
        st = s.stage()
        r = s.scrub(st, keys)
        assert r.returncode == 0, r.stderr[-400:]
        assert s.holders(st) == [], s.holders(st)
        for rel in ("service/secrets/fanvue_token_key", "service/keys/ring", "service/secrets/ring2"):
            assert not (st / rel).exists(), rel
        assert (st / "service" / "secrets" / "other").read_text() == "keep\n"
        assert (st / "service" / "sessions" / "acc1" / "fanvue_session.json").exists()
        assert (st / ".env").read_text() == "A=1\nFANVUE_CLIENT_ID=cid\n"
        assert stat.S_IMODE((st / ".env").stat().st_mode) == 0o600
        out = subprocess.run([REAL_DOCKER, "compose", "config", "--format", "json"], cwd=st, capture_output=True, text=True,
                             timeout=60, env={**os.environ, "FANVUE_TOKEN_KEY": ""})
        assert out.returncode == 0, out.stderr[-400:]
        svc = json.loads(out.stdout)["services"]
        assert svc["relay"]["environment"]["OTHER"] == "1" and svc["blocky"]["environment"]["KEEP"] == "2", svc
    finally:
        s.close()


def case_a_key_value_left_in_any_staged_file_or_name_fails_the_run_with_a_count_only():
    s = _Stack()
    try:
        keys = s.collect().stdout
        st = s.stage()
        (st / "service" / "sessions" / "acc1" / "notes.txt").write_text("x " + s.keys["ctr_prev"].split(":", 1)[1])
        (st / "service" / "sessions" / ("n-" + s.keys["ctr"].split(":", 1)[1])).write_text("x")
        r = s.scrub(st, keys)
        assert r.returncode != 0
        assert "still in 2 staged" in r.stderr and "notes.txt" not in r.stderr, r.stderr[-400:]
        assert not any(v.split(":", 1)[1] in r.stdout + r.stderr for v in s.keys.values())
    finally:
        s.close()


def case_symlinked_files_are_replaced_by_copies_so_the_live_files_never_change():
    s = _Stack()
    try:
        keys = s.collect().stdout
        st = s.stage()
        live = s.tmp / "live"
        live.mkdir()
        (live / ".env").write_text(f"FANVUE_TOKEN_KEY={s.keys['env']}\nB=2\n")
        (live / "secrets").mkdir()
        (live / "secrets" / "fanvue_token_key").write_text(s.keys["default"])
        (st / ".env").unlink()
        (st / ".env").symlink_to(live / ".env")
        shutil.rmtree(st / "service" / "secrets")
        (st / "service" / "secrets").symlink_to(live / "secrets")
        r = s.scrub(st, keys)
        assert r.returncode == 0, r.stderr[-400:]
        assert (live / ".env").read_text() == f"FANVUE_TOKEN_KEY={s.keys['env']}\nB=2\n"
        assert (live / "secrets" / "fanvue_token_key").exists()
        assert not (st / ".env").is_symlink() and (st / ".env").read_text() == "B=2\n"
    finally:
        s.close()


def case_the_run_collects_then_scrubs_after_copying_and_marks_the_manifest():
    body = BACKUP.read_text()
    rest = body.split("stage_rest() {", 1)[1].split("\n}\n", 1)[0]
    assert rest.index("set +x") < rest.index('fanvue_key_values "$STACK" "$CONTAINER"') < rest.index('cp -a "$STACK/$rel"') \
        < rest.index('scrub_fanvue_key "$1"') < rest.index("unset keys") < rest.index("set -x")
    run = body.split("cmd_run() {", 1)[1].split("\n}\n", 1)[0]
    assert run.index('stage_rest "$stage"') < run.index("STEP=manifest") < run.index("STEP=bundle")
    assert '"fanvue_key_scrub": 1' in run and '"degraded"' in run


def _rest(s: "_Stack", trace: bool, **env: str) -> tuple[subprocess.CompletedProcess, Path]:
    st = s.tmp / "rest"
    st.mkdir()
    route = s.tmp / "ae.yml"
    route.write_text("http: {}\n")
    r = _bash(f'{"set -x; " if trace else ""}stage_rest "$1"; echo "degraded=$degraded flags=$-"', str(st),
              env={**s.env, "AE_STACK": str(s.stack), "AE_TRAEFIK_ROUTE": str(route), "AE_ACME": "/nonexistent", **env})
    return r, st


def case_tracing_on_never_prints_a_key_value_and_is_restored_after():
    s = _Stack()
    try:
        r, st = _rest(s, trace=True)
        assert r.returncode == 0 and "degraded= " in r.stdout and "x" in r.stdout.split("flags=")[1], (r.stdout, r.stderr[-400:])
        assert "+ stage_rest" in r.stderr
        leaked = [n for n, v in s.keys.items() if v.split(":", 1)[1] in r.stdout + r.stderr]
        assert not leaked, leaked
        assert (st / ".env").read_text() == "A=1\nFANVUE_CLIENT_ID=cid\n" and (st / "traefik-dynamic" / "ae.yml").exists()
    finally:
        s.close()


def case_unreadable_key_values_stage_nothing_and_mark_the_run_db_only():
    s = _Stack()
    try:
        r, st = _rest(s, trace=False, REAL_DOCKER="false")
        assert r.returncode == 0 and "degraded=db_only" in r.stdout, (r.stdout, r.stderr[-400:])
        assert list(st.iterdir()) == [], sorted(p.name for p in st.iterdir())
    finally:
        s.close()
    body = BACKUP.read_text()
    run = body.split("cmd_run() {", 1)[1].split("\n}\n", 1)[0]
    assert '--keep "$LOCAL_DIR/$full"' in run and "ae-degraded" in run and "ae-last-full" in run
    assert '[ ! -f "$STATE_DIR/ae-degraded" ] || {' in body.split("cmd_check() {", 1)[1].split("\n}\n", 1)[0]


def case_a_flow_mapping_key_line_is_dropped_even_when_its_value_was_not_collected():
    s = _Stack()
    try:
        st = s.stage()
        o = st / "docker-compose.override.yml"
        o.write_text(o.read_text() + '  esc:\n    environment: {A: b, FANVUE_TOKEN_KEY: "\\x41not-collected-value"}\n    cpus: 2.0\n')
        r = s.scrub(st, json.dumps({"values": [], "files": []}))
        assert r.returncode == 0, r.stderr[-400:]
        assert "not-collected-value" not in o.read_text() and "    cpus: 2.0" in o.read_text()
    finally:
        s.close()


def _bundle(d: Path, name: str, manifest: dict) -> Path:
    raw = d / (name + ".tar")
    with tarfile.open(raw, "w") as tf:
        m = d / "manifest.json"
        m.write_text(json.dumps(manifest))
        tf.add(m, "./manifest.json")
    subprocess.run(["zstd", "-q", "--rm", str(raw), "-o", str(d / name)], check=True)
    return d / name


def _drive(marker: bool) -> tuple[subprocess.CompletedProcess, str]:
    tmp = Path(tempfile.mkdtemp(prefix="ae-drive-"))
    try:
        (tmp / "ae-hourly").mkdir()
        _bundle(tmp / "ae-hourly", "ae-20261201T000000Z.tar.zst", {"fanvue_key_scrub": 1})
        _bundle(tmp / "ae-hourly", "ae-20261205T010000Z.tar.zst", {"fanvue_key_scrub": 1} if marker else {})
        (tmp / "bin").mkdir()
        (tmp / "bin" / "rclone").write_text(
            '#!/bin/bash\ncase "$1" in config) echo \'{"gdrive": {"token": "t"}}\';; '
            'copy) echo "${@: -2:1}" >> "$RCLONE_LOG";; lsf) echo ae-x; ls "$AE_STATE_DIR/ae-hourly";; about) echo \'{}\';; '
            'lsjson) p="${@: -1}"; f="$AE_STATE_DIR/ae-hourly/${p##*/}"; d=$(md5sum < "$f"); '
            'echo "{\\"Size\\": $(wc -c < "$f"), \\"Hashes\\": {\\"md5\\": \\"${d%% *}\\"}}";; esac\n')
        (tmp / "bin" / "rclone").chmod(0o755)
        r = subprocess.run(["bash", str(BACKUP), "drive"], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}", "AE_STATE_DIR": str(tmp),
                                "AE_LOG": str(tmp / "log"), "RCLONE_LOG": str(tmp / "copied")})
        copied = (tmp / "copied").read_text() if (tmp / "copied").exists() else ""
        return r, copied + "|" + (tmp / "log").read_text()
    finally:
        shutil.rmtree(tmp)


def case_drive_uploads_only_a_bundle_that_carries_the_scrub_marker():
    r, out = _drive(marker=False)
    assert r.returncode == 0, r.stderr
    copied, log = out.split("|", 1)
    assert copied == "" and "skip ae-20261205T010000Z.tar.zst" in log, out
    r, out = _drive(marker=True)
    assert r.returncode == 0, r.stderr
    assert out.split("|", 1)[0].strip().endswith("ae-20261205T010000Z.tar.zst"), out


def case_restore_scrubs_the_bundle_before_any_step_and_the_prefailover_snapshot_too():
    body = RESTORE.read_text()
    i = body.index('scrub_keys "$T"')
    assert body.index("pragma integrity_check") < body.index('"degraded"') < i < body.index('mkdir -p "$T/kvm4"')
    refuse = body[body.index('"degraded"'):i]
    assert "REFUSED" in refuse and "exit 3" in refuse, refuse
    snap = next(ln for ln in body.splitlines() if "ae-prefailover-$stamp/" in ln and "cp -a .env" in ln)
    assert snap.rstrip().endswith("--scrub /root/backups/ae-prefailover-$stamp"), snap


def case_restore_scrub_drops_key_files_lines_and_values_in_every_form():
    k = {n: _key() for n in ("env", "exp", "map", "list", "block", "flow", "file", "ring", "app")}
    t = Path(tempfile.mkdtemp(prefix="ae-restore-"))
    live = t.parent / (t.name + ".live-env")
    try:
        (t / "service" / "secrets").mkdir(parents=True)
        (t / "service" / "keys").mkdir()
        (t / "service" / "secrets" / "fanvue_token_key").write_text(k["file"])
        (t / "service" / "secrets" / "fanvue-ring").write_text(k["ring"])
        (t / "service" / "keys" / "app-ring").write_text(k["app"])
        (t / "service" / "secrets" / "other").write_text("keep")
        live.write_text(f"A=1\nFANVUE_TOKEN_KEY={k['env']}\nexport FANVUE_TOKEN_PREVIOUS_KEYS={k['exp']}\nFANVUE_CLIENT_ID=cid\n"
                        "FANVUE_TOKEN_KEY_FILE=/run/secrets/fanvue-ring\n")
        live.chmod(0o600)
        live_before = live.read_text()
        (t / ".env").symlink_to(live)
        (t / "docker-compose.override.yml").write_text(
            f'services:\n  relay:\n    environment:\n      "FANVUE_TOKEN_PREVIOUS_KEYS": "{k["map"]}"\n      OTHER: "1"\n'
            f'      FANVUE_TOKEN_KEY_FILE: "/app/service/keys/app-ring"\n'
            f'  worker:\n    environment:\n      - "FANVUE_TOKEN_KEY={k["list"]}"\n      - KEEP=1\n'
            f'  flow:\n    environment: {{A: b, FANVUE_TOKEN_KEY: {k["flow"]}}}\n    cpus: 2.0\n'
            f'  blocky:\n    environment:\n      FANVUE_TOKEN_PREVIOUS_KEYS: |-\n        {k["block"]}\n\n      KEEP2: "2"\n    cpus: 1.0\n')
        r = subprocess.run(["bash", str(RESTORE), "--scrub", str(t)], capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        files = {p.relative_to(t).as_posix(): p.read_text() for p in t.rglob("*") if p.is_file()}
        for gone in ("service/secrets/fanvue_token_key", "service/secrets/fanvue-ring", "service/keys/app-ring"):
            assert gone not in files, gone
        assert files["service/secrets/other"] == "keep"
        assert not [n for n, body in files.items() for v in k.values() if v in body]
        assert files[".env"] == "A=1\nFANVUE_CLIENT_ID=cid\nFANVUE_TOKEN_KEY_FILE=/run/secrets/fanvue-ring\n", files[".env"]
        assert not (t / ".env").is_symlink() and stat.S_IMODE((t / ".env").stat().st_mode) == 0o600
        assert live.read_text() == live_before, "restore wrote through a symlink"
        for kept in ('OTHER: "1"', "- KEEP=1", 'KEEP2: "2"', "    cpus: 1.0", "  blocky:", "    cpus: 2.0"):
            assert kept in files["docker-compose.override.yml"], kept
    finally:
        shutil.rmtree(t)
        live.unlink(missing_ok=True)


def case_sourcing_the_backup_script_runs_nothing_and_sets_no_shell_options():
    r = subprocess.run(["bash", "-c", 'source "$1"; echo "sourced $-"; set -o | grep -E "^(nounset|pipefail)" | tr -s " \\t" " "',
                        "_", str(BACKUP)], capture_output=True, text=True, timeout=30, env={**os.environ, "AE_LOG": os.devnull})
    assert r.returncode == 0 and r.stdout.startswith("sourced ") and "e" not in r.stdout.split()[1], (r.stdout, r.stderr)
    assert "nounset off" in r.stdout and "pipefail off" in r.stdout, r.stdout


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
