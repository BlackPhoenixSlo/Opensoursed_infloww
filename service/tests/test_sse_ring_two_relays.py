#!/usr/bin/env python3
import _harness  # noqa: F401 — MUST be first (binds temp DB before engine import)

_harness.bootstrap()

import json  # noqa: E402
import os  # noqa: E402
import queue  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

SERVICE = Path(__file__).resolve().parents[1]
RELAY = r"""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, "tests")
import _harness
_harness.bootstrap()
import events
from _sse import next_non_ping


class Req:
    headers = {}

    async def is_disconnected(self):
        return False


def say(**kw):
    print("@" + json.dumps(kw), flush=True)


def parsed(raw):
    out = {}
    for line in raw.decode().split("\n"):
        if line and not line.startswith(":"):
            k, _, v = line.partition(": ")
            out[k] = v
    return out


async def main():
    events.sidecar_path = lambda suffix: Path(sys.argv[1])
    await events.attach_ring()
    say(resumed=events.ring_resumed(), head=events.ed.head_id(events._ring))
    gen = None
    while True:
        cmd = (await asyncio.to_thread(sys.stdin.readline)).split()
        if not cmd:
            break
        if cmd[0] == "pub":
            q = await events.subscribe("all")
            await events.broadcast({"api2_chat_message": {"id": int(cmd[1])}, "__account_id": "9101"})
            while (f := await asyncio.wait_for(q.get(), 5))["api2_chat_message"]["id"] != int(cmd[1]):
                pass
            await events.unsubscribe("all", q)
            say(id=f.eid)
        elif cmd[0] == "open":
            gen = events.sse_stream(Req(), "all", agencies=frozenset({"o"}), last_event_id=cmd[1])
            got = []
            while not got or got[-1].get("event") != "ping":
                got.append(parsed(await asyncio.wait_for(next_non_ping(gen), 5)))
            say(frames=[[f.get("event"), f.get("id")] for f in got[1:]])
        elif cmd[0] == "next":
            f = parsed(await asyncio.wait_for(next_non_ping(gen), 5))
            say(frame=[f.get("event"), f.get("id")])
        elif cmd[0] == "takeover":
            say(resynced=events.new_epoch_unless_ring_resumed())
        elif cmd[0] == "state":
            say(resumed=events.ring_resumed(), head=events.ed.head_id(events._ring))
    await events.close_ring()


asyncio.run(main())
"""

_DIRS: list[tempfile.TemporaryDirectory] = []


def _ring_path() -> Path:
    _DIRS.append(d := tempfile.TemporaryDirectory(prefix="sse_ring_"))
    return Path(d.name) / "chatterly.sse_ring.db"


def _seq(eid: str) -> int:
    return int(eid.partition(".")[2])


class _Proc:
    def __init__(self, ring: Path, procs: list["_Proc"]):
        self.p = subprocess.Popen([sys.executable, "-c", RELAY, str(ring)], cwd=SERVICE, text=True,
                                  env={k: v for k, v in os.environ.items() if not k.startswith(("OI_", "RELAY_", "SSE_"))},
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        procs.append(self)
        self.lines: queue.Queue[dict] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        self.hello = self.lines.get(timeout=60)

    def _read(self) -> None:
        for line in self.p.stdout:
            if line.startswith("@"):
                self.lines.put(json.loads(line[1:]))

    def ask(self, cmd: str) -> dict:
        self.p.stdin.write(cmd + "\n")
        self.p.stdin.flush()
        return self.lines.get(timeout=30)

    def exit(self) -> None:
        self.p.stdin.close()
        assert self.p.wait(15) == 0


def case_overlap_two_real_relay_processes_hand_one_ring_over_twice():
    ring = _ring_path()
    procs: list[_Proc] = []
    try:
        old = _Proc(ring, procs)
        assert old.hello["resumed"] is False
        assert old.ask("takeover") == {"resynced": 0}
        until = time.monotonic() + 15
        while (state := old.ask("state"))["head"] == old.hello["head"] and time.monotonic() < until:
            time.sleep(0.05)
        epoch = state["head"].partition(".")[0]
        assert epoch != old.hello["head"].partition(".")[0], "the first leader starts the epoch followers may resume"
        first, second = old.ask("pub 1")["id"], old.ask("pub 2")["id"]
        assert (first, second) == (f"{epoch}.1", f"{epoch}.2")

        nxt = _Proc(ring, procs)
        assert nxt.hello == {"resumed": True, "head": second}
        assert nxt.ask(f"open {first}")["frames"] == [["api2_chat_message", second], ["ping", second]]
        third = old.ask("pub 3")["id"]
        assert nxt.ask("next")["frame"] == ["api2_chat_message", third], "the follower's tab hears the old leader live"
        fourth = nxt.ask("pub 4")["id"]
        assert [_seq(i) for i in (third, fourth)] == [3, 4] and fourth.startswith(epoch)
        assert nxt.ask("next")["frame"] == ["api2_chat_message", fourth]

        old.exit()
        assert nxt.ask("takeover") == {"resynced": 0}
        assert nxt.ask("pub 5")["id"] == f"{epoch}.5"
        assert nxt.ask("next")["frame"] == ["api2_chat_message", f"{epoch}.5"], "the tab stayed open across the takeover"

        canon = _Proc(ring, procs)
        assert canon.hello == {"resumed": True, "head": f"{epoch}.5"}
        assert canon.ask(f"open {third}")["frames"] == [["batch", f"{epoch}.5"], ["ping", f"{epoch}.5"]]
        nxt.exit()
        assert canon.ask("takeover") == {"resynced": 0}
        assert canon.ask("pub 6")["id"] == f"{epoch}.6"
        canon.exit()

        again = _Proc(ring, procs)
        assert again.hello == {"resumed": True, "head": f"{epoch}.6"}, "a plain stop then start keeps the ring too"
        assert again.ask(f"open {epoch}.6")["frames"] == [["ping", f"{epoch}.6"]]

        beside = _Proc(ring, procs)
        assert beside.hello == {"resumed": True, "head": f"{epoch}.6"}
        again.p.kill()
        again.p.wait(15)
        until = time.monotonic() + 15
        while (state := beside.ask("state"))["head"].startswith(epoch) and time.monotonic() < until:
            time.sleep(0.2)
        assert state["resumed"] is False and not state["head"].startswith(epoch), "a killed relay ends the epoch"
        assert beside.ask(f"open {epoch}.6")["frames"][0] == ["resync", None]
        beside.exit()

        after = _Proc(ring, procs)
        assert after.hello == {"resumed": True, "head": state["head"]}
        after.p.kill()
        after.p.wait(15)
        cold = _Proc(ring, procs)
        assert cold.hello["resumed"] is False, "nothing resumes a ring whose only relay was killed"
        cold.exit()
    finally:
        for r in procs:
            if r.p.poll() is None:
                r.p.kill()


_harness.run()
