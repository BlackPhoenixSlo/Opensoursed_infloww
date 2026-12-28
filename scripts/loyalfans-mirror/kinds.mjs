import { isIPv6 } from "node:net";

import { forms } from "./dom.mjs";
import { CREDENTIAL, CREDENTIAL_FIELD, JOINT, UPLOAD_KEY, UPLOAD_KEY_FIELD, blank, esc, hasOpaque, hasSetupSecret, wordsAcrossTags } from "./scrub.mjs";

export const STATIC_URL = "/loyalfans-mirror/static";
export const BUILD_ID = /^[0-9a-f]{12}$/;
const OWN_HOST = /loyalfans\.com/i;
const THIRD_PARTY_HOSTS = [
  "google-analytics.com",
  "analytics.google.com",
  "googletagmanager.com",
  "googleapis.com",
  "googlesyndication.com",
  "gstatic.com",
  "dditscdn.com",
  "amazonaws.com",
  "zendesk.com",
  "hotjar.com",
  "polotno.com",
  "rollbar.com",
  "lovense-api.com",
  "influencery.com",
];
const THIRD_PARTY = new RegExp(THIRD_PARTY_HOSTS.map(esc).join("|"), "i");
const SCHEME = /(?<![a-z0-9+.-])(https?|wss?|javascript|vbscript):/gi;
const REMOTE = [
  /(?<![:\w/\\])[\\/]{2}[a-z0-9-]+\.[a-z]/i,
  /(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*:[\\/]{2}/i,
  /(?<![a-z0-9+.-])(?:mailto|tel|sms|blob|file|filesystem|intent):(?=\S)/i,
];
const DATA_URI = /(?<![\w-])data\s*:\s*[\w.+*-]*\s*[,;/]/i;
const EMAIL = /[\w.%+-]+@[a-z0-9][\w-]*(?:\.[\w-]+)*\.[a-z]{2,}/gi;
const HANDLE = /@[._-]*[\p{L}\d_]/u;
const CODES = "USD|EUR|GBP|CAD|AUD|CHF|BRL|MXN";
const ANY_CASE = CODES.replace(/[A-Z]/g, (c) => `[${c}${c.toLowerCase()}]`);
const MONEY = [
  new RegExp(`(?:\\p{Sc}|${CODES}|(?<!\\p{L})(?:${ANY_CASE}))[^\\p{L}\\p{N}]{0,8}\\p{N}`, "u"),
  new RegExp(`\\p{N}[^\\p{L}\\p{N}]{0,3}(?:\\p{Sc}|(?:${ANY_CASE})(?!\\p{L}))`, "u"),
];
const IPV4 = /(?<!\d|\d\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d|\.\d)/;
const IPV6_RUN = /(?<![\w:.])(?=[0-9a-f.]*:)[0-9a-f:.]+(?!\w)/gi;
const UUID = /[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}/i;
const NUMBERS = [
  /\d{9,}/,
  /(?<![\p{L}\d])\+\d(?:[\s().-]{0,3}\d){7,14}(?!\d)/u,
  /(?<!\d)\d{3}\)[\s.-]{0,3}\d{3}[\s.-]{0,3}\d{4}(?!\d)/,
  /(?<!\d)\d{3}[\s.-]{1,3}\d{3}[\s.-]{1,3}\d{4}(?!\d)/,
];
const DECIMAL = /(?<![\w.]|[a-z_]-)[-+]?\d{0,4}\.\d{1,17}(?!\d)/gi;
const spaced = (v) => v.replace(/\s+/g, " ");
const matches = (rules, v) => rules.some((re) => re.test(v));
const unbuild = (v, build) => (build ? v.replace(new RegExp(`${esc(STATIC_URL)}/${esc(build)}(?![\\w.-])`, "g"), `${STATIC_URL}/build`).replaceAll(`"${build}"`, '"build"') : v);

const isLeakyIPv6 = (run) => {
  const ip = run.replace(/\.+$/, "");
  return (ip.match(/:/g) || []).length >= 2 && ip !== "::" && isIPv6(ip);
};

export function hostKinds(v, kinds) {
  if (OWN_HOST.test(v)) kinds.add("loyalfans-host");
  if (THIRD_PARTY.test(v)) kinds.add("third-party-host");
}

export const fold = (v) => v.normalize("NFKD").replace(/\p{M}/gu, "").toLowerCase().replace(/[\s._-]+/g, " ").trim();
const squash = (v) => v.replace(/ /g, "");

export function supplied({ names = [], ids = [] } = {}) {
  const byName = [...new Set(names.map(fold))];
  const bySquashed = [...new Set(byName.map(squash))].filter((n) => n.length >= 6);
  const byId = [...new Set(ids.map(fold))].map((id) => [id, new RegExp(/^\d+$/.test(id) ? `(?<!\\d)${id}(?!\\d)` : esc(id))]);
  return (value, kinds) => {
    const v = fold(value);
    const flat = squash(v);
    if (byName.some((n) => v.includes(n)) || bySquashed.some((n) => flat.includes(n))) kinds.add("identity");
    if (byId.some(([id, re]) => v.includes(id) && re.test(v))) kinds.add("supplied-id");
  };
}

function readable(v, kinds) {
  if (HANDLE.test(v.replace(EMAIL, " "))) kinds.add("handle");
  if (matches(MONEY, v)) kinds.add("amount");
}
export const readableKinds = (value, kinds) => forms(value).all.forEach((v) => readable(spaced(blank(v)), kinds));

const MAX_CACHED = 200;
const NONE = supplied();
const caches = new WeakMap();

export function textKinds(value, kinds, { build, own = NONE, css = false, decimals = css } = {}) {
  if (!caches.has(own)) caches.set(own, new Map());
  const seen = caches.get(own);
  const key = `${build} ${css} ${decimals} ${value}`;
  let hits = seen.get(key);
  if (!hits) {
    readKinds(value, (hits = new Set()), { build, own, css, decimals });
    if (value.length <= MAX_CACHED) seen.set(key, hits);
  }
  for (const kind of hits) kinds.add(kind);
}

function readKinds(value, kinds, { build, own, css, decimals }) {
  const jointed = blank(unbuild(value, build));
  const { all, settled } = forms(jointed.replaceAll(JOINT, ""));
  if (!settled) kinds.add("encoding");
  const words = new Set(jointed.includes(JOINT) ? forms(jointed).all.flatMap(wordsAcrossTags) : []);
  for (const form of all) {
    const raw = blank(form);
    const v = spaced(raw);
    hostKinds(v, kinds);
    own(v, kinds);
    if (matches(CREDENTIAL, v)) kinds.add("credential");
    if (hasOpaque(v, words)) kinds.add("credential");
    if (hasSetupSecret(v)) kinds.add("credential");
    if (matches(UPLOAD_KEY, v)) kinds.add("upload-key");
    if (!css && matches(CREDENTIAL_FIELD, v)) kinds.add("credential");
    if (!css && matches(UPLOAD_KEY_FIELD, v)) kinds.add("upload-key");
    if (UUID.test(v)) kinds.add("uuid");
    const flat = raw.replace(/[\t\n\r]/g, "");
    for (const m of flat.matchAll(SCHEME)) kinds.add(/^(?:java|vb)script$/i.test(m[1]) ? "handler" : "remote");
    if (matches(REMOTE, flat)) kinds.add("remote");
    if (DATA_URI.test(flat)) kinds.add("data-uri");
    if (v.search(EMAIL) >= 0) kinds.add("email");
    if (IPV4.test(v)) kinds.add("ipv4");
    for (const m of v.matchAll(IPV6_RUN)) if (isLeakyIPv6(m[0])) kinds.add("ipv6");
    if (matches(NUMBERS, decimals ? v.replace(DECIMAL, " ") : v)) kinds.add("digit-run");
    if (!css) readable(v, kinds);
  }
}

export class Found extends Set {
  at = "file";
  hits = new Set();
  add(kind) {
    this.hits.add(`${kind} at ${this.at}`);
    return super.add(kind);
  }
  within(at, fn) {
    const prev = this.at;
    this.at = at;
    try {
      return fn();
    } finally {
      this.at = prev;
    }
  }
}
