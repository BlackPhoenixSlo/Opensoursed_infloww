(() => {
  const now = () => performance.now();
  const raf = window.requestAnimationFrame.bind(window);
  const inc = (m, k, n = 1) => { m[k] = (m[k] || 0) + n; };
  let act = null;
  let mode = "cost";
  let frameNo = 0;
  let lastFrame = 0;
  let commitsNow = 0;
  let capture = null;
  const done = [];
  const byMsg = new Map();

  const live = new Set();
  const NativeES = window.EventSource;
  window.EventSource = class extends NativeES {
    constructor(url, init) {
      super(url, init);
      if (!String(url).includes("/events")) return;
      live.add(this);
      super.addEventListener("batch", (e) => { if (capture) for (const m of JSON.parse(e.data)) capture.push([m.type, m.data]); });
    }
    addEventListener(type, fn, o) {
      if (capture && type !== "batch" && type !== "ping") this.tap(type);
      super.addEventListener(type, fn, o);
    }
    tap(type) {
      this.tapped ??= new Set();
      if (this.tapped.has(type)) return;
      this.tapped.add(type);
      super.addEventListener(type, (e) => { if (capture && e.isTrusted) capture.push([type, JSON.parse(e.data)]); });
    }
    close() { live.delete(this); super.close(); }
  };

  const fresh = (name) => ({
    name, t0: now(), t1: 0, fired: 0, sync: 0, commits: 0, maxCommits: 0, frames: 0, dropped: 0, gapMax: 0, gaps: [], loaf: 0,
    renders: {}, by: {}, late: {}, subscriberCalls: 0, observerCalls: 0, writes: {}, paints: [], waiting: 0, keys: [], net: {}, order: [],
  });

  const tick = () => {
    if (!act) return;
    const t = now();
    if (lastFrame) {
      const gap = t - lastFrame;
      act.gapMax = Math.max(act.gapMax, gap);
      if (gap > 25) { act.dropped += Math.round(gap / (1000 / 60)) - 1; act.gaps.push(Math.round(gap)); }
    }
    lastFrame = t;
    frameNo++;
    act.frames++;
    act.maxCommits = Math.max(act.maxCommits, commitsNow);
    commitsNow = 0;
    raf(tick);
  };

  let areas = null;
  const mapAreas = () => {
    const shown = (sel) => [...document.querySelectorAll(sel)].find((e) => e.checkVisibility());
    const upTo = (el, stop) => { while (el?.parentElement && !stop(el.parentElement)) el = el.parentElement; return el; };
    const box = shown("textarea");
    const msg = shown("[data-msg-id]");
    const row = shown("[data-chat-row]");
    const composer = box && upTo(box, (p) => p.contains(msg));
    const thread = msg && upTo(msg, (p) => p.contains(box));
    let chat = msg;
    while (chat && !chat.contains(box)) chat = chat.parentElement;
    if (chat && row) chat = upTo(chat, (p) => p.contains(row));
    areas = [["composer", composer], ["thread", thread], ["chat", chat], ["list", row && upTo(row, (p) => p.contains(chat))]].filter(([, el]) => el);
  };
  const hostOf = (f) => {
    for (let c = f; c;) {
      if (c.tag === 5) return c.stateNode;
      if (c.child) { c = c.child; continue; }
      while (c && c !== f && !c.sibling) c = c.return;
      c = !c || c === f ? null : c.sibling;
    }
    for (let p = f.return; p; p = p.return) if (p.tag === 5) return p.stateNode;
    return null;
  };
  const typeName = (t) => (typeof t === "string" ? t : t?.displayName || t?.name || t?.render?.displayName || t?.render?.name
    || t?.type?.displayName || t?.type?.name || "anon");
  const COMPONENT = new Set([0, 1, 11, 14, 15]);
  const note = (f, mounted) => {
    const el = hostOf(f);
    const area = areas.find(([, root]) => root.contains(el))?.[0] || "shell";
    inc(act.renders, area);
    const who = `${area} ${mounted ? "+" : ""}${typeName(f.type)}`;
    inc(act.by, who);
    if (commitsNow > 1) inc(act.late, who);
  };
  const visit = (parent, prev) => {
    if (prev && parent.child === prev.child) return;
    for (let f = parent.child; f; f = f.sibling) {
      if (COMPONENT.has(f.tag) && (f.alternate === null || f.flags & 1)) note(f, f.alternate === null);
      visit(f, f.alternate);
    }
  };
  let cache = null;
  const tapCache = (root) => {
    const seek = (f, depth) => {
      for (; f && depth < 60; f = f.sibling) {
        const c = f.memoizedProps?.client;
        if (c?.getQueryCache) return c;
        const deeper = seek(f.child, depth + 1);
        if (deeper) return deeper;
      }
      return null;
    };
    const client = seek(root.current, 0);
    if (!client) return;
    cache = client.getQueryCache();
    const notify = cache.notify;
    cache.notify = function (ev) {
      if (act && mode === "count") {
        act.subscriberCalls += this.listeners.size;
        if (ev.type === "updated") {
          act.observerCalls += ev.query.observers.length;
          inc(act.writes, `${ev.query.queryKey[0]}:${ev.action.type}`);
        }
      }
      return notify.call(this, ev);
    };
  };
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true, renderers: new Map(), checkDCE() {}, onCommitFiberUnmount() {}, onPostCommitFiberRoot() {}, onScheduleFiberRoot() {},
    inject(r) { const id = this.renderers.size + 1; this.renderers.set(id, r); return id; },
    onCommitFiberRoot(_id, root) {
      if (!cache) tapCache(root);
      if (!act) return;
      act.commits++;
      commitsNow++;
      if (mode === "count") visit(root.current, root.current.alternate);
    },
  };

  const landed = (id, what) => {
    const w = byMsg.get(`${what}:${id}`);
    if (!w) return;
    byMsg.delete(`${what}:${id}`);
    w.act.waiting--;
    w.act.paints.push([what, Math.round((now() - w.at) * 10) / 10, frameNo - w.frame]);
    if (what === "bubble") w.act.order.push(id);
  };
  const scan = (el) => {
    if (el.dataset?.msgId) landed(el.dataset.msgId, "bubble");
    if (el.dataset?.lastMsgId) landed(el.dataset.lastMsgId, "row");
  };
  new MutationObserver((list) => {
    if (!byMsg.size) return;
    for (const m of list) {
      if (m.type === "attributes") { scan(m.target); continue; }
      for (const n of m.addedNodes) {
        if (n.nodeType !== 1) continue;
        scan(n);
        for (const el of n.querySelectorAll("[data-msg-id],[data-last-msg-id]")) scan(el);
      }
    }
  }).observe(document, { subtree: true, childList: true, attributes: true, attributeFilter: ["data-msg-id", "data-last-msg-id"] });

  try {
    new PerformanceObserver((l) => {
      for (const e of l.getEntries()) for (const a of [act, ...done]) {
        if (a && e.startTime + e.duration >= a.t0 && (!a.t1 || e.startTime <= a.t1)) a.loaf = Math.max(a.loaf, Math.round(e.duration));
      }
    }).observe({ type: "long-animation-frame" });
  } catch {}
  const soon = (f) => { window.scheduler.postTask(() => f(now()), { priority: "user-blocking" }); };
  window.addEventListener("keydown", (e) => {
    if (!act || !e.isTrusted) return;
    const a = act;
    const at = e.timeStamp;
    raf(() => soon((t) => { a.keys.push(Math.round((t - at) * 10) / 10); }));
  }, { capture: true, passive: true });

  const path = (u) => new URL(typeof u === "string" ? u : u.url || String(u), location.href).pathname.replace(/\d{6,}/g, "#");
  const fetch0 = window.fetch;
  window.fetch = function (input, init) {
    if (act) inc(act.net, `${init?.method || "GET"} ${path(input)}`);
    return fetch0.call(window, input, init);
  };

  const stamp = (o) => {
    const t = Date.now();
    return JSON.stringify(o).replaceAll('"__ISO__"', JSON.stringify(new Date(t).toISOString())).replaceAll('"__MS__"', String(t));
  };
  let undo = null;
  const floor = ({ bubble, row }) => {
    const shown = (sel) => [...document.querySelectorAll(sel)].filter((e) => e.checkVisibility());
    const lone = (el, sel) => { while (el.parentElement.querySelectorAll(sel).length < 2) el = el.parentElement; return el; };
    if (!undo) {
      const rows = shown("[data-chat-row]").map((e) => lone(e, "[data-chat-row]"));
      const last = shown("[data-msg-id]").at(-1);
      const texts = new Map();
      undo = { rows, texts, bubble: lone(last, "[data-msg-id]"), added: [], n: 0, back() {
        for (const el of this.added) el.remove();
        for (const [node, v] of texts) node.nodeValue = v;
        if (!rows.length) return;
        rows.at(-1).after(document.createComment(""));
        const end = rows.at(-1).nextSibling;
        for (const el of rows) end.before(el);
        end.remove();
      } };
    }
    const u = undo;
    u.n++;
    if (row && u.rows.length) {
      const list = u.rows[0].parentElement;
      const kids = u.rows.slice().sort((a, b) => (a.compareDocumentPosition(b) & 4 ? -1 : 1));
      const moved = kids[row];
      list.insertBefore(moved, kids[0]);
      const walk = document.createTreeWalker(moved, 4);
      let node = null;
      while (walk.nextNode()) node = walk.currentNode;
      if (node) { if (!u.texts.has(node)) u.texts.set(node, node.nodeValue); node.nodeValue = `burst ${u.n}`; }
    }
    if (bubble) {
      const el = u.bubble.cloneNode(true);
      (u.added.at(-1) || u.bubble).after(el);
      u.added.push(el);
      let box = el.parentElement;
      while (box && box.scrollHeight <= box.clientHeight) box = box.parentElement;
      if (box) box.scrollTop = box.scrollHeight;
    }
  };
  window.__bb = {
    events: () => [...live].filter((s) => s.readyState === 1).length,
    capture(on) {
      if (on) { capture = []; for (const s of live) for (const t of on) s.tap(t); return []; }
      const got = capture; capture = null; return got;
    },
    begin(name, m) {
      mode = m;
      mapAreas();
      act = fresh(name);
      lastFrame = 0;
      commitsNow = 0;
      raf(tick);
    },
    expect(ids) {
      for (const [what, id] of ids) { byMsg.set(`${what}:${id}`, { act, at: now(), frame: frameNo }); act.waiting++; }
    },
    fire(events, gapMs) {
      const a = act;
      return new Promise((ok) => {
        const t0 = now();
        let i = 0;
        const next = () => {
          const at = now();
          while (i < events.length && at - t0 >= i * gapMs) {
            const { type, data, waits } = events[i++];
            const es = [...live].find((s) => s.readyState === 1);
            if (!es) { ok(false); return; }
            if (mode !== "cost") for (const [what, id] of waits) { byMsg.set(`${what}:${id}`, { act: a, at: now(), frame: frameNo }); a.waiting++; }
            const msg = new MessageEvent(type, { data: stamp(data), lastEventId: "" });
            const s0 = now();
            if (type === "floor") floor(data); else es.dispatchEvent(msg);
            a.sync += now() - s0;
            a.fired++;
          }
          if (i < events.length) setTimeout(next, Math.max(0, t0 + i * gapMs - now()));
          else ok(true);
        };
        next();
      });
    },
    end() {
      act.t1 = now();
      undo?.back();
      undo = null;
      act.maxCommits = Math.max(act.maxCommits, commitsNow);
      done.push(act);
      act = null;
      byMsg.clear();
    },
    waiting: () => act?.waiting ?? 0,
    take: () => done.splice(0),
  };
})();
