export const PLACEHOLDERS = ["@yourmodel", "@fan1", "model@example.com", "$0", "$0.00"];
export const JOINT = "\uffff";
export const esc = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const placeholder = (values, continued) =>
  new RegExp(
    `(?<![^\\s"'(\\[,;:|${JOINT}])(?:${values.map(esc).join("|")})(?![^\\s"')\\],.;:!?|${JOINT}]|[,.;:!?]\\S|${JOINT}(?:[${continued}\\p{N}_+-]|[.,]\\S))`,
    "gu",
  );
const isMoney = (p) => p.startsWith("$");
const NAMES = placeholder(PLACEHOLDERS.filter((p) => !isMoney(p)), "\\p{L}");
const AMOUNTS = placeholder(PLACEHOLDERS.filter(isMoney), "\\p{Ll}");
export const blank = (v) => v.replace(NAMES, " ").replace(AMOUNTS, " ");

const FIELD_NAME = "(?:token|authorization|bearer|secret|passw(?:or)?d|passcode|api[\\s_-]*key|session)(?:[\\s_-]?(?:id|key|token|value))?";
export const NAMES_CREDENTIAL = new RegExp(FIELD_NAME, "i");
export const CREDENTIAL = [
  /eyJ[\w-]+\.[\w-]+/i,
  /\bbearer\s+[\w.+/=-]/i,
  /[a-f\d]{32,}/i,
  /NEXOSESSION/i,
];
export const CREDENTIAL_FIELD = [
  new RegExp(`${FIELD_NAME}["'\\]]*\\s*[:=]\\s*["'\\[{(]*\\s*[^\\s"'\\]}),;]`, "i"),
];
export const UPLOAD_KEY = [
  /(?<![a-z\d])adt(?:[^a-z\d][^}]{0,400}?(?<![a-z\d]))?[ps]k(?![a-z\d])/i,
  /(?<![a-z\d])(?:AKIA|ASIA)[A-Z\d]{16}(?![a-z\d])/i,
  /x-amz-(?:signature|credential|security-token)/i,
];
export const UPLOAD_KEY_FIELD = [
  /(?<![a-z\d])[ps]k["'\]]*\s*[:=]\s*["']*[^\s"',;}]/i,
];
const MIN_SECRET = 16;
const equalGroups = (letters, from) =>
  Array.from({ length: MIN_SECRET - from }, (_, i) => i + from).map(
    (n) => new RegExp(`(?<![A-Za-z\\d])(?:[${letters}2-7]{${n}}[\\s-]+){${Math.ceil(MIN_SECRET / n) - 1},}[${letters}2-7]{1,${n}}(?![A-Za-z\\d])`, "g"),
  );
const BASE32_GROUPS = [...equalGroups("A-Z", 2), ...equalGroups("a-z", 4)];
const CAPITAL_FOURS = /(?<![A-Za-z\d])(?=[2-7\s-]*[A-Z])(?:[A-Z2-7]{4}[\s-]+){3,}[A-Z2-7]{4}(?![A-Za-z\d])/;
const MIXED_GROUP = /(?:^|[\s-])(?=\d*[a-z])(?=[a-z]*\d)/i;
export const hasSetupSecret = (v) =>
  CAPITAL_FOURS.test(v) || BASE32_GROUPS.some((re) => [...v.matchAll(re)].some(([m]) => MIXED_GROUP.test(m) && m.replace(/[\s-]/g, "").length >= MIN_SECRET));

const TOKENS = [
  new RegExp(`[\\w${JOINT}-]{16,}`, "g"),
  new RegExp(`[\\w+/${JOINT}-]{40,}={0,2}`, "g"),
];
const SPLIT = /[-_+/=]+/;
const MIN_UID = 43;
const isMixed = (t) => /[a-z]/.test(t) && /[A-Z]/.test(t);
const hasBoth = (s) => /[a-z]/i.test(s) && /\d/.test(s);
const looksRandom = (t) =>
  (/^[\w-]+$/.test(t) && t.length >= MIN_UID) ||
  (t.length >= 40 && isMixed(t) && /[\d+=]/.test(t)) ||
  (/^[\w-]{24,}$/.test(t) && isMixed(t) && /\d/.test(t)) ||
  t.split(SPLIT).some((s) => (s.length >= 24 && hasBoth(s)) || /^[A-Z2-7]{16,}$/.test(s) || (/^[a-z2-7]{16,}$/.test(s) && hasBoth(s)));

const isKebab = (t) => {
  const parts = t.split(SPLIT).filter(Boolean);
  if (t.length >= MIN_UID && /\d/.test(t)) return false;
  return parts.every((s) => /^(?:[a-z]{1,20}\d{0,2}|\d{1,4})$/.test(s)) && parts.filter((s) => /\d/.test(s)).length <= 2;
};
const isWords = (t) => {
  const parts = t.split(JOINT).flatMap((s) => s.split(SPLIT)).filter(Boolean);
  return parts.every((s) => /^(?:[A-Z]?[a-z]{1,20}|[A-Z]{1,12}|\d{1,4}[KMkmhdwy]?)$/.test(s)) && parts.length * 3 <= t.length && !parts.every((s) => s.length === 4);
};
const tokens = (v) => TOKENS.flatMap((re) => [...v.matchAll(re)].map((m) => m[0]));
export const wordsAcrossTags = (v) => (v.includes(JOINT) ? tokens(v).filter(isWords).map((t) => t.replaceAll(JOINT, "")) : []);
export const hasOpaque = (v, words) => tokens(v).some((t) => looksRandom(t) && !isKebab(t) && !words.has(t));
