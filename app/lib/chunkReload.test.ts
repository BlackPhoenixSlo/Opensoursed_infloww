import { afterEach, describe, expect, it, vi } from "vitest";
import { render } from "@testing-library/react";
import { createElement } from "react";

import {
  CHUNK_RELOAD_RESET_MS, isStaleChunkError, reloadOnStaleChunk,
} from "./chunkReload";
import { CHUNK_ERROR_BOOT_SCRIPT } from "./chunkReloadScript";

const reloadOnStale = vi.hoisted(() => vi.fn());
vi.mock("@/lib/errorReporter", () => ({ reportError: () => {} }));

afterEach(() => { vi.restoreAllMocks(); vi.doUnmock("./chunkReload"); });

function store(init: Record<string, string> = {}) {
  const m = new Map(Object.entries(init));
  return { m, getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); } };
}

describe("isStaleChunkError", () => {
  it.each([
    ["ChunkLoadError name", Object.assign(new Error("x"), { name: "ChunkLoadError" }), true],
    ["webpack", new Error("Loading chunk 812 failed."), true],
    ["webpack css", Object.assign(new Error("Loading CSS chunk 812 failed.\n(/_next/static/css/a.css)"), { code: "CSS_CHUNK_LOAD_FAILED" }), true],
    ["turbopack", new Error("Failed to load chunk /_next/static/chunks/a.js from module 1"), true],
    ["chrome dynamic import", new TypeError("Failed to fetch dynamically imported module: /a.js"), true],
    ["firefox dynamic import", new TypeError("error loading dynamically imported module: /a.js"), true],
    ["unrelated", new Error("x is not a function"), false],
    ["null", null, false],
    ["string", "Loading chunk 1 failed", false],
  ])("%s", (_n, err, want) => {
    expect(isStaleChunkError(err)).toBe(want);
  });
});

describe("reloadOnStaleChunk", () => {
  const stale = new Error("Failed to load chunk /a.js");

  it("flushes drafts, notes chunk_error, reloads once", () => {
    const s = store();
    const order: string[] = [];
    const ok = reloadOnStaleChunk(stale, {
      store: s, now: 1_000_000, flush: () => order.push("flush"), reload: () => order.push("reload"),
    });
    expect(ok).toBe(true);
    expect(order).toEqual(["flush", "reload"]);
    expect(s.m.get("chatterly:chunk-reload-count")).toBe("1");
    expect(s.m.get("chatterly:chunk-reload-attempted")).toBe("1000000");
    expect(sessionStorage.getItem("chatterly:reload-cause")).toMatch(/^chunk_error@\d+$/);
  });

  it("held (send in flight, draft extras, stash) → no reload, no flush, guard untouched", () => {
    const reload = vi.fn();
    const flush = vi.fn();
    const s = store();
    expect(reloadOnStaleChunk(stale, { store: s, now: 1_000_000, reload, flush, held: () => true })).toBe(false);
    expect(reload).not.toHaveBeenCalled();
    expect(flush).not.toHaveBeenCalled();
    expect(s.m.size).toBe(0);
    expect(reloadOnStaleChunk(stale, { store: s, now: 1_000_000, reload, flush, held: () => false })).toBe(true);
  });

  it("ignores unrelated errors", () => {
    const reload = vi.fn();
    expect(reloadOnStaleChunk(new Error("boom"), { store: store(), reload, flush: () => {} })).toBe(false);
    expect(reload).not.toHaveBeenCalled();
  });

  it("respects the 60 s cooldown", () => {
    const reload = vi.fn();
    const s = store({ "chatterly:chunk-reload-attempted": "1000000", "chatterly:chunk-reload-count": "1" });
    expect(reloadOnStaleChunk(stale, { store: s, now: 1_059_999, reload, flush: () => {} })).toBe(false);
    expect(reloadOnStaleChunk(stale, { store: s, now: 1_060_000, reload, flush: () => {} })).toBe(true);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("blocks the 4th reload in a session, then resets after a healthy window", () => {
    const reload = vi.fn();
    const s = store({ "chatterly:chunk-reload-count": "2" });
    expect(reloadOnStaleChunk(stale, { store: s, now: 1_000_000, reload, flush: () => {} })).toBe(true);
    expect(reloadOnStaleChunk(stale, { store: s, now: 2_000_000, reload, flush: () => {} })).toBe(false);
    expect(reloadOnStaleChunk(stale, { store: s, now: 1_000_000 + CHUNK_RELOAD_RESET_MS, reload, flush: () => {} })).toBe(true);
    expect(s.m.get("chatterly:chunk-reload-count")).toBe("1");
    expect(reload).toHaveBeenCalledTimes(2);
  });

  it("does nothing when sessionStorage is blocked", () => {
    const reload = vi.fn();
    const flush = vi.fn();
    const blocked = { getItem: () => { throw new Error("SecurityError"); }, setItem: () => {} };
    expect(reloadOnStaleChunk(stale, { store: blocked, reload, flush })).toBe(false);
    expect(reloadOnStaleChunk(stale, { store: null, reload, flush })).toBe(false);
    expect(reload).not.toHaveBeenCalled();
    expect(flush).not.toHaveBeenCalled();
  });
});

describe("boundaries call it on catch", () => {
  it("ErrorBoundary and global-error pass the caught error", async () => {
    vi.resetModules();
    vi.doMock("./chunkReload", async (orig) => ({ ...(await orig<object>()), reloadOnStaleChunk: reloadOnStale }));
    const { ErrorBoundary } = await import("@/components/ErrorBoundary");
    const { default: GlobalError } = await import("@/app/global-error");
    vi.spyOn(console, "error").mockImplementation(() => {});
    const err = Object.assign(new Error("x"), { name: "ChunkLoadError" });
    function Boom(): never { throw err; }
    render(createElement(ErrorBoundary, { scope: "t", children: createElement(Boom) }));
    expect(reloadOnStale).toHaveBeenCalledWith(err, { flush: expect.any(Function), held: expect.any(Function) });
    reloadOnStale.mockClear();
    render(createElement(GlobalError, { error: err, reset: () => {} }), { container: document.createElement("div") });
    expect(reloadOnStale).toHaveBeenCalledWith(err, { flush: expect.any(Function), held: expect.any(Function) });
  });

  it("ErrorBoundary with fallback={null} keeps optional widget failure local", async () => {
    vi.resetModules();
    vi.doMock("./chunkReload", async (orig) => ({ ...(await orig<object>()), reloadOnStaleChunk: reloadOnStale }));
    reloadOnStale.mockClear();
    const { ErrorBoundary } = await import("@/components/ErrorBoundary");
    vi.spyOn(console, "error").mockImplementation(() => {});
    const err = Object.assign(new Error("x"), { name: "ChunkLoadError" });
    function Boom(): never { throw err; }
    render(createElement(ErrorBoundary, { scope: "toaster", fallback: null, children: createElement(Boom) }));
    expect(reloadOnStale).not.toHaveBeenCalled();
  });

  it("inline CHUNK_ERROR_BOOT_SCRIPT honors window.__oiReloadHeld and flushes drafts", () => {
    const listeners: Record<string, (ev: unknown) => void> = {};
    const reload = vi.fn();
    const flush = vi.fn();
    let held = true;
    const s = store();
    const win = {
      __oiReloadHeld: () => held,
      __oiFlushDrafts: flush,
    };
    const fn = new Function(
      "window", "sessionStorage", "location", "addEventListener", "console",
      CHUNK_ERROR_BOOT_SCRIPT,
    );
    fn(win, s, { reload }, (t: string, cb: (ev: unknown) => void) => { listeners[t] = cb; }, console);
    const err = Object.assign(new Error("Failed to load chunk /a.js"), { name: "ChunkLoadError" });
    listeners.unhandledrejection({ reason: err });
    expect(reload).not.toHaveBeenCalled();
    expect(flush).not.toHaveBeenCalled();
    held = false;
    listeners.unhandledrejection({ reason: err });
    expect(flush).toHaveBeenCalledTimes(1);
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
