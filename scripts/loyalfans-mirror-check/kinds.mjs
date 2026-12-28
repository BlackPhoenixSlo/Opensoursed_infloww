#!/usr/bin/env node

import fs from "node:fs";

import { supplied, textKinds } from "../loyalfans-mirror/kinds.mjs";
import { guardValues } from "../loyalfans-mirror/people.mjs";

const given = JSON.parse(fs.readFileSync(process.argv[process.argv.indexOf("--supplied") + 1], "utf8"));
const own = supplied(guardValues({ texts: [], amounts: [], common: [], ...given }));
const recased = (text) => String(text).replace(/@(yourmodel|fan1)(?![\w.-])/gi, (handle) => handle.toLowerCase());
const hits = [];
for (const { where, text } of JSON.parse(fs.readFileSync(0, "utf8"))) {
  const kinds = new Set();
  textKinds(recased(text), kinds, { own });
  if (kinds.size) hits.push({ where, kinds: [...kinds] });
}
console.log(JSON.stringify(hits));
