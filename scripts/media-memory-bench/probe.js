(() => {
  const DPR = window.devicePixelRatio || 1;
  const VW = window.innerWidth, VH = window.innerHeight;
  const out = { images: [], videos: [], anims: [], blur: 0, willChange: 0, nodes: 0, canvases: 0 };
  const where = (el) => {
    const bits = [];
    for (let e = el; e && bits.length < 4; e = e.parentElement) {
      const id = e.getAttribute("data-testid") || e.getAttribute("aria-label");
      bits.push(e.tagName.toLowerCase() + (id ? `[${id.slice(0, 30)}]` : "") + "." + String(e.getAttribute("class") || "").split(/\s+/).slice(0, 3).join("."));
    }
    return bits.join(" < ");
  };
  const walk = (doc, ox, oy, clip, name, hiddenFrame) => {
    const win = doc.defaultView;
    const place = (el) => {
      const r = el.getBoundingClientRect();
      const shown = !hiddenFrame && r.width > 0 && r.height > 0 && (!el.checkVisibility || el.checkVisibility({ visibilityProperty: true, opacityProperty: false }));
      let box = [r.left + ox, r.top + oy, r.right + ox, r.bottom + oy];
      let vis = [Math.max(box[0], clip[0]), Math.max(box[1], clip[1]), Math.min(box[2], clip[2]), Math.min(box[3], clip[3])];
      for (let e = el.parentElement; e; e = e.parentElement) {
        const cs = win.getComputedStyle(e);
        if (cs.overflowX === "visible" && cs.overflowY === "visible") continue;
        const c = e.getBoundingClientRect();
        vis = [Math.max(vis[0], c.left + ox), Math.max(vis[1], c.top + oy), Math.min(vis[2], c.right + ox), Math.min(vis[3], c.bottom + oy)];
      }
      return { r, shown, onScreen: shown && !document.hidden && vis[2] - vis[0] > 0 && vis[3] - vis[1] > 0 };
    };
    for (const el of doc.querySelectorAll("*")) {
      out.nodes++;
      const cs = win.getComputedStyle(el);
      if ((cs.backdropFilter || "none") !== "none") out.blur++;
      if (cs.willChange !== "auto" && /transform|opacity|filter|scroll|contents|top|left/.test(cs.willChange)) out.willChange++;
      if (el.tagName === "CANVAS") out.canvases++;
      const bg = cs.backgroundImage;
      if (bg && bg.includes("url(")) {
        const url = bg.match(/url\("?([^")]+)"?\)/)?.[1] || "";
        if (!url.startsWith("data:")) out.images.push({ kind: "bg", frame: name, src: url.slice(0, 260), where: where(el), ...(({ r, shown, onScreen }) => ({ w: r.width, h: r.height, shown, onScreen }))(place(el)) });
      }
      if (el.tagName === "IMG") {
        const p = place(el);
        const src = el.currentSrc || el.src;
        out.images.push({ kind: "img", frame: name, src: src.slice(0, 260), nw: el.naturalWidth, nh: el.naturalHeight, done: el.complete,
          w: p.r.width, h: p.r.height, shown: p.shown, onScreen: p.onScreen, where: where(el), svg: /\.svg|image\/svg/.test(src) });
      }
      if (el.tagName === "VIDEO") {
        const p = place(el);
        out.videos.push({ frame: name, src: (el.currentSrc || el.src).slice(0, 160), ready: el.readyState, paused: el.paused, vw: el.videoWidth, vh: el.videoHeight,
          w: p.r.width, h: p.r.height, onScreen: p.onScreen, preload: el.preload, where: where(el) });
      }
      if (el.tagName === "IFRAME") {
        let d = null;
        try { d = el.contentDocument; } catch { d = null; }
        if (d && d.defaultView) {
          const p = place(el);
          const b = [p.r.left + ox, p.r.top + oy, p.r.right + ox, p.r.bottom + oy];
          walk(d, b[0], b[1], [Math.max(clip[0], b[0]), Math.max(clip[1], b[1]), Math.min(clip[2], b[2]), Math.min(clip[3], b[3])],
            d.location.pathname, hiddenFrame || !p.shown);
        }
      }
    }
    for (const a of doc.getAnimations()) {
      if (a.playState !== "running" || a.effect?.getTiming().iterations !== Infinity) continue;
      const t = a.effect.target;
      const p = t ? place(t) : null;
      out.anims.push({ frame: name, name: a.animationName || a.constructor.name, onScreen: !!p?.onScreen, where: t ? where(t) : "" });
    }
  };
  walk(document, 0, 0, [0, 0, VW, VH], "top", false);
  return { dpr: DPR, vw: VW, vh: VH, hidden: document.hidden, ...out };
})()
