from __future__ import annotations

import json as jsonlib
from datetime import datetime, timezone
from typing import Any

PAGE_MAX = 50


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def q_size(q: dict[str, Any]) -> int | None:
    size = int(q.get("size", 15))
    return size if 1 <= size <= PAGE_MAX else None


class _Response:
    def __init__(self, status: int, body: Any = None, *, raw: bytes | None = None,
                 headers: dict[str, str] | None = None) -> None:
        self.status_code = status
        self.content = raw if raw is not None else (b"" if body is None else jsonlib.dumps(body).encode())
        self.headers = {"Content-Type": "application/json", **(headers or {})}

    def json(self) -> Any:
        return jsonlib.loads(self.content)

    def iter_content(self, chunk_size: int = 65536):
        for i in range(0, len(self.content), chunk_size):
            yield self.content[i:i + chunk_size]

    def close(self) -> None:
        pass
