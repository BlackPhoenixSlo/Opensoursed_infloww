// @vitest-environment node
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import zlib from "node:zlib";

import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { createMirrorCliRunner } from "@/lib/mirrorCliRunner";

vi.setConfig({ testTimeout: 30_000 });

const REPO = path.join(__dirname, "../..");
const SCRIPT = path.join(REPO, "scripts/privacy-mirror.mjs");
const FIX = path.join(__dirname, "__fixtures__/privacy-mirror");
const runner = createMirrorCliRunner(pathToFileURL(SCRIPT).href);
afterAll(() => runner.close());

type Manifest = { complete: boolean; audit: { passed: boolean; sessions: { id: string; verdict: string }[] }; entries: { id: string; file: string; sha256: { file: string } }[] };

const temps: string[] = [];
afterEach(() => {
  for (const t of temps.splice(0)) fs.rmSync(t, { recursive: true, force: true });
});

function setup() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "privacy-mirror-"));
  temps.push(root);
  const capture = path.join(root, "capture");
  fs.cpSync(path.join(FIX, "capture"), capture, { recursive: true });
  const out = path.join(root, "out", "privacy-mirror");
  const lib = path.join(root, "lib");
  const plan = path.join(capture, "mirror_plan.json");
  const run = (extra: string[] = []) => runner.run(extra);
  const generate = () => run(["--capture", capture, "--plan", plan, "--out", out, "--lib", lib]);
  const check = () => run(["--check", "--out", out, "--lib", lib]);
  const setManifest = (edit: (m: Manifest) => void) => {
    const m: Manifest = JSON.parse(fs.readFileSync(path.join(capture, "manifest.json"), "utf8"));
    edit(m);
    fs.writeFileSync(path.join(capture, "manifest.json"), JSON.stringify(m));
  };
  const page = (rel: string) => fs.readFileSync(path.join(out, "pages", rel), "utf8");
  return { capture, out, lib, generate, check, setManifest, page };
}

function filesUnder(dir: string, prefix = ""): string[] {
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir, { withFileTypes: true })
    .flatMap((e) => (e.isDirectory() ? filesUnder(path.join(dir, e.name), `${prefix}${e.name}/`) : [`${prefix}${e.name}`]))
    .sort();
}

function treeBytes(t: ReturnType<typeof setup>) {
  const h = createHash("sha256");
  for (const f of filesUnder(t.out)) h.update(f).update(fs.readFileSync(path.join(t.out, f)));
  for (const f of filesUnder(t.lib)) h.update(f).update(fs.readFileSync(path.join(t.lib, f)));
  return h.digest("hex");
}

function respell(t: ReturnType<typeof setup>, rel: string, edit: (html: string) => string) {
  const file = path.join(t.capture, rel);
  fs.writeFileSync(file, edit(fs.readFileSync(file, "utf8")));
  const sha = createHash("sha256").update(fs.readFileSync(file)).digest("hex");
  t.setManifest((m) => (m.entries.find((e) => e.file === rel)!.sha256.file = sha));
}

function renameCreator(t: ReturnType<typeof setup>, to: string) {
  for (const f of filesUnder(path.join(t.capture, "pages"))) respell(t, `pages/${f}`, (h) => h.replaceAll("brisaluar", to));
  const file = path.join(t.capture, "manifest.json");
  fs.writeFileSync(file, fs.readFileSync(file, "utf8").replaceAll("brisaluar", to));
}

function addCaptured(t: ReturnType<typeof setup>, plans: object[], copies: { id: string; from: string; url: string; final?: string; base: string; opener?: string }[]) {
  const plan = path.join(t.capture, "mirror_plan.json");
  fs.writeFileSync(plan, JSON.stringify([...JSON.parse(fs.readFileSync(plan, "utf8")), ...plans]));
  const extra = copies.map((c) => {
    const file = `pages/${c.id}.html`;
    fs.mkdirSync(path.dirname(path.join(t.capture, file)), { recursive: true });
    fs.copyFileSync(path.join(t.capture, c.from), path.join(t.capture, file));
    return { ...c, file, sha: createHash("sha256").update(fs.readFileSync(path.join(t.capture, file))).digest("hex") };
  });
  t.setManifest((m) => {
    for (const x of extra) {
      const base = m.entries.find((e) => e.id === x.base)!;
      m.entries.push({ ...base, id: x.id, file: x.file, url: x.url, final_url: x.final ?? x.url, sha256: { file: x.sha }, ...(x.opener ? { opener: x.opener } : {}) } as (typeof m.entries)[number]);
    }
  });
}

function addPages(t: ReturnType<typeof setup>, pages: [string, string, string?][]) {
  addCaptured(
    t,
    pages.map(([id, url, nav]) => ({ id, kind: "page", url, ...(nav ? { nav } : {}) })),
    pages.map(([id, url]) => ({ id, from: "pages/chat.html", url: `https://privacy.com.br${url}`, base: "chat" })),
  );
}

function addRedirect(t: ReturnType<typeof setup>, id: string, url: string, final: string, planUrl = url) {
  addCaptured(t, [{ id, kind: "page", url: planUrl }], [{ id, from: "pages/chat.html", url: `https://privacy.com.br${url}`, final: `https://privacy.com.br${final}`, base: "chat" }]);
}

function addState(t: ReturnType<typeof setup>, id: string, parent: string) {
  const plan: { id: string; url: string }[] = JSON.parse(fs.readFileSync(path.join(t.capture, "mirror_plan.json"), "utf8"));
  const url = plan.find((p) => p.id === parent)!.url;
  const opener = "main.chat-list a.chat-row";
  addCaptured(t, [{ id, kind: "state", url, parent, opener }], [{ id, from: "pages/chat/state-thread.html", url: `https://privacy.com.br${url}`, base: "chat/state-thread", opener }]);
}

const UUID_ID = "6f1c2d3e-4b5a-4c6d-8e7f-90a1b2c3d4e5";
const UUID_2 = "0b9a8c7d-6e5f-4a3b-9c2d-1e0f9a8b7c6d";
const UUID_3 = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d";
const uuidIcon = (id: string) => `<svg viewBox="0 0 24 24"><defs><linearGradient id="${id}"></linearGradient></defs><use href="#${id}"></use><rect width="24" height="24" fill="url(#${id})"></rect></svg>`;
const UUID_ICON = uuidIcon(UUID_ID);
const fakeUuid = (n: number) => `12345678-1234-1234-1234-${String(n).padStart(12, "0")}`;

const textsOf = (html: string) => [...html.replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>/g, "").matchAll(/>([^<>]+)</g)].map((m) => m[1].trim()).filter(Boolean);

const PAGES = [
  "chat/index.html",
  "chat/state-thread.html",
  "home/index.html",
  "home/state-avatar-menu.html",
  "home/state-post-create.html",
  "profile/index.html",
];

describe("privacy-mirror generator on the synthetic capture", () => {
  it("runs as a standalone CLI subprocess for generate, --check and unknown args", () => {
    const t = setup();
    const g = spawnSync(process.execPath, [SCRIPT, "--capture", t.capture, "--plan", path.join(t.capture, "mirror_plan.json"), "--out", t.out, "--lib", t.lib], { encoding: "utf8" });
    expect(g.status).toBe(0);
    expect(g.stderr).toBe("");
    expect(g.stdout).toMatch(/^privacy-mirror: 6 pages written/);
    const c = spawnSync(process.execPath, [SCRIPT, "--check", "--out", t.out, "--lib", t.lib], { encoding: "utf8" });
    expect(c.status).toBe(0);
    expect(c.stderr).toBe("");
    expect(c.stdout).toMatch(/^privacy-mirror --check: 6 pages match the table; no leak found$/m);
    const bad = spawnSync(process.execPath, [SCRIPT, "--bogus"], { encoding: "utf8" });
    expect(bad.status).toBe(1);
    expect(bad.stderr).toMatch(/unknown argument --bogus/);
  });

  it("writes one page per captured entry, NOTICE, the pages table and the build, and --check passes", () => {
    const t = setup();
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).toEqual(PAGES);
    expect(fs.readFileSync(path.join(t.out, "NOTICE.md"), "utf8")).toMatch(/Ships to every target, public included/);
    expect(fs.readdirSync(t.lib).sort()).toEqual(["privacy-mirror-build.ts", "privacy-mirror-pages.ts"]);

    const table = fs.readFileSync(path.join(t.lib, "privacy-mirror-pages.ts"), "utf8");
    expect(table).toMatch(/^\/\/ Generated by scripts\/privacy-mirror\.mjs; do not edit by hand\.$/m);
    expect(table).toContain("export interface PrivacyMirrorSection {\n  index: string;\n  pages: Record<string, string>;\n}");
    expect(table).toContain(
      'export const PRIVACY_MIRROR_SECTIONS: Record<string, PrivacyMirrorSection> = {\n' +
        '  "chat": {\n    index: "",\n    pages: {\n      "": "Chat",\n      "state-thread": "Chat: Thread",\n    },\n  },\n' +
        '  "home": {\n    index: "",\n    pages: {\n      "": "Home",\n      "state-avatar-menu": "Home: Avatar menu",\n      "state-post-create": "Home: Post create",\n    },\n  },\n' +
        '  "profile": {\n    index: "",\n    pages: {\n      "": "Profile",\n    },\n  },\n};\n',
    );
    expect(table).toContain(
      "export const PRIVACY_MIRROR_ENTRIES: Record<string, string> = {\n" +
        '  "chat": "chat/index.html",\n  "chat/state-thread": "chat/state-thread.html",\n  "home": "home/index.html",\n  "home/state-avatar-menu": "home/state-avatar-menu.html",\n  "home/state-post-create": "home/state-post-create.html",\n  "profile": "profile/index.html",\n};\n',
    );
    expect(table.endsWith('};\n\nexport const PRIVACY_MIRROR_REDIRECTS: Record<string, string> = {\n};\n')).toBe(true);
    expect(table).not.toMatch(/BUILT/);
    const build = fs.readFileSync(path.join(t.lib, "privacy-mirror-build.ts"), "utf8");
    expect(build).toMatch(/^\/\/ Generated by scripts\/privacy-mirror\.mjs; do not edit by hand\.$/m);
    expect(build).toContain('export const PRIVACY_MIRROR_BUILD: string | null = "fixturebuild01";');

    const c = t.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
    expect(c.stdout).toMatch(/^privacy-mirror --check: 6 pages match the table; no leak found$/m);
  });

  it("links a captured route into /privacy-manager by route, never by handle, and anything else to #", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain('<a href="/privacy-manager/chat" target="_top">Mensagens</a>');
    expect(home).toContain('<a href="/privacy-manager/profile" target="_top">Perfil</a>');
    expect(home).toContain('<a href="#">Meu Privacy</a>');
    expect(home).toContain('<a href="#">Ajuda</a>');
    expect(t.page("chat/index.html")).toMatch(/<a href="\/privacy-manager\/chat\/state-thread" class="chat-row" target="_top">/);
  });

  it("routes every captured page by its plan URL (/settings/creator, /settings/my-profile, /accountstatus, /topcreators) and nav (/settings) into its table section and links them; /chat/<id> maps nowhere", () => {
    const t = setup();
    addPages(t, [["settings", "/settings/creator", "/settings"], ["settings/my-profile", "/settings/my-profile"], ["accountstatus", "/accountstatus"], ["topcreators", "/topcreators"]]);
    respell(t, "pages/home.html", (h) => h.replace('<main class="feed">', '<main class="feed"><a href="/settings/creator">Definições</a><a href="/settings/my-profile">Ver perfil</a><a href="/accountstatus">Status</a><a href="/topcreators?type=overall">Em alta</a><a href="/chat/40000003">Conversa</a><a href="/settings">Ajustes</a>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const files = filesUnder(path.join(t.out, "pages"));
    for (const f of ["settings/index.html", "settings/my-profile.html", "chat/accountstatus.html", "home/topcreators.html"]) expect(files).toContain(f);
    const home = t.page("home/index.html");
    expect(home).toContain('<a href="/privacy-manager/settings" target="_top">Definições</a><a href="/privacy-manager/settings/my-profile" target="_top">Ver perfil</a><a href="/privacy-manager/chat/accountstatus" target="_top">Status</a><a href="/privacy-manager/home/topcreators" target="_top">Em alta</a><a href="#">Conversa</a><a href="/privacy-manager/settings" target="_top">Ajustes</a>');
  });

  it("places archived posts, trash and the creator hub under their nav sections, and a State follows its page", () => {
    const t = setup();
    addPages(t, [["postsarquivados", "/postsarquivados"], ["lixeira", "/lixeira"], ["creator-hub", "/creator-hub"]]);
    addState(t, "lixeira/state-thread", "lixeira");
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).toEqual([...PAGES, "creator-hub/index.html", "profile/lixeira.html", "profile/lixeira/state-thread.html", "profile/postsarquivados.html"].sort());
    expect(t.page("profile/lixeira.html")).toContain('<a href="/privacy-manager/profile/lixeira/state-thread" class="chat-row" target="_top">');
    const table = fs.readFileSync(path.join(t.lib, "privacy-mirror-pages.ts"), "utf8");
    expect(table).toContain('  "creator-hub": {\n    index: "",\n    pages: {\n      "": "Creator hub",\n    },\n  },\n');
    expect(table).toContain('      "lixeira": "Profile: Lixeira",\n      "lixeira/state-thread": "Profile: Lixeira: Thread",\n      "postsarquivados": "Profile: Postsarquivados",\n');
    expect(table).toContain('  "creator-hub": "creator-hub/index.html",\n');
    expect(table).toContain('  "lixeira/state-thread": "profile/lixeira/state-thread.html",\n');
    const c = t.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
  });

  it("gives a page redirected onto another captured page's route no page of its own: its url links there, its States follow it, and it is counted", () => {
    const t = setup();
    addPages(t, [["creator-hub", "/creator-hub"]]);
    addRedirect(t, "notificacao", "/notificacao", "/creator-hub");
    addRedirect(t, "live", "/live", "/");
    addState(t, "notificacao/state-thread", "notificacao");
    respell(t, "pages/home.html", (h) => h.replace('<main class="feed">', '<main class="feed"><a href="/notificacao">Notificações</a><a href="/live">Ao vivo</a>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(r.stdout.split("\n")).toContain("  pages redirected onto another captured page: 2");
    expect(filesUnder(path.join(t.out, "pages"))).toEqual([...PAGES, "creator-hub/index.html", "creator-hub/state-thread.html"].sort());
    expect(t.page("home/index.html")).toContain('<a href="/privacy-manager/creator-hub" target="_top">Notificações</a><a href="/privacy-manager/home" target="_top">Ao vivo</a>');
    expect(t.page("creator-hub/index.html")).toContain('<a href="/privacy-manager/creator-hub/state-thread" class="chat-row" target="_top">');
    const table = fs.readFileSync(path.join(t.lib, "privacy-mirror-pages.ts"), "utf8");
    const [listed, redirected] = table.split("PRIVACY_MIRROR_ENTRIES")[1].split("PRIVACY_MIRROR_REDIRECTS");
    expect(listed).toContain('  "notificacao/state-thread": "creator-hub/state-thread.html",\n');
    expect(listed).not.toMatch(/"(?:notificacao|live)":/);
    expect(redirected).toBe(': Record<string, string> = {\n  "live": "home/index.html",\n  "notificacao": "creator-hub/index.html",\n};\n');
    const c = t.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
  });

  it("routes a page whose landing path no plan entry maps by its own url, and links the landing path to it", () => {
    const t = setup();
    addPages(t, [["settings", "/settings"]]);
    addRedirect(t, "bug-report", "/bug-report", "/bugreport");
    respell(t, "pages/home.html", (h) => h.replace('<main class="feed">', '<main class="feed"><a href="/bugreport">Relatar</a><a href="/bug-report">Relatar erro</a>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(r.stdout).not.toContain("redirected onto another captured page");
    expect(filesUnder(path.join(t.out, "pages"))).toContain("settings/bug-report.html");
    expect(t.page("home/index.html")).toContain('<a href="/privacy-manager/settings/bug-report" target="_top">Relatar</a><a href="/privacy-manager/settings/bug-report" target="_top">Relatar erro</a>');
    expect(t.check().status).toBe(0);
  });

  it("still learns a display name from an explicit /profile/<handle> link whose handle is also a route word", () => {
    const t = setup();
    const plan = path.join(t.capture, "mirror_plan.json");
    fs.writeFileSync(plan, JSON.stringify([...JSON.parse(fs.readFileSync(plan, "utf8")), { id: "topcreators", kind: "page", url: "/topcreators", optional: true }]));
    t.setManifest((m) => (m as unknown as { skipped: object[] }).skipped.push({ id: "topcreators", reason: "not captured", tried: ["/topcreators"] }));
    respell(t, "pages/chat.html", (h) => h.replace("</a></main>", '</a><a href="/profile/topcreators"><span>Ada Example</span></a><a href="/profile/bea.example"><span>Bea Sample</span></a><a href="/topcreators">Em alta</a></main>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("chat/index.html")).not.toMatch(/Ada Example|Bea Sample|bea\.example/);
    expect(t.page("chat/index.html")).toContain('<a href="#">Em alta</a>');
  });

  it("mirrors nested declarative shadow roots scrubbed like light markup: identity swapped, link routed, media blanked, slotted text ruled, slot and style kept", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    expect(t.page("home/index.html")).toContain(
      '<privacy-web-card><template shadowrootmode="open"><style>.card{color:#333}</style><div class="card"><span class="display-name">Your Model</span><a href="/privacy-manager/chat" target="_top">Abrir mensagens</a><privacy-web-inner><template shadowrootmode="open"><img class="card-avatar" src="/privacy-mirror/static/fixturebuild01/oi-blank.png" alt="Your Model"><slot name="tip"></slot></template><span slot="tip" class="message">Lorem ipsum</span></privacy-web-inner></div></template></privacy-web-card>',
    );
  });

  it("wires the dropdown State and the teleported dialog State to and from home", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toMatch(/<button type="button" class="avatar-trigger"[^>]*><a class="oi-state-link" href="\/privacy-manager\/home\/state-avatar-menu" target="_top" aria-label="Open"><\/a>/);
    expect(home).toMatch(/<button type="button" class="new-post"><a class="oi-state-link" href="\/privacy-manager\/home\/state-post-create" target="_top" aria-label="Open"><\/a>Nova publicação<\/button>/);
    const menu = t.page("home/state-avatar-menu.html");
    expect(menu).toMatch(/<body[^>]*><a class="oi-state-backdrop" href="\/privacy-manager\/home" target="_top" aria-label="Close"><\/a>/);
    expect(menu).toMatch(/<button type="button" class="avatar-trigger"[^>]*><a class="oi-state-link" href="\/privacy-manager\/home" target="_top" aria-label="Toggle"><\/a>/);
    expect(menu).toContain('<div role="menuitem" class="menu-item">Definições</div>');
    const dialog = t.page("home/state-post-create.html");
    expect(dialog).toContain('<button type="button" class="dialog-close"><a class="oi-state-link" href="/privacy-manager/home" target="_top" aria-label="Close"></a>Fechar</button>');
    expect(dialog).toMatch(/<div role="dialog" aria-modal="true" class="dialog-content"[^>]*>/);
  });

  it("copies the stylesheet into the build, keeps no font bytes, hides the uncaptured icon font and blanks remote media", () => {
    const t = setup();
    const r = t.generate();
    expect(r.status).toBe(0);
    const dir = path.join(t.out, "static/fixturebuild01");
    const files = filesUnder(dir);
    expect(files).toHaveLength(2);
    expect(files).toContain("oi-blank.png");
    const [css] = files.filter((f) => /^[a-p]{12}\.css$/.test(f));
    expect(css).toBeDefined();
    expect(fs.readFileSync(path.join(dir, css), "utf8")).toContain('src:url("/privacy-mirror/static/fixturebuild01/oi-blank.png") format("woff2")');
    expect(r.stdout).toMatch(/^  font bytes withheld until the owner OKs the licence: Font Awesome 6 Free \(1 faces, glyphs hidden\)$/m);
    const home = t.page("home/index.html");
    expect(home).toContain(`<link rel="stylesheet" href="/privacy-mirror/static/fixturebuild01/${css}">`);
    expect(home).toContain('[class*=" fa-"]::before');
    expect(home).toMatch(/<img class="privacy-header--avatar-img" src="\/privacy-mirror\/static\/fixturebuild01\/oi-blank\.png" alt="Your Model" data-oi-avatar="">/);
  });

  it("writes the blank image as one faint grey pixel, so a blanked photo is no white block in dark mode", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const png = fs.readFileSync(path.join(t.out, "static/fixturebuild01/oi-blank.png"));
    expect(png.subarray(24, 26)).toEqual(Buffer.from([8, 4]));
    const at = png.indexOf("IDAT");
    const [filter, grey, alpha] = zlib.inflateSync(png.subarray(at + 4, at + 4 + png.readUInt32BE(at - 4)));
    expect([filter, grey]).toEqual([0, 0x80]);
    expect(alpha).toBeLessThan(0x40);
  });

  it("writes no font file and no inline @font-face data, lists every captured family as withheld and hides the icon fonts' glyphs", () => {
    const t = setup();
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const files = filesUnder(t.out);
    const magic = /^(?:wOF2|wOFF|OTTO|true|\0\x01\0\0)/;
    for (const f of files) {
      expect(f).not.toMatch(/\.(?:woff2?|ttf|otf|eot)$/i);
      expect(fs.readFileSync(path.join(t.out, f)).subarray(0, 4).toString("latin1")).not.toMatch(magic);
    }
    const text = files.filter((f) => /\.(?:css|html)$/.test(f)).map((f) => fs.readFileSync(path.join(t.out, f), "utf8")).join("\n");
    expect(text).not.toMatch(/data:/i);
    expect(text).not.toMatch(/d09G/);
    for (const face of text.match(/@font-face\s*\{[^}]*\}/g) ?? []) expect([...face.matchAll(/url\(([^)]*)\)/g)].map((m) => m[1])).toEqual(['"/privacy-mirror/static/fixturebuild01/oi-blank.png"']);
    for (const [family, note] of [["Font Awesome 6 Free", ", glyphs hidden"], ["Poppins", ""], ["Inter", ""], ["Roboto", ""], ["VideoJS", ", glyphs hidden"], ["element-icons", ", glyphs hidden"], ["swiper-icons", ", glyphs hidden"]]) {
      expect(r.stdout.split("\n").filter((l) => l.includes(family))).toEqual([`  font bytes withheld until the owner OKs the licence: ${family} (1 faces${note})`]);
    }
    expect(r.stdout.split("\n").filter((l) => l.includes("not in the icon table"))).toEqual(["  font bytes withheld and not in the icon table: Acme Sans (1 faces)"]);
    expect(r.stdout).not.toMatch(/icon glyphs hidden/);
    expect(r.stdout).not.toMatch(/gstatic|poppins-fake/);
    const home = t.page("home/index.html");
    for (const sel of [".vjs-icon-placeholder::before", ".swiper-button-next::after", '[class*=" fa-"]::before', '[class*=" el-icon-"]::before']) expect(home).toContain(sel);
    expect(t.check().status).toBe(0);
  });

  it("templates captured counts and amounts with the API field of their nearest element, fakes their digits and counts amounts with no field", () => {
    const t = setup();
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    for (const rel of ["home/index.html", "home/state-avatar-menu.html", "home/state-post-create.html"]) expect(t.page(rel)).toContain('<span>Saldo liberado</span><strong class="available-balance" data-oi-count="availableBalance">R$ 1.123,12</strong>');
    const profile = t.page("profile/index.html");
    expect(profile).toContain('<div class="subscription-price" data-oi-count="subscriptionPrice"><span>R$</span> <span>12,12</span></div>');
    expect(profile).toContain('<span class="followers" data-oi-count="followers">1.123 seguidores</span>');
    expect(profile).toContain('<button type="button" class="subscribe" aria-label="Por R$ 1.12">Assinar</button>');
    expect(t.page("chat/state-thread.html")).toContain('<strong class="price" data-oi-count="price">R$ 12,12<small>/mês</small></strong>');
    expect(t.page("chat/index.html")).toContain('<span class="unread-count" data-oi-count="unreadCount">1</span><span class="hint">R$ 1.12</span><small class="price">R$ -</small><span class="tip"><span>R$</span> <span>1,12</span></span>');
    const all = filesUnder(t.out).map((f) => fs.readFileSync(path.join(t.out, f), "utf8")).join("\n");
    expect(all).not.toMatch(/1\.234|49,90|19,90|9\.99|7,50/);
    expect(r.stdout).toMatch(/^  counts templated: 7 \(2 amounts with no API field\)$/m);
    expect(t.check().status).toBe(0);
  });

  it("fakes an amount split across elements as one amount and tags a price beside its billing interval", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<div class="tip"><span>R$</span><div>49</div></div><p><span>R$ 4</span><span>9,90</span></p><div class="price"><b>R$ 49,90</b><small>por 3 meses</small></div><span>Saldo liberado</span>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain('<div class="tip"><span>R$</span><div>12</div></div><p><span>R$ 1</span><span>2,12</span></p><div class="price" data-oi-count="price"><b>R$ 12,12</b><small>por 3 meses</small></div>');
    expect(home).not.toMatch(/49|9,90/);
    expect(r.stdout).toMatch(/^  counts templated: 8 \(4 amounts with no API field\)$/m);
    expect(t.check().status).toBe(0);
  });

  it("keeps the pt-BR copy and leaves no creator or fan identity, site host, script, comment or captured amount in any output file", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const home = t.page("home/index.html");
    for (const text of ["Início", "Mensagens", "Nova publicação", "Saldo liberado"]) expect(home).toContain(text);
    const all = [...filesUnder(t.out).map((f) => fs.readFileSync(path.join(t.out, f), "utf8")), ...filesUnder(t.lib).map((f) => fs.readFileSync(path.join(t.lib, f), "utf8"))].join("\n");
    for (const leak of [/brisaluar/i, /brisa luar/i, /40000001/, /caiofan/i, /caio fan/i, /40000002/, /privacy\.com\.br/, /__next_f/, /<!--/, /1\.234,56/]) expect(all).not.toMatch(leak);
    expect(t.page("profile/index.html")).toContain("@yourmodel");
    expect(t.page("chat/index.html")).toContain("Fan 1");
  });

  it("never writes the Fansly mirror's files", () => {
    const fanslyHash = () => {
      const h = createHash("sha256");
      const files = [...filesUnder(path.join(REPO, "app/public/fansly-mirror")).map((f) => `app/public/fansly-mirror/${f}`), "app/lib/fansly-mirror-pages.ts", "app/lib/fansly-mirror-build.ts"];
      for (const f of files) h.update(f).update(fs.readFileSync(path.join(REPO, f)));
      return h.digest("hex");
    };
    const before = fanslyHash();
    const t = setup();
    expect(t.generate().status).toBe(0);
    expect(fanslyHash()).toBe(before);
  });

  it("builds the derived check capture: a State under chat and one via chat/state-thread that wires only from the thread, and --check passes", () => {
    const t = setup();
    const derived = path.join(path.dirname(t.capture), "derived");
    const venv = path.join(REPO, "venv/bin/python");
    const d = spawnSync(fs.existsSync(venv) ? venv : "python3", [path.join(REPO, "scripts/privacy-mirror-check/derive_fixture.py"), derived], { encoding: "utf8" });
    expect(d.stderr).toBe("");
    expect(d.status).toBe(0);
    const filters = path.join(derived, "pages/chat/state-filters.html");
    fs.writeFileSync(filters, fs.readFileSync(filters, "utf8").replace('<main class="chat-list">', '<main class="chat-list"><main class="chat-thread"><button type="button" class="thread-menu"></button></main>'));
    const dm = path.join(derived, "manifest.json");
    const m: Manifest = JSON.parse(fs.readFileSync(dm, "utf8"));
    m.entries.find((e) => e.id === "chat/state-filters")!.sha256.file = createHash("sha256").update(fs.readFileSync(filters)).digest("hex");
    fs.writeFileSync(dm, JSON.stringify(m));
    const g = spawnSync(process.execPath, [SCRIPT, "--capture", derived, "--plan", path.join(derived, "mirror_plan.json"), "--out", t.out, "--lib", t.lib], { encoding: "utf8" });
    expect(g.stderr).toBe("");
    expect(g.status).toBe(0);
    expect(fs.existsSync(path.join(t.out, "pages/chat/state-filters.html"))).toBe(true);
    expect(fs.existsSync(path.join(t.out, "pages/chat/state-thread-menu.html"))).toBe(true);
    const thread = fs.readFileSync(path.join(t.out, "pages/chat/state-thread.html"), "utf8");
    expect(thread).toMatch(/<button type="button" class="thread-menu" aria-label="Mais opções"><a class="oi-state-link" href="\/privacy-manager\/chat\/state-thread-menu" target="_top" aria-label="Open"><\/a>Menu<\/button>/);
    const menu = fs.readFileSync(path.join(t.out, "pages/chat/state-thread-menu.html"), "utf8");
    expect(menu).toMatch(/<a class="oi-state-backdrop" href="\/privacy-manager\/chat\/state-thread" target="_top" aria-label="Close"><\/a>/);
    for (const f of ["chat/index.html", "chat/state-filters.html"]) expect(fs.readFileSync(path.join(t.out, "pages", f), "utf8")).not.toContain("state-thread-menu");
    const c = t.check();
    expect(c.status).toBe(0);
    expect(c.stdout).toMatch(/^privacy-mirror --check: 8 pages match the table; no leak found$/m);
  });
});

const hashed = (m: Manifest) => m.entries as unknown as { bundle_hash: string }[];

const inShadow = (markup: string) => (t: ReturnType<typeof setup>) => respell(t, "pages/home.html", (h) => h.replace('<slot name="tip"></slot>', `${markup}<slot name="tip"></slot>`));

const threadOpener = (opener: string) => (t: ReturnType<typeof setup>) => t.setManifest((m) => ((m.entries.find((e) => e.id === "chat/state-thread") as { opener?: string }).opener = opener));

const viaOf = (via: string) => (t: ReturnType<typeof setup>) => {
  const plan = path.join(t.capture, "mirror_plan.json");
  fs.writeFileSync(plan, JSON.stringify(JSON.parse(fs.readFileSync(plan, "utf8")).map((e: { id: string }) => (e.id === "chat/state-thread" ? { ...e, via } : e))));
};

describe("privacy-mirror refusals keep the prior tree byte-identical", () => {
  const cases: [string, (t: ReturnType<typeof setup>) => void, RegExp][] = [
    ["an incomplete manifest", (t) => t.setManifest((m) => (m.complete = false)), /^privacy-mirror: capture is not complete$/m],
    ["a failed audit", (t) => t.setManifest((m) => (m.audit.passed = false)), /^privacy-mirror: capture audit did not pass$/m],
    ["an entry from a failed session", (t) => t.setManifest((m) => (m.audit.sessions[0].verdict = "fail")), /^privacy-mirror: entry \w+: session did not pass audit$/m],
    ["a digest mismatch", (t) => fs.appendFileSync(path.join(t.capture, "pages/home.html"), "\n"), /^privacy-mirror: entry home: capture digest mismatch$/m],
    ["unreviewed text found after staging began", (t) => respell(t, "pages/home.html", (h) => h.replace('<main class="feed">', '<main class="feed"><p>Texto longo sem regra nenhuma aqui</p>')), /^privacy-mirror: unreviewed text \(extend the text rules\), nothing written:$/m],
    ["a formatted CPF in captured text", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><span>314.159.265-90</span>")), /^  pages\/home\/index\.html: cpf$/m],
    ["a CNPJ in captured text", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><span>31.415.926/0001-71</span>")), /^  pages\/home\/index\.html: cnpj$/m],
    ["a Pix random key in captured text", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><span>6f1c2d3e-4b5a-4c6d-8e7f-90a1b2c3d4e5</span>")), /^  pages\/home\/index\.html: pix-key$/m],
    ["a Fan token with a long digit run in captured text", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><span>Fan 98765432</span>")), /^  pages\/home\/index\.html: fan-index$/m],
    ["a fan handle glued to a digit", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><span>caiofan2</span>")), /^  pages\/home\/index\.html: identity$/m],
    ["a creator handle in an Angular attribute name", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><div _ngcontent-brisaluar-c1="">x</div>')), /^  pages\/home\/index\.html: identity$/m],
    ["unreviewed text inside a nested shadow root", inShadow("<p>Texto longo sem regra nenhuma aqui</p>"), /^privacy-mirror: unreviewed text \(extend the text rules\), nothing written:$/m],
    ["a CNPJ inside a nested shadow root", inShadow("<span>31.415.926/0001-71</span>"), /^  pages\/home\/index\.html: cnpj$/m],
    ["a fan handle glued to a digit inside a nested shadow root", inShadow("<span>caiofan2</span>"), /^  pages\/home\/index\.html: identity$/m],
    ["a creator handle in an Angular attribute name inside a nested shadow root", inShadow('<div _ngcontent-brisaluar-c1="">x</div>'), /^  pages\/home\/index\.html: identity$/m],
    ["a creator handle in an Angular selector", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><style>.a[_ngcontent-brisaluar-c1]{color:red}</style>")), /^  pages\/home\/index\.html: identity$/m],
    ["a collected name glued to a digit", (t) => respell(t, "pages/chat.html", (h) => h.replace('</a></main>', '</a><a href="/chat/40000003" class="chat-row"><span class="display-name">Mariana</span></a><span>mariana77</span></main>')), /^  pages\/chat\/index\.html: identity$/m],
    ["a via State that was not captured", viaOf("chat/state-nope"), /^privacy-mirror: entry chat\/state-thread: via chat\/state-nope is not a captured State under the same parent$/m],
    ["a via that names a page", viaOf("chat"), /^privacy-mirror: entry chat\/state-thread: via chat is not a captured State under the same parent$/m],
    ["a via State under another parent", viaOf("home/state-avatar-menu"), /^privacy-mirror: entry chat\/state-thread: via home\/state-avatar-menu is not a captured State under the same parent$/m],
    ["a landing no plan route maps, from a url no plan route maps", (t) => addRedirect(t, "bug-report", "/bug-report-x", "/bugreport", "/bug-report"), /^privacy-mirror: entry bug-report: route not mapped$/m],
    ["a second capture of a page's own url", (t) => addRedirect(t, "accountstatus", "/chat", "/chat", "/accountstatus"), /^privacy-mirror: entries chat and accountstatus both map to chat\/$/m],
    ["a redirected page outside the section table", (t) => addRedirect(t, "nowhere", "/nowhere", "/"), /^privacy-mirror: entry nowhere: page nowhere is outside the section table$/m],
    ["a State with an empty opener", threadOpener(""), /^privacy-mirror: entry chat\/state-thread: no opener$/m],
    ["a tclick opener whose selector matches nothing", threadOpener("tclick a.missing-row (first thread)"), /^privacy-mirror: entry chat\/state-thread: opener matches nothing in its parent$/m],
    ["a captured page outside the section table", (t) => addPages(t, [["nowhere", "/nowhere"]]), /^privacy-mirror: entry nowhere: page nowhere is outside the section table$/m],
    ["a capture whose stylesheets never key dark", (t) => fs.writeFileSync(path.join(t.capture, "static/app.css"), fs.readFileSync(path.join(t.capture, "static/app.css"), "utf8").replace(":root[data-theme=dark] body", "body.other")), /^privacy-mirror: no copied or inline stylesheet keys dark on \[data-theme=dark\] or \.dark-mode$/m],
    ["a digit run in a CSS class with no Vue scope", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><style>.user-98765432{color:red}</style>")), /^  pages\/home\/index\.html: digit-run$/m],
    ["a Vue scope id reused in a plain CSS class", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><style>[data-v-87654321]{}.account-87654321{color:red}</style>")), /^  pages\/home\/index\.html: digit-run$/m],
    ["an 8-digit CSS id selector", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><style>#87654321{color:red}</style>")), /^  pages\/home\/index\.html: digit-run$/m],
    ["a redirected entry changed after audit", (t) => (addPages(t, [["creator-hub", "/creator-hub"]]), addRedirect(t, "notificacao", "/notificacao", "/creator-hub"), fs.appendFileSync(path.join(t.capture, "pages/notificacao.html"), "\n")), /^privacy-mirror: entry notificacao: capture digest mismatch$/m],
    ["a min/max price line other than the reviewed one", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><p>Minimum: € 3.00 - Maximum: € 50.00</p>")), /^privacy-mirror: unreviewed text \(extend the text rules\), nothing written:$/m],
    ["a country name outside a picker", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><span>Hong Kong</span>")), /^privacy-mirror: unreviewed text \(extend the text rules\), nothing written:$/m],
    ["an 8-digit id after # in a CSS selector", (t) => respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><style>a[href$="#20391847"]{color:red}</style>')), /^  pages\/home\/index\.html: digit-run$/m],
    ["an entry on another build", (t) => t.setManifest((m) => (hashed(m)[1].bundle_hash = "otherbuild02")), /^privacy-mirror: entries carry 2 bundle hashes; re-capture on one privacy\.com\.br build$/m],
    ["an entry on another build beside one with no hash", (t) => t.setManifest((m) => ((hashed(m)[1].bundle_hash = ""), (hashed(m)[2].bundle_hash = "otherbuild02"))), /^privacy-mirror: entries carry 2 bundle hashes; re-capture on one privacy\.com\.br build$/m],
  ];
  it.each(cases)("refuses %s", (_, spoil, reason) => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const before = treeBytes(t);
    spoil(t);
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(reason);
    expect(treeBytes(t)).toBe(before);
    expect(fs.existsSync(`${t.out}.tmp`)).toBe(false);
    expect(fs.existsSync(`${t.out}.old`)).toBe(false);
  });
});

describe("privacy-mirror State openers", () => {
  it.each(["tclick main.chat-list a.chat-row (first thread)", "tclick a.chat-row:not(.pinned) on /chat"])("wires a State from the selector of the tclick opener %s", (opener) => {
    const t = setup();
    threadOpener(opener)(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(r.stdout).not.toContain("prose opener");
    expect(t.page("chat/index.html")).toContain('<a href="/privacy-manager/chat/state-thread" class="chat-row" target="_top">');
  });

  it("wires a tclick opener whose attribute value holds words", () => {
    const t = setup();
    respell(t, "pages/chat.html", (h) => h.replace('class="chat-row">', 'class="chat-row" aria-label="Open menu">'));
    threadOpener('tclick a.chat-row[aria-label="Open menu"]')(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(r.stdout).not.toContain("prose opener");
    expect(t.page("chat/index.html")).toContain('<a href="/privacy-manager/chat/state-thread" class="chat-row" aria-label="Open menu" target="_top">');
  });

  it.each(["Statement tab, second select", "tclick a.chat-row:not(.a .b)", "tclick Live tab", "tclick menu button"])("publishes a State with the prose opener %s as a deep link only, counted and still reconciled", (opener) => {
    const t = setup();
    threadOpener(opener)(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(r.stdout.split("\n")).toContain("  states with a prose opener, deep link only: 1");
    expect(filesUnder(path.join(t.out, "pages"))).toEqual(PAGES);
    expect(t.page("chat/index.html")).not.toContain("/privacy-manager/chat/state-thread");
    expect(t.page("chat/state-thread.html")).toMatch(/<body[^>]*><a class="oi-state-backdrop" href="\/privacy-manager\/chat" target="_top" aria-label="Close"><\/a>/);
    expect(t.page("chat/state-thread.html")).not.toContain('aria-label="Toggle"');
    expect(fs.readFileSync(path.join(t.lib, "privacy-mirror-pages.ts"), "utf8")).toContain('  "chat/state-thread": "chat/state-thread.html",\n');
    const c = t.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
  });
});

describe("privacy-mirror States that share an opener", () => {
  it("lists a second State opened by the same control from the same page as a redirect to the first, with no page and no covered link of its own", () => {
    const t = setup();
    const opener = "header.privacy-header button.avatar-trigger img";
    addCaptured(t, [{ id: "home/state-main-menu", kind: "state", url: "/", parent: "home", opener: "Menu principal" }], [{ id: "home/state-main-menu", from: "pages/home/state-avatar-menu.html", url: "https://privacy.com.br/", base: "home/state-avatar-menu", opener }]);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).toEqual(PAGES);
    const home = t.page("home/index.html");
    expect(home.match(/class="oi-state-link" href="\/privacy-manager\/home\/state-avatar-menu"/g)).toHaveLength(1);
    expect(home).not.toContain("state-main-menu");
    expect(t.page("home/state-post-create.html")).not.toContain("state-main-menu");
    const table = fs.readFileSync(path.join(t.lib, "privacy-mirror-pages.ts"), "utf8");
    expect(table.split("PRIVACY_MIRROR_REDIRECTS")[1]).toContain('  "home/state-main-menu": "home/state-avatar-menu.html",\n');
    expect(t.check().status).toBe(0);
  });

  it("fails a via State listed before its via State when that one becomes a redirect whose target lacks the opener", () => {
    const t = setup();
    addCaptured(
      t,
      [
        { id: "home/state-sub", kind: "state", url: "/", parent: "home", via: "home/state-main-menu", opener: "Publicar" },
        { id: "home/state-main-menu", kind: "state", url: "/", parent: "home", opener: "Menu principal" },
      ],
      [
        { id: "home/state-sub", from: "pages/home/state-post-create.html", url: "https://privacy.com.br/", base: "home/state-post-create", opener: "button.dialog-submit" },
        { id: "home/state-main-menu", from: "pages/home/state-post-create.html", url: "https://privacy.com.br/", base: "home/state-avatar-menu", opener: "header.privacy-header button.avatar-trigger img" },
      ],
    );
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^privacy-mirror: entry home\/state-sub: opener matches nothing in home\/state-avatar-menu, the State its via home\/state-main-menu redirects to$/m);
  });
});

const planEdit = (id: string, fields: object) => (t: ReturnType<typeof setup>) => {
  const plan = path.join(t.capture, "mirror_plan.json");
  fs.writeFileSync(plan, JSON.stringify(JSON.parse(fs.readFileSync(plan, "utf8")).map((e: { id: string }) => (e.id === id ? { ...e, ...fields } : e))));
};
const redirectsOf = (t: ReturnType<typeof setup>) => fs.readFileSync(path.join(t.lib, "privacy-mirror-pages.ts"), "utf8").split("PRIVACY_MIRROR_REDIRECTS")[1];
const POST_CLOSE = '<button type="button" class="dialog-close">Fechar</button>';

describe("privacy-mirror plan wires and sames", () => {
  it("wires a State whose capture opener is prose from the plan's wire selector", () => {
    const t = setup();
    postOpener("Nova publicação")(t);
    planEdit("home/state-post-create", { wire: "header.privacy-header button.new-post" })(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(r.stdout).not.toContain("prose opener");
    expect(t.page("home/index.html")).toContain('<button type="button" class="new-post"><a class="oi-state-link" href="/privacy-manager/home/state-post-create" target="_top" aria-label="Open"></a>');
    expect(t.check().status).toBe(0);
  });

  it.each([
    ["header.privacy-header button.new-post", "header.privacy-header button.new-post", "plan wire set but the capture opener is already a selector"],
    ["Nova publicação", "the new post button", "plan wire is not a plain selector"],
    ["Nova publicação", "main.feed button.nope", "opener matches nothing in its parent"],
  ])("refuses capture opener %j with plan wire %j", (opener, wire, why) => {
    const t = setup();
    postOpener(opener)(t);
    planEdit("home/state-post-create", { wire })(t);
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toContain(`entry home/state-post-create: ${why}`);
  });

  it("lists a State the plan marks same as another captured State as a redirect to it, with no page of its own", () => {
    const t = setup();
    planEdit("home/state-post-create", { same: "home/state-avatar-menu" })(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).not.toContain("home/state-post-create.html");
    expect(redirectsOf(t)).toContain('  "home/state-post-create": "home/state-avatar-menu.html",\n');
    expect(t.page("home/index.html")).not.toContain("/privacy-manager/home/state-post-create");
    expect(t.check().status).toBe(0);
  });

  it("refuses a plan same that names no captured entry", () => {
    const t = setup();
    planEdit("home/state-post-create", { same: "home/state-nope" })(t);
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toContain("entry home/state-post-create: plan same home/state-nope is not a captured page");
  });

  it.each([
    ["an open dropdown", '<div class="el-popper" style="display: none;"></div>', '<div class="el-popper" style="z-index: 2001;"></div>', "z-index: 2001"],
    ["a selected tag", '<span class="filter-tag"></span>', '<span class="filter-tag is-selected"></span>', "filter-tag is-selected"],
    ["an active pill", '<button type="button" class="pill"></button>', '<button type="button" class="pill is-active"></button>', "pill is-active"],
  ])("keeps a State that differs from the page it opens from only by %s inside a declarative shadow root as its own page", (_, before, after, mark) => {
    const t = setup();
    const bell = '<button type="button" class="bell"></button>';
    const shadow = (x: string) => `<main class="feed">${bell}<x-f><template shadowrootmode="open">${x}</template></x-f>`;
    addCaptured(t, [{ id: "home/state-bell", kind: "state", url: "/", parent: "home", opener: "Sino", wire: "main.feed button.bell" }], [{ id: "home/state-bell", from: "pages/home.html", url: "https://privacy.com.br/", base: "home/state-avatar-menu", opener: "Sino" }]);
    respell(t, "pages/home.html", (h) => h.replace('<main class="feed">', shadow(before)));
    respell(t, "pages/home/state-bell.html", (h) => h.replace('<main class="feed">', shadow(after)));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).toContain("home/state-bell.html");
    expect(t.page("home/state-bell.html")).toContain(mark);
    expect(t.page("home/index.html")).not.toContain(mark);
    expect(t.page("home/index.html")).toContain('<button type="button" class="bell"><a class="oi-state-link" href="/privacy-manager/home/state-bell" target="_top" aria-label="Open"></a>');
    expect(redirectsOf(t)).not.toContain("home/state-bell");
    expect(t.check().status).toBe(0);
  });

  it("wires a plan same's wire from the parent to the same target, and from sibling States, linking nothing to itself", () => {
    const t = setup();
    postOpener("Nova publicação")(t);
    planEdit("home/state-post-create", { same: "home/state-avatar-menu", wire: "header.privacy-header button.new-post" })(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(filesUnder(path.join(t.out, "pages"))).not.toContain("home/state-post-create.html");
    expect(redirectsOf(t)).toContain('  "home/state-post-create": "home/state-avatar-menu.html",\n');
    expect(t.page("home/index.html")).toContain('<button type="button" class="new-post"><a class="oi-state-link" href="/privacy-manager/home/state-avatar-menu" target="_top" aria-label="Open"></a>');
    expect(t.check().status).toBe(0);
  });

  it("wires a plan same onto the parent itself only from sibling States", () => {
    const t = setup();
    postOpener("Nova publicação")(t);
    planEdit("home/state-post-create", { same: "home", wire: "header.privacy-header button.new-post" })(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(redirectsOf(t)).toContain('  "home/state-post-create": "home/index.html",\n');
    expect(t.page("home/index.html")).not.toMatch(/class="new-post"><a /);
    expect(t.page("home/state-avatar-menu.html")).toContain('<button type="button" class="new-post"><a class="oi-state-link" href="/privacy-manager/home" target="_top" aria-label="Open"></a>');
    expect(t.check().status).toBe(0);
  });

  it.each([
    [{ same: "home/state-avatar-menu", via: "home/state-avatar-menu" }, "plan same and via together"],
    [{ same: "home/state-avatar-menu", wire: "main.feed button.nope" }, "plan wire matches nothing in its parent"],
  ])("refuses plan fields %j", (fields, why) => {
    const t = setup();
    postOpener("Nova publicação")(t);
    planEdit("home/state-post-create", fields)(t);
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toContain(`entry home/state-post-create: ${why}`);
  });

  it("refuses a plan same whose target is itself a same row", () => {
    const t = setup();
    planEdit("home/state-avatar-menu", { same: "home" })(t);
    planEdit("home/state-post-create", { same: "home/state-avatar-menu" })(t);
    const r = t.generate();
    expect(r.status).toBe(1);
    expect(r.stderr).toContain("entry home/state-post-create: plan same home/state-avatar-menu is itself a same row");
  });

  it("wires no close inside a hidden part of a State", () => {
    const t = setup();
    respell(t, "pages/home/state-post-create.html", (h) => h.replace(POST_CLOSE, `${POST_CLOSE}<div hidden="">${POST_CLOSE}</div><div style="display: none">${POST_CLOSE}</div>`));
    expect(t.generate().status).toBe(0);
    const dialog = t.page("home/state-post-create.html");
    expect(dialog.match(/aria-label="Close"/g)).toHaveLength(2);
    expect(dialog).toMatch(/<div hidden=""><button type="button" class="dialog-close">[^<]*<\/button><\/div><div style="display: none"><button type="button" class="dialog-close">[^<]*<\/button><\/div>/);
  });

  it("wires a dialog State's back arrow as its close and gives it no body backdrop when it has no overlay; with no close or back it keeps the body backdrop", () => {
    const back = '<div class="page-header__back-button"><svg class="svg-inline--fa fa-arrow-left" aria-hidden="true"></svg></div>';
    const t = setup();
    respell(t, "pages/home/state-post-create.html", (h) => h.replace('<div data-state="open" class="dialog-overlay"></div>', "").replace(POST_CLOSE, back));
    expect(t.generate().status).toBe(0);
    const dialog = t.page("home/state-post-create.html");
    expect(dialog).not.toContain('class="oi-state-backdrop"');
    expect(dialog).toContain('<div class="page-header__back-button"><a class="oi-state-link" href="/privacy-manager/home" target="_top" aria-label="Close"></a>');
    const bare = setup();
    respell(bare, "pages/home/state-post-create.html", (h) => h.replace('<div data-state="open" class="dialog-overlay"></div>', "").replace(POST_CLOSE, ""));
    expect(bare.generate().status).toBe(0);
    expect(bare.page("home/state-post-create.html")).toMatch(/<body[^>]*><a class="oi-state-backdrop" href="\/privacy-manager\/home" target="_top" aria-label="Close"><\/a>/);
  });

  it("gives a State opened by a selected tab no backdrop, only its toggle", () => {
    const t = setup();
    const tab = '<div role="tablist"><div role="tab" aria-selected="true"><button type="button" class="tab-new">Nova</button></div></div>';
    for (const f of ["home", "home/state-post-create"]) respell(t, `pages/${f}.html`, (h) => h.replace(NEW_POST, `${NEW_POST}${tab}`));
    postOpener("div[role=tablist] button.tab-new")(t);
    expect(t.generate().status).toBe(0);
    const dialog = t.page("home/state-post-create.html");
    expect(dialog).not.toContain('class="oi-state-backdrop"');
    expect(dialog).toContain('<button type="button" class="tab-new"><a class="oi-state-link" href="/privacy-manager/home" target="_top" aria-label="Toggle"></a>');
  });
});

describe("privacy-mirror wire labels", () => {
  it("scrubs a captured anchor that only carries a wire's class like any other in its region", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace(NEW_POST, `${NEW_POST}<div class="note"><a class="oi-state-link" href="/" title="Fechar janela" aria-label="Fechar janela">Fechar</a></div>`));
    expect(t.generate().status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).not.toContain("Fechar janela");
    expect(home).toMatch(/<div class="note"><a class="oi-state-link"[^>]* title="Lorem ipsum" aria-label="Lorem ipsum"[^>]*>Lorem ipsum<\/a><\/div>/);
  });

  it("links privacy.com.br's header logo button home on every page, and leaves a logo that is already a link alone", () => {
    const t = setup();
    const logo = '<div id="privacy-header--logo-button" class="privacy-header--logo" role="button" tabindex="0">Privacy</div>';
    for (const f of ["chat", "home/state-avatar-menu"]) respell(t, `pages/${f}.html`, (h) => h.replace('<a href="/" class="logo">Privacy</a>', logo));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const wired = '<div id="privacy-header--logo-button" class="privacy-header--logo" role="button" tabindex="0"><a class="oi-state-link" href="/privacy-manager/home" target="_top" aria-label="Home"></a>';
    expect(t.page("chat/index.html")).toContain(wired);
    expect(t.page("home/state-avatar-menu.html")).toContain(wired);
    expect(t.page("home/index.html")).not.toContain('aria-label="Home"');
    expect(t.check().status).toBe(0);
  });

  it("links the top bar's home State openers on every other page, once on home and as the toggle in the State itself", () => {
    const t = setup();
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const opened = (cls: string, to: string) => `<button type="button" class="${cls}"${cls === "avatar-trigger" ? ' aria-haspopup="menu" aria-expanded="false"' : ""}><a class="oi-state-link" href="/privacy-manager/home/${to}" target="_top" aria-label="Open"></a>`;
    for (const f of ["chat/index.html", "chat/state-thread.html", "profile/index.html"]) {
      expect(t.page(f)).toContain(opened("avatar-trigger", "state-avatar-menu"));
      expect(t.page(f)).toContain(opened("new-post", "state-post-create"));
    }
    expect(t.page("home/index.html").match(/href="\/privacy-manager\/home\/state-avatar-menu"/g)).toHaveLength(1);
    expect(t.page("home/state-avatar-menu.html")).not.toContain('href="/privacy-manager/home/state-avatar-menu"');
    expect(t.check().status).toBe(0);
  });

  it("keeps a wire's own aria-label inside a region whose text is replaced", () => {
    const t = setup();
    respell(t, "pages/home/state-post-create.html", (h) => h.replace('<button type="button" class="dialog-close">Fechar</button>', '<div class="note"><button type="button" class="dialog-close">Fechar</button></div>'));
    expect(t.generate().status).toBe(0);
    expect(t.page("home/state-post-create.html")).toContain('<div class="note"><button type="button" class="dialog-close"><a class="oi-state-link" href="/privacy-manager/home" target="_top" aria-label="Close"></a>Lorem ipsum</button></div>');
  });
});

const NEW_POST = '<button type="button" class="new-post">Nova publicação</button>';
const LINK_STYLE = "<style>.oi-state-link{position:absolute;top:0;right:0;bottom:0;left:0;z-index:3}:has(> .oi-state-link){position:relative}</style>";
const postOpener = (opener: string) => (t: ReturnType<typeof setup>) => t.setManifest((m) => ((m.entries.find((e) => e.id === "home/state-post-create") as { opener?: string }).opener = opener));

describe("privacy-mirror captured stylesheet imports", () => {
  const COMPONENTS = "https://modules.privacy.com.br/styles/privacy.components.css";
  const addAssets = (t: ReturnType<typeof setup>, rows: [string, string][]) => {
    const m = JSON.parse(fs.readFileSync(path.join(t.capture, "manifest.json"), "utf8"));
    rows.forEach(([url, css], i) => {
      const file = `static/imported-${i}.css`;
      fs.writeFileSync(path.join(t.capture, file), css);
      m.assets.push({ url, file });
    });
    fs.writeFileSync(path.join(t.capture, "manifest.json"), JSON.stringify(m));
  };
  const homeWith = (t: ReturnType<typeof setup>, edit: (h: string) => string) => {
    respell(t, "pages/home.html", edit);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.check().status).toBe(0);
    return t.page("home/index.html");
  };
  const cardStyle = (css: string) => (h: string) => h.replace("<style>.card{color:#333}</style>", `<style>${css}.card{color:#333}</style>`);
  const LINK = /<link rel="stylesheet" href="\/privacy-mirror\/static\/fixturebuild01\/([a-p]{12}\.css)">/g;
  const linked = (t: ReturnType<typeof setup>, home: string) => [...home.matchAll(LINK)].map((m) => fs.readFileSync(path.join(t.out, "static/fixturebuild01", m[1]), "utf8"));
  const shadowHead = (home: string) => home.match(/<privacy-web-card><template shadowrootmode="open">((?:<link [^>]*>)*)<style>([^<]*)<\/style>/)!;

  it("links a shadow root's @import to its captured sheet in the build, the sheet's nested @import inlined under its media and a conditioned import inlined in place", () => {
    const t = setup();
    addAssets(t, [
      [COMPONENTS, '@charset "UTF-8";@import url("nested.css") screen;.pc-avatar{width:40px}'],
      ["https://modules.privacy.com.br/styles/nested.css", ".pc-nested{margin:0}"],
      ["https://modules.privacy.com.br/styles/layered.css", '@charset "UTF-8";.pc-layered{margin:0}'],
    ]);
    const home = homeWith(t, cardStyle(`@charset "UTF-8";@import "${COMPONENTS}";@import url(https://modules.privacy.com.br/styles/layered.css) layer(base) screen;`));
    const [, links, style] = shadowHead(home);
    expect(linked(t, links)).toEqual(['@charset "UTF-8";@media screen{.pc-nested{margin:0}}.pc-avatar{width:40px}']);
    expect(style).toBe('@charset "UTF-8";@layer base{@media screen{.pc-layered{margin:0}}}.card{color:#333}');
    expect(home).not.toMatch(/@import|modules\.privacy/);
  });

  it("drops an @import with no captured sheet and keeps the rest of its style", () => {
    const t = setup();
    const home = homeWith(t, cardStyle('@import"https://fonts.googleapis.com/css2?family=Inter:wght@400";@import url(https://cdn.example.com/x.css) print;'));
    expect(shadowHead(home).slice(1)).toEqual(["", ".card{color:#333}"]);
    expect(home).not.toMatch(/@import|googleapis|example\.com/);
  });

  it("drops a captured @import whose condition holds a url(), so no remote url survives inside its wrapper", () => {
    const t = setup();
    addAssets(t, [["https://modules.privacy.com.br/styles/layered.css", ".pc-layered{margin:0}"]]);
    const home = homeWith(t, cardStyle('@import url(https://modules.privacy.com.br/styles/layered.css) supports(background:url(https://cdn.example.com/a.png));@import "https://modules.privacy.com.br/styles/layered.css" screen and (min-width:1px), url(https://cdn.example.com/b);'));
    expect(shadowHead(home).slice(1)).toEqual(["", ".card{color:#333}"]);
    expect(home).not.toMatch(/@import|example\.com|pc-layered/);
  });

  it("links a light-DOM stylesheet on another origin to its captured copy in the build", () => {
    const t = setup();
    addAssets(t, [["https://cdnjs.cloudflare.com/ajax/libs/bootstrap/5.2.3/css/bootstrap.min.css", ".d-flex{display:flex!important}"]]);
    const home = homeWith(t, (h) => h.replace("<title>", '<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/bootstrap/5.2.3/css/bootstrap.min.css" crossorigin="anonymous"><title>'));
    expect(linked(t, home)).toContain(".d-flex{display:flex!important}");
    expect(home).not.toContain("cdnjs");
  });

  it("picks the copy versioned with the manifest build, else the unversioned one, over other versions", () => {
    const t = setup();
    const OTHER = "https://modules.privacy.com.br/styles/other.css";
    addAssets(t, [
      [`${COMPONENTS}?v=fixturebuild01`, ".cur{color:red}"],
      [`${COMPONENTS}?v=20261130172619`, ".old{color:red}"],
      [COMPONENTS, ".plain{color:red}"],
      [OTHER, ".other-plain{color:red}"],
      [`${OTHER}?v=20261130172619`, ".other-old{color:red}"],
    ]);
    const home = homeWith(t, cardStyle(`@import "${COMPONENTS}?v=20261130172619";@import "${OTHER}" print;`));
    const [, links, style] = shadowHead(home);
    expect(linked(t, links)).toEqual([".cur{color:red}"]);
    expect(style).toBe("@media print{.other-plain{color:red}}.card{color:#333}");
  });
});

describe("privacy-mirror declarative shadow roots", () => {
  it("hides privacy.com.br's tab bar from first paint but its prominent Post item: a hide style in each shadow root that holds it, none elsewhere, and the float wrapper zero-height and the top bar lifted in the head overrides", () => {
    const t = setup();
    const HIDE = "<style>.pwt-tab-bar{visibility:hidden!important;background:none!important;border:0!important;box-shadow:none!important}.pwt-tab-bar__item--prominent{visibility:visible!important}</style>";
    const bar = '<div class="pwt-tab-bar"><nav class="pwt-tab-bar__nav" aria-label="Primary"><button type="button" class="pwt-tab-bar__item">Feed</button></nav></div>';
    const float = `<div id="float-menu--wrapper"><x-float><template shadowrootmode="open"><div class="menu-container"><x-drawer><template shadowrootmode="open"><p class="drawer">Lorem ipsum</p></template></x-drawer>${bar}</div></template></x-float></div>`;
    respell(t, "pages/home.html", (h) => h.replace(NEW_POST, `${NEW_POST}${float}`));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain(`<x-float><template shadowrootmode="open">${HIDE}<div class="menu-container"><x-drawer><template shadowrootmode="open"><p class="drawer">`);
    expect(home.split(HIDE)).toHaveLength(2);
    expect(home).toMatch(/<style id="privacy-mirror-overrides">[^<]*#float-menu--wrapper\{height:0!important\}[^<]*<\/style><\/head>/);
    expect(home).toMatch(/<style id="privacy-mirror-overrides">[^<]*header\.privacy-header\{z-index:11!important\}/);
    expect(t.page("chat/index.html")).toMatch(/<style id="privacy-mirror-overrides">[^<]*#float-menu--wrapper\{height:0!important\}/);
    expect(t.page("chat/index.html")).not.toContain(HIDE);
    expect(t.check().status).toBe(0);
  });

  it("wires a State whose opener sits in a nested shadow root, its toggle and close there and a sibling State's opener, each root holding a link carrying the link style", () => {
    const t = setup();
    const nested = '<x-new><template shadowrootmode="open"><x-in><template shadowrootmode="open"><button type="button" class="shadow-new">Nova publicação</button></template></x-in></template></x-new>';
    for (const f of ["home", "home/state-avatar-menu", "home/state-post-create"]) respell(t, `pages/${f}.html`, (h) => h.replace(NEW_POST, nested));
    respell(t, "pages/home/state-post-create.html", (h) => h.replace('<button type="button" class="dialog-close">Fechar</button>', '<x-foot><template shadowrootmode="open"><button type="button" class="dialog-close">Fechar</button></template></x-foot>'));
    postOpener("button.shadow-new")(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const wired = (href: string, label: string) => `<x-new><template shadowrootmode="open"><x-in><template shadowrootmode="open">${LINK_STYLE}<button type="button" class="shadow-new"><a class="oi-state-link" href="${href}" target="_top" aria-label="${label}"></a>Nova publicação</button></template></x-in></template></x-new>`;
    expect(t.page("home/index.html")).toContain(wired("/privacy-manager/home/state-post-create", "Open"));
    expect(t.page("home/state-avatar-menu.html")).toContain(wired("/privacy-manager/home/state-post-create", "Open"));
    const dialog = t.page("home/state-post-create.html");
    expect(dialog).toContain(wired("/privacy-manager/home", "Toggle"));
    expect(dialog).toContain(`<x-foot><template shadowrootmode="open">${LINK_STYLE}<button type="button" class="dialog-close"><a class="oi-state-link" href="/privacy-manager/home" target="_top" aria-label="Close"></a>Fechar</button></template></x-foot>`);
    expect(t.check().status).toBe(0);
  });

  it("puts the link inside the shadow root, sized by :host, when the opener is the shadow host", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace(NEW_POST, '<x-host role="button"><template shadowrootmode="open"><span>Nova publicação</span></template></x-host>'));
    postOpener("x-host")(t);
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("home/index.html")).toContain(`<x-host role="button"><template shadowrootmode="open">${LINK_STYLE.replace("</style>", ":host{position:relative}</style>")}<a class="oi-state-link" href="/privacy-manager/home/state-post-create" target="_top" aria-label="Open"></a><span>Nova publicação</span></template></x-host>`);
  });

  it("drops a closed or plain template with its content and the shadow root attributes it does not review", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) =>
      h.replace('<privacy-web-card><template shadowrootmode="open">', '<x-c><template shadowrootmode="closed"><p class="closed-kept">x</p></template></x-c><template><p class="plain-kept">x</p></template><privacy-web-card><template shadowrootmode="open" shadowrootdelegatesfocus="" shadowrootclonable="">'),
    );
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain('<x-c></x-c><privacy-web-card><template shadowrootmode="open"><style>');
    expect(home).not.toMatch(/closed-kept|plain-kept|<template>|shadowrootdelegatesfocus|shadowrootclonable/);
  });
});

describe("privacy-mirror build hash and --check reconciliation", () => {
  it("reads an entry with an empty bundle hash as the manifest's build and logs how many", () => {
    const t = setup();
    t.setManifest((m) => ((hashed(m)[0].bundle_hash = ""), (hashed(m)[4].bundle_hash = "")));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(r.stdout.split("\n")).toContain("  entries with no bundle hash, read as build fixturebuild01: 2");
    expect(filesUnder(path.join(t.out, "pages"))).toEqual(PAGES);
    expect(fs.readdirSync(path.join(t.out, "static"))).toEqual(["fixturebuild01"]);
    t.setManifest((m) => ((hashed(m)[0].bundle_hash = "fixturebuild01"), (hashed(m)[4].bundle_hash = "fixturebuild01")));
    expect(t.generate().stdout).not.toContain("entries with no bundle hash");
  });

  const LIST = "privacy-mirror-pages.ts";
  const editList = (t: ReturnType<typeof setup>, edit: (s: string) => string) => {
    const file = path.join(t.lib, LIST);
    const before = fs.readFileSync(file, "utf8");
    const after = edit(before);
    expect(after).not.toBe(before);
    fs.writeFileSync(file, after);
  };
  const outsideNav = (t: ReturnType<typeof setup>) => {
    fs.mkdirSync(path.join(t.out, "pages/meeting"));
    fs.copyFileSync(path.join(t.out, "pages/chat/index.html"), path.join(t.out, "pages/meeting/index.html"));
    editList(t, (s) => s.replace('  "profile": {', '  "meeting": {\n    index: "",\n    pages: {\n      "": "Meeting",\n    },\n  },\n  "profile": {').replace('  "profile": "profile/index.html",', '  "meeting": "meeting/index.html",\n  "profile": "profile/index.html",'));
  };
  it.each([
    ["an audited id whose page is not in the table", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace('  "profile": "profile/index.html",', '  "profile": "profile/index.html",\n  "ghost": "home/ghost.html",')), `${LIST}: entry ghost maps to pages/home/ghost.html, which is not a listed page`],
    ["a table page with no audited id", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace('  "home/state-avatar-menu": "home/state-avatar-menu.html",\n', "")), `${LIST}: pages/home/state-avatar-menu.html has no audited manifest entry`],
    ["two audited ids on one page", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace('"home/state-avatar-menu": "home/state-avatar-menu.html"', '"home/state-avatar-menu": "home/state-post-create.html"')), `${LIST}: entries home/state-avatar-menu and home/state-post-create both map to pages/home/state-post-create.html`],
    ["a table page with no HTML file", (t: ReturnType<typeof setup>) => fs.rmSync(path.join(t.out, "pages/home/state-avatar-menu.html")), `${LIST}: pages/home/state-avatar-menu.html is listed but has no file`],
    ["an HTML file with no table page", (t: ReturnType<typeof setup>) => fs.copyFileSync(path.join(t.out, "pages/home/index.html"), path.join(t.out, "pages/home/extra.html")), `pages/home/extra.html: not listed in ${LIST}`],
    ["a table section outside the nav sections", outsideNav, `${LIST}: section meeting is not a nav section, so its pages are not routable`],
    ["two table pages on one HTML file", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace('      "": "Home",\n', '      "": "Home",\n      "index": "Home: Index",\n')), `${LIST}: two pages share pages/home/index.html`],
    ["a redirect onto a page with no audited id", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace("PRIVACY_MIRROR_REDIRECTS: Record<string, string> = {\n", 'PRIVACY_MIRROR_REDIRECTS: Record<string, string> = {\n  "live": "home/ghost.html",\n')), `${LIST}: redirect live lands on pages/home/ghost.html, which has no audited page`],
    ["an id that is both a page and a redirect", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace("PRIVACY_MIRROR_REDIRECTS: Record<string, string> = {\n", 'PRIVACY_MIRROR_REDIRECTS: Record<string, string> = {\n  "home": "chat/index.html",\n')), `${LIST}: entry home is both a page and a redirect`],
    ["an audited id listed twice", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace('  "home/state-avatar-menu": "home/state-avatar-menu.html",', '  "home": "home/state-avatar-menu.html",')), `${LIST}: entry home is listed twice`],
    ["an audited id listed twice, against the generated table", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace('  "home/state-avatar-menu": "home/state-avatar-menu.html",', '  "home": "home/state-avatar-menu.html",')), `${LIST} is not what the generator writes for this tree`],
    ["a redirect listed twice", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace("PRIVACY_MIRROR_REDIRECTS: Record<string, string> = {\n", 'PRIVACY_MIRROR_REDIRECTS: Record<string, string> = {\n  "live": "home/index.html",\n  "live": "chat/index.html",\n')), `${LIST}: redirect live is listed twice`],
    ["a table page its route does not reach", (t: ReturnType<typeof setup>) => editList(t, (s) => s.replace('  "chat": {\n    index: "",', '  "chat": {\n    index: "state-thread",')), `${LIST}: pages/chat/index.html is not routable`],
  ])("fails --check on %s", (_, spoil, problem) => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    expect(t.check().status).toBe(0);
    spoil(t);
    const r = t.check();
    expect(r.status).toBe(1);
    expect(r.stderr.split("\n")).toContain(`  ${problem}`);
  });
});

const IDENTITY = [/brisaluar/i, /brisa\s*luar/i, /40000001/, /caiofan/i, /caio\s*fan/i, /40000002/, /40000003/];

describe("privacy-mirror Identity swap on the synthetic capture", () => {
  it("holds only placeholders in every creator and fan slot, and keys every page by route", () => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    const files = filesUnder(t.out);
    for (const f of files) for (const leak of IDENTITY) expect(f).not.toMatch(leak);
    const table = fs.readFileSync(path.join(t.lib, "privacy-mirror-pages.ts"), "utf8");
    for (const leak of IDENTITY) expect(table).not.toMatch(leak);
    for (const rel of PAGES) {
      const html = t.page(rel);
      for (const leak of IDENTITY) expect(html).not.toMatch(leak);
      for (const [, v] of html.matchAll(/class="display-name">([^<]*)</g)) expect(v).toMatch(/^(?:Your Model|Fan [1-9]\d{0,2})$/);
      for (const [, v] of html.matchAll(/class="username">([^<]*)</g)) expect(v).toMatch(/^@(?:yourmodel|fan[1-9]\d{0,2})$/);
      for (const [, v] of html.matchAll(/<img [^>]*alt="([^"]*)"/g)) expect(v).toMatch(/^(?:|Your Model|Fan [1-9]\d{0,2})$/);
      for (const [img] of html.matchAll(/<img [^>]*>/g)) expect(img).toContain('src="/privacy-mirror/static/fixturebuild01/oi-blank.png"');
      expect(html).toContain('alt="Your Model" data-oi-avatar=""');
    }
    expect(t.page("profile/index.html")).toContain('<img src="/privacy-mirror/static/fixturebuild01/oi-blank.png" alt="" data-oi-banner="">');
    expect(t.page("chat/state-thread.html")).toContain('<span class="display-name">Fan 1</span>');
  });

  it("keeps every pt-BR string the scrub does not own verbatim and in capture order, digits included", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>2 de dezembro</span><span>09:30</span><span>3 mensagens</span><span>Saldo liberado</span>"));
    expect(t.generate().status).toBe(0);
    const owned = new Set(["Brisa Luar", "@brisaluar", "Caio Fan", "Oi, tudo bem?", "Obrigada pelo mimo", "Fotos novas toda semana para quem assina", "Rascunho antigo", "Dica do dia", "3", "1.234 seguidores", "19,90", "7,50"]);
    const sources: Record<string, string> = { "home/index.html": "home", "home/state-avatar-menu.html": "home/state-avatar-menu", "home/state-post-create.html": "home/state-post-create", "profile/index.html": "profile", "chat/index.html": "chat", "chat/state-thread.html": "chat/state-thread" };
    for (const [rel, src] of Object.entries(sources)) {
      const want = textsOf(fs.readFileSync(path.join(t.capture, "pages", `${src}.html`), "utf8")).filter((x) => !owned.has(x) && !/R\$/.test(x));
      expect(want.length).toBeGreaterThan(5);
      const got = textsOf(t.page(rel));
      let at = 0;
      for (const w of want) {
        const i = got.indexOf(w, at);
        expect(i, `${rel}: ${w}`).toBeGreaterThanOrEqual(0);
        at = i + 1;
      }
    }
    expect(t.page("home/state-post-create.html")).toContain('placeholder="Escreva algo"');
    expect(t.page("home/index.html")).toContain("<span>2 de dezembro</span><span>09:30</span><span>3 mensagens</span>");
  });

  it("swaps a short creator handle on word boundaries only and fakes only sensitive digits", () => {
    const t = setup();
    renameCreator(t, "ana");
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Banana</span><span>semanas</span><div>Oi @ana</div><div>ana_fotos</div><div>ana77</div><div>Total 9.876,54</div><div>CPF 27182818205.001</div><span>Saldo liberado</span>"));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain("<span>Banana</span><span>semanas</span><div>Oi @yourmodel</div><div>yourmodel_fotos</div><div>yourmodel77</div>");
    expect(home).toContain("<div>Total 1.123,12</div><div>CPF 12345678901.123</div>");
    expect(home).not.toMatch(/yourmodelna|9\.876,54|27182818205/);
    expect(t.page("profile/index.html")).toContain("@yourmodel");
  });

  it("drops a captured SVG geometry attribute holding a CPF, cuts long fractions to 4 places (logo paths stay drawn) and keeps plain geometry", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><svg viewBox="0 0 27182818205 24"><path d="M0 0h24v24H0z"></path></svg><svg viewBox="0 0 .27182818205 24"><path d="M1.12345678901 2L3.5 4"></path></svg>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).not.toContain("27182818205");
    expect(home).toContain('<svg><path d="M0 0h24v24H0z"></path></svg><svg viewBox="0 0 .2718 24"><path d="M1.1234 2L3.5 4"></path></svg>');
  });

  it("fakes every number outside the verbatim list (dates, times, short counts)", () => {
    const t = setup();
    const spoil = ["Tel 00 91234-5678", "Celular: 91234-5678", "Zap 00 9 1234-5678", "CEP 27182-818", "RG 31.415.926-5", "Agência 2718", "Conta 28182-8", "Saldo 2718,28", "CPF 314 159 265 90", "314.159", ".265-90", "Gorjeta R$5", "R$ 49", "R$ 10", "DN 15/03/1990", "PIX ٢٧١٨٢٨١٨٢٠٥", "87654321", "9 R$ 49"];
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", `<span>Saldo liberado</span>${spoil.map((v) => `<div>${v}</div>`).join("")}`));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const want = ["Tel 00 12345-1234", "Celular: 12345-1234", "Zap 00 1 1234-1234", "CEP 12345-123", "RG 12.123.123-1", "Agência 1234", "Conta 12345-1", "Saldo 1234,12", "CPF 123 123 123 12", "123.123", ".123-12", "Gorjeta R$1", "R$ 12", "R$ 12", "DN 12/12/1234", "PIX 12345678901", "12345678", "9 R$ 12"];
    expect(t.page("home/index.html")).toContain(want.map((v) => `<div>${v}</div>`).join(""));
  });

  it("fakes digits in value and content attributes", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><select><option value="00 91234-5678">Telefone</option><option value="314 159 265 90">CPF</option></select><button type="button" value="00 91234-5678">Pix</button><ol><li value="98765">x</li></ol>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain('<select><option value="00 12345-1234">Telefone</option><option value="123 123 123 12">CPF</option></select><button type="button" value="00 12345-1234">Pix</button><ol><li value="12345">x</li></ol>');
  });

  it("keeps 8-decimal stylesheet percentages", () => {
    const t = setup();
    fs.appendFileSync(path.join(t.capture, "static/app.css"), ".col-4{flex:0 0 33.33333333%}");
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><style>.col-6{flex:0 0 33.33333333%}</style><div style="width:33.33333333%">x</div>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const dir = path.join(t.out, "static/fixturebuild01");
    const css = fs.readdirSync(dir).filter((f) => f.endsWith(".css")).map((f) => fs.readFileSync(path.join(dir, f), "utf8")).join("");
    expect(css).toContain("33.33333333%");
    expect(t.page("home/index.html")).toContain('<div style="width:33.33333333%">x</div>');
  });

  it("renames UUID ids and their in-document references to unique fake ids", () => {
    const t = setup();
    const refs = (id: string) => `<label for="${id}">Nome</label><input id="${id}" type="checkbox"><div aria-labelledby="${id}">x</div>`;
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", `<span>Saldo liberado</span>${UUID_ICON}${uuidIcon(UUID_2)}${refs(UUID_3)}`));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain(`${uuidIcon(fakeUuid(1))}${uuidIcon(fakeUuid(2))}${refs(fakeUuid(3))}`);
    for (const id of [UUID_ID, UUID_2, UUID_3]) expect(home).not.toContain(id);
  });

  it.each([
    ["prefixed SVG ids and their url() references", (id: string) => `<svg viewBox="0 0 24 24"><defs><clipPath id="clip-${id}"><rect width="24" height="24"></rect></clipPath></defs><g clip-path="url(#clip-${id})"><path d="M0 0h24v24H0z"></path></g></svg>`],
    ["a UUID id referenced from style text", (id: string) => `<style>.p{fill:url(#${id})}</style><svg viewBox="0 0 24 24"><defs><linearGradient id="${id}"></linearGradient></defs><rect class="p" width="24" height="24"></rect></svg>`],
  ])("keeps natural markup: %s", (_what, markup) => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", `<span>Saldo liberado</span>${markup(UUID_ID)}`));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("home/index.html")).toContain(markup(fakeUuid(1)));
    expect(t.check().status).toBe(0);
  });

  const NG_PAGE = (host: string, content: string) =>
    `<style>.a[_ngcontent-ng-c${content}]{color:red}[_nghost-ng-c${host}]{display:block}</style><div _nghost-ng-c${host}=""><p class="a" _ngcontent-ng-c${content}="">Olá</p><span style="grid-area:[_ngcontent-ng-c${content}]" _ngcontent-ng-c${host}="">x</span></div>`;

  it("remaps long Angular style ids to short generator ids, names and selectors alike", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", `<span>Saldo liberado</span>${NG_PAGE("40000001", "1132456789")}`));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain(NG_PAGE("1", "2"));
    expect(home).not.toMatch(/\d{8,}/);
    expect(t.check().status).toBe(0);
  });

  it("drops a captured first-run tour or push prompt, light DOM or shadow root, so it cannot cover the page", () => {
    const t = setup();
    const tour = '<div class="onboarding-tour" role="dialog" aria-modal="true"><button class="onboarding-tour__close">Fechar</button></div>';
    const push = '<div class="push-banner" role="dialog" aria-label="Want to get notifications?"><button type="button" class="push-banner__cta">Ativar</button></div>';
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", `<span>Saldo liberado</span>${tour}<x-hub><template shadowrootmode="open"><p>Hub</p>${tour}</template></x-hub><div class="onboarding-tour">Dica</div>${push}<div class="push-banner">Aviso</div>`));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).not.toMatch(/onboarding-tour__close|push-banner__cta/);
    expect(home).toContain('<x-hub><template shadowrootmode="open"><p>Hub</p></template></x-hub><div class="onboarding-tour">Dica</div><div class="push-banner">Aviso</div>');
    expect(t.check().status).toBe(0);
  });

  it("keeps a Vue scoped-style attribute so its scoped rule still matches, and drops one carrying a value", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><style>.v[data-v-f3a0b56b]{margin-top:48px}</style><p class="v" data-v-f3a0b56b="">Olá</p><p class="w" data-v-0a1b2c3d="x">Oi</p>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const home = t.page("home/index.html");
    expect(home).toContain('<style>.v[data-v-f3a0b56b]{margin-top:48px}</style><p class="v" data-v-f3a0b56b="">Olá</p><p class="w">Oi</p>');
    expect(t.check().status).toBe(0);
  });

  it("maps one Angular suffix to one short id and distinct suffixes to distinct ids", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><i _ngcontent-ng-c123=""></i><i _ngcontent-ng-c12=""></i><i _nghost-ng-c123=""></i><i _ngcontent-app-c12=""></i>'));
    expect(t.generate().status).toBe(0);
    expect(t.page("home/index.html")).toContain('<i _ngcontent-ng-c1=""></i><i _ngcontent-ng-c2=""></i><i _nghost-ng-c1=""></i><i _ngcontent-app-c3=""></i>');
  });

  it("swaps a second email glued to the first", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", "<span>Saldo liberado</span><p>a@x.com+mariana@webmail.example.org</p>"));
    expect(t.generate().status).toBe(0);
    expect(t.page("home/index.html")).not.toContain("mariana@webmail.example.org");
    expect(t.check().status).toBe(0);
  });

  it("keeps both Angular attributes when their short ids swap names", () => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", '<span>Saldo liberado</span><i _ngcontent-ng-c2="" _ngcontent-ng-c1=""></i>'));
    expect(t.generate().status).toBe(0);
    expect(t.page("home/index.html")).toMatch(/<i (?=[^>]*_ngcontent-ng-c1="")(?=[^>]*_ngcontent-ng-c2="")[^>]*><\/i>/);
  });

  it("swaps a short name met in a name slot everywhere it appears, so Mariana never survives", () => {
    const t = setup();
    respell(t, "pages/chat.html", (h) => h.replace('</a></main>', '</a><a href="/chat/40000003" class="chat-row"><span class="display-name">Mariana</span></a></main>'));
    respell(t, "pages/home/state-avatar-menu.html", (h) => h.replace('<div role="menuitem" class="menu-item">Sair</div>', '<div role="menuitem" class="menu-item">Sair</div><div role="menuitem" class="menu-item">Mariana</div><div role="menuitem" class="menu-item">oi_mariana_fotos</div>'));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    const all = filesUnder(t.out).map((f) => fs.readFileSync(path.join(t.out, f), "utf8")).join("\n");
    expect(all).not.toMatch(/mariana/i);
    expect(t.page("chat/index.html")).toContain('<span class="display-name">Fan 2</span>');
    expect(t.page("home/state-avatar-menu.html")).toContain('<div role="menuitem" class="menu-item">Fan 2</div>');
  });
});

const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");

const PLANTED: [string, string, string][] = [
  ["cpf", "formatted", "314.159.265-90"],
  ["cpf", "bare 11 digits", "27182818205"],
  ["cnpj", "formatted", "31.415.926/0001-71"],
  ["cnpj", "bare 14 digits", "27182818000129"],
  ["email", "Pix email key", "chave.pix@example.com"],
  ["email", "a second email glued to the placeholder", "model@example.com+mariana@webmail.example.org"],
  ["phone", "Pix +55 phone key", "+5500912345678"],
  ["cpf", "Pix CPF key", "Chave Pix: 271.828.182-05"],
  ["pix-key", "Pix random key", "6f1c2d3e-4b5a-4c6d-8e7f-90a1b2c3d4e5"],
  ["phone", "+55 phone", "+55 (00) 91234-5678"],
  ["phone", "local phone", "(00) 91234-5678"],
  ["brl", "BRL thousands", "R$ 1.234,56"],
  ["brl", "BRL cents", "R$\u00a049,90"],
  ["signed-url", "signed CDN query", "/media/a.jpg?Expires=1&Signature=abc&Key-Pair-Id=K"],
  ["signed-url", "token query", "/v/a.mp4?token=abc"],
  ["privacy-host", "API host", "service.privacy.com.br/ping"],
  ["privacy-host", "modules host", "https://modules.privacy.com.br/c.js"],
  ["privacy-host", "socket host", "wss://service-websocket.privacy.com.br/chat/"],
  ["kyc-host", "Sumsub", "https://api.sumsub.com/idensic"],
  ["kyc-host", "Veriff", "saas.veriff.com/v/x"],
  ["kyc-host", "CAF", "cadastro.combateafraude.com"],
  ["kyc-host", "Legitimuz", "//widget.legitimuz.com/w"],
  ["kyc-host", "cadastro.io", "https://cadastro.io/s"],
  ["fan-index", "Fan with a long digit run", "Fan 12345678"],
  ["cpf", "bare CPF before a decimal tail", "CPF: 27182818205.001"],
  ["phone", "+55 phone with a spaced subscriber", "+55 00 9 1234-5678"],
  ["brl", "signed BRL", "R$ \u221249,90"],
  ["brl", "BRL suffix", "49,90 BRL"],
  ["digit-run", "phone without +55", "Tel 00 91234-5678"],
  ["digit-run", "bare mobile", "Celular: 91234-5678"],
  ["digit-run", "spaced mobile", "Zap 00 9 1234-5678"],
  ["digit-run", "CEP", "CEP 27182-818"],
  ["digit-run", "RG", "RG 31.415.926-5"],
  ["digit-run", "spaced CPF", "CPF 314 159 265 90"],
  ["pix-key", "UUID with the fake prefix and a real tail", "12345678-1234-1234-1234-314159265901"],
  ["digit-run", "date of birth", "Nascimento 15/03/1990"],
  ["cpf", "Arabic-Indic digits", "PIX ٢٧١٨٢٨١٨٢٠٥"],
  ["cpf", "digits right after a dot", ".27182818205"],
  ["digit-run", "bare 8 digits", "87654321"],
  ["pix-key", "the fake UUID form in prose", "Pix: 12345678-1234-1234-1234-000000000001"],
  ["pix-key", "a UUID after a hex letter", "a6f1c2d3e-4b5a-4c6d-8e7f-90a1b2c3d4e5"],
];
const nestShadow = (markup: string) => `<x-a><template shadowrootmode="open"><x-b><template shadowrootmode="open">${markup}</template></x-b></template></x-a>`;
const FAKE_JWT = "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.c2ln";
const URL_KINDS = new Set(["signed-url", "privacy-host", "kyc-host"]);
const GEOMETRY_KINDS = new Set(["cpf", "cnpj", "phone"]);
const PLACEMENTS: [string, (v: string) => string, Set<string> | null][] = [
  ["text", (v) => `<p>${esc(v)}</p>`, null],
  ["title", (v) => `<p title="${esc(v)}">x</p>`, null],
  ["option value", (v) => `<select><option value="${esc(v)}">x</option></select>`, null],
  ["href", (v) => `<a href="${esc(v)}">x</a>`, URL_KINDS],
  ["viewBox", (v) => `<svg viewBox="0 0 ${esc(v)} 24"></svg>`, GEOMETRY_KINDS],
  ["path d", (v) => `<svg viewBox="0 0 24 24"><path d="M0 0h${esc(v)}"></path></svg>`, GEOMETRY_KINDS],
  ["nested shadow root text", (v) => nestShadow(`<p>${esc(v)}</p>`), null],
];
const CASES = PLANTED.flatMap(([kind, what, value]) => PLACEMENTS.filter(([, , only]) => !only || only.has(kind)).map(([where, plant]) => [kind, what, where, plant(value)] as const));

describe("privacy-mirror real-capture rules", () => {
  const homeWith = (markup: string) => {
    const t = setup();
    respell(t, "pages/home.html", (h) => h.replace("<span>Saldo liberado</span>", `<span>Saldo liberado</span>${markup}`));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    return t.page("home/index.html");
  };

  it("reads 8-digit hex colours and Vue scope ids in CSS as names, not digit runs", () => {
    const home = homeWith("<style>.a[data-v-03961119]{box-shadow:0 1px 2px #00000040}@keyframes pop-03961119{0%{opacity:0}}.b{background:linear-gradient(#12121200,#121212)}</style>");
    expect(home).toContain("[data-v-03961119]");
    expect(home).toContain("#00000040");
  });

  it("finds the dark key in a style inside a declarative shadow root", () => {
    const t = setup();
    const css = path.join(t.capture, "static/app.css");
    fs.writeFileSync(css, fs.readFileSync(css, "utf8").replace(":root[data-theme=dark] body", "body.other"));
    respell(t, "pages/home.html", (h) => h.replace("<style>.card{color:#333}</style>", "<style>.card{color:#333}[data-theme=dark] .card{color:#eee}</style>"));
    const r = t.generate();
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
    expect(t.page("home/index.html")).toContain("[data-theme=dark] .card{color:#eee}");
  });

  it("a dark-theme logo rule whose image is missing from the capture shows the light logo inverted, not a blank box", () => {
    const home = homeWith('<style>.privacy-header--logo{background-image:url("/gone/logo.svg")}:root[data-theme="dark"] .privacy-header--logo{background-image:url("/gone/logo-dark.svg")}:root[data-theme="dark"] .card-art{background-image:url("/gone/art.svg")}</style>');
    expect(home).toContain(':root[data-theme="dark"] .privacy-header--logo{filter:invert(1) hue-rotate(180deg)}');
    expect(home).toContain(':root[data-theme="dark"] .card-art{background-image:url("/privacy-mirror/static/fixturebuild01/oi-blank.png")}');
  });

  it("blanks the creator's rank on the settings profile card and keeps fan rank badges", () => {
    const home = homeWith('<div class="settings-profile-card__rank"><div class="settings-profile-card__rank-value"><span class="settings-profile-card__rank-number">+123</span><span class="settings-profile-card__rank-degree">°</span></div></div><div class="rank-value"><span class="rank-number">7</span></div>');
    expect(home).toContain('<span class="settings-profile-card__rank-number"></span><span class="settings-profile-card__rank-degree"></span>');
    expect(home).toMatch(/<span class="rank-number">\d<\/span>/);
  });

  it("stills element-plus skeletons in each root without dropping is-animated, whose rule carries the site's dark skeleton colour", () => {
    const home = homeWith('<privacy-web-chat><template shadowrootmode="open"><div class="el-skeleton is-animated"><div class="el-skeleton__item"></div></div></template></privacy-web-chat><div class="el-skeleton is-animated"><div class="el-skeleton__item"></div></div>');
    const still = ".el-skeleton__item{animation:none!important}";
    expect(home).toContain(`<privacy-web-chat><template shadowrootmode="open"><style>${still}</style><div class="el-skeleton is-animated">`);
    expect(home.match(/<head>[\s\S]*<\/head>/)![0]).toContain(`<style>${still}`);
    expect(home.split(still)).toHaveLength(3);
  });

  it("gives avatar placeholders the site's dark skeleton colour in dark mode, in each root that has one", () => {
    const home = homeWith('<privacy-web-feed><template shadowrootmode="open"><div class="avatar-wrapper"><div class="avatar"><img src="https://cdn.example.org/a.jpg" alt=""></div></div></template></privacy-web-feed><div class="post-avatar"><img src="https://cdn.example.org/b.jpg" alt=""></div><div class="avatar-plain"></div>');
    const dark = ":is([data-theme=dark],.dark-mode) [class*=avatar],[class*=avatar].dark-mode{--el-fill-color-light:var(--skeleton-base)}";
    expect(home).toContain(`<privacy-web-feed><template shadowrootmode="open"><style>${dark}</style><div class="avatar-wrapper">`);
    expect(home.match(/<head>[\s\S]*<\/head>/)![0]).toContain(dark);
    expect(home.split(dark)).toHaveLength(3);
  });

  it("passes the reviewed min/max price line", () => {
    expect(homeWith("<p>Minimum: € 2.50 - Maximum: € 40.00</p>")).toMatch(/<p>Minimum: € [\d.]+ - Maximum: € [\d.]+<\/p>/);
  });

  it("passes an IPv4 whose octets are already faked", () => {
    expect(homeWith("<span>IP 84.255.230.11</span>")).toContain("<span>IP 12.123.123.12</span>");
  });

  it("passes the placeholder handle rendered next to a faked count", () => {
    expect(homeWith('<span>@brisaluar</span><span class="followers">1 Superfan</span>')).toContain("<span>@yourmodel</span>");
  });

  it("keeps site words in name slots and profile-like links as text, never people", () => {
    const home = homeWith('<style>.topshare-banner{width:100%}.page-header__help{margin:0}</style><span class="display-name">TopShare</span><a href="/ajuda" title="Ajuda">Help</a><img alt="Camera">');
    expect(home).toContain('<span class="display-name">TopShare</span>');
    expect(home).toContain(">Help</a>");
  });

  it("blanks a device row's location, name and meta like session data", () => {
    const home = homeWith('<div class="device-card"><p class="device-name">Chrome</p><p class="device-location">Ljubljana, 123, SI</p><p class="device-meta">84.255.230.11 - Chrome</p></div>');
    expect(home).toContain('<div class="device-card"><p class="device-name"></p><p class="device-location"></p><p class="device-meta"></p></div>');
    expect(home).not.toContain("Ljubljana");
  });

  it("ends a split amount at its own digits, so the calendar days after a balance pill stay verbatim", () => {
    const home = homeWith('<div class="cal"><div><span class="day-number">14</span><span class="pill">R$ 7.50</span></div><div><span class="day-number">15</span></div><div><span class="day-number">16</span></div></div>');
    expect(home).toContain('<div><span class="day-number">14</span><span class="pill">R$ 1.12</span></div><div><span class="day-number">15</span></div><div><span class="day-number">16</span></div>');
  });

  it("keeps reviewed UI labels inside a bank region and blanks its values", () => {
    const home = homeWith('<div class="bank-balance-card"><p class="bank-balance-label">Available for withdrawal</p><p class="bank-title">Banco Inter 0001</p></div>');
    expect(home).toContain('<p class="bank-balance-label">Available for withdrawal</p><p class="bank-title"></p>');
    expect(home).not.toContain("Banco Inter");
  });

  it("passes reviewed UI copy and dated calendar labels, and never takes UI copy for a person", () => {
    const home = homeWith('<p>Recently connected accesses</p><button aria-label="Thursday, December 3, 2026, today, one scheduled post">3</button><span class="display-name">My Privacy</span><span>My Privacy</span><span>11/30/2026 - 12/03/2026</span>');
    expect(home).toContain("<p>Recently connected accesses</p>");
    expect(home).toContain('<span class="display-name">My Privacy</span><span>My Privacy</span>');
  });

  it("reads a country name as UI only inside a picker; in a name slot it is a person", () => {
    const home = homeWith('<ul><li class="el-select-dropdown__item"><span>Hong Kong</span></li></ul><span class="display-name">Diego Garcia</span>');
    expect(home).toContain('<li class="el-select-dropdown__item"><span>Hong Kong</span></li>');
    expect(home).toMatch(/<span class="display-name">Fan \d+<\/span>/);
    expect(home).not.toContain("Diego Garcia");
  });

  it("swaps other creators on cards and lorems a notification preview", () => {
    const home = homeWith('<div class="name-line"><span>Nayra Castro</span></div><p class="cover-card-stacked-profile">@outra_criadora</p><p class="notification-item__preview">Gorjeta teste sintética aqui</p>');
    expect(home).toMatch(/<div class="name-line"><span>Fan \d+<\/span><\/div><p class="cover-card-stacked-profile">@fan\d+<\/p><p class="notification-item__preview">Lorem ipsum dolor sit amet\.<\/p>/);
    expect(home).not.toMatch(/Nayra|outra_criadora|Gorjeta teste/);
  });
});

describe("privacy-mirror Leak guard on a planted-leak tree", () => {
  let base = "";
  beforeAll(() => {
    const t = setup();
    expect(t.generate().status).toBe(0);
    base = fs.mkdtempSync(path.join(os.tmpdir(), "privacy-planted-base-"));
    fs.cpSync(path.dirname(t.out), path.join(base, "out"), { recursive: true });
    fs.cpSync(t.lib, path.join(base, "lib"), { recursive: true });
  });
  afterAll(() => fs.rmSync(base, { recursive: true, force: true }));
  const planted = async (markup: string) => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "privacy-planted-"));
    try {
      fs.cpSync(path.join(base, "out"), path.join(root, "out"), { recursive: true });
      fs.cpSync(path.join(base, "lib"), path.join(root, "lib"), { recursive: true });
      const file = path.join(root, "out/privacy-mirror/pages/home/index.html");
      fs.writeFileSync(file, fs.readFileSync(file, "utf8").replace('<main class="feed">', `<main class="feed">${markup}`));
      return await runner.runAsync(["--check", "--out", path.join(root, "out/privacy-mirror"), "--lib", path.join(root, "lib")]);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  };

  it.concurrent.each([
    ["a woff2 file", "fake.woff2", "wOF2"],
    ["a font file under a non-font name", "fake.bin", "wOFF"],
    ["a TrueType file", "data/fake.ttf", "\0\x01\0\0"],
    ["a file under a font name without font bytes", "plain.otf", ""],
  ])("fails --check on %s in the build", async (_what, name, head) => {
    const root = fs.mkdtempSync(path.join(os.tmpdir(), "privacy-planted-font-"));
    try {
      fs.cpSync(path.join(base, "out"), path.join(root, "out"), { recursive: true });
      fs.cpSync(path.join(base, "lib"), path.join(root, "lib"), { recursive: true });
      const file = path.join(root, "out/privacy-mirror/static/fixturebuild01", name);
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.writeFileSync(file, Buffer.concat([Buffer.from(head, "latin1"), Buffer.from("synthetic")]));
      const r = await runner.runAsync(["--check", "--out", path.join(root, "out/privacy-mirror"), "--lib", path.join(root, "lib")]);
      expect(r.status).toBe(1);
      expect(r.stderr.split("\n")).toContain(`  static/fixturebuild01/${name}: file-type`);
    } finally {
      fs.rmSync(root, { recursive: true, force: true });
    }
  });

  it.concurrent.each(CASES)("%s (%s) in %s fails --check", async (kind, _what, _where, markup) => {
    const r = await planted(markup);
    expect(r.status).toBe(1);
    expect(r.stderr.split("\n")).toContain(`  pages/home/index.html: ${kind}`);
  });

  it.concurrent.each([
    ["a remote @import", "<style>@import url(https://cdn.example.com/x.css);.a{color:red}</style>", "sink"],
    ["a quoted remote @import inside a nested shadow root", nestShadow('<style>@import "https://cdnjs.cloudflare.com/ajax/libs/bootstrap/5.2.3/css/bootstrap.min.css";</style>'), "sink"],
    ["an @import of a build asset", '<style>@import "/privacy-mirror/static/fixturebuild01/oi-blank.png";</style>', "sink"],
  ])("fails --check on %s", async (_what, markup, kind) => {
    const r = await planted(markup);
    expect(r.status).toBe(1);
    expect(r.stderr.split("\n")).toContain(`  pages/home/index.html: ${kind}`);
  });

  it.concurrent("passes the generator's own fake amounts and all-zero input masks", async () => {
    const r = await planted('<p>R$ 1.123,12</p><p>R$ 12,12</p><p>R$\u00a00,00</p><p>Fan 2</p><input placeholder="000.000.000-00"><input placeholder="(00) 00000-0000"><input placeholder="00.000.000/0000-00">');
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
  });

  it.concurrent.each([
    ["the count template on a known API field", '<p><strong data-oi-count="availableBalance">R$ 1.123,12</strong></p><p><b data-oi-count="price">R$ 12,12</b></p><p><i data-oi-count="unreadCount">12</i></p>'],
    ["a currency label and a time in separate blocks", "<p>Moeda: R$</p><p>09:30</p>"],
    ["numeric SVG geometry", '<svg viewBox="0 0 24 24"><path d="M12.5 3.25a1.123456789 1.1 0 0 1-2 0L0 24z" transform="translate(1.2.3.4)"></path></svg>'],
    ["the generator's fake UUID id and its in-document references", uuidIcon(fakeUuid(1))],
    ["an 8-decimal percentage in a style attribute and a style element", '<p style="width:33.33333333%">x</p><style>.col-4{flex:0 0 33.33333333%}</style>'],
    ["a CSS number list", '<svg viewBox="0 0 24 24"><circle style="stroke-dasharray: 113.1 226.2"></circle></svg>'],
    ["prefixed fake UUID ids and their references", `<svg viewBox="0 0 24 24"><defs><clipPath id="clip-${fakeUuid(1)}"></clipPath></defs><g clip-path="url(#clip-${fakeUuid(1)})"></g><use href="#clip-${fakeUuid(1)}"></use></svg>`],
    ["a fake UUID referenced from style text", `<style>.p{fill:url(#${fakeUuid(1)})}</style>`],
    ["a fake UUID referenced from upper-case URL() in style text", `<style>.p{fill:URL(#clip-${fakeUuid(1)})}</style>`],
    ["a fake UUID in an aria ID list", `<div aria-labelledby="lbl ${fakeUuid(1)}">x</div>`],
    ["a nested open shadow root with its own style and a named slot", nestShadow('<style>.a{color:red}</style><p class="a">x</p><slot name="s"></slot>')],
    ["short Angular style ids", '<style>.a[_ngcontent-ng-c1]{color:red}[_nghost-ng-c2]{display:block}</style><div _nghost-ng-c2=""><div _ngcontent-ng-c1="" class="a">x</div></div>'],
  ])("passes %s", async (_what, markup) => {
    const r = await planted(markup);
    expect(r.stderr).toBe("");
    expect(r.status).toBe(0);
  });

  it.concurrent.each([
    ["brl", "an amount split across inline elements", "<p>R$ <b>1.234,56</b></p>"],
    ["brl", "an amount split across block elements", '<div class="tip"><span>R$</span><div>49</div></div>'],
    ["brl", "a real amount inside a count template", '<strong data-oi-count="availableBalance">R$ 1.234,56</strong>'],
    ["attribute", "a count template naming no API field", '<span data-oi-count="notAField">1</span>'],
    ["attribute", "an empty count template", '<span data-oi-count="">1</span>'],
    ["pix-key", "a fragment to a UUID no element defines", `<svg viewBox="0 0 24 24"><use href="#${UUID_ID}"></use></svg>`],
    ["pix-key", "a UUID id outside the id attribute", `<p class="${UUID_ID}">x</p>`],
    ["pix-key", "a captured UUID used as an id", `<div id="${UUID_ID}">x</div>`],
    ["pix-key", "an id with the fake UUID prefix and a real tail", '<div id="12345678-1234-1234-1234-314159265901">x</div>'],
    ["pix-key", "a captured UUID SVG id and its references", UUID_ICON],
    ["cpf", "a CPF split across custom elements", "<p><app-a>314.159</app-a><app-b>.265-90</app-b></p>"],
    ["brl", "an amount in a custom element", "<span>R$ </span><app-money>4.950</app-money>"],
    ["brl", "an amount split across buttons", "<button>R$</button><button>4.950</button>"],
    ["brl", "an amount split across inline-styled blocks", '<p style="display:inline">R$ </p><p style="display:inline">49</p>'],
    ["brl", "a count before an amount", "<p>1 R$ 49</p>"],
    ["brl", "a count in a span before an inline-split amount", '<span>1 </span><p style="display:inline">R$ </p><p style="display:inline">49</p>'],
    ["brl", "an inline split with an escaped display", '<p style="d\\69 splay:inline">R$ </p><p style="d\\69 splay:inline">49</p>'],
    ["brl", "an inline split with a comment in display", '<p style="display/**/:inline">R$ </p><p style="display/**/:inline">49</p>'],
    ["pix-key", "the fake UUID form in aria-label", '<p aria-label="Pix: 12345678-1234-1234-1234-000000000001">x</p>'],
    ["pix-key", "the fake UUID form in a custom property", '<p style="--pix:12345678-1234-1234-1234-000000000001">x</p>'],
    ["pix-key", "digits glued to a fake UUID id", '<div id="12345678-1234-1234-1234-0000000000018765432">x</div>'],
    ["cpf", "a CPF after a dot in CSS", '<p style="--pix:.314.159.265-90">x</p>'],
    ["cnpj", "a CNPJ after a dot in CSS", '<p style="--pix:.31.415.926/0001-71">x</p>'],
    ["cpf", "a CPF after a dot in viewBox", '<svg viewBox="0 0 .314.159.265-90 24"></svg>'],
    ["brl", "an amount split across blocks in a flex row", '<div style="display:flex"><div>R$</div><div>49</div></div>'],
    ["brl", "an amount split across blocks in an explicit flex row", '<div style="display:flex;flex-direction:row"><div>R$</div><div>49</div></div>'],
    ["pix-key", "the fake UUID form after a space in a custom property", '<p style="--pix: 12345678-1234-1234-1234-000000000001">x</p>'],
    ["pix-key", "the fake UUID form after a space in an id", '<div id="x 12345678-1234-1234-1234-000000000001">x</div>'],
    ["pix-key", "the fake UUID form after a prefix in prose", '<p title="clip-12345678-1234-1234-1234-000000000001">x</p>'],
    ["pix-key", "a captured UUID referenced from style text", `<style>.p{fill:url(#clip-${UUID_ID})}</style>`],
    ["pix-key", "the fake UUID form in a style-text custom property", "<style>.p{--pix:12345678-1234-1234-1234-000000000001}</style>"],
    ["cpf", "an Angular-style id with an 11-digit run", "<style>.a[_ngcontent-ng-c27182818205]{color:red}</style>"],
    ["attribute", "an Angular attribute with a value", '<div _ngcontent-ng-c1="@realhandle">x</div>'],
    ["attribute", "an Angular attribute name past ten digits", '<div _ngcontent-ng-c12345678901="">x</div>'],
    ["cnpj", "a CNPJ after a dot in path d", '<svg viewBox="0 0 24 24"><path d="M.31.415.926/0001-71"></path></svg>'],
    ["brl", "a flex column overridden to row", '<div style="display:flex;flex-direction:column;flex-direction:row"><div>R$</div><div>49</div></div>'],
    ["brl", "a grid overridden to flex", '<div style="display:grid;display:flex"><div>R$</div><div>49</div></div>'],
    ["brl", "an amount split across a flex column", '<div style="display:flex;flex-direction:column"><div>R$</div><div>49</div></div>'],
    ["brl", "an amount split across a grid", '<div style="display:grid"><div>R$</div><div>49</div></div>'],
    ["brl", "an important flex before a grid", '<div style="display:flex!important;display:grid"><div>R$</div><div>49</div></div>'],
    ["brl", "a flex column overridden by flex-flow", '<div style="display:flex;flex-direction:column;flex-flow:row"><div>R$</div><div>49</div></div>'],
    ["brl", "a flex before an invalid grid hack", '<div style="display:flex;display:grid\\9"><div>R$</div><div>49</div></div>'],
    ["brl", "a display hidden in a string that looks like a comment", '<div style="display:grid;font-family:&quot;/*&quot;;display:flex;font-family:&quot;*/&quot;"><div>R$</div><div>49</div></div>'],
    ["brl", "a display hidden in a string", `<div style="display:flex;font-family:'x;display :grid;y'"><div>R$</div><div>49</div></div>`],
    ["digit-run", "an Angular id in a CSS value", '<p style="--n:_ngcontent-ng-c1132345678">x</p>'],
    ["digit-run", "an Angular id as a class selector", "<style>._ngcontent-ng-c1132345678{color:red}</style>"],
    ["digit-run", "an Angular id as a bracketed grid line name", '<p style="grid-template-columns:[_ngcontent-ng-c1132345678] 1fr">x</p>'],
    ["cpf", "a CPF glued to an Angular selector id", "<style>.a[_ngcontent-ng-c123.456.789-01]{color:red}</style>"],
    ["cnpj", "a CNPJ glued to an Angular selector id", "<style>.a[_ngcontent-ng-c12.345.678/0001-90]{color:red}</style>"],
    ["cpf", "compact path coordinates shaped like a CPF", '<svg viewBox="0 0 24 24"><path d="M.123.456.789-09"></path><polygon points=".314.159.265-90"></polygon></svg>'],
    ["pix-key", "a UUID overlapped by a fake reference in style text", "<style>.p{fill:url(#clip-aabbccdd-eeff-4abc-8def-abcd12345678-1234-1234-1234-000000000001)}</style>"],
    ["pix-key", "a UUID overlapped by a fake reference in a style attribute", '<p style="fill:url(#clip-aabbccdd-eeff-4abc-8def-abcd12345678-1234-1234-1234-000000000001)">x</p>'],
    ["pix-key", "a UUID overlapped by a fake id", '<div id="clip-aabbccdd-eeff-4abc-8def-abcd12345678-1234-1234-1234-000000000001">x</div>'],
    ["pix-key", "a UUID overlapped by a fake href", '<svg viewBox="0 0 24 24"><use href="#clip-aabbccdd-eeff-4abc-8def-abcd12345678-1234-1234-1234-000000000001"></use></svg>'],
    ["cpf", "a digit glued before a fake UUID id", '<div id="clip-14312345678-1234-1234-1234-000000000001">x</div>'],
    ["cpf", "a digit glued before a fake UUID href", '<svg viewBox="0 0 24 24"><use href="#clip-14312345678-1234-1234-1234-000000000001"></use></svg>'],
    ["cpf", "a digit glued before a fake UUID in aria-controls", '<div aria-controls="clip-14312345678-1234-1234-1234-000000000001">x</div>'],
    ["cpf", "a digit glued before a fake UUID in a CSS url()", "<style>.p{fill:url(#clip-14312345678-1234-1234-1234-000000000001)}</style>"],
    ["pix-key", "a long run of fake-looking UUIDs in a CSS url(), scanned in linear time", `<style>.p{fill:url(#${"a12345678-1234-1234-1234-000000000001".repeat(4000)})}</style>`],
    ["digit-run", "a landline in an Angular attribute name", '<div _ngcontent-ng-c1132456789="">x</div>'],
    ["digit-run", "a landline in an Angular selector", "<style>[_ngcontent-ng-c1132456789]{color:red}</style>"],
    ["digit-run", "an Angular selector inside a custom-property block value", "<style>a{--x:[_ngcontent-ng-c1132456789] {};}</style>"],
    ["digit-run", "an 8-digit Angular style id", '<style>.a[_ngcontent-ng-c12345679]{color:red}</style><div _ngcontent-ng-c12345679="" class="a">x</div>'],
    ["digit-run", "an Angular id in an at-rule prelude", "<style>@supports (grid-template-columns:[_ngcontent-ng-c1132345678] 1fr){.a{color:red}}</style>"],
    ["credential", "a fake JWT in an attribute inside a nested shadow root", nestShadow(`<p title="${FAKE_JWT}">x</p>`)],
    ["credential", "a fake JWT in text inside a nested shadow root", nestShadow(`<p>${FAKE_JWT}</p>`)],
    ["script", "a script holding a fake JWT inside a nested shadow root", nestShadow(`<script>var t="${FAKE_JWT}"</script>`)],
    ["credential", "a script holding a fake JWT inside a nested shadow root", nestShadow(`<script>var t="${FAKE_JWT}"</script>`)],
    ["cpf", "a CPF joined only in composed order by a default slot", '<div><template shadowrootmode="open"><span>314.159</span><slot></slot><span>x</span></template><span>.265-90</span></div>'],
    ["cpf", "a CPF joined only in composed order by a named slot", '<div><template shadowrootmode="open"><span>314.159</span><slot name="s"></slot><slot></slot><span>x</span></template><span>q</span><span slot="s">.265-90</span></div>'],
    ["dead-node", "a closed shadow root", '<x-a><template shadowrootmode="closed"><p>x</p></template></x-a>'],
    ["dead-node", "a closed shadow root inside an open one", nestShadow('<x-c><template shadowrootmode="closed"><p>x</p></template></x-c>')],
    ["dead-node", "a plain template", "<template><p>x</p></template>"],
    ["attribute", "an unreviewed shadow root attribute", '<x-a><template shadowrootmode="open" shadowrootclonable=""><p>x</p></template></x-a>'],
  ])("fails %s (%s)", async (kind, _what, markup) => {
    const r = await planted(markup);
    expect(r.status).toBe(1);
    expect(r.stderr.split("\n")).toContain(`  pages/home/index.html: ${kind}`);
  });
});
