/* eslint-disable @typescript-eslint/no-require-imports -- plain node runs it before `next start` in the Docker runner */
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const KEEP_PREV = 2;
const KEEP_MS = 24 * 3600 * 1000;
const MAX_BUILDS = 10;

function plan(state, live, files, now) {
  const builds = {};
  for (const [id, b] of Object.entries((state && state.builds) || {})) {
    if (id !== live) builds[id] = { files: b.files, retired: b.retired ?? now };
  }
  const prev = Object.entries(builds).sort((a, b) => b[1].retired - a[1].retired);
  const kept = prev.filter(([, b], i) => i < KEEP_PREV || (i < MAX_BUILDS - 1 && now - b.retired < KEEP_MS));
  const next = { live, builds: { [live]: { files, retired: null }, ...Object.fromEntries(kept) } };
  const keep = new Set(Object.values(next.builds).flatMap((b) => b.files));
  return { state: next, keep, dropped: prev.filter((p) => !kept.includes(p)).map(([id]) => id) };
}

function walk(root, rel = "") {
  let out = [];
  for (const e of fs.readdirSync(path.join(root, rel), { withFileTypes: true })) {
    const r = rel ? `${rel}/${e.name}` : e.name;
    if (e.isDirectory()) out = out.concat(walk(root, r));
    else if (e.isFile()) out.push(r);
  }
  return out;
}

function copy(from, to) {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  const tmp = `${to}.${crypto.randomBytes(6).toString("hex")}.tmp`;
  try {
    fs.copyFileSync(from, tmp);
    fs.renameSync(tmp, to);
    return true;
  } catch {
    fs.rmSync(tmp, { force: true });
    return false;
  }
}

function size(f) {
  try {
    return fs.statSync(f).size;
  } catch {
    return -1;
  }
}

function pruneEmpty(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.isDirectory()) pruneEmpty(path.join(dir, e.name));
  }
  if (fs.readdirSync(dir).length === 0) fs.rmdirSync(dir);
}

function run({ dist, keepDir, now = Date.now() }) {
  if (!fs.existsSync(keepDir)) return `off: no ${keepDir}`;
  const live = fs.readFileSync(path.join(dist, "BUILD_ID"), "utf8").trim();
  const src = path.join(dist, "static");
  const store = path.join(keepDir, "static");
  const ownFile = path.join(dist, "static-keep-own.json");
  let files;
  try {
    files = JSON.parse(fs.readFileSync(ownFile, "utf8"));
  } catch {
    files = walk(src);
    fs.writeFileSync(ownFile, JSON.stringify(files));
  }
  let missing = 0;
  for (const f of files) {
    if (size(path.join(store, f)) !== size(path.join(src, f)) && !copy(path.join(src, f), path.join(store, f))) missing += 1;
  }
  const stateFile = path.join(keepDir, "state.json");
  let old = null;
  try {
    old = JSON.parse(fs.readFileSync(stateFile, "utf8"));
  } catch {}
  const { state, keep, dropped } = plan(old, live, files, now);
  let pruned = 0;
  let bytes = 0;
  for (const f of walk(store)) {
    if (keep.has(f)) bytes += size(path.join(store, f));
    else {
      fs.unlinkSync(path.join(store, f));
      pruned += 1;
    }
  }
  pruneEmpty(store);
  const have = new Set(files);
  let added = 0;
  for (const f of keep) {
    if (have.has(f)) continue;
    if (copy(path.join(store, f), path.join(src, f))) added += 1;
    else missing += 1;
  }
  const stateTmp = `${stateFile}.${crypto.randomBytes(6).toString("hex")}.tmp`;
  fs.writeFileSync(stateTmp, JSON.stringify(state));
  fs.renameSync(stateTmp, stateFile);
  const builds = Object.keys(state.builds).length;
  return `live ${live}, ${builds} builds kept (${(bytes / 1048576).toFixed(1)} MB), ${added} old files served, ` +
    `${pruned} pruned${dropped.length ? ` (builds ${dropped.join(" ")})` : ""}${missing ? `, ${missing} missing (skipped)` : ""}`;
}

module.exports = { plan, run, KEEP_PREV, KEEP_MS, MAX_BUILDS };

if (require.main === module) {
  let msg;
  try {
    msg = run({ dist: process.env.NEXT_DIST_DIR || ".next", keepDir: process.env.STATIC_KEEP_DIR || "/app/static-keep" });
  } catch (e) {
    msg = `failed, serving this build only: ${e && e.message}`;
  }
  console.log(`static-keep: ${msg}`);
}
