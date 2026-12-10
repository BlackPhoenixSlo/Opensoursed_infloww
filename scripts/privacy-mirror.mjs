#!/usr/bin/env node

import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { makeAssets } from "./privacy-mirror/assets.mjs";
import { iconHides } from "./privacy-mirror/icons.mjs";
import { DARK_KEY, THEME_MARKER, addChrome, addWires, chartPlaceholders, dropFirstRun, isBoot, OWN_CSS, themePlaceholders, darkLogos, isWire, logoWires, openerSelector, siblingWires, stateWires, tagHooks, topBarWires, wireHost } from "./privacy-mirror/wire.mjs";
import { STATIC_URL, baseOf, needlesOf, pathOfUrl } from "./privacy-mirror/kinds.mjs";
import { install, printSummary } from "./privacy-mirror/output.mjs";
import { NAV_SECTIONS, placeOf } from "./privacy-mirror/sections.mjs";
import { PROSE_ATTRS, clearFields, collectPeople, countTemplates, dropIds, esc, fakeIds, fakeNumbers, hasCredential, scrubIdentity, shortNgIds, sitePath, makeSwap, ruleOf, scrubText } from "./privacy-mirror/scrub.mjs";

import { htmlOf, parse, withParsedCleanup } from "./privacy-mirror/dom.mjs";
import { HTML_NS, SVG_NS, SAFE_NAME, URL_ATTR, GEOMETRY, attrKinds, elementKinds, isStyle, cssAnalyze, cssKinds } from "./privacy-mirror/markup-policy.mjs";
import { attributeTextKinds, guard, isBadEncoding, selfTest } from "./privacy-mirror/guard.mjs";

const BLANK_PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNokAcAASIAoKF1hJwAAAAASUVORK5CYII=", "base64");

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const MANAGER = "/privacy-manager";
class MirrorFail extends Error {}
let _fail = (msg) => {
  console.error(`privacy-mirror: ${msg}`);
  process.exit(1);
};
const fail = (msg) => _fail(msg);

let CHECK = false;
let CAPTURE = "";
let PLAN = "";
let OUT = "";
let LIB = "";
let STAGE = "";
let OLD = "";
let LIST = "";
let BUILD_TS = "";

function configure(argv) {
  const args = [...argv];
  const flag = (name) => {
    const i = args.indexOf(name);
    if (i < 0) return undefined;
    const v = args.splice(i, 2)[1];
    if (!v) fail(`${name} needs a path`);
    return path.resolve(v);
  };
  CHECK = args.includes("--check") && args.splice(args.indexOf("--check"), 1).length > 0;
  CAPTURE = flag("--capture") || path.join(os.homedir(), "Downloads/privacy-live-capture");
  PLAN = flag("--plan") || path.join(REPO, "fansly/capture/mirror_plan.privacy.json");
  OUT = flag("--out") || path.join(REPO, "app/public/privacy-mirror");
  LIB = flag("--lib") || path.join(REPO, "app/lib");
  if (args.length) fail(`unknown argument ${args[0]}`);
  STAGE = `${OUT}.tmp`;
  OLD = `${OUT}.old`;
  LIST = path.join(LIB, "privacy-mirror-pages.ts");
  BUILD_TS = path.join(LIB, "privacy-mirror-build.ts");
}

const sentence = (s) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
const labelOf = (slug) => sentence(slug.replace(/[-/]+/g, " "));
const isHole = (seg) => /^\{[^}]*\}$/.test(seg);

function routerOf(plan, username) {
  const routes = plan
    .filter((e) => e?.kind === "page" && typeof e.id === "string" && typeof e.url === "string")
    .flatMap((e) => {
      const route = { id: e.id, ...placeOf(e.id) };
      const paths = [e.url, ...(typeof e.nav === "string" ? [e.nav.split("?")[0]] : [])];
      return paths.map((u) => {
        const parts = u.toLowerCase().split("/").filter(Boolean);
        return { parts, holes: parts.filter(isHole).length, route };
      });
    })
    .sort((a, b) => a.holes - b.holes);
  const words = new Set(routes.map((r) => r.parts[0]).filter((w) => w && !isHole(w)));
  const routeOf = (p) => {
    const s = p.toLowerCase().split("/").filter(Boolean);
    if (s.some((x) => !/^[\w.-]+$/.test(x))) return null;
    const fits = (x, i) => (x === "{username}" ? s[i] === username : isHole(x) || x === s[i]);
    return routes.find((r) => r.parts.length === s.length && r.parts.every(fits))?.route || null;
  };
  return { routeOf, words };
}

const keyOf = (route) => `${route.section}/${route.sub}`;
const fileOf = (section, sub) => `${section}/${sub || "index"}.html`;
const hrefOf = (section, sub) => (sub ? `${MANAGER}/${section}/${sub}` : `${MANAGER}/${section}`);
const titleOf = (section, sub) => {
  const state = sub.match(/^(?:(.*)\/)?state-([^/]+)$/);
  if (state) return `${titleOf(section, state[1] || "")}: ${labelOf(state[2])}`;
  return sub ? `${labelOf(section)}: ${labelOf(sub)}` : labelOf(section);
};

const isMedia = (el, name) => (el.localName === "img" && name === "src") || (el.localName === "image" && /^(?:xlink:)?href$/.test(name));
function cssScrub(raw, ctx) {
  const { text, cuts, fatal } = cssAnalyze(raw, ctx);
  if (fatal) return null;
  let out = "";
  let at = 0;
  for (const [start, end, fill] of cuts.sort((a, b) => a[0] - b[0])) {
    if (start >= at) out += text.slice(at, start) + fill;
    at = Math.max(at, end);
  }
  out += text.slice(at);
  const kinds = new Set();
  cssKinds(out, ctx, kinds);
  return kinds.size ? null : out;
}

function scrubAttr(el, attr, ctx, rule) {
  const { name } = attr;
  if (hasCredential(attr.value)) return void el.removeAttributeNode(attr);
  const kept = URL_ATTR.test(name) ? attr.value : GEOMETRY(el, name) ? attr.value.replace(/(\.\d{4})\d{4,}/g, "$1") : dropIds(name, attr.value);
  if (!kept && attr.value) return void el.removeAttributeNode(attr);
  const swapped = () => scrubIdentity(kept, ctx.swap);
  const value = URL_ATTR.test(name) ? kept
    : PROSE_ATTRS.has(name) ? scrubText(kept, rule, ctx, el, name)
    : name === "value" || name === "content" ? fakeNumbers(swapped())
    : swapped();
  const kinds = new Set();
  attrKinds(el, name, value, ctx, kinds);
  if (name !== "style") attributeTextKinds(el, name, value, ctx, kinds);
  if (!kinds.size) {
    if (value !== attr.value) attr.value = value;
    return;
  }
  if (isMedia(el, name)) return void (attr.value = ctx.blank);
  const css = name === "style" ? cssScrub(value, ctx) : null;
  if (css !== null) attr.value = css;
  else el.removeAttributeNode(attr);
}

function scrubTree(node, ctx, rule) {
  if (node.nodeType === node.DOCUMENT_NODE) {
    shortNgIds(node);
    fakeIds(node);
  }
  for (const n of [...node.childNodes]) {
    if (n.nodeType === n.TEXT_NODE) {
      if (!isStyle(node)) n.data = scrubText(n.data, rule, ctx, node);
    } else if (n.nodeType === n.ELEMENT_NODE) {
      const kinds = new Set();
      elementKinds(n, kinds, ctx);
      if (kinds.size) {
        n.remove();
        continue;
      }
      clearFields(n);
      const own = ruleOf(n) || rule;
      for (const a of [...n.attributes]) scrubAttr(n, a, ctx, isWire(n) ? undefined : own);
      if (!isStyle(n)) scrubTree(n, ctx, own);
      else {
        const css = cssScrub(n.textContent, ctx);
        if (css === null) n.remove();
        else n.textContent = css;
      }
    } else if (n.nodeType !== n.DOCUMENT_TYPE_NODE) n.remove();
  }
}

const docBaseOf = (entry, doc) => {
  try {
    return new URL(doc.querySelector("base[href]")?.getAttribute("href") || "", baseOf(entry)).href;
  } catch {
    return baseOf(entry);
  }
};
function buildPage(dom, ctx, base, wires) {
  const linkOf = (v) => {
    const p = sitePath(v, base);
    if (!p) return null;
    const route = ctx.aliases.get(p) || ctx.routeOf(p);
    const page = route && ctx.pages.get(keyOf(route));
    return page ? hrefOf(page.section, page.sub) : null;
  };
  const doc = dom.window.document;
  for (const a of doc.getElementsByTagNameNS(HTML_NS, "a")) {
    a.removeAttribute("target");
    if (!a.hasAttribute("href")) continue;
    const target = linkOf(a.getAttribute("href"));
    a.setAttribute("href", target || "#");
    if (target) a.setAttribute("target", "_top");
  }
  addWires([...wires, ...logoWires(doc, linkOf("/"))]);
  scrubTree(doc, ctx);
  const counts = countTemplates(doc);
  dropFirstRun(doc);
  themePlaceholders(doc, ctx.blank);
  darkLogos(doc, ctx.blank);
  const canvases = chartPlaceholders(doc);
  addChrome(doc);
  return { html: htmlOf(dom), canvases, counts };
}

function readTable(text) {
  const sections = [];
  for (const line of text.split("\n")) {
    const s = line.match(/^  ("(?:[^"\\]|\\.)*"): \{$/);
    if (s) sections.push({ section: JSON.parse(s[1]), index: null, subs: [] });
    const i = line.match(/^    index: ("(?:[^"\\]|\\.)*"),$/);
    if (i && sections.length) sections.at(-1).index = JSON.parse(i[1]);
    const p = line.match(/^      ("(?:[^"\\]|\\.)*"): "(?:[^"\\]|\\.)*",$/);
    if (p && sections.length) sections.at(-1).subs.push(JSON.parse(p[1]));
  }
  return sections;
}

function readMap(text, name) {
  const block = text.match(new RegExp(`\\nexport const ${name}: Record<string, string> = \\{\\n([\\s\\S]*?)\\};\\n`))?.[1] || "";
  return [...block.matchAll(/^  ("(?:[^"\\]|\\.)*"): ("(?:[^"\\]|\\.)*"),$/gm)].map((m) => [JSON.parse(m[1]), JSON.parse(m[2])]);
}

function treeProblems(root, listText, buildText, { siblings }) {
  const problems = [];
  const listName = path.basename(LIST);
  const sections = readTable(listText);
  const listed = new Set();
  const hrefs = new Set();
  for (const { section, index, subs } of sections) {
    if (!subs.includes(index)) problems.push(`${listName}: ${section} index is not a listed page`);
    if (!NAV_SECTIONS.includes(section)) problems.push(`${listName}: section ${section} is not a nav section, so its pages are not routable`);
    for (const sub of subs) {
      const reached = sub || index;
      if (NAV_SECTIONS.includes(section) && (!subs.includes(reached) || fileOf(section, reached) !== fileOf(section, sub))) problems.push(`${listName}: pages/${fileOf(section, sub)} is not routable`);
      if (listed.has(fileOf(section, sub))) problems.push(`${listName}: two pages share pages/${fileOf(section, sub)}`);
      listed.add(fileOf(section, sub));
      hrefs.add(hrefOf(section, sub));
      if (sub === index) hrefs.add(hrefOf(section, ""));
    }
  }
  const byFile = new Map();
  const entries = readMap(listText, "PRIVACY_MIRROR_ENTRIES");
  for (const [id, file] of entries) {
    if (!listed.has(file)) problems.push(`${listName}: entry ${id} maps to pages/${file}, which is not a listed page`);
    else if (byFile.has(file)) problems.push(`${listName}: entries ${byFile.get(file)} and ${id} both map to pages/${file}`);
    else byFile.set(file, id);
  }
  for (const f of [...listed].sort()) if (!byFile.has(f)) problems.push(`${listName}: pages/${f} has no audited manifest entry`);
  const entryIds = new Set(entries.map(([id]) => id));
  const redirects = readMap(listText, "PRIVACY_MIRROR_REDIRECTS");
  for (const [kind, pairs] of [["entry", entries], ["redirect", redirects]]) for (const id of new Set(pairs.map(([id]) => id).filter((id, i, ids) => ids.indexOf(id) !== i))) problems.push(`${listName}: ${kind} ${id} is listed twice`);
  for (const [id, file] of redirects) {
    if (entryIds.has(id)) problems.push(`${listName}: entry ${id} is both a page and a redirect`);
    else if (!byFile.has(file)) problems.push(`${listName}: redirect ${id} lands on pages/${file}, which has no audited page`);
  }
  const pagesDir = path.join(root, "pages");
  const files = new Set();
  const walk = (d, prefix) => {
    for (const e of fs.existsSync(d) ? fs.readdirSync(d, { withFileTypes: true }) : []) {
      if (e.isDirectory()) walk(path.join(d, e.name), `${prefix}${e.name}/`);
      else if (e.name.endsWith(".html")) files.add(`${prefix}${e.name}`);
    }
  };
  walk(pagesDir, "");
  for (const f of [...listed].sort()) if (!files.has(f)) problems.push(`${listName}: pages/${f} is listed but has no file`);
  for (const f of [...files].sort()) {
    if (!listed.has(f)) {
      problems.push(`pages/${f}: not listed in ${listName}`);
      continue;
    }
    const doc = parse(fs.readFileSync(path.join(pagesDir, f), "utf8")).window.document;
    for (const a of doc.querySelectorAll("a[href]")) if (a.getAttribute("href").startsWith(MANAGER) && !hrefs.has(a.getAttribute("href"))) problems.push(`pages/${f}: a Privacy Manager link resolves to no listed page`);
    if ([...doc.querySelectorAll("head > script")].filter(isBoot).length !== 1) problems.push(`pages/${f}: the dark boot script is missing`);
  }
  const notice = path.join(root, "NOTICE.md");
  if (!fs.statSync(notice, { throwIfNoEntry: false })?.isFile()) problems.push("NOTICE.md is missing");
  else if (fs.readFileSync(notice, "utf8") !== NOTICE) problems.push("NOTICE.md is not the generated notice");
  const build = buildText.match(BUILD_RE)?.[1];
  if (!build || !fs.statSync(path.join(root, "static", build), { throwIfNoEntry: false })?.isDirectory()) problems.push(`${path.basename(BUILD_TS)}: the build is not a dir under static/`);
  if (siblings) for (const s of [STAGE, OLD]) if (fs.existsSync(s)) problems.push(`${path.basename(s)} exists beside the mirror`);
  return [...new Set(problems)];
}

const HEADER = "// Generated by scripts/privacy-mirror.mjs; do not edit by hand.\n";

const sectionsOf = (pages) => [...new Set([...pages.values()].map((p) => p.section))].sort();

const mapText = (name, pairs) => `export const ${name}: Record<string, string> = {
${[...pairs].sort(([a], [b]) => a.localeCompare(b)).map(([id, file]) => `  ${JSON.stringify(id)}: ${JSON.stringify(file)},\n`).join("")}};
`;

function tableText(pages, entries, redirects) {
  const bySection = sectionsOf(pages).map((s) => [s, [...pages.values()].filter((p) => p.section === s).sort((a, b) => a.sub.localeCompare(b.sub))]);
  const body = bySection
    .map(
      ([section, ps]) => `  ${JSON.stringify(section)}: {
    index: "",
    pages: {
${ps.map((p) => `      ${JSON.stringify(p.sub)}: ${JSON.stringify(titleOf(section, p.sub))},`).join("\n")}
    },
  },
`,
    )
    .join("");
  return `${HEADER}
export interface PrivacyMirrorSection {
  index: string;
  pages: Record<string, string>;
}

export const PRIVACY_MIRROR_SECTIONS: Record<string, PrivacyMirrorSection> = {
${body}};

${mapText("PRIVACY_MIRROR_ENTRIES", entries)}
${mapText("PRIVACY_MIRROR_REDIRECTS", redirects)}`;
}

const BUILD_RE = /PRIVACY_MIRROR_BUILD: string \| null = "([\w-][\w.-]*)";/;
const buildText = (build) => `${HEADER}
export const PRIVACY_MIRROR_BUILD: string | null = ${JSON.stringify(build)};
`;

const NOTICE = `# privacy-mirror

Contains Privacy's CSS and markup, mirrored for an internal look-alike of its creator UI (Privacy Manager).
Ships to every target, public included (owner 2026-11-28; ADR-0067 superseded). Generated by scripts/privacy-mirror.mjs.
`;

function generatedProblems(root, list, buildTs) {
  const pages = new Map();
  const walk = (d, prefix) => {
    for (const e of fs.existsSync(d) ? fs.readdirSync(d, { withFileTypes: true }) : []) {
      if (e.isDirectory()) walk(path.join(d, e.name), `${prefix}${e.name}/`);
      else if (e.name.endsWith(".html")) {
        const [section, ...rest] = `${prefix}${e.name.slice(0, -5)}`.split("/");
        const sub = rest.join("/") === "index" ? "" : rest.join("/");
        pages.set(`${section}/${sub}`, { section, sub });
      }
    }
  };
  walk(path.join(root, "pages"), "");
  const builds = fs.existsSync(path.join(root, "static")) ? fs.readdirSync(path.join(root, "static")) : [];
  const problems = [];
  if (list !== tableText(pages, new Map(readMap(list, "PRIVACY_MIRROR_ENTRIES")), new Map(readMap(list, "PRIVACY_MIRROR_REDIRECTS")))) problems.push(`${path.basename(LIST)} is not what the generator writes for this tree`);
  if (builds.length !== 1 || buildTs !== buildText(builds[0])) problems.push(`${path.basename(BUILD_TS)} is not what the generator writes for this tree`);
  return problems;
}

function check() {
  if (!fs.existsSync(OUT)) {
    console.log(`privacy-mirror --check: no mirror in this tree (${path.basename(OUT)} absent)`);
    return;
  }
  const read = (f) => (fs.existsSync(f) ? fs.readFileSync(f, "utf8") : "");
  const list = read(LIST);
  const buildTs = read(BUILD_TS);
  const leaks = guard(OUT, buildTs.match(BUILD_RE)?.[1], [
    { where: path.basename(LIST), text: list },
    { where: path.basename(BUILD_TS), text: buildTs },
  ], BLANK_PNG);
  const problems = leaks.length ? leaks : [...treeProblems(OUT, list, buildTs, { siblings: true }), ...generatedProblems(OUT, list, buildTs)];
  if (problems.length) fail(`check failed (${problems.length}):\n  ${problems.join("\n  ")}`);
  console.log(`privacy-mirror --check: ${readTable(list).reduce((n, s) => n + s.subs.length, 0)} pages match the table; no leak found`);
}

const readJson = (file, what) => {
  try {
    return JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    return fail(`${what} is missing or not JSON`);
  }
};

function main(env = process.env) {
  if (fs.existsSync(OLD)) fail(`${path.basename(OLD)} exists from a killed swap; restore or remove it first`);
  const manifest = readJson(path.join(CAPTURE, "manifest.json"), "capture manifest.json");
  const plan = readJson(PLAN, "mirror plan");
  if (manifest?.audit?.passed !== true) fail("capture audit did not pass");
  if (manifest.complete !== true) fail("capture is not complete");
  if (!Array.isArray(plan)) fail("mirror plan is not a list");
  for (const k of ["entries", "skipped", "identities"]) if (!Array.isArray(manifest[k])) fail(`manifest ${k} is not a list`);
  const { entries, skipped, identities } = manifest;
  const passedSessions = new Set((Array.isArray(manifest.audit.sessions) ? manifest.audit.sessions : []).filter((v) => v?.verdict === "pass").map((v) => v.id));
  for (const e of entries) if (!passedSessions.has(e?.session)) fail(`entry ${e?.id}: session did not pass audit`);
  const planById = new Map(plan.map((p) => [p.id, p]));
  const captured = new Set(entries.map((e) => e.id));
  const skippedIds = new Set(skipped.map((s) => s.id));
  for (const id of planById.keys()) if (!captured.has(id) && !skippedIds.has(id)) fail(`plan id ${id} is neither captured nor skipped`);
  for (const id of skippedIds) if (!planById.get(id)?.optional) fail(`skipped id ${id} is not optional in the plan`);
  const [creator, fan] = ["creator", "fan"].map((role) => {
    const found = identities.filter((i) => i?.role === role);
    if (!found[0]?.username) fail(`manifest has no ${role} identity`);
    if (found.length > 1) fail(`manifest holds the ${role} role twice`);
    if (typeof found[0].accountId !== "string" || !/^\d+$/.test(found[0].accountId)) fail(`manifest ${role} accountId is not a string of digits`);
    return { ...found[0], displayName: found[0].displayName || found[0].username };
  });
  const username = creator.username.toLowerCase();
  const { routeOf, words: routeWords } = routerOf(plan, username);
  const needles = needlesOf(identities);
  const build = manifest.bundle_hash;
  if (typeof build !== "string" || !SAFE_NAME.test(build)) fail("manifest bundle_hash is not a plain name");
  const unhashed = entries.filter((e) => e.bundle_hash === "").length;
  const hashes = new Set([build, ...entries.map((e) => e.bundle_hash).filter((h) => h !== "")]);
  if (hashes.size > 1) fail(`entries carry ${hashes.size} bundle hashes; re-capture on one privacy.com.br build`);

  const pages = new Map();
  const aliases = new Map();
  const root = path.resolve(CAPTURE);
  const fileIn = (f) => {
    const file = typeof f === "string" ? path.resolve(root, f) : null;
    return file && file.startsWith(root + path.sep) && fs.statSync(file, { throwIfNoEntry: false })?.isFile() ? file : null;
  };
  const readAudited = (entry, file) => {
    const buf = fs.readFileSync(file);
    if (createHash("sha256").update(buf).digest("hex") !== entry.sha256?.file) fail(`entry ${entry.id}: capture digest mismatch`);
    return buf;
  };
  let named = false;
  for (const entry of entries) {
    const file = fileIn(entry.file);
    if (file && readAudited(entry, file).toString("utf8").toLowerCase().includes(username)) named = true;
  }
  if (!named) fail("creator username appears in no captured document");
  const docs = [];
  const landed = [];
  for (const e of entries) {
    if (e.kind === "state") continue;
    if (e.kind !== "page") fail(`entry ${e.id}: kind is neither page nor state`);
    const file = fileIn(e.file);
    if (!file) fail(`entry ${e.id}: file missing`);
    const from = pathOfUrl(e.url);
    const landing = pathOfUrl(e.final_url || e.url);
    const own = from && routeOf(from);
    let route = landing && routeOf(landing);
    if (!route && own) {
      route = own;
      if (landing) aliases.set(landing, own);
    }
    if (!route) fail(`entry ${e.id}: route not mapped`);
    const outside = [e.id, route.id].find((id) => !placeOf(id));
    if (outside) fail(`entry ${e.id}: page ${outside} is outside the section table`);
    const key = keyOf(route);
    landed.push({ e, file, from, landing, route, key, owns: !!own && keyOf(own) === key });
  }
  const owners = new Map();
  for (const l of landed) if (l.owns && !owners.has(l.key)) owners.set(l.key, l.e.id);
  const redirects = new Map();
  for (const { e, file, from, landing, route, key, owns } of landed) {
    if (from && from !== landing) aliases.set(from, route);
    if (!owns && owners.has(key)) {
      redirects.set(e.id, key);
      continue;
    }
    if (pages.has(key)) fail(`entries ${pages.get(key).id} and ${e.id} both map to ${key}`);
    pages.set(key, { id: e.id, section: route.section, sub: route.sub });
    docs.push({ entry: e, key, file });
  }
  const keyById = new Map([...docs.map((d) => [d.entry.id, d.key]), ...redirects]);
  const openers = new Map();
  const sames = [];
  const openerOf = (e, wire) => {
    const own = openerSelector(e.opener);
    if (wire === undefined) return own;
    if (own) fail(`entry ${e.id}: plan wire set but the capture opener is already a selector`);
    const sel = typeof wire === "string" && openerSelector(wire);
    if (!sel) fail(`entry ${e.id}: plan wire is not a plain selector`);
    return sel;
  };
  for (const e of entries.filter((x) => x.kind === "state")) {
    const file = fileIn(e.file);
    if (!file) fail(`entry ${e.id}: file missing`);
    const name = e.id.split("/").at(-1).match(/^state-([a-z0-9]+(?:-[a-z0-9]+)*)$/)?.[1];
    if (!name) fail(`entry ${e.id}: a State id must end in state-<name>`);
    const parentKey = keyById.get(planById.get(e.id)?.parent);
    if (!parentKey) fail(`entry ${e.id}: its plan parent is not a captured page`);
    if (typeof e.opener !== "string" || !e.opener) fail(`entry ${e.id}: no opener`);
    const { same, wire, via } = planById.get(e.id);
    if (same !== undefined) {
      if (via !== undefined) fail(`entry ${e.id}: plan same and via together`);
      if (planById.get(same)?.same !== undefined) fail(`entry ${e.id}: plan same ${same} is itself a same row`);
      sames.push({ e, same, parentKey, opener: wire === undefined ? null : openerOf(e, wire) });
      continue;
    }
    openers.set(e.id, openerOf(e, wire));
    const { section, sub } = pages.get(parentKey);
    const stateSub = sub ? `${sub}/state-${name}` : `state-${name}`;
    const key = `${section}/${stateSub}`;
    if (pages.has(key)) fail(`entries ${pages.get(key).id} and ${e.id} both map to ${key}`);
    pages.set(key, { id: e.id, section, sub: stateSub, parentKey });
    docs.push({ entry: e, key, file });
  }
  for (const s of sectionsOf(pages)) if (!pages.has(`${s}/`)) fail(`section ${s} has no root page`);

  const cleanupStage = () => {
    if (!env.PRIVACY_MIRROR_KEEP_STAGE) fs.rmSync(STAGE, { recursive: true, force: true });
    for (const f of [LIST, BUILD_TS]) fs.rmSync(`${f}.tmp`, { force: true });
  };
  process.on("exit", cleanupStage);
  try {
  fs.rmSync(STAGE, { recursive: true, force: true });
  const parsed = [];
  const unreadable = [];
  for (const { entry, key, file } of docs) {
    const buf = readAudited(entry, file);
    if (isBadEncoding(buf)) unreadable.push(`pages/${fileOf(pages.get(key).section, pages.get(key).sub)}: encoding`);
    else {
      const dom = parse(buf.toString("utf8"));
      if (!dom.window.document.body?.classList.contains(THEME_MARKER)) fail(`entry ${entry.id}: captured dark; re-capture in the light theme`);
      parsed.push({ entry, key, dom });
    }
  }
  if (unreadable.length) fail(`leak guard failed, nothing written:\n  ${unreadable.join("\n  ")}`);
  const wires = new Map();
  const domOf = new Map(parsed.map((p) => [p.key, p.dom]));
  const states = [];
  const opens = new Map();
  const keyOfId = new Map([...pages].map(([k, p]) => [p.id, k]));
  const fromOf = (entry) => {
    const { parentKey } = pages.get(keyOfId.get(entry.id));
    const via = planById.get(entry.id).via;
    const fromKey = via === undefined ? parentKey : keyOfId.get(via);
    if (via !== undefined && pages.get(fromKey)?.parentKey !== parentKey) fail(`entry ${entry.id}: via ${via} is not a captured State under the same parent`);
    return fromKey;
  };
  const openedBy = new Map();
  for (const { entry, key } of parsed.filter((p) => pages.get(p.key).parentKey && openers.get(p.entry.id))) {
    const fromKey = fromOf(entry);
    const open = domOf.get(fromKey).window.document.querySelector(openers.get(entry.id));
    if (!open) fail(`entry ${entry.id}: opener matches nothing in ${planById.get(entry.id).via ? `its via State ${planById.get(entry.id).via}` : "its parent"}`);
    const host = wireHost(open);
    const first = (openedBy.get(fromKey) || []).find(([h]) => h === host)?.[1];
    if (first) {
      redirects.set(entry.id, first);
      keyOfId.set(entry.id, first);
      pages.delete(key);
      continue;
    }
    openedBy.set(fromKey, [...(openedBy.get(fromKey) || []), [host, key]]);
  }
  parsed.splice(0, parsed.length, ...parsed.filter((p) => pages.has(p.key)));
  for (const { e, same, parentKey, opener } of sames) {
    const k = keyOfId.get(same);
    if (!pages.has(k)) fail(`entry ${e.id}: plan same ${same} is not a captured page`);
    redirects.set(e.id, k);
    keyOfId.set(e.id, k);
    if (!opener) continue;
    const open = domOf.get(parentKey).window.document.querySelector(opener);
    if (!open) fail(`entry ${e.id}: plan wire matches nothing in its parent`);
    const to = pages.get(k);
    if (k !== parentKey) opens.set(domOf.get(parentKey), [...(opens.get(domOf.get(parentKey)) || []), [open, "oi-state-link", hrefOf(to.section, to.sub), "Open"]]);
    states.push({ doc: null, from: parentKey, opener, href: hrefOf(to.section, to.sub) });
  }
  for (const { entry, key, dom } of parsed) {
    const { section, sub, parentKey } = pages.get(key);
    if (!parentKey) continue;
    const fromKey = fromOf(entry);
    const opener = openers.get(entry.id);
    const from = pages.get(fromKey);
    const w = stateWires(domOf.get(fromKey).window.document, dom.window.document, opener, hrefOf(section, sub), hrefOf(from.section, from.sub));
    wires.set(dom, w.state);
    if (!opener) continue;
    if (!w.parent.length) fail(`entry ${entry.id}: opener matches nothing in ${pages.get(fromKey).id}, the State its via ${planById.get(entry.id).via} redirects to`);
    const fromDom = domOf.get(fromKey);
    opens.set(fromDom, [...(opens.get(fromDom) || []), ...w.parent]);
    states.push({ doc: dom.window.document, from: fromKey, opener, href: hrefOf(section, sub), wires: w.state });
  }
  for (const [d, list] of opens) {
    if (wires.has(d)) wires.get(d).push(...list);
    else wires.set(d, list);
  }
  siblingWires(states);
  const homeRoute = routeOf("/");
  const homeKey = homeRoute && keyOf(homeRoute);
  if (domOf.has(homeKey)) {
    for (const { dom } of parsed) if (!wires.has(dom)) wires.set(dom, []);
    topBarWires(states, homeKey, domOf.get(homeKey).window.document, parsed.map(({ dom }) => [dom.window.document, wires.get(dom)]));
  }
  const creatorNames = [creator.username, creator.displayName, creator.accountId].map((v) => v.toLowerCase());
  let rails = 0;
  for (const { key, dom } of parsed) {
    const hooks = tagHooks(dom.window.document, { profileRoot: key === "profile/", names: creatorNames });
    if (key === "profile/" && !hooks.avatar && !hooks.banner) fail("the profile root page has no avatar or banner tag");
    rails += hooks.rail;
  }
  if (!rails) fail("no page has a tagged rail");
  for (const p of aliases.keys()) for (const w of p.toLowerCase().split("/").filter(Boolean).slice(0, 1)) routeWords.add(w);
  const people = collectPeople(parsed, needles, baseOf, routeWords);
  const { swap, peopleRe } = makeSwap(creator, fan, people);
  fs.mkdirSync(path.join(STAGE, "static", build), { recursive: true });
  fs.writeFileSync(path.join(STAGE, "static", build, "oi-blank.png"), BLANK_PNG);
  const blank = `${STATIC_URL}/${build}/oi-blank.png`;
  const ctx = { routeOf, pages, aliases, root: STAGE, build, blank, assets: new Set([blank]), swap, needles, people: peopleRe };
  const { rewriteDoc, stats } = makeAssets({
    capture: root,
    list: manifest.assets,
    stage: STAGE,
    build,
    staticUrl: STATIC_URL,
    blank,
    needles,
    noteAsset: (u) => ctx.assets.add(u),
    scrubCss: (t) => cssScrub(t, ctx),
    parseSvg: (t) => {
      try {
        return parse(t, { contentType: "image/svg+xml" });
      } catch {
        return null;
      }
    },
    scrubSvg: (dom) => {
      const doc = dom.window.document;
      if (doc.doctype) return null;
      scrubTree(doc, ctx);
      return doc.documentElement?.localName === "svg" && doc.documentElement.namespaceURI === SVG_NS ? dom.serialize() : null;
    },
  });
  const unreviewed = [];
  const inline = [];
  let canvases = 0;
  const counts = { tagged: 0, loose: 0 };
  const rewritten = [];
  for (const { entry, key, dom } of parsed) {
    const { section, sub } = pages.get(key);
    const base = docBaseOf(entry, dom.window.document);
    ctx.unreviewed = new Set();
    rewriteDoc(dom.window.document, base, `pages/${fileOf(section, sub)}`);
    rewritten.push({ key, dom, base, seen: ctx.unreviewed });
  }
  const hides = iconHides(stats.faces);
  for (const { key, dom, base, seen } of rewritten) {
    const { section, sub } = pages.get(key);
    const dest = path.join(STAGE, "pages", fileOf(section, sub));
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    hides.inject(dom.window.document);
    ctx.unreviewed = seen;
    const built = buildPage(dom, ctx, base, wires.get(dom) || []);
    canvases += built.canvases;
    counts.tagged += built.counts.tagged;
    counts.loose += built.counts.loose;
    fs.writeFileSync(dest, built.html);
    for (const m of built.html.matchAll(/<style\b[^>]*>([\s\S]*?)<\/style>/gi)) inline.push(OWN_CSS.reduce((css, own) => css.replaceAll(own, ""), m[1]));
    for (const where of ctx.unreviewed) unreviewed.push(`pages/${fileOf(section, sub)}: ${where}`);
  }
  if (![...stats.css, ...inline].some((css) => DARK_KEY.test(css))) fail("no copied or inline stylesheet keys dark on [data-theme=dark] or .dark-mode");
  fs.writeFileSync(path.join(STAGE, "NOTICE.md"), NOTICE);

  const list = tableText(pages, [...pages.values()].map((p) => [p.id, fileOf(p.section, p.sub)]), [...redirects].map(([id, key]) => [id, fileOf(pages.get(key).section, pages.get(key).sub)]));
  const buildTs = buildText(build);
  const leaks = guard(
    STAGE,
    build,
    [
      { where: path.basename(LIST), text: list },
      { where: path.basename(BUILD_TS), text: buildTs },
    ],
    BLANK_PNG,
    needles,
    peopleRe,
  );
  if (leaks.length) fail(`leak guard failed, nothing written:\n  ${leaks.join("\n  ")}`);
  const problems = treeProblems(STAGE, list, buildTs, { siblings: false });
  if (problems.length) fail(`completeness check failed, nothing written:\n  ${problems.join("\n  ")}`);
  if (unreviewed.length) fail(`unreviewed text (extend the text rules), nothing written:\n  ${unreviewed.join("\n  ")}`);

  install({ stage: STAGE, out: OUT, old: OLD, files: [[LIST, list], [BUILD_TS, buildTs]] });

  printSummary({ pages: [...pages.values()], build, unhashed, redirected: redirects.size, prose: [...openers.values()].filter((o) => !o).length, people: people.size, sections: sectionsOf(pages), stats, hidden: hides.lines, canvases, counts, entries });
  } finally {
    process.off("exit", cleanupStage);
    cleanupStage();
  }
}

let selfTested = false;

export function runCli(argv = process.argv.slice(2), env = process.env) {
  const out = [];
  const err = [];
  const prevLog = console.log;
  const prevErr = console.error;
  const prevFail = _fail;
  let status = 0;
  console.log = (...a) => out.push(a.map(String).join(" "));
  console.error = (...a) => err.push(a.map(String).join(" "));
  _fail = (msg) => {
    err.push(`privacy-mirror: ${msg}`);
    throw new MirrorFail(msg);
  };
  try {
    withParsedCleanup(() => {
      configure(argv);
      if (!selfTested) {
        selfTest(fail);
        selfTested = true;
      }
      if (CHECK) check();
      else main(env);
    });
  } catch (e) {
    status = 1;
    if (!(e instanceof MirrorFail)) err.push(`privacy-mirror: cannot parse or classify the tree (${e?.name || "error"})`);
  } finally {
    console.log = prevLog;
    console.error = prevErr;
    _fail = prevFail;
  }
  return { status, stdout: out.length ? `${out.join("\n")}\n` : "", stderr: err.length ? `${err.join("\n")}\n` : "" };
}

const isMain = () => {
  if (!process.argv[1]) return false;
  try {
    return fs.realpathSync(process.argv[1]) === fs.realpathSync(fileURLToPath(import.meta.url));
  } catch {
    return path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
  }
};

if (isMain()) {
  const r = runCli();
  if (r.stdout) process.stdout.write(r.stdout);
  if (r.stderr) process.stderr.write(r.stderr);
  process.exitCode = r.status;
}
