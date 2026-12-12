import asyncio
import json


async def next_non_ping(gen, timeout: float = 3.0) -> bytes:
    async with asyncio.timeout(timeout):
        while (raw := await anext(gen)).startswith(b": ping"):
            pass
    return raw


def is_head(f: dict, eid: str | None = None) -> bool:
    if f.get("event") != "ping" or not f.get("id") or (eid is not None and f["id"] != eid):
        return False
    data = json.loads(f["data"])
    return data.keys() == {"id", "__st"} and data["id"] == f["id"] and isinstance(data["__st"], int)


class EventSourceParser:
    def __init__(self) -> None:
        self.last_event_id = ""
        self.dispatched: list[tuple[str, str, str]] = []
        self._buf = ""
        self._id = ""
        self._type = ""
        self._data = ""

    def feed(self, raw: bytes) -> list[tuple[str, str, str]]:
        start = len(self.dispatched)
        self._buf += raw.decode("utf-8")
        *lines, self._buf = self._buf.split("\n")
        for line in lines:
            self._line(line.removesuffix("\r"))
        return self.dispatched[start:]

    def _line(self, line: str) -> None:
        if not line:
            self._dispatch()
            return
        if line.startswith(":"):
            return
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            self._type = value
        elif field == "data":
            self._data += value + "\n"
        elif field == "id" and "\0" not in value:
            self._id = value

    def _dispatch(self) -> None:
        self.last_event_id = self._id
        if not self._data:
            self._type = ""
            return
        self.dispatched.append((self._type or "message", self._data.removesuffix("\n"), self.last_event_id))
        self._type = self._data = ""
