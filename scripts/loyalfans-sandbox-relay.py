#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import loyalfans_sandbox_fence as fencing  # noqa: E402

PEOPLE_ENV = "LOYALFANS_SANDBOX_FILE"


def _raise(people: str | None, allow_send: bool) -> fencing.Fence:
    fence = fencing.Fence(fencing.read_people(people), allow_send=allow_send)
    fencing.check_client((HERE.parent / "loyalfans" / "loyalfans_client.py").read_text())
    fence.install()
    fence.check()
    return fence


def _throwaway_database() -> Path:
    from sqlalchemy.engine import make_url

    try:
        at = make_url(os.environ.get("DATABASE_URL") or "")
    except Exception:  # noqa: BLE001
        raise fencing.NoStart("DATABASE_URL must name a throwaway sqlite file") from None
    kept = HERE.parent / "service" / "chatterly.db"
    if not at.drivername.startswith("sqlite") or not at.database or Path(at.database).resolve() == kept.resolve() \
            or Path(at.database).name == kept.name or at.database.startswith("file:"):
        raise fencing.NoStart("DATABASE_URL must name a throwaway sqlite file")
    os.environ["CHATTERLY_DB_URL"] = os.environ["DATABASE_URL"].replace("+aiosqlite", "")
    return Path(at.database)


def _serve(port: int) -> None:
    sys.path.insert(0, str(HERE.parent / "service"))
    import uvicorn
    import server

    uvicorn.run(server.app, host="127.0.0.1", port=port, loop="asyncio", access_log=False)


def _offline_proof() -> int:
    import loyalfans_sandbox_proof as proof

    with tempfile.TemporaryDirectory() as folder:
        people = proof.write_people(Path(folder) / "people.json")
        return proof.run(lambda: _raise(str(people), False))


def main() -> int:
    parser = argparse.ArgumentParser(description="Start the relay against the LoyalFans sandbox, behind the fence.")
    parser.add_argument("--people", default=os.environ.get(PEOPLE_ENV),
                        help=f"private JSON file (mode 0600) with fan_uid and creator_uid; or set {PEOPLE_ENV}")
    parser.add_argument("--port", type=int)
    parser.add_argument("--allow-send", action="store_true", help="let a plain text go to our own fan")
    parser.add_argument("--offline-proof", action="store_true", help="run against a fake site, no network")
    asked = parser.parse_args()
    try:
        if asked.offline_proof:
            return _offline_proof()
        if not asked.port:
            raise fencing.NoStart("no --port given")
        fence = _raise(asked.people, asked.allow_send)
        from accounts import ACCOUNTS_DIR

        fencing.check_stored(fence.people, ACCOUNTS_DIR, _throwaway_database())
    except fencing.NoStart as e:
        print(f"not started: {e}", file=sys.stderr)
        return 2
    except Exception:  # noqa: BLE001
        if asked.offline_proof:
            raise
        print("not started: a check failed in a way nobody foresaw", file=sys.stderr)
        return 2
    print("fence up; allowed calls:", *fence.allowed(), sep="\n  ", flush=True)
    _serve(asked.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
