import { describe, expect, it } from "vitest";
import { fileNeedsIsolation } from "./vitestIsolation";

describe("fileNeedsIsolation", () => {
  it.each([
    ['vi.mock("@/lib/relay", () => ({}))', true],
    ['vi.doMock("./a", () => ({}))', true],
    ['vi.stubGlobal("fetch", fn)', true],
    ['vi.stubEnv("NODE_ENV", "production")', true],
    ["vi.resetModules()", true],
    ['process.env.TZ = "UTC"', true],
    ["delete process.env.FOO", true],
    ['Object.defineProperty(window, "location", {})', true],
    ['Object.defineProperty(navigator, "userAgent", {})', true],
    ["globalThis.fetch = fn", true],
    ["global.WebSocket = Fake", true],
    ['vi.spyOn(globalThis, "fetch")', true],
    ['vi.spyOn(Date, "now")', true],
    ['vi.spyOn(console, "warn")', true],
    ["vi.useFakeTimers()", true],
    ["if (globalThis.fetch === fn) return;", false],
    ['vi.spyOn(api, "get")', false],
    ['import { describe, it, expect } from "vitest";\nit("pure", () => expect(1).toBe(1));', false],
    ['const x = process.env.NODE_ENV;\nexpect(x).toBeDefined();', false],
  ] as const)("classifies %s -> %s", (src, want) => {
    expect(fileNeedsIsolation(src)).toBe(want);
  });
});
