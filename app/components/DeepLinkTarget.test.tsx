import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, waitFor } from "@testing-library/react";

const loadMock = vi.hoisted(() => vi.fn());

vi.mock("next/navigation", () => ({ usePathname: () => "/settings" }));
vi.mock("@/lib/lazyModule", async (orig) => {
  const real = await orig<typeof import("@/lib/lazyModule")>();
  return {
    ...real,
    lazyModule: <T,>(_load: () => Promise<T>) => real.lazyModule<T>(() => loadMock() as Promise<T>),
  };
});

beforeEach(() => {
  loadMock.mockReset();
  vi.resetModules();
  window.history.replaceState(null, "", "/settings");
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/settings");
});

describe("DeepLinkTarget chunk load failures", () => {
  it("retries once on a transient chunk load failure and walks the #go= target", async () => {
    const startDeepLinkWalk = vi.fn();
    loadMock
      .mockRejectedValueOnce(new Error("Loading chunk deepLinkWalk failed"))
      .mockResolvedValueOnce({ startDeepLinkWalk });
    window.history.replaceState(null, "", "/settings#go=Settings");
    const { DeepLinkTarget } = await import("@/components/DeepLinkTarget");

    render(<DeepLinkTarget />);

    await waitFor(() => expect(startDeepLinkWalk).toHaveBeenCalledWith("#go=Settings", expect.any(Function)));
    expect(loadMock).toHaveBeenCalledTimes(2);
  });

  it("retries once and surfaces persistent ChunkLoadError as an unhandled rejection for the stale-chunk reloader", async () => {
    const err = Object.assign(new Error("Loading chunk deepLinkWalk failed"), { name: "ChunkLoadError" });
    loadMock.mockRejectedValueOnce(err).mockRejectedValueOnce(err);
    const seen: unknown[] = [];
    const onUnhandled = (reason: unknown) => {
      if (reason === err) seen.push(reason);
      else throw reason;
    };
    process.on("unhandledRejection", onUnhandled);
    try {
      window.history.replaceState(null, "", "/settings#go=Settings");
      const { DeepLinkTarget } = await import("@/components/DeepLinkTarget");
      render(<DeepLinkTarget />);
      await waitFor(() => expect(seen).toEqual([err]));
      expect(loadMock).toHaveBeenCalledTimes(2);
    } finally {
      process.off("unhandledRejection", onUnhandled);
    }
  });

  it("offline, a chunk that will not load is not surfaced, so the page is not reloaded into the browser's error page", async () => {
    vi.spyOn(navigator, "onLine", "get").mockReturnValue(false);
    loadMock.mockRejectedValue(Object.assign(new Error("Loading chunk deepLinkWalk failed"), { name: "ChunkLoadError" }));
    const onUnhandled = vi.fn();
    process.on("unhandledRejection", onUnhandled);
    try {
      window.history.replaceState(null, "", "/settings#go=Settings");
      const { DeepLinkTarget } = await import("@/components/DeepLinkTarget");
      render(<DeepLinkTarget />);
      await waitFor(() => expect(loadMock).toHaveBeenCalledTimes(2));
      await new Promise((r) => setTimeout(r, 10));
      expect(onUnhandled).not.toHaveBeenCalled();
    } finally {
      process.off("unhandledRejection", onUnhandled);
      vi.restoreAllMocks();
    }
  });

  it("does not retry or surface a rejection after unmount", async () => {
    let rejectFirst!: (e: Error) => void;
    loadMock.mockImplementationOnce(() => new Promise((_, rej) => { rejectFirst = rej; }));
    const onUnhandled = vi.fn();
    process.on("unhandledRejection", onUnhandled);
    try {
      window.history.replaceState(null, "", "/settings#go=Settings");
      const { DeepLinkTarget } = await import("@/components/DeepLinkTarget");
      const { unmount } = render(<DeepLinkTarget />);
      unmount();
      rejectFirst(Object.assign(new Error("Loading chunk deepLinkWalk failed"), { name: "ChunkLoadError" }));
      await new Promise((r) => setTimeout(r, 10));
      expect(loadMock).toHaveBeenCalledTimes(1);
      expect(onUnhandled).not.toHaveBeenCalled();
    } finally {
      process.off("unhandledRejection", onUnhandled);
    }
  });
});
