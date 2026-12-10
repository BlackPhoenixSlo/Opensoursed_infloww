import { afterEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { useCancelServerScheduled, useServerScheduledSends } from "@/hooks/useServerScheduledSends";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { resetActorRenewal } from "@/lib/actorRenew";
import { prefetchScreenBundle, resetCellGens } from "@/lib/relay";
import { resetScreenBundles, useScreen } from "@/lib/screenBundle";
import type { Screen } from "@/lib/screenKey";

const CHAT: Screen = { kind: "chat", accountId: "101", fanId: "42", lacks: [] };
const JOB = { job_id: 7, fan_id: 42, run_at: "2026-12-11T00:00:00Z", status: "pending", text: "hi" };
const BUNDLE = { answers: [{ accountId: "101", read: "scheduledSends", body: { list: [JOB] } }] };

afterEach(() => {
  cleanup();
  resetScreenBundles();
  document.head.querySelectorAll('meta[name="oi-cells"]').forEach((m) => m.remove());
  resetCellFlagForTests();
  resetCellGens();
  resetActorRenewal();
  vi.unstubAllGlobals();
});

describe("useServerScheduledSends", () => {
  it.each([["one box", false], ["Cells", true]])("%s: a cancel's refetch skips the landed chat bundle", async (_n, cells) => {
    if (cells) {
      const m = document.createElement("meta");
      m.name = "oi-cells";
      document.head.append(m);
      resetCellFlagForTests();
    }
    const f = vi.fn(async (u: string, _i?: RequestInit) =>
      new Response(JSON.stringify(u.startsWith("/admin/screens/chat") ? BUNDLE : { list: [] })));
    vi.stubGlobal("fetch", f);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) =>
      <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => {
      useScreen(CHAT);
      return { list: useServerScheduledSends("101", 42), cancel: useCancelServerScheduled() };
    }, { wrapper });
    await prefetchScreenBundle(CHAT);
    await waitFor(() => expect(result.current.list.data?.map((s) => s.job_id)).toEqual([7]));
    await act(() => result.current.cancel.mutateAsync({ jobId: 7, accountId: "101", fanId: 42 }));
    await waitFor(() => expect(result.current.list.isFetching).toBe(false));
    expect(result.current.list.data).toEqual([]);
    const net = f.mock.calls.map((c) => c[0].split("?")[0]).filter((u) => !u.startsWith("/auth/"));
    expect(net).toEqual(["/admin/screens/chat", "/api/of/v2/scheduled-sends/7", "/api/of/v2/scheduled-sends"]);
  });
});
