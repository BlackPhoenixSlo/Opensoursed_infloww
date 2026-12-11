import { afterEach, describe, expect, it, vi } from "vitest";

import { CHUNK_ERROR_BOOT_SCRIPT } from "./chunkReloadScript";
import { RELOAD_CAUSE_KEY, reloadFor, takeReloadCause, uaFamily } from "./reloadCause";

afterEach(() => {
  sessionStorage.clear();
  vi.restoreAllMocks();
  delete (window as Window & { __perfLogNoIngest?: boolean }).__perfLogNoIngest;
});

describe("reloadCause", () => {
  it("the inline chunk-error handler writes chunk_error before it reloads", () => {
    const store = new Map<string, string>();
    const handlers: Record<string, (ev: unknown) => void> = {};
    const seen: (string | undefined)[] = [];
    new Function("addEventListener", "location", "sessionStorage", "console", CHUNK_ERROR_BOOT_SCRIPT)(
      (type: string, fn: (ev: unknown) => void) => { handlers[type] = fn; },
      { reload: () => seen.push(store.get(RELOAD_CAUSE_KEY)) },
      { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v) },
      { warn: () => {} },
    );
    handlers.unhandledrejection({ reason: new Error("Failed to load chunk /a.js") });
    expect(seen).toEqual([expect.stringMatching(/^chunk_error@\d+$/)]);
    sessionStorage.setItem(RELOAD_CAUSE_KEY, seen[0]!);
    expect(takeReloadCause("reload")).toBe("chunk_error");
  });

  it("reloadFor writes the cause before reloading", () => {
    const seen: (string | null)[] = [];
    reloadFor("deploy_notice", () => seen.push(sessionStorage.getItem(RELOAD_CAUSE_KEY)));
    expect(seen).toEqual([expect.stringMatching(/^deploy_notice@\d+$/)]);
  });

  const NOW = 1_800_000_000_000;
  it.each([
    ["chunk_error@" + (NOW - 1_000), "reload", "chunk_error"],
    ["deploy_notice@" + NOW, undefined, "deploy_notice"],
    ["deploy_notice@" + (NOW - 31_000), "reload", undefined],
    ["deploy_notice@" + NOW, "navigate", undefined],
    ["deploy_notice", "reload", undefined],
    ["typed text@" + NOW, "reload", undefined],
    ["", "reload", undefined],
  ])("take %j on a %j navigation → %j and clears it", (stored, navType, want) => {
    sessionStorage.setItem(RELOAD_CAUSE_KEY, stored);
    expect(takeReloadCause(navType, NOW)).toBe(want);
    expect(sessionStorage.getItem(RELOAD_CAUSE_KEY)).toBeNull();
  });

  it.each([
    ["Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36", "chrome"],
    ["Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0", "edge"],
    ["Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 OPR/115.0", "opera"],
    ["Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) SamsungBrowser/26.0 Chrome/122.0 Mobile Safari/537.36", "samsung"],
    ["Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0", "firefox"],
    ["Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1", "safari"],
    ["Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/131.0 Mobile/15E148 Safari/604.1", "chrome"],
    ["curl/8.0", "other"],
  ])("uaFamily(%s) → %s", (ua, want) => {
    expect(uaFamily(ua)).toBe(want);
  });

  it.each([["deploy_notice", "deploy_notice"], ["bogus", undefined]])(
    "next tab.open carries stored cause %j as %j, stamped with this document's load time", async (stored, want) => {
      const t0 = Date.now();
      sessionStorage.setItem("chatterly:perf-tab-opened-at", "1000");
      sessionStorage.setItem(RELOAD_CAUSE_KEY, `${stored}@${t0}`);
      (window as Window & { __perfLogNoIngest?: boolean }).__perfLogNoIngest = true;
      vi.resetModules();
      const { perfSnapshot } = await import("./perfLog");
      const tab = perfSnapshot().find((e) => e.kind === "tab")!;
      expect(tab.meta?.reloadCause).toBe(want);
      expect(tab.ts).toBeGreaterThanOrEqual(t0);
      expect(tab.meta?.ua).toBe("other");
      expect(sessionStorage.getItem(RELOAD_CAUSE_KEY)).toBeNull();
    });
});
