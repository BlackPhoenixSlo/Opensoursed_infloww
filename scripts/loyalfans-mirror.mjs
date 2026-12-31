#!/usr/bin/env node

import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { generate, isHitsFile } from "./loyalfans-mirror/build.mjs";
import { parse } from "./loyalfans-mirror/dom.mjs";
import { guard } from "./loyalfans-mirror/guard.mjs";
import { fold } from "./loyalfans-mirror/kinds.mjs";
import { commonClashes, guardValues, plainWords } from "./loyalfans-mirror/people.mjs";
import { selfTest } from "./loyalfans-mirror/plants.mjs";
import { RECORD, entries, isPlanId } from "./loyalfans-mirror/tree.mjs";
import { isBoot } from "./loyalfans-mirror/wire.mjs";

const BLANK_PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNoaGhIAAAE5QHhYoFNPAAAAABJRU5ErkJggg==", "base64");

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const MANAGER = "/loyalfans-manager";
const PAGES_TS = "loyalfans-mirror-pages.ts";
const BUILD_TS = "loyalfans-mirror-build.ts";
const KEY = /^[a-z0-9-]+(?:\/[a-z0-9-]+)*$/;
class MirrorFail extends Error {}
const fail = (msg) => {
  console.error(`loyalfans-mirror: ${msg}`);
  throw new MirrorFail(msg);
};

let CHECK = false;
let CAPTURE;
let PLAN;
let UI_TEXT;
let HITS;
let OPENERS = "";
let LINKS = "";
let DRAWINGS = "";
let OUT = "";
let LIB = "";
let SUPPLIED;

const isDir = (p) => fs.lstatSync(p, { throwIfNoEntry: false })?.isDirectory() === true;
const isFile = (p) => fs.lstatSync(p, { throwIfNoEntry: false })?.isFile() === true;

function isPrivate(p) {
  if (!isDir(path.dirname(p)) || (fs.lstatSync(p, { throwIfNoEntry: false }) && !isFile(p))) return false;
  for (let dir = fs.realpathSync(path.dirname(p)); ; dir = path.dirname(dir)) {
    if (fs.existsSync(path.join(dir, ".git"))) return false;
    if (dir === path.dirname(dir)) return true;
  }
}

function configure(argv) {
  const args = [...argv];
  const given = (name, ok, shape) => {
    const i = args.indexOf(name);
    if (i < 0) return undefined;
    const v = args.splice(i, 2)[1];
    if (!v) fail(`${name} needs a path`);
    const p = path.resolve(v);
    if (!ok(p)) fail(`the ${name} path is not ${shape}`);
    return p;
  };
  CHECK = args.includes("--check") && args.splice(args.indexOf("--check"), 1).length > 0;
  CAPTURE = given("--capture", isDir, "a directory");
  const building = CAPTURE !== undefined;
  const isMirror = (p) => isDir(p) && isDir(path.join(p, "pages")) && isDir(path.join(p, "static"));
  const isFree = (p) => !fs.lstatSync(p, { throwIfNoEntry: false });
  const out = given("--out", (p) => isMirror(p) || (building && isFree(p)), "a mirror directory holding pages/ and static/");
  const lib = given("--lib", (p) => (building ? isDir(p) || isFree(p) : isFile(path.join(p, PAGES_TS)) && isFile(path.join(p, BUILD_TS))), `a directory holding ${PAGES_TS} and ${BUILD_TS}`);
  const supplied = given("--supplied", isFile, "a file");
  if (building) {
    PLAN = given("--plan", isFile, "a file");
    UI_TEXT = given("--ui-text", isFile, "a file");
    HITS = given("--hits", isPrivate, "a file path outside every git worktree, in a directory that exists");
    if (HITS && !isFree(HITS) && !isHitsFile(HITS)) fail("the --hits path holds a file that is not an earlier hits file");
    DRAWINGS = given("--drawings", isFile, "a file") || path.join(REPO, "scripts/loyalfans-mirror/drawings.json");
    LINKS = given("--links", isFile, "a file") || path.join(REPO, "scripts/loyalfans-mirror/links.json");
    OPENERS = given("--openers", isFile, "a file") || path.join(REPO, "scripts/loyalfans-mirror/openers.json");
  }
  if (args.length) fail(`unknown argument at position ${argv.indexOf(args[0]) + 1}`);
  OUT = out || path.join(REPO, "app/public/loyalfans-mirror");
  LIB = lib || path.join(REPO, "app/lib");
  SUPPLIED = supplied && readSupplied(supplied, building);
  if (CHECK === building || (building && !(PLAN && SUPPLIED))) fail("needs --check, or --capture <dir> --plan <file> --supplied <file> [--ui-text <file>] [--openers <file>] [--links <file>] [--drawings <file>] [--hits <file>] [--out <dir>] [--lib <dir>]");
  if (building && !isFree(OUT) && !isMirror(OUT)) fail("the mirror path holds something that is not a mirror");
}

const LISTS = ["names", "ids", "texts", "amounts", "common"];

function readSupplied(file, building) {
  const bad = () => fail(`--supplied is not {"names", "ids", "texts", "amounts", "common"} holding lists of strings: at least one name without @ and one id, each of 2 or more characters${building ? ", one text and one amount" : ""}`);
  let data;
  try {
    data = JSON.parse(fs.readFileSync(file, "utf8"));
  } catch {
    bad();
  }
  if (!data || Array.isArray(data) || Object.keys(data).some((k) => !LISTS.includes(k))) bad();
  const read = (v = []) => (Array.isArray(v) && v.every((s) => typeof s === "string") ? v.map((s) => s.trim()) : bad());
  const lists = Object.fromEntries(LISTS.map((k) => [k, read(data[k])]));
  const { names, ids, texts, amounts } = lists;
  const handles = names.filter((s) => s.startsWith("@")).length;
  if (names.length === handles || !ids.length || [...names, ...ids].some((s) => fold(s.replace(/^@/, "")).length < 2)) bad();
  if (building && !(texts.some(Boolean) && amounts.some(Boolean))) bad();
  const blank = texts.filter((t) => !plainWords(t)).length;
  if (blank) fail(`${blank} of the texts in --supplied hold no letter or digit, so they cannot be checked`);
  const clashes = commonClashes(lists);
  if (clashes.length) fail(`${clashes.join(", ")} in --supplied stand whole in its common list; only single words of longer names may`);
  return { ...lists, counts: { names: names.length - handles, handles, ids: ids.length } };
}

const HEADER = "// Generated by scripts/loyalfans-mirror.mjs; do not edit by hand.\n";

const tableText = (pages) => `${HEADER}
export const LOYALFANS_MIRROR_PAGES: Record<string, string> = {
${[...pages].sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)).map(([key, label]) => `  ${JSON.stringify(key)}: ${JSON.stringify(label)},\n`).join("")}};
`;

function readTable(text) {
  const pages = new Map();
  for (const line of text.split("\n")) {
    const m = line.match(/^  ("(?:[^"\\]|\\.)*"): ("(?:[^"\\]|\\.)*"),$/);
    if (m) pages.set(JSON.parse(m[1]), JSON.parse(m[2]));
  }
  return pages;
}

const EMPTY_PAGES = /^(?:\s*\/\/[^\n]*\n)*\s*(?:export const LOYALFANS_MIRROR_PAGES: Record<string, string> = \{\s*\};\s*)?$/;
const NULL_BUILD = /^(?:\s*\/\/[^\n]*\n)*\s*(?:export const LOYALFANS_MIRROR_BUILD: string \| null = null;\s*)?$/;
const BUILD_RE = /LOYALFANS_MIRROR_BUILD: string \| null = "([0-9a-f]{12})";/;
const buildText = (build) => `${HEADER}
export const LOYALFANS_MIRROR_BUILD: string | null = ${JSON.stringify(build)};
`;

const NOTICE = `# loyalfans-mirror

Contains LoyalFans's CSS, fonts and markup, scrubbed, mirrored for an internal look-alike of its creator UI (LoyalFans Manager).
Ships to every target, public included. Generated by scripts/loyalfans-mirror.mjs.
`;

const sha = (data) => createHash("sha256").update(data).digest("hex");
const digestOf = (tree, list, buildTs) => sha(JSON.stringify([...tree.map((e) => [e.rel, e.dir, e.file && sha(fs.readFileSync(e.full))]), sha(list), sha(buildTs)]));
const recordText = (digest, { names, handles, ids }) => `${JSON.stringify({ digest, names, handles, ids })}\n`;

function isChecked(digest) {
  try {
    const text = fs.readFileSync(path.join(OUT, RECORD), "utf8");
    const { names, handles, ids } = JSON.parse(text);
    return [names, handles, ids].every(Number.isInteger) && names > 0 && handles >= 0 && ids > 0 && text === recordText(digest, { names, handles, ids });
  } catch {
    return false;
  }
}

function treeProblems(root, tree, pages, list, buildTs) {
  const problems = [];
  const files = new Map();
  for (const e of tree) {
    const top = !e.rel.includes("/");
    if (top ? !(e.name === "NOTICE.md" ? e.file : (e.name === "pages" || e.name === "static") && e.dir) : !e.dir && e.rel.startsWith("pages/") !== e.rel.endsWith(".html")) problems.push(`${e.where}: outside the mirror layout`);
    if (e.file && /^pages\/.*\.html$/.test(e.rel)) files.set(e.rel.slice("pages/".length, -".html".length), e);
  }
  if (list !== tableText(pages)) problems.push(`${PAGES_TS} is not what the generator writes`);
  [...pages.keys()].forEach((key, i) => {
    const name = isPlanId(key) ? key : `row ${i + 1}`;
    if (!KEY.test(key)) problems.push(`${PAGES_TS}: ${name} is not a plain plan id`);
    if (!files.has(key)) problems.push(`${PAGES_TS}: ${name} is listed but has no file`);
  });
  for (const [key, { where, full }] of files) {
    if (!pages.has(key)) {
      problems.push(`${where}: not listed in ${PAGES_TS}`);
      continue;
    }
    const doc = parse(fs.readFileSync(full, "utf8")).window.document;
    for (const a of doc.querySelectorAll("a[href]")) {
      const href = a.getAttribute("href");
      if (href.startsWith(MANAGER) && !pages.has(href.slice(MANAGER.length + 1))) problems.push(`${where}: a LoyalFans Manager link resolves to no listed page`);
    }
    if ([...doc.querySelectorAll("head > script")].filter(isBoot).length !== 1) problems.push(`${where}: the dark boot script is missing`);
  }
  const notice = path.join(root, "NOTICE.md");
  if (!isFile(notice)) problems.push("NOTICE.md is missing");
  else if (fs.readFileSync(notice, "utf8") !== NOTICE) problems.push("NOTICE.md is not the generated notice");
  const build = buildTs.match(BUILD_RE)?.[1];
  const builds = tree.filter((e) => /^static\/[^/]+$/.test(e.rel));
  if (!build || builds.length !== 1 || builds[0].name !== build || !builds[0].dir) problems.push(`${BUILD_TS}: the build is not the one dir under static/`);
  else if (buildTs !== buildText(build)) problems.push(`${BUILD_TS} is not what the generator writes`);
  return problems;
}

const siblingProblems = () => ([".tmp", ".old"].some((s) => fs.lstatSync(`${OUT}${s}`, { throwIfNoEntry: false })) ? ["a .tmp or .old sibling exists beside the mirror"] : []);

const refuse = (what, lines) => lines.length && fail(`${what} failed (${lines.length}; entry N is the Nth path of the tree in name order):\n  ${[...new Set(lines)].join("\n  ")}`);

function check() {
  const present = fs.lstatSync(OUT, { throwIfNoEntry: false }) !== undefined;
  if (present && !isDir(OUT)) fail("the mirror is not a directory");
  const read = (name) => {
    const file = path.join(LIB, name);
    return fs.lstatSync(file, { throwIfNoEntry: false }) ? fs.readFileSync(file, "utf8") : "";
  };
  const list = read(PAGES_TS);
  const buildTs = read(BUILD_TS);
  const lib = [
    { where: PAGES_TS, text: list },
    { where: BUILD_TS, text: buildTs },
  ];
  const tree = present ? entries(OUT) : [];
  const digest = digestOf(tree, list, buildTs);
  const leaks = guard(present ? OUT : null, buildTs.match(BUILD_RE)?.[1], lib, BLANK_PNG, SUPPLIED && guardValues(SUPPLIED));
  if (SUPPLIED && present && leaks.length) fs.rmSync(path.join(OUT, RECORD), { force: true });
  refuse("leak guard", leaks);
  if (!present) {
    const problems = siblingProblems();
    if (!EMPTY_PAGES.test(list)) problems.push(`${PAGES_TS} is not empty but the mirror is absent`);
    if (!NULL_BUILD.test(buildTs)) problems.push(`${BUILD_TS} is not null but the mirror is absent`);
    refuse("check", problems);
    console.log("loyalfans-mirror --check: no mirror in this tree");
    return;
  }
  const pages = readTable(list);
  const problems = [...treeProblems(OUT, tree, pages, list, buildTs), ...siblingProblems()];
  if (!SUPPLIED && !isChecked(digest)) problems.push(`${RECORD} does not cover this tree; rerun with --supplied and --capture: only a build checks every name and id, and only it writes this file`);
  refuse("check", problems);
  console.log(`loyalfans-mirror --check: ${pages.size} pages match the table; no leak found`);
}

export function runCli(argv = process.argv.slice(2)) {
  const out = [];
  const err = [];
  const prevLog = console.log;
  const prevErr = console.error;
  let status = 0;
  console.log = (...a) => out.push(a.map(String).join(" "));
  console.error = (...a) => err.push(a.map(String).join(" "));
  try {
    parse("");
    selfTest(fail);
    configure(argv);
    if (CHECK) check();
    else generate({ capture: CAPTURE, planFile: PLAN, openersFile: OPENERS, linksFile: LINKS, drawingsFile: DRAWINGS, uiTextFile: UI_TEXT, hitsFile: HITS, supplied: SUPPLIED, out: OUT, lib: LIB, fail, tools: { MANAGER, PAGES_TS, BUILD_TS, BLANK_PNG, NOTICE, tableText, buildText, treeProblems, digestOf, recordText } });
  } catch (e) {
    status = 1;
    if (e?.code === "MODULE_NOT_FOUND") err.push("loyalfans-mirror: jsdom is missing; install the packages in app/");
    else if (!(e instanceof MirrorFail)) err.push(`loyalfans-mirror: cannot parse or classify the ${CAPTURE ? "capture" : "tree"} (${e?.name || "error"})`);
  } finally {
    console.log = prevLog;
    console.error = prevErr;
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
