import { Profiler, useEffect, useState } from "react";
import { act, cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { eventBus } from "@/lib/events";
import { installFrameNotify, scheduleStoreNotify } from "@/lib/frameNotify";
import { appendNotifHistory, clearNotifHistory, readNotifHistory } from "@/lib/notifSettings";
import { dispatchRosterBumps, useRosterBumps } from "@/hooks/useRosterBumps";
import { dismissToast, pushToast, useToastStack } from "@/components/toastStore";

function BurstHarness() {
  const q1 = useQuery<number>({ queryKey: ["nrt-q1"], queryFn: async () => 0, initialData: 0, staleTime: Infinity });
  const q2 = useQuery<number>({ queryKey: ["nrt-q2"], queryFn: async () => 0, initialData: 0, staleTime: Infinity });
  const bumps = useRosterBumps();
  const toasts = useToastStack();
  const [histLen, setHistLen] = useState(0);

  useEffect(() => {
    const onHist = () => setHistLen((readNotifHistory()["acc-1"] ?? []).length);
    window.addEventListener("chatterly:notif-history", onHist);
    return () => window.removeEventListener("chatterly:notif-history", onHist);
  }, []);

  return (
    <div data-testid="summary">
      {q1.data}:{q2.data}:{Object.keys(bumps.pending["acc-1"] ?? {}).length}:{histLen}:{toasts.length}
    </div>
  );
}

describe("frameNotify single-commit-per-frame scheduler (NRT)", () => {
  let qc: QueryClient;
  let uninstall: (() => void) | null = null;

  beforeEach(() => {
    vi.useFakeTimers();
    qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    clearNotifHistory();
    dismissToast("acc-1", "n-1");
  });

  afterEach(() => {
    uninstall?.();
    uninstall = null;
    cleanup();
    qc.clear();
    clearNotifHistory();
    dismissToast("acc-1", "n-1");
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("coalesces SSE batch, custom stores, notif-history, toasts, and async query updates into 1 React commit per animation frame", async () => {
    uninstall = installFrameNotify();
    let commits = 0;
    render(
      <QueryClientProvider client={qc}>
        <Profiler id="burst" onRender={() => { commits += 1; }}>
          <BurstHarness />
        </Profiler>
      </QueryClientProvider>,
    );
    expect(screen.getByTestId("summary")).toHaveTextContent("0:0:0:0:0");
    commits = 0;

    act(() => {
      eventBus.runBatch(() => {
        qc.setQueryData(["nrt-q1"], 1);
        dispatchRosterBumps(qc, { type: "bumped", accountId: "acc-1", fanId: "101", messageId: "acc-1:1", wasUnread: false, at: Date.now() });
        appendNotifHistory({
          id: "n-1",
          accountId: "acc-1",
          type: "tip",
          typeKey: "tip",
          user: { id: 101, name: "Fan" },
          text: "Tipped $10",
          createdAt: new Date().toISOString(),
        });
        pushToast({
          id: "n-1",
          accountId: "acc-1",
          typeKey: "tip",
          rawType: "tip",
          user: { id: 101, name: "Fan" },
          text: "Tipped $10",
          createdAt: Date.now(),
          bubble: false,
          href: null,
          expiresAt: Date.now() + 8_000,
        });
      });
      qc.setQueryData(["nrt-q2"], 2);
      qc.setQueryData(["nrt-q1"], 3);
      qc.setQueryData(["nrt-q2"], 4);
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(16);
    });

    expect(screen.getByTestId("summary")).toHaveTextContent("3:4:1:1:1");
    expect(commits).toBe(1);
  });

  it("falls back to setTimeout(0) when the document becomes hidden so updates never stall", async () => {
    let vis: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => vis);
    uninstall = installFrameNotify();

    render(
      <QueryClientProvider client={qc}>
        <BurstHarness />
      </QueryClientProvider>,
    );

    act(() => {
      qc.setQueryData(["nrt-q1"], 9);
      vis = "hidden";
      document.dispatchEvent(new Event("visibilitychange"));
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(screen.getByTestId("summary")).toHaveTextContent("9:0:0:0:0");
  });

  it("merges QueryCache and toastStore updates into one SyncLane rAF commit without a trailing DefaultLane commit", async () => {
    const rafs: FrameRequestCallback[] = [];
    vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      rafs.push(cb);
      return rafs.length;
    });
    uninstall = installFrameNotify();
    let commits = 0;
    render(
      <QueryClientProvider client={qc}>
        <Profiler id="sync-merge" onRender={() => { commits += 1; }}>
          <BurstHarness />
        </Profiler>
      </QueryClientProvider>,
    );
    commits = 0;

    qc.setQueryData(["nrt-q1"], 7);
    pushToast({
      id: "n-1",
      accountId: "acc-1",
      typeKey: "tip",
      rawType: "tip",
      user: { id: 101, name: "Fan" },
      text: "Tipped $10",
      createdAt: Date.now(),
      bubble: false,
      href: null,
      expiresAt: Date.now() + 8_000,
    });
    expect(rafs.length).toBe(1);

    const prevAct = (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT;
    (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = false;
    try {
      rafs[0](16);
      await Promise.resolve();
      await Promise.resolve();
      expect(screen.getByTestId("summary")).toHaveTextContent("7:0:0:0:1");
      expect(commits).toBe(1);
    } finally {
      (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = prevAct;
    }
  });
  it("drains on the 100 ms timer when a visible tab never paints a frame", async () => {
    vi.spyOn(window, "requestAnimationFrame").mockImplementation(() => 1);
    uninstall = installFrameNotify();
    render(
      <QueryClientProvider client={qc}>
        <BurstHarness />
      </QueryClientProvider>,
    );
    act(() => { qc.setQueryData(["nrt-q1"], 5); });
    await act(async () => { await vi.advanceTimersByTimeAsync(99); });
    expect(screen.getByTestId("summary")).toHaveTextContent("0:0:0:0:0");
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(screen.getByTestId("summary")).toHaveTextContent("5:0:0:0:0");
  });

  it("runs work queued before the last uninstall instead of dropping it", async () => {
    vi.spyOn(window, "requestAnimationFrame").mockImplementation(() => 1);
    const ran = vi.fn();
    const off = installFrameNotify();
    scheduleStoreNotify(ran);
    off();
    uninstall = installFrameNotify();
    expect(ran).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(0);
    expect(ran).toHaveBeenCalledTimes(1);
  });
});
