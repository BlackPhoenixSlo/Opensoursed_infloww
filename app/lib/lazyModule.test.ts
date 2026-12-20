import { act, renderHook, waitFor } from "@testing-library/react";
import { createElement } from "react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import { lazyModule, loadReducer, preloadQuietly, useLazyModuleState, type LoadAction, type LoadState } from "./lazyModule";

describe("loadReducer", () => {
  it.each<[LoadState, LoadAction, LoadState]>([
    [{ tick: 0, failed: false }, "landed", { tick: 1, failed: false }],
    [{ tick: 0, failed: false }, "failed", { tick: 1, failed: true }],
    [{ tick: 1, failed: true }, "retry", { tick: 2, failed: false }],
  ])("%o + %s", (s, a, want) => expect(loadReducer(s, a)).toEqual(want));
});

describe("lazyModule", () => {
  it("prime makes the module current without loading", () => {
    const load = vi.fn(async () => ({ v: 1 }));
    const m = lazyModule(load);
    m.prime({ v: 2 });
    expect(m.current).toEqual({ v: 2 });
    void m.preload();
    expect(load).not.toHaveBeenCalled();
  });

  it("a failed load is retried by the next preload", async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error("chunk")).mockResolvedValueOnce({ v: 1 });
    const m = lazyModule(load);
    await expect(m.preload()).rejects.toThrow("chunk");
    await expect(m.preload()).resolves.toEqual({ v: 1 });
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("preloadQuietly swallows the failure", async () => {
    const onUnhandled = vi.fn();
    process.on("unhandledRejection", onUnhandled);
    preloadQuietly(lazyModule(() => Promise.reject(new Error("chunk"))));
    await new Promise((r) => setTimeout(r, 0));
    process.off("unhandledRejection", onUnhandled);
    expect(onUnhandled).not.toHaveBeenCalled();
  });
});

describe("useLazyModuleState", () => {
  it("closing and reopening after a failed load retries it", async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error("chunk")).mockResolvedValueOnce({ v: 1 });
    const m = lazyModule(load);
    const quiet = (e: unknown) => { if (!(e instanceof Error && e.message === "chunk")) throw e; };
    process.on("unhandledRejection", quiet);
    try {
      const { result, rerender } = renderHook(({ want }) => useLazyModuleState(m, want), { initialProps: { want: true } });
      await waitFor(() => expect(result.current.failed).toBe(true));
      rerender({ want: false });
      rerender({ want: true });
      await waitFor(() => expect(result.current.mod).toEqual({ v: 1 }));
      expect(load).toHaveBeenCalledTimes(2);
    } finally {
      process.off("unhandledRejection", quiet);
    }
  });

  it("useLazyModuleState(m, true, false) swallows a rejection and loads on retry()", async () => {
    const load = vi.fn().mockRejectedValueOnce(new Error("chunk")).mockResolvedValueOnce({ v: 1 });
    const m = lazyModule(load);
    const onUnhandled = vi.fn();
    process.on("unhandledRejection", onUnhandled);
    try {
      const { result } = renderHook(() => useLazyModuleState(m, true, false));
      await waitFor(() => expect(result.current.failed).toBe(true));
      expect(result.current.mod).toBeUndefined();
      expect(onUnhandled).not.toHaveBeenCalled();
      act(() => result.current.retry());
      await waitFor(() => expect(result.current.mod).toEqual({ v: 1 }));
      expect(result.current.failed).toBe(false);
      expect(load).toHaveBeenCalledTimes(2);
    } finally {
      process.off("unhandledRejection", onUnhandled);
    }
  });

  it("hydrates cleanly when the module is primed on the client before hydrateRoot", async () => {
    const m = lazyModule(async () => ({ title: "Smart Messages" }));
    function Page() {
      const mod = useLazyModuleState(m, true, false).mod;
      return mod ? createElement("h1", null, mod.title) : createElement("span", null, "loading");
    }
    const html = renderToString(createElement(Page));
    expect(html).toContain("<span>loading</span>");

    m.prime({ title: "Smart Messages" });

    const container = document.createElement("div");
    container.innerHTML = html;
    document.body.appendChild(container);
    const errors: unknown[] = [];
    let root: ReturnType<typeof hydrateRoot> | undefined;
    try {
      await act(async () => {
        root = hydrateRoot(container, createElement(Page), {
          onRecoverableError: (err) => errors.push(err),
        });
      });
      expect(errors).toEqual([]);
      expect(container.querySelector("h1")?.textContent).toBe("Smart Messages");
    } finally {
      await act(async () => { root?.unmount(); });
      container.remove();
    }
  });
});
