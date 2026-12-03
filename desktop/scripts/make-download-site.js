#!/usr/bin/env node
"use strict";

const { createHash } = require("node:crypto");
const fs = require("fs");
const path = require("path");

const DESKTOP = path.join(__dirname, "..");
const PUBLIC = path.join(DESKTOP, "..", "app", "public");
const MOBILE = path.join(DESKTOP, "..", "mobile");
const DEFAULT_NAME = "Inflowwww";
const BASE = "/download";

const fill = (pattern, vars) => pattern.replace(/\$\{(\w+)\}/g, (_, k) => vars[k]);

function artifacts(cfg, version) {
  const productName = cfg.productName;
  return {
    macArm: fill(cfg.mac.artifactName, { productName, version, arch: "arm64", ext: "dmg" }),
    macIntel: fill(cfg.mac.artifactName, { productName, version, arch: "x64", ext: "dmg" }),
    windows: fill(cfg.win.artifactName, { productName, version, ext: "exe" }),
    linux: fill(cfg.linux.artifactName, { productName, version, arch: "x86_64", ext: "AppImage" }),
    linuxArm: fill(cfg.linux.artifactName, { productName, version, arch: "arm64", ext: "AppImage" }),
  };
}

const dmgPrefix = (cfg) => cfg.mac.artifactName.split("-${version}")[0].replace("${productName}", cfg.productName);
const scriptName = (prefix) => `Open-${prefix}.command`;

function renderScript(src, { app, prefix, dmgBase = "", version = "", drive = {}, sha = {} }) {
  const out = src
    .replace(/^SHA_ARM64=".*"$/m, `SHA_ARM64="${sha.macArm || ""}"`)
    .replace(/^SHA_X64=".*"$/m, `SHA_X64="${sha.macIntel || ""}"`)
    .replace(/^DRIVE_ARM64=".*"$/m, `DRIVE_ARM64="${drive.macArm || ""}"`)
    .replace(/^DRIVE_X64=".*"$/m, `DRIVE_X64="${drive.macIntel || ""}"`)
    .replace(/^DMG_BASE=".*"$/m, `DMG_BASE="${dmgBase}"`)
    .replace(/^VERSION=".*"$/m, `VERSION="${dmgBase ? version : ""}"`)
    .replace(/^APP=".*"$/m, `APP="${app}"`)
    .replace(/^DMG_PREFIX=".*"$/m, `DMG_PREFIX="${prefix}"`)
    .split(scriptName(DEFAULT_NAME))
    .join(scriptName(prefix));
  if (!out.includes(`APP="${app}"`) || !out.includes(`DMG_PREFIX="${prefix}"`)) throw new Error("script template changed: APP= / DMG_PREFIX= lines not found");
  return out;
}

function driveIds(html, version) {
  const m = html.match(/const DRIVE_IDS = (\{[\s\S]*?\});/);
  if (!m) return {};
  const { version: driveVersion, ...ids } = JSON.parse(m[1]);
  if (driveVersion === version) return ids;
  console.warn(`Skipping Drive mirrors for ${driveVersion || "unknown version"} (building ${version})`);
  return {};
}

function renderPage(html, site, drive = {}) {
  const head = /<script>[\s\S]*?const SITE = \{[\s\S]*?<\/script>/;
  if (!head.test(html)) throw new Error("download.html: no <script> block with `const SITE` found");
  const config = `<script>\nconst DRIVE_IDS = ${JSON.stringify(drive)};\nconst SITE = ${JSON.stringify(site, null, 2).replace(/<\//g, "<\\/")};\n</script>`;
  return html.split(DEFAULT_NAME).join(site.brand).replace(head, () => config);
}

function androidApk(brandId) {
  const brandFile = path.join(MOBILE, "brands", brandId, "brand.json");
  const pkgFile = path.join(MOBILE, "package.json");
  if (!fs.existsSync(brandFile) || !fs.existsSync(pkgFile)) return null;
  const { name } = JSON.parse(fs.readFileSync(brandFile, "utf8"));
  const { version } = JSON.parse(fs.readFileSync(pkgFile, "utf8"));
  const file = `${name.replace(/[^A-Za-z0-9]/g, "")}-${version}.apk`;
  const src = path.join(MOBILE, "dist", "android", file);
  return fs.existsSync(src) ? { src, file, version } : null;
}

const allBuildsUrl = (html) => (html.match(/allBuilds: "([^"]+)"/) || [])[1] || null;
const mb = (bytes) => `${Math.round(bytes / 1e6)} MB`;

function builtDate(d = new Date()) {
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric" });
}

function main(brandId, outDir) {
  if (!brandId || !outDir) {
    console.error("usage: make-download-site.js <brand> <outDir>");
    process.exit(2);
  }
  const pkg = require(path.join(DESKTOP, "package.json"));
  const isDefault = brandId === "inflowwww";
  const cfg = isDefault ? pkg.build : require(path.join(DESKTOP, "brands", brandId, "electron-builder.js"));
  const { version } = pkg;
  const brand = isDefault ? require(path.join(DESKTOP, "lib", "brand.js")).DEFAULTS : cfg.extraMetadata.brand;
  const html = fs.readFileSync(path.join(PUBLIC, "download.html"), "utf8");
  const drive = isDefault ? driveIds(html, version) : {};
  const dist = path.join(DESKTOP, cfg.directories.output);
  const apk = androidApk(brandId);
  const out = path.resolve(outDir);
  fs.mkdirSync(out, { recursive: true });
  if (fs.readdirSync(out).length) throw new Error(`output directory is not empty: ${out}`);

  const files = {};
  const sha = {};
  for (const [key, name] of Object.entries(artifacts(cfg, version))) {
    const src = path.join(dist, name);
    if (key.startsWith("linux") && !fs.existsSync(src)) continue;
    if (!fs.existsSync(src)) throw new Error(`missing build ${src}: build the ${brandId} installers first`);
    const dest = path.join(out, name);
    fs.copyFileSync(src, dest, fs.constants.COPYFILE_FICLONE);
    if (key === "macArm" || key === "macIntel") {
      sha[key] = createHash("sha256").update(fs.readFileSync(dest)).digest("hex");
    }
    files[key] = { href: `${BASE}/${name}`, size: mb(fs.statSync(src).size) };
  }

  if (apk) {
    const dest = path.join(out, apk.file);
    fs.copyFileSync(apk.src, dest, fs.constants.COPYFILE_FICLONE);
    const sha256 = createHash("sha256").update(fs.readFileSync(dest)).digest("hex");
    const sidecar = `${apk.src}.sha256`;
    let lstat = null;
    try { lstat = fs.lstatSync(sidecar); } catch (e) { if (e.code !== "ENOENT") throw e; }
    if (lstat) {
      const want = fs.readFileSync(sidecar, "utf8").trim().split(/\s+/)[0].toLowerCase();
      if (want !== sha256) throw new Error(`${apk.file}: sha256 ${sha256} does not match ${sidecar} (${want})`);
    }
    files.android = { href: `${BASE}/${apk.file}`, size: mb(fs.statSync(dest).size), version: apk.version, sha256 };
  }

  const prefix = dmgPrefix(cfg);
  const script = renderScript(fs.readFileSync(path.join(PUBLIC, "download-files", scriptName(DEFAULT_NAME)), "utf8"), {
    app: brand.name,
    prefix,
    dmgBase: `${brand.serverUrl}${BASE}`,
    version,
    drive,
    sha,
  });
  fs.writeFileSync(path.join(out, scriptName(prefix)), script, { mode: 0o755 });

  const site = {
    brand: brand.name,
    version,
    built: builtDate(),
    serverUrl: brand.serverUrl,
    askToken: brand.askToken,
    allBuilds: Object.keys(drive).length ? allBuildsUrl(html) : null,
    files,
    macScript: `${BASE}/${scriptName(prefix)}`,
  };
  fs.writeFileSync(path.join(out, "index.html"), renderPage(html, site, drive));
  console.log(`wrote ${out}: index.html, ${scriptName(prefix)}, ${[...Object.values(artifacts(cfg, version)), ...(apk ? [apk.file] : [])].join(", ")}`);
}

if (require.main === module) main(process.argv[2], process.argv[3]);

module.exports = { driveIds, artifacts, dmgPrefix, renderScript, renderPage };
