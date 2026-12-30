(() => {
  const FRAMES = 6;
  let on = false;
  let c = {};
  const active = { timeouts: new Map(), intervals: new Map(), listeners: {}, observers: { ResizeObserver: 0, MutationObserver: 0, IntersectionObserver: 0 } };
  const fresh = () => ({
    timers: 0, timerBy: {}, raf: 0, rafBy: {}, listeners: 0, listenerBy: {}, observers: 0, observerBy: {},
    commits: 0, fibers: 0, maxFibers: 0, fiberBy: {}, commitBy: {}, commitLog: [], domScans: 0, domBy: {}, storage: 0, storageBy: {},
    fetches: 0, aborted: 0, fetchBy: {}, sse: {}, sseLog: [], idleCb: 0, idleCbBy: {},
  });
  c = fresh();
  const inc = (m, k) => { m[k] = (m[k] || 0) + 1; };
  Error.stackTraceLimit = 40;
  const caller = () => {
    const lines = (new Error().stack || "").split("\n").slice(3);
    return lines.slice(0, FRAMES).map((l) => l.trim().replace(/^at /, "").replace(/https?:\/\/[^/]+\/_next\/static\/chunks\//, "").replace(/webpack-internal:\/\/\/\([^)]*\)\//, "")).join(" < ");
  };

  const sT = window.setTimeout, cT = window.clearTimeout, sI = window.setInterval, cI = window.clearInterval;
  window.setTimeout = function (fn, ms, ...a) {
    if (typeof fn !== "function") return sT.call(window, fn, ms, ...a);
    const by = caller();
    const id = sT.call(window, function (...x) {
      active.timeouts.delete(id);
      if (on) { c.timers++; inc(c.timerBy, `timeout ${ms | 0} ${by}`); }
      return fn.apply(this, x);
    }, ms, ...a);
    active.timeouts.set(id, `timeout ${ms | 0} ${by}`);
    return id;
  };
  window.clearTimeout = (id) => { active.timeouts.delete(id); active.intervals.delete(id); cT.call(window, id); };
  window.setInterval = function (fn, ms, ...a) {
    if (typeof fn !== "function") return sI.call(window, fn, ms, ...a);
    const by = caller();
    const id = sI.call(window, function (...x) {
      if (on) { c.timers++; inc(c.timerBy, `interval ${ms | 0} ${by}`); }
      return fn.apply(this, x);
    }, ms, ...a);
    active.intervals.set(id, `interval ${ms | 0} ${by}`);
    return id;
  };
  window.clearInterval = (id) => { active.timeouts.delete(id); active.intervals.delete(id); cI.call(window, id); };

  const raf = window.requestAnimationFrame;
  window.requestAnimationFrame = (cb) => {
    const by = caller();
    return raf.call(window, (t) => { if (on) { c.raf++; inc(c.rafBy, by); } return cb(t); });
  };
  const ric = window.requestIdleCallback;
  if (ric) window.requestIdleCallback = (cb, o) => {
    const by = caller();
    return ric.call(window, (d) => { if (on) { c.idleCb++; inc(c.idleCbBy, by); } return cb(d); }, o);
  };

  const name = (t) => (t === window ? "window" : t === document ? "document" : t?.constructor?.name || "?");
  const add = EventTarget.prototype.addEventListener, rem = EventTarget.prototype.removeEventListener;
  const maps = new WeakMap();
  const cap = (o) => (typeof o === "boolean" ? o : !!o?.capture);
  EventTarget.prototype.addEventListener = function (type, fn, o) {
    if (!fn) return add.call(this, type, fn, o);
    const self = this ?? window;
    let m = maps.get(self);
    if (!m) maps.set(self, (m = new Map()));
    const k = `${type}|${cap(o)}`;
    let f = m.get(k);
    if (!f) m.set(k, (f = new Map()));
    if (f.has(fn)) return;
    const key = `${name(self)}:${type}`;
    const by = caller();
    const w = function (e) {
      if (o?.once) { f.delete(fn); active.listeners[key]--; }
      if (on) {
        c.listeners++; inc(c.listenerBy, `${key} ${by}`);
        if (self instanceof EventSource) {
          inc(c.sse, type);
          if (c.sseLog.length < 200) c.sseLog.push([Math.round(performance.now() - c.t0), type, String(e.data || "").slice(0, 600)]);
        }
      }
      return typeof fn === "function" ? fn.call(this, e) : fn.handleEvent(e);
    };
    f.set(fn, w);
    inc(active.listeners, key);
    o?.signal?.addEventListener?.call && add.call(o.signal, "abort", () => { if (f.delete(fn)) active.listeners[key]--; }, { once: true });
    return add.call(self, type, w, o);
  };
  EventTarget.prototype.removeEventListener = function (type, fn, o) {
    const self = this ?? window;
    const f = maps.get(self)?.get(`${type}|${cap(o)}`);
    const w = f?.get(fn);
    if (!w) return rem.call(self, type, fn, o);
    f.delete(fn);
    active.listeners[`${name(self)}:${type}`]--;
    return rem.call(self, type, w, o);
  };

  for (const n of ["ResizeObserver", "MutationObserver", "IntersectionObserver"]) {
    const O = window[n];
    window[n] = class extends O {
      constructor(cb, o) {
        const by = caller();
        super((...a) => { if (on) { c.observers++; inc(c.observerBy, `${n} ${by}`); } return cb(...a); }, o);
        active.observers[n]++;
      }
      disconnect() { if (!this.__off) { this.__off = 1; active.observers[n]--; } super.disconnect(); }
      observe(...a) { if (this.__off) { this.__off = 0; active.observers[n]++; } super.observe(...a); }
    };
  }

  const scan = (k) => { if (on) { c.domScans++; inc(c.domBy, `${k} ${caller()}`); } };
  for (const [P, names] of [[Document.prototype, ["querySelector", "querySelectorAll", "elementFromPoint", "elementsFromPoint"]],
    [Element.prototype, ["querySelector", "querySelectorAll", "getBoundingClientRect", "getClientRects"]]]) {
    for (const n of names) {
      const f = P[n];
      P[n] = function (...a) { scan(n); return f.apply(this, a); };
    }
  }
  const gcs = window.getComputedStyle;
  window.getComputedStyle = (...a) => { scan("getComputedStyle"); return gcs.apply(window, a); };
  for (const [P, names] of [[HTMLElement.prototype, ["offsetTop", "offsetLeft", "offsetWidth", "offsetHeight"]],
    [Element.prototype, ["clientWidth", "clientHeight", "scrollHeight", "scrollWidth", "scrollTop", "scrollLeft"]]]) {
    for (const n of names) {
      const d = Object.getOwnPropertyDescriptor(P, n);
      Object.defineProperty(P, n, { ...d, get() { scan(n); return d.get.call(this); } });
    }
  }

  for (const n of ["setItem", "removeItem"]) {
    const f = Storage.prototype[n];
    Storage.prototype[n] = function (k, ...v) {
      if (on) { c.storage++; inc(c.storageBy, `${this === localStorage ? "local" : "session"}.${n} ${k} ${caller()}`); }
      return f.call(this, k, ...v);
    };
  }
  for (const n of ["put", "add", "delete", "clear"]) {
    const f = IDBObjectStore.prototype[n];
    IDBObjectStore.prototype[n] = function (...a) {
      if (on) { c.storage++; inc(c.storageBy, `idb.${n} ${this.name} ${caller()}`); }
      return f.apply(this, a);
    };
  }

  const fetch0 = window.fetch;
  window.fetch = function (input, init) {
    const path = new URL(typeof input === "string" ? input : input.url || String(input), location.href);
    const mine = on;
    if (mine) { c.fetches++; inc(c.fetchBy, `${init?.method || "GET"} ${path.pathname}${path.search} ${caller()}`); }
    const p = fetch0.call(window, input, init);
    p.catch((e) => { if (mine && e?.name === "AbortError") c.aborted++; });
    return p;
  };

  const typeName = (t) => (typeof t === "string" ? t : t?.displayName || t?.name || t?.render?.displayName || t?.render?.name
    || t?.type?.displayName || t?.type?.name || "anon");
  const COMPONENT = new Set([0, 1, 11, 14, 15]);
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true, renderers: new Map(), checkDCE() {}, onCommitFiberUnmount() {}, onPostCommitFiberRoot() {}, onScheduleFiberRoot() {},
    inject(r) { const id = this.renderers.size + 1; this.renderers.set(id, r); return id; },
    onCommitFiberRoot(_id, root) {
      if (!on) return;
      let n = 0;
      const top = [];
      const by = {};
      const seen = (f, parentRendered) => {
        if (!COMPONENT.has(f.tag) || !(f.flags & 1)) return false;
        n++;
        const t = typeName(f.type);
        inc(c.fiberBy, t); inc(by, t);
        if (!parentRendered) top.push(t);
        return true;
      };
      const walk = (parent, prevParent, parentRendered) => {
        if (prevParent && parent.child === prevParent.child) return;
        for (let f = parent.child; f; f = f.sibling) {
          const prev = f.alternate;
          const did = seen(f, parentRendered);
          walk(f, prev, parentRendered || did);
        }
      };
      walk(root.current, root.current.alternate, false);
      c.commits++;
      c.fibers += n;
      c.maxFibers = Math.max(c.maxFibers, n);
      const roots = [...new Set(top)].sort().slice(0, 8).join(", ") || "none";
      inc(c.commitBy, roots);
      if (c.commitLog.length < 200) c.commitLog.push([Math.round(performance.now() - c.t0), n, roots]);
    },
  };

  let hidden = false;
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => (hidden ? "hidden" : "visible") });
  const group = (xs) => { const m = {}; for (const x of xs) inc(m, x); return m; };
  window.__idle = {
    hide(v) { hidden = v; document.dispatchEvent(new Event("visibilitychange", { bubbles: true })); window.dispatchEvent(new Event(v ? "blur" : "focus")); },
    start() { c = fresh(); c.t0 = performance.now(); on = true; },
    stop() { on = false; return JSON.parse(JSON.stringify(c)); },
    inventory: () => ({
      timeouts: active.timeouts.size, timeoutBy: group(active.timeouts.values()), intervals: active.intervals.size, intervalBy: group(active.intervals.values()),
      listeners: Object.values(active.listeners).reduce((a, b) => a + b, 0), listenerBy: { ...active.listeners }, observers: { ...active.observers },
    }),
  };
})();
