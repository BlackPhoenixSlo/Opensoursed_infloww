import { Profiler } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
vi.mock("@/hooks/useCan", async () => {
  const { can } = await import("@/lib/platform");
  const { capabilityPresentation } = await import("@/lib/capabilityPresentation");
  return {
    useCapability: (_: unknown, cap: Parameters<typeof can>[1]) => capabilityPresentation("onlyfans", cap),
    useCan: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useCanOrFallback: (_: unknown, cap: Parameters<typeof can>[1]) => can("onlyfans", cap),
    useAccountPlatform: (id: string | null | undefined) => (id ? "onlyfans" : null),
  };
});
import { act, cleanup, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);
vi.mock("@/lib/events", async (orig) => ({
  ...(await orig<typeof import("@/lib/events")>()),
  eventBus: { isConnected: () => false, isPaused: () => false, onStateChange: () => () => {}, on: () => () => {} },
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("./FanDrawer", () => ({ FanDrawer: () => null }));
vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u-owner", username: "owner" }, loading: false, logout: vi.fn() };
  return { ...actual, useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/ChatterContext")>();
  const value = { chatter: null, loading: false, logout: vi.fn() };
  return { ...actual, useChatter: () => value, useOptionalChatter: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/EmployeeContext")>();
  const value = { current: null, hydrated: true, pickedId: null, clear: vi.fn() };
  return { ...actual, useEmployee: () => value };
});

import { observerStub, resetComposerHarness, routeRelay } from "./composerTestHarness";
import type { OFChatItem, OFMessage } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { createAppQueryClient } from "@/components/providers";
import { seedQueryOptions } from "@/hooks/useChatMessagesLocal";
import { ChatSurface } from "./ChatSurface";

const ACCT = "100000011";
const SEED_ROWS = [
  {
    account_id: ACCT, fan_id: 300000001, message_id: 9_000_002, direction: "in" as const,
    sender_name: "Fan", body: "newest saved line", media_count: 0, price_cents: 0,
    is_tip: false, is_paid: false, is_unsent: false, purchased_at: null, created_at: "2026-12-11 20:28:34",
  },
  {
    account_id: ACCT, fan_id: 300000001, message_id: 9_000_001, direction: "out" as const,
    sender_name: "Creator", body: "older saved line", media_count: 0, price_cents: 0,
    is_tip: false, is_paid: false, is_unsent: false, purchased_at: null, created_at: "2026-12-11 20:20:00",
  },
];

const line = (fan: number, id: number, text: string, createdAt = "2026-12-11T20:28:34+00:00") =>
  ({ id, text, fromUser: { id: fan }, createdAt, media: [] }) as unknown as OFMessage;

function makeChat(fan: number, lastId?: number): OFChatItem {
  return {
    withUser: { id: fan, name: "Seed Fan", username: "seedfan", avatar: null },
    hasUnread: false, unreadMessagesCount: 0, isOnline: false, canSendMessage: true, canNotSendReason: null,
    ...(lastId != null ? { lastMessage: { id: lastId, text: "newest saved line", fromUser: { id: fan } } } : {}),
  } as unknown as OFChatItem;
}

const hasSkeleton = () => document.querySelector('[aria-label="Loading messages"]') !== null;

beforeEach(() => {
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false, media: query, addEventListener: vi.fn(), removeEventListener: vi.fn(),
    addListener: vi.fn(), removeListener: vi.fn(), onchange: null, dispatchEvent: vi.fn(),
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("ChatSurface frame-1 seed paint", () => {
  it("paints cached full seed rows on the very first commit with zero skeleton flash while OF is pending", async () => {
    const fan = 300000001;
    routeRelay(`/api/of/v2/chats/${fan}/messages?`, () => new Promise(() => {}));
    const client = createAppQueryClient();
    client.setQueryData(seedQueryOptions(ACCT, fan).queryKey, {
      messages: SEED_ROWS, limit: 30, next_before_id: null,
    });

    const commits: Array<{ skeleton: boolean; hasNewest: boolean; hasOlder: boolean }> = [];
    renderWithProviders(
      <Profiler
        id="surface"
        onRender={() => {
          const text = document.body.textContent ?? "";
          commits.push({
            skeleton: hasSkeleton(),
            hasNewest: text.includes("newest saved line"),
            hasOlder: text.includes("older saved line"),
          });
        }}
      >
        <ChatSurface accountId={ACCT} fanId={fan} chat={makeChat(fan, 9_000_002)} insightsOpenAtStart={false} />
      </Profiler>,
      client,
    );

    expect(commits.length).toBeGreaterThan(0);
    expect(commits[0]).toEqual({ skeleton: false, hasNewest: true, hasOlder: true });
    expect(commits.filter((c) => c.skeleton)).toHaveLength(0);
    await act(async () => { await Promise.resolve(); });
  });

  it("paints cached partial threadHeads on commit 1, then drops upstream-deleted rows once OF lands", async () => {
    const fan = 300000002;
    let resolveOf: ((v: unknown) => void) | undefined;
    routeRelay(`/api/of/v2/chats/${fan}/messages?`, () => new Promise((r) => { resolveOf = r; }));
    routeRelay(`/admin/messages/${ACCT}/${fan}?`, () => new Promise(() => {}));

    const client = createAppQueryClient();
    client.setQueryData(seedQueryOptions(ACCT, fan).queryKey, {
      messages: SEED_ROWS.map((r) => ({ ...r, fan_id: fan })),
      limit: 2,
      next_before_id: null,
      partial: true as const,
    });

    const commits: Array<{ skeleton: boolean; hasNewest: boolean }> = [];
    renderWithProviders(
      <Profiler
        id="surface-partial"
        onRender={() => {
          commits.push({
            skeleton: hasSkeleton(),
            hasNewest: (document.body.textContent ?? "").includes("newest saved line"),
          });
        }}
      >
        <ChatSurface accountId={ACCT} fanId={fan} chat={makeChat(fan, 9_000_002)} insightsOpenAtStart={false} />
      </Profiler>,
      client,
    );

    expect(commits[0]).toEqual({ skeleton: false, hasNewest: true });
    expect(commits.filter((c) => c.skeleton)).toHaveLength(0);

    await waitFor(() => expect(resolveOf).toBeDefined());
    await act(async () => {
      resolveOf!({ list: [line(fan, 9_000_001, "older saved line", "2026-12-11T20:20:00+00:00")], hasMore: false });
      await Promise.resolve();
    });
    expect(screen.queryByText("newest saved line")).toBeNull();
    expect(screen.queryAllByText("older saved line").length).toBeGreaterThan(0);
  });

  it("paints cold-click seed rows on the exact commit the seed resolves without an extra skeleton commit", async () => {
    const fan = 300000003;
    let resolveSeed: ((v: unknown) => void) | undefined;
    routeRelay(`/api/of/v2/chats/${fan}/messages?`, () => new Promise(() => {}));
    routeRelay("/admin/screens/chat?", () => new Promise(() => {}));
    routeRelay(`/admin/messages/${ACCT}/${fan}?`, () => new Promise((r) => { resolveSeed = r; }));
    routeRelay("/admin/fan-replies/", () => new Promise(() => {}));

    const client = createAppQueryClient();
    let afterSeed = false;
    const postSeedCommits: Array<{ skeleton: boolean; hasNewest: boolean }> = [];
    renderWithProviders(
      <Profiler
        id="surface-cold"
        onRender={() => {
          if (!afterSeed) return;
          postSeedCommits.push({
            skeleton: hasSkeleton(),
            hasNewest: (document.body.textContent ?? "").includes("newest saved line"),
          });
        }}
      >
        <ChatSurface accountId={ACCT} fanId={fan} chat={makeChat(fan, 9_000_002)} insightsOpenAtStart={false} />
      </Profiler>,
      client,
    );

    expect(hasSkeleton()).toBe(true);
    await waitFor(() => expect(resolveSeed).toBeDefined());
    afterSeed = true;
    resolveSeed!({
      messages: SEED_ROWS.map((r) => ({ ...r, fan_id: fan })),
      limit: 30,
      next_before_id: null,
    });

    await waitFor(() => expect(postSeedCommits.length).toBeGreaterThan(0));
    expect(postSeedCommits[0]).toEqual({ skeleton: false, hasNewest: true });
    expect(postSeedCommits.filter((c) => c.skeleton)).toHaveLength(0);
  });

  it("does not resurrect a message removed from thread cache while OF is still pending", async () => {
    const fan = 300000004;
    routeRelay(`/api/of/v2/chats/${fan}/messages?`, () => new Promise(() => {}));
    const client = createAppQueryClient();
    client.setQueryData(seedQueryOptions(ACCT, fan).queryKey, {
      messages: SEED_ROWS.map((r) => ({ ...r, fan_id: fan })),
      limit: 30,
      next_before_id: null,
    });

    renderWithProviders(
      <ChatSurface accountId={ACCT} fanId={fan} chat={makeChat(fan, 9_000_002)} insightsOpenAtStart={false} />,
      client,
    );
    expect(screen.queryAllByText("newest saved line").length).toBeGreaterThan(0);
    await waitFor(() => expect(client.getQueryData<OFMessage[]>(["messages", ACCT, fan])).toHaveLength(2));

    await act(async () => {
      client.setQueryData<OFMessage[]>(["messages", ACCT, fan], (curr = []) =>
        curr.filter((m) => String(m.id) !== "9000002"),
      );
    });

    await waitFor(() => expect(screen.queryByText("newest saved line")).toBeNull());
    expect(screen.queryAllByText("older saved line").length).toBeGreaterThan(0);
  });
});
