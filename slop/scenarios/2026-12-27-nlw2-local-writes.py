from __future__ import annotations

import asyncio
import importlib
import json
import re
import time
from collections import defaultdict

from playwright.async_api import async_playwright

from slop.actors import fan_dm
from slop.actors.ui import LAUNCH_ARGS, track
from slop.lib.wan import WanEdge
from slop.seed import agency, chat_media

_nbr = importlib.import_module("slop.scenarios.2026-12-10-nbr-wire-bench")
_sc = _nbr._sc

UI = True
APP_MODE = "prod"
OF_WIRE = True
RELAY_ENV = {"VAPID_SUBJECT": "mailto:slop@example.test"}

IDLE_S = 65
GROUP_IDLE_S = 20
WARM_GAP_S = 61
WARM_SWITCHES = 3
BUDGET_S = 1200
HOT = ("type", "submit", "blur")
TIMEOUT = 60_000

PAGE_JS = r"""() => {
  if (window.__nlw2) return;
  window.__nlw2 = true;
  const str = JSON.stringify, now = () => performance.now();
  let busy = false;
  const rec = (store, op, key, bytes, ms, extra) => {
    if (busy) return;
    busy = true;
    try {
      const write = op !== 'get' && op !== 'wait';
      const stack = write ? (new Error().stack || '').split('\n').slice(3, 7).map((l) => l.trim().replace(/^at /, '').replace(/https?:\/\/[^/]+/, '')).join(' < ') : '';
      window.__nlw2rec(str({ store, op, key: String(key).slice(0, 140), bytes, ms, at: Date.now(), path: location.pathname, ev: (window.event && window.event.type) || '', stack, ...extra }));
    } catch {} finally { busy = false; }
  };
  const sizeOf = (v) => {
    if (v == null) return 0;
    if (typeof v === 'string') return v.length;
    if (v.byteLength !== undefined) return v.byteLength;
    if (v instanceof Blob) return v.size;
    try { return (str(v) || '').length; } catch { return 0; }
  };
  const seen = {};
  const partsOf = (v) => {
    if (typeof v !== 'string' || !v.includes('"queryHash"')) return undefined;
    try {
      const c = JSON.parse(v), out = {};
      for (const q of c.clientState ? c.clientState.queries : [c]) {
        const data = str(q.state.data);
        out[q.queryHash.slice(0, 80)] = [str(q).length, data === seen[q.queryHash] ? 'same' : 'changed'];
        seen[q.queryHash] = data;
      }
      return out;
    } catch { return undefined; }
  };
  const kind = (s) => (s === window.localStorage ? 'local' : 'session');
  const S = Storage.prototype;
  for (const op of ['getItem', 'setItem', 'removeItem']) {
    const orig = S[op];
    S[op] = function (k, v) {
      const t = now();
      const out = orig.apply(this, arguments);
      const ms = now() - t;
      const bytes = op === 'setItem' ? String(k).length + String(v).length : op === 'getItem' ? (out || '').length : 0;
      rec(kind(this), op.replace('Item', ''), k, bytes, ms);
      return out;
    };
  }
  const O = IDBObjectStore.prototype;
  for (const op of ['put', 'add', 'delete', 'clear']) {
    const orig = O[op];
    O[op] = function (v) {
      const t = now();
      const out = orig.apply(this, arguments);
      const ms = now() - t;
      rec('idb', op, this.transaction.db.name + '/' + this.name, op === 'put' || op === 'add' ? sizeOf(v) : 0, ms, { parts: partsOf(v) });
      return out;
    };
  }
  const bcPost = BroadcastChannel.prototype.postMessage;
  BroadcastChannel.prototype.postMessage = function (m) {
    const t = now();
    const out = bcPost.apply(this, arguments);
    rec('channel', 'post', this.name.replace(/:.*/, '') + '/' + ((m && (m.type || m.t || m.kind)) || ''), sizeOf(m), now() - t);
    return out;
  };
  if (navigator.locks) {
    const req = LockManager.prototype.request;
    LockManager.prototype.request = function (name, a, b) {
      const t = now(), cb = b || a, opts = b ? a : {};
      const wrapped = (lock) => { rec('lock', 'wait', name, 0, now() - t, { got: !!lock }); return cb(lock); };
      return req.call(this, name, opts, wrapped);
    };
  }
  JSON.stringify = function (v) {
    const t = now();
    const out = str.apply(JSON, arguments);
    const ms = now() - t;
    if (out && out.length > 10240) rec('serialize', 'stringify', out.slice(0, 60).replace(/\d/g, '#'), out.length, ms);
    return out;
  };
  if (window.structuredClone) {
    const sc = window.structuredClone;
    window.structuredClone = function (v) {
      const t = now();
      const out = sc.apply(window, arguments);
      const ms = now() - t;
      const n = sizeOf(v);
      if (n > 10240) rec('serialize', 'clone', '', n, ms);
      return out;
    };
  }
  window.__nlw2vis = (state) => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state });
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => state === 'hidden' });
    if (state === 'hidden') window.dispatchEvent(new Event('blur'));
    document.dispatchEvent(new Event('visibilitychange', { bubbles: true }));
    if (state === 'visible') window.dispatchEvent(new Event('focus'));
  };
}"""

SW_JS = r"""() => {
  if (self.__nlw2) return;
  self.__nlw2 = [];
  const put = Cache.prototype.put;
  Cache.prototype.put = async function (req, res) {
    const copy = res.clone();
    const t = performance.now();
    const out = await put.apply(this, arguments);
    const buf = await copy.arrayBuffer();
    const h = [...new Uint8Array(await crypto.subtle.digest('SHA-1', buf))].map((b) => b.toString(16).padStart(2, '0')).join('');
    self.__nlw2.push({ store: 'swcache', op: 'put', key: String(req.url || req), hash: h, bytes: buf.byteLength,
      ms: 0, at: Date.now(), took: performance.now() - t, path: '', ev: '', stack: '' });
    return out;
  };
}"""

SAVED_JS = r"""() => new Promise((resolve) => {
  const req = indexedDB.open('chatterly-rq', 1);
  req.onerror = () => resolve(null);
  req.onsuccess = () => {
    const got = req.result.transaction('snapshot').objectStore('snapshot').get('cache');
    got.onerror = () => resolve(null);
    got.onsuccess = () => {
      req.result.close();
      resolve(got.result ? { at: JSON.parse(got.result).timestamp, bytes: got.result.length } : null);
    };
  };
})"""

_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f-]{20,}|\d{4,}|[0-9a-f]{24,}")


class Recorder:
    def __init__(self, session: str):
        self.session = session
        self.recs: list[dict] = []
        self.marks: list[tuple[float, str]] = []
        self.workers: list = []

    def phase(self, name: str) -> None:
        self.marks.append((time.time() * 1000, name))

    def on_rec(self, _source, raw: str) -> None:
        self.recs.append(json.loads(raw))

    async def count_save_lost_at_pagehide(self, page) -> None:
        saved = await page.evaluate(SAVED_JS)
        last = max((r["at"] for r in self.recs if r["key"] == "chatterly-rq/snapshot" and r["op"] == "put"), default=0)
        if saved and saved["at"] > last:
            self.recs.append({"store": "idb", "op": "put", "key": "chatterly-rq/snapshot", "bytes": saved["bytes"],
                              "ms": 0, "at": saved["at"], "path": "", "ev": "pagehide", "stack": ""})

    async def patch_worker(self, worker) -> None:
        self.workers.append(worker)
        await worker.evaluate(SW_JS)

    async def finish(self) -> list[dict]:
        for w in self.workers:
            try:
                self.recs.extend(await w.evaluate("() => self.__nlw2.splice(0)"))
            except Exception:
                pass
        for r in self.recs:
            r["session"] = self.session
            r["phase"] = next((n for at, n in reversed(self.marks) if r["at"] >= at), "boot")
            r["item"] = "image" if r["store"] == "swcache" else _ID.sub("#", r["key"])
        return self.recs


async def _hide_show(page, hidden_s: float = 0.4) -> None:
    await page.evaluate("() => window.__nlw2vis('hidden')")
    await asyncio.sleep(hidden_s)
    await page.evaluate("() => window.__nlw2vis('visible')")
    await asyncio.sleep(0.8)


async def _session(ctx, browser, edge, *, session: str, targets: dict, by_creator: dict, users: dict, fix: dict,
                   live_urls: tuple[str, str], base: int) -> dict:
    phone = session == "phone"
    kw = ({"viewport": {"width": 390, "height": 844}, "has_touch": True, "is_mobile": True,
           "user_agent": _nbr.IPHONE_UA} if phone else {"viewport": {"width": 1600, "height": 1000}})
    bctx = await browser.new_context(service_workers="allow", **kw)
    track(ctx, bctx)
    await bctx.add_cookies([{"name": c.name, "value": c.value, "url": edge.url, "expires": time.time() + 86400}
                            for c in ctx.owner.c.cookies.jar])
    rec = Recorder(session)
    await bctx.expose_binding("__nlw2rec", rec.on_rec)
    errors: list[str] = []
    ok: dict[str, bool] = {}
    fake = ctx.of_wire
    seq = 0

    page = await bctx.new_page()
    async with bctx.expect_event("serviceworker") as worker_info:
        await page.goto(edge.url + "/sw-images.js", wait_until="load", timeout=TIMEOUT)
        await page.evaluate("async () => { await navigator.serviceWorker.register('/sw-images.js', {scope: '/'}); "
                            "await navigator.serviceWorker.ready; }")
    await rec.patch_worker(await worker_info.value)
    bctx.on("serviceworker", lambda w: asyncio.ensure_future(rec.patch_worker(w)))
    await bctx.add_init_script(f"({PAGE_JS})()")
    page.on("pageerror", lambda e: errors.append(str(e)[:200]))

    async def live(target: dict, fan: int, text: str, media: bool, shown_on=None) -> None:
        nonlocal seq
        mid = base + seq
        seq += 1
        fr = _nbr._realistic_ws_frame(mid, users[fan], text, fix, with_media=media, media_urls=live_urls)
        with fake.lock:
            fake.messages[target["account_id"]].setdefault(fan, []).insert(0, fr["api2_chat_message"])
            fake.head_chat(target["account_id"], fan, fr["api2_chat_message"])
        (await fan_dm.inject(ctx.owner, target["account_id"], fr)).raise_for_status()
        if shown_on:
            await shown_on.locator(f'[data-msg-id="{mid}"]').first.wait_for(timeout=TIMEOUT)
        await asyncio.sleep(0.25)

    async def open_chat(t: dict) -> None:
        if phone and await page.locator("[data-composer-area]").count():
            await page.locator('button[aria-label*="Back"], button:has-text("Back")').first.click()
        row = page.locator("[data-chat-row]").filter(has=page.get_by_text(f"@{t['username']}", exact=True)).first
        await row.wait_for(timeout=TIMEOUT)
        await row.click()
        await page.locator(f'[data-msg-id="{t["newest"]}"]').first.wait_for(timeout=TIMEOUT)
        await asyncio.sleep(1.5)

    a, b = targets["c0_unread"], targets["c0_read"]
    box = page.locator("[data-composer-area] textarea").first
    try:
        rec.phase("boot")
        await page.goto(edge.url + "/messages-pro", wait_until="commit", timeout=TIMEOUT)
        await page.locator("[data-chat-row]").first.wait_for(timeout=TIMEOUT)
        await asyncio.sleep(4)

        rec.phase("open")
        await open_chat(a)
        ok["open"] = True

        await box.click()
        sent = f"nlw2 send {session}"
        rec.phase("type")
        await page.keyboard.type(sent, delay=40)
        await asyncio.sleep(0.6)
        rec.phase("submit")
        await page.keyboard.press("Enter")
        await page.locator("[data-msg-id]", has_text=sent).first.wait_for(timeout=TIMEOUT)
        await asyncio.sleep(1.5)
        ok["send"] = True

        rec.phase("live")
        (await fan_dm.inject(ctx.owner, a["account_id"], fan_dm.typing_frame(users[a["fan"]]))).raise_for_status()
        await live(a, a["fan"], "nlw2 in one", False, page)
        await live(a, a["fan"], "nlw2 in two", True, page)
        for k in range(4):
            await live(a, by_creator[a["account_id"]][10 + k]["id"], f"nlw2 other {k}", k == 1)
        await asyncio.sleep(1.5)
        ok["live"] = True

        rec.phase("vault")
        await page.locator("[data-composer-area]").get_by_role("button", name="Vault", exact=True).click()
        await page.locator("[role=dialog] [data-tile-id]").first.wait_for(timeout=TIMEOUT)
        await asyncio.sleep(2)
        await page.keyboard.press("Escape")
        await asyncio.sleep(0.5)
        ok["vault"] = True

        draft = f"nlw2 unsent draft {session}"
        await box.click()
        rec.phase("type")
        await page.keyboard.type(draft, delay=40)
        await asyncio.sleep(0.6)
        rec.phase("switch")
        await open_chat(b)
        ok["switch"] = True

        rec.phase("blur")
        for _ in range(3):
            await _hide_show(page)

        rec.phase("idle")
        await asyncio.sleep(ctx.param("idle_s", IDLE_S))

        rec.phase("live")
        await live(b, b["fan"], "nlw2 after idle", False, page)
        await asyncio.sleep(1)
        rec.phase("blur")
        for _ in range(3):
            await _hide_show(page)

        if not phone:
            rec.phase("popout")
            pop = await bctx.new_page()
            pop.on("pageerror", lambda e: errors.append("pop " + str(e)[:200]))
            await pop.goto(f"{edge.url}/messages-pro/{b['account_id']}/{b['fan']}", wait_until="commit",
                           timeout=TIMEOUT)
            await pop.locator(f'[data-msg-id="{b["newest"]}"]').first.wait_for(timeout=TIMEOUT)
            await asyncio.sleep(2)
            await live(b, b["fan"], "nlw2 two tabs", False, pop)
            await asyncio.sleep(1)
            rec.phase("popout-idle")
            await asyncio.sleep(ctx.param("group_idle_s", GROUP_IDLE_S))
            rec.phase("popout")
            await pop.close(run_before_unload=False)
            ok["popout"] = True

            rec.phase("group")
            grp = await bctx.new_page()
            grp.on("pageerror", lambda e: errors.append("group " + str(e)[:200]))
            await grp.goto(f"{edge.url}/group?slots={a['account_id']}:{a['fan']},{b['account_id']}:{b['fan']}",
                           wait_until="commit", timeout=TIMEOUT)
            await grp.get_by_text("nlw2 two tabs").first.wait_for(timeout=TIMEOUT)
            await asyncio.sleep(3)
            rec.phase("group-idle")
            await asyncio.sleep(ctx.param("group_idle_s", GROUP_IDLE_S))
            rec.phase("group")
            await grp.close(run_before_unload=False)
            ok["group"] = True

        rec.phase("reload")
        await page.reload(wait_until="commit", timeout=TIMEOUT)
        await page.locator("[data-chat-row], [data-composer-area]").first.wait_for(timeout=TIMEOUT)
        await asyncio.sleep(4)
        await open_chat(a)
        ok["draft survives reload"] = await box.input_value() == draft
        await rec.count_save_lost_at_pagehide(page)
        rec.phase("warm")
        for k in range(WARM_SWITCHES):
            await asyncio.sleep(ctx.param("warm_gap_s", WARM_GAP_S))
            await live(a, a["fan"], f"nlw2 warm {k}", False, page)
            await _hide_show(page)
        rec.phase("close")
        await page.goto("about:blank")
        await asyncio.sleep(0.5)
    except Exception:
        for n, p in enumerate(bctx.pages):
            await p.screenshot(path=str(ctx.out / f"fail-{session}-{n}.png"))
        raise
    finally:
        recs = await rec.finish()
        (ctx.out / f"raw-{session}.json").write_text(json.dumps(recs))
        await bctx.close()
    return {"session": session, "recs": recs, "errors": errors, "ok": ok}


WRITES = {"set", "put", "add", "post"}


def _is_write(r: dict) -> bool:
    return r["op"] in WRITES


def _summarize(recs: list[dict]) -> dict:
    items: dict[tuple, dict] = {}
    for r in recs:
        i = items.setdefault((r["store"], r["op"], r["item"]),
                             {"n": 0, "bytes": 0, "ms": 0.0, "max_ms": 0.0, "phases": defaultdict(lambda: [0, 0]),
                              "stack": r["stack"], "same": 0, "seen": set()})
        i["n"] += 1
        i["bytes"] += r["bytes"]
        i["ms"] += r["ms"]
        i["max_ms"] = max(i["max_ms"], r["ms"])
        i["phases"][r["phase"]][0] += 1
        i["phases"][r["phase"]][1] += r["bytes"]
        if r["store"] == "swcache":
            i["same"] += r["hash"] in i["seen"]
            i["seen"].add(r["hash"])
    table = [{"store": k[0], "op": k[1], "item": k[2], **{x: v[x] for x in ("n", "bytes", "same", "stack")},
              "ms": round(v["ms"], 2), "max_ms": round(v["max_ms"], 2), "phases": dict(v["phases"])}
             for k, v in items.items()]
    writes = [r for r in recs if _is_write(r)]
    sync_hot = [r for r in recs if r["phase"] in HOT and r["store"] in ("local", "session")]
    by_store: dict[str, list] = defaultdict(lambda: [0, 0])
    for r in writes:
        by_store[r["store"]][0] += 1
        by_store[r["store"]][1] += r["bytes"]
    slow = [r for r in recs if r["phase"] in HOT and r["ms"] > 5]
    idle = [r for r in writes if "idle" in r["phase"]]
    disk = [r for r in writes if r["store"] in ("local", "session", "idb")]
    warm = [r for r in disk if r["phase"] == "warm"]
    return {
        "write_bytes": sum(r["bytes"] for r in writes), "write_calls": len(writes),
        "disk_bytes_no_images": sum(r["bytes"] for r in disk),
        "warm_disk": {"bytes": sum(r["bytes"] for r in warm), "calls": len(warm)},
        "snapshots": [{"session": r["session"], "phase": r["phase"], "bytes": r["bytes"], "parts": r["parts"]}
                      for r in writes if r.get("parts")],
        "write_bytes_no_images": sum(r["bytes"] for r in writes if r["store"] != "swcache"),
        "idle_bytes": {p: sum(r["bytes"] for r in idle if r["phase"] == p) for p in ("idle", "popout-idle", "group-idle")},
        "idle_calls": {p: sum(r["phase"] == p for r in idle) for p in ("idle", "popout-idle", "group-idle")},
        "hot_sync_calls": {p: sum(r["phase"] == p for r in sync_hot) for p in HOT},
        "hot_over_5ms": [{k: r[k] for k in ("store", "op", "item", "ms", "phase", "session")} for r in slow],
        "by_store": {k: {"calls": v[0], "bytes": v[1]} for k, v in sorted(by_store.items())},
        "table": sorted(table, key=lambda x: (x["op"] in ("get", "wait"), -x["bytes"], -x["n"])),
    }


def _board(s: dict) -> str:
    out = [f"WRITES {s['write_bytes']:,} B in {s['write_calls']} calls ({s['write_bytes_no_images']:,} B without images)",
           f"DISK {s['disk_bytes_no_images']:,} B (localStorage + sessionStorage + IndexedDB)",
           f"WARM {s['warm_disk']['bytes']:,} B in {s['warm_disk']['calls']} disk calls "
           f"({WARM_SWITCHES} tab switches {WARM_GAP_S} s apart after a reload)",
           f"IDLE bytes {s['idle_bytes']} calls {s['idle_calls']}",
           f"HOT sync storage calls {s['hot_sync_calls']} | over 5 ms: {s['hot_over_5ms']}",
           "BY STORE " + json.dumps(s["by_store"]), ""]
    for r in s["table"]:
        ph = " ".join(f"{p}:{n}/{b}" for p, (n, b) in r["phases"].items())
        out.append(f"{r['store']:9s} {r['op']:9s} n={r['n']:4d} {r['bytes']:9,} B {r['ms']:7.2f} ms (max {r['max_ms']:.2f}) "
                   f"same={r['same']} {r['item'][:70]} | {ph}")
    out += [f"SNAPSHOT {x['session']} {x['phase']} {x['bytes']:,} B {json.dumps(x['parts'])}" for x in s["snapshots"]]
    return "\n".join(out)


async def run(ctx) -> None:
    await agency.seed(ctx.world)
    fix = _nbr._load_fixtures()
    cs, by_creator, _chats, _msgs, users, _profiles, assets, targets = _nbr._build_world(ctx, fix)
    exp = int(ctx.world.now.timestamp()) + 6 * 3600
    live_urls = (_nbr._signed_asset(assets, chat_media.SIGNED_HOSTS[0], "/files/live/dm_photo_300x300.jpg", exp, 9_000),
                 _nbr._signed_asset(assets, chat_media.SIGNED_HOSTS[0], "/files/live/dm_photo_full.jpg", exp, 65_000))
    edge = await asyncio.to_thread(WanEdge, ctx.stack, 0)
    res: list[dict] = []
    try:
        async with asyncio.timeout(ctx.param("budget_s", BUDGET_S)), async_playwright() as pw:
            browser = await pw.chromium.launch(args=[*LAUNCH_ARGS, *edge.chrome_args])
            try:
                await _sc._warm_up(ctx, browser, edge, TIMEOUT)
                for n, session in enumerate(("desktop", "phone")):
                    await _sc._cold_relay(ctx, assets)
                    res.append(await _session(ctx, browser, edge, session=session, targets=targets,
                                              by_creator=by_creator, users=users, fix=fix, live_urls=live_urls,
                                              base=fan_dm.INJECT_ID_BASE + 100 * (n + 1)))
            finally:
                await browser.close()
    finally:
        edge.close()

    recs = [r for s in res for r in s["recs"]]
    out = {"all": _summarize(recs), **{s["session"]: _summarize(s["recs"]) for s in res}}
    board = "\n\n".join(f"=== {k} ===\n{_board(v)}" for k, v in out.items())
    (ctx.out / "local_writes.json").write_text(json.dumps(out, indent=1))
    (ctx.out / "local_writes_raw.json").write_text(json.dumps(recs))
    (ctx.out / "scoreboard.txt").write_text(board + "\n")

    with ctx.of_wire.lock:
        sends = [x for x in ctx.of_wire.sends.get(cs[0]["id"], ()) if "nlw2 send" in str(x.get("text") or "")]
    ctx.check("each session sent its message exactly once", len(sends) == 2, count=len(sends))
    ctx.check("every step rendered, draft survives reload", all(all(s["ok"].values()) for s in res),
              steps={s["session"]: s["ok"] for s in res})
    ctx.check("no page errors", not any(s["errors"] for s in res), errors=[e for s in res for e in s["errors"]][:5])
    ctx.metric("local_writes", {k: {x: y for x, y in v.items() if x != "table"} for k, v in out.items()})
    ctx.note(board.split("\n\n=== desktop")[0])
