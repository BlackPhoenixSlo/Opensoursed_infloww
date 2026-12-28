import crypto from "node:crypto";

const NOISE = /^(?:class|id|role|xmlns(?::.*)?|_ng.*|ng-.*|aria-hidden|data-.*)$/;
const REF = /url\(\s*["']?#[^)]*\)/g;

export function drawingKey(svg) {
  const parts = [svg, ...svg.querySelectorAll("*")].map((el) => [
    el.localName,
    [...el.attributes]
      .filter(({ name }) => !NOISE.test(name))
      .map(({ name, value }) => [name, /href$/.test(name) && value.startsWith("#") ? "#" : value.replace(REF, "url(#)")])
      .sort(([a], [b]) => (a < b ? -1 : 1)),
    [...el.childNodes].map((n) => (n.nodeType === 3 || n.nodeType === 4 ? n.data.trim() : "")).join(""),
  ]);
  return crypto.createHash("sha256").update(JSON.stringify(parts)).digest("hex").slice(0, 16);
}

export function makeDrawings(reviewed) {
  const kept = new Set();
  const unlisted = new Map();
  const isReviewed = (svg, where) => {
    const key = drawingKey(svg);
    if (Object.hasOwn(reviewed, key)) kept.add(key);
    else if (!unlisted.has(key)) unlisted.set(key, where);
    return kept.has(key);
  };
  return { isReviewed, kept, unlisted };
}
