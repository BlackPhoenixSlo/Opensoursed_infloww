(() => {
  if (window.__wb) return;
  const DETAIL = __DETAIL__;
  const now = () => performance.now();
  const inc = (m, k, n = 1) => { m[k] = (m[k] || 0) + n; };
  const fam = (s) => String(s).replace(/[0-9a-f]{8}-[0-9a-f-]{27}/g, "#").replace(/\d{5,}/g, "#");
  const path = (u) => { try { return fam(new URL(typeof u === "string" ? u : u.url || String(u), location.href).pathname); } catch { return "?"; } };
  const site = () => (DETAIL ? new Error().stack.split("\n").slice(3, 7).map((l) => l.trim().replace(/^at /, "").replace(/https?:\/\/[^/]+\/_next\/static\/chunks\//, "")).join(" < ") : "");
  const c = { fetch: {}, storageWrite: {}, storageRead: 0, storageEvent: {}, bcPost: {}, bcRecv: {}, lock: {}, es: 0, commits: 0, timersSet: {}, frames: 0, winEvent: {} };

  const timers = new Map();
  const raw = { setTimeout: window.setTimeout, clearTimeout: window.clearTimeout, setInterval: window.setInterval, clearInterval: window.clearInterval };
  window.setTimeout = function (fn, ms, ...a) {
    const at = site();
    const id = raw.setTimeout.call(window, (...b) => { timers.delete(id); return typeof fn === "function" ? fn(...b) : (0, eval)(fn); }, ms, ...a);
    timers.set(id, { ms: ms | 0, at });
    if (DETAIL) inc(c.timersSet, `${ms | 0} ${at}`);
    return id;
  };
  window.setInterval = function (fn, ms, ...a) {
    const id = raw.setInterval.call(window, fn, ms, ...a);
    timers.set(id, { ms: ms | 0, at: site(), every: true });
    return id;
  };
  for (const k of ["clearTimeout", "clearInterval"]) window[k] = function (id) { timers.delete(id); return raw[k].call(window, id); };

  const observers = {};
  for (const k of ["MutationObserver", "ResizeObserver", "IntersectionObserver", "PerformanceObserver"]) {
    const Native = window[k];
    const live = (observers[k] = new Map());
    let seq = 0;
    window[k] = class extends Native {
      observe(...a) {
        if (!this.__n) { this.__n = ++seq; }
        if (!live.has(this.__n)) live.set(this.__n, { ref: new WeakRef(this), at: site() });
        return super.observe(...a);
      }
      disconnect() { live.delete(this.__n); return super.disconnect(); }
    };
  }

  const blobs = new Map();
  const mk = URL.createObjectURL, rm = URL.revokeObjectURL;
  URL.createObjectURL = function (b) { const u = mk.call(URL, b); blobs.set(u, site()); return u; };
  URL.revokeObjectURL = function (u) { blobs.delete(u); return rm.call(URL, u); };

  for (const n of ["setItem", "removeItem", "getItem"]) {
    const f = Storage.prototype[n];
    Storage.prototype[n] = function (k, ...v) {
      if (n === "getItem") c.storageRead++;
      else inc(c.storageWrite, `${this === window.localStorage ? "local" : "session"}.${n} ${fam(k)}`);
      return f.call(this, k, ...v);
    };
  }
  window.addEventListener("storage", (e) => inc(c.storageEvent, fam(e.key)));
  for (const t of ["focus", "blur"]) window.addEventListener(t, (e) => { if (e.target === window) inc(c.winEvent, t); }, true);
  document.addEventListener("visibilitychange", () => inc(c.winEvent, document.visibilityState), true);

  const channels = new Map();
  const BC = window.BroadcastChannel;
  let chSeq = 0;
  window.BroadcastChannel = class extends BC {
    constructor(name) { super(name); this.__n = ++chSeq; channels.set(this.__n, fam(name)); super.addEventListener("message", () => inc(c.bcRecv, fam(name))); }
    postMessage(m) { inc(c.bcPost, `${fam(this.name)} ${m && m.type || ""}`); return super.postMessage(m); }
    close() { channels.delete(this.__n); return super.close(); }
  };
  if (navigator.locks) {
    const req = navigator.locks.request;
    navigator.locks.request = function (name, ...a) { inc(c.lock, fam(name)); return req.call(navigator.locks, name, ...a); };
  }
  const streams = new Set();
  const ES = window.EventSource;
  window.EventSource = class extends ES {
    constructor(...a) { super(...a); streams.add(this); c.es++; }
    close() { streams.delete(this); return super.close(); }
  };
  const fetch0 = window.fetch;
  window.fetch = function (input, init) { inc(c.fetch, `${init?.method || input?.method || "GET"} ${path(input)}`); return fetch0.call(window, input, init); };
  const beacon = navigator.sendBeacon.bind(navigator);
  navigator.sendBeacon = (u, d) => { inc(c.fetch, `BEACON ${path(u)}`); return beacon(u, d); };

  const roots = new Set();
  let act = null;
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true, renderers: new Map(), checkDCE() {}, onCommitFiberUnmount() {}, onPostCommitFiberRoot() {}, onScheduleFiberRoot() {},
    inject(r) { const id = this.renderers.size + 1; this.renderers.set(id, r); return id; },
    onCommitFiberRoot(_id, root) { c.commits++; if (roots.size < 8) roots.add(root); },
  };
  const client = () => {
    for (const root of roots) {
      const todo = [root.current];
      for (let n = 0; todo.length && n < 4000; n++) {
        const f = todo.pop();
        const q = f.memoizedProps?.client;
        if (q && typeof q.getQueryCache === "function") return q;
        if (f.sibling) todo.push(f.sibling);
        if (f.child) todo.push(f.child);
      }
    }
    return null;
  };

  const raf = window.requestAnimationFrame.bind(window);
  const painted = (f) => raf(() => window.scheduler.postTask(() => f(now()), { priority: "user-blocking" }));
  const mo = new (Object.getPrototypeOf(window.MutationObserver))(() => check());
  const check = () => {
    if (!act || act.hit || !act.ready()) return;
    act.hit = true;
    mo.disconnect();
    const a = act;
    painted((t) => { a.done(t); });
  };
  const keys = [];
  window.addEventListener("keydown", (e) => { if (e.isTrusted && act?.typing) painted((t) => keys.push(t - e.timeStamp)); }, { capture: true, passive: true });
  for (const t of ["pointerdown", "keydown"]) {
    window.addEventListener(t, (e) => { if (act && e.isTrusted && act.t0 == null) act.t0 = e.timeStamp; }, { capture: true, passive: true });
  }
  const shown = (el) => !!el && el.checkVisibility();
  const READY = {
    row: (t) => [...document.querySelectorAll("[data-chat-row]")].some((el) => el.textContent.includes(t)),
    bubble: (t) => [...document.querySelectorAll("[data-msg-id]")].slice(-6).some((el) => el.textContent.includes(t)),
    text: (t) => [...document.querySelectorAll("[data-msg-id]")].slice(-3).some((el) => el.textContent.includes(t)),
    vault: () => shown(document.querySelector('[aria-label="Vault picker"] img')),
    gone: () => !document.querySelector('[aria-label="Vault picker"]'),
  };

  const seen = new WeakMap();
  let tag = 0;
  window.__wb = {
    begin(kind, v, wall) {
      act = { ready: () => READY[kind](v), t0: wall ? wall - performance.timeOrigin : null, hit: false };
      act.p = new Promise((r) => { act.done = (t) => r(act.t0 == null ? -1 : t - act.t0); });
      mo.observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["src", "class", "style"] });
      check();
    },
    wait: (ms) => Promise.race([act.p, new Promise((r) => raw.setTimeout.call(window, () => r(null), ms))]),
    end() { mo.disconnect(); act = null; },
    typing(on) { act = on ? { typing: true, hit: true } : null; return on ? null : keys.splice(0); },
    take() { const out = JSON.parse(JSON.stringify(c)); return out; },
    client,
    async photo() {
      const px = new OffscreenCanvas(320, 240), g = px.getContext("2d");
      for (let i = 0; i < 40; i++) { g.fillStyle = `hsl(${Math.random() * 360} 80% 50%)`; g.fillRect(Math.random() * 300, Math.random() * 220, 60, 60); }
      const files = new DataTransfer();
      files.items.add(new File([await px.convertToBlob({ type: "image/png" })], `p${Date.now()}.png`, { type: "image/png" }));
      const input = document.querySelector('input[aria-label="Upload from computer"]');
      input.files = files.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    },
    async state() {
      const live = {};
      for (const [k, m] of Object.entries(observers)) {
        for (const [n, o] of m) if (!o.ref.deref()) m.delete(n);
        live[k] = m.size;
      }
      const used = new Set([...document.querySelectorAll("img,video,source,a,audio")].flatMap((e) => [e.src, e.href, e.poster, e.currentSrc]));
      const css = [...document.querySelectorAll("[style*='blob:']")].map((e) => e.getAttribute("style")).join(" ");
      const ls = {}, bytes = {};
      for (const [n, s] of [["local", localStorage], ["session", sessionStorage]]) for (let i = 0; i < s.length; i++) {
        const k = s.key(i);
        inc(ls, `${n} ${fam(k)}`);
        inc(bytes, `${n} ${fam(k)}`, k.length + Storage.prototype.getItem.call(s, k).length);
      }
      const rq = {};
      let observersRq = 0;
      const qs = client()?.getQueryCache().getAll() || [];
      for (const q of qs) { inc(rq, String(q.queryKey[0])); observersRq += q.getObserversCount(); }
      const idb = {};
      for (const { name } of (await indexedDB.databases?.()) || []) {
        const db = await new Promise((r) => { const o = indexedDB.open(name); o.onsuccess = () => r(o.result); o.onerror = () => r(null); });
        if (!db) continue;
        for (const s of db.objectStoreNames) idb[`${name}/${s}`] = await new Promise((r) => { const q = db.transaction(s).objectStore(s).count(); q.onsuccess = () => r(q.result); q.onerror = () => r(-1); });
        db.close();
      }
      const bySite = {};
      for (const t of timers.values()) inc(bySite, `${t.every ? "every " : ""}${t.ms}${t.at ? ` ${t.at}` : ""}`);
      const cached = JSON.stringify(qs.map((q) => q.state.data));
      const unseen = [...blobs].filter(([u]) => !used.has(u) && !css.includes(u));
      const leaked = unseen.filter(([u]) => !cached.includes(u));
      const blobSites = {};
      for (const [, at] of leaked) inc(blobSites, at || "?");
      return {
        elements: document.querySelectorAll("*").length, pictures: document.querySelectorAll("[data-msg-id] img").length, timers: timers.size, timersBy: bySite, observers: live,
        blobs: blobs.size, blobsCached: unseen.length - leaked.length, blobsLeaked: leaked.length, blobSites,
        storageKeys: Object.values(ls).reduce((a, b) => a + b, 0), storage: ls, storageBytes: Object.values(bytes).reduce((a, b) => a + b, 0), bytes,
        rq: qs.length, rqBy: rq, rqObservers: observersRq, idb, channels: channels.size, streams: streams.size,
        focus: document.hasFocus(), visible: document.visibilityState,
      };
    },
    grown(list, kind) {
      const out = [];
      for (const o of list) {
        const n = kind === "Array" ? o.length : o.size;
        const old = seen.get(o);
        if (!old) { seen.set(o, { id: ++tag, n }); if (n < 30) continue; }
        if (old && n <= old.n) continue;
        const keys = kind === "Array" ? o.slice(0, 2) : [...o.keys()].slice(0, 2);
        out.push({ id: old?.id ?? null, was: old?.n ?? null, n, keys: keys.map((k) => { try { return (typeof k === "object" && k ? `{${Object.keys(k).slice(0, 8)}}` : String(k)).slice(0, 90); } catch { return "?"; } }) });
      }
      return out.sort((a, b) => (b.n - (b.was ?? 0)) - (a.n - (a.was ?? 0))).slice(0, 40);
    },
  };
})();
