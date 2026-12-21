import type { ReactNode } from "react";
import { act, useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useOfStats } from "@/lib/ofMirrorStats";
import { relay } from "@/lib/relay";

vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ accountId: "acc1", scope: { kind: "model", accountId: "acc1" }, setScope: () => {} }),
}));
vi.mock("@/lib/appliedSettings", () => ({
  useAppliedSettings: () => ({ data: { preferences: { tz: "UTC" } } }),
}));

const flush = async () => {
  for (let i = 0; i < 8; i++) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(20);
    });
  }
};

describe("useOfStats repeat-open reuse", () => {
  let get: MockInstance;

  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-17T12:00:00Z"));
    sessionStorage.clear();
    get = vi.spyOn(relay, "get").mockImplementation(async (path: string) => {
      if (path === "/api/of/v2/posts/stats") return { supported: true };
      if (path === "/api/of/v2/streaks/top") return { days: 12, startDate: "2026-10-01T00:00:00Z", endDate: "2026-10-12T00:00:00Z" };
      if (path === "/api/of/v2/users/me/start-date-model") return { startDate: "2024-01-01 00:00:00" };
      if (path === "/api/of/v2/users/me") return { id: 100, name: "Model", username: "model" };
      return { list: [], hasMore: false };
    });
  });

  afterEach(() => {
    cleanup();
    get.mockRestore();
    sessionStorage.clear();
    vi.useRealTimers();
  });

  const mount = async (qc: QueryClient, src: string) => {
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const r = renderHook(() => {
      const ref = useRef<HTMLIFrameElement | null>(null);
      useOfStats(ref, src);
    }, { wrapper });
    await flush();
    r.unmount();
  };

  it("opening a stats page asks TanStack for no duplicate queries while routes are still unknown", async () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      await mount(new QueryClient({ defaultOptions: { queries: { retry: false } } }), "/of-mirror/pages/statistics/overview/earnings.html");
      expect(warn.mock.calls.filter((c) => String(c[0]).includes("Duplicate Queries"))).toEqual([]);
    } finally {
      warn.mockRestore();
    }
  });

  it("reopening a stats page 10s later reuses cached queries with 0 new requests", async () => {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    await mount(qc, "/of-mirror/pages/statistics/overview/earnings.html");
    const firstCount = get.mock.calls.length;
    expect(firstCount).toBeGreaterThan(5);

    get.mockClear();
    vi.advanceTimersByTime(10_000);
    await mount(qc, "/of-mirror/pages/statistics/overview/earnings.html");
    expect(get.mock.calls).toHaveLength(0);
  });

  it("reuses v2 streaks probe across reloads on non-streaks pages, still reads streaks/top on streaks page", async () => {
    const qc1 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    await mount(qc1, "/of-mirror/pages/statistics/overview/earnings.html");
    expect(get.mock.calls.some((c) => c[0] === "/api/of/v2/streaks/top")).toBe(true);

    get.mockClear();
    const qc2 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    await mount(qc2, "/of-mirror/pages/statistics/overview/earnings.html");
    expect(get.mock.calls.some((c) => c[0] === "/api/of/v2/streaks/top")).toBe(false);

    get.mockClear();
    const qc3 = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    await mount(qc3, "/of-mirror/pages/statistics/overview/streaks.html");
    expect(get.mock.calls.some((c) => c[0] === "/api/of/v2/streaks/top")).toBe(true);
  });
});
