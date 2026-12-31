(() => {
  const now = () => performance.now();
  let act = null;
  let counting = false;
  const done = [];
  const fresh = (name, i, ready) => ({
    name, i, ready, t0: now(), events: [], loaf: 0, readyAt: null,
    commits: 0, renders: 0, by: {}, storage: {}, net: {},
  });
  const inc = (m, k) => { m[k] = (m[k] || 0) + 1; };

  const soon = (f) => { window.scheduler.postTask(() => f(now()), { priority: "user-blocking" }); };
  const raf = window.requestAnimationFrame.bind(window);
  let queued = false;
  const frame = [];
  const nextPaint = (f) => {
    frame.push(f);
    if (queued) return;
    queued = true;
    raf(() => {
      queued = false;
      const start = now();
      for (const g of frame.splice(0)) soon((t) => g(start, t));
    });
  };

  for (const type of ["pointerdown", "pointerup", "click", "keydown", "keyup"]) {
    window.addEventListener(type, (e) => {
      if (!act || !e.isTrusted) return;
      const ev = { type, at: e.timeStamp, start: now(), end: null, frame: null, paint: null, shown: null };
      act.events.push(ev);
      soon((t) => { ev.end = t; });
      nextPaint((start, t) => { ev.frame = start; ev.paint = t; });
    }, { capture: true, passive: true });
  }

  const READY = {
    chat: (id) => [...document.querySelectorAll("[data-msg-id]")].some((el) => el.textContent.includes(`f${id} `)),
    sheet: () => !!document.querySelector('[aria-label="Vault picker"]'),
    vault: () => !!document.querySelector('[aria-label="Vault picker"] img'),
    gone: () => !document.querySelector('[aria-label="Vault picker"]'),
    text: (t) => [...document.querySelectorAll("[data-msg-id]")].slice(-3).some((el) => el.textContent.includes(t)),
    tab: (id) => [...document.querySelectorAll("[data-chat-row]")].some((el) => el.textContent.includes(id)),
    list: () => [...document.querySelectorAll("[data-chat-row]")].some((el) => el.checkVisibility()),
  };
  let checking = false;
  const watchReady = () => {
    if (checking || !act || !act.ready || act.readyAt != null) return;
    checking = true;
    raf(() => { checking = false; checkReady(); });
  };
  const checkReady = () => {
    if (!act || !act.ready || act.readyAt != null) return;
    const [k, v] = act.ready;
    if (!READY[k](v)) return;
    const a = act;
    a.readyAt = -1;
    soon((t) => { a.readyAt = t; });
  };
  new MutationObserver(watchReady).observe(document, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ["aria-selected"] });

  try {
    new PerformanceObserver((l) => {
      for (const e of l.getEntries()) for (const a of [act, ...done]) {
        if (a && e.startTime + e.duration >= a.t0 && (a.t1 == null || e.startTime <= a.t1)) a.loaf = Math.max(a.loaf, e.duration);
      }
    }).observe({ type: "long-animation-frame" });
  } catch {}

  new PerformanceObserver((l) => {
    for (const e of l.getEntries()) for (const a of [act, ...done]) {
      const ev = a?.events.find((x) => x.type === e.name && Math.abs(x.at - e.startTime) < 0.5);
      if (ev) ev.shown = e.duration;
    }
  }).observe({ type: "event", durationThreshold: 16 });

  for (const n of ["getItem", "setItem", "removeItem"]) {
    const f = Storage.prototype[n];
    Storage.prototype[n] = function (k, ...v) {
      if (act) inc(act.storage, `${this === localStorage ? "local" : "session"}.${n} ${String(k).replace(/\d{6,}/g, "#")}`);
      return f.call(this, k, ...v);
    };
  }
  for (const n of ["get", "getAll", "put", "add", "delete", "clear"]) {
    const f = IDBObjectStore.prototype[n];
    IDBObjectStore.prototype[n] = function (...a) {
      if (act) inc(act.storage, `idb.${n} ${this.name}`);
      return f.apply(this, a);
    };
  }
  const path = (u) => new URL(typeof u === "string" ? u : u.url || String(u), location.href).pathname.replace(/\d{6,}/g, "#");
  const fetch0 = window.fetch;
  window.fetch = function (input, init) {
    if (act) inc(act.net, `${init?.method || "GET"} ${path(input)}`);
    return fetch0.call(window, input, init);
  };
  const beacon = navigator.sendBeacon.bind(navigator);
  navigator.sendBeacon = (u, d) => { if (act) inc(act.net, `BEACON ${path(u)}`); return beacon(u, d); };

  const typeName = (t) => (typeof t === "string" ? t : t?.displayName || t?.name || t?.render?.displayName || t?.render?.name
    || t?.type?.displayName || t?.type?.name || "anon");
  const COMPONENT = new Set([0, 1, 11, 14, 15]);
  const visit = (parent, prev) => {
    if (prev && parent.child === prev.child) return;
    for (let f = parent.child; f; f = f.sibling) {
      if (COMPONENT.has(f.tag) && f.flags & 1 && f.alternate !== null) { act.renders++; inc(act.by, typeName(f.type)); }
      else if (COMPONENT.has(f.tag) && f.alternate === null) { act.renders++; inc(act.by, `+${typeName(f.type)}`); }
      visit(f, f.alternate);
    }
  };
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true, renderers: new Map(), checkDCE() {}, onCommitFiberUnmount() {}, onPostCommitFiberRoot() {}, onScheduleFiberRoot() {},
    inject(r) { const id = this.renderers.size + 1; this.renderers.set(id, r); return id; },
    onCommitFiberRoot(_id, root) {
      if (!act) return;
      act.commits++;
      if (counting) visit(root.current, root.current.alternate);
    },
  };

  let skew = 0;
  const date0 = Date.now;
  Date.now = () => date0() + skew;

  window.__tb = {
    later(ms) { skew += ms; },
    count(v) { counting = v; },
    begin(name, i, ready) {
      act = fresh(name, i, ready);
      performance.mark(`tb-begin|${name}|${i}`);
    },
    end() {
      performance.mark(`tb-end|${act.name}|${act.i}`);
      act.t1 = now();
      done.push(act);
      act = null;
    },
    ready: () => !act || !act.ready || (act.readyAt ?? -1) > 0,
    take: () => done.splice(0),
  };
})();
