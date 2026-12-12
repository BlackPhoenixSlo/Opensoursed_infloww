import { afterEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";

import { relay, RelayError } from "./relay";
import { askCells, forgetCellMap, loadCellMap, noteAccountRead, setStreamGrey, useInboxCellStatus, useStreamReconnecting } from "./cellMap";
import type { CellMap } from "./cellInbox";
import { STREAM_HOLD_MS } from "./streamHold";

const MAP: CellMap = {
  actor: "user:u1", grant_gen: 4, placement_gen: 2, cells: ["s02", "s03"],
  accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "20", cell: "s03" }],
};

type Read = "inbox ok" | "inbox failed" | "single ok" | "single failed";

async function read(id: string, how: Read) {
  if (how === "single ok") return noteAccountRead(id);
  if (how === "single failed") return noteAccountRead(id, new RelayError(500, "", "HTTP 500"));
  await askCells(MAP, [id], undefined, async () => {
    if (how === "inbox failed") throw new RelayError(500, "", "HTTP 500");
    return { value: 1, partial: [] };
  });
}

async function mount(...reads: Read[]) {
  vi.spyOn(relay, "get").mockResolvedValue(MAP);
  await loadCellMap();
  for (const how of reads) await act(() => read("10", how));
  return renderHook(() => ({ status: useInboxCellStatus(undefined), hint: useStreamReconnecting() }));
}

afterEach(() => { forgetCellMap(); vi.restoreAllMocks(); vi.useRealTimers(); });

describe("stream down holds answered Creators", () => {
  it.each<[string, Read[], boolean]>([
    ["answered inbox read", ["inbox ok"], false],
    ["no read yet", [], true],
    ["failed inbox read", ["inbox failed"], true],
    ["answered single-Creator read", ["single ok"], false],
    ["failed single-Creator read", ["single failed"], true],
    ["inbox ok, then single failed: latest wins", ["inbox ok", "single failed"], true],
    ["single failed, then inbox ok: latest wins", ["single failed", "inbox ok"], false],
  ])("stream down + %s: grey=%s, hint=!grey, cause stays stream_down", async (_label, reads, grey) => {
    const { result, unmount } = await mount(...reads);
    act(() => setStreamGrey(new Set(["10"])));
    expect(result.current.status.grey.has("10")).toBe(grey);
    expect(result.current.hint.has("10")).toBe(!grey);
    expect(result.current.status.causes.get("10")).toBe("stream_down");
    unmount();
  });

  it("the hint clears when the stream is back up", async () => {
    const { result, unmount } = await mount("inbox ok");
    act(() => setStreamGrey(new Set(["10", "20"])));
    expect([...result.current.status.grey]).toEqual(["20"]);
    expect([...result.current.hint]).toEqual(["10"]);
    act(() => setStreamGrey(new Set()));
    expect([...result.current.status.grey]).toEqual([]);
    expect([...result.current.hint]).toEqual([]);
    unmount();
  });

  it(`a stream down for ${STREAM_HOLD_MS / 1000} s greys the held Creator again and drops the hint`, async () => {
    const { result, unmount } = await mount("inbox ok");
    vi.useFakeTimers();
    act(() => setStreamGrey(new Set(["10"])));
    act(() => { vi.advanceTimersByTime(STREAM_HOLD_MS - 1); });
    expect(result.current.status.grey.has("10")).toBe(false);
    expect([...result.current.hint]).toEqual(["10"]);
    act(() => { vi.advanceTimersByTime(1); });
    expect(result.current.status.grey.has("10")).toBe(true);
    expect([...result.current.hint]).toEqual([]);
    unmount();
  });

  it.each<Read>(["single ok", "inbox ok"])(`a %s read landing while the stream is down still greys ${STREAM_HOLD_MS / 1000} s after the drop`, async (how) => {
    const { result, unmount } = await mount();
    vi.useFakeTimers();
    act(() => setStreamGrey(new Set(["10"])));
    act(() => { vi.advanceTimersByTime(STREAM_HOLD_MS / 2); });
    await act(() => read("10", how));
    expect(result.current.status.grey.has("10")).toBe(false);
    expect([...result.current.hint]).toEqual(["10"]);
    act(() => { vi.advanceTimersByTime(STREAM_HOLD_MS / 2); });
    expect(result.current.status.grey.has("10")).toBe(true);
    expect([...result.current.hint]).toEqual([]);
    unmount();
  });

  it("re-reporting the same stream drop does not extend the hold", async () => {
    const { result, unmount } = await mount("inbox ok");
    vi.useFakeTimers();
    act(() => setStreamGrey(new Set(["10"])));
    act(() => { vi.advanceTimersByTime(STREAM_HOLD_MS / 2); });
    act(() => setStreamGrey(new Set(["10", "20"])));
    act(() => { vi.advanceTimersByTime(STREAM_HOLD_MS / 2); });
    expect(result.current.status.grey.has("10")).toBe(true);
    expect([...result.current.hint]).toEqual([]);
    unmount();
  });
});
