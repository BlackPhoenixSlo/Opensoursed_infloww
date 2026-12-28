#!/usr/bin/env node

import { loadApp } from "./load-app.mjs";

const { privacyRouteOf } = await loadApp("lib/privacy-mirror-route.ts");
const { PRIVACY_MIRROR_SECTIONS } = await loadApp("lib/privacy-mirror-pages.ts");
const table = process.argv.includes("--empty-table") ? {} : PRIVACY_MIRROR_SECTIONS;
const pages = Object.entries(table).flatMap(([section, s]) =>
  Object.keys(s.pages)
    .filter((sub) => privacyRouteOf(section, sub ? sub.split("/") : [], table))
    .map((sub) => `${section}/${sub || "index"}`),
);
console.log(JSON.stringify(pages));
