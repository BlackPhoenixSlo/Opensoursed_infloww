import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Handler = (e: Record<string, unknown>) => void;
const { handlers, read } = vi.hoisted(() => ({
  handlers: new Map<string, Handler>(), read: vi.fn(async (_qc: unknown, _aid: string) => []),
}));
const rows = [{ id: "10", platform: "privacy" }, { id: "30", platform: "onlyfans" }];

vi.mock("@/contexts/ModelGroupContext", () => ({ useActiveModelGroupIds: () => null }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => rows }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "emp-1" }));
vi.mock("@/lib/events", () => ({
  eventBus: {
    on: (type: string, fn: Handler) => { handlers.set(type, fn); return () => {}; },
    onStateChange: () => () => {},
    isPaused: () => false,
  },
}));
vi.mock("@/lib/alertCatchup", async (orig) => ({ ...(await orig<object>()), readCatchup: read }));
vi.mock("@/lib/cellMap", async (orig) => ({
  ...(await orig<object>()),
  currentCellMap: () => ({ accounts: rows.map((a) => ({ platform: a.platform, account_id: a.id, cell: "s01" })) }),
}));

import { CATCHUP_MIN_GAP_MS } from "@/lib/alertCatchup";
import { useNotificationDelta } from "./useNotificationDelta";

describe("alert catch-up on resync", () => {
  let now = Date.now();
  beforeEach(() => {
    handlers.clear(); read.mockClear();
    vi.useFakeTimers({ toFake: ["Date"], now: (now += CATCHUP_MIN_GAP_MS) });
  });
  afterEach(() => { vi.useRealTimers(); });

  it.each<[string, Record<string, unknown>, string[]]>([
    ["a Cell's resync reads every Creator on it", { accounts: ["10"], cell: "s01" }, ["10", "30"]],
    ["a resync stamped with one Creator reads only that one", { accounts: ["10"], cell: "s01", __account_id: "10" }, ["10"]],
  ])("%s", async (_n, frame, want) => {
    const qc = new QueryClient();
    renderHook(() => useNotificationDelta(), {
      wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
    });
    await act(async () => handlers.get("resync")!({ resync: {}, ...frame }));
    expect(read.mock.calls.map(([, aid]) => aid)).toEqual(want);
  });
});
