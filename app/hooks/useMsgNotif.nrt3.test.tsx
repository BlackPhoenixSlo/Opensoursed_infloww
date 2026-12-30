import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { act, cleanup, renderHook } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const { arbitrateSpy, eventListeners } = vi.hoisted(() => ({
  arbitrateSpy: vi.fn(),
  eventListeners: new Map<string, Set<(e: Record<string, unknown>) => void>>(),
}));

vi.mock("@/lib/events", () => ({
  eventBus: {
    on(type: string, fn: (e: Record<string, unknown>) => void) {
      let s = eventListeners.get(type);
      if (!s) eventListeners.set(type, (s = new Set()));
      s.add(fn);
      return () => { s?.delete(fn); };
    },
    inBatch: () => false,
  },
}));
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => [
    { id: "acc-0", nickname: "Ava", platform: "onlyfans", is_active: true, has_session: true },
    { id: "acc-1", nickname: "Luna", platform: "onlyfans", is_active: true, has_session: true },
  ],
}));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "emp-1" }));
vi.mock("@/contexts/ModelGroupContext", () => ({ useActiveModelGroupIds: () => null }));
vi.mock("@/hooks/useNotificationSettings", async () => {
  const { DEFAULT_NOTIF_SETTINGS } = await import("@/lib/notifSettings");
  return { useNotificationSettings: () => ({ settings: DEFAULT_NOTIF_SETTINGS }) };
});
vi.mock("@/components/chat/msgNotif", async (orig) => {
  const actual = await orig<typeof import("@/components/chat/msgNotif")>();
  return { ...actual, arbitrateMsgNotif: arbitrateSpy };
});

import { useMsgNotif } from "@/hooks/useMsgNotif";
import type { OFMessage } from "@/lib/relay";

function emit(type: string, env: Record<string, unknown>) {
  act(() => {
    for (const fn of eventListeners.get(type) ?? []) fn(env);
  });
}

describe("useMsgNotif O(1) gate and chatOpen lookup (NRT3)", () => {
  let qc: QueryClient;

  beforeEach(() => {
    eventListeners.clear();
    arbitrateSpy.mockClear();
    qc = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity, staleTime: Infinity } } });
    for (let i = 0; i < 600; i++) qc.setQueryData(["of-user", "acc-0", 2000 + i], { id: 2000 + i, name: `U${i}` });
    qc.setQueryData(["messages", "acc-0", 5001], [] as OFMessage[]);
  });

  afterEach(() => {
    cleanup();
    qc.clear();
    vi.restoreAllMocks();
  });

  it("incurs 0 QueryCache.findAll scans for open-chat and filtered DMs/bumps while still popping eligible background DMs", () => {
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    renderHook(() => {
      useQuery({ queryKey: ["messages", "acc-0", 5001], queryFn: async () => [], staleTime: Infinity });
      useMsgNotif({ allows: (aid) => aid === "acc-0" });
    }, { wrapper });

    const findAllSpy = vi.spyOn(qc.getQueryCache(), "findAll");
    const nowIso = new Date().toISOString();

    for (let i = 0; i < 100; i++) {
      emit("api2_chat_message", {
        __account_id: "acc-0",
        api2_chat_message: { id: 10_000 + i, text: `open ${i}`, createdAt: nowIso, fromUser: { id: 5001, name: "Open Fan" } },
      });
      emit("chat_bumped", {
        __account_id: "acc-0",
        chat_bumped: { fan_id: "5001", message_id: `b-${i}`, created_at: nowIso, is_tip: false },
      });
      emit("api2_chat_message", {
        __account_id: "acc-1",
        api2_chat_message: { id: 20_000 + i, text: `filtered ${i}`, createdAt: nowIso, fromUser: { id: 7001, name: "Other" } },
      });
    }

    expect(arbitrateSpy).not.toHaveBeenCalled();
    expect(findAllSpy).toHaveBeenCalledTimes(0);

    emit("api2_chat_message", {
      __account_id: "acc-0",
      api2_chat_message: { id: 30_001, text: "bg fan", createdAt: nowIso, fromUser: { id: 6002, name: "Bg Fan" } },
    });
    expect(arbitrateSpy).toHaveBeenCalledTimes(1);
    expect(arbitrateSpy.mock.calls[0][0]).toMatchObject({
      kind: "red",
      creator: "Ava",
      arrival: { aid: "acc-0", fanId: 6002, text: "bg fan" },
    });
  });
});
