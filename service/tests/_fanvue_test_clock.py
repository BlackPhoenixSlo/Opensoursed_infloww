from __future__ import annotations

import time


class SkippedSleep:
    skipped = 0.0

    def now(self) -> float:
        return time.monotonic() + self.skipped

    def sleep(self, s: float) -> None:
        self.skipped += s

    def next_window(self) -> None:
        self.skipped += 61
