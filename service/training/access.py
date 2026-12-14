"""Training's full version, per Agency. On unless revoked here (or TRAINING_DEMO=1 makes it a grant). Ours to run.

    python -m training.access list
    python -m training.access grant  <agency_user_id>
    python -m training.access revoke <agency_user_id>

Run inside the relay container from service/ (`python -m training.access ...`). It writes only the
`full_version` flag in that Agency's `training_configs` row (creating the row with the default practice config if
there is none) and touches no other table. No restart is needed: the flag is read on every request.
"""
from __future__ import annotations

import asyncio
import logging
import sys

from sqlalchemy import select

from db.engine import get_session
from db.models import User
from db.training_models import TrainingConfig

log = logging.getLogger("of-relay.training.access")


async def granted(agency: str) -> bool:
    from . import demo, store
    flag = (await store.read(agency)).get("full_version")
    return flag if isinstance(flag, bool) else not demo.global_on()


async def set_full(agency: str, on: bool | None) -> None:
    from . import store
    async with get_session() as s:
        if await s.get(User, agency) is None:
            raise SystemExit(f"no such Agency user: {agency}")

    def change(data: dict) -> None:
        if on is None:
            data.pop("full_version", None)
        else:
            data["full_version"] = on
    await store.edit(agency, change)


async def listing() -> list[str]:
    from . import store
    async with get_session() as s:
        rows = (await s.execute(select(TrainingConfig))).scalars().all()
    out = []
    for r in rows:
        try:
            if store.parse(r).get("full_version") is True:
                out.append(r.agency_user_id)
        except store.BadConfig as e:
            log.warning("training access: skipping %s", e)
    return out


def main(argv: list[str]) -> int:
    if argv[:1] == ["list"]:
        for a in asyncio.run(listing()):
            print(a)
        return 0
    if len(argv) == 2 and argv[0] in ("grant", "revoke"):
        asyncio.run(set_full(argv[1], argv[0] == "grant"))
        print(f"{argv[0]}ed full Training for {argv[1]}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
