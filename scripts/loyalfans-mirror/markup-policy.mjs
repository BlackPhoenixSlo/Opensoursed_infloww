import { cssNormalize, cssTokens } from "./css.mjs";
import { forms } from "./dom.mjs";
import { readableKinds, textKinds } from "./kinds.mjs";
import { NAMES_CREDENTIAL, blank } from "./scrub.mjs";

export const words = (s) => new Set(s.split(" "));
export const CUSTOM_ELEMENT = /^[a-z][a-z0-9._]*-[a-z0-9._-]*$/;
export const SAFE_NAME = /^[\w-][\w.-]*$/;
const INLINE = words("a abbr b bdi bdo cite code data del dfn em i ins kbd mark q s samp small slot span strong style sub sup time u var wbr label tspan");
export const isInline = (el) => INLINE.has(el.localName) || CUSTOM_ELEMENT.test(el.localName);

export const HTML_NS = "http://www.w3.org/1999/xhtml";
export const SVG_NS = "http://www.w3.org/2000/svg";
export const XLINK_NS = "http://www.w3.org/1999/xlink";
const HTML_ELEMENTS = words("html head body title style meta link div span p a h1 h2 h3 h4 h5 h6 ul ol li dl dt dd img button form input label select option optgroup textarea fieldset legend section article header footer nav main aside figure figcaption table thead tbody tfoot tr td th caption colgroup col strong em b i u s small sub sup br hr pre code blockquote q cite abbr time mark kbd samp var del ins wbr details summary dialog progress meter output canvas");
const SVG_ELEMENTS = words("svg g defs symbol use path circle ellipse line polyline polygon rect text tspan title desc linearGradient radialGradient stop clipPath mask pattern marker filter feGaussianBlur feOffset feColorMatrix feFlood feComposite feMerge feMergeNode feBlend feDropShadow image animate animateTransform");
const SMIL_SAFE = words("opacity fill fill-opacity stroke stroke-opacity stroke-width stroke-dasharray stroke-dashoffset r rx ry cx cy x y width height offset stop-color stop-opacity");

const GLOBAL_ATTRS = words("class id title lang dir role tabindex hidden style translate draggable spellcheck contenteditable slot part inert autocapitalize enterkeyhint inputmode");
const NG_PREFIX = /^(_ng(?:content|host)-[a-z]+-c)\d{1,10}(?!\d)/;
export const NG_ATTR = new RegExp(`${NG_PREFIX.source}$`);
const PATTERN_ATTR = /^aria-[a-z-]+$/;
const MARKER_ATTRS = words("data-oi-avatar data-oi-nav data-oi-chart-placeholder");
const dataAllowed = (el, name, value) => MARKER_ATTRS.has(name) && value === "";
const HTML_ATTRS = {
  meta: "charset name content",
  link: "rel href",
  a: "href target",
  img: "src alt width height loading decoding",
  input: "type name value placeholder checked disabled readonly maxlength minlength min max step autocomplete required size multiple",
  button: "type name value disabled",
  form: "method novalidate autocomplete name",
  label: "for",
  select: "name multiple disabled size required autocomplete",
  option: "value selected disabled label",
  optgroup: "label disabled",
  textarea: "name rows cols placeholder disabled readonly maxlength minlength required wrap autocomplete",
  fieldset: "disabled name",
  td: "colspan rowspan headers",
  th: "colspan rowspan headers scope abbr",
  col: "span",
  colgroup: "span",
  ol: "start reversed type",
  li: "value",
  time: "datetime",
  del: "datetime",
  ins: "datetime",
  details: "open",
  dialog: "open",
  progress: "value max",
  meter: "value min max low high optimum",
  canvas: "width height",
  output: "for name",
  style: "media",
};
const SVG_ATTRS = words("fill fill-opacity fill-rule stroke stroke-width stroke-linecap stroke-linejoin stroke-miterlimit stroke-dasharray stroke-dashoffset stroke-opacity opacity clip-path clip-rule mask filter color display visibility transform transform-origin x y x1 y1 x2 y2 cx cy r rx ry fx fy fr width height offset stop-color stop-opacity gradientUnits gradientTransform patternUnits patternContentUnits patternTransform spreadMethod font-size font-family font-weight font-style text-anchor dominant-baseline alignment-baseline letter-spacing dx dy rotate textLength lengthAdjust vector-effect shape-rendering paint-order marker-start marker-mid marker-end markerWidth markerHeight markerUnits refX refY orient maskUnits maskContentUnits clipPathUnits preserveAspectRatio pathLength focusable overflow version");
const FE = "in in2 result stdDeviation values type operator k1 k2 k3 k4 mode flood-color flood-opacity color-interpolation-filters";
const SMIL = "attributeName attributeType type from to by values dur begin end repeatCount repeatDur calcMode keyTimes keySplines additive accumulate";
const SVG_ELEMENT_ATTRS = {
  svg: "viewBox xmlns xmlns:xlink",
  symbol: "viewBox",
  marker: "viewBox",
  pattern: "viewBox",
  path: "d",
  polygon: "points",
  polyline: "points",
  use: "href xlink:href",
  image: "href xlink:href",
  filter: "filterUnits primitiveUnits color-interpolation-filters",
  animate: SMIL,
  animateTransform: SMIL,
};
const attrMap = (o) => new Map(Object.entries(o).map(([tag, names]) => [tag, words(names)]));
const HTML_ATTR_MAP = attrMap(HTML_ATTRS);
const SVG_ATTR_MAP = attrMap({ ...SVG_ELEMENT_ATTRS, fe: FE });
const NO_ATTRS = new Set();
const elementAttrs = (el) => (el.namespaceURI === SVG_NS ? SVG_ATTR_MAP.get(/^fe[A-Z]/.test(el.localName) ? "fe" : el.localName) : HTML_ATTR_MAP.get(el.localName)) || NO_ATTRS;
const CSS_ATTRS = words("style fill stroke clip-path mask filter marker-start marker-mid marker-end");
const SMIL_VALUES = words("from to by values");
const isCssValueAttr = (el, name) => name !== "style" && (CSS_ATTRS.has(name) || (el.namespaceURI === SVG_NS && SMIL_VALUES.has(name)));
const URL_ATTR = /^(?:href|xlink:href|src|data|poster|background|srcset|imagesrcset|ping|cite|longdesc|usemap|manifest|codebase|archive|lowsrc|dynsrc|xml:base|itemtype|profile|icon)$/i;
const MANAGER_HREF = /^\/loyalfans-manager(?:\/[a-z0-9-]+)*$/;
export const isGeometry = (el, name, value) =>
  el.namespaceURI === SVG_NS &&
  (/^(?:viewBox|points)$/.test(name)
    ? /^[\d\s.,eE+-]*$/.test(value)
    : name === "d"
      ? /^[MmLlHhVvCcSsQqTtAaZzeE\d\s.,+-]*$/.test(value)
      : /^(?:gradientT|patternT|t)ransform$/.test(name) && /^(?:(?:matrix|translate|scale|rotate|skewX|skewY)\s*\([\d\s.,eE+-]*\)[\s,]*)*$/.test(value));
const isNameAttr = (el, name) => GLOBAL_ATTRS.has(name) || PATTERN_ATTR.test(name) || NG_ATTR.test(name) || (el.namespaceURI === SVG_NS && SVG_ATTRS.has(name)) || elementAttrs(el).has(name);

export const isAsset = (v, ctx) => ctx.assets?.has(v) === true;
const isLocal = (v, ctx) => v === "#" || ctx.localRef?.(v) === true;
export const safeTag = (el) => ((el.namespaceURI === HTML_NS ? HTML_ELEMENTS : el.namespaceURI === SVG_NS ? SVG_ELEMENTS : NO_ATTRS).has(el.localName) ? el.localName : "*");

function sinkKind(value) {
  const v = value.replace(/[\t\n\r]/g, "").replace(/^[\x00-\x20]+|[\x00-\x20]+$/g, "");
  if (/^data:/i.test(v)) return "data-uri";
  if (/^(?:javascript|vbscript):/i.test(v)) return "handler";
  if (/^(?:[a-z][a-z0-9+.-]*:|[\\/]{2})/i.test(v)) return "remote";
  return "sink";
}

function schemeKinds(v, kinds) {
  for (const [, scheme] of v.matchAll(/(?<![\w+.-])([a-z][a-z0-9+.-]*):/gi)) {
    const s = scheme.toLowerCase();
    kinds.add(s === "javascript" ? "handler" : s === "data" ? "data-uri" : "remote");
  }
}

const CSS_COMMENT = /\/\*[\s\S]*?\*\//g;

function cssSegments(raw) {
  const text = cssNormalize(raw);
  const { tokens, bad } = cssTokens(text);
  const segments = [];
  let depth = 0;
  let nest = 0;
  let broken = bad;
  let seg = [];
  const end = (prelude) => {
    segments.push({ prelude, toks: seg.filter((t) => t.type !== "ws") });
    seg = [];
  };
  for (const t of tokens) {
    if (t.type === "comment") continue;
    if (nest === 0 && (t.type === "{" || t.type === ";" || t.type === "}")) {
      end(t.type === "{");
      if (t.type === "{") depth++;
      else if (t.type === "}" && --depth < 0) broken = true;
    } else {
      if (t.type === "(" || t.type === "[" || t.type === "function") nest++;
      else if ((t.type === ")" || t.type === "]") && --nest < 0) broken = true;
      seg.push(t);
    }
  }
  end(false);
  return { text, segments, broken: broken || depth !== 0 || nest !== 0 };
}

const TEXT_PROPS = words("content quotes");
const NAME_PROPS = words("font-family font font-feature-settings font-variation-settings grid-template-areas grid-template grid");
const NAME_FUNCS = words("format tech local");
const TRANSPARENT_FUNCS = words("var env attr counter counters symbols");
const ICON_TEXT = /^[\u{e000}-\u{f8ff}\u{f0000}-\u{10ffff}]*$/u;
const FAMILY_VAR = /^--(?:[\w-]*-)?family(?:-[\w-]*)?$/;
const FONT_NAME = /^[^/:\\]+$/;
const FONT_FILE = /\.[a-z\d]{2,5}$/i;

function valueKinds(toks, prop, ctx) {
  const kinds = new Set();
  const fetched = (v) => {
    if (!isLocal(v, ctx) && !isAsset(v, ctx)) kinds.add(sinkKind(v));
  };
  const stack = [];
  for (const t of toks) {
    if (t.type === "function") {
      stack.push(t.value.toLowerCase());
      if (TEXT_PROPS.has(prop)) kinds.add("css-content");
    } else if (t.type === "(" || t.type === "[") stack.push("(");
    else if (t.type === ")" || t.type === "]") stack.pop();
    else if (t.type === "url") fetched(t.value);
    else if (t.type === "string") {
      const fn = stack.findLast((f) => f !== "(" && !TRANSPARENT_FUNCS.has(f));
      const nameVar = prop.startsWith("--") && ((FAMILY_VAR.test(prop) && FONT_NAME.test(t.value) && !FONT_FILE.test(t.value)) || ICON_TEXT.test(t.value));
      if (fn ? !NAME_FUNCS.has(fn) : !TEXT_PROPS.has(prop) && !NAME_PROPS.has(prop) && !nameVar) fetched(t.value);
      else if (!fn && TEXT_PROPS.has(prop) && !ICON_TEXT.test(t.value)) kinds.add("css-content");
    }
  }
  return kinds;
}

function declKinds(toks, ctx) {
  if (!toks.length) return new Set();
  if (toks[0].type === "at") {
    const at = toks[0].value.toLowerCase();
    if (at === "charset") return new Set(toks.length === 2 && toks[1].type === "string" && toks[1].value.toLowerCase() === "utf-8" ? [] : ["encoding"]);
    return valueKinds(toks.slice(1), "@", ctx);
  }
  const prop = toks[0].type === "ident" && toks[1]?.type === ":" ? toks[0].value.toLowerCase() : "";
  return valueKinds(prop ? toks.slice(2) : toks, prop, ctx);
}

function cssRuleKinds(raw, ctx) {
  const { segments, broken } = cssSegments(raw);
  const kinds = new Set(broken ? ["sink"] : []);
  for (const s of segments) if (!s.prelude) for (const k of declKinds(s.toks, ctx)) kinds.add(k);
  return kinds;
}

function cssExempt(raw) {
  const { text, segments } = cssSegments(raw);
  const blanks = [];
  for (const { prelude, toks } of segments) {
    for (const t of toks) {
      const ng = t.type === "ident" && text.slice(t.start, t.end).match(NG_PREFIX);
      if (ng) blanks.push({ start: t.start + ng[1].length, end: t.start + ng[0].length });
    }
    const important = toks.length === 5 && toks[3].value === "!" && toks[4].type === "ident" && toks[4].value.toLowerCase() === "important";
    if (!prelude && toks[0]?.type === "ident" && toks[0].value.toLowerCase() === "z-index" && toks[1]?.type === ":" && toks[2]?.type === "number" && (toks.length === 3 || important)) blanks.push(toks[2]);
  }
  let out = text;
  for (const t of blanks.sort((a, b) => b.start - a.start)) out = out.slice(0, t.start) + out.slice(t.end);
  return out;
}

const AT_RULES = words("charset import media supports font-face keyframes -webkit-keyframes -moz-keyframes -o-keyframes layer container property page namespace counter-style starting-style scope font-feature-values font-palette-values view-transition position-try viewport -ms-viewport -moz-document");
const readableToken = (t, i, all) => (t.type === "at" ? (AT_RULES.has(t.value.toLowerCase()) ? "" : `@${t.value}`) : t.value === "$" && all[i + 1]?.value === "=" ? "" : t.value);

export function cssKinds(text, ctx, kinds) {
  for (const k of cssRuleKinds(text, ctx)) kinds.add(k);
  const opts = { build: ctx.build, own: ctx.own };
  textKinds(cssExempt(text), kinds, { ...opts, css: true });
  const { tokens } = cssTokens(cssNormalize(text));
  if (tokens.some((t) => t.type === "comment")) kinds.add("comment");
  readableKinds(tokens.filter((t) => t.type !== "ws" && t.type !== "comment").map(readableToken).join(" "), kinds);
  for (const t of tokens) if (t.type === "string") textKinds(t.value, kinds, opts);
  const { text: normal, segments } = cssSegments(text);
  for (const { toks } of segments)
    if (toks[0]?.type === "ident" && toks[0].value.startsWith("--")) textKinds(normal.slice(toks[0].start, toks.at(-1).end), kinds, { ...opts, decimals: true });
  for (const u of new Set([text, text.replace(CSS_COMMENT, "")].flatMap((t) => forms(t).all))) {
    if (/@import\b/i.test(u)) kinds.add("sink");
    if (/\/\/|\\\\|\/\\/.test(u)) kinds.add("remote");
    for (const m of u.matchAll(/"([^"]*)"|'([^']*)'/g)) schemeKinds(m[1] ?? m[2], kinds);
    for (const [, chunk, end] of u.matchAll(/([^{};]*)([{};]|$)/g)) {
      const colon = chunk.indexOf(":");
      if (end !== "{" && colon >= 0) schemeKinds(chunk.slice(colon + 1), kinds);
    }
  }
}

const CHOICE_INPUTS = words("checkbox radio button submit reset");
const NAMING_ATTRS = ["name", "id", "type", "autocomplete", "placeholder", "aria-label", "title"];

export function elementKinds(el, kinds, ctx) {
  const tag = el.localName;
  if (tag === "script") return kinds.add("script");
  const ok = el.namespaceURI === HTML_NS ? HTML_ELEMENTS.has(tag) || CUSTOM_ELEMENT.test(tag) : el.namespaceURI === SVG_NS && SVG_ELEMENTS.has(tag);
  const names = el.getAttributeNames();
  const attr = (n) => el.getAttribute(n);
  if (
    !ok ||
    (tag === "link" && !(names.join() === "rel,href" && attr("rel") === "stylesheet" && attr("href").endsWith(".css") && isAsset(attr("href"), ctx))) ||
    (tag === "meta" && !names.every((n) => n === "charset" || (attr("name") === "viewport" && (n === "name" || n === "content")))) ||
    (tag === "animate" && !SMIL_SAFE.has(attr("attributeName"))) ||
    (tag === "animateTransform" && attr("attributeName") !== "transform")
  )
    kinds.add("dead-node");
  const filled = tag === "textarea" ? el.textContent : tag === "input" && !CHOICE_INPUTS.has(attr("type")?.toLowerCase()) ? attr("value") : "";
  if (filled && blank(filled).trim()) kinds.add("form-value");
  if (NAMES_CREDENTIAL.test(NAMING_ATTRS.map(attr).join(" ")) && attr("value")) kinds.add("credential");
  if (tag === "meta" && el.namespaceURI === HTML_NS && el.hasAttribute("charset") && attr("charset").toLowerCase() !== "utf-8") kinds.add("encoding");
}

export function attrKinds(el, name, value, ctx, kinds) {
  if (/^on/i.test(name) || /^srcdoc$/i.test(name)) return kinds.add("handler");
  if (/^(?:form)?action$/i.test(name)) return kinds.add("form-action");
  if (/^ng-reflect-/i.test(name)) return kinds.add("ng-reflect");
  if (!(name.startsWith("data-") ? dataAllowed(el, name, value) : isNameAttr(el, name))) return kinds.add(URL_ATTR.test(name) ? sinkKind(value) : "attribute");
  if (name === "href" || name === "xlink:href" || name === "src") {
    const tag = el.localName;
    const ok = tag === "a" ? value === "#" || MANAGER_HREF.test(value) : tag === "use" ? ctx.localRef?.(value) === true : isAsset(value, ctx);
    if (!ok) kinds.add(sinkKind(value));
  } else if (name === "target") {
    if (value !== "_top") kinds.add("attribute");
  } else if (name === "xmlns" || name === "xmlns:xlink") {
    if (value !== (name === "xmlns" ? SVG_NS : XLINK_NS)) kinds.add("attribute");
  }
}

export function attrTextKinds(el, name, value, ctx, kinds) {
  const opts = { build: ctx.build, own: ctx.own };
  textKinds(name.replace(NG_ATTR, "$1"), kinds, opts);
  if ((name === "xmlns" && value === SVG_NS) || (name === "xmlns:xlink" && value === XLINK_NS)) return;
  if (isGeometry(el, name, value)) {
    if (/(?<![\d.])\d{9,}/.test(value)) kinds.add("digit-run");
    ctx.own(value, kinds);
  } else if (name === "style") cssKinds(value, ctx, kinds);
  else {
    if (isCssValueAttr(el, name)) cssKinds(`${name}:${value}`, ctx, kinds);
    textKinds(value, kinds, { ...opts, decimals: el.namespaceURI === SVG_NS || /^-?\d{1,3}\.\d+$/.test(value) });
  }
}

export const isStyle = (el) => el.localName === "style" && el.namespaceURI === HTML_NS;

