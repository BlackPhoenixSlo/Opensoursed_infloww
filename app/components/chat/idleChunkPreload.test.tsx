import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { lazyModule } from "@/lib/lazyModule";
import { IDLE_CHUNK_TIMEOUT_MS, useIdleChunkPreload } from "./idleChunkPreload";

function fakeChunks(fail?: number) {
  const loads = [0, 1, 2, 3].map((i) =>
    vi.fn().mockImplementationOnce(() => (i === fail ? Promise.reject(new Error("chunk")) : Promise.resolve({ i })))
      .mockImplementation(() => Promise.resolve({ i })));
  return { loads, chunks: loads.map((l) => lazyModule(l)) };
}

async function flush(ms = 0) {
  await act(async () => {
    vi.advanceTimersByTime(ms);
    await Promise.resolve();
  });
}

describe("useIdleChunkPreload", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("loads nothing before the list has rows, even once idle", async () => {
    const { loads, chunks } = fakeChunks();
    renderHook(() => useIdleChunkPreload(false, chunks));
    await flush(IDLE_CHUNK_TIMEOUT_MS * 3);
    for (const l of loads) expect(l).not.toHaveBeenCalled();
  });

  it("once ready, waits for idle, then loads each chunk once", async () => {
    const { loads, chunks } = fakeChunks();
    const { rerender, unmount } = renderHook(({ ready }) => useIdleChunkPreload(ready, chunks), { initialProps: { ready: false } });
    rerender({ ready: true });
    for (const l of loads) expect(l).not.toHaveBeenCalled();
    await flush(IDLE_CHUNK_TIMEOUT_MS);
    for (const l of loads) expect(l).toHaveBeenCalledTimes(1);
    rerender({ ready: false });
    rerender({ ready: true });
    unmount();
    renderHook(() => useIdleChunkPreload(true, chunks));
    await flush(IDLE_CHUNK_TIMEOUT_MS * 3);
    for (const l of loads) expect(l).toHaveBeenCalledTimes(1);
  });

  it("unmount before idle cancels the preload", async () => {
    const { loads, chunks } = fakeChunks();
    const { unmount } = renderHook(() => useIdleChunkPreload(true, chunks));
    unmount();
    await flush(IDLE_CHUNK_TIMEOUT_MS * 3);
    for (const l of loads) expect(l).not.toHaveBeenCalled();
  });

  it("a failed chunk never throws and the others still load", async () => {
    const onUnhandled = vi.fn();
    process.on("unhandledRejection", onUnhandled);
    const { loads, chunks } = fakeChunks(1);
    renderHook(() => useIdleChunkPreload(true, chunks));
    await flush(IDLE_CHUNK_TIMEOUT_MS);
    vi.useRealTimers();
    await new Promise((r) => setTimeout(r, 0));
    process.off("unhandledRejection", onUnhandled);
    expect(onUnhandled).not.toHaveBeenCalled();
    for (const l of loads) expect(l).toHaveBeenCalledTimes(1);
    expect(chunks[1].current).toBeUndefined();
    expect(chunks[0].current).toEqual({ i: 0 });
  });

  it("a real open after a failed preload loads the chunk again", async () => {
    const { loads, chunks } = fakeChunks(2);
    renderHook(() => useIdleChunkPreload(true, chunks));
    await flush(IDLE_CHUNK_TIMEOUT_MS);
    vi.useRealTimers();
    await new Promise((r) => setTimeout(r, 0));
    expect(chunks[2].current).toBeUndefined();
    await expect(chunks[2].preload()).resolves.toEqual({ i: 2 });
    expect(loads[2]).toHaveBeenCalledTimes(2);
    expect(chunks[2].current).toEqual({ i: 2 });
  });
});
