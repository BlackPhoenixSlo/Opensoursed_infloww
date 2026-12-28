#!/usr/bin/env node

import fs from "node:fs";

import { loadApp } from "../privacy-mirror-check/load-app.mjs";

const { loyalfansRouteOf } = await loadApp("lib/loyalfans-mirror-route.ts");
const { LOYALFANS_MIRROR_PAGES } = await loadApp("lib/loyalfans-mirror-pages.ts");
const { NOT_CAPTURED } = await loadApp("lib/loyalfans-mirror-not-captured.ts");
const args = process.argv.slice(2);
const given = (name) => (args.includes(name) ? args[args.indexOf(name) + 1] : null);
const table = args.includes("--empty-table") ? {} : LOYALFANS_MIRROR_PAGES;
const routeOf = (id) => loyalfansRouteOf(id.split("/"), null, table);
const plan = given("--plan") ? JSON.parse(fs.readFileSync(given("--plan"), "utf8")) : [];
const wanted = [...plan.filter((r) => r.kind === "page").map((r) => r.id), ...(given("--also")?.split(",") ?? [])];
const pages = Object.keys(table).filter((id) => routeOf(id)?.kind === "mirror");
const notYet = wanted.filter((id) => !Object.hasOwn(table, id)).map((id) => [id, routeOf(id)?.label ?? null]);
console.log(JSON.stringify({ pages, notYet, reasons: [...new Set(NOT_CAPTURED.values())] }));
