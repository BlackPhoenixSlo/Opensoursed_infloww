import type { ReactNode } from "react";
import { act, useRef } from "react";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import { cleanup, render, renderHook } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { currentPicks, setPick, useOfStats } from "@/lib/ofMirrorStats";
import { OfMirrorFrame } from "@/components/of-manager/OfMirrorFrame";
import { relay } from "@/lib/relay";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/of-manager/messages/chat",
  useSearchParams: () => new URLSearchParams("chat=2006"),
}));
vi.mock("@/contexts/ScopeContext", () => ({
  ScopeOverride: ({ children }: { children: ReactNode }) => <>{children}</>,
  useScope: () => ({ accountId: "acc1", scope: { kind: "model", accountId: "acc1" }, setScope: vi.fn() }),
}));
vi.mock("@/lib/appliedSettings", () => ({
  useAppliedSettings: () => ({ data: { preferences: { tz: "UTC" } } }),
}));
vi.mock("@/components/shell/useGrantedPages", () => ({
  useGrantedPages: () => null,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: () => "Model",
  useAccounts: () => ({ isSuccess: true, data: { accounts: [{ id: "acc1", nickname: "Model", has_session: true }], watchers: [] } }),
  usePlatformAccounts: () => [{ id: "acc1", nickname: "Model", has_session: true }],
  useWatcherAccounts: () => [],
  useOfManagerAccounts: () => [{ id: "acc1", nickname: "Model", has_session: true }],
}));
vi.mock("@/contexts/UserContext", () => {
  const v = () => ({ user: { user_id: "owner-1" } });
  return { useUser: v, useOptionalUser: v };
});
vi.mock("@/lib/events", () => ({
  eventBus: { isConnected: () => false, isPaused: () => false, isStreamOpen: () => false, setScope: vi.fn(), on: () => () => {}, onStateChange: () => () => {}, onStreamState: () => () => {} },
}));

const flush = async () => {
  for (let i = 0; i < 6; i++) {
    await act(async () => {
      await new Promise((r) => setTimeout(r, 15));
    });
  }
};

describe("stats boot waterfall and section-scoped mirror hooks", () => {
  let get: MockInstance;

  beforeEach(() => {
    sessionStorage.clear();
  });

  afterEach(() => {
    cleanup();
    get?.mockRestore();
    sessionStorage.clear();
  });

  it("fires v2-independent overview queries in Wave 1 without waiting for /streaks/top or /posts/stats", async () => {
    const requested: string[] = [];
    get = vi.spyOn(relay, "get").mockImplementation((path: string) => {
      requested.push(path);
      if (path === "/api/of/v2/streaks/top" || path === "/api/of/v2/posts/stats") {
        return new Promise(() => {});
      }
      if (path === "/api/of/v2/users/me/start-date-model") return Promise.resolve({ startDate: "2024-01-01 00:00:00" });
      if (path === "/api/of/v2/users/me") return Promise.resolve({ id: 100, name: "Model", username: "model" });
      return Promise.resolve({ list: [], hasMore: false });
    });

    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const r = renderHook(() => {
      const ref = useRef<HTMLIFrameElement | null>(null);
      useOfStats(ref, "/of-mirror/pages/statistics/overview/earnings.html");
    }, { wrapper });

    await flush();
    const overviewBy = requested
      .filter((p) => p.startsWith("/api/of/v2/users/me/stats/overview?"))
      .map((p) => new URLSearchParams(p.split("?")[1]).get("by"));
    expect(overviewBy).toEqual(expect.arrayContaining(["earnings", "visitors", "posts", "messages", "streams", "fans"]));
    r.unmount();
  });

  it("skips /posts/stats on stats pages that do not use v3 and caches v3 in sessionStorage across reloads", async () => {
    get = vi.spyOn(relay, "get").mockImplementation(async (path: string) => {
      if (path === "/api/of/v2/posts/stats") return { supported: true };
      if (path === "/api/of/v2/streaks/top") return { days: 5 };
      if (path === "/api/of/v2/users/me/start-date-model") return { startDate: "2024-01-01 00:00:00" };
      if (path === "/api/of/v2/users/me") return { id: 100, name: "Model", username: "model" };
      return { list: [], hasMore: false };
    });

    const mount = async (src: string) => {
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
      const r = renderHook(() => {
        const ref = useRef<HTMLIFrameElement | null>(null);
        useOfStats(ref, src);
      }, { wrapper });
      await flush();
      r.unmount();
    };

    await mount("/of-mirror/pages/statistics/fans/subscriptions.html");
    expect(get.mock.calls.filter((c) => c[0] === "/api/of/v2/posts/stats")).toHaveLength(0);

    get.mockClear();
    await mount("/of-mirror/pages/statistics/overview/earnings.html");
    expect(get.mock.calls.filter((c) => c[0] === "/api/of/v2/posts/stats")).toHaveLength(1);

    get.mockClear();
    await mount("/of-mirror/pages/statistics/overview/earnings.html");
    expect(get.mock.calls.filter((c) => c[0] === "/api/of/v2/posts/stats")).toHaveLength(0);
  });

  it("drops the filters when stats unmounts, so the next stats page renders with the defaults", async () => {
    get = vi.spyOn(relay, "get").mockResolvedValue({ list: [], hasMore: false });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
    const r = renderHook(() => useOfStats(useRef<HTMLIFrameElement | null>(null), "/of-mirror/pages/statistics/engagement/posts.html"), { wrapper });
    act(() => setPick("by", "likes"));
    expect(currentPicks().by).toBe("likes");
    r.unmount();
    expect(currentPicks().by).toBe("purchases");
  });

  it("OfMirrorFrame on messages/chat does not mount stats query observers", async () => {
    get = vi.spyOn(relay, "get").mockResolvedValue({ list: [], hasMore: false });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <OfMirrorFrame src="/of-mirror/pages/messages/chat.html" title="Chat" />
      </QueryClientProvider>,
    );
    await flush();
    const statsQueries = qc.getQueryCache().getAll().filter((q) => {
      const route = String(q.queryKey[2] ?? "");
      return (
        q.queryKey[0] === "of-mirror-data" &&
        (route.includes("/streaks/") ||
          route.includes("/start-date-model") ||
          route.includes("/users/me/stats/") ||
          route.includes("/earnings/chart"))
      );
    });
    expect(statsQueries).toHaveLength(0);
    unmount();
  });
});
