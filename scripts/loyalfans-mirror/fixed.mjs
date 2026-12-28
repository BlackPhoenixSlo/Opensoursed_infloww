import { cssTokens } from "./css.mjs";
import { isLicensed } from "./fonts.mjs";
import { SVG_NS, XLINK_NS, isGeometry, words } from "./markup-policy.mjs";

const BOOLEAN = "checked disabled readonly required multiple selected open novalidate reversed hidden inert aria-atomic aria-busy aria-disabled aria-expanded aria-hidden aria-modal aria-multiline aria-multiselectable aria-readonly aria-required aria-selected".split(" ");
const TOKENS = new Map([
  ...BOOLEAN.map((name) => [name, new Set(["true", "false", name])]),
  ...Object.entries({
    role: "alert alertdialog application article banner button cell checkbox columnheader combobox complementary contentinfo definition dialog document feed figure form grid gridcell group heading img link list listbox listitem log main menu menubar menuitem menuitemcheckbox menuitemradio meter navigation none note option presentation progressbar radio radiogroup region row rowgroup rowheader scrollbar search searchbox separator slider spinbutton status switch tab table tablist tabpanel term textbox timer toolbar tooltip tree treegrid treeitem",
    type: "button submit reset text search email password tel url number range checkbox radio file hidden date time datetime-local month week color image 1 a i",
    rel: "stylesheet",
    target: "_top",
    dir: "ltr rtl auto",
    lang: "en en-us en-gb",
    translate: "yes no",
    draggable: "true false auto",
    spellcheck: "true false",
    autocomplete: "on off",
    autocapitalize: "on off none sentences words characters",
    enterkeyhint: "enter done go next previous search send",
    inputmode: "none text decimal numeric tel search email url",
    loading: "lazy eager",
    decoding: "async sync auto",
    method: "get post dialog",
    wrap: "soft hard off",
    scope: "col row colgroup rowgroup",
    media: "all screen",
    "aria-autocomplete": "inline list both none",
    "aria-checked": "true false mixed",
    "aria-current": "page step location date time true false",
    "aria-haspopup": "true false menu listbox tree grid dialog",
    "aria-invalid": "true false grammar spelling",
    "aria-live": "off polite assertive",
    "aria-orientation": "horizontal vertical undefined",
    "aria-pressed": "true false mixed",
    "aria-sort": "none ascending descending other",
    "aria-valuenow": "0",
  }).map(([name, tokens]) => [name, words(tokens)]),
]);
const SIZES = words("tabindex width height colspan rowspan maxlength minlength rows cols size span aria-level");
const SIZE = /^(?:-?\d{1,5}(?:\.\d+)?(?:px)?|(?:0|50|100)%)$/;

const COLOURS = words("black silver gray grey white maroon red purple fuchsia green lime olive yellow navy blue teal aqua orange pink brown gold transparent currentcolor");
const HEX = /^[\da-f]{3,8}$/i;
const NUMBER = "[-+]?(?:\\d+\\.?\\d*|\\.\\d+)(?:e[-+]?\\d+)?(?:px|r?em|ex|ch|pt|pc|cm|mm|in|v[wh]|deg|rad|turn|m?s|fr|%)?";

export const EFFECT_NAMES = words("in in2 result");
const EFFECT_INPUTS = "sourcegraphic sourcealpha backgroundimage backgroundalpha fillpaint strokepaint";
const SVG_WORDS = words(
  `none auto inherit initial unset true false normal bold bolder lighter italic oblique round butt square miter bevel evenodd nonzero start middle end visible hidden collapse inline block scroll userspaceonuse objectboundingbox strokewidth pad reflect repeat spacing spacingandglyphs optimizespeed optimizequality optimizelegibility crispedges geometricprecision central baseline hanging mathematical ideographic alphabetic text-before-edge text-after-edge text-top text-bottom markers non-scaling-stroke auto-start-reverse meet slice linearrgb srgb ${EFFECT_INPUTS} matrix saturate huerotate luminancetoalpha multiply screen overlay darken lighten over in out atop xor arithmetic translate scale rotate skewx skewy indefinite freeze remove linear discrete paced spline sum replace css xml drop-shadow blur transform opacity fill fill-opacity stroke stroke-opacity stroke-width stroke-dasharray stroke-dashoffset r rx ry cx cy x y width height offset stop-color stop-opacity rgb rgba hsl hsla var`,
);
const SVG_VALUE = new RegExp(`url\\(\\s*["']?#[\\w-]+["']?\\s*\\)|#[\\da-f]{3,8}(?![\\w-])|(?<![\\w-])oi-r\\d+(?![\\w-])|--[\\w-]+(?=\\s*[,)])|x(?:Min|Mid|Max)Y(?:Min|Mid|Max)|(?<![\\w.])${NUMBER}(?![\\w.])|[\\s,;:()/]+`, "gi");

const GENERIC = words("sans-serif serif monospace cursive system-ui inherit initial unset");
const isFamily = (v) => isLicensed(v) || GENERIC.has(v.toLowerCase());
export const licensedFamilies = (value) =>
  value
    .replace(/!\s*important\s*$/i, "")
    .split(",")
    .map((v) => v.trim().replace(/^(["'])(.*)\1$/, "$2").trim())
    .filter(isFamily)
    .join(", ");

const isSvgValue = (name, value) => {
  if (name === "font-family") return value !== "" && licensedFamilies(value) === value;
  return value
    .replace(SVG_VALUE, " ")
    .split(" ")
    .every((w) => !w || SVG_WORDS.has(w.toLowerCase()) || COLOURS.has(w.toLowerCase()));
};

export function isFixed(el, name, value) {
  if (/^(?:_ng|data-oi-)/.test(name)) return value === "";
  const svg = el.namespaceURI === SVG_NS;
  if (name === "xmlns" || name === "xmlns:xlink") return svg && (value === SVG_NS || value === XLINK_NS);
  const tokens = TOKENS.get(name);
  if (tokens && !(svg && name === "type")) return value === "" || tokens.has(value.toLowerCase());
  if (svg && !name.startsWith("aria-")) return isGeometry(el, name, value) || isSvgValue(name, value);
  return SIZES.has(name) && SIZE.test(value);
}
export const isFixedToken = (name, value) => TOKENS.get(name.toLowerCase())?.has(value.toLowerCase()) === true;

const INLINE_PROPS = words(
  "align-items background background-color background-image bottom color cursor display fill flex-basis font-family font-size grid-column height inset justify-content left margin margin-bottom margin-left margin-right margin-top max-height max-width min-height min-width opacity padding-bottom padding-top pointer-events position right stroke stroke-dasharray stroke-dashoffset stroke-width text-align top touch-action transform transform-origin transition-delay transition-duration user-select visibility width z-index -webkit-tap-highlight-color -webkit-user-drag",
);
const INLINE_WORDS = words("absolute auto block bottom center default fixed flex flex-end flex-start grab grid hidden important inherit initial inline inline-block inline-flex left none normal pointer relative right static sticky stretch text top unset visible");
const INLINE_FUNCS = /^(?:var|calc|min|max|clamp|translate(?:3d|[xyz])?|scale(?:3d|[xyz])?|rotate[xyz]?)$/;
const COLOUR_FUNC = /^(?:rgb|hsl)a?$/;
const COUNTS = words("z-index --grid-columns");
const FLOAT_SCALE = "--mat-mdc-form-field-floating-label-scale";
const PLAIN_SHARES = new Set([0, 50, 100, 7.14286, 14.2857]);
const PLAIN_VIEWS = new Set([0, 50, 95, 100]);
const LENGTH = /^(?:px|r?em|ex|ch|pt|m?s)$/;
const isOwnString = (v) => v === "" || /^(?:#[\w-]+$|\/loyalfans-mirror\/)/.test(v);

function isPlainSize(prop, value) {
  const [, digits, unit] = value.toLowerCase().match(/^([-+]?[\d.]+(?:e[-+]?\d+)?)(.*)$/);
  const n = Math.abs(Number(digits));
  if (unit === "%") return PLAIN_SHARES.has(n) || (prop === "stroke-width" && n === 10);
  if (unit === "deg") return n % 45 === 0;
  if (/^[dls]?v[wh]$/.test(unit)) return PLAIN_VIEWS.has(n);
  return LENGTH.test(unit);
}

export function isPlainDecl(text, isVar = () => true) {
  const toks = cssTokens(text).tokens.filter((t) => !["ws", "comment", ";"].includes(t.type));
  if (!toks.length) return true;
  if (toks[0].type !== "ident" || toks[1]?.type !== ":") return false;
  const isKnownVar = (v) => v.startsWith("--") && isVar(v);
  const prop = toks[0].value.toLowerCase();
  if (!INLINE_PROPS.has(prop) && !isKnownVar(toks[0].value)) return false;
  if (prop === "font-family") {
    const families = text.slice(toks[1].end, toks.at(-1).end).trim();
    return families !== "" && licensedFamilies(families) === families;
  }
  const value = toks.slice(2);
  const funcs = [];
  let parts = 0;
  return value.every((t, i) => {
    const word = t.value.toLowerCase();
    if (COLOUR_FUNC.test(funcs.at(-1)) && t.type !== ")") return t.type === "," || (t.type === "number" && /^\d{1,3}$/.test(t.value) && (++parts < 4 || Number(t.value) < 2));
    if (COLOUR_FUNC.test(word) && t.type === "function") parts = 0;
    if (t.type === "function") return funcs.push(word) > 0 && (INLINE_FUNCS.test(word) || COLOUR_FUNC.test(word));
    if (t.type === "(") return funcs.push("") > 0;
    if (t.type === ")") return funcs.pop() !== undefined;
    if (t.type === ",") return true;
    if (t.type === "delim") return /^[-+*/!]$/.test(t.value);
    if (t.type === "hash") return HEX.test(t.value) && t.value.length !== 4 && t.value.length !== 8;
    if (t.type === "ident") return isKnownVar(t.value) || INLINE_WORDS.has(word) || COLOURS.has(word);
    if (t.type === "url" || t.type === "string") return !prop.startsWith("--") && (t.type === "url" || isOwnString(t.value));
    if (t.type === "number") return COUNTS.has(prop) || Math.abs(Number(t.value)) === 1 || Number(t.value) === 0 || (value[i - 2]?.value === FLOAT_SCALE && t.value === "0.75");
    return t.type === "dimension" && isPlainSize(prop, t.value);
  });
}
