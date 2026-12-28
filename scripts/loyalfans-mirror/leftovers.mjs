import { cssNormalize, cssTokens } from "./css.mjs";
import { isFixed, isPlainDecl } from "./fixed.mjs";
import { elementPath } from "./guard.mjs";
import { NG_ATTR, SVG_NS, words } from "./markup-policy.mjs";
import { amountKey, plainWords } from "./people.mjs";
import { letters, statements } from "./styles.mjs";
import { isKept, isMade, listedKeys, regionOf, textKeys } from "./text.mjs";

const SPOKEN = words("alt title aria-label aria-description aria-placeholder aria-valuetext aria-roledescription placeholder label abbr value");
const MEDIA_FILE = /[\w-]\.(?:jpe?g|png|gif|webp|heic|avif|bmp|tiff?|svg|mp4|m4v|mov|webm|mkv|m3u8|ts|mp3|m4a|wav|ogg|aac)(?![a-z\d])/i;
const NUMBER = /(?<![\d.,])100\s*%|(\d(?:[\d.,]*\d)?)/g;
const OWN_ADDRESS = /^(?:#$|\/loyalfans-(?:manager|mirror)\/)/;
const OWN_NAME = /^(?:--)?oi-/;
const CSS_WORDED = words("ident string hash url");
const NAMING = words("class id for name");
const MAX_CACHED = 200;

export function makeLeftovers({ uiText, people, ours }) {
  const listed = new Map();
  uiText.forEach((t, i) => {
    for (const key of listedKeys(t)) if (!listed.has(key)) listed.set(key, i + 1);
  });
  const entryOf = (v) => textKeys(v).map((k) => listed.get(k)).find(Boolean);
  const cached = (use) => {
    const seen = new Map();
    return (v) => {
      if (seen.has(v)) return seen.get(v);
      const hits = use(v);
      if (v.length <= MAX_CACHED) seen.set(v, hits);
      return hits;
    };
  };
  const named = cached(people.find);
  const realIn = cached((v) => {
    const hits = [...named(v)];
    const text = people.texts.get(plainWords(v));
    if (text) hits.push({ kind: "chat text", entry: text, word: v });
    for (const [, n] of v.matchAll(NUMBER)) if (n && people.amounts.has(amountKey(n))) hits.push({ kind: "amount", entry: people.amounts.get(amountKey(n)), word: n });
    if (MEDIA_FILE.test(v)) hits.push({ kind: "photo or media", word: v });
    return hits;
  });
  const inAddress = (v) => v.replace(OWN_ADDRESS, "").split("/").flatMap((part) => named(part.replace(/\.[a-z\d]+$/, "")));
  const inCss = (text) =>
    cssTokens(cssNormalize(text))
      .tokens.filter((t) => CSS_WORDED.has(t.type) && !OWN_NAME.test(t.value) && !NG_ATTR.test(t.value))
      .flatMap((t) => (OWN_ADDRESS.test(t.value) ? inAddress(t.value) : named(t.value)));
  const sheets = new Map();
  const inSheet = (text) => {
    const key = letters(text);
    if (!sheets.has(key)) sheets.set(key, inCss(text));
    return sheets.get(key);
  };

  const tally = (use) => {
    const found = new Map();
    use((el, { kind, entry, word }, listedAs) => {
      const at = found.get(kind) ?? { kind, count: 0, words: new Map(), entries: new Set(), listed: new Set(), first: el };
      at.count++;
      at.words.set(word, (at.words.get(word) ?? 0) + 1);
      if (entry) at.entries.add(entry);
      if (listedAs) at.listed.add(listedAs);
      found.set(kind, at);
    });
    return [...found.values()].map(({ kind, count, words: hit, entries, listed: lists, first }) => ({
      kind,
      count,
      words: hit,
      detail: [lists.size && `interface text entry ${[...lists].sort((a, b) => a - b).join(", ")}`, entries.size && `supplied ${[...entries].join(", ")}`, first && `first at ${elementPath(first)}`].filter(Boolean).join("; "),
    }));
  };

  const inDoc = (doc) => (add) => {
    const look = (value, el, region) => {
      const v = value.trim().replace(/\s+/g, " ");
      if (!v || ours.has(v) || isMade(v)) return;
      const entry = entryOf(v);
      for (const hit of realIn(v)) add(el, hit, entry);
      if (!entry && !isKept(v, region(el))) add(el, { kind: "unknown text", word: v });
    };
    const attribute = (el, name, value) => {
      if (SPOKEN.has(name)) return look(value, el, () => ({}));
      if (OWN_ADDRESS.test(value)) {
        for (const hit of inAddress(value)) add(el, hit);
        return;
      }
      const unknown = () => add(el, { kind: "unknown attribute", word: `${name}="${value}"` });
      if (name === "style") {
        if (!statements(value).every(({ from, end }) => isPlainDecl(value.slice(from, end)))) unknown();
        for (const hit of inCss(value)) add(el, hit);
        return;
      }
      const svg = el.namespaceURI === SVG_NS;
      if (name.startsWith("xmlns") && isFixed(el, name, value)) return;
      const free = NAMING.has(name) || (svg && /href$/.test(name) && value.startsWith("#"));
      if (!free && !isFixed(el, name, value)) unknown();
      else if (!free && !svg) return;
      for (const v of value.replace(/#oi-r\d+/g, "").split(/\s+/)) if (!OWN_NAME.test(v)) for (const hit of named(v)) add(el, hit);
    };
    const visit = (node) => {
      for (const n of node.childNodes) {
        if (n.nodeType === 3 || n.nodeType === 4) look(n.data, node, regionOf);
        else if (n.nodeType === 1 && n.localName !== "script") {
          if (n.localName !== "meta") for (const { name, value } of n.attributes) attribute(n, name, value);
          if (n.localName === "style") for (const hit of inSheet(n.textContent)) add(n, hit);
          else visit(n);
        }
      }
    };
    visit(doc);
  };

  return {
    leftovers: (doc) => tally(inDoc(doc)),
    sheetLeftovers: (text) => tally((add) => inSheet(text).forEach((hit) => add(null, hit))),
  };
}
