from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import time
from pathlib import Path


def is_stale(beat, now: float, max_age: float) -> bool:
    return beat is None or now - beat > max_age


def ports_path(root: Path, port: int) -> Path:
    return root / "ports" / f"{port}.json"


def session_dir(root: Path, session: str) -> Path:
    return root / "sessions" / session


def read_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, indent=None))
    os.replace(tmp, path)


def read_ports(root: Path, port: int):
    return read_json(ports_path(root, port))


def read_beat(path: Path):
    b = read_json(path)
    return (b.get("ts"), b) if isinstance(b, dict) else (None, {})


UID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")
SLUG_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}")


def _matches(rx: re.Pattern, v) -> bool:
    return isinstance(v, str) and rx.fullmatch(v) is not None


def load_accounts(path: Path) -> tuple[dict | None, str | None]:
    path = Path(path).expanduser()
    if any((p / ".git").exists() for p in path.resolve().parents):
        return None, "the accounts file is inside a git checkout"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        return None, f"the accounts file cannot be opened ({type(e).__name__})"
    with os.fdopen(fd) as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return None, "the accounts file must be your own regular file with mode 0600"
        try:
            d = json.load(f)
        except ValueError:
            return None, "the accounts file is not JSON"
    if isinstance(d, dict):
        d.pop("own_profile", None)
    if not isinstance(d, dict) or not {"expect"} <= set(d) <= {"expect", "own_fan"}:
        return None, "the accounts file holds expect and, if wanted, own_fan"
    expect, fan = d["expect"], d.get("own_fan")
    if (not isinstance(expect, dict) or set(expect) != {"role", "uid"} or expect["role"] not in ("creator", "fan")
            or not _matches(UID_RE, expect["uid"])):
        return None, "expect needs a role (creator or fan) and a uid"
    if "own_fan" in d:
        if (not isinstance(fan, dict) or set(fan) != {"uid", "slug"} or not _matches(UID_RE, fan["uid"])
                or not _matches(SLUG_RE, fan["slug"])):
            return None, "own_fan needs a uid and a slug"
        if expect["role"] != "creator" or fan["uid"] == expect["uid"]:
            return None, "own_fan goes with an expected creator, and is another account"
    return d, None


def keep_accounts(sdir: Path, accounts: dict) -> None:
    with os.fdopen(os.open(sdir / "accounts.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(accounts, f)


def session_accounts(sdir: Path) -> dict:
    d = read_json(sdir / "accounts.json")
    return d if isinstance(d, dict) else {}


def _expected(sdir: Path) -> tuple:
    expect = session_accounts(sdir).get("expect")
    return (expect.get("role"), expect.get("uid")) if isinstance(expect, dict) else (None, None)


def proved_creator(sdir: Path) -> str | None:
    role, own_uid = _expected(sdir)
    proofs = {(i["accountId"], i.get("username")) for f in sdir.parent.glob("*/identities.json") if f.parent.name <= sdir.name
              for i in read_json(f) or [] if isinstance(i, dict) and i.get("role") == "creator" and i.get("accountId")
              and _expected(f.parent) == ("creator", i["accountId"])}
    if len(proofs) != 1:
        return None
    uid, slug = proofs.pop()
    return slug if (role == "fan" or role == "creator" and uid == own_uid) and _matches(SLUG_RE, slug) else None


def known_identities(root: Path) -> list:
    out = [{"role": "fan", "username": fan["slug"], "accountId": fan["uid"]}
           for f in (root / "sessions").glob("*/accounts.json") if (fan := session_accounts(f.parent).get("own_fan"))]
    for f in [root / "identities.json", *(root / "sessions").glob("*/identities.json")]:
        data = read_json(f)
        if isinstance(data, list):
            out.extend(i for i in data if isinstance(i, dict))
    return out


def gate_alive(sdir: Path) -> bool:
    try:
        fd = os.open(sdir / "gate.lock", os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except BlockingIOError:
        return True
    finally:
        os.close(fd)


def log_event(sdir: Path, session: str, name: str, **kw) -> None:
    with (sdir / "gate.jsonl").open("a") as f:
        f.write(json.dumps({"ts": round(time.time(), 3), "session": session, "event": name, **kw}) + "\n")
