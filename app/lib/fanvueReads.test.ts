import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { cleanup, renderHook } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { createElement, type ReactNode } from "react";
import { join } from "node:path";

import { jsonRes } from "@/test-utils";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import {
  FanvueReadsProvider, cursorLost, fanvueQuery, readFailure, relayFanvueReads, useFanvueReads, type ChatsParams, type FanvueReads,
  type ReadName, type RevenueParams,
} from "@/lib/fanvueReads";
import { RelayError } from "@/lib/relay";

const CREATOR = "5e0f1c2d-0000-4000-8000-00000000c0de";

type Row = { call: (r: FanvueReads) => Promise<unknown>; path: string; query: Record<string, string>; scope: "header" | "query" };

const CONTRACT: Record<ReadName, Row> = {
  me: { call: (r) => r.me(), path: "/api/of/v2/users/me", query: {}, scope: "header" },
  chats: {
    call: (r) => r.chats({
      limit: 20, offset: 40, order: "recent", filter: "unread", list_id: "700000000300001", query: "fix", refresh: 1, account_id: "other",
    } as ChatsParams),
    path: "/api/of/v2/chats",
    query: { limit: "20", offset: "40", order: "recent", filter: "unread", list_id: "700000000300001", query: "fix" },
    scope: "header",
  },
  messages: {
    call: (r) => r.messages(700000000000001, { limit: 30, order: "desc", before_id: 1794740100158777, peek: 1 }),
    path: "/api/of/v2/chats/700000000000001/messages",
    query: { limit: "30", order: "desc", before_id: "1794740100158777", peek: "1" },
    scope: "header",
  },
  chat: { call: (r) => r.chat(700000000000001), path: "/api/of/v2/chats/700000000000001", query: {}, scope: "header" },
  folders: {
    call: (r) => r.folders({ limit: 50, offset: 50 }),
    path: "/api/of/v2/chats/folders",
    query: { limit: "50", offset: "50" },
    scope: "header",
  },
  chatMedia: {
    call: (r) => r.chatMedia(700000000000002, { limit: 10, last_id: 1794740100158777 }),
    path: "/api/of/v2/chats/700000000000002/media",
    query: { limit: "10", last_id: "1794740100158777" },
    scope: "header",
  },
  vaultLists: { call: (r) => r.vaultLists({ limit: 50 }), path: "/api/of/v2/vault/lists", query: { view: "names", limit: "50" }, scope: "header" },
  vaultMedia: {
    call: (r) => r.vaultMedia({ limit: 24, offset: 24, type: "photo", list_id: 700000000400001, sort: "desc", field: "recent", query: "beach" }),
    path: "/api/of/v2/vault/media",
    query: { limit: "24", offset: "24", type: "photo", list_id: "700000000400001", sort: "desc", field: "recent", query: "beach" },
    scope: "header",
  },
  lists: { call: (r) => r.lists({ limit: 50 }), path: "/api/of/v2/lists", query: { limit: "50" }, scope: "header" },
  listUsers: {
    call: (r) => r.listUsers("700000000300001", { limit: 50, offset: 50 }),
    path: "/api/of/v2/lists/700000000300001/users",
    query: { limit: "50", offset: "50" },
    scope: "header",
  },
  schedules: {
    call: (r) => r.schedules({ publish_date: "2026-12-01", publish_date_end: "2026-12-31", time_zone: "UTC", limit: 50, mass_limit: 250 }),
    path: "/api/of/v2/schedules",
    query: { publish_date: "2026-12-01", publish_date_end: "2026-12-31", time_zone: "UTC", limit: "50", mass_limit: "250" },
    scope: "header",
  },
  massMessages: { call: (r) => r.massMessages({ limit: 10, offset: 0 }), path: "/api/of/v2/messages/queue", query: { limit: "10", offset: "0" }, scope: "header" },
  notifications: {
    call: (r) => r.notifications({ limit: 20, offset: 0, type: "tip", include_counts: 1 }),
    path: "/api/of/v2/users/notifications",
    query: { limit: "20", offset: "0", type: "tip", include_counts: "1" },
    scope: "header",
  },
  notificationCount: { call: (r) => r.notificationCount(), path: "/api/of/v2/users/notifications/count", query: {}, scope: "header" },
  payoutStats: {
    call: (r) => r.payoutStats({ startDate: "2026-11-24", endDate: "2026-11-30" }),
    path: "/api/of/v2/payouts/stats",
    query: { startDate: "2026-11-24", endDate: "2026-11-30" },
    scope: "header",
  },
  earningsChart: {
    call: (r) => r.earningsChart({ start: "2026-11-01", end: "2026-11-30", filter: "total_amount" }),
    path: "/api/of/v2/earnings/chart",
    query: { start: "2026-11-01", end: "2026-11-30", filter: "total_amount" },
    scope: "header",
  },
  topSpenders: {
    call: (r) => r.topSpenders({ by: "tips", start: "2026-11-01", end: "2026-11-30", offset: 10 }),
    path: "/api/of/v2/subscriptions/subscribers/top",
    query: { by: "tips", start: "2026-11-01", end: "2026-11-30", offset: "10" },
    scope: "header",
  },
  subscribersChart: {
    call: (r) => r.subscribersChart({ start: "2026-11-01", end: "2026-11-30", by: "total" }),
    path: "/api/of/v2/subscriptions/subscribers/chart",
    query: { start: "2026-11-01", end: "2026-11-30", by: "total" },
    scope: "header",
  },
  revenue: {
    call: (r) => r.revenue({ from: "2026-11-01", to: "2026-11-30", group_by: "day", by_kind: true, include_net: true, account_id: "other", refresh: 1 } as RevenueParams),
    path: "/admin/stats/revenue",
    query: { from: "2026-11-01", to: "2026-11-30", group_by: "day", by_kind: "true", include_net: "true" },
    scope: "query",
  },
  trackingLinks: { call: (r) => r.trackingLinks(), path: "/admin/of-tracking-links", query: {}, scope: "query" },
  ingestHealth: { call: (r) => r.ingestHealth(), path: "/admin/ingest/transactions/health", query: {}, scope: "query" },
  fanRetention: { call: (r) => r.fanRetention(), path: "/api/of/v2/insights/fan-retention", query: {}, scope: "header" },
  spending: {
    call: (r) => r.spending({ start: "2026-11-01", end: "2026-11-30", cursor: "b3BhcXVl" }),
    path: "/api/of/v2/insights/spending",
    query: { start: "2026-11-01", end: "2026-11-30", cursor: "b3BhcXVl" },
    scope: "header",
  },
};

let fetchMock: ReturnType<typeof vi.fn>;
beforeEach(() => {
  fetchMock = vi.fn(async () => jsonRes({}));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const seen = () => {
  const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit | undefined];
  const u = new URL(url, "http://x");
  return { path: u.pathname, query: Object.fromEntries(u.searchParams), method: init?.method ?? "GET", header: new Headers(init?.headers).get("X-Account-Id") };
};

describe("relayFanvueReads", () => {
  it("sends explicit list intent for deep inbox pages", async () => {
    await relayFanvueReads(CREATOR).chats({ limit: 20, offset: 80 });
    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    const headers = new Headers(init.headers);
    expect(headers.get("X-List-Intent")).toBe("explicit");
    expect(headers.get("X-List-Caller")).toBe("loadmore");
  });

  it.each(Object.entries(CONTRACT))("%s sends one scoped GET", async (_, row) => {
    await row.call(relayFanvueReads(CREATOR));
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const s = seen();
    expect(s.method).toBe("GET");
    expect(s.path).toBe(row.path);
    if (row.scope === "header") {
      expect(s.header).toBe(CREATOR);
      expect(s.query).toEqual(row.query);
    } else {
      expect(s.header).toBeNull();
      expect(s.query).toEqual({ ...row.query, account_id: CREATOR });
    }
    expect(s.query.refresh).toBeUndefined();
  });
});

const sample = (name: string): unknown => JSON.parse(readFileSync(join(__dirname, "fanvue/fixtures", `${name}.json`), "utf8"));

describe("fixtureFanvueReads on the same contract", () => {
  it.each(Object.entries(CONTRACT))("%s answers its JSON sample, the body the relay adapter resolves, with no fetch", async (name, row) => {
    const fromFixture = await row.call(fixtureFanvueReads());
    expect(fetchMock).not.toHaveBeenCalled();
    fetchMock.mockResolvedValueOnce(jsonRes(sample(name)));
    const fromRelay = await row.call(relayFanvueReads(CREATOR));
    expect(fromFixture).toEqual(fromRelay);
    expect(fromFixture).toEqual(sample(name));
  });
});

describe("readFailure", () => {
  it.each([
    ["501 platform_lacks", new RelayError(501, { detail: "platform_lacks:pin_message" }), { kind: "lacks", reason: "platform_lacks:pin_message" }],
    ["501 not_built", new RelayError(501, { detail: "not_built:vault_media" }), { kind: "not_wired", reason: "not_built:vault_media" }],
    ["501 other text", new RelayError(501, { detail: "mass message: not on this platform" }), { kind: "error" }],
    ["502 reauth_required", new RelayError(502, { detail: { error: "reauth_required", message: "Reconnect Fanvue" } }), { kind: "relink" }],
    ["502 legacy upstream_status", new RelayError(502, { detail: { upstream_status: "reauth_required" } }), { kind: "error" }],
    ["502 numeric upstream", new RelayError(502, { detail: { upstream_status: 401 } }), { kind: "error" }],
    ["503", new RelayError(503, { detail: "upstream unavailable" }), { kind: "error" }],
    ["404", new RelayError(404, { detail: "Not Found" }), { kind: "error" }],
    ["not a RelayError", new TypeError("Failed to fetch"), { kind: "error" }],
  ])("%s", (_, err, want) => {
    expect(readFailure(err)).toEqual(want);
  });

  it("classifies what the relay adapter throws for a refused read", async () => {
    fetchMock.mockResolvedValueOnce(jsonRes({ detail: "platform_lacks:payout_history" }, 501));
    const err = await relayFanvueReads(CREATOR).payoutStats().catch((e: unknown) => e);
    expect(readFailure(err)).toEqual({ kind: "lacks", reason: "platform_lacks:payout_history" });
    fetchMock.mockResolvedValueOnce(jsonRes({ detail: { error: "reauth_required", message: "Reconnect Fanvue" } }, 502));
    expect(readFailure(await relayFanvueReads(CREATOR).me().catch((e: unknown) => e))).toEqual({ kind: "relink" });
  });
});

describe("cursorLost", () => {
  it.each<[string, unknown, string | null]>([
    ["409 cursor_lost", new RelayError(409, { detail: { error: "cursor_lost", message: "Reload the chat list from the top" } }), "Reload the chat list from the top"],
    ["409 other", new RelayError(409, { detail: { error: "conflict", message: "x" } }), null],
    ["501", new RelayError(501, { detail: "platform_lacks:chat_filter" }), null],
    ["not a RelayError", new Error("x"), null],
  ])("%s", (_, err, want) => {
    expect(cursorLost(err)).toBe(want);
  });
});

describe("fanvueQuery", () => {
  const page = { list: [], hasMore: false };
  const fake = { chats: vi.fn(async () => page), me: vi.fn(async () => ({ name: "Serena Holt" })) } as unknown as FanvueReads;

  it("keys by creator, read and args, with the mirrorQuery defaults", async () => {
    const q = fanvueQuery(fake, CREATOR, "chats", { limit: 20 });
    expect(q.queryKey).toEqual(["fanvue-manager", CREATOR, "chats", { limit: 20 }]);
    expect(q.staleTime).toBe(60_000);
    expect(q.retry).toBe(false);
    expect(q.enabled).toBe(true);
    await expect(q.queryFn()).resolves.toBe(page);
    expect(fake.chats).toHaveBeenCalledWith({ limit: 20 });
  });

  it("a read without args keys on its name only", () => {
    expect(fanvueQuery(fake, CREATOR, "me").queryKey).toEqual(["fanvue-manager", CREATOR, "me"]);
  });

  it("is disabled without a creator", () => {
    expect(fanvueQuery(fake, null, "me").enabled).toBe(false);
    expect(fanvueQuery(fake, "", "me").enabled).toBe(false);
  });
});

describe("useFanvueReads", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("hands out the relay adapter for the account by default", async () => {
    const { result } = renderHook(() => useFanvueReads(CREATOR));
    await result.current.me();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(seen()).toMatchObject({ path: "/api/of/v2/users/me", header: CREATOR });
  });

  it("hands out the Fixture provider under the dev knob, read at call time", async () => {
    vi.stubEnv("NEXT_PUBLIC_FANVUE_FIXTURES", "1");
    const { result } = renderHook(() => useFanvueReads(CREATOR));
    expect(await result.current.me()).toEqual(sample("me"));
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("hands out what a wrapping test factory builds", () => {
    const injected = {} as FanvueReads;
    const factory = vi.fn(() => injected);
    const wrapper = ({ children }: { children: ReactNode }) => createElement(FanvueReadsProvider, { factory }, children);
    const { result } = renderHook(() => useFanvueReads(CREATOR), { wrapper });
    expect(result.current).toBe(injected);
    expect(factory).toHaveBeenCalledWith(CREATOR);
  });
});
