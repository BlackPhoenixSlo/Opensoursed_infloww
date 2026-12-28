import { HTML_NS } from "./markup-policy.mjs";

const CLOSE_WORDS = /^(?:close|cancel|×|done|dismiss)$/i;
const CLOSE_CLASS = /(?:^|\s)(?:lf-close|close-modal|btn-close)(?=\s|$)/;
const BUTTON = "button, [role=button]";
const PRESSED = `a, ${BUTTON}`;
const MODAL = ".cdk-overlay-pane, mat-dialog-container, [role=dialog]";
const BACKDROP = ".cdk-overlay-backdrop";
const ACTIVE = "[aria-selected=true], .active, .mdc-tab--active";
const HEADER = "app-header";
const HOME = "home";
export const WIRE_LABELS = ["Close", "Open", "Toggle"];
const NO_CHILDREN = new Set(["img", "input", "br", "hr", "wbr", "col", "textarea", "select", "table", "thead", "tbody", "tfoot", "tr", "colgroup"]);
const CONTROLS = 'button, [role=button], [role=menuitem], [role=tab], a[href="#"], input[type=submit], input[type=button]';

export const WIRE_CSS =
  ".oi-state-link{position:absolute;top:0;right:0;bottom:0;left:0;z-index:3}:where(:has(> .oi-state-link)){position:relative}button > .oi-state-link ~ *{pointer-events:none}.oi-state-backdrop{position:fixed;top:0;right:0;bottom:0;left:0;z-index:1}.oi-dead{cursor:default}";

function find(doc, selector) {
  try {
    return selector ? doc.querySelector(selector) : null;
  } catch {
    return null;
  }
}

function findAll(doc, selector) {
  try {
    return [...doc.querySelectorAll(selector)];
  } catch {
    return [];
  }
}

const clicksOf = (recipe) => (recipe?.click ?? []).filter((c) => !c.startsWith("key:"));
const near = (a, b) => a.contains(b) || b.contains(a);

function backWires(doc, recipe, opener, toFrom) {
  const toggle = find(doc, opener);
  const active = toggle?.closest(ACTIVE);
  const reset = /^(?:key:|nav$)/.test(recipe.reset ?? "nav") ? null : find(doc, recipe.reset);
  const labelled = (b) => CLOSE_WORDS.test(b.textContent.trim()) || CLOSE_WORDS.test((b.getAttribute("aria-label") || "").trim()) || CLOSE_CLASS.test(b.getAttribute("class") || "");
  const closes = [...doc.querySelectorAll(BUTTON)].filter((b) => b.closest(MODAL) && labelled(b) && !b.disabled && !(reset && near(b, reset)));
  const shades = [...doc.querySelectorAll(BACKDROP)];
  const shade = shades.length ? shades : (recipe.reset ?? "nav") === "nav" || active ? [] : [doc.body];
  return [
    ...shade.map((el) => [el, "oi-state-backdrop", toFrom, "Close"]),
    ...(reset ? [[reset, "oi-state-link", toFrom, "Close"]] : []),
    ...closes.map((el) => [el, "oi-state-link", toFrom, "Close"]),
    ...(toggle ? [[toggle, "oi-state-link", toFrom, "Toggle"]] : []),
  ];
}

export function planOpeners(rows, recipes) {
  const states = rows.filter((r) => r.kind === "state");
  return states.map(({ id, parent, variant }) => {
    const clicks = clicksOf(recipes[id]);
    const prefix = JSON.stringify(clicks.slice(0, -1));
    const via = clicks.length > 1 ? states.find((o) => o.id !== id && o.parent === parent && JSON.stringify(clicksOf(recipes[o.id])) === prefix)?.id : undefined;
    return { id, parent, variant, recipe: recipes[id], from: via ?? parent, opener: clicks.length > 1 && !via ? clicks[0] : clicks.at(-1) };
  });
}

export function lookUp(doc, opener) {
  const el = find(doc, opener);
  if (!el) return null;
  const at = [];
  for (let n = el; n.parentElement; n = n.parentElement) at.unshift([...n.parentElement.children].indexOf(n));
  return { key: at.join(), inHeader: Boolean(el.closest(HEADER)), tab: el.matches(ACTIVE) ? -1 : [...(el.parentElement?.children ?? [])].findIndex((c) => c.matches(ACTIVE)) };
}

export function planWires(ids, states, href) {
  const plans = new Map(ids.map((id) => [id, []]));
  const add = (id, use) => plans.get(id).push(use);
  const open = (id, s, ok = () => true) =>
    add(id, (doc) => {
      const el = find(doc, s.opener);
      return el && ok(el) ? [[el, "oi-state-link", href(s.id), "Open"]] : [];
    });
  const opened = [];
  const unwired = [];
  for (const s of states) {
    const wired = s.recipe && s.at && !opened.some((o) => o.from === s.from && o.at.key === s.at.key);
    if (wired) opened.push(s);
    else unwired.push(s.id);
    if (!s.recipe) {
      if (!s.variant) add(s.id, (doc) => [[doc.body, "oi-state-backdrop", href(s.parent), "Close"]]);
      continue;
    }
    add(s.id, (doc) => backWires(doc, s.recipe, s.opener, href(s.from)));
    if (s.at?.tab >= 0)
      add(s.id, (doc) => {
        const el = find(doc, s.opener);
        const tab = el?.matches(ACTIVE) && el.parentElement.children[s.at.tab];
        return tab ? [[tab, "oi-state-link", href(s.from), "Open"]] : [];
      });
  }
  for (const s of opened) open(s.from, s);
  for (const o of states) for (const s of opened) if (s !== o && s.from === o.from) open(o.id, s);
  for (const id of ids) for (const s of opened) if (s.id !== id && s.from === HOME && s.at.inHeader) open(id, s, (el) => el.closest(HEADER));
  return { wiresFor: (id, doc) => plans.get(id).flatMap((use) => use(doc)), unwired };
}

const labelText = (v) => v.replace(/^[^\p{L}]+/u, "").replace(/\s+/g, " ").trim().toLowerCase();
const globOf = (glob) => new RegExp(`^${glob.split("*").map((s) => s.replace(/[^\w/-]/g, "\\$&")).join(".*")}$`);

const isLabels = (v) => v !== null && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length > 0 && Object.entries(v).every(([label, id]) => labelText(label) && typeof id === "string");

export const isLinkList = (d) =>
  Array.isArray(d) &&
  d.every((r) => typeof r?.sel === "string" && (r.pages === undefined || (Array.isArray(r.pages) && r.pages.every((g) => typeof g === "string"))) && ["to", "labels", "drop"].filter((k) => k in r).length === 1 && ("labels" in r ? isLabels(r.labels) : typeof (r.to ?? r.drop) === "string"));

export function planLinks(rules, ids, href) {
  const links = rules.flatMap(({ pages = ["*"], sel, to, drop, labels = { "": to } }) =>
    Object.entries(labels).map(([label, id]) => ({ sel, label: labelText(label), id, drop, pages: pages.map(globOf), name: label ? `${sel} "${label}"` : sel, used: false })),
  );
  const problems = rules.flatMap(({ pages = [], sel }) => pages.filter((g) => !ids.some((id) => globOf(g).test(id))).map((g) => `${sel}: no page fits ${g}`));
  for (const l of links) if (!l.drop && !ids.includes(l.id)) problems.push(`${l.name}: ${l.id} is no captured page`);
  const linksFor = (page, doc, planned, isRouted) => {
    const hosts = planned.filter(([, cls]) => cls !== "oi-state-backdrop").map(([el]) => wireHost(el));
    const isTaken = (host) => (host.localName === "a" && isRouted(host)) || hosts.some((h) => h === host || (h.matches(PRESSED) && h.contains(host)));
    const here = links.filter((l) => l.pages.some((g) => g.test(page)));
    for (const l of here.filter((l) => l.drop))
      for (const el of findAll(doc, l.sel)) {
        l.used = true;
        el.classList.remove(l.drop);
      }
    return here.filter((l) => !l.drop).flatMap((l) =>
      findAll(doc, l.sel).filter((el) => labelText(el.textContent).startsWith(l.label) && !isTaken(wireHost(el))).map((el) => {
        hosts.push(wireHost(el));
        l.used = true;
        return [el, "oi-state-link", href(l.id), "Open"];
      }),
    );
  };
  return { linksFor, problems, targets: () => new Set(links.filter((l) => l.used).map((l) => l.id)), unused: () => links.filter((l) => !l.used).map((l) => `${l.name}: wires nothing`) };
}

function hostOf(el) {
  let host = el;
  if (el.localName === "tr") host = el.querySelector("td, th") ?? el;
  while (host.parentNode?.nodeType === 1 && (host.namespaceURI !== HTML_NS || NO_CHILDREN.has(host.localName))) host = host.parentNode;
  return host;
}

const wireHost = (el) => el.closest("a, button") ?? hostOf(el);

export function addWires(list) {
  const taken = new Set();
  for (const [el, cls, href, label] of list) {
    if (!el.isConnected) continue;
    const host = wireHost(el);
    if (taken.has(host)) continue;
    taken.add(host);
    if (host.localName === "a") {
      host.setAttribute("href", href);
      host.setAttribute("target", "_top");
      continue;
    }
    const a = el.ownerDocument.createElement("a");
    for (const [k, v] of [["class", cls], ["href", href], ["target", "_top"], ["aria-label", label]]) a.setAttribute(k, v);
    host.prepend(a);
  }
}

export function markDead(doc) {
  let dead = 0;
  const live = new Set(doc.querySelectorAll("a[target=_top]"));
  const holders = new Set();
  const beside = new Set();
  for (const a of live) {
    if (a.classList.contains("oi-state-link")) beside.add(a.parentElement);
    for (let n = a; n && !holders.has(n); n = n.parentElement) holders.add(n);
  }
  const isInside = (el) => el && (live.has(el) || isInside(el.parentElement));
  for (const el of doc.querySelectorAll(CONTROLS)) {
    if (holders.has(el) || isInside(el) || beside.has(el.parentElement)) continue;
    el.classList.add("oi-dead");
    dead++;
  }
  return dead;
}

export function tagHooks(doc, { names }) {
  const imageOf = (el) => (el.localName === "img" ? el : (el.querySelector("img") ?? el));
  const naming = (el) => ["alt", "title", "src"].some((a) => names.some((n) => (el.getAttribute(a) || "").toLowerCase().includes(n)));
  const avatars = [...doc.querySelectorAll(`${HEADER} .user-avatar-wrapper, app-create-post .create-post-body > img`)].map(imageOf).concat([...doc.querySelectorAll("img")].filter(naming));
  for (const el of avatars) el.setAttribute("data-oi-avatar", "");
  (doc.querySelector("nav, [role=navigation]") ?? doc.querySelector(HEADER))?.setAttribute("data-oi-nav", "");
}
