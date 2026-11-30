import { TABS, labelOf } from "./menus.mjs";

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

export const THEME_MARKER = "bright-theme";
export const BOOT_TEXT = `try{if(parent!==window)if(parent.document.documentElement.getAttribute("data-theme")!=="light")document.documentElement.classList.remove("${THEME_MARKER}")}catch(e){}`;
const OVERRIDES = ".oi-state-link{position:absolute;top:0;right:0;bottom:0;left:0;z-index:3}.oi-state-backdrop{position:fixed;top:0;right:0;bottom:0;left:0;z-index:1}:has(> .oi-state-link){position:relative}.back-drop:has(> .oi-state-backdrop){isolation:isolate}.back-drop > .oi-state-backdrop{z-index:-1}[data-oi-chart-placeholder]{display:block;background:rgba(128,128,128,.12)}.transparent-dropdown:focus-within > .dropdown-list,.balance-dropdown:focus-within > .dropdown-list{display:flex!important;z-index:5}.user-account:hover .user-account-dropdown,.user-account:focus-within .user-account-dropdown{display:flex}.media-dropdown:focus-within > .dropdown-list{display:flex!important;z-index:5}.emoji{transition:none!important}";

export const isBoot = (el) => el.localName === "script" && !el.attributes.length && el.textContent === BOOT_TEXT && el.parentNode?.localName === "head";

export function addChrome(doc) {
  const head = doc.head;
  const boot = doc.createElement("script");
  boot.textContent = BOOT_TEXT;
  const charset = head.querySelector(":scope > meta[charset]");
  if (charset) charset.after(boot);
  else head.prepend(boot);
  const style = doc.createElement("style");
  style.id = "fansly-mirror-overrides";
  style.textContent = OVERRIDES;
  head.append(style);
}

const IDENT = "-?[_a-zA-Z][\\w-]*";
const SIMPLE = `(?:#${IDENT}|\\.${IDENT}|\\[${IDENT}(?:\\*?=(?:${IDENT}|"[^"\\\\]*"))?\\]|:nth-child\\(\\d+\\))`;
const BASE = `(?:[a-zA-Z][\\w-]*${SIMPLE}*|${SIMPLE}+)`;
const COMPOUND = `${BASE}(?::has\\((?:> )?${BASE}\\))?`;
export const OPENER_FORM = new RegExp(`^${COMPOUND}(?:(?: | > )${COMPOUND})*$`);
const CLOSE_WORDS = "close|cancel|×|done";
const CLOSE = new RegExp(`^(?:${CLOSE_WORDS})$`, "i");
const MODAL_DISMISS = new RegExp(`^(?:${CLOSE_WORDS}|ok|dismiss)$`, "i");
const SAVE = "save";
const COMMIT_VERBS = `${SAVE}|confirm|apply|submit|create|update`;
const COMMIT = new RegExp(`^(?:${COMMIT_VERBS}|${SAVE} changes)$`, "i");
const NAMED_COMMIT = new RegExp(`^(?:${COMMIT_VERBS})\\s.+$`, "i");
const EMPTY_FOOTER_ACTIONS = ".modal:has(> .modal-footer:empty):not(:has(.modal-body)) > .modal-content > .flex-row.flex-end";
export const MODAL = ".cdk-overlay-container, .back-drop, [role=dialog], .active-modal, .modal-header, .modal-body, .modal-footer, .modal-content";
const BUTTON = "button, [role=button]";
const ICON = "i.fa-xmark, i.fa-times, svg.fa-xmark, svg.fa-times, [class*=close]";
const CLOSER_EXTRA = ".jump-to-latest";
const HTML_NS = "http://www.w3.org/1999/xhtml";
const NO_CHILDREN = new Set(["img", "input", "br", "hr", "wbr", "col", "textarea", "select"]);

export function stateWires(parentDoc, stateDoc, opener, toState, toParent) {
  const open = parentDoc.querySelector(opener);
  if (!open) return null;
  const overlay = stateDoc.querySelector(".cdk-overlay-container") || stateDoc.body;
  const labelled = (b, re) => re.test(b.textContent.trim()) || re.test((b.getAttribute("aria-label") || "").trim());
  const isClose = (b) => {
    if (b.matches(BUTTON) && labelled(b, CLOSE)) return true;
    if (b.matches(CLOSER_EXTRA)) return true;
    if (!b.closest(MODAL)) return false;
    if (b.matches(ICON) && !b.textContent.trim()) return true;
    if (!b.matches(`${BUTTON}, .btn`)) return false;
    if (labelled(b, MODAL_DISMISS)) return true;
    if (b.parentElement.matches(EMPTY_FOOTER_ACTIONS) && labelled(b, NAMED_COMMIT)) return true;
    const area = b.closest(".modal-body, .modal-footer, .modal-header, .modal:not(:has(.modal-body, .modal-footer))");
    if (!area || area.matches(".modal-header")) return false;
    return labelled(b, COMMIT) || ((b.closest(".modal-footer") || b.matches("button[type=submit]")) && labelled(b, NAMED_COMMIT));
  };
  const toggle = stateDoc.querySelector(opener);
  const near = (a, b) => a && (a.contains(b) || b.contains(a));
  const found = [...overlay.querySelectorAll(`${BUTTON}, .btn, ${ICON}`)].filter((b) => !near(toggle, b) && isClose(b));
  const closes = found.filter((b) => !found.some((o) => o !== b && o.contains(b)));
  return {
    parent: [[open, "oi-state-link", toState, "Open"]],
    state: [
      [stateDoc.querySelector(".cdk-overlay-backdrop, .back-drop") || stateDoc.body, "oi-state-backdrop", toParent, "Close"],
      ...(toggle ? [[toggle, "oi-state-link", toParent, "Toggle"]] : []),
      ...closes.map((el) => [el, "oi-state-link", toParent, "Close"]),
    ],
  };
}

export function siblingWires(states) {
  for (const o of states)
    for (const s of states) {
      const el = s !== o && s.parent === o.parent && o.doc.querySelector(s.opener);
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

export function tabSiblingWires(states, { pages, doms, wires, linked }) {
  const covered = (list, el) => list.some(([w, cls]) => cls !== "oi-state-backdrop" && (w.closest("a") || w).contains(el));
  for (const s of states) {
    const scope = TABS.find(([, match]) => match(pages.get(s.parent)));
    const opener = scope && doms.get(s.parent).window.document.querySelector(s.opener);
    const want = opener && labelOf(opener);
    if (!want) continue;
    for (const [key, dom] of doms) {
      const doc = dom.window.document;
      const el = key !== s.parent && !pages.get(key).parentKey && scope[1](pages.get(key)) && doc.querySelector(s.opener);
      const bar = el && doc.querySelector(".tab-nav-item, .tab-nav-item2");
      const list = wires.get(dom) || [];
      if (bar && el.compareDocumentPosition(bar) & doc.defaultView.Node.DOCUMENT_POSITION_FOLLOWING && labelOf(el) === want && !covered(list, el) && !linked(key, el)) wires.set(dom, [...list, [el, "oi-state-link", s.href, "Open"]]);
    }
  }
}

export function addWires(list) {
  for (const [el, cls, href, label] of list) {
    const anchor = el.closest("a");
    if (anchor) {
      anchor.setAttribute("href", href);
      anchor.setAttribute("target", "_top");
      continue;
    }
    let host = el;
    while (host.parentNode?.nodeType === 1 && (host.namespaceURI !== HTML_NS || NO_CHILDREN.has(host.localName))) host = host.parentNode;
    const a = el.ownerDocument.createElement("a");
    for (const [k, v] of [["class", cls], ["href", href], ["target", "_top"], ["aria-label", label]]) a.setAttribute(k, v);
    host.prepend(a);
  }
}

const AVATAR_HOOK = ".user-avatar, .creator-avatar, .default-avatar";
const BANNER_HOOK = ".profile-banner, .profile-banner-image, .default-banner";
const RAIL_HOOK = ".left-side, .side-bar-wrapper";
const TOP_BAR_HOOK = "app-nav-bar-top";
const imageOf = (el) => (el.localName === "img" ? el : el.querySelector("img") || el);
const classWord = (el, ws) => [...el.classList].some((c) => ws.some((w) => `-${c.toLowerCase().replace(/_/g, "-")}-`.includes(`-${w}-`)));

export function tagHooks(doc, { profileRoot, names }) {
  const naming = (el) => ["alt", "title", "src"].some((a) => names.some((n) => (el.getAttribute(a) || "").toLowerCase().includes(n)));
  const rail = doc.querySelector(RAIL_HOOK) || doc.querySelector("nav, [role=navigation]");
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
