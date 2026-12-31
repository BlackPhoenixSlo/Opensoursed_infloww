"""Renderer + GPU memory, decoded image pixels, off-screen decoders and layers on the media-heavy screens (Linux).

  venv/bin/python scripts/media-memory-bench/bench.py build --port 28797
  venv/bin/python scripts/media-memory-bench/bench.py run --port 28797 --out out.json [--profile desktop,phone] [--only vault_pro]

Synthetic demo-shots agency on a throwaway DB, production Next build. Every image goes through the real
service/img_wire.py from an original of the size OnlyFans serves for that file; nothing leaves the machine.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import re
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
SHOTS = ROOT / "scripts/demo-shots"
DIST = ".next/media-memory"
BUILT = ROOT / "app" / DIST / "bench-commit"
PROFILES = {
    "desktop": {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 2},
    "desktop1x": {"viewport": {"width": 1920, "height": 1080}, "device_scale_factor": 1},
    "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 3, "is_mobile": True, "has_touch": True},
}
GPU_FLAGS = ["--ignore-gpu-blocklist", "--enable-gpu-rasterization", "--use-gl=angle", "--use-angle=gl-egl"]
VAULT_ITEMS = 600
THREAD_MSGS = 160
SIZES = {"thumb": (300, 300), "square": (960, 960), "preview": (960, 1280), "full": (2048, 2560), "avatar": (1200, 1200),
         "c50": (50, 50), "c144": (144, 144), "header": (1920, 640), "wide": (2560, 1440)}


def env_base(tmp: Path, relay_port: int, app_port: int) -> dict[str, str]:
    app, relay = f"http://127.0.0.1:{app_port}", f"http://127.0.0.1:{relay_port}"
    return {**os.environ, "DEMO_SHOTS_ROOT": str(ROOT), "DEMO_SHOTS_TMP": str(tmp), "DEMO_SHOTS_APP": app, "DEMO_SHOTS_RELAY": relay,
            "DEMO_SHOTS_RELAY_PORT": str(relay_port), "DEMO_SHOTS_CURL_GUARD": "1",
            "DATABASE_URL": f"sqlite+aiosqlite:///{tmp}/relay.db", "CHATTERLY_DB_URL": f"sqlite:///{tmp}/relay.db",
            "CHATTERLY_TEST_MODE": "1", "SHARE_TOKEN": "", "IMG_CACHE_DIR": f"{tmp}/img-cache", "STORYBOARD_DIR": f"{tmp}/storyboard",
            "VAULT_THUMB_DIR": f"{tmp}/vault-thumbs", "VAULT_POSTER_DIR": f"{tmp}/vault-posters", "VAULT_IMAGE_DIR": f"{tmp}/vault-images",
            "SESSION_SECRET": "bench-not-for-prod", "CHATTER_SESSION_SECRET": "bench-chatter-not-for-prod",
            "ADMIN_PASSWORD": "bench-admin-not-for-prod", "RELAY_URL": relay, "NEXT_DIST_DIR": DIST, "NEXT_TELEMETRY_DISABLED": "1"}


def head() -> str:
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def build(args) -> None:
    env = {**os.environ, "RELAY_URL": f"http://127.0.0.1:{args.port}", "NEXT_DIST_DIR": DIST, "NEXT_TELEMETRY_DISABLED": "1", "NODE_ENV": "production"}
    keep = {f: (ROOT / "app" / f).read_bytes() for f in ("tsconfig.json", "next-env.d.ts") if (ROOT / "app" / f).exists()}
    try:
        subprocess.run(["node", "node_modules/next/dist/bin/next", "build", "--webpack"], cwd=ROOT / "app", env=env, check=True)
    finally:
        for f, body in keep.items():
            (ROOT / "app" / f).write_bytes(body)
    BUILT.write_text(head())


class Pictures:
    """Synthetic originals at OnlyFans' sizes, answered the way the relay answers /img and /admin/vault-ai/*."""

    def __init__(self, disk: Path):
        self.disk = disk
        disk.mkdir(exist_ok=True)
        sys.path.insert(0, str(ROOT / "service"))
        import img_wire
        from PIL import Image, ImageDraw, ImageFilter
        self.wire, self.Image, self.Draw, self.Filter = img_wire, Image, ImageDraw, ImageFilter
        self.lock = threading.Lock()
        self.raw: dict[tuple, bytes] = {}
        self.done: dict[tuple, tuple[bytes, str]] = {}
        self.gif: dict[int, bytes] = {}

    def original(self, kind: str, seed: int) -> bytes:
        key = (kind, seed)
        if key not in self.raw:
            w, h = SIZES[kind]
            r = random.Random(seed * 31 + 7)
            small = self.Image.new("RGB", (16, 16))
            small.putdata([(r.randrange(40, 255), r.randrange(40, 220), r.randrange(40, 220)) for _ in range(256)])
            img = small.resize((w, h), self.Image.Resampling.BICUBIC)
            d = self.Draw.Draw(img)
            for _ in range(60):
                x, y = r.randrange(w), r.randrange(h)
                d.line([(x, y), (x + r.randrange(w // 3 + 1), y + r.randrange(h // 3 + 1))], fill=(r.randrange(255),) * 3, width=max(1, w // 300))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=88)
            self.raw[key] = out.getvalue()
        return self.raw[key]

    def answer(self, name: str, q: dict[str, list[str]]) -> tuple[bytes, str]:
        kind, seed = "full", sum(map(ord, name)) % 8
        for k in SIZES:
            if f"-{k}." in name or f"/{k}-" in name:
                kind = k
        if "avatar" in name and kind == "full":
            kind = "avatar"
        w, fit = self.wire.parse_width_param((q.get("w") or [None])[0]), self.wire.parse_fit_param((q.get("fit") or [None])[0])
        key = (kind, seed, w, fit)
        with self.lock:
            f = self.disk / "-".join(map(str, key))
            if key not in self.done and f.exists():
                self.done[key] = (f.read_bytes(), "image/webp" if w else "image/jpeg")
            if key not in self.done:
                raw = self.original(kind, seed)
                small, _ = self.wire.transcode_webp_bounded(raw, "image/jpeg", width=w, fit=fit) if w else (None, False)
                self.done[key] = small or (raw, "image/jpeg")
                part = f.with_suffix(f".{os.getpid()}")
                part.write_bytes(self.done[key][0])
                part.rename(f)
            return self.done[key]

    def giphy(self, seed: int, wide: int) -> bytes:
        if wide not in self.gif:
            r = random.Random(seed)
            h = wide * 3 // 4
            frames = []
            for i in range(24):
                f = self.Image.new("RGB", (wide, h), (i * 9, 60, 200 - i * 7))
                self.Draw.Draw(f).ellipse([i * wide // 30, h // 4, i * wide // 30 + wide // 4, h * 3 // 4], fill=(255, r.randrange(255), 80))
                frames.append(f.convert("P"))
            out = io.BytesIO()
            frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=70, loop=0)
            self.gif[wide] = out.getvalue()
        return self.gif[wide]


def heavy_fixtures(dataset, fixtures, d):
    asset = dataset.asset

    class Heavy(fixtures.Fixtures):
        def __init__(self):
            self.vault_rows = []
            super().__init__(d)
            for k in range(VAULT_ITEMS):
                kind = "gif" if k % 15 == 4 else "video" if k % 6 == 2 else "photo"
                self.vault_rows.append({**self.shot(f"v{k:04d}", 700_000_000 + k, kind), "isReady": True, "hasError": False,
                                        "createdAt": dataset.iso(d.now - timedelta(hours=3 * k)),
                                        "listStates": [{"id": d.vault_folders[k % len(d.vault_folders)]["id"], "type": "custom", "hasMedia": True}]})

        def shot(self, stem: str, mid: int, kind: str = "photo") -> dict:
            u = lambda k: {"url": asset(f"media/{stem}-{k}.jpg")}  # noqa: E731
            clip = {"url": asset("media/clip-720.mp4")}
            files = {"thumb": u("thumb"), "squarePreview": u("square"), "preview": u("preview"), "full": u("full"), "source": u("full")}
            extra = {}
            if kind != "photo":
                files.update(full=clip, source=clip)
                extra = {"duration": 95 if kind == "video" else 4, "videoSources": {"240": asset("media/clip-240.mp4"), "720": asset("media/clip-720.mp4")}}
            return {"id": mid, "type": kind, "canView": True, "url": files["full"]["url"], "width": 2048, "height": 2560, "files": files, **extra}

        def creator_user(self, c):
            u = super().creator_user(c)
            n = c["id"]
            a = asset(f"avatars/cr{n}-avatar.jpg")
            return {**u, "avatar": a, "avatarThumbs": {"c50": asset(f"avatars/cr{n}-c50.jpg"), "c144": asset(f"avatars/cr{n}-c144.jpg")}}

        def profile(self, c):
            head = asset("media/head-header.jpg")
            return {**super().profile(c), "header": head, "headerThumbs": {"w480": head, "w760": head}}

        def fan_user(self, fid):
            a = asset(f"avatars/fan{fid}-avatar.jpg")
            return {**super().fan_user(fid), "avatar": a, "avatarThumbs": {"c50": asset(f"avatars/fan{fid}-c50.jpg"), "c144": asset(f"avatars/fan{fid}-c144.jpg")}}

        def _build_thread(self):
            th = self.d.thread
            me, fan = self.creator_user(self.by_id[th["account_id"]]), self.fan_user(th["fan_id"])
            out = []
            for i in range(THREAD_MSGS):
                from_fan = i % 3 == 1
                m = {"id": 9_100_000 + i, "text": f"message {i} about the new set", "fromUser": fan if from_fan else me, "toUser": me if from_fan else fan,
                     "createdAt": dataset.iso(self.d.now - timedelta(minutes=7 * (THREAD_MSGS - i))), "isFree": True, "isOpened": True, "isTip": False,
                     "price": 0, "media": [], "mediaCount": 0, "isLiked": False, "isPinned": False, "lockedText": False}
                step = i % 8
                if step in (0, 3):
                    m["media"] = [self.shot(f"c{i}", 9_200_000 + i * 10)]
                elif step == 5:
                    m["media"] = [self.shot(f"c{i}", 9_200_000 + i * 10, "video")]
                elif step == 6:
                    m.update(isFree=False, price=15, isPaid=True, media=[self.shot(f"c{i}{j}", 9_200_000 + i * 10 + j) for j in range(6)])
                elif step == 7:
                    m["giphyId"] = f"bench{i}"
                m["mediaCount"] = len(m["media"])
                out.append(m)
            return out

        def _folder(self, f):
            return {**super()._folder(f), "medias": [{"type": "photo", "url": asset(f"media/f{f['id']}{j}-square.jpg")} for j in range(3)]}

        def _posts(self, c):
            rows = [{**p, "media": [self.shot(f"p{p['id']}{j}", p["id"] * 10 + j) for j in range(len(p["media"]))]} for p in super()._posts(c)]
            return [{**p, "id": p["id"] + 100 * n} for n in range(3) for p in rows]

        def answer(self, method, path, q, account):
            one = lambda k: (q.get(k) or [None])[0]  # noqa: E731
            if method == "GET" and path == "/api/of/v2/vault/media":
                off, lim = int(one("offset") or 0), int(one("limit") or 24)
                rows = [v for v in self.vault_rows if (not one("type") or one("type") in ("all", v["type"]))
                        and (not one("list_id") or str(v["listStates"][0]["id"]) == one("list_id"))]
                return {"list": rows[off:off + lim], "hasMore": off + lim < len(rows)}
            if method == "GET" and (m := re.fullmatch(r"/api/of/v2/vault/media/(\d+)", path)):
                return self.vault_rows[(int(m[1]) - 700_000_000) % VAULT_ITEMS]
            if method == "GET" and (m := re.fullmatch(r"/api/of/v2/chats/(\d+)/messages", path)):
                if int(m[1]) != self.d.thread["fan_id"]:
                    return {"list": [], "hasMore": False}
                before, lim = one("before_id") or one("id"), int(one("limit") or 30)
                rows = [x for x in reversed(self._thread) if not before or x["id"] < int(before)]
                return {"list": rows[:lim], "hasMore": len(rows) > lim}
            if method == "GET" and (m := re.fullmatch(r"/api/of/v2/users/(\w+)/posts(/photos|/videos)?", path)):
                return {"list": self._posts(self.by_id.get(account or "") or self.top), "hasMore": False}
            if method == "GET" and (m := re.fullmatch(r"/api/of/v2/chats/(\d+)/media", path)):
                rows = [x for x in reversed(self._thread) if x["media"]]
                return {"list": rows[:40] if int(m[1]) == self.d.thread["fan_id"] and not one("last_id") and not one("offset") else [], "hasMore": False}
            return super().answer(method, path, q, account)
    return Heavy()


SCREENS = ("blank", "chat", "vault_pro", "notifications", "of_home", "of_chat", "of_vault", "of_profile")


def smaps(pid: int) -> dict[str, float]:
    got = {}
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
        k, _, v = line.partition(":")
        if k in ("Rss", "Pss", "Private_Dirty", "Private_Clean"):
            got[k] = int(v.split()[0]) / 1024
    return got


class Meter:
    def __init__(self, browser, page):
        self.browser_cdp, self.page = browser.new_browser_cdp_session(), page
        self.cdp = page.context.new_cdp_session(page)
        self.layers: list = []
        self.cdp.send("DOM.enable")
        self.cdp.on("LayerTree.layerTreeDidChange", self._layers)
        self.cdp.send("Performance.enable")
        self.js = (HERE / "probe.js").read_text().strip().rstrip(";")

    def _layers(self, e):
        if "layers" in e:
            self.layers = e["layers"]

    def memory(self) -> dict:
        self.cdp.send("HeapProfiler.collectGarbage")
        time.sleep(1.5)
        samples = []
        for _ in range(3):
            tot: dict[str, dict[str, float]] = {}
            for p in self.browser_cdp.send("SystemInfo.getProcessInfo")["processInfo"]:
                if p["type"] in ("renderer", "GPU"):
                    for k, v in smaps(p["id"]).items():
                        t = tot.setdefault(p["type"], {})
                        t[k] = t.get(k, 0) + v
            samples.append(tot)
            time.sleep(0.4)
        return {t: {k: round(statistics.median(s.get(t, {}).get(k, 0) for s in samples), 1) for k in ("Rss", "Pss", "Private_Dirty")} for t in ("renderer", "GPU")}

    def take(self, detail: bool = False, light: bool = False) -> dict:
        self.layers = []
        self.cdp.send("LayerTree.enable")
        for _ in range(10):
            self.page.evaluate("""() => new Promise((done) => { const e = document.createElement("i"); e.style.cssText = "position:fixed;width:1px;height:1px;background:red;will-change:transform";
              (document.body || document.documentElement).append(e); setTimeout(() => { e.remove(); setTimeout(done, 60); }, 60); })""")
            if self.layers:
                break
        layers = self.layers
        why = self.reasons(layers) if detail else []
        self.cdp.send("LayerTree.disable")
        self.page.wait_for_timeout(200)
        none = {"Private_Dirty": 0, "Pss": 0, "Rss": 0}
        mem, dump = ({"renderer": none, "GPU": none}, {}) if light else (self.memory(), self.dump())
        seen = self.page.evaluate(self.js)
        perf = {m["name"]: m["value"] for m in self.cdp.send("Performance.getMetrics")["metrics"]}
        dpr = seen["dpr"]
        imgs = [i for i in seen["images"] if i["kind"] == "img" and i.get("nw") and not i["svg"]]
        big, bytes_, urls, hidden = [], 0, set(), 0
        for i in imgs:
            if i["src"] not in urls:
                urls.add(i["src"])
                bytes_ += i["nw"] * i["nh"] * 4
            if not i["shown"]:
                hidden += 1
                continue
            need = i["w"] * i["h"] * dpr * dpr
            ratio = i["nw"] * i["nh"] / need if need else 0
            if ratio > 2:
                big.append({**i, "ratio": round(ratio, 2)})
        gifs = [i for i in imgs if re.search(r"\.gif", i["src"])]
        live = [v for v in seen["videos"] if v["src"] and v["ready"] >= 1]
        drawn = [x for x in layers if x.get("drawsContent")]
        out = {"mem": mem, "image_cache_mb": dump.get("Renderer", {}).get("cc/image_memory", 0), "gpu_transfer_mb": round(sum(v for k, v in dump.get("GPU Process", {}).items() if k in ("gpu/transfer_cache", "gpu/shared_images", "skia")), 1),
               "private_dirty_mb": round(mem["renderer"]["Private_Dirty"] + mem["GPU"]["Private_Dirty"], 1),
               "rss_mb": round(mem["renderer"]["Rss"] + mem["GPU"]["Rss"], 1), "pss_mb": round(mem["renderer"]["Pss"] + mem["GPU"]["Pss"], 1),
               "images": len(imgs), "decoded_mb": round(bytes_ / 1048576, 1), "over2x": len(big),
               "worst": sorted(big, key=lambda x: -x["ratio"])[:8] if detail else [],
               "undisplayed_images": hidden, "backgrounds": len([i for i in seen["images"] if i["kind"] == "bg"]),
               "videos_attached": len(live), "videos_offscreen": len([v for v in live if not v["onScreen"]]),
               "gifs": len(gifs), "gifs_offscreen": len([g for g in gifs if not g["onScreen"]]),
               "anims": len(seen["anims"]), "anims_offscreen": len([a for a in seen["anims"] if not a["onScreen"]]),
               "layers": len(layers), "layers_drawn": len(drawn),
               "layer_mb": round(sum(x["width"] * x["height"] for x in drawn) * dpr * dpr * 4 / 1048576, 1),
               "backdrop": seen["blur"], "will_change": seen["willChange"], "nodes": int(perf["Nodes"]), "heap_mb": round(perf["JSHeapUsedSize"] / 1048576, 1),
               "listeners": int(perf["JSEventListeners"]), "documents": int(perf["Documents"])}
        if detail:
            out["detail"] = {"anims": seen["anims"][:20], "videos": seen["videos"][:20], "bg": [i for i in seen["images"] if i["kind"] == "bg"][:20],
                             "gif_off": [g for g in gifs if not g["onScreen"]][:10], "imgs": imgs[:400],
                             "layers": why}
            out["dump"] = dump
        return out

    def reasons(self, layers: list) -> list[dict]:
        out = sorted(({"w": x["width"], "h": x["height"], "id": x["layerId"], "node": x.get("backendNodeId"), "draws": x.get("drawsContent")} for x in layers),
                     key=lambda x: -x["w"] * x["h"])
        for x in out[:400]:
            try:
                x["why"] = self.cdp.send("LayerTree.compositingReasons", {"layerId": x["id"]}).get("compositingReasonIds")
                if x["node"]:
                    n = self.cdp.send("DOM.describeNode", {"backendNodeId": x["node"]})["node"]
                    a = n.get("attributes", [])
                    x["el"] = n["nodeName"] + " " + str(dict(zip(a[::2], a[1::2])).get("class", ""))[:120]
            except Exception:  # noqa: BLE001
                pass
        return out

    def dump(self) -> dict:
        got: list = []
        done = threading.Event()
        self.browser_cdp.on("Tracing.dataCollected", lambda e: got.extend(e["value"]))
        self.browser_cdp.on("Tracing.tracingComplete", lambda e: done.set())
        self.browser_cdp.send("Tracing.start", {"traceConfig": {"includedCategories": ["disabled-by-default-memory-infra"], "excludedCategories": ["*"],
                                                                "memoryDumpConfig": {"triggers": []}}, "transferMode": "ReportEvents"})
        self.browser_cdp.send("Tracing.requestMemoryDump", {"levelOfDetail": "detailed"})
        self.browser_cdp.send("Tracing.end")
        end = time.time() + 30
        while not done.is_set() and time.time() < end:
            self.page.wait_for_timeout(100)
        if not done.is_set():
            raise RuntimeError("the memory dump never finished: the image cache would read 0")
        names = {e["pid"]: e["args"]["name"] for e in got if e.get("name") == "process_name"}
        out: dict[str, dict[str, float]] = {}
        for e in got:
            for k, v in ((e.get("args") or {}).get("dumps") or {}).get("allocators", {}).items():
                size = v.get("attrs", {}).get("effective_size") or v.get("attrs", {}).get("size")
                if size and k.count("/") <= 2:
                    mb = int(size["value"], 16) / 1048576
                    if mb >= 1:
                        p = out.setdefault(names.get(e["pid"], str(e["pid"])), {})
                        p[k] = round(p.get(k, 0) + mb, 1)
        return {p: dict(sorted(v.items(), key=lambda kv: -kv[1])[:40]) for p, v in out.items() if p in ("Renderer", "GPU Process")}


def worker_cmd(args, now: int) -> list[str]:
    cmd = [sys.executable, str(Path(__file__).resolve()), "work", "--now", str(now), "--settle", str(args.settle), *(f"--flag={f}" for f in args.flag), *(f"--inject={f}" for f in args.inject)]
    return [*cmd, *(["--detail"] if args.detail else []), *(["--gpu"] if args.gpu else []), *(["--pressure"] if args.pressure else []), *(["--unmatched"] if args.unmatched else []), *(["--shots", args.shots] if args.shots else [])]


def pick(only: str, profile: str, jobs: int) -> list[str]:
    sweeps = [f"sweep{i}" for i in range(4)]
    names = [x for n in (only.split(",") if only else SCREENS) for x in (sweeps if n == "sweep" else [n])]
    if bad := [n for n in names if n not in (*SCREENS, *sweeps)] + [p for p in profile.split(",") if p not in PROFILES]:
        raise SystemExit(f"unknown {', '.join(map(repr, bad))}; --only {','.join((*SCREENS, 'sweep', *sweeps))} --profile {','.join(PROFILES)}")
    if jobs < 1:
        raise SystemExit("--jobs must be >= 1")
    if jobs > 1 and not all(n in sweeps for n in names):
        raise SystemExit("--jobs > 1 is only for --only sweep: Pss splits shared Chromium and GPU driver pages over every open browser, so memory reads too low")
    return [f"{p}:{n}" for p in profile.split(",") for n in names]


def need_free(*ports: int) -> None:
    for port in ports:
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                raise SystemExit(f"port {port} is taken: the bench would measure another server") from None


def problems(runs: dict, failed: list[str]) -> list[str]:
    steps = [(p, label, r) for p, got in runs.items() for label, r in got.items()]
    return [f"no result from {j}" for j in failed] + [f"{p} {label}: {r['error']}" for p, label, r in steps if "error" in r] + ([] if steps else ["nothing ran"])


class NotUp(SystemExit):
    pass


def on_term(*_) -> None:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise SystemExit(143)


def run(args) -> None:
    jobs = pick(args.only, args.profile, args.jobs)
    commit = head()
    if (built := BUILT.read_text() if BUILT.exists() else "no commit") != commit:
        raise SystemExit(f"the build in app/{DIST} is of {built}, HEAD is {commit}: run `bench.py build` first")
    need_free(args.port, args.port + 1)
    signal.signal(signal.SIGTERM, on_term)
    tmp = Path(tempfile.mkdtemp(prefix="media-memory-", dir=args.tmp))
    app_port = args.port + 1
    env = env_base(tmp, args.port, app_port)
    os.environ.update({k: env[k] for k in ("DEMO_SHOTS_ROOT", "DEMO_SHOTS_TMP", "DEMO_SHOTS_APP", "DEMO_SHOTS_RELAY")})
    app = env["DEMO_SHOTS_APP"]
    procs, live = [], []
    out: dict = {"commit": commit[:10], "runs": {}}
    try:
        procs.append(subprocess.Popen([sys.executable, str(SHOTS / "relay_guarded.py")], env=env, stdout=open(tmp / "relay.log", "w"), stderr=subprocess.STDOUT))
        procs.append(subprocess.Popen(["node", "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", str(app_port)], cwd=ROOT / "app",
                                      env={**env, "NODE_ENV": "production", "NODE_OPTIONS": f"--require {SHOTS}/fetch-guard.cjs"},
                                      stdout=open(tmp / "next.log", "w"), stderr=subprocess.STDOUT))
        for url in (f"{env['DEMO_SHOTS_RELAY']}/livez", f"{app}/login"):
            for _ in range(240):
                if dead := [p.args[1] for p in procs if p.poll() is not None]:
                    raise NotUp(f"{dead[0]} stopped before {url} answered; logs in {tmp}")
                try:
                    urllib.request.urlopen(url, timeout=5).read()
                    break
                except Exception:  # noqa: BLE001
                    time.sleep(0.5)
            else:
                raise NotUp(f"{url} never answered; logs in {tmp}")
        now = int(time.time())
        subprocess.run([*worker_cmd(args, now), "--job", "seed"], env=env, check=True)
        waiting, failed = [*jobs], []
        while waiting or live:
            while waiting and len(live) < args.jobs:
                j = waiting.pop(0)
                live.append((j, subprocess.Popen([*worker_cmd(args, now), "--job", j], env=env)))
            time.sleep(0.2)
            for j, p in [x for x in live if x[1].poll() is not None]:
                live.remove((j, p))
                f = tmp / f"{j.replace(':', '-')}.json"
                if f.exists():
                    out["runs"].setdefault(j.split(":")[0], {}).update(json.loads(f.read_text()))
                else:
                    failed.append(j)
        if args.out:
            Path(args.out).write_text(json.dumps(out, indent=1))
        if bad := problems(out["runs"], failed):
            print(*(f"!! {b}" for b in bad), sep="\n", flush=True)
            raise SystemExit(1)
    except NotUp:
        args.keep = True
        raise
    finally:
        procs = [p for _, p in live] + procs
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(15)
            except subprocess.TimeoutExpired:
                p.kill()
        if not args.keep:
            shutil.rmtree(tmp, ignore_errors=True)


def work(args) -> None:
    from playwright.sync_api import sync_playwright
    tmp, app = Path(os.environ["DEMO_SHOTS_TMP"]), os.environ["DEMO_SHOTS_APP"]
    sys.path.insert(0, str(SHOTS))
    import capture
    import dataset
    import fixtures
    d = dataset.build(datetime.fromtimestamp(args.now, timezone.utc))
    with sync_playwright() as pw:
        if args.job == "seed":
            browser = pw.chromium.launch(channel="chromium")
            boot = browser.new_context()
            r = boot.request.post(f"{app}/auth/register", data={"username": dataset.OWNER_USERNAME, "password": capture.PASSWORD})
            assert r.ok, r.text()
            capture.seed(d, db=tmp / "relay.db", sessions=tmp / "sessions", user_id=r.json()["user_id"], api=capture.Api(boot.request, app))
            boot.storage_state(path=tmp / "state.json")
            browser.close()
            return
        profile, name = args.job.split(":")
        fx, pics, got = heavy_fixtures(dataset, fixtures, d), Pictures(tmp / "pictures"), {}

        class Router(capture.Router):
            def handle(self, route, request):
                u = urlsplit(request.url)
                q = parse_qs(u.query)
                if u.hostname and u.hostname.endswith("giphy.com"):
                    return route.fulfill(status=200, body=pics.giphy(1, 200 if "200w" in u.path else 480), content_type="image/gif")
                src = (q.get("u") or [""])[0] if u.path == "/img" else request.url if u.hostname == capture.ASSET_HOST else ""
                if src.split("?")[0].endswith(".jpg"):
                    body, ct = pics.answer(urlsplit(unquote(src)).path, q if u.path == "/img" else {})
                    return route.fulfill(status=200, body=body, content_type=ct, headers={"Cache-Control": "private, max-age=3600"})
                return super().handle(route, request)

        browser = pw.chromium.launch(channel="chromium", args=[*capture.LAUNCH_ARGS, *(GPU_FLAGS if args.gpu else []), *args.flag])
        if args.gpu:
            gpu = browser.new_browser_cdp_session().send("SystemInfo.getInfo")["gpu"]
            print("gpu:", (gpu.get("auxAttributes") or {}).get("glRenderer"), gpu["featureStatus"].get("rasterization"), flush=True)
        router = Router(fx)
        ctx = browser.new_context(storage_state=tmp / "state.json", service_workers="block", timezone_id="UTC", locale="en-US", **PROFILES[profile])
        ctx.add_init_script("try{localStorage.setItem('vaultProOnboarding', JSON.stringify({batchUploadEntry:'1',uploadPageStep:'1'}))}catch(e){}")
        ctx.route("**/*", router.handle)
        ctx.route_web_socket("**/*", router.ws)
        for f in args.inject:
            ctx.add_init_script(path=f)
        page = ctx.new_page()
        errs: list[str] = []
        page.on("pageerror", lambda e: errs.append(str(e)[:200]))
        meter = Meter(browser, page)
        for label, step in screens(d)[name]:
            try:
                step(page, app)
            except Exception as e:  # noqa: BLE001
                print(f"!! {profile} {name}/{label}: {str(e)[:400]}", flush=True)
                if args.shots:
                    page.screenshot(path=f"{args.shots}/{profile}-{label}-FAIL.png")
                got[label] = {"error": str(e)[:200]}
                break
            light = label.startswith("/")
            page.wait_for_timeout(2500 if light else args.settle)
            if args.pressure and not light:
                meter.cdp.send("Memory.simulatePressureNotification", {"level": "critical"})
                page.wait_for_timeout(1000)
            r = got[label] = meter.take(args.detail, light)
            if args.shots:
                page.screenshot(path=f"{args.shots}/{profile}-{label}.png")
            print(f"{profile:9} {label:{34 if light else 20}} pss {r['pss_mb']:6.1f} dirty {r['private_dirty_mb']:6.1f} rss {r['rss_mb']:5.0f} cache {r['image_cache_mb']:6.1f} | img {r['images']:4} dom {r['decoded_mb']:6.1f} "
                  f">2x {r['over2x']:3} undisp {r['undisplayed_images']:3} | vid {r['videos_attached']}/{r['videos_offscreen']} gif {r['gifs']}/{r['gifs_offscreen']} anim {r['anims']}/{r['anims_offscreen']} | "
                  f"lay {r['layers_drawn']}/{r['layers']} {r['layer_mb']:.0f}MB bd {r['backdrop']} wc {r['will_change']} | nodes {r['nodes']} heap {r['heap_mb']}", flush=True)
            if light:
                for (where, nw, w), n in Counter((i["where"].split(" < ")[0], i["nw"], round(i["w"])) for i in r["worst"]).items():
                    print(f"      >2x {n}: {nw}px drawn {w} css px  {where}", flush=True)
        if errs:
            got[label].setdefault("error", f"page error: {errs[0]}")
        if errs or router.offhost:
            print("  errors:", errs[:3], sorted(set(router.offhost))[:5], flush=True)
        if args.unmatched and router.unmatched:
            print("  unmatched:", sorted({x.split("?")[0] for x in router.unmatched}), flush=True)
        browser.close()
        (tmp / f"{profile}-{name}.json").write_text(json.dumps(got))


SWEEP = """/creators /creators/leaks /creators/logins /creators/proxy /employees /employees/shifts /messages-pro /group /full-ai-chatter /ai-rules
/analytics/creator-reports /analytics/fan-reports /analytics/message-dashboard /analytics/sales-records /analytics/employee-reports /growth/auto-follow /growth/auto-funnel /growth/auto-mass
/growth/auto-post /growth/auto-reply /growth/auto-story /growth/bio-pages /growth/free-trial-links /growth/get-to-know-fans /growth/profile-promotion /growth/redirect-links
/growth/scripts /growth/smart-lists /growth/smart-messages /growth/tracking-links /settings/account /settings/roles /settings/preferences /share-for-share/discover /share-for-share/settings
/of-manager/collections /of-manager/collections/user-lists /of-manager/messages /of-manager/notifications /of-manager/new-post /of-manager/queue /of-manager/release-forms /of-manager/settings /of-manager/statements
/of-manager/statistics /of-manager/streaming /of-manager/bank""".split()


def screens(d) -> dict[str, list]:
    acct, fan = d.thread["account_id"], d.thread["fan_id"]

    def go(path, wait):
        def step(page, app):
            r = page.goto(app + path, wait_until="domcontentloaded", timeout=90_000)
            if r and r.status >= 400:
                raise RuntimeError(f"HTTP {r.status} on {path}")
            wait(page)
            if urlsplit(page.url).path == "/login":
                raise RuntimeError(f"{path} landed on /login")
        return step

    def blank(page, app):
        page.goto("about:blank")

    def bubbles(page):
        page.locator("[data-msg-id]").first.wait_for(timeout=60_000)

    def open_chat(page):
        bubbles(page)
        page.get_by_text(f"message {THREAD_MSGS - 1} about", exact=False).last.wait_for(timeout=30_000)
        latest = page.get_by_role("button", name="Latest")
        if latest.count():
            latest.first.click()

    def scroll_up(page, app):
        for _ in range(14):
            page.evaluate("""() => { const el = document.querySelector('[data-msg-id]');
              let s = el; while (s && !(s.scrollHeight > s.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(s).overflowY))) s = s.parentElement;
              if (s) s.scrollTop = 0; }""")
            page.wait_for_timeout(450)

    def picker(page, app):
        page.get_by_role("button", name="Vault", exact=True).first.click()
        page.locator("[role=dialog] img, [aria-label='Vault picker'] img").first.wait_for(timeout=30_000)

    def scroll_grid(page, app):
        last = -1
        for _ in range(60):
            n = page.evaluate("""() => { const root = document.querySelector("[aria-label='Vault picker']") || document.querySelector("main"); const img = [...root.querySelectorAll("img")].at(-1); if (!img) return 0;
              let s = img; while (s && !(s.scrollHeight > s.clientHeight + 80 && /auto|scroll/.test(getComputedStyle(s).overflowY))) s = s.parentElement;
              s = s || document.scrollingElement; s.scrollTop = s.scrollHeight; return s.scrollHeight; }""")
            page.wait_for_timeout(500)
            if n == last:
                break
            last = n

    def frame_ready(page):
        for _ in range(120):
            f = [x for x in page.frames if "/of-mirror/pages/" in x.url]
            if f and f[0].evaluate("document.readyState") == "complete":
                page.wait_for_timeout(2500)
                return
            page.wait_for_timeout(250)
        raise RuntimeError(f"no mirror frame at {page.url}")

    def frame_scroll(page, app):
        f = next(x for x in page.frames if "/of-mirror/pages/" in x.url)
        for _ in range(12):
            f.evaluate("""() => { for (const s of [document.scrollingElement, ...document.querySelectorAll('*')])
              if (s && s.scrollHeight > s.clientHeight + 200 && (s === document.scrollingElement || /auto|scroll/.test(getComputedStyle(s).overflowY))) s.scrollTop += 900; }""")
            page.wait_for_timeout(350)

    def hide(page, app):
        page.evaluate("""() => { for (const [k, v] of [["hidden", true], ["visibilityState", "hidden"]]) Object.defineProperty(document, k, { configurable: true, get: () => v });
          document.dispatchEvent(new Event("visibilitychange")); }""")

    sweep = {f"sweep{i}": [(p, go(p, lambda page: page.wait_for_timeout(1500))) for p in SWEEP[i::4]] for i in range(4)}
    rows = lambda page: page.locator("main img").first.wait_for(timeout=60_000)  # noqa: E731
    return {
        "blank": [("blank", blank)],
        "chat": [("chat", go(f"/messages-pro/{acct}/{fan}", open_chat)), ("chat_history", scroll_up), ("vault_picker", picker), ("vault_picker_deep", scroll_grid), ("vault_picker_hidden_tab", hide)],
        "vault_pro": [("vault_pro", go("/growth/vault-pro", rows)), ("vault_pro_deep", scroll_grid)],
        "notifications": [("notifications", go("/notifications", lambda p: p.wait_for_timeout(3000)))],
        "of_home": [("of_home", go("/of-manager/home", frame_ready)), ("of_home_scrolled", frame_scroll)],
        "of_chat": [("of_chat", go(f"/of-manager/messages/chat?chat={fan}", frame_ready))],
        "of_vault": [("of_vault", go("/of-manager/vault", frame_ready)), ("of_vault_scrolled", frame_scroll)],
        "of_profile": [("of_profile", go("/of-manager/profile", frame_ready)), ("of_profile_scrolled", frame_scroll)],
        **sweep,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    r = sub.add_parser("run")
    w = sub.add_parser("work", help="one browser; run starts these")
    w.add_argument("--job", required=True)
    w.add_argument("--now", type=int, required=True)
    for p in (b, r):
        p.add_argument("--port", type=int, default=28797, help="relay port, baked into the build; the app uses port + 1")
    r.add_argument("--profile", default="desktop,phone")
    r.add_argument("--only", default="")
    r.add_argument("--out")
    r.add_argument("--jobs", type=int, default=1, help="browsers at once; more than 1 only with --only sweep, which reads no memory (Pss is split between open browsers)")
    for p in (r, w):
        p.add_argument("--settle", type=int, default=3000)
        p.add_argument("--pressure", action="store_true", help="signal memory pressure before each reading: what is left is what the page really holds")
        p.add_argument("--inject", action="append", default=[], help="script file run in every page and frame first, to try an idea without a rebuild")
        p.add_argument("--detail", action="store_true", help="worst images, layer reasons and a memory-infra dump per step")
        p.add_argument("--shots")
        p.add_argument("--unmatched", action="store_true")
        p.add_argument("--gpu", action="store_true", help="raster on the machine's GPU, as on a chatter's laptop (default: software)")
        p.add_argument("--flag", action="append", default=[], help="extra Chromium flag")
    r.add_argument("--keep", action="store_true")
    r.add_argument("--tmp")
    args = ap.parse_args()
    {"build": build, "run": run, "work": work}[args.cmd](args)


if __name__ == "__main__":
    main()
