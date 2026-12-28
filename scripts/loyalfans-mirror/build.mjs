import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

import { parse } from "./dom.mjs";
import { makeDrawings } from "./drawings.mjs";
import { guard, isBadEncoding } from "./guard.mjs";
import { STATIC_URL, supplied as suppliedKinds } from "./kinds.mjs";
import { makeLeftovers } from "./leftovers.mjs";
import { dedupeInlineStyles, install } from "./output.mjs";
import { buildPage, loadStyles, scrubSvgFile, stripPage } from "./page.mjs";
import { collectPeople, commonClashes, guardValues } from "./people.mjs";
import { makeStyles } from "./styles.mjs";
import { makeText } from "./text.mjs";
import { RECORD, entries as treeEntries } from "./tree.mjs";
import { WIRE_LABELS, isLinkList, lookUp, planLinks, planOpeners, planWires, tagHooks } from "./wiring.mjs";

const LEFT_OUT = /^(?:notifications(?:\/|$)|hashtags$|store\/my-video$)/;
const REDIRECTED = {
  "/": "home",
  "/lists": "home",
  "/my-profile": "home",
  "/purchases": "home",
  "/settings/history": "home",
  "/settings/payment-methods": "home",
  "/analytics": "analytics",
  "/fans": "fans",
  "/settings": "settings/profile",
  "/settings/general": "settings/notifications/email",
  "/settings/promo-tools": "referrals",
};

const sha = (data) => crypto.createHash("sha256").update(data).digest("hex");
const isFile = (p) => fs.lstatSync(p, { throwIfNoEntry: false })?.isFile() === true;

function readJson(file, what, ok, fail) {
  try {
    const data = JSON.parse(fs.readFileSync(file, "utf8"));
    if (ok(data)) return data;
  } catch {}
  return fail(`${what} is missing or not in the expected shape`);
}

const isList = Array.isArray;
const isMap = (d) => Boolean(d) && typeof d === "object" && !isList(d);

function judge(manifest, plan) {
  const planById = new Map(plan.map((r) => [r.id, r]));
  const problems = [];
  const verdicts = new Map((manifest.audit?.sessions ?? []).map((s) => [s.id, s.verdict]));
  const byId = new Map();
  manifest.entries.forEach((e, i) => {
    const row = planById.get(e?.id);
    if (!row) {
      problems.push(`manifest entry ${i + 1}: its id is not in the plan`);
      return;
    }
    if (byId.has(e.id)) problems.push(`${e.id}: captured twice`);
    if (verdicts.get(e.session) !== "pass") problems.push(`${e.id}: its capture session did not pass the audit`);
    if (e.theme !== (row.variant === "dark" ? "dark" : "light")) problems.push(`${e.id}: captured in the wrong theme`);
    byId.set(e.id, e);
  });
  if (manifest.not_in_plan?.length) problems.push(`${manifest.not_in_plan.length} captured rows are not in the plan`);
  if (manifest.identity_conflicts !== 0) problems.push("the capture sessions disagree about who the accounts are");
  if (manifest.asset_gaps?.length) problems.push(`${manifest.asset_gaps.length} stylesheets, fonts or icons were not collected`);
  const absent = [];
  for (const row of plan) {
    if (LEFT_OUT.test(row.id) || byId.has(row.id)) continue;
    if (row.optional) absent.push(row.id);
    else problems.push(`${row.id}: required but not captured`);
  }
  const rows = plan.filter((r) => byId.has(r.id) && !LEFT_OUT.test(r.id));
  for (const r of rows) if (r.kind === "state" && !byId.has(r.parent)) problems.push(`${r.id}: its parent page is not captured`);
  const hashes = new Set(rows.map((r) => byId.get(r.id).bundle_hash));
  if (rows.length && (hashes.size !== 1 || ![...hashes][0] || typeof [...hashes][0] !== "string")) problems.push("the pages do not come from one site build");
  const roles = new Set((manifest.identities ?? []).filter((i) => i?.username).map((i) => i.role));
  for (const role of ["creator", "fan"]) if (!roles.has(role)) problems.push(`no ${role} identity in the manifest`);
  if (!rows.length) problems.push("no page to publish");
  return { problems, rows, byId, absent, hash: [...hashes][0] };
}

function router(rows, byId, creators) {
  const origins = new Set(rows.map((r) => new URL(byId.get(r.id).url).origin));
  const exact = new Map();
  const patterns = [];
  const published = new Set(rows.map((r) => r.id));
  const clean = (p) => p.replace(/\/+$/, "") || "/";
  for (const r of rows.filter((x) => x.kind !== "state" && !x.variant)) {
    if (!r.url.includes("{")) exact.set(clean(r.url), r.id);
    else if (r.url.startsWith("/{username}")) for (const c of creators) patterns.push([[encodeURIComponent(c), ...r.url.split("/").slice(2)], r.id]);
    else patterns.push([r.url.split("/").slice(1), r.id]);
  }
  for (const [from, id] of Object.entries(REDIRECTED)) if (published.has(id) && !exact.has(from)) exact.set(from, id);
  for (const r of rows.filter((x) => x.kind !== "state" && !x.variant)) {
    const landed = byId.get(r.id).final_url;
    const at = landed && clean(new URL(landed).pathname);
    if (at && !exact.has(at) && !r.url.includes("{")) exact.set(at, r.id);
  }
  const same = (want, got) => (want.startsWith("{") ? got !== "" : want.toLowerCase() === got.toLowerCase());
  const read = (href, base) => {
    let u;
    try {
      u = new URL(href, base);
    } catch {
      return null;
    }
    return origins.has(u.origin) ? clean(u.pathname) : null;
  };
  const idOf = (href, base) => {
    const at = read(href, base);
    if (at === null || /^\s*#/.test(href)) return null;
    const segs = at.split("/").slice(1);
    return exact.get(at) ?? patterns.find(([want]) => want.length === segs.length && want.every((w, i) => same(w, segs[i])))?.[1] ?? null;
  };
  const isPerson = (href, base) => /^\/[^/]+$/.test(read(href, base) ?? "") && !exact.has(read(href, base));
  return { idOf, isPerson };
}

function guardHits(leaks) {
  const found = new Map();
  for (const l of leaks) {
    const [, where, kind, at] = l.match(/^(.*?): (\S+) at (.*)$/s);
    const hit = found.get(`${where}: ${kind}`) ?? { where, kind, count: 0, detail: `first at ${at}` };
    hit.count++;
    found.set(`${where}: ${kind}`, hit);
  }
  return [...found.values()];
}

function leakReport(hits, ids) {
  const wheres = (list) => [...new Set(list.map((h) => h.where))];
  const total = (kind) => {
    const of = hits.filter((h) => h.kind === kind);
    const pages = wheres(of).filter((w) => ids.has(w)).length;
    const others = wheres(of).length - pages;
    const found = new Set(of.flatMap((h) => [...(h.words?.keys() ?? [])])).size;
    return `  ${kind}: ${of.reduce((n, h) => n + h.count, 0)} on ${pages} pages${others ? ` and in ${others} other files` : ""}${found ? `, ${found} distinct words` : ""}`;
  };
  const places = wheres(hits);
  return ["leak guard failed, nothing written; totals:", ...[...new Set(hits.map((h) => h.kind))].map(total), "by page:", ...places.flatMap((w) => hits.filter((h) => h.where === w)).map((h) => `  ${h.where}: ${h.kind} x${h.count} (${h.detail})`)].join("\n");
}

function writeHits(file, hits) {
  const kinds = {};
  for (const { where, kind, words } of hits)
    for (const [word, count] of words ?? []) {
      const at = ((kinds[kind] ??= new Map()).get(word) ?? { word, count: 0, in: [] });
      at.count += count;
      at.in.push(where);
      kinds[kind].set(word, at);
    }
  const sorted = Object.entries(kinds).map(([kind, found]) => [kind, [...found.values()].sort((a, b) => b.count - a.count)]);
  if (sorted.length) fs.writeFileSync(file, `${JSON.stringify(Object.fromEntries(sorted), null, 1)}\n`, { mode: 0o600, flag: "wx" });
}

export function isHitsFile(file) {
  try {
    const kinds = Object.values(JSON.parse(fs.readFileSync(file, "utf8")));
    return kinds.length > 0 && kinds.every((found) => isList(found) && found.length > 0 && found.every((h) => typeof h?.word === "string" && Number.isInteger(h.count) && isList(h.in)));
  } catch {
    return false;
  }
}

const labelOf = (id) => {
  const s = id.split("/").at(-1).replace(/^state-/, "").replaceAll("-", " ");
  return s[0].toUpperCase() + s.slice(1);
};
const classesIn = (recipes) => new Set(Object.values(recipes).flatMap((r) => [...(r.click ?? []), r.settled ?? "", r.reset ?? "", r.gone ?? ""]).flatMap((s) => [...s.matchAll(/\.(-?[A-Za-z_][\w-]*)/g)].map((m) => m[1])));

export function generate({ capture, planFile, openersFile, linksFile, drawingsFile, uiTextFile, hitsFile, supplied, out, lib, fail, tools }) {
  if (hitsFile) fs.rmSync(hitsFile, { force: true });
  const refuse = (lines) => lines.length && fail(`capture refused, nothing written (${lines.length}):\n  ${[...new Set(lines)].join("\n  ")}`);
  const manifest = readJson(path.join(capture, "manifest.json"), "the capture manifest", (d) => isMap(d) && isList(d.entries), fail);
  const plan = readJson(planFile, "the plan", (d) => isList(d) && d.length && d.every((r) => typeof r?.id === "string" && typeof r.url === "string"), fail);
  const recipes = readJson(openersFile, "the opener list", isMap, fail);
  const rules = readJson(linksFile, "the link list", isLinkList, fail);
  const drawings = makeDrawings(readJson(drawingsFile, "the list of reviewed drawings", isMap, fail));
  const uiText = uiTextFile ? readJson(uiTextFile, "the interface text list", (d) => isList(d) && d.every((s) => typeof s === "string"), fail) : [];
  const { problems, rows, byId, absent, hash } = judge(manifest, plan);
  const clashes = commonClashes(supplied, manifest.identities);
  if (clashes.length) problems.push(`${clashes.join(", ")} seen in a session stand whole in the common list; only single words of longer names may`);
  refuse(problems);

  const fileOf = (id) => path.resolve(capture, String(byId.get(id).file));
  const problemWith = (id) => {
    if (!fileOf(id).startsWith(capture + path.sep) || !isFile(fileOf(id))) return "is missing";
    const buf = fs.readFileSync(fileOf(id));
    if (sha(buf) !== byId.get(id).sha256?.file) return "is not the one the manifest names";
    return isBadEncoding(buf) && "is not plain UTF-8 text";
  };
  refuse(rows.map(({ id }) => [id, problemWith(id)]).filter(([, p]) => p).map(([id, p]) => `${id}: its page file ${p}`));
  const read = (id) => parse(fs.readFileSync(fileOf(id), "utf8").replace(/(<!--[\s\S]*?-->)|<noscript\b[\s\S]*?<\/noscript\s*>/gi, "$1"));

  const build = sha(hash).slice(0, 12);
  const stage = `${out}.tmp`;
  const old = `${out}.old`;
  const files = [
    [path.join(lib, tools.PAGES_TS), tools.tableText(new Map(rows.map((r) => [r.id, labelOf(r.id)])))],
    [path.join(lib, tools.BUILD_TS), tools.buildText(build)],
  ];
  if (fs.existsSync(old)) fail("an .old sibling exists beside the mirror; an earlier swap was cut off");
  try {
    fs.rmSync(stage, { recursive: true, force: true });
    fs.mkdirSync(path.join(stage, "static", build), { recursive: true });
    fs.writeFileSync(path.join(stage, "static", build, "oi-blank.png"), tools.BLANK_PNG);
    const blank = `${STATIC_URL}/${build}/oi-blank.png`;
    const assets = new Set([blank]);
    const creators = manifest.identities.filter((i) => i.role === "creator");
    const route = router(rows, byId, creators.map((c) => c.username));
    const href = (id) => `${tools.MANAGER}/${id}`;
    const creatorNames = creators.flatMap((c) => [c.username, c.displayName]).filter((v) => v?.length > 1).map((v) => v.toLowerCase());
    const people = collectPeople(supplied, manifest.identities);
    const values = guardValues(supplied, manifest.identities);
    const own = suppliedKinds(values);
    const labels = new Map(rows.map((r) => [r.id, labelOf(r.id)]));
    const env = { ctx: { build, assets, own, blank }, own, ...makeText({ uiText, people }), ...makeLeftovers({ uiText, people, ours: new Set([...WIRE_LABELS, ...labels.values()]) }) };
    const styles = makeStyles({ capture, list: manifest.assets ?? [], stage, build, blank, own, find: people.find, assets, scrubSvg: (text, where) => scrubSvgFile(text, { ...env, say: makeText({ uiText: [], people }).say, styles, keepClass: () => false, isReviewed: (svg) => drawings.isReviewed(svg, where) }) });
    const recipeClasses = classesIn(recipes);
    const keepClass = (c) => recipeClasses.has(c) || styles.known.classes.has(c);
    const totals = { charts: 0, shadows: 0, dead: 0 };

    const states = planOpeners(rows, recipes);
    const missing = [];
    const bases = new Map();
    for (const { id } of rows) {
      const doc = read(id).window.document;
      bases.set(id, new URL(doc.querySelector("base[href]")?.getAttribute("href") ?? "", byId.get(id).final_url || byId.get(id).url).href);
      for (const s of states) if (s.from === id) s.at = lookUp(doc, s.opener);
      stripPage(doc, blank, () => true);
      const n = loadStyles(doc, styles, bases.get(id));
      if (n) missing.push(`${id}: ${n} linked stylesheets were not collected`);
    }
    refuse(missing);
    if (!styles.stats.dark) fail("no captured stylesheet has a dark theme; nothing written");

    const { wiresFor, unwired } = planWires([...labels.keys()], states, href);
    const { linksFor, problems: wrongLinks, unused, targets } = planLinks(rules, [...labels.keys()], href);
    if (wrongLinks.length) fail(`link list refused, nothing written:\n  ${wrongLinks.join("\n  ")}`);
    const hits = [];
    for (const { id, variant } of rows) {
      const base = bases.get(id);
      const dom = read(id);
      const doc = dom.window.document;
      const planned = wiresFor(id, doc);
      const wires = [...planned, ...linksFor(id, doc, planned, (a) => a.hasAttribute("href") && Boolean(route.idOf(a.getAttribute("href"), base)))];
      tagHooks(doc, { names: creatorNames });
      const cut = stripPage(doc, blank, (svg) => drawings.isReviewed(svg, id));
      loadStyles(doc, styles, base);
      const personLinks = new WeakSet([...doc.querySelectorAll("a[href]")].filter((a) => route.isPerson(a.getAttribute("href"), base)));
      const link = (v) => {
        const to = route.idOf(v, base);
        return to ? href(to) : "#";
      };
      const made = buildPage(dom, { ...env, styles, base, keepClass, personLinks, link, title: labels.get(id), wires, dark: variant === "dark" });
      totals.charts += cut.charts;
      totals.shadows += cut.shadows;
      totals.dead += made.dead;
      hits.push(...made.left.map((h) => ({ where: id, ...h })));
      const file = path.join(stage, "pages", `${id}.html`);
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(file, made.html);
    }
    if (unused().length) fail(`link list refused, nothing written:\n  ${unused().join("\n  ")}`);
    for (const { full, rel } of treeEntries(path.join(stage, "static")).filter((e) => /\.(?:css|svg)$/.test(e.rel))) {
      const text = fs.readFileSync(full, "utf8");
      const left = rel.endsWith(".css") ? env.sheetLeftovers(text) : env.leftovers(parse(text, { xml: true }).window.document);
      hits.push(...left.map((h) => ({ where: `static/${rel}`, ...h })));
    }
    dedupeInlineStyles(stage, build);
    fs.writeFileSync(path.join(stage, "NOTICE.md"), tools.NOTICE);
    const [[, list], [, buildTs]] = files;
    const tree = treeEntries(stage);
    const named = (lines) => lines.map((l) => l.replace(/^entry \d+(?=:)/, (where) => tree.find((e) => e.where === where)?.rel ?? where).replace(/^pages\/(.*?)\.html(?=:)/, "$1"));
    hits.push(...guardHits(named(guard(stage, build, [{ where: tools.PAGES_TS, text: list }, { where: tools.BUILD_TS, text: buildTs }], tools.BLANK_PNG, values))));
    if (hits.length) {
      if (hitsFile) writeHits(hitsFile, hits);
      fail(leakReport(hits, labels));
    }
    const wrong = named(tools.treeProblems(stage, tree, labels, list, buildTs));
    if (wrong.length) fail(`check failed, nothing written:\n  ${wrong.join("\n  ")}`);
    fs.writeFileSync(path.join(stage, RECORD), tools.recordText(tools.digestOf(tree, list, buildTs), supplied.counts));
    const clean = install({ stage, out, old, files });
    report({ rows, build, absent, plan, unwired: unwired.filter((id) => !targets().has(id)), styles: styles.stats, totals, drawings, people: people.fakes.size });
    if (!clean) fail("the new mirror is in place, but the old copy could not be deleted; delete the .old directory beside it");
  } finally {
    fs.rmSync(stage, { recursive: true, force: true });
    for (const [file] of files) fs.rmSync(`${file}.tmp`, { force: true });
  }
}

function report({ rows, build, absent, plan, unwired, styles, totals, drawings, people }) {
  const list = (what, ids) => ids.length && console.log(`  ${what} (${ids.length}): ${ids.join(", ")}`);
  console.log(`loyalfans-mirror: ${rows.length} pages written, build ${build}`);
  list("not captured", absent);
  list("left out on purpose", plan.filter((r) => LEFT_OUT.test(r.id)).map((r) => r.id));
  list("deep link only, no opener found", unwired);
  console.log(`  ${styles.files} static files, ${styles.bytes} bytes; ${styles.dropped} CSS rules dropped, ${styles.missing} imports not collected`);
  console.log(`  fonts kept: ${styles.keptFonts.size}; font faces dropped: ${styles.droppedFonts}`);
  console.log(`  icons drawn: ${styles.drawn.size}; icons with only a plain square: ${styles.plain.size}; charts replaced: ${totals.charts}; shadow roots dropped: ${totals.shadows}; controls with no target: ${totals.dead}`);
  console.log(`  reviewed drawings kept: ${drawings.kept.size}`);
  list("drawings not on the reviewed list, replaced", [...drawings.unlisted].map(([key, where]) => `${key} on ${where}`));
  console.log(`  names and handles replaced: ${people}`);
}
