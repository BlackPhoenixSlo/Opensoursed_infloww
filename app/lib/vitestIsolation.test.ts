import { describe, expect, it } from "vitest";
import { fileNeedsIsolation, jsdomFileNeedsIsolation } from "./vitestIsolation";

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

describe("jsdomFileNeedsIsolation", () => {
  it.each([
    ['vi.mock("@/lib/relay", () => ({}))', true],
    ['vi.doMock("./a", () => ({}))', true],
    ["vi.resetModules()", true],
    ["vi.hoisted(() => 1)", true],
    ["window.matchMedia = fn", true],
    ["document.cookie = 'a=1'", true],
    ["history.pushState({}, '', '/x')", true],
    ["HTMLElement.prototype.scrollIntoView = fn", true],
    ['Object.defineProperty(window, "innerWidth", {})', true],
    ['vi.spyOn(window, "addEventListener")', true],
    ["// @" + "vitest-environment node", true],
    ['// @' + 'vitest-environment-options {"url":"https://example.test/"}', true],
    ['import { sweep } from "@/test-support/fanvueControlSweep";', true],
    ['import { mount } from "@/lib/ofMirrorChrome";', true],
    ['document.documentElement.innerHTML = "<body></body>";', true],
    ["vi.useFakeTimers()", true],
    ['import { resetActorRenewal } from "@/lib/actorRenew";', true],
    ['import { resetCellFlagForTests } from "@/lib/cellFlag";', true],
    ["URL.createObjectURL = () => 'blob:1'", true],
    ['vi.stubGlobal("fetch", fn)', false],
    ['render(<div />); document.body.innerHTML = ""; ' + 'local' + 'Storage.setItem("k", "v");', false],
  ] as const)("classifies %s -> %s", (src, want) => {
    expect(jsdomFileNeedsIsolation(src)).toBe(want);
  });
});
