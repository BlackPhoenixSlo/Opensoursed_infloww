import { parse } from "./dom.mjs";
import { EFFECT_NAMES, isFixed, licensedFamilies } from "./fixed.mjs";
import { textKinds } from "./kinds.mjs";
import { CUSTOM_ELEMENT, HTML_NS, SVG_NS, attrKinds, attrTextKinds, elementKinds, safeTag, words } from "./markup-policy.mjs";
import { regionOf, scrubRuns, settleRuns } from "./text.mjs";
import { statements } from "./styles.mjs";
import { BOOT_TEXT } from "./wire.mjs";
import { WIRE_CSS, addWires, markDead } from "./wiring.mjs";

const GONE = "script, noscript, base, template, source, track, meta, param, link:not([rel~=stylesheet]), link[media=print]";
const FRAMES = "iframe, frame, object, embed, audio";
const PICTURES = "video, picture";
const CHARTS = "canvas, ngx-charts-chart, apx-chart, .apexcharts-canvas, .highcharts-container, svg[class*=chart]";
const PROSE = words("alt title aria-label aria-description aria-placeholder aria-valuetext aria-roledescription placeholder label abbr");
const IDREFS = words("aria-labelledby aria-describedby aria-controls aria-owns aria-activedescendant aria-details aria-errormessage aria-flowto");
const DROPPED = words("slot part datetime srcset sizes contenteditable is");
const CHOICE = words("checkbox radio");
const CHART_CSS = "[data-oi-chart-placeholder]{display:block;min-height:120px;background:rgba(128,128,128,.12)}";
const PAINT = /^(?:fill|stroke|stop|opacity|clip-rule|display)(?:-[a-z]+)*$/;
const LABELLED_SVG = words("text tspan title desc");
const MAX_ROUNDS = 4;

const all = (doc, sel) => [...doc.querySelectorAll(sel)];

function swapTag(el, tag, keep = ["class", "style"]) {
  const made = el.ownerDocument.createElement(tag);
  for (const n of keep) if (el.hasAttribute(n)) made.setAttribute(n, el.getAttribute(n));
  el.replaceWith(made);
  return made;
}

function dropComments(root) {
  for (const n of [...root.childNodes]) {
    if (n.nodeType === 8 || n.nodeType === 7) n.remove();
    else if (n.nodeType === 1) dropComments(n);
  }
}

function inlinePaint(svg) {
  for (const el of svg.querySelectorAll("style")) {
    const css = el.textContent.replace(/\/\*[\s\S]*?\*\//g, "");
    for (const { from, open, end } of statements(css)) {
      if (!open || css[from] === "@") continue;
      let painted = [];
      try {
        painted = [...svg.querySelectorAll(css.slice(from, open))];
      } catch {
        continue;
      }
      for (const rule of css.slice(open + 1, end - 1).split(";")) {
        const [, prop, value] = rule.match(/^\s*([a-z-]+)\s*:\s*(.+?)\s*(?:!important\s*)?$/s) ?? [];
        if (PAINT.test(prop)) for (const n of painted) n.setAttribute(prop, value);
      }
    }
    el.remove();
  }
}

export function stripPage(doc, blank, isReviewed) {
  dropComments(doc);
  for (const el of all(doc, "svg")) inlinePaint(el);
  let shadows = 0;
  let charts = 0;
  for (const el of all(doc, GONE)) {
    if (el.localName === "template") shadows++;
    el.remove();
  }
  for (const el of new Set([...all(doc, CHARTS), ...all(doc, "svg").filter((el) => !el.closest(CHARTS) && !isReviewed(el))])) {
    if (!el.isConnected) continue;
    swapTag(el, "div").setAttribute("data-oi-chart-placeholder", "");
    charts++;
  }
  for (const el of all(doc, PICTURES)) if (el.isConnected) (el.querySelector("img") ? el.replaceWith(el.querySelector("img")) : swapTag(el, "img").setAttribute("src", blank));
  for (const el of all(doc, FRAMES)) if (el.isConnected) swapTag(el, "div");
  return { shadows, charts };
}

export function loadStyles(doc, styles, base) {
  let missing = 0;
  for (const el of all(doc, "link")) {
    const href = styles.linked(el.getAttribute("href") ?? "", base);
    if (!href) {
      missing++;
      continue;
    }
    for (const n of el.getAttributeNames()) el.removeAttribute(n);
    el.setAttribute("rel", "stylesheet");
    el.setAttribute("href", href);
  }
  for (const el of all(doc, "style")) {
    el.textContent = styles.sheet(el.textContent, base);
    if (!el.textContent.trim()) el.remove();
  }
  return missing;
}

const isKnownTag = (el) => safeTag(el) !== "*" || (el.namespaceURI === HTML_NS && CUSTOM_ELEMENT.test(el.localName));

function scrubElements(root) {
  for (const el of [...root.querySelectorAll("*")]) {
    if (!el.isConnected || isKnownTag(el)) continue;
    if (el.namespaceURI !== HTML_NS) {
      el.remove();
      continue;
    }
    const div = swapTag(el, "div");
    div.append(...el.childNodes);
  }
}

const localRefIn = (doc) => (v) => /^#[A-Za-z_][\w-]*$/.test(v) && doc.getElementById(v.slice(1))?.namespaceURI === SVG_NS;

function scrubAttributes(root, doc, env) {
  const { styles, base, link, prose, ctx } = env;
  const localRef = localRefIn(doc);
  const refs = new Set();
  const elements = [...root.querySelectorAll("*")];
  for (const el of elements)
    if (el.namespaceURI === SVG_NS) for (const { value } of el.attributes) for (const [, id] of value.matchAll(/#([\w-]+)/g)) refs.add(id);
  for (const el of all(doc, "label[for]")) refs.add(el.getAttribute("for"));
  const made = new Map();
  const named = (id) => {
    if (styles.known.ids.has(id)) return styles.rename(id);
    if (!made.has(id)) made.set(id, `oi-r${made.size + 1}`);
    return made.get(id);
  };
  const present = new Set();
  for (const el of elements) {
    const id = el.getAttribute("id");
    if (id === null) continue;
    if (refs.has(id) || styles.known.ids.has(id)) {
      present.add(id);
      el.setAttribute("id", named(id));
    } else el.removeAttribute("id");
  }
  const toRefs = (v) => v.replace(/#([\w-]+)/g, (hash, id) => (!present.has(id) && /^[\da-f]{3,8}$/i.test(id) ? hash : `#${named(id)}`));
  for (const el of elements) {
    const tag = el.localName;
    if (tag === "link") continue;
    const svg = el.namespaceURI === SVG_NS;
    const ectx = svg ? { ...ctx, localRef } : ctx;
    for (const { name, value } of [...el.attributes]) {
      if (name === "id" || name.startsWith("data-oi-")) continue;
      let v = value;
      if (name === "class") {
        const kept = [...new Set(value.split(/\s+/))].filter((c) => c && c !== "darkMode" && !(c === "dark" && /^(?:html|body)$/.test(tag)) && env.keepClass(c)).map(styles.rename);
        while (kept.length && isBad(kept.join(" "), ctx)) kept.splice(Math.max(0, kept.findLastIndex((c) => /\d/.test(c))), 1);
        v = kept.join(" ") || null;
      } else if (name === "for") v = present.has(value) ? named(value) : null;
      else if (name === "style") v = styles.inlineStyle(svg ? toRefs(value) : value, base, ectx.localRef) || null;
      else if (IDREFS.has(name) || DROPPED.has(name)) v = null;
      else if (PROSE.has(name)) v = prose(value, el);
      else if (tag === "a" && !svg && name === "href") v = link(value);
      else if (tag === "a" && name === "target") v = null;
      else if (tag === "use" && /href$/.test(name)) v = localRef(toRefs(value)) ? toRefs(value) : null;
      else if ((tag === "img" || (svg && tag === "image")) && /^(?:src|href|xlink:href)$/.test(name)) v = styles.imageUrl(value, base);
      else if (name === "name") v = CHOICE.has(el.getAttribute("type")) ? named(value) : null;
      else if (name === "value") v = tag === "button" || /^(?:button|submit|reset)$/.test(el.getAttribute("type")) ? prose(value, el) : tag === "progress" || tag === "meter" ? "0" : null;
      else if (name === "aria-valuenow") v = "0";
      else if (name === "type" && tag === "button") v = "button";
      else if (name.startsWith("_ng")) v = "";
      else {
        if (svg && EFFECT_NAMES.has(name) && !isFixed(el, name, value)) v = named(value);
        else if (svg) v = name === "font-family" ? licensedFamilies(value) : styles.renameVars(toRefs(value));
        if (!isFixed(el, name, v)) v = null;
      }
      const kinds = new Set();
      if (v !== null) {
        attrKinds(el, name, v, ectx, kinds);
        attrTextKinds(el, name, v, ectx, kinds);
      }
      if (v === null || kinds.size) el.removeAttribute(name);
      else if (v !== value) el.setAttribute(name, v);
    }
    if (tag === "a" && !svg && el.getAttribute("href")?.startsWith("/")) el.setAttribute("target", "_top");
    if (tag === "img" && !el.hasAttribute("src")) el.setAttribute("src", ctx.blank);
    if (tag === "animate" || tag === "animateTransform") {
      const kinds = new Set();
      elementKinds(el, kinds, ectx);
      if (kinds.size) el.remove();
    }
  }
}

const isBad = (v, ctx) => {
  const kinds = new Set();
  textKinds(v, kinds, { build: ctx.build, own: ctx.own });
  return kinds.size > 0;
};

function scrubFields(doc) {
  for (const el of all(doc, "textarea, [contenteditable]:not([contenteditable=false])")) el.textContent = "";
}

export function buildPage(dom, env) {
  const doc = dom.window.document;
  const { styles, base, title, wires, dark, own } = env;
  scrubFields(doc);
  for (const el of all(doc, "title")) el.remove();
  const cache = new WeakMap();
  const regions = (el) => {
    if (!cache.has(el)) cache.set(el, regionOf(el, env.personLinks));
    return cache.get(el);
  };
  scrubElements(doc);
  doc.normalize();
  for (const el of doc.querySelectorAll("*")) if (el.getAttributeNames().some((n) => PROSE.has(n) || n === "value")) regions(el);
  scrubRuns(doc, env.say, regions);
  scrubAttributes(doc, doc, { ...env, prose: (v, el) => env.say(v, { ...regions(el), icon: false, calendar: false, emoji: false }) });
  settleRuns(doc, own, env.isListed);
  addWires(wires);
  const dead = markDead(doc);
  const make = (tag, attrs = {}, text = "") => {
    const el = doc.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    el.textContent = text;
    return el;
  };
  doc.head.prepend(make("meta", { charset: "utf-8" }), make("script", {}, BOOT_TEXT), make("meta", { name: "viewport", content: "width=device-width, initial-scale=1" }), make("title", {}, title));
  doc.head.append(make("style", {}, `${WIRE_CSS}${CHART_CSS}`));
  if (dark) doc.documentElement.classList.add("oi-dark");
  let html = dom.serialize();
  let last = parse(html);
  for (let i = 0; i < MAX_ROUNDS && last.serialize() !== html; i++) {
    html = last.serialize();
    last = parse(html);
  }
  return { html: html.startsWith("<!DOCTYPE html>") ? html : `<!DOCTYPE html>${html}`, dead, left: env.leftovers(last.window.document) };
}

export function scrubSvgFile(text, env) {
  let dom;
  try {
    dom = parse(text, { xml: true });
  } catch {
    return null;
  }
  const doc = dom.window.document;
  doc.doctype?.remove();
  dropComments(doc);
  if (doc.documentElement?.localName !== "svg" || doc.documentElement.namespaceURI !== SVG_NS) return null;
  if (!env.isReviewed(doc.documentElement)) return null;
  inlinePaint(doc.documentElement);
  scrubElements(doc);
  const say = (v) => env.say(v, {});
  for (const el of all(doc, "*"))
    for (const n of [...el.childNodes]) if (n.nodeType === 3 || n.nodeType === 4) n.replaceWith(LABELLED_SVG.has(el.localName) ? say(n.data) : "");
  scrubAttributes(doc, doc, { ...env, base: undefined, prose: say, link: () => null });
  return dom.serialize();
}
