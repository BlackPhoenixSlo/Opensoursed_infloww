import { afterEach, describe, expect, it, vi } from "vitest";

import { copyPlatformName, type Platform } from "@/lib/platform";
import { dateOnly, notOnPlatformTitle, reconnectText, unreachableText } from "./LinksListFrame";

afterEach(() => vi.unstubAllEnvs());

describe("dateOnly", () => {
  it("read a naive stamp as UTC in a New York browser", () => {
    vi.stubEnv("TZ", "America/New_York");
    expect(dateOnly("2026-10-19T23:30:00", "UTC"))
      .toBe(new Date("2026-10-19T12:00:00Z").toLocaleDateString(undefined, { timeZone: "UTC" }));
    expect(dateOnly(null, "UTC")).toBe("—");
  });
});

describe("LinksListFrame copy names the Creator's platform", () => {
  it.each<[string, (p: string) => unknown, Platform, unknown]>([
    ["reconnect", reconnectText, "onlyfans",
      { text: "Creator's OnlyFans account is disconnected from Infloww", relink: "Relink OnlyFans account" }],
    ["reconnect", reconnectText, "privacy",
      { text: "Creator's privacy.com.br account is disconnected from Infloww", relink: "Relink privacy.com.br account" }],
    ["unreachable", (p) => unreachableText(p), "onlyfans", "OnlyFans not reachable — showing nothing."],
    ["unreachable", (p) => unreachableText(p), "privacy", "privacy.com.br not reachable — showing nothing."],
    ["row box title", notOnPlatformTitle, "onlyfans", "Not on OnlyFans"],
    ["row box title", notOnPlatformTitle, "privacy", "Not on privacy.com.br"],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toEqual(want);
  });
});
