from __future__ import annotations

from fastapi import FastAPI

import owe_verify
import relay_hooks

relay_hooks.background_loops.append(owe_verify.start)


def wire(app: FastAPI) -> None:
    pass
