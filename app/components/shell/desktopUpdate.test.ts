import { describe, expect, it } from "vitest";

import {
  asPlatform,
  INITIAL_UPDATE,
  needsUpdate,
  parseUpdateInfo,
  updateCommand,
  updateReducer,
  type UpdateInfo,
} from "./desktopUpdate";

const AE: UpdateInfo = {
  version: "0.2.10",
  scripts: { darwin: "/download/Open-AcmeDesktop.command", win32: "/download/Update-AcmeDesktop.ps1" },
};

describe("updateCommand", () => {
  it.each([
    ["darwin", "curl -fsSL https://acme.example/download/Open-AcmeDesktop.command | bash"],
    ["win32", "irm https://acme.example/download/Update-AcmeDesktop.ps1 | iex"],
    ["linux", null],
    [null, null],
  ] as const)("%s → %s", (platform, want) => {
    expect(updateCommand(AE, platform, "https://acme.example")).toBe(want);
  });

  it("linux gets curl | bash", () => {
    expect(updateCommand({ version: "1.0.0", scripts: { linux: "/download/Update-X.sh" } }, "linux", "https://a.test")).toBe(
      "curl -fsSL https://a.test/download/Update-X.sh | bash",
    );
  });
});

describe("parseUpdateInfo", () => {
  it.each([
    [null, null],
    ["0.2.10", null],
    [{ version: "latest" }, null],
    [{ version: "0.2.10" }, { version: "0.2.10", scripts: {} }],
    [
      { version: "0.2.10", scripts: { darwin: "/download/Open-X.command", win32: "https://evil.test/x.ps1", linux: "/a b.sh", freebsd: "/x" } },
      { version: "0.2.10", scripts: { darwin: "/download/Open-X.command" } },
    ],
  ])("%j → %j", (raw, want) => {
    expect(parseUpdateInfo(raw)).toEqual(want);
  });
});

describe("needsUpdate", () => {
  it.each([
    ["0.2.9", AE, null, true],
    ["0.2.6", AE, "0.2.6", true],
    ["0.2.9", AE, "0.2.10", false],
    ["0.2.10", AE, null, false],
    ["0.2.11", AE, null, false],
    ["unknown", AE, null, false],
    [undefined, AE, null, false],
    ["0.2.9", null, null, false],
  ] as const)("installed %s, closed %s → %s", (installed, info, closed, want) => {
    expect(needsUpdate(installed, info, closed)).toBe(want);
  });
});

describe("updateReducer", () => {
  it("copied only while open, toggle resets copied, fade clears it", () => {
    let s = updateReducer(INITIAL_UPDATE, { type: "loaded", info: AE });
    expect(updateReducer(s, { type: "copied" })).toBe(s);
    s = updateReducer(s, { type: "toggle" });
    s = updateReducer(s, { type: "copied" });
    expect(s).toEqual({ info: AE, open: true, copied: true });
    expect(updateReducer(s, { type: "copyFaded" }).copied).toBe(false);
    expect(updateReducer(s, { type: "toggle" })).toEqual({ info: AE, open: false, copied: false });
    const faded = updateReducer(s, { type: "copyFaded" });
    expect(updateReducer(faded, { type: "copyFaded" })).toBe(faded);
  });

  it("asPlatform keeps only the three shells", () => {
    expect(["darwin", "win32", "linux", "freebsd", undefined].map(asPlatform)).toEqual(["darwin", "win32", "linux", null, null]);
  });
});
