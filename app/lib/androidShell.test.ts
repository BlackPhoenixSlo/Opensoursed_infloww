import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { isAndroidShell, nativePushReady, shellSave } from "@/lib/androidShell";
import { downloadCsv } from "@/lib/csv";
import { saveBlob } from "@/lib/saveFile";
import { onNotice, type Notice } from "@/lib/notices";

type Stub = { isNativePlatform?: () => boolean; getPlatform?: () => string; Plugins?: Record<string, unknown> };
const win = window as unknown as { Capacitor?: Stub };

const saveFile = vi.fn();
const shell = (platform = "android", native = true, plugins: Record<string, unknown> = { AndroidShell: { saveFile } }) => {
  win.Capacitor = { isNativePlatform: () => native, getPlatform: () => platform, Plugins: plugins };
};

let notices: Notice[] = [];
let stop: () => void = () => {};
let clicks: string[] = [];
beforeEach(() => {
  notices = [];
  stop = onNotice((n) => notices.push(n));
  clicks = [];
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    clicks.push(this.download);
  });
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
  saveFile.mockReset().mockResolvedValue({ name: "x.csv", folder: "Downloads" });
});
afterEach(() => {
  stop();
  delete win.Capacitor;
  vi.restoreAllMocks();
});

const bytesOf = (b64: string) => Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
const sentData = () => saveFile.mock.calls[0][0].data as string;
const aCsv = () => new Blob(["a,b\n1,2"], { type: "text/csv;charset=utf-8" });

describe("isAndroidShell", () => {
  it.each<[string, () => void, boolean]>([
    ["no Capacitor", () => {}, false],
    ["web platform", () => shell("web", false), false],
    ["iOS native", () => shell("ios"), false],
    ["android but not native", () => shell("android", false), false],
    ["android native", () => shell(), true],
  ])("%s → %s", (_, set, want) => {
    set();
    expect(isAndroidShell()).toBe(want);
  });
});

describe("nativePushReady", () => {
  const info = vi.fn();
  const on = (platform: string, native: boolean, answer: () => unknown) => {
    info.mockReset().mockImplementation(answer);
    shell(platform, native, { AndroidShell: { info } });
  };
  it.each<[string, () => void, boolean, number]>([
    ["no Capacitor", () => info.mockReset(), true, 0],
    ["iOS native", () => on("ios", true, async () => ({ pushReady: false })), true, 0],
    ["android not native", () => on("android", false, async () => ({ pushReady: false })), true, 0],
    ["android pushReady true", () => on("android", true, async () => ({ pushReady: true })), true, 1],
    ["android pushReady false", () => on("android", true, async () => ({ pushReady: false })), false, 1],
    ["info rejects", () => on("android", true, () => Promise.reject(new Error("x"))), false, 1],
    ["info throws synchronously", () => on("android", true, () => { throw new Error("x"); }), false, 1],
    ["plugin missing", () => { info.mockReset(); shell("android", true, {}); }, false, 0],
    ['pushReady "yes"', () => on("android", true, async () => ({ pushReady: "yes" })), false, 1],
    ["pushReady 1", () => on("android", true, async () => ({ pushReady: 1 })), false, 1],
  ])("%s → %s", async (_, set, want, calls) => {
    set();
    await expect(nativePushReady()).resolves.toBe(want);
    expect(info).toHaveBeenCalledTimes(calls);
  });
});

describe("saveBlob in the Android shell", () => {
  beforeEach(() => shell());

  it("sends the bytes as base64 with the bare MIME type, toasts the folder, clicks no anchor", async () => {
    await expect(saveBlob("x.csv", aCsv())).resolves.toBeUndefined();
    expect(saveFile).toHaveBeenCalledTimes(1);
    expect(saveFile).toHaveBeenCalledWith({ name: "x.csv", mime: "text/csv", data: "YSxiCjEsMg==" });
    expect(notices.map((n) => [n.label, n.text])).toEqual([["Download", "Saved to Downloads"]]);
    expect(clicks).toEqual([]);
    expect(URL.createObjectURL).not.toHaveBeenCalled();
  });

  it("names the app-specific folder the shell reports, one notice per save", async () => {
    const path = "/storage/emulated/0/Android/data/com.inflowwww.app/files/Download";
    saveFile.mockResolvedValueOnce({ name: "x.csv", folder: path });
    await saveBlob("x.csv", aCsv());
    await saveBlob("x.csv", aCsv());
    expect(notices.map((n) => n.text)).toEqual([`Saved to ${path}`, "Saved to Downloads"]);
    expect(new Set(notices.map((n) => n.id)).size).toBe(2);
  });

  it("an untyped Blob goes as application/octet-stream", async () => {
    await saveBlob("x.bin", new Blob(["z"]));
    expect(saveFile.mock.calls[0][0].mime).toBe("application/octet-stream");
  });

  it("keeps every byte: 0–255 repeated past one encode chunk, and UTF-8 text", async () => {
    const big = new Uint8Array(200_000).map((_, i) => i % 256);
    await saveBlob("big.bin", new Blob([big]));
    expect(bytesOf(sentData())).toEqual(big);
    saveFile.mockClear();
    await saveBlob("u.csv", new Blob(["café,ü"], { type: "text/csv" }));
    expect(bytesOf(sentData())).toEqual(new Uint8Array([0x63, 0x61, 0x66, 0xc3, 0xa9, 0x2c, 0xc3, 0xbc]));
  });

  it.each<[string, () => void]>([
    ["saveFile rejects", () => saveFile.mockRejectedValue(new Error("disk full"))],
    ["the plugin is missing", () => shell("android", true, {})],
    ["the shell answers without a receipt", () => saveFile.mockResolvedValue({})],
    ["the shell answers nothing", () => saveFile.mockResolvedValue(undefined)],
  ])("%s → rejects Couldn't save, no notice of its own, no anchor", async (_, set) => {
    set();
    await expect(saveBlob("x.csv", aCsv())).rejects.toThrow("Couldn't save x.csv");
    expect(notices).toEqual([]);
    expect(clicks).toEqual([]);
  });

  it("a path separator in the name never reaches saveFile", async () => {
    await shellSave("a/../b\\c.pdf", aCsv());
    expect(saveFile.mock.calls[0][0].name).toBe("a_.._b_c.pdf");
  });

  it("a throwing notice listener after a good save still resolves", async () => {
    const err = vi.spyOn(console, "error").mockImplementation(() => {});
    const off = onNotice(() => { throw new Error("boom"); });
    try {
      await expect(shellSave("x.csv", aCsv())).resolves.toBeUndefined();
      expect(notices.map((n) => n.text)).toEqual(["Saved to Downloads"]);
    } finally {
      off();
      err.mockRestore();
    }
  });

  it("a synchronous throw from saveFile is a rejection too", async () => {
    saveFile.mockImplementation(() => { throw new Error("sync"); });
    await expect(shellSave("x.csv", aCsv())).rejects.toThrow("Couldn't save x.csv");
  });

  it("downloadCsv sends the CSV text; a failed save shows one Couldn't save notice", async () => {
    downloadCsv("t.csv", [["a", "b"], [1, 2]]);
    await vi.waitFor(() => expect(notices.map((n) => n.text)).toEqual(["Saved to Downloads"]));
    expect(new TextDecoder().decode(bytesOf(sentData()))).toBe("a,b\n1,2");
    saveFile.mockRejectedValue(new Error("denied"));
    downloadCsv("t.csv", [["a"]]);
    await vi.waitFor(() => expect(notices.map((n) => n.text)).toEqual(["Saved to Downloads", "Couldn't save t.csv"]));
  });
});

describe("saveBlob outside the Android shell", () => {
  it.each<[string, () => void]>([
    ["browser", () => {}],
    ["iOS app", () => shell("ios")],
  ])("%s: the anchor, same name, no saveFile, no toast", async (_, set) => {
    set();
    await expect(saveBlob("x.csv", aCsv())).resolves.toBeUndefined();
    expect(clicks).toEqual(["x.csv"]);
    expect(saveFile).not.toHaveBeenCalled();
    expect(notices).toEqual([]);
  });

  it("a browser that cannot make a blob URL: saveBlob rejects, downloadCsv shows the failure", async () => {
    URL.createObjectURL = vi.fn(() => { throw new Error("no blob URLs"); });
    await expect(saveBlob("x.csv", aCsv())).rejects.toThrow("no blob URLs");
    expect(() => downloadCsv("t.csv", [["a"]])).not.toThrow();
    await vi.waitFor(() => expect(notices.map((n) => n.text)).toEqual(["no blob URLs"]));
  });
});

describe("download-anchor guard", () => {
  const ROOT = resolve(__dirname, "..");
  const sources = (dir: string): string[] => readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    if (statSync(p).isDirectory()) return sources(p);
    return /\.tsx?$/.test(f) && !/\.test\.tsx?$/.test(f) ? [p] : [];
  });
  const ANCHOR = /<a(?=\s)(?:"[^"]*"|'[^']*'|[^>{}"']|\{(?:[^{}]|\{[^{}]*\})*\})*?\sdownload(?=[\s=/>])|\.download\s*=/;
  const SOURCE = /URL\.createObjectURL|toDataURL\(|["'`](?:data|blob):/;
  const flagged = () => ["lib", "components", "hooks", "app", "contexts"]
    .flatMap((d) => sources(join(ROOT, d)))
    .filter((p) => { const s = readFileSync(p, "utf8"); return ANCHOR.test(s) && SOURCE.test(s); })
    .map((p) => relative(ROOT, p));

  it("matches a download attribute on a later line of the tag, never a non-anchor download prop", () => {
    expect(ANCHOR.test('<a href={x}\n  className="y" download="t.csv">')).toBe(true);
    expect(ANCHOR.test("a.download = name;")).toBe(true);
    expect(ANCHOR.test("<Panel\n  download={{ run }} />")).toBe(false);
    expect(ANCHOR.test("<a href={x}>Download</a>")).toBe(false);
    expect(ANCHOR.test('<a href={u} onClick={() => go()}\n  download="t.csv">')).toBe(true);
    expect(ANCHOR.test('<a href={n > 0 ? dataUrl : fallback} download>')).toBe(true);
    expect(ANCHOR.test('<a onClick={() => { go(); }} download="t.csv">')).toBe(true);
    expect(ANCHOR.test('<a href={x} download-label="y">')).toBe(false);
    expect(ANCHOR.test('<a-card href={x} download>')).toBe(false);
    expect(ANCHOR.test('<a download="x.csv" href="data:text/csv,x">')).toBe(true);
    expect(ANCHOR.test('<a title="click to download this" href={x}>')).toBe(false);
    expect(ANCHOR.test("<a title='a download' href={x}>")).toBe(false);
    expect(SOURCE.test('href="blob:abc"')).toBe(true);
  });

  it("every blob or data download outside the saveFile module goes through it", () => {
    const files = flagged();
    expect(files).toContain("lib/saveFile.ts");
    for (const f of ["components/messages/CsvExportButton.tsx", "components/growth/SensitiveWordsPage.tsx",
      "components/growth/ScriptsImportDialogs.tsx", "components/vault/VaultManagePanel.tsx"]) expect(files).not.toContain(f);
    const missing = files.filter((f) => f !== "lib/saveFile.ts")
      .filter((f) => !/import\s*{[^}]*\b(saveBlob|downloadBlob)\b[^}]*}\s*from\s*["']@\/lib\/saveFile["']/.test(readFileSync(join(ROOT, f), "utf8")));
    expect(missing).toEqual([]);
  });
});
