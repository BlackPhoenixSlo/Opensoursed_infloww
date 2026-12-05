import { cssNormalize, cssTokens } from "./css.mjs";

const FONT_FAMILIES = [
  { family: /^font ?awesome\b/i, selectors: [".fa", '[class^="fa-"]', '[class*=" fa-"]'] },
  { family: /^element-icons$/i, selectors: ['[class^="el-icon-"]', '[class*=" el-icon-"]'] },
  { family: /^videojs$/i, selectors: [".vjs-icon-placeholder", '[class^="vjs-icon-"]', '[class*=" vjs-icon-"]'] },
  { family: /^swiper-icons$/i, selectors: [".swiper-button-prev", ".swiper-button-next"] },
  { family: /^poppins$/i, selectors: [] },
  { family: /^inter$/i, selectors: [] },
  { family: /^roboto$/i, selectors: [] },
];

const listed = (family) => FONT_FAMILIES.find((r) => r.family.test(family));
const ruleOf = (family) => (listed(family)?.selectors.length ? listed(family) : undefined);

export function fontFaces(raw) {
  const toks = cssTokens(cssNormalize(raw)).tokens.filter((t) => t.type !== "ws" && t.type !== "comment");
  const faces = [];
  for (let i = 0; i < toks.length; i++) {
    if (toks[i].type !== "at" || toks[i].value.toLowerCase() !== "font-face" || toks[i + 1]?.type !== "{") continue;
    const face = { family: "", urls: [] };
    let prop = "";
    for (i += 2; i < toks.length && toks[i].type !== "}"; i++) {
      const t = toks[i];
      if (!prop && t.type === "ident" && toks[i + 1]?.type === ":") prop = toks[i++].value.toLowerCase();
      else if (t.type === ";") prop = "";
      else if (prop === "font-family" && (t.type === "string" || t.type === "ident")) face.family = face.family ? `${face.family} ${t.value}` : t.value;
      else if (prop === "src" && t.type === "url") face.urls.push(t.value);
      else if (prop === "src" && t.type === "function" && t.value.toLowerCase() === "url" && toks[i + 1]?.type === "string") face.urls.push(toks[++i].value);
    }
    faces.push(face);
  }
  return faces;
}

export function iconHides(faces) {
  const families = new Map();
  for (const { family, key, urls } of faces) {
    if (!urls) continue;
    const f = families.get(family.toLowerCase()) ?? { family, faces: new Set() };
    f.faces.add(key);
    families.set(family.toLowerCase(), f);
  }
  const withheld = [...families.values()];
  const selectors = [...new Set(withheld.flatMap((f) => ruleOf(f.family)?.selectors ?? []))].flatMap((s) => [`${s}::before`, `${s}::after`]);
  return {
    lines: withheld.map((f) => `font bytes withheld ${listed(f.family) ? "until the owner OKs the licence" : "and not in the icon table"}: ${f.family} (${f.faces.size} faces${ruleOf(f.family) ? ", glyphs hidden" : ""})`),
    inject: (doc) => {
      if (!selectors.length) return;
      const style = doc.createElement("style");
      style.textContent = `${selectors.join(",")}{color:transparent!important}`;
      doc.head.append(style);
    },
  };
}
