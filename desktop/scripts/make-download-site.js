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

const prefixOf = (artifactName, productName) => artifactName.split("-${version}")[0].replace("${productName}", productName);
const dmgPrefix = (cfg) => prefixOf(cfg.mac.artifactName, cfg.productName);
const scriptName = (prefix) => `Open-${prefix}.command`;
const UPDATERS = { win32: (p) => `Update-${p}.ps1`, linux: (p) => `Update-${p}.sh` };

function setVars(src, vars, ps) {
  return Object.entries(vars).reduce((out, [k, v]) => {
    const line = ps ? new RegExp(`^\\$${k} = '.*'$`, "m") : new RegExp(`^${k}=".*"$`, "m");
    if (!line.test(out)) throw new Error(`updater template changed: ${k} line not found`);
    return out.replace(line, () => (ps ? `$${k} = '${String(v).replace(/'/g, "''")}'` : `${k}="${v}"`));
  }, src);
}

function renderUpdaters(templates, { app, prefix, linuxPrefix, base = "", version, names, drive = {}, sha = {} }) {
  const out = {};
  if (base || drive.windows) {
    out[UPDATERS.win32(prefix)] = setVars(templates.win32, { App: app, Setup: names.windows, Base: base, Version: version, Drive: drive.windows || "", Sha: sha.windows || "" }, true);
  }
  if ((base && (sha.linux || sha.linuxArm)) || drive.linux || drive.linuxArm) {
    out[UPDATERS.linux(prefix)] = setVars(templates.linux, {
      APP: app, PREFIX: linuxPrefix, BASE: base, VERSION: version,
      DRIVE_X86_64: drive.linux || "", DRIVE_ARM64: drive.linuxArm || "", SHA_X86_64: sha.linux || "", SHA_ARM64: sha.linuxArm || "",
    }, false);
  }
  return out;
}

function renderScript(src, { app, prefix, dmgBase = "", version = "", drive = {}, sha = {} }) {
  const out = src
    .replace(/^SHA_ARM64=".*"$/m, `SHA_ARM64="${sha.macArm || ""}"`)
    .replace(/^SHA_X64=".*"$/m, `SHA_X64="${sha.macIntel || ""}"`)
    .replace(/^DRIVE_ARM64=".*"$/m, `DRIVE_ARM64="${drive.macArm || ""}"`)
    .replace(/^DRIVE_X64=".*"$/m, `DRIVE_X64="${drive.macIntel || ""}"`)
    .replace(/^DMG_BASE=".*"$/m, `DMG_BASE="${dmgBase}"`)
    .replace(/^VERSION=".*"$/m, `VERSION="${dmgBase || drive.macArm || drive.macIntel ? version : ""}"`)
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

const sha256File = (file) => createHash("sha256").update(fs.readFileSync(file)).digest("hex");

function readTemplates() {
  const dir = path.join(PUBLIC, "download-files");
  return {
    darwin: fs.readFileSync(path.join(dir, scriptName(DEFAULT_NAME)), "utf8"),
    win32: fs.readFileSync(path.join(dir, UPDATERS.win32(DEFAULT_NAME)), "utf8"),
    linux: fs.readFileSync(path.join(dir, UPDATERS.linux(DEFAULT_NAME)), "utf8"),
  };
}

function writeScripts(out, templates, opts) {
  const { app, prefix, base, version, drive, sha } = opts;
  const scripts = {};
  if (base || drive.macArm || drive.macIntel) {
    const mac = renderScript(templates.darwin, { app, prefix, dmgBase: base, version, drive, sha });
    fs.writeFileSync(path.join(out, scriptName(prefix)), mac, { mode: 0o755 });
    scripts.darwin = `${BASE}/${scriptName(prefix)}`;
  }
  for (const [name, body] of Object.entries(renderUpdaters(templates, opts))) {
    fs.writeFileSync(path.join(out, name), body, { mode: 0o755 });
    scripts[name.endsWith(".ps1") ? "win32" : "linux"] = `${BASE}/${name}`;
  }
  fs.writeFileSync(path.join(out, "version.json"), `${JSON.stringify({ version, scripts }, null, 2)}\n`);
  return scripts;
}

function publicSite(outDir = path.join(PUBLIC, "download")) {
  const html = fs.readFileSync(path.join(PUBLIC, "download.html"), "utf8");
  const site = JSON.parse(JSON.stringify(require("node:vm").runInNewContext(`${html.match(/<script>([\s\S]*?const SITE = [\s\S]*?)<\/script>/)[1]}; ({ SITE })`).SITE));
  const drive = driveIds(html, site.version);
  if (!Object.keys(drive).length) throw new Error(`download.html: DRIVE_IDS.version must equal SITE.version (${site.version})`);
  const cfg = require(path.join(DESKTOP, "package.json")).build;
  fs.mkdirSync(outDir, { recursive: true });
  return writeScripts(outDir, readTemplates(), {
    app: site.brand, prefix: dmgPrefix(cfg), linuxPrefix: prefixOf(cfg.linux.artifactName, cfg.productName),
    base: "", version: site.version, names: artifacts(cfg, site.version), drive, sha: {},
  });
}

function main(brandId, outDir) {
  if (brandId === "--public") {
    const scripts = publicSite(outDir);
    console.log(`wrote public updaters: ${Object.values(scripts).join(", ")}`);
    return;
  }
  if (!brandId || !outDir) {
    console.error("usage: make-download-site.js <brand> <outDir> | --public [outDir]");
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

  const names = artifacts(cfg, version);
  const files = {};
  const sha = {};
  for (const [key, name] of Object.entries(names)) {
    const src = path.join(dist, name);
    if (key.startsWith("linux") && !fs.existsSync(src)) continue;
    if (!fs.existsSync(src)) throw new Error(`missing build ${src}: build the ${brandId} installers first`);
    const dest = path.join(out, name);
    fs.copyFileSync(src, dest, fs.constants.COPYFILE_FICLONE);
    sha[key] = sha256File(dest);
    files[key] = { href: `${BASE}/${name}`, size: mb(fs.statSync(src).size) };
  }

  if (apk) {
    const dest = path.join(out, apk.file);
    fs.copyFileSync(apk.src, dest, fs.constants.COPYFILE_FICLONE);
    const apkSha = sha256File(dest);
    const sidecar = `${apk.src}.sha256`;
    let lstat = null;
    try { lstat = fs.lstatSync(sidecar); } catch (e) { if (e.code !== "ENOENT") throw e; }
    if (lstat) {
      const want = fs.readFileSync(sidecar, "utf8").trim().split(/\s+/)[0].toLowerCase();
      if (want !== apkSha) throw new Error(`${apk.file}: sha256 ${apkSha} does not match ${sidecar} (${want})`);
    }
    files.android = { href: `${BASE}/${apk.file}`, size: mb(fs.statSync(dest).size), version: apk.version, sha256: apkSha };
  }

  const prefix = dmgPrefix(cfg);
  const scripts = writeScripts(out, readTemplates(), {
    app: brand.name, prefix, linuxPrefix: prefixOf(cfg.linux.artifactName, cfg.productName),
    base: `${brand.serverUrl}${BASE}`, version, names, drive, sha,
  });

  const site = {
    brand: brand.name,
    version,
    built: builtDate(),
    serverUrl: brand.serverUrl,
    askToken: brand.askToken,
    allBuilds: Object.keys(drive).length ? allBuildsUrl(html) : null,
    files,
    macScript: scripts.darwin,
  };
  fs.writeFileSync(path.join(out, "index.html"), renderPage(html, site, drive));
  console.log(`wrote ${out}: index.html, version.json, ${Object.values(scripts).map((s) => path.basename(s)).join(", ")}, ${[...Object.keys(files).filter((k) => k !== "android").map((k) => names[k]), ...(apk ? [apk.file] : [])].join(", ")}`);
}

if (require.main === module) main(process.argv[2], process.argv[3]);

module.exports = { driveIds, artifacts, dmgPrefix, renderScript, renderPage, renderUpdaters, setVars, publicSite, readTemplates, writeScripts };
