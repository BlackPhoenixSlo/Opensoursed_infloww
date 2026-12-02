import _harness

import json  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
AID = "420433890123"
FANSLY_AID = "900539700124344320"

BOOT = """import sys
from pathlib import Path
import accounts
accounts.SESSIONS_DIR = Path(sys.argv[1])
accounts.ACCOUNTS_DIR = accounts.SESSIONS_DIR / "accounts"
accounts.ACTIVE_FILE = accounts.SESSIONS_DIR / "active.json"
accounts.MIGRATED_MARKER = accounts.SESSIONS_DIR / ".migrated"
import server
print("BOOTED")
"""


def _live_copy(root: Path, aid: str = AID, session_file: str = "latest.json") -> Path:
    adir = root / "accounts" / aid
    adir.mkdir(parents=True)
    (adir / session_file).write_text(json.dumps({"session": "session_1.json", "ts": "1"}))
    if session_file == "latest.json":
        (adir / "session_1.json").write_text("{}")
    (adir / "meta.json").write_text(json.dumps({"id": aid, "platform": "onlyfans"}))
    return adir


def _mark(adir: Path, platform: str = "onlyfans", account_id: object = None) -> None:
    (adir / "twin_capture.json").write_text(json.dumps(
        {"platform": platform, "account_id": adir.name if account_id is None else account_id}))


def _boot(root: Path, copy_at: str | None) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in ("OI_SHADOW_COPY_AT", "OI_CELL_MAP", "OI_LEGACY_CELL")}
    if copy_at is not None:
        env["OI_SHADOW_COPY_AT"] = copy_at
    return subprocess.run([sys.executable, "-c", BOOT, str(root)], cwd=SERVICE, env=env,
                          capture_output=True, text=True, timeout=300)


def _copied(root: Path) -> list[str]:
    import twin_guard
    return twin_guard.copied_sessions(root, root / "accounts")


def case_server_refuses_a_copied_live_session_under_a_twin():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _live_copy(root)
        r = _boot(root, "2026-12-01T06:02:00Z")
        assert r.returncode != 0 and "BOOTED" not in r.stdout, (r.returncode, r.stdout[-400:])
        assert f"onlyfans:{AID}" in r.stderr and "twin: refusing to start" in r.stderr, r.stderr[-800:]


def case_server_refuses_pointerless_sessions():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        adir = _live_copy(root)
        (adir / "latest.json").unlink()
        r = _boot(root, "-")
        assert r.returncode != 0 and f"onlyfans:{AID}" in r.stderr, r.stderr[-800:]



def case_server_boots_the_same_folder_with_env_unset():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _live_copy(root)
        r = _boot(root, None)
        assert r.returncode == 0 and "BOOTED" in r.stdout, (r.returncode, r.stderr[-800:])


def case_server_boots_a_twin_on_a_twin_only_capture():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _mark(_live_copy(root))
        r = _boot(root, "-")
        assert r.returncode == 0 and "BOOTED" in r.stdout, (r.returncode, r.stderr[-800:])


def case_marker_must_name_this_folders_platform_and_string_id():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        a = _live_copy(root, "111")
        _mark(a, account_id="222")
        b = _live_copy(root, "333")
        _mark(b, platform="fansly")
        c = _live_copy(root, "444")
        _mark(c, account_id=444)
        d = _live_copy(root, FANSLY_AID, session_file="fansly_session.json")
        _mark(d, platform="fansly")
        e = _live_copy(root, "555")
        (e / "twin_capture.json").write_text("{not json")
        assert _copied(root) == ["onlyfans:111", "onlyfans:333", "onlyfans:444", "onlyfans:555"], _copied(root)


def case_fansly_capture_does_not_cover_a_pointerless_onlyfans_session():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        adir = _live_copy(root, FANSLY_AID, session_file="fansly_session.json")
        _mark(adir, platform="fansly")
        (adir / "session_1.json").write_text("{}")
        assert _copied(root) == [f"onlyfans:{FANSLY_AID}"]


def case_fansly_copy_and_legacy_root_session_are_refused():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _live_copy(root, FANSLY_AID, session_file="fansly_session.json")
        (root / "session_20261201.json").write_text("{}")
        assert _copied(root) == ["legacy:session_20261201.json", f"fansly:{FANSLY_AID}"], _copied(root)


def case_sessionless_twin_folders_pass():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        assert _copied(root) == []
        (root / ".migrated").write_text("x")
        (root / "accounts" / AID).mkdir(parents=True)
        (root / "accounts" / AID / "meta.json").write_text("{}")
        assert _copied(root) == []
        assert _copied(root / "absent") == []


_harness.run()
