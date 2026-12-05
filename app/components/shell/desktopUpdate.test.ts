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

const UPDATE: UpdateInfo = {
  version: "0.2.10",
  scripts: { darwin: "/download/Open-Example.command", win32: "/download/Update-Example.ps1" },
};

describe("updateCommand", () => {
  it.each([
    ["darwin", "curl -fsSL https://example.test/download/Open-Example.command | bash"],
    ["win32", "irm https://example.test/download/Update-Example.ps1 | iex"],
    ["linux", null],
    [null, null],
  ] as const)("%s → %s", (platform, want) => {
    expect(updateCommand(UPDATE, platform, "https://example.test")).toBe(want);
  });

  it.each(["http://example.test", "https://example.test/path", "not a URL"] as const)(
    "rejects origin %s",
    (origin) => expect(updateCommand(UPDATE, "win32", origin)).toBeNull(),
  );

  it("linux gets curl | bash", () => {
    expect(updateCommand({ version: "1.0.0", scripts: { linux: "/download/Update-X.sh" } }, "linux", "https://example.test")).toBe(
      "curl -fsSL https://example.test/download/Update-X.sh | bash",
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
      { version: "0.2.10", scripts: { darwin: "/download/Open-X.command", win32: "https://example.test/x.ps1", linux: "/a b.sh", freebsd: "/x" } },
      { version: "0.2.10", scripts: { darwin: "/download/Open-X.command" } },
    ],
  ])("%j → %j", (raw, want) => {
    expect(parseUpdateInfo(raw)).toEqual(want);
  });

  it.each(["/download/../x", "/other/x", "/download/..", "/download/.", "/download/a..sh"])(
    "rejects script path %s",
    (script) => expect(parseUpdateInfo({ version: "1.0.0", scripts: { linux: script } })?.scripts).toEqual({}),
  );
});

describe("needsUpdate", () => {
  it.each([
    ["0.2.9", UPDATE, null, true],
    ["0.2.6", UPDATE, "0.2.6", true],
    ["0.2.9", UPDATE, "0.2.10", false],
    ["0.2.10", UPDATE, null, false],
    ["0.2.11", UPDATE, null, false],
    ["unknown", UPDATE, null, false],
    [undefined, UPDATE, null, false],
    ["0.2.9", null, null, false],
  ] as const)("installed %s, closed %s → %s", (installed, info, closed, want) => {
    expect(needsUpdate(installed, info, closed)).toBe(want);
  });
});

describe("updateReducer", () => {
  it("copied only while open, toggle resets copied, fade clears it", () => {
    let s = updateReducer(INITIAL_UPDATE, { type: "loaded", info: UPDATE });
    expect(updateReducer(s, { type: "copied" })).toBe(s);
    s = updateReducer(s, { type: "toggle" });
    s = updateReducer(s, { type: "copied" });
    expect(s).toEqual({ info: UPDATE, open: true, copied: true });
    expect(updateReducer(s, { type: "copyFaded" }).copied).toBe(false);
    expect(updateReducer(s, { type: "toggle" })).toEqual({ info: UPDATE, open: false, copied: false });
    const faded = updateReducer(s, { type: "copyFaded" });
    expect(updateReducer(faded, { type: "copyFaded" })).toBe(faded);
  });

  it("asPlatform keeps only the three shells", () => {
    expect(["darwin", "win32", "linux", "freebsd", undefined].map(asPlatform)).toEqual(["darwin", "win32", "linux", null, null]);
  });
});
