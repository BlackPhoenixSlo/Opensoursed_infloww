import { fold, textKinds } from "./kinds.mjs";
import { isInline, words } from "./markup-policy.mjs";
import { plainWords } from "./people.mjs";
import { JOINT, NAMES_CREDENTIAL, PLACEHOLDERS } from "./scrub.mjs";

const LOREM = "lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore et dolore magna aliqua".split(" ");
const MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December";
const DAYS = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday";
const MONTH_YEAR = new RegExp(`^(?:${MONTHS}|[A-Z][a-z]{2}) \\d{4}$`);
const CALENDAR_WORDS = new Set(`${MONTHS}|${DAYS}|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec|Mon|Tue|Wed|Thu|Fri|Sat|Sun|Mo|Tu|We|Th|Fr|Sa|Su|M|T|W|F|S|AM|PM|am|pm`.split("|"));
const LIGATURES = words("add arrow_back arrow_drop_down arrow_forward calendar_today check check_circle chevron_left chevron_right close delete done edit expand_less expand_more help info keyboard_arrow_down keyboard_arrow_left keyboard_arrow_right keyboard_arrow_up menu more_horiz more_vert search settings visibility visibility_off");

const CURRENCY = "(?:\\p{Sc}|\\b(?:USD|EUR|GBP|CAD|AUD|CHF|BRL|MXN)\\b)";
const ONLY_CURRENCY = new RegExp(`^${CURRENCY}+$`, "u");
const AMOUNT = "\\d(?:[\\d.,]*\\d)?[KMkm]?";
const MONEY = new RegExp(`${CURRENCY}\\s*${AMOUNT}|${AMOUNT}\\s*${CURRENCY}`, "gu");
const ONLY_MONEY = new RegExp(`^[-+(]?\\s*(?:${CURRENCY}\\s*)*${AMOUNT}\\s*${CURRENCY}*\\)?$`, "u");
const ONLY_NUMBER = /^[-+(]?\s*\d(?:[\d.,\s]*\d)?\s*[KMkm]?\s*(%?)\)?$/;
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const TIME = /^\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]\.?m\.?)?$/i;
const AGO = /^(?:an?|\d+)\s*(?:s|m|h|d|w|mo|y|(?:sec|second|min|minute|hr|hour|day|week|month|year)s?)(?:\s+ago)?$/i;
const DATE_PART = `(?:${[...CALENDAR_WORDS].join("|")}|at|\\d{1,2}:\\d{2}(?::\\d{2})?|\\d{1,4}(?:st|nd|rd|th)?)`;
const DATE = new RegExp(`^(?=.*\\d)(?:${DATE_PART}[\\s,./-]+)+${DATE_PART}$`);
const ICON_CHARS = /^[\u{e000}-\u{f8ff}\u{f0000}-\u{10ffff}\s]+$/u;
const MARKS = /^[\p{P}\p{S}\s]+$/u;
const SAFE_MARKS = /^[·•|/\-–—:,.()+×%*…›‹»«&!?\s]{1,5}$/;
const EMOJI = /^[\p{Extended_Pictographic}\p{Emoji_Modifier}\p{Regional_Indicator}\u200d\ufe0f]+$/u;
const MAX_FAKE = 600;
const INITIAL = "F";
const FACE = "\u{1f642}";
const FIXED = new Set([...PLACEHOLDERS, INITIAL, FACE, "circle", "January 2026", "0", "0%", "12:00 PM", "1h ago", "Jan 1, 2026"]);
export const isMade = (v) => FIXED.has(v) || SAFE_MARKS.test(v) || v.toLowerCase().split(" ").every((w) => LOREM.includes(w));

const DAY = /^(?:[1-9]|[12]\d|3[01])$/;
const isPersonal = (region) => Boolean(region.name || region.people || region.user);
export const isKept = (v, region) =>
  Boolean((region.icon && LIGATURES.has(v)) || (!isPersonal(region) && ((region.calendar && (CALENDAR_WORDS.has(v) || DAY.test(v))) || (region.emoji && EMOJI.test(v)))));

const NAME_CLASS = /(?:^|[\s_-])(?:user|display|nick|profile|fan|creator|sender|author|member|account)[_-]?name(?![a-z])|(?:^|[\s_-])(?:nickname|handle|slug)(?=[\s_-]|$)/i;
const TEXT_SPOTS =
  "span._message, .mir-text > span, .mir-date, .post-content, .post-body > h3, .profile-header_user_details_description, .highlight > span, .media-name, .display-about, .ql-editor, button.card span.title, button.card span.description, .hidden-url, .bundle p.name, app-pinned-creator-lists div > a";
const NAME_SPOTS = ".slug, [class*=user-info__name], [class*=user-info__slug]";
const OWN_NAME_SPOT = ".username-field-wrapper";
const INITIAL_SPOT = ".user-avatar-wrapper > span";
const MIN_KEPT_WORDS = 4;
const PEOPLE_TAG = /^app-(?:post|conversation|inbox|messages?|comments?|chat|notifications?|feed)(?:-|$)/;
const PEOPLE = /user|fan|name|member|subscriber|follower|creator|sender|author|avatar/i;
const CALENDAR = /calendar|(?:^|[\s_-])(?:cal|dtp|datepicker|date-picker)(?=[\s_-]|$)/i;
const ICON_CLASS = /(?:^|\s)material-(?:icons|symbols)/;

const tidy = (s) => s.trim().replace(/\s+/g, " ");
const holes = (s) => tidy(s).replace(/\{\{[^{}]*\}\}|\{[^{}]*\}/g, "{n}");
const noField = (v) => (NAMES_CREDENTIAL.test(v) ? tidy(v.replace(/\s*[:=]\s*/g, " ")) : v);
const HOLE_MONEY = new RegExp(`${CURRENCY}\\s*\\{n\\}|\\{n\\}\\s*${CURRENCY}`, "gu");
const filled = (v) => `filled ${v.replaceAll("$0.00", "{n}").replace(/(?<![\d.,])0(?![\d.,]*\d)/g, "{n}").replace(/\s*\{n\}\s*/g, "{n}")}`;
export const textKeys = (v) => [v, filled(v)];
export const listedKeys = (entry) => [noField(tidy(entry)), filled(noField(holes(entry)).replace(MONEY, "$0.00").replace(HOLE_MONEY, "$0.00"))];

export function lorem(length) {
  const want = Math.min(length, MAX_FAKE);
  let out = LOREM[0];
  for (let i = 1; out.length + 3 < want; i++) out += ` ${LOREM[i % LOREM.length]}`;
  return out[0].toUpperCase() + out.slice(1);
}

export function regionOf(el, personLinks) {
  const r = { name: Boolean(el.closest(NAME_SPOTS)), content: Boolean(el.closest(TEXT_SPOTS)), initial: el.matches(INITIAL_SPOT), own: Boolean(el.closest(OWN_NAME_SPOT)), people: false, calendar: false, icon: el.localName === "mat-icon" || ICON_CLASS.test(el.getAttribute("class") || ""), emoji: false };
  r.user = r.name || r.content;
  for (let n = el; n?.nodeType === 1; n = n.parentNode) {
    const cls = n.getAttribute("class") || "";
    const tag = n.localName;
    const linked = personLinks?.has(n);
    if (!r.content && (linked || NAME_CLASS.test(cls))) r.name = true;
    if (linked || PEOPLE_TAG.test(tag) || PEOPLE.test(cls)) r.people = true;
    if (CALENDAR.test(`${tag} ${cls}`)) r.calendar = true;
    if (/emoji/i.test(`${tag} ${cls}`)) r.emoji = true;
  }
  return r;
}

export function makeText({ uiText, people }) {
  const exact = new Set(uiText.map(tidy));
  const ui = new Set(uiText.map(holes));
  const isClean = (v) => {
    const kinds = new Set();
    textKinds(v, kinds, {});
    return !kinds.size;
  };
  const seen = new Map();
  const fromUi = (t) => {
    if (!seen.has(t)) seen.set(t, readUi(t));
    return seen.get(t);
  };
  const readUi = (t) => {
    const amounts = [];
    const marked = t.replace(MONEY, (m) => `\0${amounts.push(m) - 1}\0`);
    const fill = (number, money) => tidy(marked.replace(/\0(\d+)\0|\d(?:[\d.,]*\d)?/g, (all, i) => (i === undefined ? (number ?? all) : money(amounts[i]))));
    const paid = () => " $0.00 ";
    const loose = marked.replace(/\0\d+\0|\d(?:[\d.,]*\d)?/g, "{n}");
    const signed = fill("{n}", (m) => m.replace(new RegExp(AMOUNT, "u"), "{n}"));
    const options = ui.has(t) ? [t, fill(null, paid)] : ui.has(loose) || ui.has(signed) ? [fill("0", paid)] : [];
    return options.map(noField).find(isClean) ?? null;
  };
  const say = (raw, region) => {
    const t = tidy(raw);
    if (!t) return "";
    if (region.initial && [...t].length <= 2) return INITIAL;
    if (region.icon) return LIGATURES.has(t) || ui.has(t) ? t : ICON_CHARS.test(t) ? "" : "circle";
    if (ICON_CHARS.test(t)) return "";
    if (EMAIL.test(t)) return "model@example.com";
    const real = people.texts.has(plainWords(t));
    const listed = ui.has(t);
    if (region.user && exact.has(t) && t.split(" ").length >= MIN_KEPT_WORDS && !real && isClean(t)) return t;
    const person = people.fakes.get(fold(t.replace(/^@/, "")));
    if (/^@\S+$/.test(t)) return person ?? "@fan1";
    if (person && (region.user || !listed || region.people)) return person;
    if (region.calendar && MONTH_YEAR.test(t)) return "January 2026";
    if (isKept(t, region)) return t;
    const kept = region.user ? null : fromUi(t);
    if (kept !== null) return kept;
    if (EMOJI.test(t) && (region.user || region.emoji)) return FACE;
    const number = t.match(ONLY_NUMBER);
    if (number) return `0${number[1]}`;
    if (ONLY_MONEY.test(t)) return "$0.00";
    if (TIME.test(t)) return "12:00 PM";
    if (AGO.test(t)) return "1h ago";
    if (DATE.test(t)) return "Jan 1, 2026";
    if (region.name && !real) return region.own ? "@yourmodel" : "@fan1";
    if (MARKS.test(t)) return !region.content && SAFE_MARKS.test(t) ? t : "";
    return lorem(t.length);
  };
  return { say, isListed: (v) => exact.has(v) };
}

export function eachRun(root, use) {
  let run = [];
  const flush = () => {
    if (run.length) use(run);
    run = [];
  };
  const visit = (node) => {
    for (const n of [...node.childNodes]) {
      if (n.nodeType === 3 || n.nodeType === 4) {
        if (node.localName !== "style") run.push(n);
      } else if (n.nodeType === 1) {
        const inline = isInline(n);
        if (!inline) flush();
        visit(n);
        if (!inline) flush();
      }
    }
  };
  visit(root);
  flush();
}

const setText = (node, v) => {
  if (node.data !== v) node.data = v;
};

export function scrubRuns(root, say, regions) {
  eachRun(root, (run) => {
    const full = run.filter((n) => n.data.trim());
    const isNumber = (n) => ONLY_NUMBER.test(n.data.trim());
    const hasCurrency = full.some((n) => ONLY_CURRENCY.test(n.data.trim())) && full.some(isNumber);
    let paid = false;
    for (const n of full) {
      const region = regions(n.parentNode);
      const t = n.data.trim();
      if (hasCurrency && ONLY_CURRENCY.test(t)) setText(n, "");
      else if (hasCurrency && isNumber(n) && !region.name) {
        setText(n, paid ? "" : " $0.00 ");
        paid = true;
      } else {
        const v = say(n.data, region);
        setText(n, /[@$]/.test(v) ? ` ${v} ` : `${/^\s/.test(n.data) ? " " : ""}${v}${/\s$/.test(n.data) ? " " : ""}`);
      }
    }
  });
}

const ANYWHERE = { calendar: true, icon: true, emoji: true };

export function settleRuns(root, own, isListed) {
  let settled = 0;
  const dirty = (run) => {
    const kinds = new Set();
    for (const v of [run.map((n) => n.data).join(JOINT), run.map((n) => n.data).join(" ")]) textKinds(v, kinds, { own });
    return kinds.size > 0;
  };
  eachRun(root, (run) => {
    for (const n of run) {
      const v = n.data.trim();
      if (isKept(v, ANYWHERE) && !isMade(v) && !isListed(v) && !isKept(v, regionOf(n.parentNode))) setText(n, /\d/.test(v) ? "0" : "");
    }
    const full = run.filter((n) => n.data.trim());
    if (full.length < 2 || !dirty(run)) return;
    settled++;
    for (const n of full) if (!n.data.includes("@") && /[\d\p{Sc}]/u.test(n.data)) setText(n, "");
    if (dirty(run)) for (const n of full) if (n.data.trim()) setText(n, " lorem ");
  });
  return settled;
}
