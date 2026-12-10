// @vitest-environment node
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { FANSLY_MIRROR_BUILT } from "@/lib/fansly-mirror-pages";
import { FANSLY_NAV, isGroup } from "@/lib/nav";

import { createMirrorCliRunner } from "@/lib/mirrorCliRunner";

vi.setConfig({ testTimeout: 30_000 });

const SCRIPT = path.join(__dirname, "../../scripts/fansly-mirror.mjs");
const FIX = path.join(__dirname, "__fixtures__/fansly-mirror");
const runner = createMirrorCliRunner(pathToFileURL(SCRIPT).href);
afterAll(() => runner.close());

const temps: string[] = [];
afterEach(() => {
  for (const t of temps.splice(0)) fs.rmSync(t, { recursive: true, force: true });
});

function setup(track = true) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "fansly-mirror-"));
  if (track) temps.push(root);
  const capture = path.join(root, "capture");
  fs.cpSync(path.join(FIX, "capture"), capture, { recursive: true });
  const out = path.join(root, "out", "fansly-mirror");
  const lib = path.join(root, "lib");
  const plan = path.join(capture, "mirror_plan.json");
  const run = (extra: string[] = [], env: Record<string, string> = {}) =>
    runner.run(extra, { ...process.env, ...env });
  const runAsync = (extra: string[] = [], env: Record<string, string> = {}) =>
    runner.runAsync(extra, { ...process.env, ...env });
  const check = (o = out, l = lib) => run(["--check", "--out", o, "--lib", l]);
  const checkAsync = (o = out, l = lib) => runAsync(["--check", "--out", o, "--lib", l]);
  const manifest = () => JSON.parse(fs.readFileSync(path.join(capture, "manifest.json"), "utf8"));
  const setManifest = (edit: (m: any) => void) => {
    const m = manifest();
    edit(m);
    fs.writeFileSync(path.join(capture, "manifest.json"), JSON.stringify(m));
  };
  const rehashManifest = () => {
    const m = manifest();
    if (Array.isArray(m.entries)) setManifest((m) => {
      for (const entry of m.entries) {
        if (typeof entry.file !== "string") continue;
        const file = path.join(capture, entry.file);
        if (fs.existsSync(file) && fs.statSync(file).isFile()) {
          entry.sha256 = { file: createHash("sha256").update(fs.readFileSync(file)).digest("hex") };
        }
      }
    });
  };
  const generate = (env: Record<string, string> = {}) => {
    rehashManifest();
    return run(["--capture", capture, "--plan", plan, "--out", out, "--lib", lib], env);
  };
  const generateAsync = (env: Record<string, string> = {}) => {
    rehashManifest();
    return runAsync(["--capture", capture, "--plan", plan, "--out", out, "--lib", lib], env);
  };
  const setPlan = (edit: (p: any[]) => void) => {
    const p = JSON.parse(fs.readFileSync(plan, "utf8"));
    edit(p);
    fs.writeFileSync(plan, JSON.stringify(p));
  };
  const page = (rel: string) => fs.readFileSync(path.join(out, "pages", rel), "utf8");
  return { root, capture, out, lib, plan, run, runAsync, generate, generateAsync, check, checkAsync, setManifest, setPlan, page };
}

function filesUnder(dir: string, prefix = ""): string[] {
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir, { withFileTypes: true })
    .flatMap((e) => (e.isDirectory() ? filesUnder(path.join(dir, e.name), `${prefix}${e.name}/`) : [`${prefix}${e.name}`]))
    .sort();
}

const PAGES = [
  "bookmarks/index.html",
  "creator/index.html",
  "home/index.html",
  "lists/index.html",
  "messages/index.html",
  "messages/thread.html",
  "notifications/index.html",
  "profile/index.html",
  "scheduled/index.html",
  "settings/account.html",
  "statistics/earnings.html",
  "statistics/overview.html",
  "subscriptions/index.html",
  "tracking-links/index.html",
  "tracking-links/state-create-link.html",
  "vault/index.html",
];

const HASHED = /^[a-p]{12}\.(?:css|svg|woff2)$/;
const assetsIn = (dir: string) => {
  const files = filesUnder(dir);
  const one = (ext: string) => files.filter((f) => HASHED.test(f) && f.endsWith(ext));
  return { files, css: one(".css"), svg: one(".svg"), font: one(".woff2"), data: files.filter((f) => /^data\/[a-p]{12}\.svg$/.test(f)) };
};

const BOOT = '<script>try{if(parent!==window)if(parent.document.documentElement.getAttribute("data-theme")!=="light")document.documentElement.classList.remove("bright-theme")}catch(e){}</script>';

describe("fansly-mirror generator on the clean fixture capture", () => {
  it("runs as a standalone CLI subprocess for generate, --check and unknown args", () => {
    const t = setup();
    const g = spawnSync(process.execPath, [SCRIPT, "--capture", t.capture, "--plan", t.plan, "--out", t.out, "--lib", t.lib], { encoding: "utf8" });
    expect(g.status).toBe(0);
    expect(g.stderr).toBe("");
    expect(g.stdout).toMatch(/^fansly-mirror: \d+ pages written/);
    const c = spawnSync(process.execPath, [SCRIPT, "--check", "--out", t.out, "--lib", t.lib], { encoding: "utf8" });
    expect(c.status).toBe(0);
    expect(c.stderr).toBe("");
    expect(c.stdout).toMatch(/^fansly-mirror --check: \d+ pages match the table; no leak found$/m);
    const bad = spawnSync(process.execPath, [SCRIPT, "--bogus"], { encoding: "utf8" });
    expect(bad.status).toBe(1);
    expect(bad.stderr).toMatch(/unknown argument --bogus/);
  });

  it("refuses a page replaced after the audit manifest was written", () => {
    const t = setup();
    fs.appendFileSync(path.join(t.capture, "pages/home.html"), "\n");
    const r = t.run(["--capture", t.capture, "--plan", t.plan, "--out", t.out, "--lib", t.lib]);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/entry home: capture digest mismatch/);
    expect(fs.existsSync(t.out)).toBe(false);
  });

  it("writes one page per captured entry and section root, NOTICE, the pages table and the build", () => {
    const t = setup();
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).toEqual(PAGES);
    expect(fs.readFileSync(path.join(t.out, "NOTICE.md"), "utf8")).toMatch(/Ships to every target, public included/);
    expect(fs.existsSync(path.join(t.out, "pages/creator/coperformers/detail.html"))).toBe(false);
    expect(r.stdout).toMatch(/^  messages: 2$/m);
    expect(r.stdout).toMatch(/^  statistics: 2$/m);
    expect(r.stdout).toMatch(/^  home: 1$/m);

    const table = fs.readFileSync(path.join(t.lib, "fansly-mirror-pages.ts"), "utf8");
    expect(table).toMatch(/^\/\/ Generated by scripts\/fansly-mirror\.mjs; do not edit by hand\.$/m);
    expect(table).toContain("export interface FanslyMirrorSection {\n  index: string;\n  pages: Record<string, string>;\n}");
    expect(table).toContain("export const FANSLY_MIRROR_BUILT: ReadonlySet<string> = new Set(" + JSON.stringify([...FANSLY_MIRROR_BUILT]) + ");");
    expect(table).toContain("export const FANSLY_MIRROR_SECTIONS: Record<string, FanslyMirrorSection> = {");
    expect(table).toContain('  "statistics": {\n    index: "overview",\n    pages: {\n      "earnings": "Statistics: Earnings",\n      "overview": "Statistics: Overview",\n    },\n  },');
    expect(table).toContain('  "tracking-links": {\n    index: "",\n    pages: {\n      "": "Tracking links",\n      "state-create-link": "Tracking links: Create link",\n    },\n  },');
    expect(table).toContain('      "thread": "Messages: Thread",');
    expect(table).toContain('    index: "account",\n    pages: {\n      "account": "Settings: Account",');
    const build = fs.readFileSync(path.join(t.lib, "fansly-mirror-build.ts"), "utf8");
    expect(build).toMatch(/^\/\/ Generated by scripts\/fansly-mirror\.mjs; do not edit by hand\.$/m);
    expect(build).toContain('export const FANSLY_MIRROR_BUILD: string | null = "fixturebuild01";');

    const c = t.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
  });

  const linkIn = (html: string, text: string) => {
    const attrs = html.match(new RegExp(`<a\\b([^>]*)>${text}</a>`))?.[1] ?? "";
    return { href: attrs.match(/\shref="([^"]*)"/)?.[1], target: attrs.match(/\starget="([^"]*)"/)?.[1] };
  };

  it("wires a State: opener covered by a link to the State page, backdrop and Cancel linking back", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const parent = t.page("tracking-links/index.html");
    expect(parent).toContain('<button class="btn create-link"><a class="oi-state-link" href="/fansly-manager/tracking-links/state-create-link" target="_top" aria-label="Open"></a>Create link</button>');
    const state = t.page("tracking-links/state-create-link.html");
    expect(state).toContain('<div class="cdk-overlay-backdrop"><a class="oi-state-backdrop" href="/fansly-manager/tracking-links" target="_top" aria-label="Close"></a></div>');
    expect(state).toContain('<button class="btn"><a class="oi-state-link" href="/fansly-manager/tracking-links" target="_top" aria-label="Close"></a>Cancel</button>');
    expect(state).toContain('<button class="btn solid"><a class="oi-state-link" href="/fansly-manager/tracking-links" target="_top" aria-label="Close"></a>Create</button>');
    expect(state).toContain('<button class="btn create-link"><a class="oi-state-link" href="/fansly-manager/tracking-links" target="_top" aria-label="Toggle"></a>Create link</button>');
  });

  it("tags the creator's avatar and banner on the profile root and the rail on every page", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const profile = t.page("profile/index.html");
    expect(profile).toMatch(/<img class="profile-banner-image" src="\/fansly-mirror\/static\/fixturebuild01\/oi-blank\.png" alt="" data-oi-banner="">/);
    expect(profile).toMatch(/<img class="user-avatar" src="\/fansly-mirror\/static\/fixturebuild01\/oi-blank\.png" alt="Your Model" data-oi-avatar="">/);
    for (const f of PAGES) expect(t.page(f), f).toMatch(/<div class="side-bar-wrapper left-side" [^>]*data-oi-nav=""/);
  });

  it("copies CSS, font and SVG into the build under content-hash names, rewrites refs, blanks media and raster data:, lists a missing ref", () => {
    const t = setup();
    const r = t.generate();
    expect(r.status).toBe(0);
    const dir = path.join(t.out, "static/fixturebuild01");
    const { files, css: [cssFile], svg: [logo], font: [font], data: [data] } = assetsIn(dir);
    expect(files).toEqual([cssFile, logo, font, data, "oi-blank.png"].sort());
    const css = fs.readFileSync(path.join(dir, cssFile), "utf8");
    const S = "/fansly-mirror/static/fixturebuild01";
    expect(css).toContain(`src:url("${S}/${font}") format("woff2"),url("${S}/oi-blank.png") format("woff")`);
    expect(css).toContain(`.logo{background-image:url("${S}/${logo}")}`);
    expect(css).toContain(`.tick{background-image:url("${S}/${data}")}`);
    expect(css).toContain(`.hero{background-image:url("${S}/oi-blank.png")}`);
    expect(css).toContain(`.dot{background-image:url("${S}/oi-blank.png")}`);
    expect(fs.readFileSync(path.join(dir, data), "utf8")).toContain('<path d="M0 0h1v1z"');
    expect(fs.readFileSync(path.join(dir, logo), "utf8")).toContain(`<image href="${S}/oi-blank.png"`);
    expect(fs.readFileSync(path.join(dir, font))).toEqual(fs.readFileSync(path.join(t.capture, "static/fonts/inter.woff2")));
    const profile = t.page("profile/index.html");
    expect(profile).toContain(`<link rel="stylesheet" href="${S}/${cssFile}">`);
    expect(profile).toContain(`<img class="logo-mark" src="${S}/${logo}" alt="">`);
    const bytes = files.filter((f) => f !== "oi-blank.png").reduce((n, f) => n + fs.statSync(path.join(dir, f)).size, 0);
    expect(r.stdout).toMatch(new RegExp(`^  assets: 4 copied, ${bytes} bytes$`, "m"));
    expect(r.stdout).toMatch(/^  blanked asset ref \(missing\) in asset \/styles\.css: \/fonts\/gone\.woff$/m);
    expect(r.stdout).toMatch(/^fansly-mirror: \d+ pages written, build fixturebuild01, \d+ other people scrubbed$/m);
  });

  it("copies a hashed Angular stylesheet whose name holds a digit run", () => {
    const t = setup();
    fs.renameSync(path.join(t.capture, "static/styles.css"), path.join(t.capture, "static/styles.1234567a.css"));
    t.setManifest((m) => {
      const a = m.assets.find((x: any) => x.file === "static/styles.css");
      a.url = "https://assets.fansly.com/styles.1234567a.css";
      a.file = "static/styles.1234567a.css";
    });
    const file = path.join(t.capture, "pages/profile.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("/styles.css", "/styles.1234567a.css"));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const { css: [cssFile] } = assetsIn(path.join(t.out, "static/fixturebuild01"));
    expect(t.page("profile/index.html")).toContain(`<link rel="stylesheet" href="/fansly-mirror/static/fixturebuild01/${cssFile}">`);
    expect(r.stdout).toMatch(/^  blanked asset ref \(missing\) in asset a withheld ref: \/fonts\/gone\.woff$/m);
  });

  it("keeps two assets with one path on two hosts as two files", () => {
    const t = setup();
    const svg = (d: string) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 2"><path d="${d}"/></svg>`;
    fs.mkdirSync(path.join(t.capture, "static/a"));
    fs.mkdirSync(path.join(t.capture, "static/b"));
    fs.writeFileSync(path.join(t.capture, "static/a/x.svg"), svg("M0 0h1v1z"));
    fs.writeFileSync(path.join(t.capture, "static/b/x.svg"), svg("M0 0h2v2z"));
    t.setManifest((m) => m.assets.push({ url: "https://assets.fansly.com/a/x.svg", file: "static/a/x.svg" }, { url: "https://static.fansly.com/a/x.svg", file: "static/b/x.svg" }));
    const file = path.join(t.capture, "pages/profile.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("</body>", '<img class="one" src="https://assets.fansly.com/a/x.svg" alt=""><img class="two" src="https://static.fansly.com/a/x.svg" alt=""></body>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const profile = t.page("profile/index.html");
    const srcOf = (cls: string) => profile.match(new RegExp(`<img class="${cls}" src="/fansly-mirror/static/fixturebuild01/([a-p]{12}\\.svg)"`))?.[1];
    const [one, two] = [srcOf("one"), srcOf("two")];
    expect(one).toBeTruthy();
    expect(two).toBeTruthy();
    expect(one).not.toBe(two);
    const dir = path.join(t.out, "static/fixturebuild01");
    expect(fs.readFileSync(path.join(dir, one!), "utf8")).toContain('d="M0 0h1v1z"');
    expect(fs.readFileSync(path.join(dir, two!), "utf8")).toContain('d="M0 0h2v2z"');
  });

  it("blanks and lists an asset over the 2 MB cap", () => {
    const t = setup();
    fs.writeFileSync(path.join(t.capture, "static/fonts/inter.woff2"), Buffer.concat([Buffer.from("wOF2"), Buffer.alloc(2 * 1024 * 1024)]));
    const r = t.generate();
    expect(r.status).toBe(0);
    expect(assetsIn(path.join(t.out, "static/fixturebuild01")).font).toEqual([]);
    expect(r.stdout).toMatch(/^  blanked asset ref \(too large\) in asset \/styles\.css: \/fonts\/inter\.woff2$/m);
  });

  it("fails --check when a linked static file is deleted", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const dir = path.join(t.out, "static/fixturebuild01");
    const { css: [cssFile], font: [font] } = assetsIn(dir);
    fs.rmSync(path.join(dir, font));
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toContain(`\n  static/fixturebuild01/${cssFile}: sink`);
  });

  it("fails --check when the copied font holds non-font bytes", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const dir = path.join(t.out, "static/fixturebuild01");
    const { font: [font] } = assetsIn(dir);
    fs.writeFileSync(path.join(dir, font), "not a font");
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toContain(`\n  static/fixturebuild01/${font}: file-type`);
  });

  it("resolves links on the raw document: mirrored to /fansly-manager with _top, everything else to #", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const home = t.page("home/index.html");
    expect(linkIn(home, "Profile")).toEqual({ href: "/fansly-manager/profile", target: "_top" });
    expect(linkIn(home, "Thread")).toEqual({ href: "/fansly-manager/messages/thread", target: "_top" });
    expect(linkIn(home, "Statistics")).toEqual({ href: "/fansly-manager/statistics/overview", target: "_top" });
    expect(linkIn(home, "Scheduled")).toEqual({ href: "/fansly-manager/scheduled", target: "_top" });
    expect(linkIn(home, "Lists")).toEqual({ href: "/fansly-manager/lists", target: "_top" });
    expect(linkIn(home, "Notifications")).toEqual({ href: "/fansly-manager/notifications", target: "_top" });
    expect(linkIn(home, "Earnings")).toEqual({ href: "/fansly-manager/statistics/earnings", target: "_top" });
    expect(linkIn(home, "Explore")).toEqual({ href: "#", target: undefined });
    expect(linkIn(home, "Co-performer")).toEqual({ href: "#", target: undefined });
    expect(linkIn(home, "Elsewhere")).toEqual({ href: "#", target: undefined });
    const thread = t.page("messages/thread.html");
    expect(linkIn(thread, "Your Model")).toEqual({ href: "/fansly-manager/profile", target: "_top" });
    expect(linkIn(thread, "Back")).toEqual({ href: "/fansly-manager/messages", target: "_top" });
  });

  it("leaves no identity, Fansly host or data: URI in any output file or path, and writes the placeholders", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const files = filesUnder(t.out);
    const all = files.map((f) => `${f}\n${fs.readFileSync(path.join(t.out, f), "latin1")}`).join("\n");
    for (const v of ["velvetmoth", "Velvet Moth", "900000000000000001", "pebblefan", "Pebble Fan", "900000000000000002", "fansly.com", "data:"]) {
      expect(all.toLowerCase()).not.toContain(v.toLowerCase());
    }
    const home = t.page("home/index.html");
    expect(home).toContain("<title>Your Model - Fansly</title>");
    expect(home).toContain("@yourmodel");
  });

  it("drops scripts, comments, dead nodes, handlers and every listed sink", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const home = t.page("home/index.html").replace(BOOT, "");
    for (const gone of [/<script/i, /<noscript/i, /<iframe/i, /<object/i, /<embed/i, /<base\b/i, /http-equiv/i, /<!--/, /srcset=/i, /\son\w+=/i, /\saction=/i, /formaction=/i, /<link\b/i, /intercom/i, /awswaf/i, /googletagmanager/i, /gm-style/i, /<video/i, /Chat with us/, /\sping=/i, /<animate\s/i, /<set\s/i]) {
      expect(home).not.toMatch(gone);
    }
    expect(home).toContain('<form method="post"><button type="submit">Post</button></form>');
    expect(home).toContain('<animateTransform attributeName="transform"');
  });
});

describe("fansly-mirror icon glyphs whose webfont was not captured", () => {
  const HIDE = ['.fa', '[class^="fa-"]', '[class*=" fa-"]'].flatMap((s) => [`${s}::before`, `${s}::after`]).join(",") + "{color:transparent!important}";
  const face = (src: string) => `@font-face{font-family:"Font Awesome 7 Pro";src:${src}}`;
  const fa = (f: string, ext = "woff2") => `url(https://assets.fansly.com/webfonts/fa-${f}.${ext}) format("${ext}")`;
  const FACES = face(fa("solid-900")) + face(fa("regular-400"));
  const SUMMARY = /^  icon glyphs hidden: /m;
  const hideStyles = (html: string) => [...html.matchAll(/<style>([^<]*)<\/style>/g)].map((m) => m[1]).filter((css) => css.includes('[class^="fa-"]'));
  const icons = ({ css = "", inline = "", second = "" }: { css?: string; inline?: string; second?: string }, captured: string[] = []) => {
    const t = setup();
    fs.appendFileSync(path.join(t.capture, "static/styles.css"), `${css}\n.fa-solid{font-family:"Font Awesome 7 Pro"}\n`);
    const profile = path.join(t.capture, "pages/profile.html");
    const extra = (inline ? `<style>${inline}</style>` : "") + (second ? '<link rel="stylesheet" href="https://assets.fansly.com/icons.css">' : "");
    fs.writeFileSync(profile, fs.readFileSync(profile, "utf8").replace("</head>", `${extra}</head>`));
    if (second) fs.writeFileSync(path.join(t.capture, "static/icons.css"), second);
    fs.mkdirSync(path.join(t.capture, "static/webfonts"));
    for (const f of captured) fs.copyFileSync(path.join(t.capture, "static/fonts/inter.woff2"), path.join(t.capture, `static/webfonts/fa-${f}.woff2`));
    t.setManifest((m) => {
      m.assets.push(...captured.map((f) => ({ url: `https://assets.fansly.com/webfonts/fa-${f}.woff2`, file: `static/webfonts/fa-${f}.woff2` })));
      if (second) m.assets.push({ url: "https://assets.fansly.com/icons.css", file: "static/icons.css" });
    });
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    return { t, r, hidden: PAGES.filter((f) => hideStyles(t.page(f)).length > 0) };
  };

  it("hides the glyphs of an icon family whose every face is missing, on every page, says so and passes --check", () => {
    const { t, r, hidden } = icons({ css: FACES });
    expect(hidden).toEqual(PAGES);
    for (const f of PAGES) expect(hideStyles(t.page(f)), f).toEqual([HIDE]);
    expect(r.stdout).toMatch(/^  icon glyphs hidden: Font Awesome 7 Pro \(2 faces missing\)$/m);
    const c = t.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
  });

  it.each([
    ["every face missing in an inline <style>", { inline: face(fa("solid-900")) }, [], "1 faces missing"],
    ["the same missing face in the copied CSS and an inline <style>", { css: FACES, inline: face(fa("solid-900")) }, [], "2 faces missing"],
    ["both icon woff2 files captured", { css: FACES }, ["solid-900", "regular-400"], null],
    ["one face of the family captured", { css: FACES }, ["regular-400"], null],
    ["missing in the copied CSS, captured in an inline <style>", { css: FACES, inline: face(fa("light-300")) }, ["light-300"], null],
    ["captured in one copied CSS file, missing in another", { css: face(fa("solid-900")), second: face(fa("regular-400")) }, ["solid-900"], null],
    ["a face with local() besides its missing url()", { css: face(`local("Font Awesome 7 Pro"),${fa("solid-900")}`) }, [], null],
    ["a face with one of two url()s captured and a unicode-range", { css: `@font-face{font-family:"Font Awesome 7 Pro";src:${fa("solid-900")},${fa("solid-900", "woff")};unicode-range:U+E000-F8FF}` }, ["solid-900"], null],
  ] as const)("%s", (_, sources, captured, missing) => {
    const { r, hidden } = icons(sources, [...captured]);
    expect(hidden).toEqual(missing ? PAGES : []);
    if (missing) expect(r.stdout).toMatch(new RegExp(`^  icon glyphs hidden: Font Awesome 7 Pro \\(${missing}\\)$`, "m"));
    else expect(r.stdout).not.toMatch(SUMMARY);
  });

  it("never hides a text font family whose faces are missing", () => {
    const { r, hidden } = icons({ css: '@font-face{font-family:"Inter Display";src:url(webfonts/display.woff2) format("woff2")}' });
    expect(hidden).toEqual([]);
    expect(r.stdout).not.toMatch(SUMMARY);
    expect(r.stdout).toMatch(/^  blanked asset ref \(missing\) in asset \/styles\.css: \/webfonts\/display\.woff2$/m);
  });
});

describe("fansly-mirror scrub rules on the clean fixture capture", () => {
  let clean: ReturnType<typeof setup>;
  let all: string;
  let genStdout: string;
  beforeAll(() => {
    clean = setup();
    temps.splice(temps.indexOf(clean.root), 1);
    const r = clean.generate();
    genStdout = r.stdout;
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    all = filesUnder(clean.out).map((f) => `${f}\n${fs.readFileSync(path.join(clean.out, f), "latin1")}`).join("\n");
  });
  afterAll(() => fs.rmSync(clean.root, { recursive: true, force: true }));

  it("replaces the fan identity by fan1 / Fan 1 and drops its id", () => {
    for (const v of ["pebblefan", "pebble fan", "900000000000000002"]) expect(all.toLowerCase()).not.toContain(v);
    const thread = clean.page("messages/thread.html");
    expect(thread).toContain('<span class="display-name">Fan 1</span>');
    expect(thread).toContain('<span class="username">@fan1</span>');
  });

  it("names another person seen via a profile link on one page Fan N there and as a bare string on another", () => {
    expect(all).not.toMatch(/quiet ?lark/i);
    expect(clean.page("messages/index.html")).toContain('<a href="#" title="Fan 2">Fan 2</a>');
    expect(clean.page("lists/index.html")).toContain("<span>by Fan 2</span>");
  });

  it("collects people from an avatar alt and an @handle and scrubs them in unmatched elements elsewhere", () => {
    expect(all).not.toMatch(/amber wren|mossyowl/i);
    const notifications = clean.page("notifications/index.html");
    expect(notifications).toContain('<img class="user-avatar" alt="Fan 3">');
    expect(notifications).toContain("<span>@fan4</span>");
    expect(clean.page("subscriptions/index.html")).toContain("<p>Fan 3</p> <b>Fan 4</b>");
  });

  it("collects a profile link's aria-label and image alt and matches names across any whitespace", () => {
    expect(all).not.toMatch(/dusty(?:\s|&nbsp;)*finch|hazel\s*fern|velvet\s*moth/i);
    expect(clean.page("settings/account.html")).toContain('<a href="#" aria-label="Fan 7"><i class="icon"></i></a> <a href="#"><img class="thumb" alt="Fan 8"></a>');
    expect(clean.page("bookmarks/index.html")).toContain("<b>Fan 7</b> <b>Fan 8</b> <b>Your Model</b>");
  });

  const inner = (html: string, cls: string) => html.match(new RegExp(`<(\\w+) class="${cls}"[^>]*>(.*?)</\\1>`))?.[2];

  it.each([
    ["messages/thread.html", "message-text", "hi there"],
    ["messages/thread.html", "message-text", "see you at the show tonight, bring snacks", 1],
    ["profile/index.html", "feed-item-description", "Fresh set drops this weekend for everyone"],
    ["profile/index.html", "profile-about", "Moth enthusiast and night owl, DMs open"],
    ["messages/thread.html", "fan-note", "Prefers blue sets and tips on Fridays"],
    ["lists/index.html", "list-name", "Night owls VIP"],
  ])("turns the text of %s .%s into lorem of similar length", (page, cls, planted, nth = 0) => {
    expect(all).not.toContain(planted);
    const html = clean.page(page);
    const texts = [...html.matchAll(new RegExp(`<div class="${cls}">([^<]*)</div>|<span class="${cls}">([^<]*)</span>`, "g"))].map((m) => m[1] ?? m[2]);
    const v = texts[nth];
    expect(v).toMatch(/^Lorem ipsum/);
    expect(v.length).toBeGreaterThanOrEqual(planted.length / 2);
    expect(v.length).toBeLessThanOrEqual(planted.length * 2);
  });

  it.each([
    ["settings/account.html", "session-row", ["Chrome on a laptop", "198.51.100.23"]],
    ["statistics/earnings.html", "payout-method", ["Bank of Nowhere", "4421"]],
    ["statistics/earnings.html", "tax-form", ["XX123456789"]],
  ])("blanks the %s .%s field", (page, cls, planted) => {
    for (const v of planted) expect(all).not.toContain(v);
    expect(inner(clean.page(page), cls)?.replace(/<[^>]*>/g, "").trim()).toBe("");
  });

  it("names a person whose handle contains the creator's handle Fan N, not a placeholder variant", () => {
    expect(all).not.toMatch(/_vip/i);
    expect(clean.page("subscriptions/index.html")).toContain("<i>Fan 6</i>");
    expect(clean.page("settings/account.html")).toContain("<span>@fan6</span>");
  });

  it("scrubs a readable attribute by the element's text rule and fakes its numbers", () => {
    expect(all).not.toContain("running late");
    expect(clean.page("messages/thread.html")).toContain('<div class="message" title="Lorem ipsum dolor sit amet.">');
    expect(all).not.toContain("17 new");
    expect(clean.page("statistics/overview.html")).toContain('<span class="stat-delta" aria-label="12 new">+12</span>');
  });

  it("names a display-name person Fan N", () => {
    expect(all).not.toMatch(/juniper vale/i);
    expect(clean.page("statistics/earnings.html")).toContain('<span class="display-name">Fan 5</span>');
  });

  const FAKE_BUCKET = /^\$(?:0|5|12|123|1,234|12,345|123,456)(?:\.00)?$/;

  it("maps a fixture amount in text and in an attribute to a fake bucket", () => {
    expect(all).not.toMatch(/987\.65|\$45/);
    const [, title, text] = clean.page("statistics/earnings.html").match(/<span class="balance" title="Pending ([^"]*)">([^<]*)<\/span>/) ?? [];
    expect(title).toMatch(FAKE_BUCKET);
    expect(text).toMatch(FAKE_BUCKET);
  });

  it("keeps a date and a time and fakes other numbers", () => {
    const overview = clean.page("statistics/overview.html");
    expect(overview).toContain('<span class="stat-value">123 fans</span> <time>Oct 4, 2026</time> <span class="stat-time">5:06 am</span>');
  });

  it("replaces each canvas by a same-size chart placeholder and counts it in the summary", () => {
    expect(all).not.toMatch(/<canvas/);
    const div = clean.page("statistics/overview.html").match(/<div\b[^>]*\sdata-oi-chart-placeholder=""[^>]*><\/div>/)?.[0] ?? "";
    expect(div).toContain('class="stats-chart"');
    expect(div).toContain('style="width:320px;height:180px"');
    expect(genStdout).toMatch(/^  canvases replaced: 1$/m);
    expect(genStdout).toMatch(/^  entry creator\/stats\/overview: 1 shadow roots, 0 iframes$/m);
  });

  it("gives every page exactly one dark boot script, by exact text, and one overrides block", () => {
    for (const f of filesUnder(path.join(clean.out, "pages"))) {
      const html = clean.page(f);
      expect(html.split("<script").length - 1, f).toBe(1);
      expect(html.split(BOOT).length - 1, f).toBe(1);
      expect(html.split('<style id="fansly-mirror-overrides">').length - 1, f).toBe(1);
    }
  });

  it("fails --check on a second copy of the boot script", () => {
    const t = setup();
    fs.cpSync(clean.out, t.out, { recursive: true });
    fs.cpSync(clean.lib, t.lib, { recursive: true });
    const home = path.join(t.out, "pages/home/index.html");
    fs.writeFileSync(home, fs.readFileSync(home, "utf8").replace("</body>", `${BOOT}</body>`));
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^  pages\/home\/index\.html: script$/m);
  });

  it("replaces a fixture email by the placeholder email", () => {
    expect(all).not.toContain("owner.mail@example.com");
    expect(clean.page("settings/account.html")).toContain('<span class="account-email">model@example.com</span>');
  });

  it("removes text input values, textarea content and contenteditable text", () => {
    for (const v of ["half typed reply", "draft answer", "still typing"]) expect(all).not.toContain(v);
    expect(clean.page("messages/thread.html")).toContain(
      '<form class="message-input"><input type="text"> <input type="checkbox" value="keep-me" checked=""> <textarea></textarea> <div contenteditable="true"></div></form>',
    );
  });

  it("drops 6+ digit and ng-reflect attributes but keeps geometry, Angular scope attributes and their style selectors", () => {
    expect(all).not.toMatch(/4401234|ng-reflect|ng-tns/);
    const vault = clean.page("vault/index.html");
    expect(vault).toContain('<app-root _nghost-ng-c4012345678="">');
    expect(vault).toContain('<div class="card" style="color:#123456">x</div>');
    expect(vault).toContain('<div class="dec" style="width:0.1234567px">y</div>');
    expect(vault).toContain("<style>.middle-side[_ngcontent-ng-c4012345678]{padding:8px}</style>");
    expect(vault).toContain('<div class="vault-item" data-index="3" _ngcontent-ng-c4012345678=""><svg viewBox="0 0 24 24"><path d="M1234567 0L0 1234567Z"></path></svg></div>');
  });

  it("passes --check on the clean output without echoing any planted value", () => {
    const r = clean.check();
    expect(r.status).toBe(0);
    for (const v of ["pebblefan", "quietlark", "Quiet Lark", "_vip", "running late", "Amber Wren", "mossyowl", "owner.mail", "987.65", "4401234", "half typed", "Dusty Finch", "Hazel Fern"]) expect(r.stdout + r.stderr + genStdout).not.toContain(v);
  });

  it("keeps the keep-listed UI copy", () => {
    expect(clean.page("bookmarks/index.html")).toContain('<p class="empty-hint">Nothing saved here yet, check back later</p>');
    expect(clean.page("home/index.html")).toContain("<title>Your Model - Fansly</title>");
  });

  const plantIn = (t: ReturnType<typeof setup>, rel: string, html: string) => {
    const file = path.join(t.capture, "pages", rel);
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("<h1>Account</h1>", `<h1>Account</h1>${html}`));
  };

  it("fails a long message in an unmatched element, naming its element path and not its text", () => {
    const t = setup();
    plantIn(t, "settings/account.html", '<div class="chat-aside"><span>meet me later at the usual place</span></div>');
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^fansly-mirror: unreviewed text/);
    expect(r.stderr).toMatch(/^  pages\/settings\/account\.html: html\.bright-theme>body>app-root>div\.middle-side>div\.chat-aside>span$/m);
    expect(r.stderr).not.toMatch(/meet me|usual place/);
    expect(fs.existsSync(t.out)).toBe(false);
  });

  it("fails a long title in an unmatched element, naming its element path and attribute", () => {
    const t = setup();
    plantIn(t, "settings/account.html", '<span title="meet me later at the usual place">x</span>');
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^  pages\/settings\/account\.html: html\.bright-theme>body>app-root>div\.middle-side>span@title$/m);
    expect(r.stderr).not.toMatch(/meet me|usual place/);
  });

  it("fails 20+ characters in two words in an unmatched element", () => {
    const t = setup();
    plantIn(t, "settings/account.html", "<p>Supercalifragilistic expialidocious</p>");
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^  pages\/settings\/account\.html: html\.bright-theme>body>app-root>div\.middle-side>p$/m);
  });

  it("still scrubs a short planted name in an unmatched element by its people needle", () => {
    const t = setup();
    plantIn(t, "settings/account.html", "<em>Amber Wren</em>");
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("settings/account.html")).toContain("<em>Fan 3</em>");
  });

  it("names a creator-containing handle seen only via a profile link Fan N in bare text elsewhere", () => {
    const t = setup();
    const file = path.join(t.capture, "pages/settings/account.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("<span>@velvetmoth_vip</span>", '<a href="/velvetmoth_vip"></a>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("subscriptions/index.html")).toContain("<i>Fan 6</i>");
  });

  it("numbers other people the same on a second run", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const first = filesUnder(t.out).map((f) => fs.readFileSync(path.join(t.out, f), "latin1"));
    expect(t.generate().status).toBe(0);
    expect(filesUnder(t.out).map((f) => fs.readFileSync(path.join(t.out, f), "latin1"))).toEqual(first);
  });
});

describe("fansly-mirror refusals", () => {
  const refuses = (t: ReturnType<typeof setup>, reason: RegExp) => {
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^fansly-mirror: /);
    expect(r.stderr).toMatch(reason);
    return r;
  };
  const nothingWritten = (t: ReturnType<typeof setup>) => {
    expect(fs.existsSync(t.out)).toBe(false);
    expect(fs.existsSync(`${t.out}.tmp`)).toBe(false);
    expect(fs.existsSync(t.lib)).toBe(false);
  };

  it("refuses a capture whose audit did not pass", () => {
    const t = setup();
    t.setManifest((m) => (m.audit.passed = false));
    refuses(t, /audit did not pass/);
    nothingWritten(t);
  });

  it("refuses an audited but incomplete capture and keeps the previous mirror", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const before = treeHash(t);
    t.setManifest((m) => (m.complete = false));
    refuses(t, /not complete/);
    expect(treeHash(t)).toBe(before);
  });

  it("refuses a plan id that is neither captured nor skipped", () => {
    const t = setup();
    t.setPlan((p) => p.push({ id: "creator/uploads", kind: "page", url: "/creator/uploads" }));
    refuses(t, /plan id creator\/uploads is neither captured nor skipped/);
    nothingWritten(t);
  });

  it("refuses a skipped id the plan does not mark optional", () => {
    const t = setup();
    t.setPlan((p) => p.forEach((e) => delete e.optional));
    refuses(t, /skipped id creator\/coperformers\/detail is not optional/);
    nothingWritten(t);
  });

  it("refuses an entry whose file is missing", () => {
    const t = setup();
    fs.rmSync(path.join(t.capture, "pages/lists.html"));
    refuses(t, /entry lists: file missing/);
    nothingWritten(t);
  });

  it("refuses an entry on an unmapped route", () => {
    const t = setup();
    t.setManifest((m) => (m.entries.find((e: any) => e.id === "bookmarks").final_url = "https://fansly.com/explore"));
    refuses(t, /entry bookmarks: route not mapped/);
    nothingWritten(t);
  });

  it("refuses two entries landing on one page", () => {
    const t = setup();
    t.setManifest((m) => (m.entries.find((e: any) => e.id === "subscriptions").final_url = "https://fansly.com/home"));
    refuses(t, /entries home and subscriptions both map to home\//);
    nothingWritten(t);
  });

  it("refuses a capture missing a section root", () => {
    const t = setup();
    t.setManifest((m) => (m.entries = m.entries.filter((e: any) => e.id !== "subscriptions")));
    t.setPlan((p) => p.splice(p.findIndex((e) => e.id === "subscriptions"), 1));
    refuses(t, /section subscriptions has no root page/);
    nothingWritten(t);
  });

  it.each([
    ["mirror plan", (t: ReturnType<typeof setup>) => fs.writeFileSync(t.plan, "{}"), /mirror plan is not a list/],
    ["entries", (t: ReturnType<typeof setup>) => t.setManifest((m) => (m.entries = {})), /manifest entries is not a list/],
    ["skipped", (t: ReturnType<typeof setup>) => t.setManifest((m) => (m.skipped = {})), /manifest skipped is not a list/],
    ["identities", (t: ReturnType<typeof setup>) => t.setManifest((m) => (m.identities = {})), /manifest identities is not a list/],
  ])("refuses a %s that is not a list", (_name, mutate, reason) => {
    const t = setup();
    mutate(t);
    refuses(t, reason);
    nothingWritten(t);
  });

  it("refuses a manifest without a fan identity", () => {
    const t = setup();
    t.setManifest((m) => (m.identities = m.identities.filter((i: any) => i.role !== "fan")));
    const r = refuses(t, /manifest has no fan identity/);
    expect(r.stderr).not.toMatch(/pebble/i);
    nothingWritten(t);
  });

  it.each([
    ["a duplicate creator", (m: any) => m.identities.push({ ...m.identities[0] }), /manifest holds the creator role twice/],
    ["a numeric creator accountId", (m: any) => (m.identities[0].accountId = 900000000000000001), /manifest creator accountId is not a string of digits/],
    ["a numeric fan accountId", (m: any) => (m.identities[1].accountId = 900000000000000002), /manifest fan accountId is not a string of digits/],
    ["an empty fan accountId", (m: any) => (m.identities[1].accountId = ""), /manifest fan accountId is not a string of digits/],
    ["a non-digit creator accountId", (m: any) => (m.identities[0].accountId = "acct-1"), /manifest creator accountId is not a string of digits/],
  ])("refuses %s without printing an identity value", (_name, edit, reason) => {
    const t = setup();
    t.setManifest(edit);
    const r = refuses(t, reason);
    expect(r.stderr).not.toMatch(/velvet|pebble|900000000000000001|900000000000000002/i);
    nothingWritten(t);
  });

  it("refuses a creator username that no captured document holds", () => {
    const t = setup();
    t.setManifest((m) => (m.identities[0].username = "absentmoth"));
    const r = refuses(t, /creator username appears in no captured document/);
    expect(r.stderr).not.toMatch(/absentmoth|velvet/i);
    nothingWritten(t);
  });

  const STATE = "creator/trackinglinks/state-create-link";
  it.each([
    ["no opener", (e: any) => delete e.opener, /entry creator\/trackinglinks\/state-create-link: no opener/],
    ["syntax outside opener_forms", (e: any) => (e.opener = "button:hover"), /entry creator\/trackinglinks\/state-create-link: opener syntax outside opener_forms/],
    ["an opener that matches nothing", (e: any) => (e.opener = ".middle-side button.nope"), /entry creator\/trackinglinks\/state-create-link: opener matches nothing in its parent/],
  ])("refuses a State with %s", (_, edit, msg) => {
    const t = setup();
    t.setManifest((m) => edit(m.entries.find((e: any) => e.id === STATE)));
    refuses(t, msg);
    nothingWritten(t);
  });

  it("refuses a profile root with neither an avatar nor a banner tag", () => {
    const t = setup();
    const file = path.join(t.capture, "pages/profile.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace(/<div class="profile-banner".*?<\/div><div class="avatar-container">.*?<\/div>/, ""));
    refuses(t, /the profile root page has no avatar or banner tag/);
    nothingWritten(t);
  });

  it("refuses a run where no page has a tagged rail", () => {
    const t = setup();
    for (const f of filesUnder(path.join(t.capture, "pages")).filter((x) => x.endsWith(".html"))) {
      const file = path.join(t.capture, "pages", f);
      fs.writeFileSync(file, fs.readFileSync(file, "utf8").replaceAll("side-bar-wrapper left-side", "side-col"));
    }
    refuses(t, /no page has a tagged rail/);
    nothingWritten(t);
  });

  it("refuses a run where no copied stylesheet uses the dark marker", () => {
    const t = setup();
    const file = path.join(t.capture, "static/styles.css");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replaceAll(".bright-theme", ".other-theme"));
    refuses(t, /no copied or inline stylesheet uses the theme marker \.bright-theme/);
    nothingWritten(t);
  });

  it("counts the dark marker in a page's inline critical CSS", () => {
    const t = setup();
    const css = path.join(t.capture, "static/styles.css");
    fs.writeFileSync(css, fs.readFileSync(css, "utf8").replaceAll(".bright-theme", ".other-theme"));
    const page = path.join(t.capture, "pages/lists.html");
    fs.writeFileSync(page, fs.readFileSync(page, "utf8").replace("</head>", "<style>html:not(.bright-theme) body{color:#eee}</style></head>"));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("lists/index.html")).toContain("<style>html:not(.bright-theme) body{color:#eee}</style>");
  });

  it.each([
    ["latin1", Buffer.from("velvetmoth 900000000000000001", "latin1")],
    ["UTF-16BE", Buffer.from("velvetmoth", "utf16le").swap16()],
    ["UTF-16BE at an odd offset", Buffer.concat([Buffer.from([0]), Buffer.from("velvetmoth", "utf16le").swap16()])],
  ])("refuses a copied font holding an identity value in %s", (_name, payload) => {
    const t = setup();
    fs.writeFileSync(path.join(t.capture, "static/fonts/inter.woff2"), Buffer.concat([Buffer.from("wOF2"), payload]));
    const r = refuses(t, /^  static\/fixturebuild01\/[a-p]{12}\.woff2: identity$/m);
    expect(r.stderr).not.toMatch(/velvet|900000000000000001/i);
    nothingWritten(t);
  });

  it("refuses a captured page that already carries the dark marker", () => {
    const t = setup();
    const file = path.join(t.capture, "pages/lists.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace('<html lang="en" class="bright-theme">', '<html lang="en">'));
    refuses(t, /entry lists: captured dark/);
    nothingWritten(t);
  });

  it("refuses entries carrying two bundle hashes", () => {
    const t = setup();
    t.setManifest((m) => (m.entries[3].bundle_hash = "otherbuild02"));
    refuses(t, /entries carry 2 bundle hashes/);
    nothingWritten(t);
  });

  it("fails a creator username split across elements the swap cannot see", () => {
    const t = setup();
    const settings = path.join(t.capture, "pages/settings/account.html");
    fs.writeFileSync(settings, fs.readFileSync(settings, "utf8").replace("<h1>Account</h1>", "<h1>Account</h1><span>velvet<b>moth</b></span>"));
    const r = refuses(t, /pages\/settings\/account\.html: identity/);
    expect(r.stderr).not.toMatch(/velvet/i);
    nothingWritten(t);
  });

  it("refuses to start while an <out>.old from a killed swap exists", () => {
    const t = setup();
    fs.mkdirSync(`${t.out}.old`, { recursive: true });
    refuses(t, /fansly-mirror\.old exists/);
    expect(fs.existsSync(t.out)).toBe(false);
    expect(fs.existsSync(t.lib)).toBe(false);
  });

  it("fails a leaky capture after a clean run without touching the published mirror", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const before = treeHash(t);
    const settings = path.join(t.capture, "pages/settings/account.html");
    fs.writeFileSync(settings, fs.readFileSync(settings, "utf8").replace("<h1>Account</h1>", "<h1>Account</h1><span>192.0.2.10</span>"));
    const r = refuses(t, /pages\/settings\/account\.html: ipv4/);
    expect(r.stderr).not.toContain("192.0.2.10");
    expect(treeHash(t)).toBe(before);
    expect(fs.existsSync(`${t.out}.tmp`)).toBe(false);
    expect(fs.existsSync(`${t.out}.old`)).toBe(false);
    expect(fs.readdirSync(t.lib).sort()).toEqual(["fansly-mirror-build.ts", "fansly-mirror-pages.ts"]);

    expect(t.generate({ FANSLY_MIRROR_KEEP_STAGE: "1" }).status).toBe(1);
    expect(fs.existsSync(path.join(`${t.out}.tmp`, "pages/settings/account.html"))).toBe(true);
    expect(treeHash(t)).toBe(before);
  });
});

const PLANTED = path.join(FIX, "planted-leak");
const STRUCTURAL_KINDS = ["amount", "attribute", "comment", "css-content", "data-uri", "dead-node", "digit-run", "email", "entity", "fansly-host", "handle", "handler", "ipv4", "ipv6", "ng-reflect", "remote", "script", "sink"];
const PLANTED_VALUES = ["fansly.com", "example.org", "/messages", "AAAA", "leak@example.com", "192.0.2.44", "2001:db8::44", "900000000044", "leakyhandle", "987.65", "void 0", "plantedmodel", "plantedcomment", "plantedtitle", "plantedhandler", "planteddead", "plantedentity", "plantedcontent"];

describe("fansly-mirror --check", () => {
  it("fails each planted-leak file with its own kind and prints no planted value", () => {
    const t = setup();
    const r = t.check(path.join(PLANTED, "fansly-mirror"), path.join(PLANTED, "lib"));
    expect(r.status).toBe(1);
    const reported = new Map<string, string[]>();
    for (const [, file, kind] of r.stderr.matchAll(/^  pages\/home\/([\w-]+)\.html: ([\w-]+)$/gm)) reported.set(file, [...(reported.get(file) ?? []), kind]);
    const planted = fs.readdirSync(path.join(PLANTED, "fansly-mirror/pages/home")).map((f) => f.replace(/\.html$/, "")).filter((f) => f !== "index").sort();
    expect(planted).toEqual(STRUCTURAL_KINDS);
    for (const kind of planted) expect(reported.get(kind), kind).toEqual([kind]);
    expect([...reported.keys()].sort()).toEqual(STRUCTURAL_KINDS);
    for (const v of PLANTED_VALUES) expect(r.stderr).not.toContain(v);
  });

  it("fails a leak in an output path without printing the path", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    fs.writeFileSync(path.join(t.out, "pages/home/192.0.2.9.html"), "<p>x</p>");
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/an output path: ipv4/);
    expect(r.stderr).not.toContain("192.0.2.9");
  });

  it.each([
    ["an IPv4 file name under static", "static/fixturebuild01/192.0.2.9.png", /an output path: ipv4/],
    ["a digit-run file name under static", "static/fixturebuild01/900000000000000001.png", /an output path: digit-run/],
  ])("fails %s", (_name, rel, reason) => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    fs.writeFileSync(path.join(t.out, rel), "x");
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(reason);
    expect(r.stderr).not.toMatch(/192\.0\.2\.9|900000000000000001/);
  });

  it.each([
    ["the build constant", "fansly-mirror-build.ts", /fansly-mirror-build\.ts is not what the generator writes/],
    ["the pages table", "fansly-mirror-pages.ts", /fansly-mirror-pages\.ts is not what the generator writes/],
  ])("fails %s with code appended", (_name, file, reason) => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    fs.appendFileSync(path.join(t.lib, file), 'if (typeof window !== "undefined") void fetch("/api/logout", { method: "POST" });\n');
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(reason);
  });

  it("scans the build constant file", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    fs.appendFileSync(path.join(t.lib, "fansly-mirror-build.ts"), "export const x = \"192.0.2.7\";\n");
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/fansly-mirror-build\.ts: ipv4/);
  });

  it("passes a page linking every Built Fansly Manager page in the nav", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const built = FANSLY_NAV.flatMap((n) => (isGroup(n) ? n.children : [])).map((c) => c.href).filter((h) => h.startsWith("/fansly-manager/"));
    expect(built.length).toBeGreaterThan(0);
    const home = path.join(t.out, "pages/home/index.html");
    fs.writeFileSync(home, fs.readFileSync(home, "utf8").replace("</body>", `${built.map((h) => `<a href="${h}">x</a>`).join("")}</body>`));
    const r = t.check();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
  });

  it.each([
    ["generate", (t: ReturnType<typeof setup>) => ["--capture", t.capture, "--plan", t.plan, "--out", t.out, "--lib", t.lib]],
    ["--check", (t: ReturnType<typeof setup>) => ["--check", "--out", t.out, "--lib", t.lib]],
  ])("runs the self-test on %s", (_name, argv) => {
    const t = setup();
    const src = fs.readFileSync(path.join(path.dirname(SCRIPT), "fansly-mirror/markup-policy.mjs"), "utf8");
    const broken = src.replace('kinds.add("ng-reflect")', "void 0");
    expect(broken).not.toBe(src);
    const copy = path.join(t.root, "fansly-mirror.mjs");
    fs.copyFileSync(SCRIPT, copy);
    fs.cpSync(path.join(path.dirname(SCRIPT), "fansly-mirror"), path.join(t.root, "fansly-mirror"), { recursive: true });
    fs.writeFileSync(path.join(t.root, "fansly-mirror/markup-policy.mjs"), broken);
    const r = spawnSync(process.execPath, [copy, ...argv(t)], { encoding: "utf8", env: { ...process.env, NODE_PATH: path.join(__dirname, "../node_modules") } });
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^fansly-mirror: self-test: .*ng-reflect/);
    expect(fs.existsSync(t.out)).toBe(false);
  });

  it("passes a build id with a long digit run", () => {
    const t = setup();
    t.setManifest((m) => {
      m.bundle_hash = "fixture1234567890123";
      for (const e of m.entries) e.bundle_hash = m.bundle_hash;
    });
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(fs.existsSync(path.join(t.out, "static/fixture1234567890123/oi-blank.png"))).toBe(true);
    const c = t.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
  });

  it.each([
    ["a page with a non-allowed extension", (out: string) => fs.writeFileSync(path.join(out, "pages/home/x.htm"), "<p>x</p>"), /pages\/home\/x\.htm: file-type/],
    ["a NOTICE.md below the root", (out: string) => fs.writeFileSync(path.join(out, "pages/NOTICE.md"), "x"), /pages\/NOTICE\.md: file-type/],
    ["a symlinked directory", (out: string) => fs.symlinkSync(path.join(out, "pages/home"), path.join(out, "pages/linked")), /pages\/linked: special-file/],
    ["a listed page deleted", (out: string) => fs.rmSync(path.join(out, "pages/lists/index.html")), /pages\/lists\/index\.html is listed but has no file/],
    ["an unlisted page added", (out: string) => fs.writeFileSync(path.join(out, "pages/home/extra.html"), "<p>x</p>"), /pages\/home\/extra\.html: not listed/],
    ["NOTICE deleted", (out: string) => fs.rmSync(path.join(out, "NOTICE.md")), /NOTICE\.md is missing/],
    ["NOTICE edited", (out: string) => fs.appendFileSync(path.join(out, "NOTICE.md"), "192.0.2.1 leak@example.com https://fansly.com/velvetmoth 900000000000000001\n"), /NOTICE\.md is not the generated notice/],
    ["markup saved as a .png under pages", (out: string) => fs.writeFileSync(path.join(out, "pages/home/sneak.png"), "<script></script><p>192.0.2.1</p>"), /pages\/home\/sneak\.png: file-type/],
    ["markup written over oi-blank.png", (out: string) => fs.writeFileSync(path.join(out, "static/fixturebuild01/oi-blank.png"), "<script></script><p>192.0.2.1</p>"), /static\/fixturebuild01\/oi-blank\.png: file-type/],
    ["a font the assets ticket has not added", (out: string) => fs.writeFileSync(path.join(out, "static/fixturebuild01/a.woff2"), "x"), /static\/fixturebuild01\/a\.woff2: file-type/],
    ["a .old dir beside it", (out: string) => fs.mkdirSync(`${out}.old`), /fansly-mirror\.old exists beside the mirror/],
  ])("fails a clean output with %s", (_name, mutate, reason) => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    mutate(t.out);
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(reason);
    expect(r.stderr).not.toMatch(/192\.0\.2\.1|leak@example|fansly\.com|velvetmoth|900000000000000001/);
  });

  it("passes with a no-mirror line when the mirror folder is absent", () => {
    const t = setup();
    const r = t.check();
    expect(r.status).toBe(0);
    expect(r.stdout).toMatch(/no mirror in this tree/);
  });
});

const PAYLOADS: { name: string; html: string; marker: RegExp; kinds?: string[]; capture?: boolean; utf16?: boolean; plant?: string; stderr?: RegExp }[] = [
  { name: "an SMIL set retargeting href", html: '<svg><image href="/fansly-mirror/static/fixturebuild01/oi-blank.png"><set attributeName="href" to="http:evil.example/x.png"/></image></svg>', marker: /evil\.example/, kinds: ["remote", "dead-node"] },
  { name: "an escaped @import", html: '<style>@\\69mport "http:evil.example/x.css";</style>', marker: /evil\.example/, kinds: ["sink", "remote"] },
  { name: "an escaped url()", html: "<style>.a{background:u\\72l(\\2f\\2f evil.example/x.png)}</style>", marker: /evil\.example/, kinds: ["remote"] },
  { name: "a backslash protocol-relative image-set", html: '<style>.a{background:image-set("/\\\\evil.example/x.png" 1x)}</style>', marker: /evil\.example/, kinds: ["remote"] },
  { name: "a ping attribute", html: '<a href="/fansly-manager/home" ping="http:evil.example/p">x</a>', marker: /evil\.example/, kinds: ["remote"] },
  { name: "an SMIL animate with javascript:", html: '<svg><animate attributeName="href" values="javascript:alert(1)"/></svg>', marker: /alert\(1\)/, kinds: ["handler", "dead-node"] },
  { name: "a tab-split javascript: link", html: '<a href="java&#9;script:alert(1)">x</a>', marker: /alert\(1\)/, kinds: ["handler"] },
  { name: "an entity-encoded IPv4", html: "<p>192&#46;0.2.1</p>", marker: /192\.0\.2\.1/, kinds: ["ipv4"] },
  { name: "an entity-encoded email", html: "<p>leak&#x40;example.com</p>", marker: /leak@example/, kinds: ["email"] },
  { name: "an entity-encoded Fansly host", html: "<p>fansly&#46;com</p>", marker: /fansly\.com/, kinds: ["fansly-host"] },
  { name: "a named entity the serializer never writes", html: "<p>192&period;0.2.1</p>", marker: /192\.0\.2\.1/, kinds: ["entity", "ipv4"] },
  { name: "a digit run in a transform-suffixed attribute", html: '<div data-leaktransform="900000000000000001"></div>', marker: /900000000000000001/, kinds: ["digit-run"] },
  { name: "a digit run in a class token", html: '<div class="card x900000000000000001"></div>', marker: /900000000000000001/, kinds: ["digit-run"] },
  { name: "a digit run in a style declaration", html: '<div style="color:#123456;--y:900000000000000001"></div>', marker: /900000000000000001/, kinds: ["digit-run"] },
  { name: "an IPv4 in d on a div", html: '<div d="192.0.2.1"></div>', marker: /192\.0\.2\.1/, kinds: ["ipv4"] },
  { name: "an entity-encoded creator username", html: "<span>velvet&#109;oth</span>", marker: /velvetmoth/i, capture: true },
  { name: "a quote-split img onerror", html: '<img a"b src=x onerror=alert(1)>', marker: /onerror|alert\(1\)/, kinds: ["handler"] },
  { name: "a quote-split script", html: '<script a"b>alert(1)</script>', marker: /alert\(1\)/, kinds: ["script"] },
  { name: "a quote-split onload on a static img", html: '<img src="/fansly-mirror/static/fixturebuild01/oi-blank.png" alt=x" onload="alert(1)">', marker: /onload|alert\(1\)/, kinds: ["handler"] },
  { name: "a quote-split iframe", html: '<iframe a"b src="/fansly-manager/home"></iframe>', marker: /<iframe/, kinds: ["dead-node"] },
  { name: "a quote-split object", html: '<object a"b data="/fansly-manager/x"></object>', marker: /<object/, kinds: ["dead-node"] },
  { name: "a quote-split meta refresh", html: '<meta a"b http-equiv="refresh" content="0;url=/api/logout">', marker: /http-equiv|\/api\/logout/, kinds: ["dead-node"] },
  { name: "a single-quote-split protocol-relative img", html: "<img alt=x' src=\"//evil/x.png\">", marker: /\/\/evil/, kinds: ["remote"] },
  { name: "a webkit image-set to a CDP port", html: '<style>.a{cursor:-webkit-image-set("//localhost:9222/json" 1x)}</style>', marker: /9222/, kinds: ["remote"] },
  { name: "a protocol-relative image-set", html: '<style>.a{background:image-set("//evil/x.png" 1x)}</style>', marker: /\/\/evil/, kinds: ["remote"] },
  { name: "an ideographic-dot image-set", html: '<style>.a{background:image-set("//evil\u3002example/x.png" 1x)}</style>', marker: /evil/, kinds: ["remote"] },
  { name: "a dot-dot Fansly Manager link", html: '<a href="/fansly-manager/../api/x">x</a>', marker: /\/api\/x/, kinds: ["sink"] },
  { name: "a same-origin path in image-set", html: '<style>.a{background:image-set("/api/logout" 1x)}</style>', marker: /\/api\/logout/, kinds: ["sink"] },
  { name: "an img inside select the old parser drops", html: "<select><img src=x onerror=alert(1)></select>", marker: /onerror|alert\(1\)/, kinds: ["dead-node"] },
  { name: "a noscript title breakout", html: '<noscript><p title="</noscript><img src=x onerror=alert(1)>"></p></noscript>', marker: /onerror|alert\(1\)/, kinds: ["dead-node"] },
  { name: "a style inside svg", html: "<svg><style><img src=x onerror=alert(1)></style></svg>", marker: /onerror|alert\(1\)/, kinds: ["dead-node"] },
  { name: "a template", html: "<template><img src=x onerror=alert(1)></template>", marker: /onerror|alert\(1\)/, kinds: ["dead-node"] },
  { name: "a math mglyph style", html: "<math><mtext><table><mglyph><style><img src=x onerror=alert(1)></style></mglyph></table></mtext></math>", marker: /onerror|alert\(1\)/, kinds: ["dead-node"] },
  { name: "a javascript: link", html: '<a href="javascript:alert(1)">x</a>', marker: /alert\(1\)/, kinds: ["handler"] },
  { name: "a formaction", html: '<form><button formaction="//evil/x">x</button></form>', marker: /\/\/evil/, kinds: ["remote"] },
  { name: "a stylesheet link", html: '<link rel="stylesheet" href="//evil/x.css">', marker: /\/\/evil/, kinds: ["dead-node"] },
  { name: "a base", html: '<base href="//evil/">', marker: /\/\/evil/, kinds: ["dead-node"] },
  { name: "a remote url() in a style attribute", html: '<div style="background:url(//evil/x.png)"></div>', marker: /\/\/evil/, kinds: ["remote"] },
  { name: "a remote svg image", html: '<svg><image href="//evil/x.png"></image></svg>', marker: /\/\/evil/, kinds: ["remote"] },
  { name: "a remote svg use", html: '<svg><use href="//evil/x.svg#a"></use></svg>', marker: /\/\/evil/, kinds: ["remote"] },
  { name: "a remote fill url()", html: '<svg><rect fill="url(//evil/x.svg#a)"></rect></svg>', marker: /\/\/evil/, kinds: ["remote"] },
  { name: "a srcset", html: '<img src="/fansly-mirror/static/fixturebuild01/oi-blank.png" srcset="//evil/x.png 1x">', marker: /\/\/evil/, kinds: ["remote"] },
  { name: "an SVG anchor", html: '<svg><a href="//evil/x"><rect></rect></a></svg>', marker: /\/\/evil/, kinds: ["dead-node"] },
  { name: "a schemeless http: url()", html: "<style>.a{background:url(http:evil.example/x.png)}</style>", marker: /evil\.example/, kinds: ["remote"] },
  { name: "a data: url()", html: "<style>.a{background:url(data:image/png;base64,AAAA)}</style>", marker: /AAAA/, kinds: ["data-uri"] },
  { name: "a dot-dot relative path in image-set", html: '<style>.a{background:image-set("x/../../../../api/logout" 1x)}</style>', marker: /api\/logout/, kinds: ["sink"] },
  { name: "a backslash path in image-set", html: '<style>.a{background:image-set("\\\\api/logout" 1x)}</style>', marker: /api\/logout/, kinds: ["sink"] },
  { name: "a UTF-16LE page with a BOM", html: "<img src=x onerror=alert(1)>", marker: /o\0?n\0?e\0?r\0?r\0?o\0?r/, kinds: ["encoding"], utf16: true },
  { name: "a non-UTF-8 meta charset", html: '<meta charset="iso-2022-jp">', marker: /iso-2022-jp/i, kinds: ["encoding"] },
  { name: "an escaped IPv4 in content", html: '<style>.a::after{content:"192\\2e 0\\2e 2\\2e 1"}</style>', marker: /192\\2e|192\.0\.2\.1/, kinds: ["css-content", "ipv4"] },
  { name: "an escaped email in content", html: '<style>.a::after{content:"leak\\40 example.com"}</style>', marker: /leak\\40|leak@example/, kinds: ["css-content", "email"] },
  { name: "an escaped creator username in content", html: '<style>.a::after{content:"velvet\\6d oth"}</style>', marker: /velvet/i, kinds: ["css-content"] },
  { name: "a z-index lookalike in content", html: '<style>.a::after{content:"z-index:900000000000000001"}</style>', marker: /900000000000000001/, kinds: ["css-content", "digit-run"] },
  { name: "an unterminated CSS block", html: "<style>.a{color:red</style>", marker: /color:red/, kinds: ["sink"] },
  { name: "an IPv4 split across elements", html: "<p>192.0.<b>2.1</b></p>", marker: /192\.0\.<b>2\.1/, kinds: ["ipv4"] },
  { name: "an img into a planted dot-dot static dir", html: '<img src="/fansly-mirror/static/fixturebuild01/%2e%2e/%2e%2e/%2e%2e/api/logout#/x.css">', marker: /api\/logout/, kinds: ["sink"], plant: "%2e%2e/%2e%2e/%2e%2e/api/logout#/x.css", stderr: /^  an output path: path-name$/m },
  { name: "a url() into a planted query static dir", html: '<div style="background-image:url(/fansly-mirror/static/fixturebuild01/%2e%2e/%2e%2e/%2e%2e/api/me?x=/y.css)">x</div>', marker: /api\/me/, kinds: ["sink"], plant: "%2e%2e/%2e%2e/%2e%2e/api/me?x=/y.css", stderr: /^  an output path: path-name$/m },
  { name: "a multi-string content", html: '<style>.zz::after{content:"19" "8." "51" ".1" "00" ".7"}</style><p class="zz"></p>', marker: /"19" "8\."/, kinds: ["css-content"] },
  { name: "counter() in content", html: '<style>.zy{counter-reset:a 198 b 51 c 100 d 7}.zy::after{content:counter(a) "." counter(b) "." counter(c) "." counter(d)}</style><p class="zy"></p>', marker: /content:counter/, kinds: ["css-content"] },
  { name: "attr() in content", html: '<style>.za::after{content:attr(data-x)}</style><p class="za" data-x="x"></p>', marker: /content:attr/, kinds: ["css-content"] },
  { name: "a zero-width space inside an IPv4", html: "<p>198.51\u200b.100.7</p>", marker: /198\.51/, kinds: ["ipv4"] },
];

const RENDER_CHECK = [
  { name: "an IPv4 split by a hidden span", html: '<p>198.51<span hidden="">x</span>.100.7</p>', marker: /198\.51/ },
  { name: "a creator username split by a hidden span", html: "<p>velvet<span hidden>x</span>moth</p>", marker: /velvet/i },
];

const writePage = (file: string, html: string, utf16?: boolean) => fs.writeFileSync(file, utf16 ? Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from(html, "utf16le")]) : html);

describe("fansly-mirror payloads from every review round", () => {
  let clean: ReturnType<typeof setup>;
  beforeAll(() => {
    clean = setup();
    temps.splice(temps.indexOf(clean.root), 1);
    expect(clean.generate().status).toBe(0);
  });
  afterAll(() => fs.rmSync(clean.root, { recursive: true, force: true }));

  it.concurrent.each(PAYLOADS)("$name is absent from the generated mirror or fails the generator with a kind", async ({ html, marker, utf16 }) => {
    const t = setup(false);
    try {
      const settings = path.join(t.capture, "pages/settings/account.html");
      writePage(settings, fs.readFileSync(settings, "utf8").replace("<h1>Account</h1>", `<h1>Account</h1>${html}`), utf16);
      const r = await t.generateAsync();
      if (r.status === 0) {
        for (const f of filesUnder(t.out)) expect(fs.readFileSync(path.join(t.out, f), "latin1"), f).not.toMatch(marker);
        expect((await t.checkAsync()).status).toBe(0);
      } else {
        expect(r.status).toBe(1);
        expect(r.stderr).toMatch(/^  pages\/settings\/account\.html: [\w-]+$/m);
        expect(r.stderr).not.toMatch(marker);
        expect(fs.existsSync(t.out)).toBe(false);
      }
    } finally {
      fs.rmSync(t.root, { recursive: true, force: true });
    }
  });

  it.skip.each(RENDER_CHECK)("render-check (ticket 19): $name is absent from the generated mirror or fails the generator", ({ html, marker }) => {
    const t = setup();
    const settings = path.join(t.capture, "pages/settings/account.html");
    writePage(settings, fs.readFileSync(settings, "utf8").replace("<h1>Account</h1>", `<h1>Account</h1>${html}`));
    const r = t.generate();
    if (r.status === 0) for (const f of filesUnder(t.out)) expect(fs.readFileSync(path.join(t.out, f), "latin1"), f).not.toMatch(marker);
    else expect(r.stderr).not.toMatch(marker);
  });

  it("keeps a Private Use Area icon-font content string", () => {
    const t = setup();
    const settings = path.join(t.capture, "pages/settings/account.html");
    writePage(settings, fs.readFileSync(settings, "utf8").replace("<h1>Account</h1>", '<h1>Account</h1><style>.i::before{content:"\\e900"}</style>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("settings/account.html")).toContain('<style>.i::before{content:"\\e900"}</style>');
    expect(t.check().status).toBe(0);
  });

  it.concurrent.each(PAYLOADS.filter((p) => !p.capture))("$name planted in a clean output fails --check with its kinds", async ({ html, marker, kinds, utf16, plant, stderr }) => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "fansly-planted-"));
    try {
      const out = path.join(root, "out", "fansly-mirror");
      const lib = path.join(root, "lib");
      fs.cpSync(clean.out, out, { recursive: true });
      fs.cpSync(clean.lib, lib, { recursive: true });
      if (plant) {
        const file = path.join(out, "static/fixturebuild01", plant);
        fs.mkdirSync(path.dirname(file), { recursive: true });
        fs.writeFileSync(file, "");
      }
      const home = path.join(out, "pages/home/index.html");
      writePage(home, fs.readFileSync(home, "utf8").replace("</body>", `${html}</body>`), utf16);
      const r = await runner.runAsync(["--check", "--out", out, "--lib", lib]);
      expect(r.status).toBe(1);
      for (const k of kinds ?? []) expect(r.stderr).toMatch(new RegExp(`^  pages/home/index\\.html: ${k}$`, "m"));
      if (stderr) expect(r.stderr).toMatch(stderr);
      expect(r.stderr).not.toMatch(marker);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  });
});

describe("fansly-mirror false-positive fixes on the real capture", () => {
  let clean: ReturnType<typeof setup>;
  beforeAll(() => {
    clean = setup();
    temps.splice(temps.indexOf(clean.root), 1);
    expect(clean.generate().status).toBe(0);
  });
  afterAll(() => fs.rmSync(clean.root, { recursive: true, force: true }));

  const withPlant = (html: string) => {
    const t = setup();
    const file = path.join(t.capture, "pages/settings/account.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("<h1>Account</h1>", `<h1>Account</h1>${html}`));
    return { t, r: t.generate() };
  };
  const generated = (html: string) => {
    const { t, r } = withPlant(html);
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    return t.page("settings/account.html");
  };
  const unreviewed = (html: string, where: string) => {
    const { r } = withPlant(html);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^fansly-mirror: unreviewed text/);
    expect(r.stderr).toContain(`\n  pages/settings/account.html: html.bright-theme>body>app-root>div.middle-side>${where}`);
  };
  const checkPlanted = (html: string) => {
    const t = setup();
    fs.cpSync(clean.out, t.out, { recursive: true });
    fs.cpSync(clean.lib, t.lib, { recursive: true });
    const home = path.join(t.out, "pages/home/index.html");
    fs.writeFileSync(home, fs.readFileSync(home, "utf8").replace("</body>", `${html}</body>`));
    return t.check();
  };
  const checkPasses = (html: string) => {
    const r = checkPlanted(html);
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
  };
  const checkFails = (html: string, kind: string) => {
    const r = checkPlanted(html);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(new RegExp(`^  pages/home/index\\.html: ${kind}$`, "m"));
  };
  const addEntry = (t: ReturnType<typeof setup>, id: string, url: string, finalUrl = url, kind = "page", extra: Record<string, unknown> = {}) => {
    const file = `pages/${id.replaceAll("/", "_")}.html`;
    fs.copyFileSync(path.join(t.capture, kind === "page" ? "pages/lists.html" : "pages/creator/trackinglinks/state-create-link.html"), path.join(t.capture, file));
    t.setManifest((m) => m.entries.push({ ...m.entries.find((e: any) => e.id === "lists"), id, kind, url, final_url: finalUrl, file, ...extra }));
    t.setPlan((p) => p.push({ id, kind, url: new URL(url).pathname, ...extra }));
  };

  const PLANTED_163 = ["casey", "163.com"].join("@");

  it.each([
    '<span class="casey%40example.org">Settings</span>',
    '<span data-capture="Casey Lane">Settings</span>',
    `<span title="${PLANTED_163}">Settings</span>`,
    '<span title="casey&amp;commat;example.org">Settings</span>',
  ])("removes planted identity values from %s", (html) => {
    expect(generated(html)).not.toMatch(/casey|data-capture/i);
  });

  it.each(["casey%40example.org", "casey%26commat%3Bexample.org", PLANTED_163])(
    "rejects a planted email %s in the published tree",
    (email) => checkFails(`<span class="${email}">Settings</span>`, "email"),
  );

  it.each([
    ['<svg data-prefix="fal"></svg>', 'data-prefix="fal"'],
    ['<svg data-icon="user"></svg>', 'data-icon="user"'],
    ['<div data-dropdown-value="xDD"></div>', 'data-dropdown-value="xDD"'],
    ['<div data-menu-item="wallet-balance"></div>', 'data-menu-item="wallet-balance"'],
  ])("keeps committed mirror UI attributes in %s", (html, attr) => {
    checkPasses(html);
    expect(generated(html)).toContain(attr);
  });

  it.each([
    '<div data-prefix="fal"></div>',
    '<svg data-prefix="custom"></svg>',
    '<div data-icon="user"></div>',
    '<svg data-icon="wrong icon"></svg>',
    '<div data-beasties-container=""></div>',
    '<span data-dropdown-value="xDD"></span>',
    '<div data-dropdown-value="other"></div>',
    '<div data-menu-item="wallet balance"></div>',
    '<div data-index="100000"></div>',
  ])("rejects an out-of-policy UI attribute in %s", (html) => checkFails(html, "attribute"));

  it.each([
    ["eyJhbGciOiJIUzI1NiJ9", "eyJzdWIiOiJleGFtcGxlIn0", "signature"].join("."),
    "Authorization-Bearer synthetic_secret",
    "ae68b54c7cff15ce206b89122dbabb01f",
    "c3ludGhldGljLWNyZWRlbnRpYWwtZm9yLXRlc3Rz",
  ])("scrubs and rejects synthetic credential %s", (token) => {
    const attr = `<span class="${token}">Settings</span>`;
    const text = `<span>${token}</span>`;
    checkFails(attr, "credential");
    checkFails(text, "credential");
    expect(generated(attr + text)).not.toContain(token);
  });

  it("accepts the committed mirror container marker", () => {
    const t = setup();
    fs.cpSync(clean.out, t.out, { recursive: true });
    fs.cpSync(clean.lib, t.lib, { recursive: true });
    const home = path.join(t.out, "pages/home/index.html");
    fs.writeFileSync(home, fs.readFileSync(home, "utf8").replace("<html", '<html data-beasties-container=""'));
    expect(t.check().status).toBe(0);
  });

  it("accepts a standalone placeholder email with trailing whitespace", () => {
    checkPasses("<p><b>Contact</b><span>model@example.com </span></p>");
  });

  it("still rejects an email split across elements", () => {
    checkFails("<p><b>casey</b><span>@163.com</span></p>", "email");
  });

  it("refuses an unreviewed short display name", () => {
    unreviewed("<span>Casey Lane</span>", "span");
  });

  const NG_KEYFRAMES = "_ngcontent-ng-c4012345678_fade";
  it("exempts an Angular-scoped keyframe name inside a declaration, not only in a selector", () => {
    const css = `<style>.x{animation:${NG_KEYFRAMES} 1s}@keyframes ${NG_KEYFRAMES}{to{opacity:0}}</style>`;
    expect(generated(css)).toContain(css);
    checkPasses(css);
  });

  it("still fails a real digit run beside the Angular name in that declaration", () => {
    checkFails(`<style>.x{animation:${NG_KEYFRAMES} 900000000000000001ms}</style>`, "digit-run");
  });

  it.each([
    ["an id fused into the Angular name", "<style>.x{animation:_ngcontent-ng-c900345678901234567 1s}</style>", "digit-run"],
    ["an id fused after the Angular prefix", "<style>.x{animation:_ngcontent-ng-c4012345678_412345678901 1s}</style>", "digit-run"],
    ["an attribute name with an id fused into the Angular name", '<div _ngcontent-ng-c900345678901234567="">x</div>', "attribute"],
  ])("still fails %s", (_name, html, kind) => checkFails(html, kind));

  it("keeps the literal UI word username as text and as a handle hint, not a person", () => {
    const html = '<span class="username">username</span> <span>@username</span>';
    expect(generated(html)).toContain(html);
    expect(clean.page("profile/index.html")).toContain('<span class="username">@yourmodel</span>');
    checkPasses("<p>@username</p>");
  });

  it("still fails an @handle the swap does not know", () => {
    checkFails("<p>@realhandle</p>", "handle");
  });

  it("falls back to the username for an empty creator displayName and writes @yourmodel", () => {
    const t = setup();
    t.setManifest((m) => (m.identities[0].displayName = ""));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain('<span class="username">@yourmodel</span>');
    expect(home).not.toContain("@Your Model");
  });

  it("refuses a creator identity with a displayName but no username", () => {
    const t = setup();
    t.setManifest((m) => delete m.identities[0].username);
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/manifest has no creator identity/);
    expect(r.stderr).not.toMatch(/velvet/i);
  });

  it("fakes an amount and a digit run split across text nodes into shapes the guard accepts", () => {
    const page = generated("<p>x <span>$</span><span>9</span><span>.</span><span>87</span> <span>$</span><span>45</span> #987654321098</p>");
    expect(page).toContain("<p>x <span>$</span><span>1</span><span>.</span><span>12</span> <span>$</span><span>12</span> #123456789012</p>");
  });

  it.each([
    ["$1.12 split across nodes", "<p>x <span>$</span><span>1</span><span>.</span><span>12</span></p>"],
    ["$12 split across nodes", "<p>x <span>$</span><span>12</span></p>"],
    ["a fake 12-digit run split across nodes", "<p>x <span>#</span><span>1234</span><span>56789012</span></p>"],
    ["every fake money bucket", "<p>$0 $0.00 $5 $5.00 $12 $123.00 $1,234 $12,345.00 $123,456</p>"],
  ])("--check accepts %s", (_name, html) => checkPasses(html));

  it.each([
    ["$1.13 split across nodes", "<p>x <span>$</span><span>1</span><span>.</span><span>13</span></p>", "amount"],
    ["$2.12 split across nodes", "<p>x <span>$</span><span>2</span><span>.</span><span>12</span></p>", "amount"],
    ["a 12-digit run that is not a fake prefix", "<p>x <span>#</span><span>2234</span><span>56789012</span></p>", "digit-run"],
    ["fake-prefix digits with three cent digits", "<p>x <span>$</span><span>1</span><span>.</span><span>123</span></p>", "amount"],
  ])("--check still fails %s", (_name, html, kind) => checkFails(html, kind));

  it("accepts a label fused to the placeholder email in joined text", () => {
    expect(generated("<p><label>Contact</label><span>owner.mail@example.com</span></p>")).toContain("<p><label>Contact</label><span>model@example.com</span></p>");
    checkPasses("<p><label>Contact</label><span>model@example.com</span></p>");
  });

  it("still fails a real address fused in front of the placeholder email", () => {
    checkFails("<p>a@" + "gmail.com" + "model@" + "example.com</p>", "email");
  });

  it("blanks the ref to an SVG carrying a DOCTYPE entity and still copies a plain SVG", () => {
    const t = setup();
    fs.writeFileSync(path.join(t.capture, "static/icons/ent.svg"), '<!DOCTYPE svg [<!ENTITY e "x">]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 2"><path d="M0 0h1v1z"/></svg>');
    t.setManifest((m) => m.assets.push({ url: "https://assets.fansly.com/icons/ent.svg", file: "static/icons/ent.svg" }));
    const file = path.join(t.capture, "pages/profile.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("</body>", '<img class="ent" src="https://assets.fansly.com/icons/ent.svg" alt=""></body>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const profile = t.page("profile/index.html");
    expect(profile).toContain('<img class="ent" src="/fansly-mirror/static/fixturebuild01/oi-blank.png" alt="">');
    expect(r.stdout).toMatch(/^  blanked asset ref \(unusable\) in pages\/profile\/index\.html: \/icons\/ent\.svg$/m);
    const { svg } = assetsIn(path.join(t.out, "static/fixturebuild01"));
    expect(svg).toHaveLength(1);
    expect(profile).toContain(`<img class="logo-mark" src="/fansly-mirror/static/fixturebuild01/${svg[0]}" alt="">`);
  });

  const STREAM = (host: string, inner = "") =>
    `<${host}>${inner ? `<${inner}>` : ""}<div class="flex-col"><div class="bold">Go live from your browser in a few clicks</div></div>${inner ? `</${inner}>` : ""}</${host}>`;

  it.each([
    ["under its reviewed host", STREAM("app-creator-dashboard-streaming-route")],
    ["under its reviewed host nested in another host", `<app-list><div class="wrap">${STREAM("app-creator-dashboard-streaming-route")}</div></app-list>`],
    ["in a reviewed option", '<app-consent-co-performer-route><div class="cp-detail"><div class="input-container"><div class="input-content"><div class="material-input"><select class="form-select notranslate ng-untouched ng-pristine ng-valid"><option>Choose a co-performer from the list below</option></select></div></div></div></div></app-consent-co-performer-route>'],
    ["in the date picker headline", '<app-date-picker class="active-modal"><div class="modal v2 date-picker-modal"><div class="modal-body"><div class="date-picker-headline"><span>Thursday, Oct 29, 2026</span></div></div></div></app-date-picker>'],
    ["as calendar day numbers", '<div class="xdp-grid"><button type="button" class="xdp-day other"> 28 </button><button type="button" class="xdp-day"> 7 </button></div>'],
    ["in a reviewed attribute tail", '<div class="row-aside"><div class="row-time" title="Sent three days ago from mobile">x</div></div>'],
  ])("keeps long UI text %s", (_name, html) => {
    expect(generated(html)).toContain(html);
  });

  it("fakes a calendar cell that is not a day number and a day number outside a calendar cell", () => {
    const page = generated('<button type="button" class="xdp-day"> 45 </button><span class="other-day"> 28 </span>');
    expect(page).toContain('<button type="button" class="xdp-day"> 12 </button><span class="other-day"> 12 </span>');
  });

  const nest = (tail: string, text: string) =>
    tail.split(">").reduceRight((inner, seg) => {
      const [tag, ...cls] = seg.split(".");
      return `<${tag}${cls.length ? ` class="${cls.join(" ")}"` : ""}>${inner}</${tag}>`;
    }, text);
  it.each([
    "app-account-subscription-plans>div.margin-top-1>div.subscription-plans>div.flex-col.flex-wrap>div.limited-offer>div.offer-title.flex-row.flex-align-center.flex-wrap>span.margin-right-text.eclipse",
    "app-list-route>div.flex-row.border-bottom-1.padding-bottom-2.padding-left-text.padding-right-text>div.bold.flex-1",
    "app-list>div.flex-row.list.flex-align-center>div.flex-col.flex-1>div.bold",
    "app-profile-route>div.page-content>div.profile-wrapper>div.profile-content-wrapper>div.profile-description-text>span",
    "app-subscription-plans-route>div.fansly-settings-card>div.fansly-settings-row.tier-row>div.fansly-settings-body>div.flex-row>div.subscription-promotion.flex-1>div.flex-col.flex-wrap>div.limited-offer>div.offer-title.flex-row.flex-align-center.flex-wrap>span.margin-right-text.eclipse",
    "app-subscription-plans-route>div.fansly-settings-card>div.fansly-settings-row>div.fansly-settings-body>div.fansly-settings-label>span",
    "app-subscription-plans-route>div.fansly-settings-card>div.fansly-settings-row>div.fansly-settings-body>div.fansly-settings-text.notranslate",
  ])("turns long text under the reviewed lorem path %s into lorem", (tail) => {
    const page = generated(nest(tail, "Close friends from the summer tour"));
    expect(page).toContain(nest(tail, "Lorem ipsum dolor sit amet."));
    expect(page).not.toContain("summer tour");
  });

  it.each([
    ["app-list-route>div.flex-row.border-bottom-1.padding-bottom-2.padding-left-text.padding-right-text>div.bold.flex-1", "Muted Accounts"],
    ["app-list>div.flex-row.list.flex-align-center>div.flex-col.flex-1>div.bold", "Muted Accounts"],
    ["app-media-vault>div.vault-albums-container>div.vault-albums>div.vault-album.fansly-album-card>div.vault-album-footer.xd-drag-ignore>div.fansly-album-card-title", "Posts"],
    ["app-account-subscription-plans>div.margin-top-1>div.subscription-plans>div.flex-col.flex-wrap>div.limited-offer>div.promo-description.margin-bottom-1", ""],
  ])("turns short user text under %s into lorem but keeps Fansly's own name", (tail, builtIn) => {
    const page = generated(`${nest(tail, "zz-summer-tmp")}${builtIn && nest(tail, builtIn)}`);
    expect(page).toContain(nest(tail, "Lorem ipsum"));
    if (builtIn) expect(page).toContain(nest(tail, builtIn));
    expect(page).not.toContain("zz-summer-tmp");
  });

  it.each([
    ["the same tail under another host", STREAM("app-other-route"), "app-other-route>div.flex-col>div.bold"],
    ["a reviewed host whose nearest host is another", STREAM("app-creator-dashboard-streaming-route", "app-x"), "app-creator-dashboard-streaming-route>app-x>div.flex-col>div.bold"],
    ["an option under an unreviewed select", '<select class="form-select"><option>Choose a co-performer from the list below</option></select>', "select.form-select>option"],
    ["an element inside xd-localization-string", "<xd-localization-string><div>Your next payout is scheduled for later this week</div></xd-localization-string>", "xd-localization-string>div"],
    ["a reviewed attribute name under another parent", '<div class="row-other"><div class="row-time" title="Sent three days ago from mobile">x</div></div>', "div.row-other>div.row-time@title"],
  ])("refuses long text in %s as unreviewed", (_name, html, where) => unreviewed(html, where));

  it("keeps xd-localization-string copy but swaps an interpolated handle", () => {
    const page = generated("<xd-localization-string>Tipped you on a post, said @sablewisp thanks</xd-localization-string>");
    expect(page).toMatch(/<xd-localization-string>Tipped you on a post, said @fan\d+ thanks<\/xd-localization-string>/);
    expect(page).not.toContain("sablewisp");
  });

  it("names a display name inside xd-localization-string Fan N", () => {
    const page = generated('<span class="display-name"><xd-localization-string>Jane Roe</xd-localization-string></span>');
    expect(page).toMatch(/<span class="display-name"><xd-localization-string>Fan \d+<\/xd-localization-string><\/span>/);
    expect(page).not.toContain("Jane Roe");
  });

  it("turns a message inside xd-localization-string into lorem", () => {
    const page = generated('<div class="message"><xd-localization-string>See you at the show tonight, love</xd-localization-string></div>');
    expect(page).toContain('<div class="message"><xd-localization-string>Lorem ipsum dolor sit amet.</xd-localization-string></div>');
    expect(page).not.toContain("show tonight");
  });

  it("keeps font-name and icon custom properties and cuts fetched-looking ones", () => {
    const kept = '.k1{--v2-font-family-ui:"Open Sans", sans-serif}.k2{--fa-family-classic:"Font Awesome 6 Pro"}.k3{--fa:"\\f00d"}';
    const cut = '.c1{--x-family:"https://e.example/a.woff2"}.c2{--x-family:"a/b"}.c3{--x-family:"font.woff2"}.c4{--bg:"https://e.example/x.png"}.c5{--x-family:"a:b"}.c6{--x-family:"a\\\\b"}';
    const page = generated(`<style>${kept}${cut}</style>`);
    expect(page).toContain(`<style>${kept}.c1{}.c2{}.c3{}.c4{}.c5{}.c6{}</style>`);
  });

  it("drops a NOT_CAPTURED entry on a placeholder path or another page's landing, with its State, and says so", () => {
    const t = setup();
    addEntry(t, "lists/list", "https://fansly.com/lists/%7BlistId%7D");
    addEntry(t, "lists/list/state-edit", "https://fansly.com/lists/%7BlistId%7D", undefined, "state", { parent: "lists/list", opener: "button" });
    addEntry(t, "creator/followers", "https://fansly.com/creator/followers", "https://fansly.com/creator");
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).toEqual(PAGES);
    expect(r.stdout).toMatch(/^  not captured, dropped: lists\/list \(the rig fills only \{username\}, not a list id\)$/m);
    expect(r.stdout).toMatch(/^  not captured, dropped: creator\/followers \(Fansly redirects it to \/creator\)$/m);
    expect(r.stdout).toMatch(/^  not captured, dropped: lists\/list\/state-edit \(a State of lists\/list\)$/m);
  });

  it.each([
    ["a placeholder path", "lists/other", "https://fansly.com/lists/%7BlistId%7D", undefined, "entry lists/other: route not mapped"],
    ["another captured page's landing", "creator/fans", "https://fansly.com/creator/fans", "https://fansly.com/creator", "entries creator and creator/fans both map to creator/"],
    ["the subscriptions root redirected home", "subscriptions", null, "https://fansly.com/home", "entries home and subscriptions both map to home/"],
    ["its own page while listed in NOT_CAPTURED", "lists/list", "https://fansly.com/lists/123456789012345", undefined, "entry lists/list is in NOT_CAPTURED but lands on its own page"],
  ])("refuses an entry that lands on %s", (_name, id, url, finalUrl, msg) => {
    const t = setup();
    if (url) addEntry(t, id, url, finalUrl);
    else t.setManifest((m) => (m.entries.find((e: any) => e.id === id).final_url = finalUrl));
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toContain(`fansly-mirror: ${msg}`);
    expect(fs.existsSync(t.out)).toBe(false);
  });

  const STATE = "creator/trackinglinks/state-create-link";
  const withOpener = (opener: string) => {
    const t = setup();
    t.setManifest((m) => (m.entries.find((e: any) => e.id === STATE).opener = opener));
    return { t, r: t.generate() };
  };

  it.each(["div.a:nth-child(2) > button", "li:has(> span.x)", "div:has(button.y) span"])("accepts the opener form %s", (opener) => {
    const { r } = withOpener(opener);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(new RegExp(`entry ${STATE}: opener matches nothing in its parent`));
  });

  it.each(["button:hover", "a ~ b", ":has(:has(x))"])("rejects the opener form %s", (opener) => {
    const { r } = withOpener(opener);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(new RegExp(`entry ${STATE}: opener syntax outside opener_forms`));
  });

  it.each(["div:has(> button.create-link) button", "div.middle-side:nth-child(2) > button.create-link"])("resolves the opener %s in jsdom and wires it", (opener) => {
    const { t, r } = withOpener(opener);
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("tracking-links/index.html")).toContain('<button class="btn create-link"><a class="oi-state-link" href="/fansly-manager/tracking-links/state-create-link" target="_top" aria-label="Open"></a>Create link</button>');
  });

  it("routes the four reviewed /lists subpaths and leaves an unknown one unmapped", () => {
    const t = setup();
    const subs = { blocked_accounts: "blocked", muted_accounts: "muted", vip_accounts: "vip", dm_permission_bypass: "dm-allow" };
    for (const from of Object.keys(subs)) addEntry(t, `lists/${from}`, `https://fansly.com/lists/${from}`);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    for (const to of Object.values(subs)) expect(fs.existsSync(path.join(t.out, `pages/lists/${to}.html`)), to).toBe(true);
    const u = setup();
    addEntry(u, "lists/foo", "https://fansly.com/lists/foo");
    const bad = u.generate();
    expect(bad.status).toBe(1);
    expect(bad.stderr).toMatch(/entry lists\/foo: route not mapped/);
  });
});

describe("fansly-mirror States on Fansly's own modal and dropdown markup", () => {
  const CREATE = "creator/trackinglinks/state-create-link";
  const MORE = '<div class="more-dropdown"><div class="navigation-icon">More</div><div class="dropdown-list"><div class="dropdown-item item-edit">Edit</div></div></div>';
  const OPEN_MORE = MORE.replace('"dropdown-list"', '"dropdown-list open"');
  const MODAL = '<div class="xdModal back-drop"><div class="modal-content"><div class="modal-body"><h2>Edit</h2><button class="btn v2 text creator-modal-close">Close</button></div></div></div>';
  const parentWith = (t: ReturnType<typeof setup>, html: string) => {
    const file = path.join(t.capture, "pages/creator/trackinglinks.html");
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("Create link</button>", `Create link</button>${html}`));
  };
  const addState = (t: ReturnType<typeof setup>, name: string, opener: string, middle: string, tail = "") => {
    const id = `creator/trackinglinks/state-${name}`;
    const file = `pages/creator/trackinglinks/state-${name}.html`;
    const parent = fs.readFileSync(path.join(t.capture, "pages/creator/trackinglinks.html"), "utf8");
    fs.writeFileSync(path.join(t.capture, file), parent.replace(/Create link<\/button>.*?<\/div><\/app-root>/, `Create link</button>${middle}</div></app-root>${tail}`));
    t.setManifest((m) => m.entries.push({ ...m.entries.find((e: any) => e.id === CREATE), id, state: name, file, opener }));
    t.setPlan((p) => p.push({ id, kind: "state", url: "/creator/trackinglinks", parent: "creator/trackinglinks", opener }));
  };
  const generated = (t: ReturnType<typeof setup>) => {
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
  };

  it("hosts the backdrop link in Fansly's xdModal back-drop, under the modal, and keeps the modal's close button wired", () => {
    const t = setup();
    parentWith(t, MORE);
    addState(t, "item-edit", "div.dropdown-item.item-edit", MORE, MODAL);
    generated(t);
    const state = t.page("tracking-links/state-item-edit.html");
    expect(state).toContain('<div class="xdModal back-drop"><a class="oi-state-backdrop" href="/fansly-manager/tracking-links" target="_top" aria-label="Close"></a><div class="modal-content">');
    expect(state).toContain('<button class="btn v2 text creator-modal-close"><a class="oi-state-link" href="/fansly-manager/tracking-links" target="_top" aria-label="Close"></a>Close</button>');
    expect(state).not.toMatch(/<body><a class="oi-state-backdrop"/);
    expect(state).toContain(".back-drop:has(> .oi-state-backdrop){isolation:isolate}.back-drop > .oi-state-backdrop{z-index:-1}");
  });

  const EDIT_PROFILE = '<div class="xdModal back-drop"><div class="modal-content"><div class="modal-header"><div class="modal-header-title">Edit profile</div><i class="fa-fw fal fa-xmark blue-1-hover-only pointer hover-effect"></i></div><div class="modal-body"><div class="btn upgrade">Upgrade</div><div class="btn large solid-blue">Create Album</div></div><div class="modal-footer"><div class="btn large">Cancel</div><div class="btn solid-blue save-changes large">Save</div><div class="btn solid-blue">Create Album</div><div class="btn details">Details</div><div class="btn v2 text">Dismiss</div></div></div></div>';
  const CLOSE_LINK = '<a class="oi-state-link" href="/fansly-manager/tracking-links" target="_top" aria-label="Close"></a>';
  it.each([
    ["a div.btn Cancel", `<div class="btn large">${CLOSE_LINK}Cancel</div>`],
    ["a div.btn Save", `<div class="btn solid-blue save-changes large">${CLOSE_LINK}Save</div>`],
    ["an icon-only i.fa-xmark", `<i class="fa-fw fal fa-xmark blue-1-hover-only pointer hover-effect">${CLOSE_LINK}</i>`],
    ["leaves a Create Album control in the body alone", '<div class="btn large solid-blue">Create Album</div>'],
    ["a Create Album commit in the footer", `<div class="btn solid-blue">${CLOSE_LINK}Create Album</div>`],
    ["leaves an unrelated footer control alone", '<div class="btn details">Details</div>'],
    ["a Dismiss in the footer", `<div class="btn v2 text">${CLOSE_LINK}Dismiss</div>`],
    ["but not a div.btn Upgrade", '<div class="btn upgrade">Upgrade</div>'],
  ])("wires a modal State's closers back to the parent: %s", (_name, want) => {
    const t = setup();
    parentWith(t, MORE);
    addState(t, "item-edit", "div.dropdown-item.item-edit", MORE, EDIT_PROFILE);
    generated(t);
    expect(t.page("tracking-links/state-item-edit.html")).toContain(want);
  });

  it("keeps a modal footer's Create Album wired to its sibling State", () => {
    const t = setup();
    const opener = '<div class="btn create-album">Create Album</div>';
    parentWith(t, MORE + opener);
    addState(t, "item-edit", "div.dropdown-item.item-edit", MORE,
      EDIT_PROFILE.replace('<div class="btn solid-blue">Create Album</div>', opener));
    addState(t, "album", ".create-album", MORE, MODAL);
    generated(t);
    expect(t.page("tracking-links/state-item-edit.html")).toContain(
      '<div class="btn create-album"><a class="oi-state-link" href="/fansly-manager/tracking-links/state-album" target="_top" aria-label="Open"></a>Create Album</div>',
    );
  });

  it.each([
    ["in the action row of a modal whose footer is empty", '<div class="flex-row flex-end"><div class="btn large solid-blue">Save this note</div></div>', true],
    ["directly in the content of a modal whose footer is empty", '<div class="btn large solid-blue">Create Album</div>', false],
    ["in a plain row of a modal whose footer is empty", '<div class="flex-row"><div class="btn large solid-blue">Create Album</div></div>', false],
  ])("wires a named commit %s only in the measured action row", (_, content, wired) => {
    const t = setup();
    parentWith(t, MORE);
    addState(t, "item-edit", "div.dropdown-item.item-edit", MORE, `<div class="modal-wrapper"><app-notes-edit-modal class="active-modal"><div class="modal"><div class="modal-content">${content}</div><div class="modal-footer"></div></div></app-notes-edit-modal></div>`);
    generated(t);
    expect(/<div class="btn large solid-blue"><a class="oi-state-link" href="\/fansly-manager\/tracking-links" target="_top"/.test(t.page("tracking-links/state-item-edit.html"))).toBe(wired);
  });

  it("wires a Save inside an active-modal body that has no modal-content", () => {
    const t = setup();
    parentWith(t, MORE);
    addState(t, "item-edit", "div.dropdown-item.item-edit", MORE, '<div class="modal-wrapper"><app-promo-modal class="active-modal"><div class="modal v2"><div class="modal-body"><div class="promo-actions"><div class="btn v2 solid-blue">Save</div></div></div></div></app-promo-modal></div>');
    generated(t);
    expect(t.page("tracking-links/state-item-edit.html")).toContain(`<div class="btn v2 solid-blue">${CLOSE_LINK}Save</div>`);
  });

  it("wires a State's opener into a sibling State that shows it, not only into the parent", () => {
    const t = setup();
    parentWith(t, MORE);
    addState(t, "menu", "div.more-dropdown div.navigation-icon", OPEN_MORE);
    addState(t, "item-edit", "div.dropdown-item.item-edit", MORE, MODAL);
    generated(t);
    const menu = t.page("tracking-links/state-menu.html");
    expect(menu).toContain('<div class="dropdown-item item-edit"><a class="oi-state-link" href="/fansly-manager/tracking-links/state-item-edit" target="_top" aria-label="Open"></a>Edit</div>');
    expect(menu).toContain('<div class="navigation-icon"><a class="oi-state-link" href="/fansly-manager/tracking-links" target="_top" aria-label="Toggle"></a>More</div>');
    expect(menu).toContain('<button class="btn create-link"><a class="oi-state-link" href="/fansly-manager/tracking-links/state-create-link" target="_top" aria-label="Open"></a>Create link</button>');
    expect(menu.split('class="oi-state-link"').length - 1).toBe(3);
    const parent = t.page("tracking-links/index.html");
    expect(parent).toContain('<div class="dropdown-item item-edit"><a class="oi-state-link" href="/fansly-manager/tracking-links/state-item-edit" target="_top" aria-label="Open"></a>Edit</div>');
    expect(t.page("tracking-links/state-create-link.html")).not.toContain("state-menu");
  });

  it.each([
    ["is the same element", MORE, OPEN_MORE, "div.more-dropdown div.navigation-icon", "div.more-dropdown > div.navigation-icon", '<div class="navigation-icon"><a class="oi-state-link" href="/fansly-manager/tracking-links" target="_top" aria-label="Toggle"></a>More</div>'],
    [
      "sits inside the already-wired <a>",
      MORE.replace('<div class="navigation-icon">More</div>', '<a class="navigation-icon" href="/home"><span>More</span></a>'),
      OPEN_MORE.replace('<div class="navigation-icon">More</div>', '<a class="navigation-icon" href="/home"><span>More</span></a>'),
      "div.more-dropdown a.navigation-icon",
      "a.navigation-icon span",
      '<a class="navigation-icon" href="/fansly-manager/tracking-links" target="_top"><span>More</span></a>',
    ],
  ])("does not wire a sibling's opener over a State's own Close when the match %s", (_name, closed, open, menuOpener, iconOpener, want) => {
    const t = setup();
    parentWith(t, closed);
    addState(t, "menu", menuOpener, open);
    addState(t, "icon", iconOpener, closed);
    generated(t);
    const menu = t.page("tracking-links/state-menu.html");
    expect(menu).toContain(want);
    expect(menu).not.toContain("state-icon");
  });

  const OPEN = (to: string) => `<a class="oi-state-link" href="/fansly-manager/${to}" target="_top" aria-label="Open"></a>`;
  const inject = (t: ReturnType<typeof setup>, rel: string, html: string) => {
    const file = path.join(t.capture, "pages", rel);
    fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace("</app-root>", `${html}</app-root>`));
  };

  it("wires the shown view's active segment and bubble to the page they show, on a State to its parent, and leaves an inactive one dead", () => {
    const t = setup();
    const SHOWN = '<button class="segment active">30 days</button><button class="segment">7 days</button><div class="bubble active">All</div>';
    parentWith(t, `${MORE}${SHOWN}`);
    addState(t, "menu", "div.more-dropdown div.navigation-icon", `${OPEN_MORE}${SHOWN}`);
    generated(t);
    for (const page of ["tracking-links/index.html", "tracking-links/state-menu.html"]) {
      const html = t.page(page);
      expect(html).toContain(`<button class="segment active">${OPEN("tracking-links")}30 days</button>`);
      expect(html).toContain(`<div class="bubble active">${OPEN("tracking-links")}All</div>`);
      expect(html).toContain('<button class="segment">7 days</button>');
    }
  });

  it("makes Fansly's button, bubble, chip and media dropdown triggers focusable when their list is in the markup, and nothing else", () => {
    const t = setup();
    parentWith(t, [
      '<div class="transparent-dropdown"><div class="btn outline-blue">Language</div><div class="dropdown-list">a</div></div>',
      '<div class="transparent-dropdown"><div class="bubble">Actions</div><div class="dropdown-list">b</div></div>',
      '<div class="transparent-dropdown"><div class="pointer flex-row">Photos</div><div class="dropdown-list">c</div></div>',
      '<div class="fansly-chip perm-cond-add transparent-dropdown"><span class="fansly-chip-label">Add</span><div class="dropdown-list">d</div></div>',
      '<div class="media-dropdown pointer"><div class="media-dropdown-title">e</div><div class="dropdown-list">f</div></div>',
      '<div class="media-dropdown pointer"><div class="media-dropdown-title">g</div></div>',
      '<div class="transparent-dropdown"><span class="label">h</span><div class="dropdown-list">i</div></div>',
      '<div class="transparent-dropdown hover-visible"><div class="icon-stack pointer">j</div><div class="tooltip-list">k</div></div>',
    ].join(""));
    generated(t);
    const html = t.page("tracking-links/index.html");
    expect(html).toContain('<div class="btn outline-blue" tabindex="0">Language</div>');
    expect(html).toContain('<div class="bubble" tabindex="0">Actions</div>');
    expect(html).toContain('<div class="pointer flex-row" tabindex="0">Photos</div>');
    expect(html).toContain('<div class="fansly-chip perm-cond-add transparent-dropdown" tabindex="0"><span class="fansly-chip-label">Add</span>');
    expect(html).toContain('<div class="media-dropdown pointer" tabindex="0"><div class="media-dropdown-title">e</div>');
    expect(html).toContain('<div class="media-dropdown pointer"><div class="media-dropdown-title">g</div>');
    expect(html).toContain('<span class="label">h</span>');
    expect(html).toContain('<div class="icon-stack pointer">j</div>');
    expect(html).toContain(".media-dropdown:focus-within > .dropdown-list{display:flex!important;z-index:5}");
  });

  it("wires click-handler back, logo and Home controls, preserves a mapped anchor, and skips the composer and the bottom Home self-link", () => {
    const t = setup();
    const LOGO = '<app-nav-bar-top><div class="middle-side"><a class="sm-mobile-visible"><i class="logo"></i></a><a class="sm-mobile-visible" href="/notifications"><i class="bell"></i></a></div></app-nav-bar-top>';
    const BOTTOM = '<app-nav-bar-mobile><div class="nav-bar-item"><i class="fa-house-window"></i></div><div class="nav-bar-item"><i class="fa-magnifying-glass"></i></div></app-nav-bar-mobile>';
    inject(t, "messages.html", [
      LOGO,
      BOTTOM,
      '<div data-menu-item="message" class="stacked-icons new-message-btn"><i class="fa-circle-plus"></i></div><div data-menu-item="message" class="nav-bar-item top-msg"><i class="fa-envelope"></i></div>',
    ].join(""));
    inject(t, "home.html", `${LOGO}${BOTTOM}`);
    inject(t, "messages/thread.html", '<div class="message-content-header"><div class="back-button"><i class="fal fa-arrow-left"></i></div><div class="other-button"><i class="fal fa-phone"></i></div></div>');
    generated(t);
    const index = t.page("messages/index.html");
    expect(index).toContain('<a class="sm-mobile-visible" href="/fansly-manager/home" target="_top"><i class="logo"></i></a>');
    expect(index).toContain('<a class="sm-mobile-visible" href="/fansly-manager/notifications" target="_top"><i class="bell"></i></a>');
    expect(index).toContain(`<div class="nav-bar-item">${OPEN("home")}<i class="fa-house-window"></i></div>`);
    expect(index).toContain('<div class="nav-bar-item"><i class="fa-magnifying-glass"></i></div>');
    expect(index).toContain('<div data-menu-item="message" class="stacked-icons new-message-btn"><i class="fa-circle-plus"></i></div>');
    expect(index).toContain(`<div data-menu-item="message" class="nav-bar-item top-msg">${OPEN("messages")}<i class="fa-envelope"></i></div>`);
    const home = t.page("home/index.html");
    expect(home).toContain('<a class="sm-mobile-visible" href="/fansly-manager/home" target="_top"><i class="logo"></i></a>');
    expect(home).toContain('<div class="nav-bar-item"><i class="fa-house-window"></i></div>');
    const thread = t.page("messages/thread.html");
    expect(thread).toMatch(/<div class="back-button"><a class="oi-state-link" href="\/fansly-manager\/messages" target="_top" aria-label="[^"]*"><\/a><i class="fal fa-arrow-left"><\/i><\/div>/);
    expect(thread).toContain('<div class="other-button"><i class="fal fa-phone"></i></div>');
  });

  it("makes a jump-to-latest in a State a Closer back to its parent and leaves another body button alone", () => {
    const t = setup();
    parentWith(t, MORE);
    addState(t, "picker", "div.more-dropdown div.navigation-icon", `${OPEN_MORE}<button class="jump-to-latest">Latest</button><button class="other-btn">Other</button>`);
    generated(t);
    const state = t.page("tracking-links/state-picker.html");
    expect(state).toContain(`<button class="jump-to-latest">${CLOSE_LINK}Latest</button>`);
    expect(state).toContain('<button class="other-btn">Other</button>');
  });

  it.each([
    ["the same text above the tab bar", "Edit profile", true, true],
    ["other text", "Edit tier", true, false],
    ["the same text below the tab bar", "Edit profile", false, false],
    ["the same text on a link the capture already maps", "Edit profile", true, false, "https://fansly.com/creator/stats/overview"],
  ])("wires a State's opener on a tab sibling of its parent only when it carries %s", (_name, text, above, wired, href?: string) => {
    const t = setup();
    const opener = (label: string, link?: string) => link
      ? `<div class="profile-details"><a class="edit-profile" href="${link}">${label}</a></div>`
      : `<div class="profile-details"><div class="edit-profile">${label}</div></div>`;
    const header = (rel: string, html: string, top = true) => {
      const file = path.join(t.capture, "pages", rel);
      fs.writeFileSync(file, top ? fs.readFileSync(file, "utf8").replace('<div class="tab-nav">', `${html}<div class="tab-nav">`) : fs.readFileSync(file, "utf8").replace("</app-root>", `${html}</app-root>`));
    };
    const id = "creator/stats/overview/state-edit";
    const file = "pages/creator/stats/overview/state-edit.html";
    header("creator/stats/overview.html", opener("Edit profile"));
    header("creator/stats/earnings.html", opener(text, href), above);
    inject(t, "creator.html", opener("Edit profile"));
    fs.mkdirSync(path.join(t.capture, "pages/creator/stats/overview"), { recursive: true });
    fs.writeFileSync(path.join(t.capture, file), fs.readFileSync(path.join(t.capture, "pages/creator/stats/overview.html"), "utf8").replace("</app-root>", `</app-root>${MODAL}`));
    t.setManifest((m) => m.entries.push({ ...m.entries.find((e: any) => e.id === CREATE), id, state: "edit", file, opener: ".profile-details > .edit-profile" }));
    t.setPlan((p) => p.push({ id, kind: "state", url: "/creator/stats", parent: "creator/stats/overview", opener: ".profile-details > .edit-profile" }));
    generated(t);
    const link = `<div class="edit-profile">${OPEN("statistics/overview/state-edit")}`;
    expect(t.page("statistics/overview.html")).toContain(`${link}Edit profile</div>`);
    if (wired) expect(t.page("statistics/earnings.html")).toContain(`${link}Edit profile</div>`);
    else if (href) expect(t.page("statistics/earnings.html")).toContain('<a class="edit-profile" href="/fansly-manager/statistics/overview" target="_top">Edit profile</a>');
    else expect(t.page("statistics/earnings.html")).toContain(`<div class="edit-profile">${text}</div>`);
    expect(t.page("creator/index.html")).toContain('<div class="edit-profile">Edit profile</div>');
  });

  it("pins emoji hover", () => {
    const t = setup();
    generated(t);
    expect(t.page("tracking-links/index.html")).toContain(".emoji{transition:none!important}");
  });

  const addPage = (t: ReturnType<typeof setup>, id: string, url: string, html: string) => {
    const file = `pages/${id}.html`;
    fs.mkdirSync(path.dirname(path.join(t.capture, file)), { recursive: true });
    fs.writeFileSync(path.join(t.capture, file), fs.readFileSync(path.join(t.capture, "pages/subscriptions.html"), "utf8").replace("</app-root>", `${html}</app-root>`));
    t.setManifest((m) => m.entries.push({ ...m.entries.find((e: any) => e.id === "subscriptions"), id, url: `https://fansly.com${url}`, final_url: `https://fansly.com${url}`, file, meta: `pages/${id}.meta.json`, png: `pages/${id}.png` }));
    t.setPlan((p) => p.push({ id, kind: "page", url }));
  };

  it("wires the co-performer choice cards, Add and Cancel to the co-performer pages they open, and leaves an unknown or nested card, another button and Continue dead", () => {
    const t = setup();
    addPage(t, "creator/coperformers", "/creator/coperformers", '<div class="cv-actions"><div class="btn solid-blue">Add</div></div><div class="cv-other"><div class="btn solid-blue">Other</div></div>');
    addPage(t, "creator/coperformers/new", "/creator/coperformers/new", ["manual", "request", "sign", "upload"].map((k) => `<div class="cp-choice"><div class="cp-choice-ic ${k}"></div>${k}</div>`).join("") + '<div class="cp-choice"><span><div class="cp-choice-ic manual"></div></span>nested</div>');
    addPage(t, "creator/coperformers/new/manual", "/creator/coperformers/new/manual", '<div class="cp-footer"><div class="btn solid-grey">Cancel</div><div class="btn solid-blue">Continue</div></div>');
    addPage(t, "creator/coperformers/new/request", "/creator/coperformers/new/request", '<div class="cp-reqform-footer"><div class="btn solid-grey">Cancel</div></div><div class="cp-other-footer"><div class="btn solid-grey">Back</div></div>');
    addPage(t, "creator/coperformers/new/sign", "/creator/coperformers/new/sign", "<p>sign</p>");
    generated(t);
    const list = t.page("creator/coperformers.html");
    expect(list).toContain(`<div class="cv-actions"><div class="btn solid-blue">${OPEN("creator/coperformers/new")}Add</div></div>`);
    expect(list).toContain('<div class="cv-other"><div class="btn solid-blue">Other</div></div>');
    const choice = t.page("creator/coperformers/new.html");
    for (const k of ["manual", "request", "sign"]) expect(choice).toContain(`<div class="cp-choice">${OPEN(`creator/coperformers/new/${k}`)}<div class="cp-choice-ic ${k}"></div>${k}</div>`);
    expect(choice).toContain('<div class="cp-choice"><div class="cp-choice-ic upload"></div>upload</div>');
    expect(choice).toContain('<div class="cp-choice"><span><div class="cp-choice-ic manual"></div></span>nested</div>');
    const manual = t.page("creator/coperformers/new/manual.html");
    expect(manual).toContain(`<div class="cp-footer"><div class="btn solid-grey">${OPEN("creator/coperformers/new")}Cancel</div><div class="btn solid-blue">Continue</div></div>`);
    const request = t.page("creator/coperformers/new/request.html");
    expect(request).toContain(`<div class="cp-reqform-footer"><div class="btn solid-grey">${OPEN("creator/coperformers/new")}Cancel</div></div>`);
    expect(request).toContain('<div class="cp-other-footer"><div class="btn solid-grey">Back</div></div>');
  });

  it("wires a pointer profile or creator stat to the followers page and the account header's pointer avatar and name to the profile, and leaves a plain stat and a nested or plain name dead", () => {
    const t = setup();
    addPage(t, "profile/followers", "/velvetmoth/followers", "<p>list</p>");
    inject(t, "home.html", [
      '<div class="profile-stat pointer">Followers</div><div class="creator-stat pointer">Fans</div><div class="profile-stat">Likes</div>',
      '<div class="creator-name-container"><div class="creator-avatar pointer">av</div><div class="creator-name pointer">nm</div><div><div class="creator-name pointer">deep</div></div><div class="creator-name">plain</div></div>',
    ].join(""));
    generated(t);
    const home = t.page("home/index.html");
    expect(home).toContain(`<div class="profile-stat pointer">${OPEN("profile/followers")}Followers</div>`);
    expect(home).toContain(`<div class="creator-stat pointer">${OPEN("profile/followers")}Fans</div>`);
    expect(home).toContain('<div class="profile-stat">Likes</div>');
    expect(home).toContain(`<div class="creator-avatar pointer">${OPEN("profile")}av</div>`);
    expect(home).toContain(`<div class="creator-name pointer">${OPEN("profile")}nm</div>`);
    expect(home).toContain('<div><div class="creator-name pointer">deep</div></div>');
    expect(home).toContain('<div class="creator-name">plain</div>');
  });

  it("refuses a profile root whose only hooked avatars sit in the rail and the top bar", () => {
    const t = setup();
    const file = path.join(t.capture, "pages/profile.html");
    fs.writeFileSync(
      file,
      fs
        .readFileSync(file, "utf8")
        .replace(/<div class="profile-banner".*?<\/div><div class="avatar-container">.*?<\/div>/, "")
        .replace('<a href="/home" _ngcontent-ng-c4012345678="">Home</a>', '<a href="/home" _ngcontent-ng-c4012345678="">Home</a><div class="user-avatar"></div>')
        .replace('<div class="middle-side" _ngcontent-ng-c4012345678="">', '<div class="middle-side" _ngcontent-ng-c4012345678=""><app-nav-bar-top><div class="default-avatar"></div></app-nav-bar-top>'),
    );
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/the profile root page has no avatar or banner tag/);
  });

  it("tags the profile header's avatar, not the rail's or the top bar's, on a profile root with no named image", () => {
    const t = setup();
    const file = path.join(t.capture, "pages/profile.html");
    fs.writeFileSync(
      file,
      fs
        .readFileSync(file, "utf8")
        .replace('<a href="/home" _ngcontent-ng-c4012345678="">Home</a>', '<a href="/home" _ngcontent-ng-c4012345678="">Home</a><app-account-avatar><div class="user-avatar"></div></app-account-avatar>')
        .replace('<div class="middle-side" _ngcontent-ng-c4012345678="">', '<div class="middle-side" _ngcontent-ng-c4012345678=""><app-nav-bar-top><div class="right-side"><div class="avatar-container"><div class="default-avatar"></div></div></div></app-nav-bar-top><app-profile-route>')
        .replace(/<div class="avatar-container"><img class="user-avatar"[^>]*><\/div>/, '<div class="avatar default-avatar"></div>')
        .replace("</div></app-root>", "</app-profile-route></div></app-root>"),
    );
    generated(t);
    const profile = t.page("profile/index.html");
    expect(profile).toContain('<div class="avatar default-avatar" data-oi-avatar=""></div>');
    expect(profile).toContain('<app-account-avatar><div class="user-avatar"></div></app-account-avatar>');
    expect(profile).toContain('<div class="avatar-container"><div class="default-avatar"></div></div>');
    expect(profile.split("data-oi-avatar").length - 1).toBe(1);
  });
});

describe("fansly-mirror hover twins for classes Fansly's JS toggles on mouseenter", () => {
  const RULE = ".hover-zone[_nghost-ng-c4012345678] .hover-visible[_ngcontent-ng-c4012345678]{opacity:1;pointer-events:all}";
  const TWIN = ":hover[_nghost-ng-c4012345678] .hover-visible[_ngcontent-ng-c4012345678]{opacity:1;pointer-events:all}";

  it("adds the :hover twin of a .hover-zone rule in a page's inline style and a copied stylesheet, and leaves other classes alone", () => {
    const t = setup();
    const page = path.join(t.capture, "pages/lists.html");
    fs.writeFileSync(page, fs.readFileSync(page, "utf8").replace("</head>", `<style>${RULE}</style></head>`));
    fs.appendFileSync(path.join(t.capture, "static/styles.css"), "\n@media (min-width:1px){.row .hover-zone.item>.act{color:red}}\n.hover-zone-x .act{color:blue}\n.hover-zone .bare{color:green}\n");
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("lists/index.html")).toContain(`<style>${RULE}${TWIN}</style>`);
    const [css] = assetsIn(path.join(t.out, "static/fixturebuild01")).css.map((f) => fs.readFileSync(path.join(t.out, "static/fixturebuild01", f), "utf8"));
    expect(css).toContain("@media (min-width:1px){.row .hover-zone.item>.act{color:red}.row :hover.item>.act{color:red}}");
    expect(css).toContain(".hover-zone-x .act{color:blue}\n");
    expect(css).not.toContain(":hover-x");
    expect(css).toContain(".hover-zone .bare{color:green}\n");
    expect(css).not.toContain(":hover .bare");
    expect(t.check().status).toBe(0);
  });
});

describe("fansly-mirror click-handler menus, tabs and dropdowns", () => {
  const link = (to: string) => `<a class="oi-state-link" href="/fansly-manager/${to}" target="_top" aria-label="Open"></a>`;

  it("wires mapped data-menu-items and scoped tabs to mirrored pages, skips self, writes, anchors and other scopes, and reports unresolved ones", () => {
    const t = setup();
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const creator = t.page("creator/index.html");
    expect(creator).toContain(`<div data-menu-item="creator-dashboard-tracking-links" class="settings-item" tabindex="0">${link("tracking-links")}<span>Tracking Links</span></div>`);
    expect(creator).toContain(`<i data-menu-item="profile" class="fa fa-arrow-left pointer">${link("profile")}</i>`);
    expect(creator).toContain('<div data-menu-item="creator-dashboard" class="settings-item" tabindex="0">Dashboard</div>');
    expect(creator).toContain('<div data-menu-item="creator-dashboard-plans-promos" class="settings-item" tabindex="0">Plans/Promos</div>');
    expect(creator).toContain(`<div data-menu-item="message" class="nav-bar-item">${link("messages")}<i class="fal fa-envelope"></i></div>`);
    expect(creator).toContain(`<div class="notifications dropdown-trigger" tabindex="0">${link("notifications")}<i class="fal fa-bell"></i></div>`);
    expect(creator).toContain('<div data-menu-item="logout" class="settings-item" tabindex="0">Logout</div>');
    expect(creator).toContain('<a href="/fansly-manager/messages" target="_top"><div data-menu-item="messages" class="settings-item">Messages</div></a>');
    expect(creator).toContain('<div class="tab-nav-item" tabindex="0"><xd-localization-string>Followers</xd-localization-string></div>');
    expect(t.page("vault/index.html")).toContain(`<button data-menu-item="vault-back" aria-label="Creator Dashboard" class="btn v2 text creator-back">${link("creator")}<app-icon>`);
    expect(t.page("settings/account.html")).toContain(`<div data-menu-item="settings" class="flex-row pointer"><i class="fal fa-chevron-left"></i></div>`);
    const overview = t.page("statistics/overview.html");
    expect(overview).toContain('<div class="tab-nav-item selected" tabindex="0"><xd-localization-string>Overview</xd-localization-string></div>');
    expect(overview).toContain('<div class="tab-nav-item" tabindex="0"><xd-localization-string>Content</xd-localization-string></div>');
    expect(overview).toContain(`<div class="tab-nav-item" tabindex="0">${link("statistics/earnings")}<xd-localization-string>Earnings</xd-localization-string></div>`);
    expect(t.page("statistics/earnings.html")).toContain(`<div class="tab-nav-item2" tabindex="0">${link("statistics/overview")}<xd-localization-string>Overview</xd-localization-string></div>`);
    expect(r.stdout.match(/^  not mirrored, left dead: .*$/gm)).toEqual([
      "  not mirrored, left dead: menu creator-dashboard-plans-promos -> /creator/plans",
      '  not mirrored, left dead: tab statistics "content" -> /creator/stats/content',
    ]);
    expect(t.check().status).toBe(0);
  });

  it("makes a dropdown title focusable and opens its list on :focus-within", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const creator = t.page("creator/index.html");
    expect(creator).toContain('<div class="transparent-dropdown flex-row"><div class="dropdown-title" tabindex="0"><i class="fal fa-ellipsis"></i></div><div class="dropdown-list">');
    expect(creator).toContain('<div class="dropdown-title" tabindex="-1">More</div>');
    expect(creator).toContain(".transparent-dropdown:focus-within > .dropdown-list,.balance-dropdown:focus-within > .dropdown-list{display:flex!important;z-index:5}.user-account:hover .user-account-dropdown,.user-account:focus-within .user-account-dropdown{display:flex}");
    expect(creator).toContain('<div class="balance-dropdown sm-mobile-hidden" tabindex="0"><app-wallet-balance class="balance-component">');
    expect(creator).toContain('<div class="user-account"><div class="avatar-container pointer" tabindex="0">');
  });
});

function treeHash(t: ReturnType<typeof setup>) {
  const h = createHash("sha256");
  for (const f of filesUnder(t.out)) h.update(f).update(fs.readFileSync(path.join(t.out, f)));
  for (const f of ["fansly-mirror-pages.ts", "fansly-mirror-build.ts"]) h.update(f).update(fs.readFileSync(path.join(t.lib, f)));
  return h.digest("hex");
}
