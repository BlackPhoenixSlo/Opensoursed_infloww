import { decodedViews } from "./dom.mjs";
import { BRL, DATE_TOKEN, EMAIL, FAN_INDEX, PLACEHOLDER, asciiDigits, esc, hasCredential, isFakeDigits, isFakeUuid } from "./scrub.mjs";

export const STATIC_URL = "/privacy-mirror/static";
const SAFE_IPS = new Set(["127.0.0.1", "1.2.3.4"]);
const INVISIBLE = /[\p{Cf}\u00ad]/gu;
const views = (v) => [...new Set(decodedViews(v).flatMap((x) => [x, x.normalize("NFKC")]).flatMap((x) => [x, x.replace(INVISIBLE, "")]).flatMap((x) => [x, asciiDigits(x)]))];
const UUID_AT = /(?=[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12})/gi;
const fakeRef = (before, after) => new RegExp(`(?:${before})(?:[A-Za-z_][\\w-]*)?(?<!\\d)(12345678-1234-1234-1234-\\d{12})(?=${after})`, "dgi");
const FAKE_REF = { token: fakeRef("^#?", "$"), list: fakeRef("(?:^|\\s)", "$|\\s"), css: fakeRef(`url\\(\\s*["']?#`, `["']?\\s*\\)`) };
const SAFE_HANDLE = new RegExp(`^(?:${esc(PLACEHOLDER.username)}|username|fan${FAN_INDEX})$`, "i");
const PLACEHOLDER_GLUED = new RegExp(`^${esc(PLACEHOLDER.username)}(\\d+)$`, "i");
const isSafeHandle = (h) => SAFE_HANDLE.test(h) || isFakeDigits(h.match(PLACEHOLDER_GLUED)?.[1] ?? "x");
const HEX_ALPHA = /(?<=[:\s,(])(?<!url\([^)]*)#[\da-f]{8}(?=[\s;,)!}]|$)/gi;
const VUE_SCOPE = /data-v-([\da-f]{8})(?![\w-])/gi;
const VUE_KEYFRAMES = /@(?:-[a-z]+-)?keyframes\s+([\w-]+-([\da-f]{8}))(?![\w-])/gi;
const withoutCssNames = (v) => {
  const ids = new Set([...v.matchAll(VUE_SCOPE)].map((m) => m[1].toLowerCase()));
  const names = new Set([...v.matchAll(VUE_KEYFRAMES)].filter((m) => ids.has(m[2].toLowerCase())).map((m) => m[1]));
  return [...names].reduce((acc, n) => acc.replace(new RegExp(`(?<![\\w-])${esc(n)}(?![\\w-])`, "g"), ""), v.replace(HEX_ALPHA, "#").replace(VUE_SCOPE, "data-v-"));
};
const CPF = /(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)/g;
const CNPJ = /(?<!\d)\d{2}\.\d{3}\.\d{3}\/\d{4}-\d{2}(?!\d)/g;
const PHONE = /\+\s?55[\s.-]*\(?\d{2}\)?[\s.-]*\d(?:[\s.-]?\d){7,8}(?!\d)|(?<!\d)\(\d{2}\)\s?\d(?:[\s.-]?\d){7,8}(?!\d)/g;
const SIGNED = /[?&](?:x-amz-[\w-]*|x-goog-[\w-]*|signature|sig|expires|exp|key-pair-id|policy|token|access_token|auth|hmac|hdnts|hdnea)=/i;
const KYC_HOST = /(?:^|[^\w-])(?:[\w-]+\.)*(?:sumsub\.com|veriff\.(?:com|me)|cadastro\.io|combateafraude\.com|legitimuz\.com)\b/i;
const BAD_FAN_INDEX = new RegExp(`(?<![\\p{L}\\p{N}_])@?fan ?(?!(?:${FAN_INDEX})(?!\\p{N}))\\d+(?!\\p{N})`, "iu");
const isMask = (m) => !/[1-9]/.test(m.replace(/^\+\s?55/, ""));
const DIGIT_CHAIN = /\d+(?:[\s.\-/()]+\d+)+/g;
const isFakeMoney = (m) => (m.match(/\d+/g) || []).every(isFakeDigits);
const SPANNED_BRL = new RegExp(`(R\\$|BRL)\\s*\\0[\\s\\0]*(?![\\s\\0])(?=[-−–+]?\\d)(?!${DATE_TOKEN.source})`, "giu");
const SCHEME = /(?<![a-z0-9+.-])(https?|wss?|javascript):/gi;
const unbuild = (v, build) => (build ? v.replace(new RegExp(`${esc(STATIC_URL)}/${esc(build)}(?![\\w.-])`, "g"), `${STATIC_URL}/build`).replaceAll(`"${build}"`, '"build"') : v);

const WORD_NEEDLE = new Map();
const hasNeedle = (lower, n) => {
  if (n.length >= 6) return lower.includes(n);
  if (!WORD_NEEDLE.has(n)) WORD_NEEDLE.set(n, new RegExp(`(?<!\\p{L})${esc(n)}(?!\\p{L})`, "u"));
  return WORD_NEEDLE.get(n).test(lower);
};

export function textKinds(value, kinds, { build, needles = [], people = null, geometry = false, readable = false, css = false, idRef = false, opaqueCredentials = true } = {}) {
  value = unbuild(value, build);
  if (hasCredential(value, opaqueCredentials)) kinds.add("credential");
  for (let v of views(value)) {
    const fakes = new Set(idRef ? [...v.matchAll(FAKE_REF[idRef])].filter((m) => isFakeUuid(m[1])).map((m) => m.indices[1][0]) : []);
    for (const m of v.matchAll(UUID_AT)) if (!fakes.has(m.index)) kinds.add("pix-key");
    for (const at of [...fakes].sort((a, b) => b - a)) v = v.slice(0, at) + v.slice(at + 36);
    if (/privacy\.com\.br\b/i.test(v)) kinds.add("privacy-host");
    if (KYC_HOST.test(v)) kinds.add("kyc-host");
    if (SIGNED.test(v)) kinds.add("signed-url");
    for (const m of v.replace(SPANNED_BRL, "$1 ").matchAll(BRL)) if (!isFakeMoney(m[0])) kinds.add("brl");
    if (BAD_FAN_INDEX.test(v)) kinds.add("fan-index");
    const flat = v.replace(/[\t\n\r]/g, "");
    for (const m of flat.matchAll(SCHEME)) kinds.add(m[1].toLowerCase() === "javascript" ? "handler" : "remote");
    if (/(?<![:\w/\\])[\\/]{2}[a-z0-9-]+\.[a-z]/i.test(flat)) kinds.add("remote");
    if (/(?<![\w-])data:(?:\s*[\w.+-]+\/[\w.+-]+|,)/i.test(v)) kinds.add("data-uri");
    for (const m of v.matchAll(EMAIL)) if (m[0].toLowerCase() !== PLACEHOLDER.email) kinds.add("email");
    const lower = v.toLowerCase();
    if (needles.some((n) => hasNeedle(lower, n)) || (people && v.search(people) >= 0)) kinds.add("identity");
    if (!geometry) {
      for (const m of v.matchAll(/(?<!\d|\d\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d|\.\d)/g)) if (!SAFE_IPS.has(m[0]) && !m[0].split(".").every(isFakeDigits)) kinds.add("ipv4");
      if (/(?<![\w:])(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}(?![\w:])|(?<![\w:])(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4})?(?![\w:])/i.test(v)) kinds.add("ipv6");
    }
    for (const r of (css ? withoutCssNames(v) : v).matchAll(css ? /(?<![\d.])\d{8,}(?!\d)/g : /(?<!\d)\d{8,}(?!\d)/g)) if (!isFakeDigits(r[0])) kinds.add(r[0].length === 11 ? "cpf" : r[0].length === 14 ? "cnpj" : "digit-run");
    for (const m of v.matchAll(CPF)) if (!isMask(m[0])) kinds.add("cpf");
    for (const m of v.matchAll(CNPJ)) if (!isMask(m[0])) kinds.add("cnpj");
    for (const m of v.matchAll(PHONE)) if (!isMask(m[0])) kinds.add("phone");
    if (!geometry && !css)
      for (const [chain] of v.replace(DATE_TOKEN, "\0").matchAll(DIGIT_CHAIN)) {
        const groups = chain.match(/\d+/g);
        if (groups.join("").length >= 8 && !groups.every(isFakeDigits)) kinds.add("digit-run");
      }
    if (readable) for (const m of v.matchAll(/(?:^|[^\w.%+-])@([\w.]*\w)/g)) if (!isSafeHandle(m[1])) kinds.add("handle");
  }
}

export const pathOfUrl = (u) => {
  try {
    return new URL(u).pathname.replace(/\/+$/, "").toLowerCase() || "/";
  } catch {
    return null;
  }
};
export const baseOf = (entry) => `https://privacy.com.br${pathOfUrl(entry.final_url || entry.url) || "/"}`;
export const needlesOf = (identities) => identities.flatMap((i) => [i?.username, i?.displayName, i?.accountId]).filter((v) => typeof v === "string" && v).map((v) => v.toLowerCase());
