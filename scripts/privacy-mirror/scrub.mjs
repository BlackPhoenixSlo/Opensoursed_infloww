import { decodedViews } from "./dom.mjs";
import { COUNT_FIELDS, CSS_ATTRS, CUSTOM_ELEMENT, HTML_NS, isStyle, words } from "./markup-policy.mjs";
import { isPickerText, isUiText } from "./ui-text.mjs";

export const PLACEHOLDER = { username: "yourmodel", name: "Your Model", email: "model@example.com", fan: "fan1", fanName: "Fan 1" };
export const FAN_INDEX = "[1-9]\\d{0,2}";
export const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const flexRe = (s) => esc(s).replace(/ /g, "\\s+");
const squash = (s) => s.replace(/\s+/g, " ");
export const BRL = /(?:R\$|BRL)\s*[-−–+]?\s*\d[\d.]*(?:,\d+)?|\d[\d.]*(?:,\d+)?\s*(?:R\$|BRL)(?![\p{L}\p{N}_]|\s*[-−–+]?\s*\d)/giu;
export const UUID = /(?<![\da-f])[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}(?![\da-f])/gi;
export const isFakeUuid = (u) => /^12345678-1234-1234-1234-(?=\d{12}$)0+[1-9]\d{0,3}$/.test(u);
const fakeUuid = (n) => `12345678-1234-1234-1234-${String(n).padStart(12, "0")}`;
export const EMAIL = /[\w.%+-]{1,64}@[a-z0-9][\w-]*(?:\.[\w-]+)*\.[a-z]{2,}/gi;

const CREDENTIAL = /\beyJ[\w-]+\.[\w-]+\.[\w-]+|\bbearer\s+[\w.+/=-]+|(?<![\w-])[a-f0-9]{32,}(?![\w-])/i;
const BASE64 = /(?<![\w-])[A-Za-z0-9+/_-]{40,}={0,2}(?![\w-])/g;
export const hasCredential = (value, opaque = true) => decodedViews(value).some((v) => {
  const plain = v.normalize("NFKC").replace(/[\p{Cf}\u00ad]/gu, "");
  return CREDENTIAL.test(plain) || (opaque && [...plain.matchAll(BASE64)].some(([token]) =>
    /[A-Z]/.test(token) && /[a-z]/.test(token) && /[0-9+=]/.test(token)));
});

const SITE_HOST = /^(?:www\.)?privacy\.com\.br$/i;
export function sitePath(v, base) {
  let u;
  try {
    u = new URL(v.trim(), base);
  } catch {
    return null;
  }
  if (!/^https?:$/.test(u.protocol) || !SITE_HOST.test(u.hostname)) return null;
  return u.pathname.replace(/\/+$/, "").toLowerCase() || "/";
}

const hasWord = (token, word) => `-${token.toLowerCase().replace(/_/g, "-")}-`.includes(`-${word}-`);
const elementWords = (el) => [...(el.classList || [])].concat(CUSTOM_ELEMENT.test(el.localName) ? [el.localName] : []);
const isAvatar = (el) => {
  for (let e = el; e?.nodeType === 1; e = e.parentNode) if (elementWords(e).some((t) => hasWord(t, "avatar"))) return true;
  return false;
};

const TEXT_RULES = [
  ["session", ["session", "location", "device"]],
  ["bank", ["payout", "tax", "bank"]],
  ["rank", ["profile-card--rank"]],
  ["name", ["display-name", "name-line", "cover-card-name", "cover-card-stacked-name", "recent-profiles--name", "recently-viewed-item"]],
  ["handle", ["username", "cover-card-stacked-profile"]],
  ["list", ["list-name"]],
  ["bio", ["bio", "about"]],
  ["note", ["note", "notes"]],
  ["text", ["message", "post-text", "post-content", "notification-item--preview"]],
];
export const ruleOf = (el) => {
  const tokens = elementWords(el);
  return TEXT_RULES.find(([, ws]) => ws.some((w) => tokens.some((t) => hasWord(t, w))))?.[0];
};
const ruleAbove = (node) => {
  for (let e = node.parentNode; e?.nodeType === 1; e = e.parentNode) {
    const r = ruleOf(e);
    if (r) return r;
  }
};
const LOREM = ["Lorem ipsum", "Lorem ipsum dolor sit amet.", "Lorem ipsum dolor sit amet, consectetur adipiscing elit.", "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod tempor incididunt ut labore et dolore magna aliqua."];
const lorem = (s) => LOREM[[...s].length <= 14 ? 0 : [...s].length <= 40 ? 1 : [...s].length <= 100 ? 2 : 3];
const LOREM_KINDS = words("text bio list note");
const BLANK_KINDS = words("session bank rank");
const PLACEHOLDER_TEXT = new RegExp(`^(?:@?${esc(PLACEHOLDER.username)}|${esc(PLACEHOLDER.name)}|@?fan${FAN_INDEX}|Fan ${FAN_INDEX})$`, "i");

const LONE_HANDLE = /^@[\w.-]+$/;
const isLongText = (t) => t.length >= 20 || t.split(/\s+/).filter((w) => /\p{L}/u.test(w)).length >= 3;
const elementPath = (el) => {
  const parts = [];
  for (let e = el; e?.nodeType === 1; e = e.parentNode) parts.unshift(`${e.localName}${[...(e.classList || [])].map((c) => `.${c}`).join("")}`);
  return parts.join(">");
};

const NOT_PROFILES = words("help ajuda auth login checkout me");
const HANDLES = /(?:^|[^\w.%+-])@([\w.]*\w)/g;
const NOT_PEOPLE = new RegExp(`^(?:@?fan ?${FAN_INDEX}|fan|your|model|yourmodel|your model|username|help|ajuda|camera|topshare)$`);
export function collectPeople(docs, identityValues, baseOf, routeWords) {
  const people = new Map();
  let next = 2;
  const isIdentity = (k) => !/[\p{L}\p{N}_]/u.test(identityValues.reduce((acc, i) => acc.replaceAll(i, ""), k));
  const add = (v, num) => {
    const k = squash(v.trim().replace(/^@/, "")).toLowerCase();
    if (k.length < 2 || !/\p{L}/u.test(k) || NOT_PEOPLE.test(k) || isIdentity(k) || isUiText(v.trim())) return null;
    if (!people.has(k)) people.set(k, num ?? next++);
    return people.get(k);
  };
  for (const { entry, dom } of docs) {
    const doc = dom.window.document;
    const { SHOW_ELEMENT, SHOW_TEXT } = dom.window.NodeFilter;
    const walker = doc.createTreeWalker(doc, SHOW_ELEMENT | SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.nodeType === n.TEXT_NODE) {
        if (/^(?:script|style)$/.test(n.parentNode?.localName)) continue;
        for (const m of n.data.matchAll(HANDLES)) add(m[1]);
        const rule = n.data.trim() && ruleAbove(n);
        if (rule === "name" || rule === "handle") add(n.data);
      } else if (n.localName === "a" && n.hasAttribute("href")) {
        const segs = sitePath(n.getAttribute("href"), baseOf(entry))?.split("/").filter(Boolean) || [];
        const seg = segs[0] === "profile" ? segs[1] : !NOT_PROFILES.has(segs[0]) && !routeWords.has(segs[0]) && segs[0];
        const num = seg && (segs[0] === "profile" ? /^[\w.]*\w$/ : /^\w+$/).test(seg) ? add(seg) : null;
        if (num === null) continue;
        for (const v of [n.getAttribute("title"), n.getAttribute("aria-label"), ...[...n.querySelectorAll("img[alt]")].map((i) => i.getAttribute("alt"))]) add(v || "", num);
        const texts = doc.createTreeWalker(n, SHOW_TEXT);
        for (let t = texts.nextNode(); t; t = texts.nextNode()) add(t.data, num);
      } else if (n.localName === "img" && n.getAttribute("alt") && isAvatar(n)) add(n.getAttribute("alt"));
    }
  }
  return people;
}

const LETTER_AFTER = "(?!\\p{L})";
const DIGIT_AFTER = "(?![\\p{L}\\p{N}])";
const keysRe = (keys, after = LETTER_AFTER) => {
  if (!keys.length) return null;
  const sorted = [...keys].sort((a, b) => b.length - a.length || (a < b ? -1 : 1));
  return new RegExp(`(?<!\\p{L})(@?)(${sorted.map(flexRe).join("|")})${after}`, "giu");
};

export function makeSwap(creator, fan, people) {
  const identity = [
    [creator.username, PLACEHOLDER.username],
    [creator.displayName, PLACEHOLDER.name],
    [fan.username, PLACEHOLDER.fan],
    [fan.displayName, PLACEHOLDER.fanName],
  ].sort((a, b) => b[0].length - a[0].length);
  const values = identity.map(([from]) => from.toLowerCase());
  const keys = [...people.keys()];
  const wrapped = keysRe(keys.filter((k) => values.some((v) => k.includes(v))), DIGIT_AFTER);
  const rest = keysRe(keys.filter((k) => !values.some((v) => k.includes(v))), DIGIT_AFTER);
  const res = identity.map(([from, to]) => [new RegExp(`(?<!\\p{L})${flexRe(from)}${/\d$/.test(to) ? DIGIT_AFTER : LETTER_AFTER}`, "giu"), to]);
  const person = (_, at, k) => (at ? `@fan${people.get(squash(k).toLowerCase())}` : `Fan ${people.get(squash(k).toLowerCase())}`);
  const swap = (s) => {
    const v = res.reduce((acc, [re, to]) => acc.replace(re, to), wrapped ? s.replace(wrapped, person) : s);
    return rest ? v.replace(rest, person) : v;
  };
  return { swap, peopleRe: keysRe(keys) };
}

const FAKE_DIGITS = "1234567890".repeat(4);
const fakeDigits = (d) => (/^0+$/.test(d) ? d : FAKE_DIGITS.slice(0, d.length));
export const isFakeDigits = (d) => /^0+$/.test(d) || FAKE_DIGITS.startsWith(d);
const MONTHS = "janeiro|fevereiro|março|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro";
export const DATE_TOKEN = new RegExp(`(?<![\\p{L}\\d_]|\\d[-./])(?:\\d{1,2}:\\d\\d(?::\\d\\d)?(?:\\s*[ap]m)?|\\d{1,2}\\s*[ap]m|\\d{1,2} de (?:${MONTHS}))(?![\\p{L}\\d_]|[-./]\\d)`, "giu");
const VERBATIM_NUMBER = `${DATE_TOKEN.source}|(?<![\\d\\-./(),]|\\d\\s)\\d{1,2}(?![\\d\\-/()]|[.,]\\d|\\s\\d)`;
const FAN_TOKEN = `(?<![\\p{L}\\p{N}_])(?:Fan |@?fan)${FAN_INDEX}(?!\\p{N})`;
const NUMBER_PART = new RegExp(`(${FAN_TOKEN})|(${BRL.source})|(${VERBATIM_NUMBER})|\\d+`, "giu");
const zeroOf = (cp) => {
  while (/\p{Nd}/u.test(String.fromCodePoint(cp - 1))) cp--;
  return cp;
};
export const asciiDigits = (s) => s.replace(/(?![0-9])\p{Nd}/gu, (d) => String((d.codePointAt(0) - zeroOf(d.codePointAt(0))) % 10));
export const fakeNumbers = (s) => asciiDigits(s).replace(NUMBER_PART, (m, fan, money, keep) => (fan || keep ? m : money ? m.replace(/\d+/g, fakeDigits) : fakeDigits(m)));
export const fakeEmails = (s) => s.replace(EMAIL, () => PLACEHOLDER.email);

const kebab = (s) => s.replace(/([a-z\d])([A-Z])/g, "$1-$2").replace(/_/g, "-").toLowerCase();
const COUNT_WORDS = [...new Map([...COUNT_FIELDS].map((f) => [kebab(f), f]))].sort((a, b) => b[0].length - a[0].length);
const countField = (el) => {
  const tokens = elementWords(el).map(kebab);
  return COUNT_WORDS.find(([w]) => tokens.some((t) => hasWord(t, w)))?.[1];
};
const fieldAbove = (node) => {
  for (let e = node.parentNode; e?.nodeType === 1; e = e.parentNode) {
    const field = countField(e);
    if (!field) continue;
    const money = [...e.textContent.matchAll(BRL)].length;
    return (money ? money === 1 : e.textContent.match(/\d[\d.,]*/g).length === 1) ? [e, field, money > 0] : undefined;
  }
};
const AMOUNT_ACROSS = /(?:R\$|BRL)[\s\0]*[-−–+]?[\s\0]*(?:\d[\d.\0]*,\0*\d+|\d[\d.]*(?:\0*,\0*\d+)?)/giu;
function fakeAmounts(texts) {
  const starts = [];
  let at = 0;
  for (const n of texts) {
    starts.push(at);
    at += n.data.length + 1;
  }
  const joined = texts.map((n) => n.data).join("\0");
  const chars = joined.split("");
  const amounts = [];
  for (const m of joined.replace(DATE_TOKEN, (d) => "\x01".repeat(d.length)).matchAll(AMOUNT_ACROSS)) {
    for (const run of m[0].matchAll(/\d[\d\0]*/g)) {
      const fake = fakeDigits(run[0].replaceAll("\0", ""));
      let k = 0;
      for (let j = 0; j < run[0].length; j++) if (run[0][j] !== "\0") chars[m.index + run.index + j] = fake[k++];
    }
    amounts.push(texts.filter((n, i) => starts[i] < m.index + m[0].length && starts[i] + n.data.length > m.index));
  }
  const out = chars.join("");
  texts.forEach((n, i) => {
    const v = out.slice(starts[i], starts[i] + n.data.length);
    if (v !== n.data) n.data = v;
  });
  return amounts;
}
export function countTemplates(doc) {
  const texts = [];
  const walker = doc.createTreeWalker(doc.body ?? doc, doc.defaultView.NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) if (n.parentNode.namespaceURI === HTML_NS && !isStyle(n.parentNode) && n.data.trim()) texts.push(n);
  const amounts = fakeAmounts(texts);
  const tagged = [];
  for (const n of texts) {
    const above = /\d/.test(n.data) && fieldAbove(n);
    if (!above) continue;
    const [el, field, amount] = above;
    el.setAttribute("data-oi-count", field);
    if (!tagged.includes(el)) tagged.push(el);
    if (!amount) n.data = n.data.replace(/\d+/g, fakeDigits);
  }
  const loose = amounts.filter((nodes) => !nodes.some((n) => tagged.some((el) => el.contains(n)))).length;
  return { tagged: tagged.length, loose };
}

export function scrubIdentity(raw, swap) {
  for (const view of decodedViews(raw)) {
    const safe = fakeEmails(swap(view));
    if (safe !== view) return safe;
  }
  return raw;
}

const ID_RUN_AT = /(?<![\d.])\d{6,}(?!\d|\.\d)/;
const hasIdRun = (v) => ID_RUN_AT.test(asciiDigits(v).replace(UUID, (u) => (isFakeUuid(u) ? "" : u)));
const COLOUR = /#(?:[\da-f]{8}|[\da-f]{6}|[\da-f]{3,4})(?![\w-])|\b(?:rgba?|hsla?)\((?:\s*[+-]?\d{1,3}(?!\d)(?:\.\d+)?(?:%|deg|turn|rad)?\s*[,/]?)*\)/gi;
const STATIC_REF = /url\("\/privacy-mirror\/static\/[\w./-]*"\)/g;
export function dropIds(name, value) {
  if (!hasIdRun(value)) return value;
  if (name === "class") return value.split(/\s+/).filter((t) => t && !hasIdRun(t)).join(" ");
  if (name === "style") return value.split(";").filter((d) => !hasIdRun(d.replace(COLOUR, "").replace(STATIC_REF, ""))).join(";");
  return "";
}

const ID_REF = /^(?:for|aria-(?:labelledby|describedby|controls|owns|activedescendant|details|errormessage|flowto))$/;
export const isIdRef = (name, value) => (/^(?:xlink:)?href$/.test(name) ? value.startsWith("#") : ID_REF.test(name) || CSS_ATTRS.has(name));
const NG_ID = /(_ng(?:content|host)-([a-z]+)-c)(\d+)/g;
export function shortNgIds(doc) {
  const ids = new Map();
  const short = (v) => v.replace(NG_ID, (_, head, app, n) => {
    const k = `${app}-${n}`;
    if (!ids.has(k)) ids.set(k, ids.size + 1);
    return head + ids.get(k);
  });
  const els = [...doc.querySelectorAll("*")];
  for (const el of els) {
    const renamed = [...el.attributes].filter((a) => short(a.name) !== a.name);
    for (const a of renamed) el.removeAttributeNode(a);
    for (const a of renamed) el.setAttribute(short(a.name), a.value);
  }
  for (const el of els) {
    for (const a of el.attributes) if (CSS_ATTRS.has(a.name)) a.value = short(a.value);
    if (isStyle(el)) el.textContent = short(el.textContent);
  }
}

export function fakeIds(doc) {
  const ids = new Map();
  for (const el of doc.querySelectorAll("[id]")) {
    const id = el.getAttribute("id").replace(UUID, (u) => {
      const k = u.toLowerCase();
      if (!isFakeUuid(k) && !ids.has(k)) ids.set(k, fakeUuid(ids.size + 1));
      return ids.get(k) ?? u;
    });
    el.setAttribute("id", id);
  }
  if (!ids.size) return;
  const fake = (v) => v.replace(UUID, (u) => ids.get(u.toLowerCase()) ?? u);
  for (const el of doc.querySelectorAll("*")) {
    for (const a of [...el.attributes]) if (isIdRef(a.name, a.value)) a.value = fake(a.value);
    if (isStyle(el)) el.textContent = fake(el.textContent);
  }
}

export const PROSE_ATTRS = words("title alt label placeholder abbr aria-label aria-description aria-roledescription aria-valuetext aria-placeholder");
const KEEP_INPUT_VALUE = words("checkbox radio submit button reset");
const isEditable = (el) => el.hasAttribute("contenteditable") && el.getAttribute("contenteditable").toLowerCase() !== "false";
export function clearFields(el) {
  if (el.localName === "input" && !KEEP_INPUT_VALUE.has((el.getAttribute("type") || "text").toLowerCase())) el.removeAttribute("value");
  if (el.localName === "textarea" || isEditable(el)) el.textContent = "";
}

export function scrubText(raw, rule, ctx, parent, attr) {
  if (hasCredential(raw)) return "";
  const v = scrubIdentity(raw, ctx.swap);
  const t = v.trim();
  if (!t) return v;
  const candidate = t.replace(EMAIL, "").trim();
  const shortName = /^\p{Lu}\p{Ll}+ \p{Lu}\p{Ll}+$/u.test(candidate) && !PLACEHOLDER_TEXT.test(candidate);
  if (!rule && !isUiText(candidate) && !isPickerText(candidate, parent) && !LONE_HANDLE.test(candidate) && ((candidate && isLongText(raw.replace(EMAIL, "").trim())) || shortName)) ctx.unreviewed.add(`${elementPath(parent)}${attr ? `@${attr}` : ""}`);
  if (BLANK_KINDS.has(rule)) return isUiText(candidate) ? v : "";
  if (LOREM_KINDS.has(rule) && !PLACEHOLDER_TEXT.test(t)) return v.replace(t, () => lorem(raw.trim()));
  return fakeNumbers(fakeEmails(v));
}
