import { afterEach, describe, expect, it, vi } from "vitest";

import { CHUNK_ERROR_BOOT_SCRIPT } from "./chunkReloadScript";

afterEach(() => vi.restoreAllMocks());

function boot(now = 1_000_000) {
  const handlers: Record<string, (ev: unknown) => void> = {};
  const store = new Map<string, string>();
  const reload = vi.fn();
  vi.spyOn(Date, "now").mockReturnValue(now);
  new Function("addEventListener", "location", "sessionStorage", "console", CHUNK_ERROR_BOOT_SCRIPT)(
    (type: string, fn: (ev: unknown) => void) => { handlers[type] = fn; },
    { reload },
    { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v) },
    { warn: () => {} },
  );
  return { handlers, reload, store };
}

describe("CHUNK_ERROR_BOOT_SCRIPT", () => {
  it.each([
    ["turbopack", { reason: new Error("Failed to load chunk /_next/static/chunks/0bqkrcbovfchk.js from module 451046") }],
    ["webpack", { reason: new Error("Loading chunk 812 failed.") }],
    ["webpack css", { reason: Object.assign(new Error("Loading CSS chunk 812 failed.\n(/_next/static/css/a.css)"), { code: "CSS_CHUNK_LOAD_FAILED" }) }],
    ["ChunkLoadError", { reason: Object.assign(new Error("x"), { name: "ChunkLoadError" }) }],
    ["vite", { reason: new Error("Failed to fetch dynamically imported module: /a.js") }],
  ])("reloads on a stale %s chunk rejection", (_name, ev) => {
    const { handlers, reload } = boot();
    handlers.unhandledrejection(ev);
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("reloads on a window error message", () => {
    const { handlers, reload } = boot();
    handlers.error({ error: null, message: "Uncaught Error: Failed to load chunk /_next/static/chunks/a.js" });
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it("ignores other errors", () => {
    const { handlers, reload } = boot();
    handlers.unhandledrejection({ reason: new Error("x is not a function") });
    expect(reload).not.toHaveBeenCalled();
  });

  it("keeps the cooldown and the 3-per-session cap", () => {
    const { handlers, reload, store } = boot();
    const stale = { reason: new Error("Failed to load chunk /a.js") };
    handlers.unhandledrejection(stale);
    handlers.unhandledrejection(stale);
    expect(reload).toHaveBeenCalledTimes(1);
    store.set("chatterly:chunk-reload-attempted", "0");
    store.set("chatterly:chunk-reload-count", "3");
    handlers.unhandledrejection(stale);
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
