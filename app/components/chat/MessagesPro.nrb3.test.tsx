import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor } from "@testing-library/react";
import React, { Profiler, memo, type ComponentType, type ProfilerOnRenderCallback } from "react";

const counts = vi.hoisted(() => ({
  renders: new Map<string, number>(),
  reset() { this.renders.clear(); },
  bump(id: string) { this.renders.set(id, (this.renders.get(id) ?? 0) + 1); },
  get(id: string) { return this.renders.get(id) ?? 0; },
}));

const noopProfile: ProfilerOnRenderCallback = () => {};

function countComp<P extends object>(id: string, Comp: ComponentType<P>): ComponentType<P> {
  const anyComp = Comp as unknown as {
    $$typeof?: symbol;
    type?: ComponentType<P>;
    compare?: ((a: P, b: P) => boolean) | null;
  };
  if (anyComp.$$typeof === Symbol.for("react.memo") && typeof anyComp.type === "function") {
    const Inner = anyComp.type as (props: P) => React.ReactNode;
    const Counted = (props: P) => {
      counts.bump(id);
      return Inner(props);
    };
    const Profiled = (props: P) => (
      <Profiler id={id} onRender={noopProfile}>
        <Counted {...props} />
      </Profiler>
    );
    return memo(Profiled, anyComp.compare ?? undefined) as unknown as ComponentType<P>;
  }
  const Fn = Comp as (props: P) => React.ReactNode;
  return function Profiled(props: P) {
    return (
      <Profiler id={id} onRender={noopProfile}>
        {(() => { counts.bump(id); return Fn(props); })()}
      </Profiler>
    );
  };
}

const bus = vi.hoisted(() => {
  type Fn = (env: unknown, rawType?: string) => void;
  const map = new Map<string, Set<Fn>>();
  return {
    on(type: string, fn: Fn) {
      let s = map.get(type);
      if (!s) { s = new Set(); map.set(type, s); }
      s.add(fn);
      return () => { s!.delete(fn); };
    },
    emit(type: string, env: unknown) { map.get(type)?.forEach((fn) => fn(env, type)); },
    clear() { map.clear(); },
  };
});

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), forward: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/messages-pro/100000001/200000001",
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ accountId: "100000001", fanId: "200000001" }),
  redirect: vi.fn(),
  notFound: vi.fn(),
}));

vi.mock("@/lib/events", async (orig) => ({
  ...(await orig<typeof import("@/lib/events")>()),
  eventBus: {
    on: bus.on,
    isConnected: () => true,
    isPaused: () => false,
    inBatch: () => false,
    setScope: () => {},
    onStateChange: (fn: (up: boolean) => void) => { fn(true); return () => {}; },
    onStreamState: () => () => {},
    onBatchEnd: () => () => {},
  },
}));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));

vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("@/contexts/UserContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u-owner", username: "owner" }, loading: false, logout: vi.fn() };
  return { ...actual, useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/ChatterContext")>();
  const value = { chatter: null, loading: false, logout: vi.fn() };
  return { ...actual, useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const actual = await orig<typeof import("@/contexts/EmployeeContext")>();
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...actual, useEmployee: () => value };
});
vi.mock("@/hooks/useIsDesktop", async (orig) => ({
  ...(await orig<typeof import("@/hooks/useIsDesktop")>()),
  useIsDesktop: () => true,
}));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/hooks/useOfReadGate", () => ({ useOfReadGate: () => () => "on" }));
vi.mock("@/hooks/useCan", async (orig) => {
  const actual = await orig<typeof import("@/hooks/useCan")>();
  const { can } = await import("@/lib/platform");
  const { capabilityPresentation } = await import("@/lib/capabilityPresentation");
  return {
    ...actual,
    useCapability: (_: unknown, cap: Parameters<typeof can>[1]) => capabilityPresentation("onlyfans", cap),
    useCan: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useCanOrFallback: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useAccountPlatform: (id: string | null | undefined) => (id ? "onlyfans" : null),
  };
});

vi.mock("./MessagesPro", async (orig) => {
  const a = await orig<typeof import("./MessagesPro")>();
  return { ...a, MessagesPro: countComp("MessagesPro", a.MessagesPro) };
});
vi.mock("./WindowHeader", async (orig) => {
  const a = await orig<typeof import("./WindowHeader")>();
  return { ...a, WindowHeader: countComp("WindowHeader", a.WindowHeader) };
});
vi.mock("./FanTabsRow", async (orig) => {
  const a = await orig<typeof import("./FanTabsRow")>();
  return { ...a, FanTabsRow: countComp("FanTabsRow", a.FanTabsRow) };
});
vi.mock("./FanListHeader", async (orig) => {
  const a = await orig<typeof import("./FanListHeader")>();
  return { ...a, FanListHeader: countComp("FanListHeader", a.FanListHeader) };
});
vi.mock("./FanListButtons", async (orig) => {
  const a = await orig<typeof import("./FanListButtons")>();
  return { ...a, FanListButtons: countComp("FanListButtons", a.FanListButtons) };
});
vi.mock("./ChatSurface", () => ({
  ChatSurface: memo(function StubChatSurface({ accountId, fanId, chat }: {
    accountId: string;
    fanId: number | string;
    chat: { withUser?: { name?: string; avatar?: string | null } };
  }) {
    counts.bump("ChatSurface");
    return <section data-testid="stub-chat">{`${accountId}:${fanId}:${chat.withUser?.name ?? ""}:${chat.withUser?.avatar ?? "NO-AVATAR"}`}</section>;
  }),
}));

import { ScopeProvider } from "@/contexts/ScopeContext";
import { ModelGroupProvider } from "@/contexts/ModelGroupContext";
import { PageCreatorProvider } from "@/contexts/PageCreatorContext";
import { useInboxRealtime } from "@/hooks/useInboxRealtime";
import { mergeOFUserName, ofUserNameKey } from "@/hooks/useOFUser";
import { ENRICH_TTL_MS, unenriched } from "@/hooks/fanNames";
import type { OFChatItem } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { observerStub, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";
import * as fanListPaneModule from "./FanListPane";
import * as chatSurfaceModule from "./ChatSurface";
import { fanListMod } from "./LazyFanList";
import { primeChatSurface } from "./LazyChatSurface";
import { MessagesPro } from "./MessagesPro";

const ACCT = "100000001";
const OPEN_FAN = 200000001;
const OTHER_FAN = 200000002;

const CHATS: OFChatItem[] = [
  {
    __accountId: ACCT,
    withUser: { id: OPEN_FAN, name: "Fan 1", username: "fan1", avatar: null },
    lastMessage: { id: 1001, text: "Hi 1", createdAt: "2026-12-28T11:59:00Z", fromUser: { id: OPEN_FAN } },
    hasUnread: false,
    unreadMessagesCount: 0,
    isOnline: false,
    canSendMessage: true,
    canNotSendReason: null,
  } as unknown as OFChatItem,
  {
    __accountId: ACCT,
    withUser: { id: OTHER_FAN, name: "Fan 2", username: "fan2", avatar: null },
    lastMessage: { id: 1002, text: "Hi 2", createdAt: "2026-12-28T11:58:00Z", fromUser: { id: OTHER_FAN } },
    hasUnread: false,
    unreadMessagesCount: 0,
    isOnline: false,
    canSendMessage: true,
    canNotSendReason: null,
  } as unknown as OFChatItem,
];

function RealtimeBridge() {
  useInboxRealtime();
  return null;
}

beforeAll(() => {
  fanListMod.prime(fanListPaneModule);
  primeChatSurface(chatSurfaceModule);
});

beforeEach(() => {
  resetComposerHarness();
  bus.clear();
  counts.reset();
  localStorage.setItem("chatterly:scope", `model:${ACCT}`);
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("ResizeObserver", observerStub);
  Object.defineProperty(HTMLElement.prototype, "scrollIntoView", { configurable: true, writable: true, value: vi.fn() });
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: q.includes("min-width: 1024px"),
    media: q,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    onchange: null,
    dispatchEvent: vi.fn(),
  }));

  routeRelayExact("/admin/accounts", () => ({
    accounts: [{ id: ACCT, nickname: "Ava", platform: "onlyfans", is_active: true }],
    active_account_id: ACCT,
  }));
  routeRelay("/api/of/v2/chats?", () => ({ list: CHATS, hasMore: false }));
  routeRelay("/admin/fans/", () => ({
    fan_id: OPEN_FAN,
    of_display_name: "Fan 1",
    of_username: "fan1",
    custom_nickname: null,
    avatar_url: null,
    notes: "Initial note",
    tags: [],
  }));
  routeRelay("/api/of/v2/users/", () => ({}));
  routeRelayExact("/admin/accounts/roster-counts", () => ({
    counts: { [ACCT]: { unread: 0, owe_reply: 1, tabs: { priority: 0, who_tipped: 2, pinned: 1, unread_tips: 0 } } },
  }));
  routeRelay("/admin/split-inbox", () => ({ config: null, my_group: null }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("MessagesPro & FanList chrome render isolation (NRB3)", () => {
  it("keeps MessagesPro, WindowHeader, FanTabsRow, and ChatSurface at 0 renders on of-user enrichment and non-identity fan updates", async () => {
    const qc = makeTestQueryClient();

    renderWithProviders(
      <PageCreatorProvider>
        <ScopeProvider>
          <ModelGroupProvider>
            <MessagesPro deepLink={{ accountId: ACCT, fanId: OPEN_FAN }} />
          </ModelGroupProvider>
        </ScopeProvider>
      </PageCreatorProvider>,
      qc,
    );

    await waitFor(() => expect(qc.getQueryData(["fan", ACCT, OPEN_FAN])).toBeTruthy());
    await waitFor(() => expect(counts.get("FanListHeader")).toBeGreaterThan(0));
    expect(await screen.findByRole("button", { name: "With Tips 2" })).toBeInTheDocument();
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
    counts.reset();

    act(() => {
      qc.setQueryData(ofUserNameKey(ACCT, OPEN_FAN), {
        id: OPEN_FAN,
        name: "Fan 1",
        username: "fan1",
        avatar: null,
        customNickname: null,
        enrichedAt: Date.now(),
      });
      qc.setQueryData(["fan", ACCT, OPEN_FAN], {
        fan_id: OPEN_FAN,
        of_display_name: "Fan 1",
        of_username: "fan1",
        custom_nickname: null,
        avatar_url: null,
        notes: "Edited fan note",
        tags: ["vip"],
      });
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    expect(counts.get("MessagesPro")).toBe(0);
    expect(counts.get("WindowHeader")).toBe(0);
    expect(counts.get("FanTabsRow")).toBe(0);
    expect(counts.get("ChatSurface")).toBe(0);
  });

  it("keeps FanListHeader and FanListButtons at 0 renders on incoming SSE message to another chat", async () => {
    const qc = makeTestQueryClient();

    renderWithProviders(
      <PageCreatorProvider>
        <ScopeProvider>
          <ModelGroupProvider>
            <RealtimeBridge />
            <MessagesPro deepLink={{ accountId: ACCT, fanId: OPEN_FAN }} />
          </ModelGroupProvider>
        </ScopeProvider>
      </PageCreatorProvider>,
      qc,
    );

    await waitFor(() => expect(screen.getByText("Hi 2")).toBeInTheDocument());
    expect(await screen.findByRole("button", { name: "With Tips 2" })).toBeInTheDocument();
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });
    counts.reset();

    act(() => {
      bus.emit("api2_chat_message", {
        __account_id: ACCT,
        api2_chat_message: {
          id: 999001,
          text: "Incoming ping on other chat",
          fromUser: { id: OTHER_FAN, name: "Fan 2", username: "fan2" },
          createdAt: "2026-12-28T12:05:00Z",
          media: [],
        },
      });
    });
    expect(await screen.findByText("Incoming ping on other chat")).toBeInTheDocument();
    await act(async () => { await new Promise((r) => setTimeout(r, 40)); });

    expect(counts.get("FanListHeader")).toBe(0);
    expect(counts.get("FanListButtons")).toBe(0);
    expect(counts.get("MessagesPro")).toBe(0);
    expect(counts.get("ChatSurface")).toBe(0);
  });

  it("skips of-user queryCache notifications when mergeOFUserName only updates enrichedAt while preserving TTL and qc.clear()", () => {
    const qc = makeTestQueryClient();
    const now = Date.parse("2026-12-28T12:00:00Z");
    mergeOFUserName(qc, ACCT, OPEN_FAN, { name: "Fan 1", username: "fan1", avatar: null });

    let writes = 0;
    const unsub = qc.getQueryCache().subscribe((e) => {
      if (e.type === "updated" && e.query.queryKey[0] === "of-user") writes += 1;
    });

    mergeOFUserName(qc, ACCT, OPEN_FAN, { enrichedAt: now });
    mergeOFUserName(qc, ACCT, OPEN_FAN, { name: "Fan 1", username: "fan1", avatar: null, enrichedAt: now + 1000 });
    unsub();

    expect(writes).toBe(0);
    expect(unenriched([OPEN_FAN], ACCT, now + 1001, qc)).toEqual([]);
    expect(unenriched([OPEN_FAN], ACCT, now + 1000 + ENRICH_TTL_MS, qc)).toEqual([OPEN_FAN]);

    qc.clear();
    expect(unenriched([OPEN_FAN], ACCT, now + 1001, qc)).toEqual([OPEN_FAN]);
  });

  it("deep-linked chat picks up updated name and avatar from of-user after the CRM row already gave an identity", async () => {
    const qc = makeTestQueryClient();
    renderWithProviders(
      <PageCreatorProvider>
        <ScopeProvider>
          <ModelGroupProvider>
            <MessagesPro deepLink={{ accountId: ACCT, fanId: OPEN_FAN }} />
          </ModelGroupProvider>
        </ScopeProvider>
      </PageCreatorProvider>,
      qc,
    );
    await waitFor(() => expect(qc.getQueryData(["fan", ACCT, OPEN_FAN])).toBeTruthy());
    await waitFor(() => expect(screen.getByTestId("stub-chat")).toHaveTextContent("Fan 1"));
    await act(async () => { await new Promise((r) => setTimeout(r, 60)); });

    act(() => {
      mergeOFUserName(qc, ACCT, OPEN_FAN, { name: "Fan New", username: "fan1", avatar: "https://cdn/a.jpg" });
    });
    await act(async () => { await new Promise((r) => setTimeout(r, 60)); });

    expect(screen.getByTestId("stub-chat").textContent).toContain("Fan New:https://cdn/a.jpg");
  });
});
