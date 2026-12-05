#!/usr/bin/env node

import fs from "node:fs";
import path from "node:path";

import { parse } from "../privacy-mirror/dom.mjs";
import { baseOf, needlesOf, textKinds } from "../privacy-mirror/kinds.mjs";
import { collectPeople, makeSwap } from "../privacy-mirror/scrub.mjs";

const fail = (msg) => {
  console.error(`privacy-mirror-check kinds: ${msg}`);
  process.exit(1);
};
const arg = (name) => {
  const i = process.argv.indexOf(name);
  return i > 0 && process.argv[i + 1] ? path.resolve(process.argv[i + 1]) : fail(`${name} <path> is required`);
};
const capture = arg("--capture");
const manifest = JSON.parse(fs.readFileSync(path.join(capture, "manifest.json"), "utf8"));
const plan = JSON.parse(fs.readFileSync(arg("--plan"), "utf8"));
if (!Array.isArray(manifest?.identities) || !manifest.identities.length) fail("manifest identities is not a list");
const [creator, fan] = ["creator", "fan"].map((role) => {
  const i = manifest.identities.find((v) => v?.role === role);
  if (!i?.username) fail(`manifest has no ${role} identity`);
  return { ...i, displayName: i.displayName || i.username };
});

const routeWords = new Set(plan.filter((p) => p?.kind === "page" && typeof p.url === "string").map((p) => p.url.toLowerCase().split("/").filter(Boolean)[0]).filter((w) => w && !/^\{[^}]*\}$/.test(w)));
const docs = manifest.entries.flatMap((entry) => {
  const file = path.resolve(capture, entry.file);
  return fs.existsSync(file) ? [{ entry, dom: parse(fs.readFileSync(file, "utf8")) }] : [];
});
const needles = needlesOf(manifest.identities);
const { peopleRe: people } = makeSwap(creator, fan, collectPeople(docs, needles, baseOf, routeWords));

const hits = [];
for (const { where, text } of JSON.parse(fs.readFileSync(0, "utf8"))) {
  const kinds = new Set();
  textKinds(String(text), kinds, { build: null, needles, people, readable: true });
  if (kinds.size) hits.push({ where, kinds: [...kinds] });
}
console.log(JSON.stringify(hits));
