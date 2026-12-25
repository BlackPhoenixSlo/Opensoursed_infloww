from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fixture_guard import IdentityError
from privacy_client import PrivacyAPIError, PrivacySession, identity_matches
from secret_mask import mask_text

API_HOST = "service.privacy.com.br"
REPO = Path(__file__).resolve().parents[1]
_BEARER = re.compile(r"^\s*bearer\s+(\S+)\s*$", re.I)


class BootstrapError(Exception):
    pass


def _bearer(headers: Any) -> str | None:
    if not isinstance(headers, dict):
        return None
    for name, value in headers.items():
        if isinstance(name, str) and name.lower() == "authorization" and isinstance(value, str):
            m = _BEARER.match(value)
            if m:
                return m.group(1)
    return None


def newest_token(capture: Path) -> str:
    lines: list[str] = []
    errors = []
    for name in ("credentials.jsonl", "http.jsonl"):
        try:
            lines += (capture / name).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as e:
            errors.append(f"{name} ({type(e).__name__})")
    if len(errors) == 2:
        raise BootstrapError(f"cannot read {' or '.join(errors)}")
    found: list[tuple[float, int, str]] = []
    for i, line in enumerate(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        try:
            host = urlsplit(str(row.get("url") or "")).hostname
        except ValueError:
            print("bootstrap: skipped a row with an unparseable URL", file=sys.stderr)
            continue
        if host != API_HOST:
            continue
        token = _bearer(row.get("headers"))
        if token:
            t = row.get("t")
            found.append((float(t) if isinstance(t, int | float) else 0.0, i, token))
    if not found:
        raise BootstrapError(f"no Bearer request to {API_HOST} in the capture")
    return max(found)[2]


def build(capture: Path, identity: Path, out: Path, *, http: Any = None) -> None:
    from atomic_json import write_atomic
    if out.resolve().is_relative_to(REPO):
        raise BootstrapError("--out must be outside the repo")
    session = {"token": newest_token(capture)}
    if not identity_matches(PrivacySession(session), identity, http=http):
        raise BootstrapError("identity: mismatch; nothing written")
    write_atomic(out, session)


def main(argv: list[str], *, http: Any = None) -> int:
    ap = argparse.ArgumentParser(prog="bootstrap_from_capture.py")
    ap.add_argument("--capture", type=Path, required=True)
    ap.add_argument("--identity", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    try:
        build(a.capture, a.identity, a.out, http=http)
    except (BootstrapError, IdentityError, PrivacyAPIError) as e:
        print(f"bootstrap: {mask_text(e)}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"bootstrap: write failed ({type(e).__name__}); prior file untouched", file=sys.stderr)
        return 2
    print("bootstrap: identity: match; session written")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(REPO / "service"))
    raise SystemExit(main(sys.argv[1:]))
