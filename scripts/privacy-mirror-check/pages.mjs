#!/usr/bin/env node

import { register } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const APP = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../app") + path.sep;

register(
  "data:text/javascript," +
    encodeURIComponent(`
import fs from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";
const APP = ${JSON.stringify(APP)};
export async function resolve(s, c, next) {
  if (s.startsWith("@/lib/plugins.generated")) s = "@/lib/noPlugins";
  if (s.startsWith("@/")) s = pathToFileURL(APP + s.slice(2)).href;
  else if (s.startsWith(".") && c.parentURL?.startsWith("file:")) s = new URL(s, c.parentURL).href;
  if (s.startsWith("file:") && !/\\.[cm]?[jt]sx?$/.test(s))
    for (const ext of [".ts", "/index.ts"]) if (fs.existsSync(fileURLToPath(s + ext))) { s += ext; break; }
  return next(s, c);
}`),
);

const { privacyRouteOf } = await import(pathToFileURL(`${APP}lib/privacy-mirror-route.ts`).href);
const { PRIVACY_MIRROR_SECTIONS } = await import(pathToFileURL(`${APP}lib/privacy-mirror-pages.ts`).href);
const table = process.argv.includes("--empty-table") ? {} : PRIVACY_MIRROR_SECTIONS;
const pages = Object.entries(table).flatMap(([section, s]) =>
  Object.keys(s.pages)
    .filter((sub) => privacyRouteOf(section, sub ? sub.split("/") : [], table))
    .map((sub) => `${section}/${sub || "index"}`),
);
console.log(JSON.stringify(pages));
