#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import contextlib
import copy
import http.client
import json
import os
import re
import shutil
import signal
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

BENCH = Path(__file__).resolve().parents[2]
APP = Path(os.environ.get("RELAY_ROOT", "/app"))
WORK = Path("/tmp/relay-cold")
SESSIONS = APP / "service" / "sessions"
PORT = 8787
FIX = BENCH / "app/lib/__fixtures__/of"
HZ = os.sysconf("SC_CLK_TCK")
sys.path.insert(0, str(BENCH))


def cpu_ms(pid: int) -> float:
    f = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
    return (int(f[11]) + int(f[12])) * 1000 / HZ


def get(path: str, headers: dict[str, str] | None = None, timeout: float = 60.0) -> tuple[int, bytes]:
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


class Relay:
    def __init__(self, env: dict[str, str]):
        self.marks: dict[str, float] = {}
        self.cpu: dict[str, float] = {}
        self.log: list[str] = []
        self.t0 = time.perf_counter()
        self.p = subprocess.Popen(
            ["uvicorn", "service.server:app", "--host", "0.0.0.0", "--port", str(PORT)],
            cwd=APP, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        threading.Thread(target=self._read, daemon=True).start()

    def mark(self, name: str) -> None:
        self.marks.setdefault(name, (time.perf_counter() - self.t0) * 1000)
        self.cpu.setdefault(name, cpu_ms(self.p.pid))

    def _read(self) -> None:
        for line in self.p.stdout:
            self.log.append(line)
            if "Started server process" in line:
                self.mark("imported")

    def wait(self, path: str, name: str, limit: float = 90.0) -> None:
        while time.perf_counter() - self.t0 < limit:
            if self.p.poll() is not None:
                break
            try:
                if get(path, timeout=10)[0] == 200:
                    self.mark(name)
                    return
            except OSError:
                pass
            time.sleep(0.004)
        raise SystemExit(f"relay: {path} never answered 200\n" + "".join(self.log[-60:]))

    def stop(self) -> float:
        t = time.perf_counter()
        self.p.send_signal(signal.SIGTERM)
        try:
            self.p.wait(45)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        return (time.perf_counter() - t) * 1000


def relay_env(origin: str) -> dict[str, str]:
    db = WORK / "live" / "chatterly.db"
    return {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{db}", "CHATTERLY_DB_URL": f"sqlite:///{db}",
            "OF_API_ORIGIN": origin, "SESSION_SECRET": "bench-session", "CHATTER_SESSION_SECRET": "bench-chatter",
            "ADMIN_PASSWORD": "bench-admin", "SHARE_TOKEN": "", "IMG_CACHE_DIR": str(WORK / "img")}


def as_cell(env: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    sys.path.insert(0, str(APP / "service"))
    import actor_token
    with contextlib.closing(sqlite3.connect(WORK / "template" / "db" / "chatterly.db")) as db:
        ids = [a for a, in db.execute("SELECT id FROM accounts")]
        owner = db.execute("SELECT user_id FROM user_accounts LIMIT 1").fetchone()[0]
    keys = WORK / "keys"
    pub = actor_token.new_key(keys)
    os.environ.update(OI_CELL_ROLE="control", OI_CELL_ACTOR_KEY_FILE=str(keys / "actor_ed25519.pem"))
    actor_token.configure("bench")
    token = actor_token.mint("user", str(owner), ggen=1, accounts=frozenset(ids))
    return ({**env, "OI_LEGACY_CELL": "bench", "OI_CELL_ID": "s01", "OI_EPOCH": "1", "OI_CELL_ACTOR_PUBKEY": pub,
             "OI_ACCOUNTS": ",".join(f"onlyfans:{a}" for a in ids)},
            {"Cookie": f"{actor_token.COOKIE}={token}", "X-Cell-Expect": "s01.1"})


async def seed(creators: int, fans_n: int) -> str:
    from slop.lib.client import Http, Recorder
    from slop.seed import World, agency, fans, of_sessions, threads
    from slop.seed import creators as creators_seed
    w = World(db=WORK / "live" / "chatterly.db", sessions=SESSIONS, seed=42, scale="small")
    w.owner = Http(f"http://127.0.0.1:{PORT}", Recorder())
    await agency.seed(w)
    cookie = "; ".join(f"{c.name}={c.value}" for c in w.owner.c.cookies.jar)
    cs = creators_seed.seed(w, creators)
    by = fans.seed(w, cs, fans_n)
    threads.seed(w, by, frac=1.0, msgs=12)
    of_sessions.seed(w, cs)
    tmpl = json.loads((FIX / "messages-chats.json").read_text())["list"][0]
    user = next(iter(json.loads((FIX / "messages-users-list.json").read_text()).values()))
    chats: dict[str, list[dict]] = {}
    for c in cs:
        rows = []
        for k, f in enumerate(by[c["id"]]):
            at = (w.now - timedelta(minutes=k)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
            row = copy.deepcopy(tmpl)
            row["withUser"] = {**copy.deepcopy(user), "id": f["id"], "name": f["name"], "username": f["username"]}
            row["lastMessage"] = {**row.get("lastMessage", {}), "id": 9_200_000_000_000 - k, "text": f"hey {k}",
                                  "createdAt": at, "fromUser": {"id": f["id"]}}
            row["unreadMessagesCount"], row["hasUnread"] = (1, True) if k % 5 == 0 else (0, False)
            rows.append(row)
        chats[c["id"]] = rows
    (WORK / "chats.json").write_text(json.dumps(chats))
    return cookie


def fresh(src: Path) -> None:
    for name, dst in (("db", WORK / "live"), ("sessions", SESSIONS)):
        for old in dst.glob("*"):
            shutil.rmtree(old) if old.is_dir() else old.unlink()
        shutil.copytree(src / name, dst, dirs_exist_ok=True)


def one(env: dict[str, str], headers: dict[str, str], creators: int, settle: float) -> dict:
    r = Relay(env)
    try:
        r.wait("/livez", "livez")
        r.wait("/readyz", "readyz")
        t = time.perf_counter()
        st, _ = get("/chatter/me", headers)
        r.mark("me")
        me = (time.perf_counter() - t) * 1000
        t = time.perf_counter()
        st2, body = get("/admin/screens/inbox", headers)
        r.mark("inbox")
        inbox = (time.perf_counter() - t) * 1000
        ans = json.loads(body).get("answers", [])
        ok = [a for a in ans if a.get("read") == "chats" and (a.get("body") or {}).get("list")]
        if st != 200 or st2 != 200 or len(ok) != creators:
            raise SystemExit(f"bench: me {st}, inbox {st2}, chats {len(ok)}/{creators}: {body[:1500]!r}\n"
                             + "".join(r.log[-40:]))
        worst, end = 0.0, time.perf_counter() + settle
        while time.perf_counter() < end:
            t = time.perf_counter()
            get("/livez")
            worst = max(worst, (time.perf_counter() - t) * 1000)
            time.sleep(0.01)
        r.mark("settled")
        return {"ms": r.marks, "cpu_ms": r.cpu, "me_ms": me, "inbox_ms": inbox, "stall_after_ms": worst,
                "stop_ms": r.stop()}
    finally:
        r.stop()


def uncached_modules(env: dict[str, str]) -> dict[str, int]:
    code = ("import sys,os,service.server\n"
            "fs=[(getattr(m,'__file__',None),getattr(m,'__cached__',None)) for m in list(sys.modules.values())]\n"
            "fs=[(f,c) for f,c in fs if f and c and f.endswith('.py')]\n"
            "print('MODS',len(fs),sum(1 for f,c in fs if not (c and os.path.exists(c))))")
    out = subprocess.run([sys.executable, "-c", code], cwd=APP, env=env, capture_output=True, text=True).stdout
    n, miss = re.search(r"MODS (\d+) (\d+)", out).groups()
    return {"modules": int(n), "compiled_from_source": int(miss)}


def medians(runs: list[dict]) -> dict[str, float]:
    flat = [{**{f"{k}_ms": v for k, v in r["ms"].items()}, **{f"{k}_cpu_ms": v for k, v in r["cpu_ms"].items()},
             "me_call_ms": r["me_ms"], "inbox_call_ms": r["inbox_ms"], "stall_after_ms": r["stall_after_ms"],
             "stop_ms": r["stop_ms"]}
            for r in runs]
    return {k: round(statistics.median(f[k] for f in flat), 1) for k in flat[0]}


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Runs inside a relay image, on a seeded synthetic DB, against slop's loopback fake OnlyFans. "
                    "cold = nothing kept but the DB; restart = the start after that one's graceful stop, as a deploy is "
                    "(only a Cell keeps its chat lists over it).",
        epilog='docker run --rm --network none -e RELAY_COLD_START_THROWAWAY=1 -v "$PWD":/bench:ro -v "$OUT":/out <relay image> '
               "python /bench/scripts/perf/relay_cold_start.py --runs 5 --out /out/main.json")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--creators", type=int, default=8)
    ap.add_argument("--fans", type=int, default=40)
    ap.add_argument("--of-ms", type=float, default=200)
    ap.add_argument("--cell", action="store_true", help="boot and ask as a data Cell behind its front door")
    ap.add_argument("--settle", type=float, default=6.0)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if os.environ.get("RELAY_COLD_START_THROWAWAY") != "1":
        raise SystemExit("run inside a throwaway relay container with RELAY_COLD_START_THROWAWAY=1: "
                         "this replaces service/sessions")
    if SESSIONS.is_dir() and any(SESSIONS.iterdir()):
        raise SystemExit(f"{SESSIONS} is not empty: not a throwaway relay")
    with contextlib.suppress(OSError):
        get("/livez", timeout=2)
        raise SystemExit(f"127.0.0.1:{PORT} already answers: not a throwaway relay")
    from slop.lib.of_wire import FakeOF
    shutil.rmtree(WORK, ignore_errors=True)
    (WORK / "live").mkdir(parents=True)
    SESSIONS.mkdir(parents=True, exist_ok=True)
    with FakeOF(latency_s=a.of_ms / 1000) as of:
        env = relay_env(of.origin)
        r = Relay(env)
        try:
            r.wait("/readyz", "readyz")
            cookie = asyncio.run(seed(a.creators, a.fans))
        finally:
            r.stop()
        of.chats = json.loads((WORK / "chats.json").read_text())
        tpl = WORK / "template"
        shutil.copytree(WORK / "live", tpl / "db")
        shutil.copytree(SESSIONS, tpl / "sessions")
        headers = {"Cookie": cookie}
        if a.cell:
            env, headers = as_cell(env)
        runs: dict[str, list[dict]] = {"cold": [], "restart": []}
        for i in range(a.runs + 1):
            fresh(tpl)
            for kind, got in runs.items():
                res = one(env, headers, a.creators, a.settle)
                if i:
                    got.append(res)
        fresh(tpl)
        mods = uncached_modules(env)
    summary = {"runs": a.runs, **mods, "load1": os.getloadavg()[0], **{k: medians(v) for k, v in runs.items()}}
    print(json.dumps(summary, indent=1))
    if a.out:
        a.out.write_text(json.dumps({"summary": summary, "runs": runs}, indent=1))


if __name__ == "__main__":
    main()
