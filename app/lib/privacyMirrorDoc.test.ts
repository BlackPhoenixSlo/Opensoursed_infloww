import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import type { AccountMeta } from "@/lib/relay";
import { mirrorPick } from "./mirrorPick";
import { preparePrivacyDoc } from "./privacyMirrorDoc";

const PAGE = `<!doctype html><html title="yourmodel home"><head><title>Your Model | Privacy</title><style>.yourmodel{}</style></head><body aria-label="Your Model page">
<img class="avatar" data-oi-avatar src="data:," alt="Your Model avatar" title="@yourmodel">
<div class="banner" data-oi-banner></div>
<h1 class="display-name">Your Model</h1>
<span class="handle">@yourmodel</span>
<button aria-label="Message yourmodel">m</button>
<input placeholder="Write to Your Model">
<p class="near">notyourmodel yourmodels Your Modelling yourmodel_x @yourmodel, (Your Model)</p>
</body></html>`;

const fresh = () => new DOMParser().parseFromString(PAGE, "text/html");
const A = { username: "ava_test", name: "Ava Test", avatar: "https://cdn.example.invalid/a.jpg", header: "https://cdn.example.invalid/a-banner.jpg" };
const B = { username: "bea_test", name: "Bea Test", avatar: "https://cdn.example.invalid/b.jpg", header: "https://cdn.example.invalid/b-banner.jpg" };
const $ = (doc: Document, sel: string) => doc.querySelector(sel)!;

describe("preparePrivacyDoc", () => {
  it("puts the creator's handle and name over every placeholder, in text and in title, alt, aria-label and placeholder", () => {
    const doc = fresh();
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    expect($(doc, ".display-name").textContent).toBe("Ava Test");
    expect($(doc, ".handle").textContent).toBe("@ava_test");
    expect($(doc, "img[data-oi-avatar]").getAttribute("alt")).toBe("Ava Test avatar");
    expect($(doc, "img[data-oi-avatar]").getAttribute("title")).toBe("@ava_test");
    expect($(doc, "button").getAttribute("aria-label")).toBe("Message ava_test");
    expect($(doc, "input").getAttribute("placeholder")).toBe("Write to Ava Test");
    expect($(doc, ".near").textContent).toBe("notyourmodel yourmodels Your Modelling ava_test_x @ava_test, (Ava Test)");
  });

  it("swaps the head <title> and the html and body attributes, and leaves style text alone", () => {
    const doc = fresh();
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    expect(doc.title).toBe("Ava Test | Privacy");
    expect(doc.documentElement.getAttribute("title")).toBe("ava_test home");
    expect(doc.body.getAttribute("aria-label")).toBe("Ava Test page");
    expect($(doc, "style").textContent).toBe(".yourmodel{}");
  });

  it("only whole placeholder words swap: a placeholder inside another word stays", () => {
    const doc = new DOMParser().parseFromString('<body><p title="notyourmodel">notyourmodel Your Modelling</p></body>', "text/html");
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    expect(doc.body.innerHTML).toBe('<p title="notyourmodel">notyourmodel Your Modelling</p>');
  });

  it("A then B on the same document leaves only B's identity", () => {
    const doc = fresh();
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    preparePrivacyDoc(doc, { me: B, accountId: "pb", dark: false });
    expect($(doc, ".display-name").textContent).toBe("Bea Test");
    expect(doc.title).toBe("Bea Test | Privacy");
    expect(doc.documentElement.outerHTML).not.toMatch(/ava_test|Ava Test/);
  });

  it("A then a pending me on the same document puts the placeholders back, never keeps A", () => {
    const doc = fresh();
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    preparePrivacyDoc(doc, { me: null, accountId: "pb", dark: false });
    const never = fresh();
    preparePrivacyDoc(never, { me: null, accountId: "pb", dark: false });
    expect(doc.documentElement.outerHTML).toBe(never.documentElement.outerHTML);
  });

  it("avatar and banner stay placeholders until the host has /img support", () => {
    const doc = fresh();
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    expect($(doc, "img[data-oi-avatar]").getAttribute("src")).toBe("data:,");
    expect(($(doc, "[data-oi-banner]") as HTMLElement).style.backgroundImage).toBe("");
    expect(doc.documentElement.outerHTML).not.toMatch(/cdn\.example\.invalid|\/img\?/);
  });

  it("a handle and name holding the placeholder swap once: re-runs leave the text as it was", () => {
    const doc = fresh();
    const C = { ...A, username: "notyourmodel", name: "Mr yourmodel" };
    preparePrivacyDoc(doc, { me: C, accountId: "pa", dark: false });
    const first = doc.body.innerHTML;
    preparePrivacyDoc(doc, { me: C, accountId: "pa", dark: true });
    expect(doc.body.innerHTML).toBe(first);
    expect($(doc, ".display-name").textContent).toBe("Mr yourmodel");
    expect($(doc, "button").getAttribute("aria-label")).toBe("Message notyourmodel");
  });

  it("with no me the placeholders stay; a later run with me fills them on the same document", () => {
    const doc = fresh();
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: false });
    expect(doc.body.innerHTML).toBe(fresh().body.innerHTML);
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    expect($(doc, ".handle").textContent).toBe("@ava_test");
  });

  it("swaps placeholders inside shadow roots too (privacy renders posts and the settings card in web components)", () => {
    const doc = fresh();
    const host = doc.body.appendChild(doc.createElement("privacy-web-timeline"));
    const card = host.attachShadow({ mode: "open" }).appendChild(doc.createElement("div"));
    card.innerHTML = '<span class="name">Your Model</span><span class="user">@yourmodel</span><img alt="Your Model">';
    preparePrivacyDoc(doc, { me: A, accountId: "pa", dark: false });
    expect(card.innerHTML).toBe('<span class="name">Ava Test</span><span class="user">@ava_test</span><img alt="Ava Test">');
    preparePrivacyDoc(doc, { me: null, accountId: "pb", dark: false });
    expect(card.innerHTML).toBe('<span class="name">Your Model</span><span class="user">@yourmodel</span><img alt="Your Model">');
  });
});

const CHROME = `<!doctype html><html class="v10 cookie-consent-hidden light-mode"><head></head><body class="light-mode"><header id="privacy-header">top</header></body></html>`;
const themed = () => new DOMParser().parseFromString(CHROME, "text/html");

const LIGHT = { html: ["light-mode"], htmlNot: ["dark-mode"], theme: "light", body: true };
const DARK = { html: ["dark-mode"], htmlNot: ["light-mode"], theme: "dark", body: false };
function expectTheme(doc: Document, t: typeof LIGHT) {
  const html = doc.documentElement;
  for (const c of t.html) expect(html.classList.contains(c)).toBe(true);
  for (const c of t.htmlNot) expect(html.classList.contains(c)).toBe(false);
  expect(html.getAttribute("data-theme")).toBe(t.theme);
  expect(doc.body.classList.contains("light-mode")).toBe(t.body);
}

describe("preparePrivacyDoc theme", () => {
  it("sets privacy.com.br's theme keys both ways on the same document: data-theme and dark-mode/light-mode on html, light-mode on body", () => {
    const doc = themed();
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: true });
    expectTheme(doc, DARK);
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: false });
    expectTheme(doc, LIGHT);
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: true });
    expectTheme(doc, DARK);
    expect(doc.documentElement.classList.contains("v10")).toBe(true);
  });

  it("keys dark on each shadow root's top elements too (privacy's chat widget keys its CSS on .app-wc.dark-mode), nested roots included", () => {
    const doc = themed();
    const { top, inner } = addShadowChat(doc);
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: true });
    expect([top, inner].map((e) => e.classList.contains("dark-mode"))).toEqual([true, true]);
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: false });
    expect([top, inner].map((e) => [...e.classList])).toEqual([["app-wc"], ["menu"]]);
  });

  it("keys dark on an .app-wc wrapped below a shadow root's top (privacy's feed and payment widgets)", () => {
    const doc = themed();
    const feed = addWrappedFeed(doc);
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: true });
    expect(feed.classList.contains("dark-mode")).toBe(true);
    preparePrivacyDoc(doc, { me: null, accountId: null, dark: false });
    expect([...feed.classList]).toEqual(["app-wc"]);
  });
});

function addWrappedFeed(doc: Document) {
  const host = doc.body.appendChild(doc.createElement("privacy-web-timeline"));
  const wrap = host.attachShadow({ mode: "open" }).appendChild(doc.createElement("span"));
  return wrap.appendChild(Object.assign(doc.createElement("div"), { className: "app-wc" }));
}

function addShadowChat(doc: Document) {
  const host = doc.body.appendChild(doc.createElement("privacy-web-chat"));
  const top = host.attachShadow({ mode: "open" }).appendChild(Object.assign(doc.createElement("div"), { className: "app-wc" }));
  const inner = top.appendChild(doc.createElement("x-menu")).attachShadow({ mode: "open" }).appendChild(Object.assign(doc.createElement("div"), { className: "menu" }));
  return { top, inner };
}

const PAGE_FILE = resolve(__dirname, "../public/privacy-mirror/pages/home/index.html");
const boot = readFileSync(PAGE_FILE, "utf8").match(/<head>[\s\S]*?<script>([\s\S]*?)<\/script>/)![1];

function bootBeforeBody(parentTheme: string | null) {
  const doc = new DOMParser().parseFromString('<html class="v10 cookie-consent-hidden light-mode"><head></head></html>', "text/html");
  doc.body.remove();
  const parentDoc = new DOMParser().parseFromString("<html></html>", "text/html");
  if (parentTheme) parentDoc.documentElement.setAttribute("data-theme", parentTheme);
  const self = {};
  new Function("parent", "window", "document", boot)({ document: parentDoc }, self, doc);
  return doc;
}

async function paintBody(doc: Document) {
  doc.documentElement.append(Object.assign(doc.createElement("body"), { className: "light-mode" }));
  await new Promise((r) => setTimeout(r, 0));
}

describe("the generated head boot script (real tree, home)", () => {
  it("runs before any body: under a dark app it keys html dark, then strips body's light-mode when body arrives", async () => {
    for (const parentTheme of ["dark", null]) {
      const doc = bootBeforeBody(parentTheme);
      expect(doc.body).toBeNull();
      expect(doc.documentElement.getAttribute("data-theme")).toBe("dark");
      expect(doc.documentElement.classList.contains("dark-mode")).toBe(true);
      expect(doc.documentElement.classList.contains("light-mode")).toBe(false);
      await paintBody(doc);
      expectTheme(doc, DARK);
    }
  });

  it("under a light app the captured light keys stay: html and body light-mode, no dark key", async () => {
    const doc = bootBeforeBody("light");
    expect(doc.documentElement.classList.contains("light-mode")).toBe(true);
    expect(doc.documentElement.classList.contains("dark-mode")).toBe(false);
    expect(doc.documentElement.getAttribute("data-theme")).not.toBe("dark");
    await paintBody(doc);
    expect(doc.body.classList.contains("light-mode")).toBe(true);
  });

  it("under a dark app it keys each shadow root's top elements dark as they arrive, nested roots included; under a light app it leaves them", async () => {
    for (const [parentTheme, want] of [["dark", true], ["light", false]] as const) {
      const doc = bootBeforeBody(parentTheme);
      await paintBody(doc);
      const { top, inner } = addShadowChat(doc);
      await new Promise((r) => setTimeout(r, 0));
      expect([top, inner].map((e) => e.classList.contains("dark-mode"))).toEqual([want, want]);
    }
  });

  it("under a dark app it keys an .app-wc wrapped below a shadow root's top, already there or added later", async () => {
    const doc = bootBeforeBody("dark");
    await paintBody(doc);
    const early = addWrappedFeed(doc);
    await new Promise((r) => setTimeout(r, 0));
    const late = early.parentNode!.appendChild(doc.createElement("div")).appendChild(Object.assign(doc.createElement("div"), { className: "app-wc" }));
    await new Promise((r) => setTimeout(r, 0));
    expect([early, late].map((e) => e.classList.contains("dark-mode"))).toEqual([true, true]);
  });

  it("the boot's dark keys are the ones preparePrivacyDoc sets on toggle", async () => {
    const booted = bootBeforeBody("dark");
    await paintBody(booted);
    const toggled = themed();
    preparePrivacyDoc(toggled, { me: null, accountId: null, dark: true });
    expect(toggled.documentElement.getAttribute("data-theme")).toBe(booted.documentElement.getAttribute("data-theme"));
    expect([...toggled.documentElement.classList].sort()).toEqual([...booted.documentElement.classList].sort());
    expect(toggled.body.className).toBe(booted.body.className);
  });
});

function realPage(path: string) {
  const doc = new DOMParser().parseFromString(readFileSync(resolve(__dirname, "../public/privacy-mirror/pages", path), "utf8"), "text/html");
  const roots: ShadowRoot[] = [];
  const attach = (root: ParentNode) => {
    for (const t of root.querySelectorAll<HTMLTemplateElement>("template[shadowrootmode]")) {
      const shadow = t.parentElement!.attachShadow({ mode: "open" });
      shadow.append(t.content);
      t.remove();
      roots.push(shadow);
      attach(shadow);
    }
  };
  attach(doc);
  return { doc, roots, html: () => [doc.documentElement.outerHTML, ...roots.map((r) => r.innerHTML)] };
}

const skeletons = ({ doc, roots }: ReturnType<typeof realPage>, shown: boolean) =>
  [doc, ...roots].flatMap((r) => [...r.querySelectorAll('[class*="skeleton"]')])
    .filter((el) => !el.closest('[style*="display: none"]') === shown);

describe("the captured chat list (real tree)", () => {
  it.each(["chat/index.html", "chat/state-filters.html"])("%s ends in an empty state, not in loading rows, and stays so on a re-run", (path) => {
    const page = realPage(path);
    expect(skeletons(page, true).length).toBeGreaterThan(0);
    const hidden = skeletons(page, false).length;
    preparePrivacyDoc(page.doc, { me: null, accountId: null, dark: false });
    preparePrivacyDoc(page.doc, { me: A, accountId: "pa", dark: true });
    expect(skeletons(page, true).length).toBe(0);
    expect(skeletons(page, false).length).toBe(hidden);
    expect(page.roots.flatMap((r) => [...r.querySelectorAll(".vac-list-empty")]).map((e) => e.textContent)).toEqual(["Chats are in Messages Pro."]);
  });

  it.each(["home/index.html", "settings/index.html", "chat/state-new-message.html"])("%s keeps every byte but the theme key", (path) => {
    const page = realPage(path);
    const raw = realPage(path);
    preparePrivacyDoc(page.doc, { me: null, accountId: null, dark: false });
    raw.doc.documentElement.setAttribute("data-theme", "light");
    expect(page.html().map((h, i) => h === raw.html()[i])).toEqual(raw.html().map(() => true));
  });
});

describe("privacy frame per picked Creator", () => {
  const acct = (id: string): AccountMeta =>
    ({ id, nickname: id, is_active: true, has_session: true, session_dead_at: null }) as AccountMeta;

  it("Creator A's identity never lands on Creator B's frame", () => {
    const ME: Record<string, { username: string; name: string }> = {
      pa: { username: "ava_test", name: "Ava Test" },
      pb: { username: "bea_test", name: "Bea Test" },
    };
    const frameFor = (param: string) => {
      const { pick } = mirrorPick([acct("pa"), acct("pb")], param);
      if (pick.kind !== "picked") throw new Error(pick.kind);
      const doc = new DOMParser().parseFromString('<body><h1 title="@yourmodel">Your Model</h1></body>', "text/html");
      preparePrivacyDoc(doc, { me: ME[pick.accountId], accountId: pick.accountId, dark: false });
      return doc.body.innerHTML;
    };
    frameFor("pa");
    const b = frameFor("pb");
    expect(b).toContain("Bea Test");
    expect(b).toContain("@bea_test");
    expect(b).not.toMatch(/ava_test|Ava Test|yourmodel|Your Model/);
  });
});
