// @vitest-environment node
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import { createRequire } from "node:module";
import os from "node:os";
import path from "node:path";
import zlib from "node:zlib";

import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

vi.setConfig({ testTimeout: 60_000 });

const { JSDOM } = createRequire(import.meta.url)("jsdom");
const SCRIPT = path.join(__dirname, "../../scripts/loyalfans-mirror.mjs");
const load = (name: string) => import(/* @vite-ignore */ path.join(__dirname, "../../scripts/loyalfans-mirror", name));
const { drawingKey } = await load("drawings.mjs");
const { isPlainDecl } = await load("fixed.mjs");
const NODE_PATH = path.join(__dirname, "../node_modules");
const SITE = "https://www.loyalfans.com";
const CDN = "https://cdn.loyalfans.com";
const HASH = "AB12CD34";
const BUILD = createHash("sha256").update(HASH).digest("hex").slice(0, 12);
const STATIC = `/loyalfans-mirror/static/${BUILD}/`;
const sha = (data: string | Buffer) => createHash("sha256").update(data).digest("hex");

const PEOPLE = {
  creator: { role: "creator", username: "plantedcreator", displayName: "Planted Creator", accountId: "70000111" },
  fan: { role: "fan", username: "plantedfan", displayName: "Planted Fan", accountId: "70000222" },
};
const SUPPLIED = {
  names: ["@seenhandle", "Seen Person", "@suppliedfan", "Supplied Fan", "Jessica Plantsmith"],
  ids: ["70000333", "70000444", "seenuid"],
  texts: ["see you tonight", "hello darling", "my secret bio", "Welcome to my page now"],
  amounts: ["129.99", "4.99", "1234.00", "0.00"],
};
const LEAKS = ["plantedcreator", "Planted Creator", "plantedfan", "Planted Fan", "seenhandle", "Seen Person", "Plantsmith", "suppliedfan", "Supplied Fan", "70000111", "70000222", "70000333", "70000444", "hello darling", "see you tonight", "my secret bio", "129.99", "4.99", "Oct 14", "leak@example.com", "900000000044", "loyalfans.com", "plantedscript", "plantedcomment", "plantedtyped"];

const UI_TEXT = ["Home", "Messages", "Subscribers", "Media Cloud", "Post now", "Posts", "Photos", "Subscribe for {price}", "{{count}} Posts", "Close", "Emoji", "Password:", "Display name", "Search fans"];

const nameTable = (strings: string[]) => {
  const wide = strings.map((s) => Buffer.from(s, "utf16le").swap16());
  const head = Buffer.alloc(6 + 12 * strings.length);
  head.writeUInt16BE(strings.length, 2);
  head.writeUInt16BE(head.length, 4);
  let at = 0;
  wide.forEach((b, i) => {
    [3, 1, 0x409, i, b.length, at].forEach((v, j) => head.writeUInt16BE(v, 6 + 12 * i + 2 * j));
    at += b.length;
  });
  return Buffer.concat([head, ...wide]);
};
const woff2 = (tables: [Buffer, Buffer][]) => {
  const base128 = (n: number) => (n >> 7 ? [0x80 | (n >> 7), n & 0x7f] : [n]);
  const dir = Buffer.concat(tables.map(([tag, data]) => Buffer.concat([tag, Buffer.from(base128(data.length))])));
  const data = zlib.brotliCompressSync(Buffer.concat(tables.map(([, d]) => d)));
  const head = Buffer.alloc(48);
  head.write("wOF2", 0, "latin1");
  head.writeUInt32BE(0x00010000, 4);
  head.writeUInt32BE(48 + dir.length + data.length, 8);
  head.writeUInt16BE(tables.length, 12);
  head.writeUInt32BE(data.length, 20);
  return Buffer.concat([head, dir, data]);
};
const NAME_TAG = Buffer.from([5]);
const FFTM_TAG = Buffer.concat([Buffer.from([63]), Buffer.from("FFTM")]);
const ROBOTO = woff2([
  [NAME_TAG, nameTable(["Roboto", "Regular", "built by leak@example.com"])],
  [FFTM_TAG, Buffer.from("plantedcomment")],
]);
const ICONS = woff2([[NAME_TAG, nameTable(["lf-icons"])]]);

const APP_CSS = `/*! plantedcomment */@charset "utf-8";
@font-face{font-family:Roboto;src:url(/assets/fonts/roboto.woff2) format("woff2")}
@font-face{font-family:"lf-icons";src:url(/assets/fonts/lf.woff2) format("woff2")}
[class^=lf-]:before,[class*=" lf-"]:before{font-family:lf-icons}
.lf-bell:before{content:"\\e901"}
.badge:after{content:"plantedcomment"}
.hero{background:url(${CDN}/users/70000111/cover.jpg)}
.logo{background:url(/assets/logo.svg)}
.user-menu,.post-content,.message-text,.lf-bell,.username,.price,.tab,.active,.bubble,.cover-actions,.cdk-overlay-backdrop{color:#222}
.ng-tns-c4082019447-3{display:block}
.tooltip-abcdefghij-klmnopqrst-uvwxyzabcd-efghijklm9{color:#333}
body.darkMode .user-menu{color:#fff}
html.dark{color-scheme:dark}`;
const LOGO = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><!-- plantedcomment --><script>plantedscript()</script><path d="M0 0h10v10z"/></svg>`;

const FILES: Record<string, string | Buffer> = {
  [`${SITE}/styles-AAAA1111.css`]: APP_CSS,
  [`${SITE}/assets/fonts/roboto.woff2`]: ROBOTO,
  [`${SITE}/assets/fonts/lf.woff2`]: ICONS,
  [`${SITE}/assets/logo.svg`]: LOGO,
};

const HEADER = `<app-header _nghost-ng-c1="" ng-version="17.3.1"><nav class="logo"><a href="/profile">Home</a><a href="/messages">Messages</a><a href="${SITE}/fans/subscribers">Subscribers</a><a href="/upgrade">Post now</a></nav>
<button class="notifications lf-bell" aria-label="3 unread from Seen Person"></button><div class="user-avatar-wrapper"><img src="${CDN}/users/70000111/a.jpg" alt="plantedcreator"></div></app-header>`;
const MENU = `<app-menu-model><div class="user-menu active"><section>Planted Creator</section><button class="cloud">Media Cloud</button></div></app-menu-model>`;
const TABS = (on: number) => `<div class="profile-tabs"><button class="tab ${on === 0 ? "active" : ""}" id="t0">Posts</button><button class="tab ${on === 1 ? "active" : ""}" id="t1">Photos</button></div>`;
const POST = `<app-post><a href="/seenhandle" class="username">Seen Person</a><a href="/seenhandle">@seenhandle</a><div class="post-content">hello darling <a href="/plantedfan">Planted Fan</a> paid $129.99</div>
<span class="price"><span>$</span><span>4.99</span></span><time datetime="2026-10-14">Oct 14, 2026</time><video src="${CDN}/v.mp4" poster="${CDN}/p.jpg"></video></app-post>`;
const PROFILE = (on = 0, extra = "") =>
  `${HEADER}<div class="hero"><div class="cover-actions"><button class="ng-tns-c4082019447-3 tooltip-abcdefghij-klmnopqrst-uvwxyzabcd-efghijklm9">Post now</button></div></div>${TABS(on)}<p>12 Posts</p><p>Subscribe for $4.99</p><p>my secret bio</p>${POST}${extra}`;
const THREAD = `${HEADER}<app-inbox><app-conversation><div class="bubble message-text"><span class="_message">see you tonight</span></div><span class="nickname">Supplied Fan</span><span>suppliedfan</span></app-conversation></app-inbox>
<form><label for="q">Search fans</label><input id="q" type="search" value="plantedtyped" placeholder="Search fans"><textarea>plantedtyped</textarea><input type="hidden" value="900000000044"></form><button class="emoji-btn">Emoji</button><p>Password: plantedtyped</p><p>leak@example.com</p>`;
const DIALOG = `<div class="cdk-overlay-container"><div class="cdk-overlay-backdrop"></div><div class="cdk-overlay-pane"><mat-dialog-container><button class="lf-close close-modal">Close</button><p class="file-actions">Media Cloud</p></mat-dialog-container></div></div>`;

const page = (body: string, { html = "", bodyClass = "" } = {}) => `<!DOCTYPE html><html lang="en" class="${html}"><head><meta charset="utf-8"><base href="/"><title>plantedcreator | LoyalFans</title>
<link rel="stylesheet" href="styles-AAAA1111.css"><link rel="icon" href="favicon.ico"><script src="main-${HASH}.js" type="module"></script><style>.price[_ngcontent-ng-c1]{color:red}</style></head>
<body class="${bodyClass}"><!-- plantedcomment --><app-root>${body}</app-root><script>plantedscript()</script></body></html>`;

type Row = { id: string; kind: string; url: string; parent?: string; optional?: boolean; variant?: string };
const PLAN: Row[] = [
  { id: "home", kind: "page", url: "/profile" },
  { id: "home/state-main-menu", kind: "state", url: "/profile", parent: "home" },
  { id: "home/state-media-cloud", kind: "state", url: "/profile", parent: "home" },
  { id: "home/state-photos", kind: "state", url: "/profile", parent: "home" },
  { id: "home/state-dark", kind: "state", url: "/profile", parent: "home", variant: "dark", optional: true },
  { id: "fans", kind: "page", url: "/fans/subscribers" },
  { id: "messages", kind: "page", url: "/messages" },
  { id: "messages/thread", kind: "page", url: "/messages/w/{slug}" },
  { id: "messages/thread/state-emoji-picker", kind: "state", url: "/messages/w/{slug}", parent: "messages/thread" },
  { id: "post", kind: "page", url: "/{username}/post/{postSlug}", optional: true },
  { id: "notifications", kind: "page", url: "/notifications", optional: true },
  { id: "hashtags", kind: "page", url: "/hashtags", optional: true },
];
const OPENERS = {
  "home/state-main-menu": { click: ["app-header .user-avatar-wrapper"], settled: "app-menu-model div.user-menu.active", reset: "key:Escape", gone: "app-menu-model div.user-menu.active" },
  "home/state-media-cloud": { click: ["app-header .user-avatar-wrapper", "app-menu-model button.cloud"], settled: ".file-actions", reset: "mat-dialog-container button.lf-close.close-modal", gone: ".file-actions" },
  "home/state-photos": { click: [".profile-tabs button:nth-child(2)"], settled: ".tab.active", reset: "nav", gone: ".none" },
};
const BODIES: Record<string, string> = {
  home: page(PROFILE()),
  "home/state-main-menu": page(PROFILE(0, MENU)),
  "home/state-media-cloud": page(PROFILE(0, MENU) + DIALOG),
  "home/state-photos": page(PROFILE(1)),
  "home/state-dark": page(PROFILE(), { html: "dark", bodyClass: "darkMode" }),
  fans: page(`${HEADER}<table><tr><td class="username">Seen Person</td><td>70000333</td></tr></table>`),
  messages: page(`${HEADER}<app-inbox><a href="/messages/w/seenhandle"><div class="last-message">see you tonight</div></a></app-inbox>`),
  "messages/thread": page(THREAD),
  "messages/thread/state-emoji-picker": page(THREAD),
};

type Manifest = Record<string, unknown> & { entries: Record<string, unknown>[] };
type Edit = { bodies?: Record<string, string>; files?: Record<string, string | Buffer | null>; manifest?: (m: Manifest) => void; plan?: Row[]; uiText?: string[] | null; openers?: unknown; links?: unknown; supplied?: unknown; hits?: string; drawings?: string[] };

const temps: string[] = [];
afterEach(() => {
  for (const t of temps.splice(0)) fs.rmSync(t, { recursive: true, force: true });
});

const put = (file: string, data: string | Buffer) => {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, data);
  return file;
};
const run = (args: string[]) => spawnSync(process.execPath, [SCRIPT, ...args], { encoding: "utf8", env: { ...process.env, NODE_PATH } });
const snapshot = (dir: string): Record<string, string> =>
  fs.existsSync(dir)
    ? Object.fromEntries(
        fs
          .readdirSync(dir, { recursive: true, withFileTypes: true })
          .map((e): [string, string] => [path.relative(dir, path.join(e.parentPath, e.name)), e.isFile() ? sha(fs.readFileSync(path.join(e.parentPath, e.name))) : "dir"])
          .sort(),
      )
    : {};

function setup() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "loyalfans-build-"));
  temps.push(root);
  const out = path.join(root, "public", "loyalfans-mirror");
  const lib = path.join(root, "lib");
  const build = ({ bodies = {}, files = {}, manifest: change, plan = PLAN, uiText = UI_TEXT, openers = OPENERS, links = [], supplied = SUPPLIED, hits, drawings = [] }: Edit = {}) => {
    const capture = fs.mkdtempSync(path.join(root, "capture-"));
    const pages = { ...BODIES, ...bodies };
    const assets = Object.entries({ ...FILES, ...files }).filter((e): e is [string, string | Buffer] => e[1] !== null);
    for (const [url, data] of assets) put(path.join(capture, "static", url.replace("https://", "")), data);
    const manifest: Manifest = {
      audit: { passed: false, sessions: [{ id: "s1", verdict: "pass" }] },
      bundle_hash: HASH,
      theme: "light",
      complete: false,
      identities: Object.values(PEOPLE),
      identity_conflicts: 0,
      entries: Object.entries(pages).map(([id, html]) => {
        const file = `pages/${id}.html`;
        put(path.join(capture, file), html);
        const row = plan.find((r) => r.id === id);
        const url = SITE + (row?.url ?? "/x").replace("{slug}", "seenhandle").replace("{username}", "plantedcreator").replace("{postSlug}", "p1");
        return { id, kind: row?.kind, url, final_url: url, bundle_hash: HASH, theme: row?.variant === "dark" ? "dark" : "light", session: "s1", file, sha256: { file: sha(html) } };
      }),
      skipped: [{ id: "post", reason: "no post", tried: ["x"] }],
      not_in_plan: [],
      assets: assets.map(([url]) => ({ url, file: `static/${url.replace("https://", "")}` })),
      asset_gaps: [],
      missing: ["post"],
    };
    change?.(manifest);
    put(path.join(capture, "manifest.json"), JSON.stringify(manifest));
    const args = ["--capture", capture, "--plan", put(path.join(root, "plan.json"), JSON.stringify(plan)), "--openers", put(path.join(root, "openers.json"), JSON.stringify(openers)), "--links", put(path.join(root, "links.json"), JSON.stringify(links)), "--out", out, "--lib", lib, "--supplied", put(path.join(root, "supplied.json"), JSON.stringify(supplied))];
    if (uiText) args.push("--ui-text", put(path.join(root, "ui.json"), JSON.stringify(uiText)));
    const keys = [LOGO, ...drawings].map((svg) => [drawingKey(new JSDOM(svg, { contentType: svg.startsWith("<svg xmlns") ? "image/svg+xml" : "text/html" }).window.document.querySelector("svg") as SVGElement), "fans"]);
    args.push("--drawings", put(path.join(root, "drawings.json"), JSON.stringify(Object.fromEntries(keys))));
    if (hits) args.push("--hits", hits);
    return run(args);
  };
  const html = (id: string) => fs.readFileSync(path.join(out, "pages", `${id}.html`), "utf8");
  const doc = (id: string): Document => new JSDOM(html(id)).window.document;
  const css = () =>
    fs
      .readdirSync(path.join(out, "static", BUILD))
      .filter((f) => f.endsWith(".css"))
      .map((f) => fs.readFileSync(path.join(out, "static", BUILD, f), "utf8"))
      .join("\n");
  const check = () => run(["--check", "--out", out, "--lib", lib]);
  return { root, out, lib, build, html, doc, css, check };
}
type Setup = ReturnType<typeof setup>;

const built = (edit?: Edit): Setup => {
  const s = setup();
  const r = s.build(edit);
  expect(r.stderr).toBe("");
  expect(r.status).toBe(0);
  return s;
};
const href = (id: string) => `/loyalfans-manager/${id}`;

describe("loyalfans-mirror capture build", () => {
  it("publishes a page per captured row, lists what is left out, and passes the bare check", () => {
    const s = setup();
    const r = s.build();
    expect(r.stderr).toBe("");
    expect(r.stdout).toMatch(new RegExp(`^loyalfans-mirror: 9 pages written, build ${BUILD}$`, "m"));
    expect(r.stdout).toMatch(/^ {2}not captured \(1\): post$/m);
    expect(r.stdout).toMatch(/^ {2}left out on purpose \(2\): notifications, hashtags$/m);
    expect(r.stdout).toMatch(/^ {2}deep link only, no opener found \(2\): home\/state-dark, messages\/thread\/state-emoji-picker$/m);
    const files = Object.keys(snapshot(path.join(s.out, "pages"))).filter((f) => f.endsWith(".html"));
    expect(files.map((f) => f.replace(/\.html$/, "")).sort()).toEqual(Object.keys(BODIES).sort());
    expect(fs.readFileSync(path.join(s.lib, "loyalfans-mirror-pages.ts"), "utf8")).toContain('"home/state-main-menu": "Main menu"');
    const c = s.check();
    expect(c.stderr).toBe("");
    expect(c.status).toBe(0);
    expect(fs.readdirSync(path.dirname(s.out))).toEqual(["loyalfans-mirror"]);
  });

  it("keeps the bare check red on any tree but the built one, whatever --check --supplied says", () => {
    const s = built();
    const record = path.join(s.out, "CHECKED.json");
    const text = fs.readFileSync(record, "utf8");
    const page = path.join(s.out, "pages/home.html");
    const clean = s.html("home");
    const again = (name: string) => run(["--check", "--out", s.out, "--lib", s.lib, "--supplied", put(path.join(s.root, "again.json"), JSON.stringify({ names: ["Nobody Here", name], ids: ["nobody-id"] }))]);
    expect(again("Nobody Else")).toMatchObject({ status: 0, stderr: "" });
    expect(fs.readFileSync(record, "utf8")).toBe(text);
    for (const bad of [text.replace(/"names":\d+/, '"names":0'), text.replace("}", ',"note":"x"}'), text.replace(/[0-9a-f]{8}/, "00000000"), "{"]) {
      fs.writeFileSync(record, bad);
      expect(s.check().status, bad).toBe(1);
    }
    fs.writeFileSync(record, text);
    fs.writeFileSync(page, clean.replace("</body>", "<p>words nobody scrubbed</p></body>"));
    expect(again("Nobody Else").status).toBe(0);
    expect(s.check().stderr).toMatch(/^ {2}CHECKED\.json does not cover this tree/m);
    fs.writeFileSync(page, clean);
    fs.writeFileSync(path.join(s.out, "static", BUILD, "added.css"), ".a{color:red}");
    expect(s.check().stderr).toMatch(/^ {2}CHECKED\.json does not cover this tree/m);
    fs.rmSync(path.join(s.out, "static", BUILD, "added.css"));
    const table = path.join(s.lib, "loyalfans-mirror-pages.ts");
    const listed = fs.readFileSync(table, "utf8");
    fs.writeFileSync(table, listed.replace('"Main menu"', '"Start"'));
    expect(s.check().stderr).toMatch(/^ {2}CHECKED\.json does not cover this tree/m);
    fs.writeFileSync(table, listed);
    expect(s.check()).toMatchObject({ status: 0, stderr: "" });
    fs.writeFileSync(page, clean.replace("</body>", "<p>zoeplanted</p></body>"));
    expect(again("@zoeplanted").stderr).toMatch(/^loyalfans-mirror: leak guard failed/m);
    expect(fs.existsSync(record)).toBe(false);
  });

  it("leaves no captured person, text, amount, date, id, script or live host in any file", () => {
    const s = built();
    const everything = Object.keys(snapshot(s.out))
      .filter((f) => /\.(?:html|css|svg|md|json)$/.test(f))
      .map((f) => fs.readFileSync(path.join(s.out, f), "utf8"))
      .join("\n");
    for (const v of LEAKS) expect(everything.toLowerCase().includes(v.toLowerCase()), v).toBe(false);
    expect(everything).not.toMatch(/https?:(?!\/\/www\.w3\.org)/);
    for (const id of Object.keys(BODIES)) expect(s.doc(id).querySelectorAll("script"), id).toHaveLength(1);
  });

  it("puts tagged fakes where people, amounts and media were and keeps the site's own words", () => {
    const s = built();
    const home = s.doc("home");
    expect(home.querySelector("app-post .username")?.textContent?.trim()).toBe("@fan1");
    expect(home.querySelector("app-post .post-content")?.textContent).toMatch(/lorem ipsum/i);
    expect(home.querySelector("app-post .price")?.textContent?.trim()).toBe("$0.00");
    expect(home.querySelector("app-post time")?.textContent).toBe("Jan 1, 2026");
    expect([...home.querySelectorAll("p")].map((p) => p.textContent?.trim())).toEqual(["0 Posts", "Subscribe for $0.00", expect.stringMatching(/^Lorem/)]);
    expect([...home.querySelectorAll("img")].map((i) => i.getAttribute("src"))).toEqual([`${STATIC}oi-blank.png`, `${STATIC}oi-blank.png`]);
    expect(s.doc("home/state-main-menu").querySelector("app-menu-model section")?.textContent?.trim()).toBe("@yourmodel");
    const thread = s.doc("messages/thread");
    expect(thread.querySelector("input")?.getAttribute("placeholder")).toBe("Search fans");
    expect([...thread.querySelectorAll("input, textarea")].map((e) => (e.getAttribute("value") ?? "") + e.textContent)).toEqual(["", "", ""]);
  });

  it("puts the Creator's own fake, not a fan's, in the username field of the profile settings", () => {
    const field = (cls: string) => `<div class="${cls}"><span>@</span><input type="text"><mat-hint>https://example.com/jane.quill</mat-hint></div>`;
    const doc = built({ bodies: { fans: page(`${HEADER}${field("username-field-wrapper")}${field("fan-name")}`) } }).doc("fans");
    const said = [...doc.querySelectorAll("mat-hint")].map((e) => [e.parentElement?.querySelector("span")?.textContent?.trim(), e.textContent?.trim()]);
    expect(said).toEqual([["@yourmodel", "@yourmodel"], ["@fan1", "@fan1"]]);
  });

  it("replaces every text the interface list does not name", () => {
    const s = built({ uiText: null });
    expect(s.doc("home").body.textContent).not.toMatch(/Media Cloud|Post now|Subscribe for/);
    expect(s.doc("home").body.textContent).toMatch(/lorem/i);
  });

  it("marks the avatar and the navigation for the frame", () => {
    const s = built({ bodies: {
      messages: page(`${HEADER}<app-create-post><div class="create-post-body"><img src="/assets/logo.svg"><span><img src="/assets/logo.svg"></span></div></app-create-post>`),
    } });
    expect([...s.doc("messages").querySelectorAll("app-create-post img")].map((e) => e.hasAttribute("data-oi-avatar"))).toEqual([true, false]);
    const home = s.doc("home");
    expect(home.querySelector("app-header .user-avatar-wrapper img")?.hasAttribute("data-oi-avatar")).toBe(true);
    expect(home.querySelector("nav")?.hasAttribute("data-oi-nav")).toBe(true);
  });

  it("drops the head's no-script text instead of printing it on top of the page", () => {
    const raw = page(PROFILE()).replace("</head>", "<noscript>Please turn plantedscript on</noscript></head>");
    const s = built({ bodies: { home: raw.replace("<app-root", "<!-- <noscript> --><app-root").replace("</body>", "<noscript></noscript></body>") } });
    const home = s.doc("home");
    expect(home.body.firstElementChild?.localName).toBe("app-root");
    expect([...home.body.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent?.trim()).join("")).toBe("");
    expect(home.head.querySelector("title")?.textContent).toBe("Home");
  });

  it("links a control named in the link list, by selector and label, on the pages the rule names", () => {
    const messages = `${HEADER}<aside><button class="tab"><i class="lf-bell"></i> Media Cloud</button><button class="tab">Posts</button><button class="tab">12 Photos</button></aside>`;
    const s = built({
      bodies: { messages: page(messages) },
      links: [
        { pages: ["messages*"], sel: "aside button.tab", labels: { "media cloud": "home/state-media-cloud", Photos: "home/state-photos" } },
        { pages: ["messages/thread"], sel: "button.emoji-btn", to: "messages/thread/state-emoji-picker" },
      ],
    });
    const tabs = [...s.doc("messages").querySelectorAll("button.tab")];
    expect(tabs.map((b) => b.querySelector("a")?.getAttribute("href"))).toEqual([href("home/state-media-cloud"), undefined, href("home/state-photos")]);
    expect(tabs.map((b) => b.classList.contains("oi-dead"))).toEqual([false, true, false]);
    expect(s.doc("home").querySelectorAll(`a.oi-state-link[href="${href("home/state-media-cloud")}"]`)).toHaveLength(0);
    expect(s.doc("messages/thread").querySelectorAll(`button > a.oi-state-link[href="${href("messages/thread/state-emoji-picker")}"]`)).toHaveLength(1);
    const { getComputedStyle } = tabs[0].ownerDocument.defaultView!;
    expect(["a", "i"].map((tag) => getComputedStyle(tabs[0].querySelector(tag)!).pointerEvents === "none")).toEqual([false, true]);
  });

  it("lets a planned opener win over a link rule on the same control", () => {
    const s = built({ links: [{ pages: ["home"], sel: ".profile-tabs button", to: "fans" }] });
    expect([...s.doc("home").querySelectorAll(".profile-tabs button a")].map((a) => a.getAttribute("href"))).toEqual([href("fans"), href("home/state-photos")]);
  });

  it("puts no second link inside a control a planned opener took", () => {
    const inner = page(PROFILE().replace(/(<button[^>]*>)(Photos)(<\/button>)/, "$1<span class=\"inner\">$2</span>$3"));
    const s = setup();
    const r = s.build({ bodies: { home: inner, "home/state-dark": inner }, links: [{ pages: ["home"], sel: ".inner", to: "fans" }] });
    expect(r.stderr).toMatch(/\.inner: wires nothing/);
  });

  it("gives a button one link when an opener names the icon inside it and a rule names the button", () => {
    const icons = (on: number) => page(PROFILE(on).replace("Photos</button>", '<i class="lf-bell"></i>Photos</button>'));
    const openers = { ...OPENERS, "home/state-photos": { ...OPENERS["home/state-photos"], click: [".profile-tabs i.lf-bell"] } };
    const s = built({ bodies: { home: icons(0), "home/state-dark": icons(0), "home/state-photos": icons(1), fans: icons(0) }, openers, links: [{ sel: ".profile-tabs button", labels: { Photos: "home/state-photos" } }] });
    const links = (id: string) => [...s.doc(id).querySelectorAll(".profile-tabs button:nth-child(2) a")].map((a) => [a.parentElement!.localName, a.getAttribute("href")]);
    expect(["home", "home/state-photos", "fans"].map(links)).toEqual([[["button", href("home/state-photos")]], [["button", href("home")]], [["button", href("home/state-photos")]]]);
  });

  it("drops a class a page was captured with only where a rule says so", () => {
    const s = built({ links: [{ pages: ["home"], sel: ".profile-tabs .active", drop: "active" }] });
    expect(["home", "home/state-dark"].map((id) => s.doc(id).querySelectorAll(".profile-tabs .active").length)).toEqual([0, 1]);
  });

  it("gives a dark or phone variant the openers of its parent", () => {
    expect(built().doc("home/state-dark").querySelector(".profile-tabs button:nth-child(2) a")?.getAttribute("href")).toBe(href("home/state-photos"));
  });

  it.each([
    ["a target that is no captured page", { sel: "nav", to: "nowhere" }, /nav: nowhere is no captured page/],
    ["a label that matches nothing", { sel: "aside button", labels: { Gone: "home" } }, /aside button "Gone": wires nothing/],
    ["a selector that is not one", { sel: "nav >", to: "home" }, /nav >: wires nothing/],
    ["a rule without a target", { sel: "nav" }, /the link list/],
    ["an empty label map", { sel: "nav", labels: {} }, /the link list/],
    ["a list of labels", { sel: "nav", labels: ["fans"] }, /the link list/],
    ["a label without letters", { sel: "nav", labels: { "12 ": "fans" } }, /the link list/],
    ["a target and something else beside it", { sel: "nav", to: "fans", labels: false }, /the link list/],
    ["a class to drop that no page has", { sel: ".profile-tabs .gone", drop: "gone" }, /\.gone: wires nothing/],
    ["a target and a class to drop", { sel: "nav", to: "fans", drop: "active" }, /the link list/],
    ["a rule whose every control a planned opener already took", { pages: ["home"], sel: "app-header .user-avatar-wrapper", to: "fans" }, /user-avatar-wrapper: wires nothing/],
    ["a rule whose every control already leads to a page", { pages: ["home"], sel: 'nav a[href*="messages"]', to: "fans" }, /messages"\]: wires nothing/],
    ["a page pattern that fits no page", { pages: ["home", "gone*"], sel: "nav", to: "fans" }, /nav: no page fits gone\*/],
  ])("refuses a link list with %s", (_, rule, message) => {
    const s = setup();
    const r = s.build({ links: [rule] });
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(message);
    expect(fs.existsSync(s.out)).toBe(false);
  });

  it("links pages to each other and neutralises every other address", () => {
    const s = built();
    const links = [...s.doc("home").querySelectorAll("nav a")].map((a) => a.getAttribute("href"));
    expect(links).toEqual([href("home"), href("messages"), href("fans"), "#"]);
    expect(s.doc("home").querySelector("app-post a")?.getAttribute("href")).toBe("#");
    expect(s.doc("messages").querySelector("app-inbox a")?.getAttribute("href")).toBe(href("messages/thread"));
  });

  it("renders the site's dark theme from our data-theme switch and from a page captured dark", () => {
    const s = built();
    const matches = (id: string, dark: boolean) => {
      const doc = s.doc(id);
      if (dark) doc.documentElement.setAttribute("data-theme", "dark");
      const rule = s.css().match(/(body:is\([^{]*\.user-menu)\{color:#fff\}/)?.[1];
      expect(rule).toBeTruthy();
      doc.body.insertAdjacentHTML("beforeend", '<div class="user-menu probe"></div>');
      return doc.querySelector(".probe")?.matches(rule as string);
    };
    expect(matches("home", false)).toBe(false);
    expect(matches("home", true)).toBe(true);
    expect(matches("home/state-dark", false)).toBe(true);
    expect(s.css()).toMatch(/html:is\(\[data-theme=dark\][^{]*\{color-scheme:dark\}/);
  });

  it("keeps the licensed font without its extra tables and draws the site's icon font anew", () => {
    const s = built();
    const dir = path.join(s.out, "static", BUILD);
    const fonts = fs.readdirSync(dir).filter((f) => f.endsWith(".woff2"));
    expect(fonts).toHaveLength(1);
    expect(fs.readFileSync(path.join(dir, fonts[0])).includes("FFTM")).toBe(false);
    expect(s.css()).not.toMatch(/@font-face\{[^}]*lf-icons/);
    const icon = s.css().match(/\.lf-bell:before\{content:"";[^}]*background-color:currentColor;-webkit-mask:url\("([^"]+)"\)/)?.[1];
    expect(icon?.startsWith(STATIC)).toBe(true);
    expect(fs.readFileSync(path.join(dir, path.basename(icon as string)), "utf8")).toContain("<svg");
    expect(s.html("home")).toContain("lf-bell");
  });

  it("renames classes the guard would read as ids, in the page and the sheet alike", () => {
    const s = built();
    const classes = [...(s.doc("home").querySelector(".cover-actions button")?.classList ?? [])].filter((c) => c !== "oi-dead");
    expect(classes).toHaveLength(2);
    for (const c of classes) {
      expect(c).toMatch(/^oi-[a-p]{12}$/);
      expect(s.css()).toContain(`.${c}{`);
    }
  });

  it("takes a supplied name out of class names and sheet selectors alike", () => {
    const css = `${APP_CSS}\n.chat-seenhandle{color:#123456}\n.Plantsmith{color:#123457}\n[data-who=seenhandle]{color:#123458}`;
    const s = built({ files: { [`${SITE}/styles-AAAA1111.css`]: css }, bodies: { fans: page(`${HEADER}<h2 class="chat-seenhandle Plantsmith" data-who="seenhandle">Posts</h2>`) } });
    expect(`${s.html("fans")}${s.css()}`).not.toMatch(/seenhandle|Plantsmith|#123458/i);
    const classes = [...(s.doc("fans").querySelector("h2")?.classList ?? [])];
    expect(classes).toHaveLength(2);
    for (const c of classes) expect(s.css()).toMatch(new RegExp(`\\.${c}\\{color:#12345[67]\\}`));
  });

  it("opens states from their controls, returns on close, and marks the dead ones", () => {
    const s = built();
    const wire = (id: string, sel: string) => s.doc(id).querySelector(`${sel} > a[target=_top]`)?.getAttribute("href");
    expect(wire("home", ".user-avatar-wrapper")).toBe(href("home/state-main-menu"));
    expect(wire("messages", ".user-avatar-wrapper")).toBe(href("home/state-main-menu"));
    expect(wire("home/state-main-menu", "body")).toBe(href("home"));
    expect(wire("home/state-main-menu", "button.cloud")).toBe(href("home/state-media-cloud"));
    expect(wire("home/state-media-cloud", ".cdk-overlay-backdrop")).toBe(href("home/state-main-menu"));
    expect(wire("home/state-media-cloud", "button.close-modal")).toBe(href("home/state-main-menu"));
    expect(wire("home", ".profile-tabs button:nth-child(2)")).toBe(href("home/state-photos"));
    expect(wire("home/state-photos", ".profile-tabs button:nth-child(1)")).toBe(href("home"));
    expect(wire("messages/thread/state-emoji-picker", "body")).toBe(href("messages/thread"));
    expect(s.doc("home").querySelector(".cover-actions button")?.classList.contains("oi-dead")).toBe(true);
    expect(s.doc("home").querySelector(".profile-tabs button:nth-child(2)")?.classList.contains("oi-dead")).toBe(false);
  });

  it("leaves a switched-off Close button of a dialog unwired", () => {
    const off = DIALOG.replace("</mat-dialog-container>", `<button disabled>Close</button></mat-dialog-container>`);
    const doc = built({ bodies: { "home/state-media-cloud": page(PROFILE(0, MENU) + off) } }).doc("home/state-media-cloud");
    expect(doc.querySelector("button.close-modal > a[target=_top]")).not.toBeNull();
    const done = doc.querySelector("mat-dialog-container button[disabled]");
    expect(done?.textContent).toBe("Close");
    expect(done?.querySelectorAll("a")).toHaveLength(0);
  });

  it("drops numeric attributes that count people or money", () => {
    const s = built({ bodies: { fans: page(`${HEADER}<div role="slider" aria-valuemax="4812" aria-valuemin="3" aria-valuenow="77" aria-setsize="912" aria-posinset="13" aria-rowcount="5120" tabindex="0">Posts</div><input type="range" max="4812" min="3"><progress max="4812" value="77"></progress>`) } });
    const doc = s.doc("fans");
    expect(doc.querySelector("[role=slider]")?.getAttributeNames().filter((n) => n.startsWith("aria-"))).toEqual(["aria-valuenow"]);
    expect(doc.querySelector("[role=slider]")?.getAttribute("tabindex")).toBe("0");
    expect(s.html("fans")).not.toMatch(/4812|912|5120|"77"|"13"/);
  });

  it("keeps the site's font variables, unquoted, and falls back for fonts we may not ship", () => {
    const s = built({ files: { [`${SITE}/styles-AAAA1111.css`]: `${APP_CSS}\n:root{--font-primary:"Roboto", Helvetica, Arial, sans-serif;--font-secondary:"Bebas Neue";--font-third:"Quill Sans", Arial}` } });
    expect(s.css()).toMatch(/--font-primary:Roboto, Helvetica, Arial, sans-serif/);
    expect(s.css()).toMatch(/--font-secondary:Bebas Neue/);
    expect(s.css()).toMatch(/--font-third:sans-serif, Arial/);
  });

  it("reads user text only where users write, and lets the list decide elsewhere", () => {
    const s = built({
      uiText: [...UI_TEXT, "Free", "All", "Add labels", "Share a card with your fans", "Send a message to all fans", "Welcome to my page now"],
      bodies: {
        fans: page(`${HEADER}<div class="card-description a">Share a card with your fans</div><div class="inbox-sidebar b">Add labels</div><div class="thread c">All</div><div class="d">not on the list</div>
          <div class="post-content e">Free</div><div class="post-content f">Send a message to all fans</div><div class="post-content g">Welcome to my page now</div><div class="message-text"><span class="_message h">hello darling</span></div><div class="slug i">somebody</div>`),
      },
    });
    const text = (n: number) => s.doc("fans").querySelector("app-root")?.children[n]?.textContent?.trim();
    expect([1, 2, 3, 6].map(text)).toEqual(["Share a card with your fans", "Add labels", "All", "Send a message to all fans"]);
    for (const n of [4, 5, 7, 8]) expect(text(n), String(n)).toMatch(/^Lorem/);
    expect(text(9)).toBe("@fan1");
  });

  it("keeps an inline drawing only when it is on the reviewed list, and names the hash of any other", () => {
    const art = '<svg class="x" viewBox="0 0 9 9"><g clip-path="url(#a1)"><path d="M1 1h7z"/></g><clipPath id="a1"/></svg>';
    const spinner = (offset: string) => `<mat-progress-spinner><svg viewBox="0 0 12 12"><circle r="5" style="stroke-dasharray:31.4px;stroke-dashoffset:${offset}"/></svg></mat-progress-spinner>`;
    const drawn = {
      donut: '<svg viewBox="0 0 36 36"><circle r="9" stroke-dasharray="48.2 51.8"/></svg>',
      bar: '<svg viewBox="0 0 36 36"><rect width="48.2%" height="4"/></svg>',
      arc: '<svg viewBox="0 0 36 36"><path d="M18 2A16 16 0 0 1 48.2 9"/></svg>',
      line: '<svg viewBox="0 0 36 36"><polyline points="0,48.2 9,3"/></svg>',
      stop: '<svg viewBox="0 0 9 9"><linearGradient id="g"><stop offset="48.2%"/></linearGradient><rect fill="url(#g)"/></svg>',
      moved: '<svg class="x" viewBox="0 0 9 9"><g clip-path="url(#a1)"><path d="M1 1h7.482z"/></g><clipPath id="a1"/></svg>',
      progress: spinner("48.2px"),
      focus: art.replace("<svg", '<svg focusable="48.2"'),
      level: art.replace("<svg", '<svg aria-level="4812"'),
      data: `<img src="data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><rect width="48.2%"/></svg>')}">`,
    };
    const s = setup();
    const r = s.build({
      drawings: [art, spinner("15.7px")],
      files: { [`${SITE}/styles-AAAA1111.css`]: `${APP_CSS}\n.hero{background:url(/assets/ring.svg)}\n.badge{background:url(/assets/bar.svg)}`, [`${SITE}/assets/ring.svg`]: '<svg xmlns="http://www.w3.org/2000/svg"><circle r="9" stroke-dasharray="48.2 51.8"/></svg>', [`${SITE}/assets/bar.svg`]: '<svg xmlns="http://www.w3.org/2000/svg"><rect width="48.2" height="4"/></svg>' },
      bodies: { fans: page(`${HEADER}<p>${art.replaceAll("a1", "b2").replace('class="x"', 'aria-hidden="true"')}</p><p>${spinner("15.7px")}</p>${Object.values(drawn).map((d) => `<h2>${d}</h2>`).join("")}`) },
    });
    expect(r.stderr).toBe("");
    const doc = s.doc("fans");
    expect(doc.querySelectorAll("app-root > p svg").length).toBe(2);
    Object.keys(drawn).forEach((name, i) => {
      const box = doc.querySelectorAll("app-root > h2")[i];
      expect(box.querySelector("svg"), name).toBeNull();
      expect(name === "data" ? box.querySelector("img")?.getAttribute("src") : box.querySelector("[data-oi-chart-placeholder]"), name).toBeTruthy();
    });
    expect(doc.querySelectorAll("app-root > h2")[9].querySelector("img")?.getAttribute("src")).toMatch(/oi-blank\.png$/);
    for (const f of Object.keys(snapshot(s.out)).filter((x) => /\.(?:html|css|svg)$/.test(x))) expect(fs.readFileSync(path.join(s.out, f), "utf8"), f).not.toMatch(/48\.2|7\.482|4812/);
    expect(r.stdout).toMatch(/^ {2}reviewed drawings kept: 3$/m);
    expect(r.stdout).toMatch(/^ {2}drawings not on the reviewed list, replaced \(12\): (?:[\da-f]{16} on (?:fans|a data: address|a site file)(?:, )?){12}$/m);
  });

  it.each([
    "width:48.2%", "--share:73", "--share:48.2%", "background:conic-gradient(red 173deg, blue 0)", "transform:rotate(173deg)", "transform:rotate(.48turn)", "transform:matrix(.48,0,0,1,0,0)", "scale:.48", "transform:scaleX(.48)",
    "width:calc(100% * .482)", "width:calc(100% / 3)", "width:calc(1px * 73)", "flex-grow:48.2", "flex:1 1 31%", "grid-template-columns:48.2% 51.8%", "-webkit-transform:translateX(-27%)", "transform:translateX(-27%)", "width:73vw", "opacity:.73",
    "view-transition-name:avatar-janedoe", "grid-area:janedoe", "cursor:janedoe", "--x:janedoe", "background:url(#janedoe) janedoe", "background-color:rgba(218,32,39,.482)", "color:rgb(1 2 3 / 48%)", "color:rgba(1,2,calc(0),.482)", "color:hsl(173deg 48% 50%)", "color:#da20277b", "color:#d27b", "content:'janedoe'",
  ])("drops the inline style %s, which could carry a real value", (style) => {
    expect(isPlainDecl(style)).toBe(false);
  });

  it.each(["width:14.2857%", "height:100%", "stroke-width:10%", "transform:translate(-50%, 0) scale(1)", "transform:rotate(-90deg)", "inset:144px 1085px auto auto", "background:rgb(218, 32, 39)", "color:rgba(1,2,3,0) !important", "--grid-columns:6", "max-height:calc(100dvh - 16px)", "transform:var(--t, translateY(-50%) translateX(calc(1 * (13.96px + var(--mat-mdc-form-field-floating-label-scale, 0.75) * 2px))))"])("keeps the inline style %s", (style) => {
    expect(isPlainDecl(style)).toBe(true);
  });

  it("shows one fixed letter for avatar initials", () => {
    const s = built({ bodies: { fans: page(`${HEADER}<div class="user-avatar-wrapper"><span>SP</span></div><div class="user-avatar-wrapper"><span>Q</span></div>`) } });
    expect([...s.doc("fans").querySelectorAll(".user-avatar-wrapper > span")].map((e) => e.textContent)).toEqual(["F", "F"]);
  });

  it("draws the site's common icons instead of a plain square", () => {
    const names = "creators-outline align-center-outline videostore videostore-outline mediacloud monitor monitor-outline record fundraising loyal block fullscreen-outline timeline timeline-outline shout-outs shout-outs-outline mansory membership follow rotate-right recently-updated automations drag".split(" ");
    const s = built({ files: { [`${SITE}/styles-AAAA1111.css`]: APP_CSS + [...names, "facebook"].map((n) => `.lf-${n}:before{content:"\\e902"}`).join("") } });
    const drawn = (n: string) => fs.readFileSync(path.join(s.out, "static", BUILD, path.basename(s.css().match(new RegExp(`\\.lf-${n}:before\\{[^}]*?mask:url\\("([^"]+)"`))?.[1] ?? "")), "utf8");
    for (const n of names) expect(drawn(n), n).not.toBe(drawn("facebook"));
  });

  it("carries an svg's own class paint over to its shapes", () => {
    const paint = '<style>/* x */.cls-1{fill:#e31b23;opacity:.5}.cls-1,.cls-2{stroke:none}@media print{.cls-1{fill:#000}}</style><path class="cls-1" d="M0 0h10v10z"/>';
    const logo = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs>${paint.replace(/<path.*/, "")}</defs><path class="cls-1" d="M0 0h10v10z"/></svg>`;
    const s = built({ files: { [`${SITE}/assets/logo.svg`]: logo }, bodies: { fans: page(`${HEADER}<svg class="art" viewBox="0 0 10 10">${paint}</svg>`) }, drawings: [logo, '<svg viewBox="0 0 10 10"><path fill="#e31b23" opacity=".5" stroke="none" d="M0 0h10v10z"/></svg>'] });
    const file = s.css().match(/\.logo\{background:url\("([^"]+)"/)?.[1] as string;
    expect(fs.readFileSync(path.join(s.out, "static", BUILD, path.basename(file)), "utf8")).toMatch(/<path[^>]*fill="#e31b23"[^>]*opacity="\.5"/);
    expect(s.doc("fans").querySelector("svg.art path, app-root > svg path")?.getAttribute("fill")).toBe("#e31b23");
  });

  it("keeps the rule that hides the other theme's logo", () => {
    const css = `${APP_CSS}\n.logo-white[_ngcontent-ng-c4082019447]{display:none}\n.darkMode .logo-white[_ngcontent-ng-c4082019447]{display:block}\n.darkMode .logo-black[_ngcontent-ng-c4082019447]{display:none}`;
    const s = built({ files: { [`${SITE}/styles-AAAA1111.css`]: css }, bodies: { fans: page(`${HEADER}<img _ngcontent-ng-c4082019447="" class="logo-white" src="/assets/logo.svg"><img _ngcontent-ng-c4082019447="" class="logo-black" src="/assets/logo.svg">`) } });
    const doc = s.doc("fans");
    const rules = [...s.css().matchAll(/([^{}]*\.logo-(?:white|black)[^{}]*)\{display:(\w+)\}/g)];
    const shown = (cls: string) => rules.filter(([, sel]) => doc.querySelector(`img.${cls}`)?.matches(sel.trim())).at(-1)?.[2] ?? "block";
    expect([shown("logo-white"), shown("logo-black")]).toEqual(["none", "block"]);
    doc.documentElement.setAttribute("data-theme", "dark");
    expect([shown("logo-white"), shown("logo-black")]).toEqual(["block", "none"]);
  });

  it("shows one of a light and dark picture pair in each theme", () => {
    const css = `${APP_CSS}\nbody:not(.darkMode) img.dark{display:none}\nbody.darkMode img.light{display:none}`;
    const s = built({ files: { [`${SITE}/styles-AAAA1111.css`]: css }, bodies: { fans: page(`${HEADER}<div class="darkMode"><img class="light" src="/assets/logo.svg"><img class="dark" src="/assets/logo.svg"></div>`, { html: "dark", bodyClass: "dark" }) } });
    const doc = s.doc("fans");
    const rules = [...s.css().matchAll(/(body[^{}]* img[^{}]*)\{display:none\}/g)].map(([, sel]) => sel);
    expect(rules).toHaveLength(2);
    const pair = [...doc.querySelectorAll("app-root > div img")];
    const shown = () => pair.map((el) => !rules.some((sel) => el.matches(sel)));
    expect(shown()).toEqual([true, false]);
    doc.documentElement.setAttribute("data-theme", "dark");
    expect(shown()).toEqual([false, true]);
    expect(s.html("fans")).not.toMatch(/class="[^"]*darkMode|<(?:html|body)[^>]*class="[^"]*dark/);
  });

  it("keeps month and day words only inside a calendar that names nobody", () => {
    const s = built({
      supplied: { ...SUPPLIED, names: [...SUPPLIED.names, "May Quillmarrow"] },
      bodies: {
        fans: page(`${HEADER}<a href="/april99" class="username">April</a><img alt="April" src="x.jpg"><p>May</p><p>June</p>
          <mat-calendar><b>April</b><i>14</i><u class="fan-name">April</u></mat-calendar><app-post><mat-calendar><b>June</b></mat-calendar></app-post>`),
      },
    });
    const doc = s.doc("fans");
    expect(doc.querySelector(".username")?.textContent?.trim()).toBe("@fan1");
    expect(doc.querySelector("img[alt]:not(app-header img)")?.getAttribute("alt")).toBe("Lorem");
    expect([...doc.querySelectorAll("p")].map((p) => p.textContent)).toEqual(["Lorem", "Lorem"]);
    expect([...doc.querySelectorAll("mat-calendar")].map((c) => c.textContent?.replace(/\s+/g, " ").trim())).toEqual(["April14 @fan1", "Lorem"]);
  });

  it("keeps only known tokens in attributes, never words", () => {
    const svg = `<svg viewBox="0 0 9 9" role="img"><path d="M0 0" font-family="Quill Marrow" text-anchor="quill"></path><rect width="1em" fill="url(#g)" stroke="Quill" filter="url(#f)" transform="translate(1 2) rotate(-4.5)"></rect><linearGradient id="g" gradientUnits="userSpaceOnUse"></linearGradient><filter id="f"><feFlood result="quillmarrow" flood-color="#fff"></feFlood><feBlend in="SourceGraphic" in2="quillmarrow" mode="normal"></feBlend></filter></svg>`;
    const s = built({
      drawings: [svg],
      bodies: {
        fans: page(`${HEADER}<table><tr><td headers="Quill Marrow" colspan="2">Posts</td></tr></table><i aria-braillelabel="Quill Marrow" aria-hidden="true" aria-quillmarrow="" role="Quill">Posts</i>
          <input autocomplete="quill marrow" type="search" disabled><p _ngcontent-ng-c1="Quill Marrow" dir="ltr" lang="quill">Posts</p>
          ${svg}`),
      },
    });
    expect(s.html("fans")).not.toMatch(/quill|marrow/i);
    const attrs = (sel: string) => Object.fromEntries([...(s.doc("fans").querySelector(`app-root > ${sel}`)?.attributes ?? [])].map((a) => [a.name, a.value]));
    expect(attrs("table td")).toEqual({ colspan: "2" });
    expect(attrs("i")).toEqual({ "aria-hidden": "true" });
    expect(attrs("input")).toEqual({ type: "search", disabled: "" });
    expect(attrs("p")).toEqual({ "_ngcontent-ng-c1": "", dir: "ltr" });
    expect(attrs("svg")).toEqual({ viewBox: "0 0 9 9", role: "img" });
    const refs = { grad: attrs("svg linearGradient").id, filter: attrs("svg filter").id };
    expect(attrs("svg rect")).toEqual({ width: "1em", fill: `url(#${refs.grad})`, filter: `url(#${refs.filter})`, transform: "translate(1 2) rotate(-4.5)" });
    expect(attrs("svg feBlend")).toEqual({ in: "SourceGraphic", in2: attrs("svg feFlood").result, mode: "normal" });
  });

  it("takes names out of a page's own sheet, custom properties and inline styles", () => {
    const own = "<style>.bio{--owner:Plantsmith;--gap:4px;margin:var(--gap)}[data-who=Plantsmith]{color:red}.bio{--Plantsmith-tone:#123;fill:var(--Plantsmith-tone)}</style>";
    const inline = (css: string) => `<b style="${css}">Posts</b>`;
    const s = built({ bodies: { fans: page(`${HEADER}${own}${["--who:quillmarrow", "font-family:'Quill Marrow'", "font-family:'Quill Marrow',Roboto,serif;color:red", "font:12px Quill", "list-style-type:'Quill'", "width:12px;--gap:12px;--quill:1px;--Plantsmith-tone:rgba(1,2,3,0);width:var(--quill)"].map(inline).join("")}`) } });
    expect(s.html("fans")).not.toMatch(/plantsmith|quill|marrow/i);
    const styles = [...s.doc("fans").querySelectorAll("app-root > b")].map((e) => e.getAttribute("style"));
    const tone = s.html("fans").match(/(--oi-[a-p]{12}):#123;fill:var\(\1\)/)?.[1];
    expect(tone).toBeTruthy();
    expect(styles).toEqual([null, null, "font-family:Roboto, serif;color:red", null, null, `width:12px;--gap:12px;${tone}:rgba(1,2,3,0);`]);
    expect(s.html("fans")).toContain("--gap:4px;margin:var(--gap)");
  });

  it("scrubs every text node, comment, instruction and class of an svg file", () => {
    const logo = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><?quill Marrow?><!-- Quill Marrow --><title>Quill Marrow</title><text><![CDATA[Quill Marrow]]></text><g>Quill Marrow</g><path class="quillmarrow" d="M0 0"/></svg>`;
    const s = built({ files: { [`${SITE}/assets/logo.svg`]: logo }, drawings: [logo] });
    const file = s.css().match(/\.logo\{background:url\("([^"]+)"/)?.[1] as string;
    const made = fs.readFileSync(path.join(s.out, "static", BUILD, path.basename(file)), "utf8");
    expect(made).toBe('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><title>Lorem ipsum</title><text>Lorem ipsum</text><g></g><path d="M0 0"/></svg>');
  });

  it("replaces an emoji a person wrote and keeps the picker's own", () => {
    const s = built({ bodies: { fans: page(`${HEADER}<app-conversation><span class="emoji-text">\u{1f525}\u{1f525}</span></app-conversation><emoji-picker><b>\u{1f525}</b></emoji-picker>`) } });
    expect(s.doc("fans").querySelector("app-conversation")?.textContent?.trim()).toBe("\u{1f642}");
    expect(s.doc("fans").querySelector("emoji-picker b")?.textContent).toBe("\u{1f525}");
  });

  it("keeps a class only when a sheet or an opener names it exactly", () => {
    const s = built({ bodies: { fans: page(`${HEADER}<b class="lf-quillmarrow lf-bell">Posts</b>`) } });
    expect(s.doc("fans").querySelector("app-root > b")?.getAttribute("class")).toBe("lf-bell");
  });

  it("counts fonts, icons and classes in its report without naming one", () => {
    const s = setup();
    const r = s.build({ files: { [`${SITE}/styles-AAAA1111.css`]: `${APP_CSS}\n.lf-quillmarrow:before{content:"\\e903"}` } });
    expect(r.stderr).toBe("");
    expect(r.stdout).toMatch(/^ {2}fonts kept: 1; font faces dropped: 1$/m);
    expect(r.stdout).toMatch(/^ {2}icons drawn: 1; icons with only a plain square: 1; /m);
    expect(r.stdout).not.toMatch(/quillmarrow|lf-|roboto/i);
  });

  it("checks css against supplied texts and amounts", () => {
    const css = `${APP_CSS}\n.hero{grid-template-areas:"hello darling"}\n.logo{width:1234.00px}`;
    const s = built({ files: { [`${SITE}/styles-AAAA1111.css`]: css } });
    expect(s.css()).toContain(".hero{");
    expect(s.css()).not.toContain("hello darling");
    expect(s.css()).not.toContain("1234.00");
  });

  it("blanks pictures to a see-through mid grey that shows on light and dark", () => {
    const png = fs.readFileSync(path.join(built().out, "static", BUILD, "oi-blank.png"));
    const size = png.readUInt32BE(33);
    const [, r, g, b, a] = zlib.inflateSync(png.subarray(41, 41 + size));
    expect([r, g, b]).toEqual([128, 128, 128]);
    expect(a).toBeGreaterThan(50);
    expect(a).toBeLessThan(200);
  });

  it("writes one shared sheet for a large style repeated on several pages", () => {
    const big = `<style>${Array.from({ length: 120 }, (_, i) => `.row-${i}{margin:${i}px}`).join("")}</style>`;
    const heavy = (id: string) => BODIES[id].replace("</head>", `${big}</head>`);
    const s = built({ bodies: { home: heavy("home"), fans: heavy("fans") } });
    expect(s.html("home")).not.toContain(".row-7{");
    const shared = s.html("home").match(/dedup-[a-p]+\.css/)?.[0];
    expect(shared).toBeTruthy();
    expect(s.html("fans")).toContain(shared as string);
  });
});

const entry = (m: Manifest, id: string) => m.entries.find((e) => e.id === id) as Record<string, unknown>;
const REFUSED: [string, Edit, RegExp][] = [
  ["a required row is absent", { manifest: (m) => void (m.entries = m.entries.filter((e) => e.id !== "fans")) }, /^ {2}fans: required but not captured$/m],
  ["a state id is not in the plan", { bodies: { "home/state-plantedcreator": BODIES.home } }, /^ {2}manifest entry 10: its id is not in the plan$/m],
  ["pages come from two site builds", { manifest: (m) => void (entry(m, "fans").bundle_hash = "ZZ99ZZ99") }, /the pages do not come from one site build/],
  ["no site build is known", { manifest: (m) => m.entries.forEach((e) => (e.bundle_hash = null)) }, /the pages do not come from one site build/],
  ["a row was captured twice", { manifest: (m) => void m.entries.push({ ...m.entries[0] }) }, /^ {2}home: captured twice$/m],
  ["a session failed its audit", { manifest: (m) => void (m.audit = { sessions: [{ id: "s1", verdict: "fail" }] }) }, /^ {2}home: its capture session did not pass the audit$/m],
  ["a page was captured in the wrong theme", { manifest: (m) => void (entry(m, "home").theme = "dark") }, /^ {2}home: captured in the wrong theme$/m],
  ["the sessions disagree on the accounts", { manifest: (m) => void (m.identity_conflicts = 1) }, /disagree about who the accounts are/],
  ["an identity is missing", { manifest: (m) => void (m.identities = [PEOPLE.creator]) }, /no fan identity in the manifest/],
  ["an asset was not collected", { manifest: (m) => void (m.asset_gaps = [`${CDN}/plantedcreator.css`]) }, /1 stylesheets, fonts or icons were not collected/],
  ["a linked stylesheet is not in the asset list", { files: { [`${SITE}/styles-AAAA1111.css`]: null } }, /^ {2}home: 1 linked stylesheets were not collected$/m],
  ["a page file is not the one listed", { manifest: (m) => void (entry(m, "home").sha256 = { file: "0" }) }, /^ {2}home: its page file is not the one the manifest names$/m],
  ["a page file lies outside the capture", { manifest: (m) => void (entry(m, "home").file = "../plan.json") }, /^ {2}home: its page file is missing$/m],
  ["no sheet has a dark theme", { files: { [`${SITE}/styles-AAAA1111.css`]: ".a{color:red}" } }, /no captured stylesheet has a dark theme/],
];

describe("loyalfans-mirror capture build refuses", () => {
  it.each(REFUSED)("when %s, and leaves the published tree untouched", (_, edit, message) => {
    const s = built();
    const before = { ...snapshot(s.out), ...snapshot(s.lib) };
    const r = s.build(edit);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(message);
    for (const v of LEAKS) expect(r.stderr + r.stdout).not.toContain(v);
    expect({ ...snapshot(s.out), ...snapshot(s.lib) }).toEqual(before);
    expect(fs.readdirSync(path.dirname(s.out))).toEqual(["loyalfans-mirror"]);
  });

  it("when the guard finds a leak on the staged output, naming the plan id but never the value", () => {
    const s = built();
    const before = snapshot(s.out);
    const r = s.build({ uiText: [...UI_TEXT, "suppliedfan"], bodies: { fans: page(`${HEADER}<h1>Supplied</h1><h1>fan</h1><mat-icon>suppliedfan</mat-icon>`) } });
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^loyalfans-mirror: leak guard failed, nothing written/m);
    expect(r.stderr).toMatch(/^ {2}fans: identity x\d+ \(first at \/html\/body(?:\/[\w*-]+)+\)$/m);
    expect(r.stderr).not.toContain("suppliedfan");
    expect(snapshot(s.out)).toEqual(before);
  });

  it.each([
    ["name", "Thanks to Seen Person", "name", "names 2"],
    ["handle", "Tip seenhandle again", "handle", "names 1"],
    ["id", "Ask seenuid again", "id", "ids 3"],
    ["chat text", "Welcome to my page now", "chat text", "texts 4"],
    ["amount", "Earned 1.234,00 so far", "amount", "amounts 3"],
    ["photo", "users/holiday/cover.jpg", "photo or media", ""],
    ["name that is one word of a longer one", "Welcome back, Plantsmith", "name", "names 5"],
  ])("planted leak: a real %s left on a page refuses the whole run, printing page id, kind and count only", (_, value, kind, from) => {
    const s = built();
    const before = { ...snapshot(s.out), ...snapshot(s.lib) };
    const r = s.build({ uiText: [...UI_TEXT, value], bodies: { fans: page(`${HEADER}<h2>${value}</h2><button title="${value}">Posts</button>`) } });
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(new RegExp(`^loyalfans-mirror: leak guard failed, nothing written; totals:\n(?:  [\\w /-]+: \\d+ on 1 pages(?:, \\d+ distinct words)?\n)+by page:\n  fans: `));
    expect(r.stderr).toMatch(new RegExp(`^ {2}${kind}: \\d+ on 1 pages, \\d+ distinct words$`, "m"));
    expect(r.stderr).toMatch(new RegExp(`^ {2}fans: ${kind} x\\d+ \\(interface text entry ${UI_TEXT.length + 1}; ${from && `supplied ${from}[^;]*; `}first at /html/body/`, "m"));
    for (const v of [value, ...LEAKS]) expect(r.stderr + r.stdout).not.toContain(v);
    expect({ ...snapshot(s.out), ...snapshot(s.lib) }).toEqual(before);
    expect(fs.readdirSync(path.dirname(s.out))).toEqual(["loyalfans-mirror"]);
  });

  it.each([
    ["a two-letter name word in a sentence", {}, "Go Jo go", "Jo Ann Quillmarrow", "fans: name x\\d+ \\(interface text entry"],
    ["a name word in a sheet", { [`${SITE}/styles-AAAA1111.css`]: `${APP_CSS}\n.hero{font-family:Quillmarrow}` }, "Posts", "Jo Ann Quillmarrow", "static/[\\w/]+\\.css: name x1 \\(supplied names 6\\)"],
    ["a name word in a picture's fixed words", { [`${SITE}/assets/logo.svg`]: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><path fill="olive" d="M0 0"/></svg>' }, "Posts", "Olive Quillmarrow", "static/[\\w/]+\\.svg: name x1 \\(supplied names 6; first at "],
  ])("when %s matches", (_, files, value, name, line) => {
    const s = setup();
    const r = s.build({ files, drawings: Object.values<string>(files).filter((f) => f.startsWith("<svg")), uiText: [...UI_TEXT, value], supplied: { ...SUPPLIED, names: [...SUPPLIED.names, name] }, bodies: { fans: page(`${HEADER}<h2>${value}</h2>`) } });
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(new RegExp(`^ {2}${line}`, "m"));
    expect(r.stderr).not.toMatch(/quillmarrow|olive/i);
    expect(fs.existsSync(s.out)).toBe(false);
  });

  it("when a supplied text holds nothing to look for, giving the count only", () => {
    const s = setup();
    const r = s.build({ supplied: { ...SUPPLIED, texts: [...SUPPLIED.texts, "\u{1f525}\u{1f525}", "?!"] } });
    expect(r.status).toBe(1);
    expect(r.stderr).toBe("loyalfans-mirror: 2 of the texts in --supplied hold no letter or digit, so they cannot be checked\n");
  });

  it("and writes the words behind the counts to a private --hits file only", () => {
    const s = setup();
    const hits = put(path.join(s.root, "hits.json"), '{"name":[{"word":"old","count":1,"in":["fans"]}]}');
    fs.chmodSync(hits, 0o644);
    const leak = { uiText: [...UI_TEXT, "Hi Plantsmith", "Jessica"], bodies: { fans: page(`${HEADER}<h2>Hi Plantsmith</h2><h3>Jessica</h3>`), messages: page(`${HEADER}<h3>Jessica</h3>`) }, hits };
    const r = s.build(leak);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^ {2}name: 3 on 2 pages, 2 distinct words$/m);
    expect(r.stderr + r.stdout).not.toMatch(/plantsmith|jessica|hits\.json/i);
    expect(fs.statSync(hits).mode & 0o777).toBe(0o600);
    expect(JSON.parse(fs.readFileSync(hits, "utf8"))).toEqual({ name: [{ word: "jessica", count: 2, in: ["fans", "messages"] }, { word: "plantsmith", count: 1, in: ["fans"] }] });
    expect(s.build({ hits }).status).toBe(0);
    expect(fs.existsSync(hits)).toBe(false);
  });

  it.each(["supplied.json", "plan.json", "notes.txt", "empty.json"])("when --hits names a file it did not write (%s), and leaves that file alone", (name) => {
    const s = setup();
    s.build();
    const file = path.join(s.root, name);
    if (!fs.existsSync(file)) put(file, name === "notes.txt" ? "mine" : "{}");
    const before = fs.readFileSync(file, "utf8");
    const r = s.build({ hits: file });
    expect(r.status).toBe(1);
    expect(r.stderr).toBe("loyalfans-mirror: the --hits path holds a file that is not an earlier hits file\n");
    expect(fs.readFileSync(file, "utf8")).toBe(before);
  });

  it.each([["1234.00", "1,234"], ["1,234", "1234.00"], ["1,234", "1.234,00"], ["45", "45.00"], ["48.2", "Top 48.2% of creators"]])("when the amount %s is written another way (%s)", (amount, shown) => {
    const s = setup();
    const r = s.build({ uiText: [...UI_TEXT, `Costs ${shown}`], supplied: { ...SUPPLIED, amounts: [amount] }, bodies: { fans: page(`${HEADER}<h2>Costs ${shown}</h2>`) } });
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^ {2}amount: 1 on 1 pages, 1 distinct words$/m);
    expect(fs.existsSync(s.out)).toBe(false);
  });

  it.each([[".git", "dir"], [".git", "file"]])("when the --hits file would lie in a git worktree (%s %s)", (name, type) => {
    const s = setup();
    const repo = path.join(s.root, "repo");
    fs.mkdirSync(path.join(repo, "deep/er"), { recursive: true });
    if (type === "dir") fs.mkdirSync(path.join(repo, name));
    else put(path.join(repo, name), "gitdir: elsewhere");
    fs.symlinkSync(path.join(repo, "deep"), path.join(s.root, "link"));
    for (const dir of [path.join(repo, "deep"), path.join(s.root, "link/er")]) {
      const r = s.build({ hits: path.join(dir, "hits.json") });
      expect(r.status).toBe(1);
      expect(r.stderr).toBe("loyalfans-mirror: the --hits path is not a file path outside every git worktree, in a directory that exists\n");
    }
  });

  it("unless the colliding name word is listed as common", () => {
    const s = built({ uiText: [...UI_TEXT, "Welcome back, Plantsmith"], supplied: { ...SUPPLIED, common: ["Plantsmith"] }, bodies: { fans: page(`${HEADER}<h2>Welcome back, Plantsmith</h2><h3>Jessica Plantsmith</h3>`) } });
    expect(s.doc("fans").querySelector("h2")?.textContent).toBe("Welcome back, Plantsmith");
    expect(s.doc("fans").querySelector("h3")?.textContent?.trim()).toBe("@fan1");
  });

  it.each([
    ["name", "Seen Person", "1 of the names"],
    ["handle", "seenhandle", "1 of the names"],
    ["id", "70000444", "1 of the ids"],
    ["chat text", "Hello, darling", "1 of the texts"],
    ["amount", "129.99", "1 of the amounts"],
  ])("when the common list holds a whole real %s", (_, value, count) => {
    const s = setup();
    const r = s.build({ supplied: { ...SUPPLIED, common: ["Posts", value] } });
    expect(r.status).toBe(1);
    expect(r.stderr).toBe(`loyalfans-mirror: ${count} in --supplied stand whole in its common list; only single words of longer names may\n`);
    expect(fs.existsSync(s.out)).toBe(false);
  });

  it.each([["Planted Fan", "names"], ["70000222", "ids"]])("when the common list holds a whole value seen in a session (%s)", (value, kind) => {
    const s = setup();
    const r = s.build({ supplied: { ...SUPPLIED, common: [value] } });
    expect(r.status).toBe(1);
    expect(r.stderr).toContain(`1 of the ${kind} seen in a session stand whole in the common list`);
    expect(r.stderr).not.toContain(value);
    expect(fs.existsSync(s.out)).toBe(false);
  });

  it("when a text, spoken attribute or any other attribute on a finished page is not ours or listed", () => {
    const dir = path.join(path.dirname(SCRIPT), "loyalfans-mirror");
    const code = `import { makeLeftovers } from ${JSON.stringify(path.join(dir, "leftovers.mjs"))};
      import { collectPeople } from ${JSON.stringify(path.join(dir, "people.mjs"))};
      import { parse } from ${JSON.stringify(path.join(dir, "dom.mjs"))};
      const people = collectPeople(${JSON.stringify({ ...SUPPLIED, common: [] })}, []);
      const { leftovers: left } = makeLeftovers({ uiText: ["Posts", "{{count}} of {total}", "Costs {price}", "Top 10"], people, ours: new Set(["Close"]) });
      const look = (html) => left(parse(html).window.document).map((h) => h.kind + " x" + h.count);
      console.log(JSON.stringify([
        look('<p title="Posts">Posts</p><a aria-label="Close">@fan1</a><b>Lorem ipsum</b><i>0 of 0</i><i>Top 10</i><i>Costs $0.00</i>'),
        look("<i>somebody new</i>"),
        look('<i title="somebody new">Posts</i>'),
        look("<i>12 of 0</i>"),
        look("<i>Top 12</i>"),
        look("<i>Costs 5</i>"),
        look('<i data-note="to-seenhandle">Posts</i>'),
        look('<i class="to-seenhandle">Posts</i>'),
        look("<style>.a{--b:Plantsmith}[c=Plantsmith]{color:red}#Plantsmith{}</style>"),
        look('<i style="grid-area:Plantsmith">Posts</i>'),
        look("<p>April</p>"),
        look('<mat-calendar><img alt="April"><b>April</b><i>14</i></mat-calendar>'),
        look('<mat-calendar><b class="display-name">April</b></mat-calendar>'),
        look("<emoji-picker>\u{1f525}</emoji-picker><app-post>\u{1f525}</app-post>"),
        look('<b role="tab" aria-hidden="true" _ngcontent-ng-c1="" style="color:red;--x:1px;font-family:Roboto">Posts</b><svg viewBox="0 0 1 1" fill="none"></svg>'),
        look('<a href="/loyalfans-mirror/home">Posts</a>'),
        look('<a href="/loyalfans-mirror/seenhandle/home.html">Posts</a>'),
        look('<i style="background:url(/loyalfans-mirror/seenhandle.png)">Posts</i>'),
        look('<i style="width:100%;transform:translate(-50%, 0) scale(1)">Posts</i>'),
        ...["width:73%", "--share:48.2%", "transform:scaleX(.48)", "transform:translateX(-27%)", "flex:1 1 31%", "background:conic-gradient(red 48%, blue 0)"].map((style) => look('<i style="' + style + '">Posts</i>')),
        ...['td headers="a b"', 'i aria-braillelabel="ab"', 'i aria-ab=""', 'input autocomplete="ab"', 'i _ngcontent-ng-c1="ab"', 'i role="ab"', 'style media="ab"', 'svg stroke="ab"', 'svg font-family="ab"', 'i style="--x:ab"', "i style=\\"font-family:'ab'\\"", "i style=\\"list-style:'ab'\\""].map((tag) => look("<table><tr><td>Posts</td>" + (tag.startsWith("td") ? "<" + tag + ">" : "") + "</tr></table>" + (tag.startsWith("td") ? "" : "<" + tag + ">"))),
      ]));`;
    const r = spawnSync(process.execPath, ["--input-type=module", "-e", code], { encoding: "utf8", env: { ...process.env, NODE_PATH } });
    expect(r.stderr).toBe("");
    expect(JSON.parse(r.stdout)).toEqual([[], ["unknown text x1"], ["unknown text x1"], ["unknown text x1"], ["unknown text x1"], ["unknown text x1"], ["unknown attribute x1", "handle x1"], ["handle x1"], ["name x3"], ["unknown attribute x1", "name x1"], ...Array(4).fill(["unknown text x1"]), [], [], ["handle x1"], ["handle x1"], [], ...Array(6).fill(["unknown attribute x1"]), ...Array(12).fill(["unknown attribute x1"])]);
  });

  it.each([
    ["names", { ...SUPPLIED, names: [] }],
    ["ids", { ...SUPPLIED, ids: undefined }],
    ["texts", { ...SUPPLIED, texts: [] }],
    ["amounts", { ...SUPPLIED, amounts: undefined }],
    ["only known keys", { ...SUPPLIED, titles: ["Seen Person"] }],
  ])("when the supplied file lacks %s", (_, supplied) => {
    const s = setup();
    const r = s.build({ supplied });
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/^loyalfans-mirror: --supplied is not /m);
    expect(fs.existsSync(s.out)).toBe(false);
  });

  it("but says the new tree is live when only the old copy could not be deleted", () => {
    const s = built();
    const stuck = path.join(s.out, "stuck");
    put(path.join(stuck, "x"), "x");
    fs.chmodSync(stuck, 0o500);
    const r = s.build({ bodies: { fans: page(`${HEADER}<h2>Photos</h2>`) } });
    fs.chmodSync(path.join(`${s.out}.old`, "stuck"), 0o700);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/new mirror is in place, but the old copy could not be deleted/);
    expect(r.stderr).not.toMatch(/nothing written|refused/);
    expect(s.doc("fans").querySelector("h2")?.textContent).toBe("Photos");
  });

  it("when the swap fails half way, and puts the old tree and tables back", () => {
    const s = built();
    const table = path.join(s.lib, "loyalfans-mirror-pages.ts");
    const build = path.join(s.lib, "loyalfans-mirror-build.ts");
    fs.writeFileSync(table, "// before\n");
    fs.rmSync(build);
    fs.mkdirSync(path.join(build, "x"), { recursive: true });
    const before = snapshot(s.out);
    const r = s.build({ bodies: { fans: page(HEADER) } });
    expect(r.status).toBe(1);
    expect(snapshot(s.out)).toEqual(before);
    expect(fs.readFileSync(table, "utf8")).toBe("// before\n");
    expect(fs.readdirSync(path.dirname(s.out))).toEqual(["loyalfans-mirror"]);
    expect(fs.readdirSync(s.lib).sort()).toEqual(["loyalfans-mirror-build.ts", "loyalfans-mirror-pages.ts"]);
  });

  it("when --check is asked for together with a capture", () => {
    const s = setup();
    const r = run(["--check", "--capture", s.root]);
    expect(r.status).toBe(1);
    expect(r.stderr).toMatch(/needs --check, or --capture/);
  });
});

const IN = "messages/thread";
const PLANTS: [string, string][] = [
  ["a message bubble", '<app-conversation><div class="bubble">meet plantedleak at noon</div></app-conversation>'],
  ["a handle in a sentence", "<p>thanks to @plantedleak for this</p>"],
  ["a name split over tags", '<span class="username">planted<b>leak</b></span>'],
  ["a tooltip", '<button title="Send plantedleak a tip" aria-label="plantedleak">Close</button>'],
  ["an image alt text", '<img src="x.jpg" alt="plantedleak">'],
  ["a data attribute", '<div data-user="plantedleak" ng-reflect-user="plantedleak">Posts</div>'],
  ["a class name", '<div class="user-plantedleak">Posts</div>'],
  ["an id with a label", '<label for="plantedleak">Posts</label><input id="plantedleak" type="checkbox" name="plantedleak">'],
  ["an inline background", `<div style="background-image:url('${CDN}/plantedleak/a.jpg')">Posts</div>`],
  ["an inline style variable", "<div style=\"--who:'plantedleak'\">Posts</div>"],
  ["an address in a link", '<a href="/plantedleak/post/9" title="plantedleak">Posts</a>'],
  ["an svg text", '<svg viewBox="0 0 1 1"><title>plantedleak</title><text>plantedleak</text></svg>'],
  ["a shadow root", '<app-x><template shadowrootmode="open"><p>plantedleak</p></template></app-x>'],
  ["an iframe document", `<iframe srcdoc="<p>plantedleak</p>" src="${CDN}/plantedleak"></iframe>`],
  ["a select option", '<select><option value="plantedleak" selected>plantedleak</option></select>'],
  ["an editable field", '<div contenteditable="true">plantedleak</div>'],
  ["a chart", '<ngx-charts-chart><svg><text>plantedleak</text></svg></ngx-charts-chart><canvas title="plantedleak"></canvas>'],
  ["a noscript block", '<noscript><img src="https://example.org/plantedleak"></noscript>'],
  ["an unknown tag", "<plantedleak>Posts</plantedleak>"],
];

const mark = (i: number) => `leak${String.fromCharCode(97 + i)}`;

describe("loyalfans-mirror capture build scrubs a leak planted in", () => {
  let markup = "";
  let text = "";
  beforeAll(() => {
    const s = setup();
    const r = s.build({ bodies: { [IN]: page(THREAD + PLANTS.map(([, html], i) => html.replaceAll("leak", mark(i))).join("\n")) }, drawings: PLANTS.map(([, html], i) => html.replaceAll("leak", mark(i))).filter((html) => html.startsWith("<svg")) });
    expect(r.stderr).toBe("");
    markup = s.html(IN).toLowerCase();
    text = s.doc(IN).body.textContent?.replace(/\s/g, "").toLowerCase() ?? "";
    for (const t of temps.splice(0)) fs.rmSync(t, { recursive: true, force: true });
  }, 60_000);

  it.each(PLANTS.map(([name], i): [string, string] => [name, `planted${mark(i)}`]))("%s", (_, token) => {
    expect(markup).toContain("app-conversation");
    expect(markup).not.toContain(token);
    expect(text).not.toContain(token);
  });
});
