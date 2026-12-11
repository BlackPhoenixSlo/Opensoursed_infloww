from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from slop.actors.ui import INIT_JS, LAUNCH_ARGS, track
from slop.lib.client import Http
from slop.lib.journey_checks import required_missing
from slop.seed import agency, fans, of_sessions
from slop.seed import chatters as chatter_seed
from slop.seed import creators as creators_seed

THREAD = "GET /api2/v2/chats/{id}/messages"
VIEWPORT = {"width": 1600, "height": 1000}
C_REQUIRED = "no required check skipped"
SHOT_MASK = "textarea, [data-msg-id]"

PROBE_JS = r"""(() => {
  const S = window.__journey = { marks: {} };
  const mark = (k) => { if (!(k in S.marks)) S.marks[k] = performance.now(); };
  // A desktop mouse press opens the row on pointerdown (FanRow press path); keyboard activation opens on click.
  const press = (e) => {
    if (e.target && e.target.closest && e.target.closest('[data-chat-row]') && !('click' in S.marks)) {
      S.marks.click = performance.now(); S.clickEpoch = performance.timeOrigin + S.marks.click;
    }
  };
  document.addEventListener('pointerdown', press, true);
  document.addEventListener('click', press, true);
  const LOADING = '[role="status"][aria-label="Loading messages"], [role="status"][aria-label="Loading chat"], '
    + '[data-mp-pane="thread"] button[aria-label="Refresh"] .animate-spin';
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && (!el.checkVisibility || el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true }));
  };
  let q = false, bubble = false;
  const check = () => {
    q = false;
    if (!('click' in S.marks)) return;
    if (!('loading' in S.marks) && [...document.querySelectorAll(LOADING)].some(shown)) mark('loading');
    if (!bubble && document.querySelector('[data-msg-id]')) { bubble = true; requestAnimationFrame(() => mark('bubble')); }
    if (S.usableId == null) {
      const of = [...document.querySelectorAll('[data-msg-id]')].find((e) => /^8\d{6}$/.test(e.getAttribute('data-msg-id')));
      if (of) { S.usableId = Number(of.getAttribute('data-msg-id')); requestAnimationFrame(() => mark('usable')); }
    }
  };
  new MutationObserver(() => { if (!q) { q = true; queueMicrotask(check); } })
    .observe(document, { subtree: true, childList: true, attributes: true });
})();"""
READ_JS = """() => ({ ...window.__journey, clickOps: window.__journey.clickEpoch == null ? [] : (window.__perfLog || [])
  .filter((e) => e.kind === 'chat.open' && e.phase === 'start' && e.ts >= window.__journey.clickEpoch).map((e) => e.opId) })"""


async def new_page(ctx, browser, http: Http, *init_js: str):
    bctx = await browser.new_context(viewport=VIEWPORT)
    track(ctx, bctx)
    host = urlsplit(ctx.app).hostname
    await bctx.add_cookies([{"name": c.name, "value": c.value, "domain": host, "path": "/"}
                            for c in http.c.cookies.jar])
    for js in (INIT_JS, PROBE_JS, *init_js):
        await bctx.add_init_script(js)
    return bctx, await bctx.new_page()


def usable_id(fan: int) -> int:
    return 8_000_000 + fan % 1_000_000


async def shot(ctx, page, name: str) -> None:
    try:
        await page.screenshot(path=str(ctx.out / "screenshots" / f"{name}.png"), mask=[page.locator(SHOT_MASK)])
    except Exception:  # noqa: BLE001 — a missing screenshot never decides a check
        pass


async def arm(watch_js: str, page, key: str, spec: dict) -> None:
    await page.evaluate(watch_js, [key, spec])


async def context(ctx, pw, label: str, body) -> dict:
    out: dict = {"label": label, "ops": []}
    browser = await pw.chromium.launch(args=LAUNCH_ARGS)
    try:
        await body(browser, out)
    except Exception as e:  # noqa: BLE001 — the checks fail on the missing marks
        out["error"] = type(e).__name__
        for c in browser.contexts:
            for pg in c.pages:
                await shot(ctx, pg, f"{label}-error")
    finally:
        await browser.close()
    return out


def report(ctx, key: str, title: str, ok: bool, **data) -> None:
    ctx.metric(f"{key}_budget", {"within": ok, **data})
    ctx.note(f"{title} (report-only): {'within' if ok else 'MISSED'} {json.dumps(data, default=str)}")


async def seed_world(ctx, chats: int, hold_ms: int) -> str:
    w = ctx.world
    await agency.seed(w)
    cs = creators_seed.seed(w, 1)
    aid = cs[0]["id"]
    by_creator = fans.seed(w, cs, chats)
    of_sessions.seed(w, cs)
    fake = ctx.of_wire
    fake.chats[aid] = [_chat_row(f, i, f"2026-12-10T{10 + i % 10}:00:00+00:00")
                       for i, f in enumerate(by_creator[aid][:chats])]
    ctx.metric("world", {"creators": 1, "chats": len(fake.chats[aid]), "unread": 0, "hold_ms": hold_ms})
    return aid


def _chat_row(f: dict, i: int, created_at: str) -> dict:
    return {"withUser": {"id": f["id"], "_view": "s"}, "unreadMessagesCount": 0,
            "lastMessage": {"id": 7_000_000 + i, "text": "hey", "fromUser": {"id": f["id"]}, "isFree": True,
                            "price": 0, "createdAt": created_at}}


async def seed_creators(ctx, n: int, chats: int) -> tuple[list[dict], dict[str, list[dict]]]:
    w = ctx.world
    await agency.seed(w)
    cs = creators_seed.seed(w, n)
    by_creator = fans.seed(w, cs, chats)
    of_sessions.seed(w, cs)
    now = datetime.now(timezone.utc)
    for c in cs:
        ctx.of_wire.chats[c["id"]] = [_chat_row(f, i, (now - timedelta(minutes=10 * (i + 1))).isoformat())
                                      for i, f in enumerate(by_creator[c["id"]])]
    ctx.metric("world", {"creators": n, "chats": chats, "unread": 0})
    return cs, by_creator


def skipped_without_ui(ctx, required: tuple[str, ...]) -> bool:
    if ctx.ui and ctx.app:
        return False
    for c in required:
        ctx.skip(c, "--no-ui: no browser")
    missing = required_missing(ctx.report.checks, required)
    ctx.check(C_REQUIRED, not missing, missing=missing)
    return True


async def login_chatter(ctx, aid: str | list[str], username: str) -> tuple[Http, str]:
    aids = [aid] if isinstance(aid, str) else aid
    seeded = await chatter_seed.seed(ctx.world, ctx.owner, ctx.world.user_id, [username], account_ids=[aids])
    http = Http(ctx.relay, ctx.rec)
    r = await http.post("/chatter/login", json={"username": seeded[0]["username"], "password": seeded[0]["password"]})
    if r.status_code != 200:
        await http.aclose()
        raise RuntimeError(f"chatter login HTTP {r.status_code}")
    return http, seeded[0]["chatter_id"]


def perf_rows(w, op_ids: list[str] | None, kinds: tuple[str, ...] = ("chat.open",),
              since_id: int | None = None) -> list[dict]:
    if not op_ids and since_id is None:
        return []
    where, args = [f"kind IN ({','.join('?' * len(kinds))})"], [*kinds]
    if op_ids:
        where.append(f"op_id IN ({','.join('?' * len(op_ids))})")
        args += op_ids
    if since_id is not None:
        where.append("rowid > ?")
        args.append(since_id)
    con = w.sql()
    try:
        got = con.execute("SELECT op_id, kind, phase, chatter_id, account_id, client_ts_ms, fg_ms, meta_json, doc_id, "
                          f"seq FROM perf_events WHERE {' AND '.join(where)} ORDER BY rowid", args).fetchall()
    finally:
        con.close()
    return [{"op_id": o, "kind": k, "phase": p, "chatter_id": c, "account_id": a, "client_ts_ms": t, "fg_ms": f,
             "meta": json.loads(m) if m else None, "doc_id": d, "seq": s} for o, k, p, c, a, t, f, m, d, s in got]
