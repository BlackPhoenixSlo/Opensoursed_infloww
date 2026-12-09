import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

type Handler = (env: unknown) => void;
const bus = vi.hoisted(() => ({ handlers: new Map<string, Set<(env: unknown) => void>>(), scope: vi.fn() }));
vi.mock("@/lib/events", () => ({
  eventBus: {
    on(type: string, fn: Handler) {
      let set = bus.handlers.get(type);
      if (!set) { set = new Set(); bus.handlers.set(type, set); }
      set.add(fn);
      return () => set!.delete(fn);
    },
    setScope: (s: string) => bus.scope(s),
  },
}));
vi.mock("@/hooks/useAccountStateEvents", () => ({ useAccountStateEvents: () => {} }));

import { ScopeProvider } from "@/contexts/ScopeContext";

import { useFanvueLive } from "./useFanvueLive";

const A = "fv-a";
const B = "fv-b";
const FAN = "700000000000001";
const keys = {
  inbox: ["fanvue-manager", A, "chats", "pages", { limit: 20 }],
  inboxUnread: ["fanvue-manager", A, "chats", "pages", { limit: 20, unread: true }],
  thread: ["fanvue-manager", A, "messages", FAN, "pages"],
  otherThread: ["fanvue-manager", A, "messages", "fan-2", "pages"],
  otherAccount: ["fanvue-manager", B, "chats", "pages", { limit: 20 }],
  otherAccountThread: ["fanvue-manager", B, "messages", FAN, "pages"],
};

afterEach(() => { cleanup(); bus.handlers.clear(); bus.scope.mockClear(); window.localStorage.clear(); });

function mount() {
  const client = new QueryClient();
  for (const k of Object.values(keys)) client.setQueryData(k, { pages: [], pageParams: [] });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
  const view = renderHook(() => useFanvueLive(A), { wrapper });
  const stale = () => Object.fromEntries(Object.entries(keys).map(([n, k]) => [n, !!client.getQueryState(k)?.isInvalidated]));
  return { ...view, stale, client };
}

const fire = (type: string, env: unknown) => act(() => bus.handlers.get(type)?.forEach((h) => h(env)));
const none = { inbox: false, inboxUnread: false, thread: false, otherThread: false, otherAccount: false, otherAccountThread: false };

describe("useFanvueLive", () => {
  it.each([
    ["chat_read_changed", { fan_id: FAN, unread: 0, at: 1 }],
    ["chat_message_deleted", { id: 9, fan_id: FAN }],
    ["api2_chat_message", { id: 9, fromUser: { id: FAN } }],
  ])("%s for this Creator refreshes every inbox page and that fan's thread only", (type, body) => {
    const { stale } = mount();
    fire(type, { __account_id: A, [type]: body });
    expect(stale()).toEqual({ ...none, inbox: true, inboxUnread: true, thread: true });
  });

  it("an all-chats read flip refreshes the inbox, no thread", () => {
    const { stale } = mount();
    fire("chat_read_changed", { __account_id: A, chat_read_changed: { fan_id: "all", unread: 0 } });
    expect(stale()).toEqual({ ...none, inbox: true, inboxUnread: true });
  });

  it.each([
    ["another Creator", { __account_id: B, chat_read_changed: { fan_id: FAN, unread: 1 } }],
    ["a bad body", { __account_id: A, chat_read_changed: { fan_id: FAN } }],
  ])("%s changes nothing", (_, env) => {
    const { stale } = mount();
    fire("chat_read_changed", env);
    fire("chat_message_deleted", { __account_id: B, chat_message_deleted: { id: 9, fan_id: FAN } });
    expect(stale()).toEqual(none);
  });

  it("unmount unsubscribes", () => {
    const { unmount } = mount();
    expect([...bus.handlers.values()].reduce((n, s) => n + s.size, 0)).toBe(3);
    unmount();
    expect([...bus.handlers.values()].reduce((n, s) => n + s.size, 0)).toBe(0);
  });

  it("streams this Creator's events while mounted, then hands the bus back to the saved scope", async () => {
    window.localStorage.setItem("chatterly:scope", "model:other");
    const client = new QueryClient();
    function Live() { useFanvueLive(A); return null; }
    const tree = (on: boolean) => <QueryClientProvider client={client}><ScopeProvider>{on && <Live />}</ScopeProvider></QueryClientProvider>;
    const { rerender } = render(tree(true));
    await act(async () => {});
    expect(bus.scope).toHaveBeenLastCalledWith(`model:${A}`);
    expect(bus.scope).not.toHaveBeenCalledWith("model:other");
    rerender(tree(false));
    await act(async () => {});
    expect(bus.scope).toHaveBeenLastCalledWith("model:other");
    expect(window.localStorage.getItem("chatterly:scope")).toBe("model:other");
  });
});
