from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

from slop.lib.journey import seed_world

MSG_BASE = 50_000_000
MSG_STRIDE = 100
SPEND_BASE_CENTS = 90_000
UNREAD_EVERY = 5
UNCAPPED = ("fan-chat-media", "vault-history", "of-user", "fan", "fan-spend", "chats")
ROW_WAIT_MS = 10_000
VISIT_WAIT_MS = 8_000
SAVE_WAIT_S = 20

# Playwright's Chromium reports every document visible (measured headless + headed under Xvfb): the persister
# saves on hidden, so the seed flips the app-facing visibilityState for the save and deletes the override after.
HIDE_JS = r"""(() => {
  window.__slopSetHidden = (on) => {
    if (on) {
      Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
      Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
    } else {
      delete document.visibilityState;
      delete document.hidden;
    }
    document.dispatchEvent(new Event('visibilitychange'));
  };
})();"""
VIS_JS = """() => ({ state: document.visibilityState,
  overridden: !!Object.getOwnPropertyDescriptor(document, 'visibilityState') })"""

CACHE_JS = r"""() => {
  const el = document.querySelector('[data-chat-row]') || document.querySelector('main') || document.body;
  const seen = new Set();
  for (let n = el; n; n = n.parentElement) {
    const k = Object.keys(n).find((x) => x.startsWith('__reactFiber$'));
    if (!k) continue;
    for (let f = n[k]; f && !seen.has(f); f = f.return) {
      seen.add(f);
      const c = f.memoizedProps && f.memoizedProps.client;
      if (c && typeof c.getQueryCache === 'function') {
        const fam = {}, held = [];
        for (const q of c.getQueryCache().getAll()) {
          const k0 = String(q.queryKey[0]);
          fam[k0] = (fam[k0] || 0) + 1;
          if (k0 === 'messages' && Array.isArray(q.state.data) && q.state.data.length) held.push(String(q.queryKey[2]));
        }
        return { families: fam, held };
      }
    }
    break;
  }
  return null;
}"""

SNAPSHOT_JS = r"""async () => {
  const dbs = indexedDB.databases ? await indexedDB.databases() : [];
  if (!dbs.some((d) => d.name === 'chatterly-rq')) return { bytes: 0, families: {} };
  return await new Promise((res) => {
    const r = indexedDB.open('chatterly-rq');
    r.onerror = () => res({ bytes: 0, families: {}, error: String(r.error) });
    r.onsuccess = () => {
      const db = r.result;
      if (!db.objectStoreNames.contains('snapshot')) { db.close(); return res({ bytes: 0, families: {} }); }
      const g = db.transaction('snapshot').objectStore('snapshot').get('cache');
      g.onsuccess = () => {
        const raw = g.result || '';
        const fam = {};
        try {
          for (const q of (JSON.parse(raw || '{}').clientState || {}).queries || []) {
            const k0 = String(q.queryKey[0]);
            fam[k0] = (fam[k0] || 0) + 1;
          }
        } catch (e) { }
        db.close();
        res({ bytes: new Blob([raw]).size, families: fam });
      };
      g.onerror = () => { db.close(); res({ bytes: 0, families: {}, error: String(g.error) }); };
    };
  });
}"""


def msg_ids(index: int) -> tuple[int, int]:
    lo = MSG_BASE + index * MSG_STRIDE
    return lo, lo + MSG_STRIDE - 1


def spend_cents(index: int) -> int:
    return SPEND_BASE_CENTS + index * 100


def spend_text(index: int) -> str:
    return f"${spend_cents(index) // 100:,}"


def ranks(chats: int, unread: int) -> list[int]:
    slots = {UNREAD_EVERY * u + UNREAD_EVERY - 1: chats + u for u in range(unread)}
    read = iter(range(chats))
    order = [slots[r] if r in slots else next(read) for r in range(chats + unread)]
    return [order.index(i) for i in range(chats + unread)]


def _thread(fan: int, index: int, n: int, newest: datetime) -> list[dict]:
    lo, _ = msg_ids(index)
    out = []
    for k in range(n):
        out.append({"id": lo + n - 1 - k, "text": f"slop shift {index} line {n - k}",
                    "fromUser": {"id": fan}, "isFree": True, "price": 0, "media": [],
                    "createdAt": (newest - timedelta(minutes=k)).isoformat()})
    return out


async def world(ctx, chats: int, msgs: int, unread: int) -> tuple[str, list[dict]]:
    aid = await seed_world(ctx, chats + unread, 0)
    fake = ctx.of_wire
    now = datetime.now(timezone.utc)
    names = {f["id"]: f for f in ctx.world.data["fans"][aid]}
    rank = ranks(chats, unread)
    fans: list[dict] = []
    with fake.lock:
        rows = fake.chats[aid]
        fake.messages[aid] = {}
        for i, row in enumerate(rows):
            fid = int(row["withUser"]["id"])
            newest = now - timedelta(minutes=5 * (rank[i] + 1))
            f = names.get(fid) or {}
            row["withUser"] = {**row["withUser"], "username": f"u{fid}", "name": f.get("name") or f"u{fid}"}
            thread = _thread(fid, i, msgs, newest)
            lead = thread[0]
            if i >= chats:
                row["unreadMessagesCount"], row["hasUnread"] = 1, True
            row["lastMessage"] = {**row["lastMessage"], "id": lead["id"], "text": lead["text"],
                                  "fromUser": lead["fromUser"], "createdAt": newest.isoformat()}
            fake.messages[aid][fid] = thread
            fans.append({"id": fid, "index": i, "unread": i >= chats, "username": f"u{fid}"})
        rows.sort(key=lambda r: r["lastMessage"]["createdAt"], reverse=True)
    con = ctx.world.sql()
    with con:
        con.executemany("UPDATE fans SET lifetime_spend_cents = ? WHERE account_id = ? AND fan_id = ?",
                        [(spend_cents(f["index"]), aid, f["id"]) for f in fans])
    con.close()
    ctx.metric("long_shift_world", {"chats": chats, "unread": unread, "msgs_per_chat": msgs})
    return aid, fans


def row(page, aid: str, fan: int):
    return page.locator(f'[data-chat-row][data-fan-row="{aid}:{fan}"]').first


async def find_row(page, aid: str, fan: int, wait_ms: int = ROW_WAIT_MS):
    loc = row(page, aid, fan)
    t_end = time.monotonic() + wait_ms / 1000
    while time.monotonic() < t_end:
        if await loc.count():
            return loc
        more = page.locator("button[data-show-more-rows], button:has-text('Load more conversations')").first
        if await more.count() and await more.is_visible():
            try:
                await more.click(timeout=2_000)
            except Exception:  # noqa: BLE001 — the wheel below still pages
                pass
        rows = page.locator("[data-chat-row]")
        n = await rows.count()
        if n:
            await rows.nth(n - 1).scroll_into_view_if_needed()
            await rows.nth(n - 1).hover()
            await page.mouse.wheel(0, 1200)
        await asyncio.sleep(0.4)
    return None


def visited_js(fan: int, index: int) -> str:
    lo, hi = msg_ids(index)
    return (f"""() => !!document.querySelector('[data-chat-row][data-fan-row$=":{fan}"][aria-current="true"]')
  && !!document.querySelector('[data-mp-pane="thread"] header [title^="@u{fan} "]')
  && [...document.querySelectorAll('[data-msg-id]')].some((e) => {{ const v = Number(e.getAttribute('data-msg-id'));
       return v >= {lo} && v <= {hi}; }})""")


async def visit(page, aid: str, f: dict) -> bool:
    loc = await find_row(page, aid, f["id"])
    if loc is None:
        return False
    await loc.scroll_into_view_if_needed()
    await loc.click()
    try:
        await page.wait_for_function(visited_js(f["id"], f["index"]), timeout=VISIT_WAIT_MS)
        return True
    except Exception:  # noqa: BLE001 — an unsettled visit is counted, not fatal
        return False


async def persist(page) -> dict:
    t0 = time.monotonic()
    await page.evaluate("() => window.__slopSetHidden(true)")
    snap: dict = {"bytes": 0, "families": {}}
    last = -1
    while time.monotonic() - t0 < SAVE_WAIT_S:
        await asyncio.sleep(1)
        snap = await page.evaluate(SNAPSHOT_JS)
        if snap["bytes"] and snap["bytes"] == last:
            break
        last = snap["bytes"]
    await page.evaluate("() => window.__slopSetHidden(false)")
    return {**snap, "save_s": round(time.monotonic() - t0, 1)}


async def fill(ctx, page, aid: str, fans: list[dict], deadline: float) -> dict:
    t0 = time.monotonic()
    visited = settled = 0
    cut = None
    for f in fans:
        if f["unread"]:
            continue
        if time.monotonic() > deadline:
            cut = f"seed deadline after {visited} chats"
            break
        visited += 1
        settled += await visit(page, aid, f)
    cache = await page.evaluate(CACHE_JS) or {"families": {}, "held": []}
    families = cache["families"]
    held = set(cache["held"])
    snap = await persist(page)
    state = {"chats_visited": visited, "chats_settled": settled, "fill_s": round(time.monotonic() - t0, 1),
             "chats_held": sum(1 for f in fans if not f["unread"] and str(f["id"]) in held),
             "held_ids": sorted(held), "persisted_bytes": snap["bytes"], "persisted_families": snap["families"],
             "save_s": snap["save_s"], "memory_families": families,
             "uncapped_queries": {k: families.get(k, 0) for k in UNCAPPED}, "cut": cut}
    ctx.metric("long_shift", state)
    ctx.note("long-shift seed (before the first journey, live query cache): " + ", ".join(
        f"{k}={state[k]}" for k in ("chats_visited", "chats_held", "persisted_bytes", "uncapped_queries", "cut")))
    return state
