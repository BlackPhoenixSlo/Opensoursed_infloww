import { CUSTOM_ELEMENT, HTML_ELEMENTS, SVG_ELEMENTS } from "./markup-policy.mjs";

export function chartPlaceholders(doc) {
  const canvases = [...doc.getElementsByTagName("canvas")];
  for (const c of canvases) {
    const div = doc.createElement("div");
    for (const { name, value } of c.attributes) if (name !== "width" && name !== "height") div.setAttribute(name, value);
    const size = (n, d) => (/^\d+$/.test(c.getAttribute(n) || "") ? c.getAttribute(n) : d);
    if (!div.hasAttribute("style")) div.setAttribute("style", `width:${size("width", 300)}px;height:${size("height", 150)}px`);
    div.setAttribute("data-oi-chart-placeholder", "");
    c.replaceWith(div);
  }
  return canvases.length;
}

export function dropFirstRun(doc) {
  for (const t of doc.querySelectorAll(".onboarding-tour[role=dialog], .push-banner[role=dialog]")) t.remove();
}

const STILL = ".el-skeleton__item{animation:none!important}";
const AVATAR = "[class*=avatar]";
const DARK_AVATAR = `:is([data-theme=dark],.dark-mode) ${AVATAR},${AVATAR}.dark-mode{--el-fill-color-light:var(--skeleton-base)}`;
export const OWN_CSS = [STILL, DARK_AVATAR];

export function themePlaceholders(doc, blank) {
  const roots = new Map();
  const need = (els, css) => {
    for (const el of els) {
      const root = el.closest(SHADOW);
      if (!roots.has(root)) roots.set(root, new Set());
      roots.get(root).add(css);
    }
  };
  need(doc.querySelectorAll(".el-skeleton.is-animated"), STILL);
  need([...doc.querySelectorAll(AVATAR)].filter((el) => [...el.getElementsByTagName("img")].some((img) => img.getAttribute("src") === blank && img.closest(SHADOW) === el.closest(SHADOW))), DARK_AVATAR);
  for (const [root, rules] of roots) {
    const style = doc.createElement("style");
    style.textContent = [...rules].join("");
    if (root) root.prepend(style);
    else doc.head.append(style);
  }
}

export function darkLogos(doc, blank) {
  const missing = new RegExp(`(?:background-image|content)\\s*:\\s*url\\(\\s*"${blank.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}"\\s*\\)`, "g");
  for (const st of doc.querySelectorAll("style")) {
    const css = st.textContent.replace(/([^{}]*)\{([^{}]*)\}/g, (rule, sel, body) => (DARK_KEY.test(sel) && /logo/i.test(sel) ? `${sel}{${body.replace(missing, "filter:invert(1) hue-rotate(180deg)")}}` : rule));
    if (css !== st.textContent) st.textContent = css;
  }
}

export const THEME_MARKER = "light-mode";
export const APP_WC = ".app-wc";
export const DARK_KEY = /\[data-theme=["']?dark["']?\]|\.dark-mode(?![\w-])/;
export const BOOT_TEXT = `try{if(parent!==window)if(parent.document.documentElement.getAttribute("data-theme")!=="light"){var d=document.documentElement;d.setAttribute("data-theme","dark");d.classList.remove("${THEME_MARKER}");d.classList.add("dark-mode");var e=function(l,f){[].forEach.call(l,f)},a=function(c){c.classList.add("dark-mode")},s=function(n){var r=n.shadowRoot;if(!r||r.__oiDark)return;r.__oiDark=1;e(r.children,a);e(r.querySelectorAll("${APP_WC}"),a);o.observe(r,{childList:true,subtree:true});e(r.querySelectorAll("*"),s)},o=new MutationObserver(function(m){e(m,function(x){e(x.addedNodes,function(n){if(n.nodeType!==1)return;if(n===document.body)n.classList.remove("${THEME_MARKER}");var p=n.parentNode;if(p)if(p.host)a(n);if(n.getRootNode().host){if(n.matches("${APP_WC}"))a(n);e(n.querySelectorAll("${APP_WC}"),a)}s(n)})})});o.observe(d,{childList:true,subtree:true});document.addEventListener("DOMContentLoaded",function(){e(document.querySelectorAll("*"),s)})}}catch(e){}`;
const LINK_CSS = ".oi-state-link{position:absolute;top:0;right:0;bottom:0;left:0;z-index:3}:has(> .oi-state-link){position:relative}";
const OVERLAY_HOOK = ".dialog-overlay, .el-overlay, .el-overlay-dialog";
const IN_OVERLAY = ":is(.dialog-overlay, .el-overlay, .el-overlay-dialog) > .oi-state-backdrop{position:absolute;top:0;right:0;bottom:0;left:0;z-index:auto}";
const TOP_BAR_HOOK = "header.privacy-header";
const OVERRIDES = `${LINK_CSS}.oi-state-backdrop{position:fixed;top:0;right:0;bottom:0;left:0;z-index:1}${IN_OVERLAY}[data-oi-chart-placeholder]{display:block;background:rgba(128,128,128,.12)}#float-menu--wrapper{height:0!important}${TOP_BAR_HOOK}{z-index:11!important}`;
const TAB_BAR = ".pwt-tab-bar";
const TAB_BAR_KEEP = ".pwt-tab-bar__item--prominent";
const SHADOW = "template[shadowrootmode]";

export const isBoot = (el) => el.localName === "script" && !el.attributes.length && el.textContent === BOOT_TEXT && el.parentNode?.localName === "head";

export function addChrome(doc) {
  const head = doc.head;
  const boot = doc.createElement("script");
  boot.textContent = BOOT_TEXT;
  const charset = head.querySelector(":scope > meta[charset]");
  if (charset) charset.after(boot);
  else head.prepend(boot);
  const style = doc.createElement("style");
  style.id = "privacy-mirror-overrides";
  style.textContent = OVERRIDES;
  head.append(style);
  for (const t of doc.querySelectorAll(SHADOW)) {
    if ([...t.querySelectorAll(TAB_BAR)].some((el) => el.closest(SHADOW) === t)) {
      const hide = doc.createElement("style");
      hide.textContent = `${TAB_BAR}{visibility:hidden!important;background:none!important;border:0!important;box-shadow:none!important}${TAB_BAR_KEEP}{visibility:visible!important}`;
      t.prepend(hide);
    }
    const links = [...t.querySelectorAll(".oi-state-link, .oi-state-backdrop")].filter((a) => a.closest(SHADOW) === t);
    if (!links.length) continue;
    const own = doc.createElement("style");
    own.textContent = `${LINK_CSS}${links.some((a) => a.matches(".oi-state-backdrop")) ? IN_OVERLAY : ""}${links.some((a) => a.parentNode === t && a.matches(".oi-state-link")) ? ":host{position:relative}" : ""}`;
    t.prepend(own);
  }
}

const IDENT = "-?[_a-zA-Z][\\w-]*";
const ONE = `(?:#${IDENT}|\\.${IDENT}|\\[${IDENT}(?:\\*?=(?:${IDENT}|"[^"\\\\]*"))?\\]|:nth-child\\(\\d+\\))`;
const SIMPLE = `(?:${ONE}|:not\\(${ONE}\\))`;
const BASE = `(?:[a-zA-Z][\\w-]*${SIMPLE}*|${SIMPLE}+)`;
const COMPOUND = `${BASE}(?::has\\((?:> )?${BASE}\\))?`;
export const OPENER_FORM = new RegExp(`^${COMPOUND}(?:(?: | > )${COMPOUND})*$`);
export function openerSelector(opener) {
  const sel = opener.match(/^tclick (.+?)(?: \(.*\)| on \/\S*)?$/)?.[1] ?? opener;
  if (!OPENER_FORM.test(sel)) return null;
  const types = [...sel.replace(/"[^"\\]*"|\[[^\]]*\]/g, "[]").matchAll(/(?:^|[ >(])([a-zA-Z][\w-]*)/g)].map((m) => m[1]);
  return types.every((t) => HTML_ELEMENTS.has(t) || SVG_ELEMENTS.has(t) || CUSTOM_ELEMENT.test(t)) ? sel : null;
}
const CLOSE_WORDS = "close|cancel|×|done|fechar|cancelar";
const CLOSE = new RegExp(`^(?:${CLOSE_WORDS})$`, "i");
const MODAL_DISMISS = new RegExp(`^(?:${CLOSE_WORDS}|ok|dismiss)$`, "i");
const MODAL = "[role=dialog]";
const BUTTON = "button, [role=button]";
const ICON = "i.fa-xmark, i.fa-times, svg.fa-xmark, svg.fa-times, [class*=close], [class*=back-button]";
const HTML_NS = "http://www.w3.org/1999/xhtml";
const SHUT = '[hidden], [style*="display: none"], [style*="display:none"]';
const ACTIVE_TAB = "[role=tab][aria-selected=true]";
const NO_CHILDREN = new Set(["img", "input", "br", "hr", "wbr", "col", "textarea", "select"]);

export function stateWires(parentDoc, stateDoc, opener, toState, toParent) {
  const open = opener && parentDoc.querySelector(opener);
  const overlay = stateDoc.body;
  const labelled = (b, re) => re.test(b.textContent.trim()) || re.test((b.getAttribute("aria-label") || "").trim());
  const isClose = (b) => {
    if (b.matches(BUTTON) && labelled(b, CLOSE)) return true;
    if (!b.closest(MODAL)) return false;
    if (b.matches(ICON) && !b.textContent.trim()) return true;
    return b.matches(`${BUTTON}, .btn`) && labelled(b, MODAL_DISMISS);
  };
  const toggle = opener && stateDoc.querySelector(opener);
  const near = (a, b) => a && (a.contains(b) || b.contains(a));
  const found = [...overlay.querySelectorAll(`${BUTTON}, .btn, ${ICON}`)].filter((b) => !near(toggle, b) && !b.closest(SHUT) && isClose(b));
  const closes = found.filter((b) => !found.some((o) => o !== b && o.contains(b)));
  const shades = [...overlay.querySelectorAll(OVERLAY_HOOK)].filter((o) => !o.closest(SHUT) && !o.querySelector(OVERLAY_HOOK));
  return {
    parent: open ? [[open, "oi-state-link", toState, "Open"]] : [],
    state: [
      ...(toggle?.closest(ACTIVE_TAB) ? [] : (shades.length ? shades : closes.some((b) => b.closest(MODAL)) ? [] : [stateDoc.body]).map((el) => [el, "oi-state-backdrop", toParent, "Close"])),
      ...(toggle ? [[toggle, "oi-state-link", toParent, "Toggle"]] : []),
      ...closes.map((el) => [el, "oi-state-link", toParent, "Close"]),
    ],
  };
}

export function siblingWires(states) {
  for (const o of states.filter((x) => x.doc))
    for (const s of states) {
      const el = s !== o && s.from === o.from && o.doc.querySelector(s.opener);
      if (!el) continue;
      const host = el.closest("a") || el;
      if (o.wires.some(([w, cls, , label]) => cls !== "oi-state-backdrop" && label !== "Close" && (w.closest("a") || w).contains(host))) continue;
      for (let i = o.wires.length - 1; i >= 0; i--) {
        const [w, cls, , label] = o.wires[i];
        const close = w.closest("a") || w;
        if (cls === "oi-state-link" && label === "Close" && (close.contains(host) || host.contains(close))) o.wires.splice(i, 1);
      }
      o.wires.push([el, "oi-state-link", s.href, "Open"]);
    }
}

const made = new WeakSet();
export const isWire = (el) => made.has(el);

export function wireHost(el) {
  const anchor = el.closest("a");
  if (anchor) return anchor;
  let host = el.querySelector(`:scope > ${SHADOW}`) || el;
  while (host.parentNode?.nodeType === 1 && (host.namespaceURI !== HTML_NS || NO_CHILDREN.has(host.localName))) host = host.parentNode;
  return host;
}

export function addWires(list) {
  for (const [el, cls, href, label] of list) {
    const host = wireHost(el);
    if (host === el.closest("a")) {
      host.setAttribute("href", href);
      host.setAttribute("target", "_top");
      continue;
    }
    const a = el.ownerDocument.createElement("a");
    for (const [k, v] of [["class", cls], ["href", href], ["target", "_top"], ["aria-label", label]]) a.setAttribute(k, v);
    made.add(a);
    host.prepend(a);
  }
}

const LOGO_HOOK = "#privacy-header--logo-button";
export function logoWires(doc, home) {
  const logo = home && doc.querySelector(LOGO_HOOK);
  return logo && !logo.closest("a") ? [[logo, "oi-state-link", home, "Home"]] : [];
}

export function topBarWires(states, homeKey, homeDoc, docs) {
  const bar = states.filter((s) => s.doc && s.from === homeKey && homeDoc.querySelector(s.opener)?.closest(TOP_BAR_HOOK));
  for (const [doc, wires] of docs)
    for (const { opener, href } of bar) {
      const el = doc.querySelector(opener);
      if (el?.closest(TOP_BAR_HOOK) && !wires.some(([w, cls]) => cls !== "oi-state-backdrop" && (w.contains(el) || el.contains(w)))) wires.push([el, "oi-state-link", href, "Open"]);
    }
}

const AVATAR_HOOK = ".privacy-header--avatar-img";
const BANNER_HOOK = ".profile-banner";
const imageOf = (el) => (el.localName === "img" ? el : el.querySelector("img") || el);
const classWord = (el, ws) => [...el.classList].some((c) => ws.some((w) => `-${c.toLowerCase().replace(/_/g, "-")}-`.includes(`-${w}-`)));

export function tagHooks(doc, { profileRoot, names }) {
  const naming = (el) => ["alt", "title", "src"].some((a) => names.some((n) => (el.getAttribute(a) || "").toLowerCase().includes(n)));
  const rail = doc.querySelector("nav, [role=navigation]");
  const hooked = [...doc.querySelectorAll(AVATAR_HOOK)].map(imageOf);
  const header = hooked.find((el) => !rail?.contains(el) && !el.closest(TOP_BAR_HOOK));
  let avatars = hooked.filter(naming).concat(profileRoot && header ? [header] : []);
  if (!avatars.length) avatars = [...doc.querySelectorAll("img")].filter(naming);
  for (const el of avatars) el.setAttribute("data-oi-avatar", "");
  const banner = profileRoot && (doc.querySelector(BANNER_HOOK) || [...doc.body.querySelectorAll("[class]")].find((el) => classWord(el, ["banner", "cover"])));
  if (banner) imageOf(banner).setAttribute("data-oi-banner", "");
  if (rail) rail.setAttribute("data-oi-nav", "");
  return { avatar: avatars.length > 0, banner: Boolean(banner), rail: Boolean(rail) };
}
