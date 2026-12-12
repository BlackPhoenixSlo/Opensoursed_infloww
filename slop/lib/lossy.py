from __future__ import annotations

import asyncio
import random
from urllib.parse import urlsplit

ABORT_EVERY = 33
JITTER_MS = 800
PREFIX = "/api/"
PATTERN = f"*{PREFIX}*"


def pick(seed: int, n: int) -> tuple[bool, int]:
    offset = random.Random(seed).randrange(ABORT_EVERY)
    return (n + offset) % ABORT_EVERY == 0, random.Random(f"{seed}:{n}").randint(0, JITTER_MS)


def lossy(url: str) -> bool:
    return urlsplit(url).path.startswith(PREFIX)


class Loss:
    """Request-level loss in the browser (CDP Fetch, not page.route, which turns the HTTP cache off)."""

    def __init__(self, seed: int):
        self.seed, self.n = seed, 0
        self.aborted: list[str] = []
        self.jitter_ms: list[int] = []
        self.failed: list[str] = []
        self._held: dict[str, int] = {}
        self._tasks: set[asyncio.Task] = set()

    async def attach(self, cdp) -> None:
        cdp.on("Fetch.requestPaused", lambda e: self._spawn(cdp, e))
        await cdp.send("Fetch.enable", {"patterns": [{"urlPattern": PATTERN, "requestStage": "Request"},
                                                     {"urlPattern": PATTERN, "requestStage": "Response"}]})

    def _spawn(self, cdp, e: dict) -> None:
        t = asyncio.ensure_future(self._paused(cdp, e))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _paused(self, cdp, e: dict) -> None:
        rid, url = e["requestId"], e["request"]["url"]
        response = "responseStatusCode" in e or "responseErrorReason" in e
        try:
            if response:
                await asyncio.sleep(self._held.pop(rid, 0) / 1000)
                await cdp.send("Fetch.continueResponse", {"requestId": rid})
                return
            if not lossy(url):
                await cdp.send("Fetch.continueRequest", {"requestId": rid})
                return
            abort, jitter = pick(self.seed, self.n)
            self.n += 1
            if abort:
                self.aborted.append(f"{e['request']['method']} {urlsplit(url).path}")
                await cdp.send("Fetch.failRequest", {"requestId": rid, "errorReason": "ConnectionReset"})
                return
            self.jitter_ms.append(jitter)
            self._held[rid] = jitter
            await cdp.send("Fetch.continueRequest", {"requestId": rid})
        except Exception as err:  # noqa: BLE001 — recorded; a page closing under a held request is not a run failure
            self.failed.append(f"{'response' if response else 'request'} {urlsplit(url).path}: {type(err).__name__}")
            try:
                await cdp.send("Fetch.failRequest", {"requestId": rid, "errorReason": "Failed"})
            except Exception:  # noqa: BLE001 — session already gone, nothing is left paused
                pass

    def stats(self) -> dict:
        j = sorted(self.jitter_ms)
        return {"seed": self.seed, "requests": self.n, "aborted": len(self.aborted), "aborted_requests": self.aborted,
                "failed": self.failed,
                "jitter_ms_p50": j[len(j) // 2] if j else None, "jitter_ms_max": j[-1] if j else None}
