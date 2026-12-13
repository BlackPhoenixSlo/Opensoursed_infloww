import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CHUNK_ERROR_BOOT_SCRIPT } from "./chunkReloadScript";
import REGISTRY from "./perfKinds.json";
import { DESKTOP_CAUSES, hardNavFor, invalidateForBootCause, RELOAD_CAUSE_KEY, reloadFor, takeReloadCause, uaFamily } from "./reloadCause";

afterEach(() => {
  sessionStorage.clear();
  vi.restoreAllMocks();
  delete (window as Window & { __perfLogNoIngest?: boolean }).__perfLogNoIngest;
});

describe("reloadCause", () => {
  it("DESKTOP_CAUSES are exactly the registry's desktop_* causes bar desktop_main", () => {
    const desktop = REGISTRY.kinds.tab.reloadCause.filter((c) => c.startsWith("desktop_") && c !== "desktop_main");
    expect(desktop).toEqual([...DESKTOP_CAUSES]);
  });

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

  it("hardNavFor writes the cause before navigating", () => {
    const seen: [string, string | null][] = [];
    hardNavFor("logout", "/", (u) => seen.push([u, sessionStorage.getItem(RELOAD_CAUSE_KEY)]));
    expect(seen).toEqual([["/", expect.stringMatching(/^logout@\d+$/)]]);
  });

  const NOW = 1_800_000_000_000;
  it.each([
    ["chunk_error@" + (NOW - 1_000), "reload", false, "chunk_error"],
    ["deploy_notice@" + NOW, undefined, false, "deploy_notice"],
    ["deploy_notice@" + (NOW - 31_000), "reload", false, "unrecorded"],
    ["deploy_notice@" + NOW, "navigate", false, undefined],
    ["deploy_notice", "reload", false, "unrecorded"],
    ["typed text@" + NOW, "reload", false, "unrecorded"],
    ["", "reload", false, "unrecorded"],
    ["", "reload", true, "discarded"],
    ["", "navigate", false, undefined],
    ["", undefined, false, undefined],
    ["logout@" + NOW, "navigate", false, "logout"],
    ["username_link@" + NOW, "navigate", false, "username_link"],
    ["signed_in@" + NOW, "reload", false, "unrecorded"],
    ["desktop_main@" + NOW, "back_forward", false, undefined],
    ["desktop_crash@" + NOW, "navigate", false, "desktop_crash"],
    ["desktop_unresponsive@" + NOW, "reload", false, "desktop_unresponsive"],
    ["desktop_reload@" + NOW, "reload", false, "desktop_reload"],
    ["desktop_capture@" + NOW, "reload", false, "desktop_capture"],
    ["desktop_reconnect@" + NOW, "navigate", false, "desktop_reconnect"],
    ["desktop_relaunch@" + NOW, "navigate", false, "desktop_relaunch"],
    ["desktop_open_chat@" + NOW, "navigate", false, "desktop_open_chat"],
    ["desktop_crash@" + NOW, "back_forward", false, undefined],
    ["desktop_reload@" + (NOW - 31_000), "reload", false, "unrecorded"],
  ])("take %j on a %j navigation (discarded %j) → %j and clears it", (stored, navType, discarded, want) => {
    sessionStorage.setItem(RELOAD_CAUSE_KEY, stored);
    expect(takeReloadCause(navType, NOW, discarded)).toBe(want);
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

describe("a hard navigation Next did by itself", () => {
  it("names build_changed when this tab last loaded another build and nothing else claimed the load", () => {
    expect(takeReloadCause("navigate", Date.now(), false, "A")).toBeUndefined();
    expect(takeReloadCause("navigate", Date.now(), false, "A")).toBeUndefined();
    expect(takeReloadCause("navigate", Date.now(), false, "B")).toBe("build_changed");
    expect(takeReloadCause("navigate", Date.now(), false, "B")).toBeUndefined();
  });

  it("a recorded cause still wins, and a reload stays a reload", () => {
    takeReloadCause("navigate", Date.now(), false, "A");
    hardNavFor("logout", "/", () => {});
    expect(takeReloadCause("navigate", Date.now(), false, "B")).toBe("logout");
    expect(takeReloadCause("reload", Date.now(), false, "C")).toBe("unrecorded");
  });

  it("NLW count guard: unchanged build with no recorded cause performs 0 sessionStorage writes/deletes", () => {
    takeReloadCause("navigate", Date.now(), false, "A");
    const setSpy = vi.spyOn(Storage.prototype, "setItem");
    const remSpy = vi.spyOn(Storage.prototype, "removeItem");
    expect(takeReloadCause("navigate", Date.now(), false, "A")).toBeUndefined();
    expect(setSpy).toHaveBeenCalledTimes(0);
    expect(remSpy).toHaveBeenCalledTimes(0);
    setSpy.mockRestore();
    remSpy.mockRestore();
  });
});

describe("invalidateForBootCause", () => {
  const ACCOUNTS = { accounts: [{ account_id: "old" }] };

  async function fetchesOnMount(cause: Parameters<typeof invalidateForBootCause>[1]) {
    const qc = new QueryClient();
    qc.setQueryData(["accounts"], ACCOUNTS, { updatedAt: Date.now() - 1000 });
    qc.setQueryData(["accounts", "u1"], ACCOUNTS, { updatedAt: Date.now() - 1000 });
    invalidateForBootCause(qc, cause);
    const queryFn = vi.fn(async () => ({ accounts: [{ account_id: "old" }, { account_id: "captured" }] }));
    const stops = [["accounts"], ["accounts", "u1"]].map((queryKey) =>
      new QueryObserver(qc, { queryKey, queryFn, staleTime: 30_000 }).subscribe(() => {}));
    await vi.waitFor(() => expect(queryFn.mock.calls.length).toBeGreaterThanOrEqual(cause === "desktop_capture" ? 2 : 0));
    await new Promise((r) => setTimeout(r, 10));
    stops.forEach((stop) => stop());
    return { calls: queryFn.mock.calls.length, data: qc.getQueryData(["accounts"]) };
  }

  it("a 1 s old persisted accounts list refetches on mount after the shell's post-capture reload", async () => {
    const { calls, data } = await fetchesOnMount("desktop_capture");
    expect(calls).toBe(2);
    expect(data).toEqual({ accounts: [{ account_id: "old" }, { account_id: "captured" }] });
  });

  it.each(["desktop_reload", "unrecorded", undefined] as const)("%s keeps a fresh persisted accounts list", async (cause) => {
    expect((await fetchesOnMount(cause)).calls).toBe(0);
  });

  it("remembers the cause takeReloadCause handed out at boot", async () => {
    sessionStorage.setItem(RELOAD_CAUSE_KEY, `desktop_capture@${Date.now()}`);
    expect(takeReloadCause("reload")).toBe("desktop_capture");
    const qc = { invalidateQueries: vi.fn(async () => {}) };
    invalidateForBootCause(qc);
    expect(qc.invalidateQueries).toHaveBeenCalledWith({ queryKey: ["accounts"], refetchType: "none" });
  });
});
