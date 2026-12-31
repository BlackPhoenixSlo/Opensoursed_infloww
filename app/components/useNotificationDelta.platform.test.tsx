import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

type Handler = (e: Record<string, unknown>) => void;
const { handlers, batch } = vi.hoisted(() => ({ handlers: new Map<string, Handler>(), batch: { open: false } }));
const rows = [{ id: "10", platform: "privacy" }, { id: "30", platform: "onlyfans" }];

vi.mock("@/contexts/ModelGroupContext", () => ({ useActiveModelGroupIds: () => null }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => rows }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "emp-1" }));
vi.mock("@/lib/alertSounds", async (orig) => ({ ...(await orig<object>()), playAlertOnce: () => {} }));
vi.mock("@/lib/events", () => ({
  eventBus: {
    on: (type: string, fn: Handler) => { handlers.set(type, fn); return () => {}; },
    onStateChange: () => () => {},
    isPaused: () => false,
    inBatch: () => batch.open,
    onBatchEnd: () => () => {},
  },
}));

import type { NotificationItem } from "@/lib/moneyRailStorage";
import { clearNotifHistory, readNotifHistory, type NotifTypeKey } from "@/lib/notifSettings";
import { moneyListKey } from "@/lib/notifText";
import { useNotificationDelta } from "./useNotificationDelta";

let next = 100;
const shown = (list: readonly { text?: string; cents?: number; currency?: string | null }[]) => list.map((r) => [r.text, r.cents, r.currency]);
const fire = (type: string, aid: string, frame: Record<string, unknown>) =>
  act(async () => handlers.get(type)!({ __account_id: aid, __st: Date.now(), ...frame }));
const chatTip = (aid: string, fan: number, amount: number, over: object = {}) => fire("api2_chat_message", aid, {
  api2_chat_message: {
    id: next++, isTip: true, price: 0, tipAmount: amount, createdAt: new Date().toISOString(), fromUser: { id: fan, name: "Jim" }, ...over,
  },
});
const sale = (aid: string, fan: number, amount: number, over: object = {}) => fire("purchase_notified", aid, {
  purchase_notified: { notif_id: String(next++), fan_id: fan, amount_cents: Math.round(amount * 100), name: "Jim", ...over },
});

function mount(aid: string, typeKey: NotifTypeKey) {
  const qc = new QueryClient();
  const key = moneyListKey(aid, typeKey)!;
  qc.setQueryData(key, []);
  renderHook(() => useNotificationDelta(), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>,
  });
  return () => qc.getQueryData<NotificationItem[]>(key)!;
}

describe("live money events carry their amount in the Creator's own currency", () => {
  beforeEach(() => { batch.open = false; handlers.clear(); clearNotifHistory(); });

  it.each([
    ["10", {}, "12.50", undefined, true],
    ["10", { currency: "EUR" }, "€12.50", "EUR", false],
    ["30", {}, "$12.50", undefined, true],
  ] as const)("Creator %s with %j reads %s in the history and in the rail's list", async (aid, over, want, currency, sales) => {
    for (const [typeKey, send, text] of [
      ["tip", chatTip, `Tipped you ${want}`],
      ...(sales ? [["purchases", sale, `Unlocked your PPV — ${want}`] as const] : []),
    ] as const) {
      clearNotifHistory();
      const list = mount(aid, typeKey);
      await send(aid, next++, 12.5, over);
      for (const got of [readNotifHistory()[aid], list()]) {
        expect(shown(got)).toEqual([[text, 1250, currency]]);
      }
    }
  });

  it.each(["10", "30"])("Creator %s: a chat tip and its toast stay one event", async (aid) => {
    const fan = next++;
    const list = mount(aid, "tip");
    await chatTip(aid, fan, 10);
    await fire("toasts", aid, {
      toasts: [{
        id: next++, type: "tip", text: `sent you a <a href="https://onlyfans.com/my/chats/chat/${fan}/">$10.00 tip</a>`,
        data: { relatedUser: { id: fan, name: "Jim" } },
      }],
    });
    expect(readNotifHistory()[aid]).toHaveLength(1);
    expect(list()).toHaveLength(1);
  });

  it("sales inside one SSE batch are in the rail's list at once, newest first, each once", async () => {
    batch.open = true;
    const list = mount("30", "purchases");
    const fan = next++;
    await sale("30", fan, 5);
    expect(list()).toHaveLength(1);
    await sale("30", fan, 7, { notif_id: "same" });
    await sale("30", fan, 7, { notif_id: "same" });
    expect(list().map((r) => r.cents)).toEqual([700, 500]);
  });

  it.each([
    ["message id first", [{ id: 9001, messageId: 555 }, { id: 9001 }]],
    ["OF id first", [{ id: 9001 }, { id: 9001, messageId: 555 }]],
  ])("a tip that names no fan stays one row when it comes twice in one batch: %s", async (_name, frames) => {
    batch.open = true;
    const list = mount("30", "tip");
    for (const over of frames) await fire("toasts", "30", { toasts: [{ type: "tip", text: "sent you a $10.00 tip", ...over }] });
    expect(list()).toHaveLength(1);
    await fire("toasts", "30", { toasts: [{ type: "tip", text: "sent you a $10.00 tip", id: 9002 }] });
    expect(list().map((r) => String(r.id))).toContain("9002");
    expect(list()).toHaveLength(2);
  });

  it.each([
    ["chat, linked toast, bare toast", false],
    ["bare toast, linked toast, chat", true],
  ])("a list row learns the ids of the frames it stands for: %s", async (_name, reversed) => {
    const list = mount("30", "tip");
    const [mid, id, fan] = [next++, next++, next++];
    const toast = (over: object) => fire("toasts", "30", { toasts: [{ type: "tip", text: "sent you a $10.00 tip", id, ...over }] });
    const steps = [() => chatTip("30", fan, 10, { id: mid }), () => toast({ messageId: mid }), () => toast({})];
    for (const send of reversed ? steps.reverse() : steps) await send();
    expect(readNotifHistory()["30"]).toHaveLength(1);
    expect(list()).toHaveLength(1);
  });

  it("a repeat frame that names no new id leaves the list as it is", async () => {
    const list = mount("30", "tip");
    const frame = { toasts: [{ type: "tip", text: "sent you a $10.00 tip", id: next++, messageId: next++ }] };
    await fire("toasts", "30", frame);
    const before = list();
    await fire("toasts", "30", frame);
    expect(list()).toBe(before);
  });
});
