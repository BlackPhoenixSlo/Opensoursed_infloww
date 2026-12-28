import { fold } from "./kinds.mjs";

export const plainWords = (v) => fold(v).replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const bare = (v) => v.replace(/^@/, "");
const NAME_WORD = /\p{L}.*\p{L}/u;
const MIN_GUARDED_AMOUNT = 100;

export function amountKey(v) {
  const digits = v.replace(/[^\d.,]/g, "");
  const cents = digits.match(/[.,](\d{1,2})$/);
  const whole = (cents ? digits.slice(0, cents.index) : digits).replace(/[.,]/g, "");
  return cents && (Number(cents[1]) || Number(whole) < MIN_GUARDED_AMOUNT) ? `${whole}.${cents[1].padEnd(2, "0")}` : whole;
}

const namesOf = (identities) => identities.flatMap(({ username, displayName }) => [username, displayName]).filter((v) => typeof v === "string" && fold(v).length > 1);
const textPieces = (t) => [t, ...t.split(/\n|<[^>]*>/)];

export function commonClashes({ names, ids, texts, amounts, common }, identities = []) {
  const keys = new Set(common.map(plainWords));
  const values = { names: [...names, ...namesOf(identities)], ids: [...ids, ...identities.flatMap((i) => (i.accountId ? [String(i.accountId)] : []))], texts: texts.flatMap(textPieces), amounts: [...amounts, ...amounts.map(amountKey)] };
  return Object.entries(values).flatMap(([kind, list]) => {
    const count = new Set(list.map(plainWords).filter((v) => keys.has(v))).size;
    return count ? [`${count} of the ${kind}`] : [];
  });
}

export function guardValues(supplied, identities = []) {
  const { names, ids, texts, amounts } = supplied;
  return {
    names: [...names.map(bare), ...texts.filter((t) => plainWords(t).length > 1), ...namesOf(identities)],
    ids: [...ids, ...amounts.filter((v) => Number(amountKey(v)) >= MIN_GUARDED_AMOUNT), ...identities.flatMap((i) => (i.accountId ? [String(i.accountId)] : []))],
  };
}

export function collectPeople(supplied, identities) {
  const common = new Set(supplied.common.map(plainWords));
  const fakes = new Map([...supplied.names, ...namesOf(identities.filter((i) => i.role !== "creator"))].map((v) => [fold(bare(v)), "@fan1"]));
  for (const v of namesOf(identities.filter((i) => i.role === "creator"))) fakes.set(fold(v), "@yourmodel");

  const known = new Map();
  let longest = 1;
  const add = (v, kind, entry) => {
    const key = plainWords(v);
    if (key.length < 2 || known.has(key)) return;
    known.set(key, { kind, entry, word: key });
    longest = Math.max(longest, key.split(" ").length);
  };
  const shown = [];
  supplied.names.forEach((v, i) => {
    add(v, v.startsWith("@") ? "handle" : "name", `names ${i + 1}`);
    if (!v.startsWith("@")) shown.push([v, `names ${i + 1}`]);
  });
  supplied.ids.forEach((v, i) => add(v, "id", `ids ${i + 1}`));
  identities.forEach(({ username, displayName, accountId }, i) => {
    const entry = `identity ${i + 1}`;
    if (username) add(username, "handle", entry);
    if (displayName) shown.push([displayName, entry]);
    if (accountId) add(String(accountId), "id", entry);
  });
  for (const [v, entry] of shown) add(v, "name", entry);
  for (const [v, entry] of shown) for (const w of plainWords(v).split(" ")) if (NAME_WORD.test(w) && !common.has(w)) add(w, "name", entry);
  const find = (value) => {
    const list = plainWords(value).split(" ");
    const hits = [];
    for (let i = 0; i < list.length; i++)
      for (let j = i + 1; j <= Math.min(list.length, i + longest); j++) {
        const hit = known.get(list.slice(i, j).join(" "));
        if (hit) hits.push(hit);
      }
    return hits;
  };

  const texts = new Map();
  supplied.texts.forEach((t, i) => {
    for (const piece of textPieces(t)) {
      const key = plainWords(piece);
      if (key && !texts.has(key)) texts.set(key, `texts ${i + 1}`);
    }
  });
  const amounts = new Map();
  supplied.amounts.forEach((v, i) => {
    const key = amountKey(v);
    if (Number(key)) for (const k of key.includes(".") ? [key] : [key, `${key}.00`]) if (!amounts.has(k)) amounts.set(k, `amounts ${i + 1}`);
  });
  return { fakes, find, texts, amounts };
}
