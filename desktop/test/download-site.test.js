"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { spawnSync } = require("node:child_process");
const { createHash } = require("node:crypto");
const { tmpdir } = require("node:os");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { artifacts, dmgPrefix, renderScript, renderPage, renderUpdaters, setVars, publicSite } = require("../scripts/make-download-site");

const PUBLIC = path.join(__dirname, "..", "..", "app", "public");
const PAGE = fs.readFileSync(path.join(PUBLIC, "download.html"), "utf8");
const SCRIPT = fs.readFileSync(path.join(PUBLIC, "download-files", "Open-Inflowwww.command"), "utf8");
const PS1 = fs.readFileSync(path.join(PUBLIC, "download-files", "Update-Inflowwww.ps1"), "utf8");
const SH = fs.readFileSync(path.join(PUBLIC, "download-files", "Update-Inflowwww.sh"), "utf8");
const TEMPLATES = { darwin: SCRIPT, win32: PS1, linux: SH };
const writeTemplates = (dir) => {
  fs.writeFileSync(path.join(dir, "Open-Inflowwww.command"), SCRIPT);
  fs.writeFileSync(path.join(dir, "Update-Inflowwww.ps1"), PS1);
  fs.writeFileSync(path.join(dir, "Update-Inflowwww.sh"), SH);
};

function headConfig(html) {
  const src = html.match(/<script>([\s\S]*?const SITE = [\s\S]*?)<\/script>/)[1];
  return JSON.parse(vm.runInNewContext(`${src}; JSON.stringify({ DRIVE_IDS, SITE })`));
}

const ACME_SITE = {
  brand: "Acme Desktop",
  version: "0.2.8",
  built: "30 November 2026",
  serverUrl: "https://acme.example",
  askToken: false,
  allBuilds: null,
  files: { macArm: { href: "/download/AcmeDesktop-0.2.8-arm64.dmg", size: "120 MB" } },
  macScript: "/download/Open-AcmeDesktop.command",
};

test("the public page keeps its Drive links and the Inflowwww config", () => {
  const { DRIVE_IDS, SITE } = headConfig(PAGE);
  assert.equal(SITE.files, null);
  assert.equal(SITE.brand, "Inflowwww");
  assert.equal(SITE.askToken, true);
  assert.equal(SITE.macScript, "/download-files/Open-Inflowwww.command");
  for (const k of ["macArm", "macIntel", "windows", "linux", "linuxArm"]) assert.match(DRIVE_IDS[k], /^[\w-]{20,}$/, k);
});

test("default artifact names and helper prefix", () => {
  const base = require("../package.json").build;
  assert.equal(artifacts(base, "0.2.8").linux, "Inflowwww-0.2.8-x86_64.AppImage");
  assert.equal(dmgPrefix(base), "Inflowwww");
});

test("the rendered page is all brand: no Inflowwww, no Drive ids, the brand's config", () => {
  const html = renderPage(PAGE, ACME_SITE);
  assert.ok(!html.includes("Inflowwww"));
  assert.ok(!html.includes("drive.google.com"));
  assert.ok(!/affiliat|parody/i.test(html));
  const { DRIVE_IDS, SITE } = headConfig(html);
  assert.deepEqual(DRIVE_IDS, {});
  assert.deepEqual(SITE, ACME_SITE);
  assert.equal(html.match(/const SITE = /g).length, 1);
});

test("the helper renders for the brand and keeps its install logic", () => {
  const out = renderScript(SCRIPT, { app: "Acme Desktop", prefix: "AcmeDesktop", dmgBase: "https://acme.example/download", version: "9.9.9", sha: { macArm: "a".repeat(64), macIntel: "b".repeat(64) } });
  assert.match(out, /^APP="Acme Desktop"$/m);
  assert.match(out, /^DMG_PREFIX="AcmeDesktop"$/m);
  assert.match(out, /^DMG_BASE="https:\/\/acme.example\/download"$/m);
  assert.match(out, /^VERSION="9.9.9"$/m);
  assert.match(out, /^SHA_ARM64="a{64}"$/m);
  assert.match(out, /^SHA_X64="b{64}"$/m);
  assert.match(SCRIPT, /^DMG_BASE=""$/m);
  assert.ok(!out.includes("Inflowwww"));
  assert.equal(out.replace(/^(APP|DMG_PREFIX|DMG_BASE|VERSION|(?:DRIVE|SHA)_\w+)=.*$/gm, "").replace(/AcmeDesktop/g, "X"), SCRIPT.replace(/^(APP|DMG_PREFIX|DMG_BASE|VERSION|(?:DRIVE|SHA)_\w+)=.*$/gm, "").replace(/Inflowwww/g, "X"));
});


const updaterCases = [
  { name: "both downloads fail", offline: true, downloads: 2, error: /download failed/ },
  { name: "hosted mode skips a stale Downloads image", stale: true, downloads: 1 },
  { name: "checksum mismatch", badHash: true, downloads: 1, error: /SHA-256 check/ },
  { name: "staged quarantine removal fails", quarantineFailure: true, downloads: 1, error: /could not clear the macOS download block/ },
  { name: "failed open restores the previous app", openFailure: true, downloads: 1, error: /could not open Inflowwww/ },
  { name: "still running leaves the previous app in place", stillRunning: true, downloads: 1, error: /still running/ },
  { name: "successful update", downloads: 1 },
  { name: "hosted mode mounts a private copy of the Downloads image", localImage: true, downloads: 0 },
  { name: "truncated script", truncated: true, downloads: 0, error: /syntax error/ },
];

for (const scenario of updaterCases) {
  test(`macOS helper: ${scenario.name}`, (t) => {
    const root = fs.mkdtempSync(path.join(tmpdir(), "desktop-updater-"));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    const apps = path.join(root, "Apps");
    const target = path.join(apps, "Inflowwww.app");
    const bin = path.join(root, "bin");
    const home = path.join(root, "home");
    const downloads = path.join(home, "Downloads");
    const temp = path.join(root, "tmp");
    const log = path.join(root, "log");
    for (const dir of [target, downloads, bin, temp]) fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(path.join(target, "version"), "0.2.6");
    fs.writeFileSync(log, "");
    if (scenario.stale) fs.writeFileSync(path.join(downloads, "Inflowwww-0.2.6-arm64.dmg"), "stale");
    const localImage = path.join(downloads, "Inflowwww-0.2.8-arm64.dmg");
    if (scenario.localImage) fs.writeFileSync(localImage, "local image");
    const stubs = {
      uname: 'if [ "$1" = "-s" ]; then echo Darwin; else echo arm64; fi',
      curl: 'echo "curl $*" >> "$LOG"; [ "$OFFLINE" = 0 ] || exit 1; echo image > "$4"',
      hdiutil: 'echo "hdiutil $*" >> "$LOG"; if [ "$1" = attach ]; then mkdir "$6/Inflowwww.app" && echo 0.2.8 > "$6/Inflowwww.app/version"; fi',
      defaults: 'cat "${2%/Contents/Info}/version"',
      shasum: 'cat >/dev/null; echo "$HASH  -"',
      ditto: 'echo ditto >> "$LOG"; cp -R "$1" "$2"',
      pgrep: '[ "$STILL_RUNNING" = 1 ]',
      sleep: 'exit 0',
      osascript: 'echo quit >> "$LOG"',
      xattr: 'echo "xattr $*" >> "$LOG"; if [ "$QUARANTINE_FAILURE" = 1 ]; then [ "$1" = -p ]; else [ "$1" = -dr ]; fi',
      open: 'echo open >> "$LOG"; [ "$OPEN_FAILURE" = 0 ]',
    };
    for (const [name, body] of Object.entries(stubs)) {
      fs.writeFileSync(path.join(bin, name), `#!/bin/bash\n${body}\n`, { mode: 0o755 });
    }
    const script = renderScript(SCRIPT, {
      app: "Inflowwww", prefix: "Inflowwww", dmgBase: "https://example.test/download",
      version: "0.2.8", drive: { macArm: "test" }, sha: { macArm: "a".repeat(64) },
    });
    const input = scenario.truncated ? script.slice(0, script.search(/^ *say "Opening/m)) : script;
    const result = spawnSync("/bin/bash", [], {
      input, encoding: "utf8",
      env: {
        PATH: `${bin}:/usr/bin:/bin`, HOME: home, APPS_DIR: apps, TMPDIR: temp, LOG: log,
        OFFLINE: scenario.offline ? "1" : "0", HASH: (scenario.badHash ? "b" : "a").repeat(64),
        STILL_RUNNING: scenario.stillRunning ? "1" : "0",
        OPEN_FAILURE: scenario.openFailure ? "1" : "0",
        QUARANTINE_FAILURE: scenario.quarantineFailure ? "1" : "0",
      },
    });
    if (scenario.error) {
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, scenario.error);
    } else {
      assert.equal(result.status, 0, result.stderr);
    }
    const events = fs.readFileSync(log, "utf8");
    assert.equal((events.match(/^curl /gm) || []).length, scenario.downloads);
    assert.doesNotMatch(events, /Inflowwww-0\.2\.6/);
    assert.equal(fs.readFileSync(path.join(target, "version"), "utf8").trim(), scenario.error ? "0.2.6" : "0.2.8");
    assert.deepEqual(fs.readdirSync(apps), ["Inflowwww.app"]);
    assert.deepEqual(fs.readdirSync(temp), []);
    if (scenario.quarantineFailure) {
      assert.ok(events.includes(`xattr -dr com.apple.quarantine ${path.join(apps, ".Inflowwww.")}`));
      assert.doesNotMatch(events, /^(quit|open)$/m);
      assert.match(events, /^hdiutil detach /m);
    } else if (scenario.stillRunning) {
      assert.match(events, /^quit$/m);
      assert.doesNotMatch(events, /^open$/m);
    } else if (scenario.error && !scenario.openFailure) {
      assert.doesNotMatch(events, /hdiutil|quit|ditto|open|xattr/);
    } else {
      assert.match(events, /ditto\nxattr -dr [^\n]+\nxattr -p [^\n]+\nquit\nopen\nhdiutil detach/);
    }
    if (scenario.localImage) {
      const attach = events.split("\n").find((event) => event.startsWith("hdiutil attach "));
      const [, mount, image] = attach.match(/-mountpoint (.+\/mount) (.+)$/);
      assert.equal(image, path.join(path.dirname(mount), path.basename(localImage)));
      assert.ok(!fs.existsSync(image));
      assert.equal(fs.readFileSync(localImage, "utf8"), "local image");
    }
  });
}

test("the generator stamps DMG checksums, only links same-version Drive files, and refuses non-empty output", (t) => {
  const root = fs.mkdtempSync(path.join(tmpdir(), "desktop-site-"));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const desktop = path.join(root, "desktop");
  const publicDir = path.join(root, "app", "public");
  const generator = path.join(desktop, "scripts", "make-download-site.js");
  const pkg = require("../package.json");
  const dist = path.join(desktop, pkg.build.directories.output);
  for (const dir of [dist, path.dirname(generator), path.join(desktop, "lib"), path.join(publicDir, "download-files")]) {
    fs.mkdirSync(dir, { recursive: true });
  }
  fs.copyFileSync(require.resolve("../scripts/make-download-site"), generator);
  fs.copyFileSync(require.resolve("../lib/brand"), path.join(desktop, "lib", "brand.js"));
  fs.writeFileSync(path.join(desktop, "package.json"), JSON.stringify(pkg));
  writeTemplates(path.join(publicDir, "download-files"));
  const names = artifacts(pkg.build, pkg.version);
  for (const key of ["macArm", "macIntel", "windows"]) fs.writeFileSync(path.join(dist, names[key]), key);
  const { version: driveVersion, ...ids } = headConfig(PAGE).DRIVE_IDS;
  for (const matches of [false, true]) {
    const out = path.join(root, matches ? "matching" : "mismatched");
    const page = PAGE.replace(`"version": "${driveVersion}"`, `"version": "${matches ? pkg.version : "0.0.0"}"`);
    fs.writeFileSync(path.join(publicDir, "download.html"), page);
    const result = spawnSync(process.execPath, [generator, "inflowwww", out], { encoding: "utf8" });
    assert.equal(result.status, 0, result.stderr);
    if (!matches) assert.match(result.stderr, /Skipping Drive mirrors/);
    const { DRIVE_IDS } = headConfig(fs.readFileSync(path.join(out, "index.html"), "utf8"));
    assert.deepEqual(DRIVE_IDS, matches ? ids : {});
    const script = fs.readFileSync(path.join(out, "Open-Inflowwww.command"), "utf8");
    for (const [key, arch] of [["macArm", "ARM64"], ["macIntel", "X64"]]) {
      const sha = createHash("sha256").update(fs.readFileSync(path.join(out, names[key]))).digest("hex");
      assert.ok(script.includes(`SHA_${arch}="${sha}"`));
      assert.ok(script.includes(`DRIVE_${arch}="${matches ? ids[key] : ""}"`));
    }
  }
  const winSha = createHash("sha256").update(fs.readFileSync(path.join(root, "matching", names.windows))).digest("hex");
  assert.deepEqual(JSON.parse(fs.readFileSync(path.join(root, "matching", "version.json"), "utf8")), {
    version: pkg.version,
    scripts: { darwin: "/download/Open-Inflowwww.command", win32: "/download/Update-Inflowwww.ps1", linux: "/download/Update-Inflowwww.sh" },
  });
  assert.deepEqual(Object.keys(JSON.parse(fs.readFileSync(path.join(root, "mismatched", "version.json"), "utf8")).scripts), ["darwin", "win32"]);
  const ps1 = fs.readFileSync(path.join(root, "matching", "Update-Inflowwww.ps1"), "utf8");
  assert.ok(ps1.includes(`$Sha = '${winSha}'`));
  assert.ok(ps1.includes(`$Setup = '${names.windows}'`));
  assert.ok(ps1.includes("$Base = 'https://app.inflowwww.com/download'"));
  assert.ok(!fs.existsSync(path.join(root, "mismatched", "Update-Inflowwww.sh")));
  const out = path.join(root, "reused");
  fs.mkdirSync(out);
  fs.writeFileSync(path.join(out, ".stale"), "other brand");
  const result = spawnSync(process.execPath, [generator, "inflowwww", out], { encoding: "utf8" });
  assert.notEqual(result.status, 0);
  assert.ok(result.stderr.includes(`output directory is not empty: ${out}`), result.stderr);
  assert.deepEqual(fs.readdirSync(out), [".stale"]);
});

test("the public /download updaters match download.html: regenerate with `node desktop/scripts/make-download-site.js --public`", (t) => {
  const out = fs.mkdtempSync(path.join(tmpdir(), "desktop-public-"));
  t.after(() => fs.rmSync(out, { recursive: true, force: true }));
  const scripts = publicSite(out);
  const { SITE, DRIVE_IDS } = headConfig(PAGE);
  const committed = path.join(PUBLIC, "download");
  assert.deepEqual(fs.readdirSync(committed).sort(), fs.readdirSync(out).sort());
  for (const name of fs.readdirSync(out)) assert.equal(fs.readFileSync(path.join(committed, name), "utf8"), fs.readFileSync(path.join(out, name), "utf8"), name);
  const info = JSON.parse(fs.readFileSync(path.join(out, "version.json"), "utf8"));
  assert.equal(info.version, SITE.version);
  assert.deepEqual(info.scripts, scripts);
  assert.deepEqual(Object.keys(scripts).sort(), ["darwin", "linux", "win32"]);
  const sh = fs.readFileSync(path.join(out, "Update-Inflowwww.sh"), "utf8");
  assert.match(sh, new RegExp(`^DRIVE_X86_64="${DRIVE_IDS.linux}"$`, "m"));
  assert.match(fs.readFileSync(path.join(out, "Open-Inflowwww.command"), "utf8"), new RegExp(`^VERSION="${SITE.version}"$`, "m"));
});

test("the macOS updater rejects a missing template variable", () => {
  const template = SCRIPT.replace(/^VERSION=".*"$/m, "");
  assert.throws(() => renderScript(template, { app: "Example", prefix: "Example" }), /VERSION line not found/);
});

test("updaters render per brand; a missing template line fails loudly", () => {
  const names = { windows: "ExampleDesktop-Setup-0.2.10.exe" };
  const out = renderUpdaters(TEMPLATES, {
    app: "Example Desktop", prefix: "ExampleDesktop", linuxPrefix: "Example Desktop", base: "https://example.test/download", version: "0.2.10", names,
    sha: { windows: "c".repeat(64), linuxArm: "d".repeat(64) },
  });
  assert.deepEqual(Object.keys(out), ["win32", "linux"]);
  assert.equal(out.win32.name, "Update-ExampleDesktop.ps1");
  assert.equal(out.linux.name, "Update-ExampleDesktop.sh");
  assert.match(out.win32.body, /^\$App = 'Example Desktop'$/m);
  assert.match(out.win32.body, /^\$Drive = ''$/m);
  assert.match(out.linux.body, /^PREFIX="Example Desktop"$/m);
  assert.match(out.linux.body, /^SHA_ARM64="d{64}"$/m);
  assert.ok(!Object.values(out).map(({ body }) => body).join("").includes("Inflowwww"));
  assert.match(setVars("$App = 'x'\n", { App: "it's" }, true), /^\$App = 'it''s'$/m);
  assert.throws(() => setVars("APP=x\n", { APP: "y" }, false), /APP line not found/);
  assert.deepEqual(Object.keys(renderUpdaters(TEMPLATES, { app: "A", prefix: "A", linuxPrefix: "A", version: "1.0.0", names, drive: {}, sha: {} })), []);
});

const linuxCases = [
  { name: "replaces the AppImage in place and opens it", downloads: 1 },
  { name: "reports a failed launch", launchFailure: true, downloads: 1, error: /could not open Inflowwww/ },
  { name: "already up to date: only reopens", current: true, downloads: 0 },
  { name: "download fails: old AppImage kept", offline: true, downloads: 2, error: /download failed/ },
  { name: "not an AppImage: old kept", notElf: true, downloads: 1, error: /not an AppImage/ },
  { name: "checksum mismatch: old kept", badHash: true, downloads: 1, error: /SHA-256 check/ },
];

for (const scenario of linuxCases) {
  test(`Linux updater: ${scenario.name}`, (t) => {
    const root = fs.mkdtempSync(path.join(tmpdir(), "linux-updater-"));
    t.after(() => fs.rmSync(root, { recursive: true, force: true }));
    const bin = path.join(root, "bin");
    const apps = path.join(root, "Apps");
    const log = path.join(root, "log");
    for (const dir of [bin, apps]) fs.mkdirSync(dir);
    const target = path.join(apps, "Inflowwww-0.2.6-x86_64.AppImage");
    fs.writeFileSync(target, "old", { mode: 0o755 });
    fs.writeFileSync(log, "");
    const stubs = {
      uname: 'if [ "$1" = "-s" ]; then echo Linux; else echo x86_64; fi',
      curl: 'echo "curl $*" >> "$LOG"; [ "$OFFLINE" = 0 ] || exit 1; if [ "$NOT_ELF" = 1 ]; then echo "<html>" > "$4"; else printf "\\177ELFnew" > "$4"; fi',
      sha256sum: 'if [ "$(cat)" = old ] && [ "$CURRENT" = 0 ]; then echo "0  -"; else echo "$HASH  -"; fi',
      setsid: 'echo "open $*" >> "$LOG"; [ "$LAUNCH_FAILURE" = 0 ] || exit 1; exec /bin/sleep 3',
    };
    for (const [name, body] of Object.entries(stubs)) fs.writeFileSync(path.join(bin, name), `#!/bin/bash\n${body}\n`, { mode: 0o755 });
    const script = renderUpdaters(TEMPLATES, {
      app: "Inflowwww", prefix: "Inflowwww", linuxPrefix: "Inflowwww", base: "https://example.test/download", version: "0.2.10",
      names: { windows: "x.exe" }, drive: { linux: "driveid" }, sha: { linux: "a".repeat(64) },
    }).linux.body;
    const result = spawnSync("/bin/bash", [], {
      input: script, encoding: "utf8",
      env: {
        PATH: `${bin}:/usr/bin:/bin`, HOME: root, TARGET: target, LOG: log,
        OFFLINE: scenario.offline ? "1" : "0", NOT_ELF: scenario.notElf ? "1" : "0", CURRENT: scenario.current ? "1" : "0",
        LAUNCH_FAILURE: scenario.launchFailure ? "1" : "0",
        HASH: (scenario.badHash ? "b" : "a").repeat(64),
      },
    });
    if (scenario.error) {
      assert.notEqual(result.status, 0);
      assert.match(result.stderr, scenario.error);
    } else {
      assert.equal(result.status, 0, result.stderr);
    }
    const opened = () => /^open /m.test(fs.readFileSync(log, "utf8"));
    for (let i = 0; i < 60 && !scenario.error && !opened(); i++) Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 50);
    const events = fs.readFileSync(log, "utf8");
    assert.equal((events.match(/^curl /gm) || []).length, scenario.downloads);
    if (scenario.downloads) assert.match(events, /^curl .*https:\/\/example\.test\/download\/Inflowwww-0\.2\.10-x86_64\.AppImage$/m);
    assert.deepEqual(fs.readdirSync(apps), [path.basename(target)]);
    const launched = !scenario.error || scenario.launchFailure === true;
    const replaced = launched && !scenario.current;
    assert.equal(fs.readFileSync(target, "latin1"), replaced ? "\x7fELFnew" : "old");
    assert.ok(fs.statSync(target).mode & 0o100);
    assert.equal(opened(), launched);
    if (!scenario.error) assert.match(events, new RegExp(`^open ${target}$`, "m"));
  });
}
