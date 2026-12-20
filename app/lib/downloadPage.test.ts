import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import vm from "node:vm";
import { describe, expect, it } from "vitest";

const require = createRequire(import.meta.url);
const { JSDOM } = require("jsdom") as { JSDOM: new (html: string, opts: object) => { window: Window; getInternalVMContext(): vm.Context } };
const { renderPage } = require("../../desktop/scripts/make-download-site.js") as { renderPage: (html: string, site: object) => string };

const PAGE = readFileSync(resolve(__dirname, "../public/download.html"), "utf8");
const MAC_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const WIN_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36";
const ANDROID_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36";
const SHA = "ab".repeat(32);

const hosted = (android: boolean) => ({
  brand: "Acme Desktop",
  version: "0.2.9",
  built: "1 December 2026",
  serverUrl: "https://acme.example",
  askToken: false,
  allBuilds: null,
  files: {
    macArm: { href: "/download/AcmeDesktop-0.2.9-arm64.dmg", size: "120 MB" },
    macIntel: { href: "/download/AcmeDesktop-0.2.9-x64.dmg", size: "123 MB" },
    windows: { href: "/download/AcmeDesktop-Setup-0.2.9.exe", size: "104 MB" },
    ...(android ? { android: { href: "/download/AcmeDesktop-7.3.1.apk", size: "9 MB", version: "7.3.1", sha256: SHA } } : {}),
  },
  macScript: "/download/Open-AcmeDesktop.command",
});

function open(html: string, ua = MAC_UA, url = "https://acme.example/download/") {
  const dom = new JSDOM(html, { runScripts: "outside-only", url });
  const doc = dom.window.document;
  Object.defineProperty(dom.window.navigator, "userAgent", { value: ua });
  const ctx = dom.getInternalVMContext();
  doc.querySelectorAll("script:not([src])").forEach((s) => vm.runInContext(s.textContent ?? "", ctx));
  const $ = <T extends HTMLElement = HTMLElement>(sel: string) => doc.querySelector<T>(sel)!;
  const tab = (k: string) => $(`#tab-${k}`);
  const panel = (k: string) => $(`#steps-${k}`);
  const card = () => $('.dl[data-key="android"]').closest<HTMLElement>(".card")!;
  const selected = () => ["mac", "win", "android"].filter((k) => tab(k).getAttribute("aria-selected") === "true");
  const shown = () => ["mac", "win", "android"].filter((k) => !panel(k).hidden);
  return { doc, $, tab, panel, card, selected, shown };
}

describe("the committed Drive page", () => {
  it("shows no Android card or tab and no unset note", () => {
    const p = open(PAGE);
    expect(p.card().hidden).toBe(true);
    expect(p.tab("android").hidden).toBe(true);
    expect(p.panel("android").hidden).toBe(true);
    expect(p.$("#unsetNote").classList.contains("show")).toBe(false);
  });

  it("an Android phone still opens on a shown tab", () => {
    const p = open(PAGE, ANDROID_UA);
    expect(p.selected()).toEqual(["mac"]);
    expect(p.shown()).toEqual(["mac"]);
  });
});

describe("a hosted page with the Sideload APK", () => {
  const html = renderPage(PAGE, hosted(true));

  it("fills the Android card with href, size, version and sha256", () => {
    const p = open(html);
    const a = p.$<HTMLAnchorElement>('.dl[data-key="android"]');
    expect(p.card().hidden).toBe(false);
    expect(a.getAttribute("href")).toBe("/download/AcmeDesktop-7.3.1.apk");
    expect(a.textContent!.replace(/\s+/g, " ")).toContain("Download .apk");
    expect(a.querySelector(".size")!.textContent).toBe("9 MB");
    expect(p.card().textContent!.replace(/\s+/g, " ")).toContain("Android 7+");
    expect(p.card().textContent).toContain("7.3.1");
    expect(p.card().textContent).toContain(SHA);
    expect(p.$("#unsetNote").classList.contains("show")).toBe(false);
  });

  it("has three tabs and a numbered three-step Android panel", () => {
    const p = open(html);
    expect(["mac", "win", "android"].map((k) => p.tab(k).hidden)).toEqual([false, false, false]);
    const steps = [...p.panel("android").querySelectorAll(":scope > li")];
    expect(steps.map((li) => li.querySelector(".num")!.textContent)).toEqual(["1", "2", "3"]);
    expect(steps[1].textContent).toContain("Install unknown apps");
    expect(steps[1].textContent).toContain("Unknown sources");
    expect(steps[2].textContent).toContain("Acme Desktop");
    expect(steps[2].textContent).toContain("https://acme.example");
    expect(steps[2].textContent).not.toMatch(/Server URL|access token/i);
  });

  it("clicking each tab shows only its panel", () => {
    const p = open(html);
    for (const k of ["android", "win", "mac"]) {
      p.tab(k).click();
      expect(p.selected()).toEqual([k]);
      expect(p.shown()).toEqual([k]);
    }
  });

  it("an Android phone opens on the Android tab, Windows on Windows", () => {
    expect(open(html, ANDROID_UA).shown()).toEqual(["android"]);
    expect(open(html, ANDROID_UA).selected()).toEqual(["android"]);
    expect(open(html, WIN_UA).shown()).toEqual(["win"]);
    expect(open(html, MAC_UA).shown()).toEqual(["mac"]);
  });
});

describe("a hosted page without an APK", () => {
  const html = renderPage(PAGE, hosted(false));

  it("hides the Android card and tab, no unset note", () => {
    const p = open(html, ANDROID_UA);
    expect(p.card().hidden).toBe(true);
    expect(p.tab("android").hidden).toBe(true);
    expect(p.$("#unsetNote").classList.contains("show")).toBe(false);
    expect(p.shown()).toEqual(["mac"]);
  });
});

describe("hosted Inflowwww page served on demo host", () => {
  const inflowwwwHosted = renderPage(PAGE, {
    brand: "Inflowwww",
    version: "0.2.12",
    built: "16 December 2026",
    serverUrl: "https://app.inflowwww.com",
    askToken: true,
    allBuilds: null,
    files: {
      macArm: { href: "/download/Inflowwww-0.2.12-arm64.dmg", size: "120 MB" },
      macIntel: { href: "/download/Inflowwww-0.2.12-x64.dmg", size: "124 MB" },
      windows: { href: "/download/Inflowwww-Setup-0.2.12.exe", size: "104 MB" },
    },
    macScript: "/download/Open-Inflowwww.command",
  });

  it("uses demo origin in helper command, hides Drive step, and tells user to enter demo URL with blank token", () => {
    const p = open(inflowwwwHosted, MAC_UA, "https://demo.inflowwww.com/download");
    expect(p.$("#helperCmd").textContent).toBe("curl -fsSL https://demo.inflowwww.com/download/Open-Inflowwww.command | bash");
    expect([...p.panel("mac").querySelectorAll(".drive-only")].every((el) => (el as HTMLElement).hidden)).toBe(true);
    const signin = p.panel("mac").querySelector(".signin")!.textContent!;
    expect(signin).toContain("https://demo.inflowwww.com");
    expect(signin).toContain("leave the access token blank");
    expect(signin).not.toContain("?t=");
  });

  it("keeps app.inflowwww.com and token copy on the production host", () => {
    const p = open(inflowwwwHosted, MAC_UA, "https://app.inflowwww.com/download");
    expect(p.$("#helperCmd").textContent).toBe("curl -fsSL https://app.inflowwww.com/download/Open-Inflowwww.command | bash");
    const signin = p.panel("mac").querySelector(".signin")!.textContent!;
    expect(signin).toContain("https://app.inflowwww.com");
    expect(signin).toContain("?t=");
  });
});
