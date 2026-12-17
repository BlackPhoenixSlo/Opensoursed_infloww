import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

import type { Scope } from "@/contexts/ScopeContext";
import type { AccountMeta, OFChatItem } from "@/lib/relay";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap, setCellQuietMsForTests } from "@/lib/cellMap";
import { chatsQueryKey } from "@/hooks/useChatList";
import { dispatchCreatorFreshness } from "@/hooks/useCreatorFreshness";
import { perfFgNow, perfIngestOff, perfLog, perfOpId } from "@/lib/perfLog";
import { chatOpenStart, modelSwitchStart, resetVisibleWaitForTests, useVisibleWait } from "@/hooks/useVisibleWait";
import { renderWithProviders } from "@/test-utils";
import { observerStub, relayGet, resetComposerHarness, routeRelay, routeRelayExact } from "./composerTestHarness";
import { FanList, splitWaits } from "./FanList";
import { FanListEmpty } from "./FanListStates";
import { MessageList } from "./MessageList";
import { baseProps, msg } from "./messageListTestHarness";

beforeEach(() => setCellQuietMsForTests(0));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/lib/perfLog");
vi.mock("@/lib/events", async () => (await import("./composerTestHarness")).mockEventsModule());
const deferral = vi.hoisted(() => ({ ready: true, real: false }));
vi.mock("@/hooks/useHeldFor", () => ({ useHeldFor: (active: boolean) => active }));
vi.mock("@/hooks/useDeferredMount", async (orig) => {
  const actual = await orig<typeof import("@/hooks/useDeferredMount")>();
  return { useDeferredMount: (ms?: number, floorMs?: number) => deferral.real ? actual.useDeferredMount(ms, floorMs) : deferral.ready };
});
vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ scope, setScope: vi.fn(), accountId: scope.kind === "model" ? scope.accountId : null, eventScope: "all" }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/contexts/UserContext", async (orig) => {
  const value = { user: { username: "owner", user_id: "u1" }, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/UserContext")>()), useUser: () => value, useOptionalUser: () => value };
});
vi.mock("@/contexts/EmployeeContext", async (orig) => {
  const value = { current: null, clear: vi.fn(), hydrated: true };
  return { ...(await orig<typeof import("@/contexts/EmployeeContext")>()), useEmployee: () => value };
});
vi.mock("@/contexts/ChatterContext", async (orig) => {
  const value = { chatter: null, logout: vi.fn() };
  return { ...(await orig<typeof import("@/contexts/ChatterContext")>()), useChatter: () => value, useOptionalChatter: () => value };
});

const UP: AccountMeta = { id: "100000001", platform: "onlyfans", nickname: "Nova Up", is_active: true, has_session: true, proxy_down: false };
const DOWN: AccountMeta = { id: "100000002", platform: "onlyfans", nickname: "Nova Down", is_active: true, has_session: true, proxy_down: false };
const GONE: AccountMeta = { id: "100000003", platform: "onlyfans", nickname: "Nova Gone", is_active: true, has_session: true, proxy_down: false };
const MAP = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [{ platform: "onlyfans", account_id: UP.id, cell: "s02" }, { platform: "onlyfans", account_id: DOWN.id, cell: "s03" }],
};
const chat = (accountId: string, fan: number, name: string) => ({
  __accountId: accountId, withUser: { id: fan, name, username: `fan${fan}`, avatar: null },
  lastMessage: { id: fan + 1, text: `hi from ${name}`, fromUser: { id: fan }, createdAt: new Date().toISOString() },
  hasUnread: false, unreadMessagesCount: 0,
}) as unknown as OFChatItem;
let s03DelayMs = 0;
let downLate = false;
let downFails = false;
let upEmpty = false;
let downDead = false;
let seed: OFChatItem[] = [];
let scope: Scope = { kind: "all" };
let meta: HTMLMetaElement;
let ops = 0;

type Row = [string, string, string, Record<string, unknown> | undefined];
const rows = (kind: string) =>
  (vi.mocked(perfLog).mock.calls as Row[]).filter((c) => c[1] === kind).map(([opId, , phase, m]) => ({ opId, phase, meta: m }));

function everShown(re: RegExp) {
  let hit = false;
  const check = () => { hit ||= re.test(document.body.textContent ?? ""); };
  const mo = new MutationObserver(check);
  mo.observe(document.body, { subtree: true, childList: true, characterData: true });
  return () => { check(); mo.disconnect(); return hit; };
}

beforeEach(() => {
  resetComposerHarness();
  resetVisibleWaitForTests();
  vi.mocked(perfLog).mockClear();
  vi.mocked(perfOpId).mockImplementation((s) => `${s}:${++ops}`);
  vi.mocked(perfFgNow).mockImplementation(() => Date.now());
  vi.stubGlobal("IntersectionObserver", observerStub);
  Element.prototype.scrollIntoView = vi.fn();
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  s03DelayMs = 0;
  downLate = false;
  downFails = false;
  upEmpty = false;
  downDead = false;
  deferral.ready = true;
  deferral.real = false;
  scope = { kind: "all" };
  routeRelay("/auth/cells", () => MAP);
  const late = <T,>(ctx: { cellId?: string | null } | undefined, reply: () => T) => ctx?.cellId === "s03" && s03DelayMs
    ? new Promise<T>((resolve) => setTimeout(() => resolve(reply()), s03DelayMs)) : reply();
  routeRelay("/admin/accounts", (_p, ctx) => late(ctx, () => ({
    accounts: [ctx?.cellId === "s04" ? GONE : ctx?.cellId === "s03" ? { ...DOWN, ...(downDead && { session_dead_at: "2026-12-09T00:00:00Z" }) } : UP],
    active_account_id: null,
  })));
  routeRelay("/admin/screens/inbox", (path, ctx) => {
    if (ctx?.cellId === "s04") return Promise.reject(new TypeError("Failed to fetch"));
    const ids = new URLSearchParams(path.split("?")[1]).get("accounts")!.split(",");
    return late(ctx, () => ({
      answers: ids.map((id) => {
        if (downFails && id === DOWN.id) return { accountId: id, read: "chats", status: 502, detail: "Wrong user." };
        if (downLate && id === DOWN.id) return { accountId: id, read: "chats", status: 504, detail: { upstream_status: "bundle_deadline" } };
        if (upEmpty && id === UP.id) return { accountId: id, read: "chats", body: { list: [], hasMore: false } };
        const row = id === UP.id ? chat(id, 200000001, "Fan On Up") : chat(id, 200000002, "Fan On Down");
        return { accountId: id, read: "chats", body: { list: [row], hasMore: false } };
      }),
    }));
  });
  seed = [];
  routeRelay("/admin/chats/recent", () => ({ list: seed }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); forgetCellMap(); meta.remove(); resetCellFlagForTests(); });

it.each([
  ["loading", () => { downLate = true; }, /Still loading: Nova Down/],
  ["grey", () => { downFails = true; }, /Not loaded right now: Nova Down\./],
])("%s Creator + 0 rows: no empty text and no falseEmpty", async (n, setup, banner) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    setup();
    upEmpty = true;
    const empty = everShown(/No conversations found/);
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    expect(await screen.findByText(banner, undefined, { timeout: 4_000 })).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(empty()).toBe(false);
    expect(rows("wait.inbox.grey").filter((r) => r.phase === "start").map((r) => r.meta))
      .toEqual([{ accountId: DOWN.id, cause: n === "loading" ? "deadline" : "answer_failed" }]);
    expect(rows("wait.inbox.grey").filter((r) => r.meta?.falseEmpty)).toEqual([]);
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it("restored zero-row page refetching: loading, never 'No conversations found' or falseEmpty; settled empty shows the text", async () => {
  meta.remove();
  resetCellFlagForTests();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let filled = false;
    routeRelay("/api/of/v2/chats?", () => filled
      ? new Promise((resolve) => setTimeout(() => resolve({ list: [chat(UP.id, 200000001, "Fan On Up")], hasMore: false }), 3_000))
      : { list: [], hasMore: false });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    expect(await screen.findByText(/No conversations found/, undefined, { timeout: 4_000 })).toBeInTheDocument();
    filled = true;
    qc.getQueryCache().findAll({ queryKey: ["chats"] }).forEach((query) => {
      const data = query.state.data as { pages: { session?: string }[] } | undefined;
      data?.pages.forEach((page) => { page.session = "restored"; });
    });
    const empty = everShown(/No conversations found/);
    await act(async () => { void qc.invalidateQueries({ queryKey: ["chats"] }); await vi.advanceTimersByTimeAsync(50); });
    expect(screen.queryByText(/No conversations found/)).toBeNull();
    expect(screen.getByRole("list", { name: "Loading conversations" })).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    expect(empty()).toBe(false);
    expect(rows("wait.inbox.grey").filter((r) => r.meta?.falseEmpty)).toEqual([]);
    expect(rows("wait.inbox.empty").map((r) => [r.phase, r.meta])).toEqual([
      ["start", { accountId: null, falseEmpty: false }], ["done", { accountId: null, falseEmpty: false, fgMs: expect.any(Number) }],
    ]);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("fetched zero-row page refetching in the background keeps 'No conversations found', no skeleton flicker", async () => {
  meta.remove();
  resetCellFlagForTests();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let calls = 0;
    routeRelay("/api/of/v2/chats?", () => ++calls > 1
      ? new Promise((resolve) => setTimeout(() => resolve({ list: [], hasMore: false }), 3_000))
      : { list: [], hasMore: false });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    expect(await screen.findByText(/No conversations found/, undefined, { timeout: 4_000 })).toBeInTheDocument();
    await act(async () => { void qc.invalidateQueries({ queryKey: ["chats"] }); await vi.advanceTimersByTimeAsync(50); });
    expect(calls).toBe(2);
    expect(screen.getByText(/No conversations found/)).toBeInTheDocument();
    expect(screen.queryByRole("list", { name: "Loading conversations" })).toBeNull();
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

function spendCalls() {
  const at: number[] = [];
  routeRelay("/spend-batch", () => { at.push(Date.now()); return { spend: {} }; });
  return at;
}
const SPEND_TIMER_MS = 2_500;

function oneBox() {
  meta.remove();
  resetCellFlagForTests();
}

async function past(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
}

it("Cells: spend starts as live page 0 settles, before the 2.5 s timer; none while a Creator's rows still load; one per Creator", async () => {
  deferral.real = true;
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    s03DelayMs = 500;
    const spendAt = spendCalls();
    const t0 = Date.now();
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await past(400);
    expect(screen.queryByText("Fan On Down")).toBeNull();
    expect(spendAt).toEqual([]);
    await screen.findByText("Fan On Down", undefined, { timeout: 4_000 });
    await waitFor(() => expect(spendAt).toHaveLength(2));
    expect(Math.max(...spendAt) - t0).toBeLessThan(SPEND_TIMER_MS);
    await past(SPEND_TIMER_MS);
    expect(spendAt).toHaveLength(2);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("Cells: a partial page with a Creator's follow-up pending starts no spend before the 2.5 s timer, then one call for the landed Creator only", async () => {
  deferral.real = true;
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    downLate = true;
    spendCalls();
    const spendFor = () => relayGet.mock.calls.map(([p]) => String(p)).filter((p) => p.includes("/spend-batch")).map((p) => p.split("/")[3]);
    const t0 = Date.now();
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    expect(await screen.findByText(/Still loading: Nova Down/, undefined, { timeout: 4_000 })).toBeInTheDocument();
    await past(SPEND_TIMER_MS - (Date.now() - t0) - 50);
    expect(spendFor()).toEqual([]);
    await past(100);
    await waitFor(() => expect(spendFor()).toEqual([UP.id]));
    await past(SPEND_TIMER_MS);
    expect(spendFor()).toEqual([UP.id]);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("one box: seeded rows fetch no spend before the timer; it starts as OF's page 0 lands", async () => {
  oneBox();
  deferral.real = true;
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const spendAt = spendCalls();
    seed = [chat(UP.id, 200000009, "Seeded Fan")];
    routeRelay("/api/of/v2/chats?", () =>
      new Promise((resolve) => setTimeout(() => resolve({ list: [chat(UP.id, 200000001, "Fan On Up")], hasMore: false }), 800)));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const t0 = Date.now();
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    await screen.findByText("Seeded Fan", undefined, { timeout: 4_000 });
    await past(400);
    expect(spendAt).toEqual([]);
    await past(400);
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    await waitFor(() => expect(spendAt).toHaveLength(1));
    expect(spendAt[0] - t0).toBeLessThan(SPEND_TIMER_MS);
    await past(SPEND_TIMER_MS);
    expect(spendAt).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("one box: restored rows refetching fetch no spend before the timer, only once live page 0 lands", async () => {
  oneBox();
  deferral.real = true;
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const spendAt = spendCalls();
    routeRelay("/api/of/v2/chats?", () =>
      new Promise((resolve) => setTimeout(() => resolve({ list: [chat(UP.id, 200000001, "Fan On Up")], hasMore: false }), 800)));
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(chatsQueryKey("all", UP.id), {
      pages: [{ rows: [chat(UP.id, 200000008, "Restored Fan")], hasMore: false, moreAccounts: [], scanned: 1, session: "restored" }], pageParams: [0],
    }, { updatedAt: Date.now() - 60 * 60_000 });
    const t0 = Date.now();
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
    await screen.findByText("Restored Fan", undefined, { timeout: 4_000 });
    await past(400);
    expect(spendAt).toEqual([]);
    await past(400);
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    await waitFor(() => expect(spendAt).toHaveLength(1));
    expect(spendAt[0] - t0).toBeLessThan(SPEND_TIMER_MS);
    await past(SPEND_TIMER_MS);
    expect(spendAt).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("one box: an Owe reply walk over hasMore pages fetches spend once, after the walk, before the timer", async () => {
  oneBox();
  deferral.real = true;
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const spendAt = spendCalls();
    const pageAt: number[] = [];
    routeRelay("/api/of/v2/chats?", (path) => {
      const offset = Number(new URLSearchParams(path.split("?")[1]).get("offset") ?? 0);
      return new Promise((resolve) => setTimeout(() => {
        pageAt.push(Date.now());
        resolve({ list: [chat(UP.id, 200000100 + offset, `Walk Fan ${offset}`)], hasMore: true });
      }, offset === 0 ? 600 : 200));
    });
    const t0 = Date.now();
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    fireEvent.click(await screen.findByRole("button", { name: /^Owe reply/ }, { timeout: 4_000 }));
    await screen.findByText("Walk Fan 75", undefined, { timeout: 4_000 });
    await waitFor(() => expect(spendAt).toHaveLength(1));
    expect(pageAt).toHaveLength(4);
    expect(spendAt[0]).toBeGreaterThanOrEqual(pageAt[3]);
    expect(spendAt[0] - t0).toBeLessThan(SPEND_TIMER_MS);
    await past(SPEND_TIMER_MS);
    expect(spendAt).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("grey cleared: the Creator's span ends with its foreground time", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    s03DelayMs = 2_000;
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    expect(await screen.findByText(`Still loading: ${DOWN.id}…`, undefined, { timeout: 1_900 })).toBeInTheDocument();
    const start = rows("wait.inbox.grey").find((r) => r.phase === "start");
    expect(start?.meta).toEqual({ accountId: DOWN.id, cause: "roster" });
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    await screen.findByText("Fan On Down", undefined, { timeout: 6_000 });
    await waitFor(() => expect(rows("wait.inbox.grey").filter((r) => r.phase === "done").map((r) => r.opId)).toEqual([start!.opId]));
    const done = rows("wait.inbox.grey").find((r) => r.phase === "done")!;
    expect(done.meta).toEqual({ accountId: DOWN.id, cause: "roster", fgMs: expect.any(Number) });
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("3 Creators (rows, grey, down): one inbox.creator row each with its outcome and Cell", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    routeRelayExact("/auth/cells", () => ({ ...MAP, cells: ["s02", "s03", "s04"], accounts: [...MAP.accounts, { platform: "onlyfans", account_id: GONE.id, cell: "s04" }] }));
    downFails = true;
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    const creators = () => rows("inbox.creator").map((r) => [r.phase, r.meta]).sort((a, b) => String((a[1] as { accountId: string }).accountId).localeCompare(String((b[1] as { accountId: string }).accountId)));
    await waitFor(() => expect(creators()).toEqual([
      ["done", { accountId: UP.id, outcome: "rows", fgMs: expect.any(Number), cell: "s02" }],
      ["done", { accountId: DOWN.id, outcome: "grey", fgMs: expect.any(Number), cell: "s03" }],
      ["done", { accountId: GONE.id, outcome: "down", fgMs: expect.any(Number), cell: "s04" }],
    ]), { timeout: 6_000 });
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(creators()).toHaveLength(3);
    expect(rows("wait.inbox.down").filter((r) => r.phase === "start").map((r) => r.meta?.accountId)).toEqual([GONE.id]);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("a single Creator view logs no down wait for another Creator's down Cell", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    routeRelayExact("/auth/cells", () => ({ ...MAP, cells: ["s02", "s03", "s04"], accounts: [...MAP.accounts, { platform: "onlyfans", account_id: GONE.id, cell: "s04" }] }));
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    await waitFor(() => expect(rows("wait.inbox.down").filter((r) => r.phase === "start").map((r) => r.meta?.accountId)).toEqual([GONE.id]), { timeout: 6_000 });
    vi.mocked(perfLog).mockClear();
    cleanup();
    scope = { kind: "model", accountId: UP.id };
    routeRelay("/api/of/v2/chats?", () => ({ list: [chat(UP.id, 200000001, "Fan On Up")], hasMore: false }));
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(rows("wait.inbox.down").filter((r) => r.phase === "start")).toEqual([]);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("a Creator held by its Cell's deadline: loading and grey rows carry cause deadline on enter and leave; hidden stores none", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    downLate = true;
    const view = renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    expect(await screen.findByText(/Still loading: Nova Down/, undefined, { timeout: 4_000 })).toBeInTheDocument();
    view.rerender(<FanList selected={null} onSelect={vi.fn()} hidden />);
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    for (const kind of ["wait.inbox.loading", "wait.inbox.grey"]) {
      expect(rows(kind).map((r) => [r.phase, r.meta])).toEqual([
        ["start", { accountId: DOWN.id, cause: "deadline" }],
        ["error", { accountId: DOWN.id, cause: "deadline", fgMs: expect.any(Number), errName: "aborted" }],
      ]);
    }
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

const creatorRows = () => rows("inbox.creator").map((r) => [r.meta?.accountId, r.meta?.outcome]).sort((a, b) => String(a[0]).localeCompare(String(b[0])));

it("public relay: a Creator whose read failed is grey, not empty, and the empty text over it is falseEmpty", async () => {
  meta.remove();
  resetCellFlagForTests();
  routeRelayExact("/admin/accounts", () => ({ accounts: [UP, DOWN], active_account_id: null }));
  routeRelay("/api/of/v2/chats?", (_p, ctx) => ctx?.accountId === DOWN.id
    ? Promise.reject(new TypeError("Failed to fetch")) : { list: [], hasMore: false });
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  expect(await screen.findByText(/No conversations found/, undefined, { timeout: 4_000 })).toBeInTheDocument();
  await waitFor(() => expect(creatorRows()).toEqual([[UP.id, "empty"], [DOWN.id, "grey"]]));
  expect(rows("wait.inbox.empty").filter((r) => r.phase === "start").map((r) => r.meta?.falseEmpty)).toEqual([true]);
}, 15_000);

it("a session-dead Creator gets no down wait and no down outcome: only the down notice's Creators do", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    downDead = true;
    downFails = true;
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    await waitFor(() => expect(creatorRows()).toEqual([[UP.id, "rows"], [DOWN.id, "grey"]]), { timeout: 6_000 });
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(rows("wait.inbox.down")).toEqual([]);
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("hiding and reopening the pane repeats no inbox.creator row", async () => {
  const view = renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
  await waitFor(() => expect(creatorRows()).toEqual([[UP.id, "rows"], [DOWN.id, "rows"]]));
  view.rerender(<FanList selected={null} onSelect={vi.fn()} hidden />);
  view.rerender(<FanList selected={null} onSelect={vi.fn()} />);
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  expect(creatorRows()).toHaveLength(2);
}, 15_000);

it("seed rows on screen before the live answer: their Creator gets a cached wait", async () => {
  meta.remove();
  resetCellFlagForTests();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    routeRelayExact("/admin/chats/recent?limit=25", () => ({ list: [chat(UP.id, 200000009, "Seed Fan")] }));
    routeRelay("/api/of/v2/chats?", () => new Promise((resolve) => setTimeout(() => resolve({ list: [], hasMore: false }), 3_000)));
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Seed Fan", undefined, { timeout: 2_000 });
    expect(rows("wait.inbox.cached").filter((r) => r.phase === "start").map((r) => r.meta)).toEqual([{ accountId: UP.id }]);
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it("a hidden pane stores no wait or inbox.creator rows", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    downLate = true;
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} hidden />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    expect(await screen.findByText(/Still loading: Nova Down/, undefined, { timeout: 4_000 })).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect((vi.mocked(perfLog).mock.calls as Row[]).filter((c) => c[1] === "inbox.creator" || c[1].startsWith("wait.inbox."))).toEqual([]);
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it("forced empty-branch render while Creators are grey: exactly one falseEmpty per grey Creator", () => {
  const { result: { current: owner } } = renderHook(() => useVisibleWait(["c1", "c2"]));
  const view = render(<FanListEmpty owner={owner} />);
  view.rerender(<FanListEmpty owner={owner} />);
  const hits = rows("wait.inbox.grey").filter((r) => r.meta?.falseEmpty);
  expect(hits.map((r) => r.meta?.accountId)).toEqual(["c1", "c2"]);
  expect(hits.every((r) => r.phase === "waiting")).toBe(true);
});

it("forced empty-branch render with no grey span: no falseEmpty", () => {
  const { result: { current: owner } } = renderHook(() => useVisibleWait([]));
  render(<FanListEmpty owner={owner} />);
  expect(rows("wait.inbox.grey")).toEqual([]);
});

function EmptyOrGrey({ ids, keepEmpty = false }: { ids: string[]; keepEmpty?: boolean }) {
  const owner = useVisibleWait(ids);
  return ids.length === 0 || keepEmpty ? <FanListEmpty owner={owner} /> : null;
}

it("settled empty list swapped out in the same commit a Creator turns grey: empty ends falseEmpty false, grey not flagged", () => {
  const view = render(<EmptyOrGrey ids={[]} />);
  view.rerender(<EmptyOrGrey ids={["c1"]} />);
  expect(rows("wait.inbox.empty").map((r) => [r.phase, r.meta?.falseEmpty])).toEqual([["start", false], ["done", false]]);
  expect(rows("wait.inbox.grey").filter((r) => r.meta?.falseEmpty)).toEqual([]);
});

it("empty text still on screen once a Creator turns grey: empty ends falseEmpty true and grey is flagged", () => {
  const view = render(<EmptyOrGrey ids={[]} />);
  view.rerender(<EmptyOrGrey ids={["c1"]} keepEmpty />);
  view.unmount();
  expect(rows("wait.inbox.empty").map((r) => [r.phase, r.meta?.falseEmpty])).toEqual([["start", false], ["done", true]]);
  expect(rows("wait.inbox.grey").filter((r) => r.meta?.falseEmpty).map((r) => [r.phase, r.meta?.accountId])).toEqual([["waiting", "c1"]]);
});

it("empty text mounted in the same commit a Creator turns grey: empty ends falseEmpty true", () => {
  const view = render(<EmptyOrGrey ids={["c1"]} keepEmpty />);
  view.unmount();
  expect(rows("wait.inbox.empty").filter((r) => r.phase === "done").map((r) => r.meta?.falseEmpty)).toEqual([true]);
  expect(rows("wait.inbox.grey").filter((r) => r.meta?.falseEmpty).map((r) => r.meta?.accountId)).toEqual(["c1"]);
});

it("an empty inbox flags only its own grey Creators, not another mounted inbox's", () => {
  renderHook(() => useVisibleWait(["c1"]));
  const { result: { current: owner } } = renderHook(() => useVisibleWait(["c2"]));
  render(<FanListEmpty owner={owner} />);
  expect(rows("wait.inbox.grey").filter((r) => r.meta?.falseEmpty).map((r) => r.meta?.accountId)).toEqual(["c2"]);
});

it("a row click in a FanList with no selection (/group) starts no chat.open; the page's onSelect still runs", async () => {
  const onSelect = vi.fn();
  renderWithProviders(<FanList selected={null} onSelect={onSelect} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  fireEvent.click(await screen.findByText("Fan On Up", undefined, { timeout: 4_000 }));
  fireEvent.click(await screen.findByText("Fan On Up"));
  expect(onSelect).toHaveBeenCalledTimes(2);
  expect(rows("chat.open")).toEqual([]);
});

const frames = () => act(() => new Promise<void>((r) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(r, 0)))));
const thread = (over: Partial<React.ComponentProps<typeof MessageList>>) =>
  <MessageList {...baseProps} accountId={DOWN.id} fanId={200000002} messages={[]} ownerUserId={null} {...over} />;
const terminal = () => rows("chat.open").filter((r) => r.phase === "done" || r.phase === "error");

it("A → B → A with A's thread still mounted: the reopen's chat.open settles", async () => {
  const a = thread({ accountId: UP.id, fanId: 200000001, messages: [msg({ id: 1, text: "a hi", fromUser: { id: 200000001 } })], fetchSettled: true });
  chatOpenStart(UP.id, 200000001);
  renderWithProviders(a);
  await waitFor(() => expect(terminal().map((r) => r.phase)).toEqual(["done"]));
  act(() => { chatOpenStart(DOWN.id, 200000002); chatOpenStart(UP.id, 200000001); });
  const starts = rows("chat.open").filter((r) => r.phase === "start").map((r) => r.opId);
  await waitFor(() => expect(terminal().map((r) => [r.opId, r.phase])).toEqual([
    [starts[0], "done"], [starts[1], "error"], [starts[2], "done"],
  ]));
});

it("second open cancels the first chat.open; an empty thread settles the second only once its fetch settles (one terminal row each)", async () => {
  chatOpenStart(UP.id, 200000001);
  chatOpenStart(DOWN.id, 200000002);
  const [first, second] = rows("chat.open").filter((r) => r.phase === "start");
  expect([first.meta, second.meta]).toEqual([{ accountId: UP.id, start: "click", warm: "miss", warmedBy: "none" }, { accountId: DOWN.id, start: "click", warm: "miss", warmedBy: "none" }]);
  const view = renderWithProviders(thread({ isLoading: true }));
  await frames();
  view.rerender(thread({}));
  await frames();
  expect(terminal()).toEqual([
    { opId: first.opId, phase: "error", meta: { accountId: UP.id, start: "click", warm: "miss", warmedBy: "none", fgMs: expect.any(Number), errName: "aborted" } },
  ]);
  view.rerender(thread({ fetchSettled: true }));
  await screen.findByText("No messages yet");
  await waitFor(() => expect(terminal()).toEqual([
    { opId: first.opId, phase: "error", meta: { accountId: UP.id, start: "click", warm: "miss", warmedBy: "none", fgMs: expect.any(Number), errName: "aborted" } },
    { opId: second.opId, phase: "done", meta: { accountId: DOWN.id, start: "click", warm: "miss", warmedBy: "none", fgMs: expect.any(Number), empty: true } },
  ]));
  expect(JSON.stringify(rows("chat.open"))).not.toContain("200000002");
});

it("capture off (__perfLogNoIngest): span observers emit nothing", async () => {
  vi.mocked(perfIngestOff).mockReturnValue(true);
  try {
    chatOpenStart(UP.id, 200000001);
    renderWithProviders(thread({ accountId: UP.id, fanId: 200000001, messages: [msg({ id: 1, text: "a hi", fromUser: { id: 200000001 } })], fetchSettled: true }));
    renderHook(() => useVisibleWait(["c1"]));
    await frames();
    expect(vi.mocked(perfLog).mock.calls).toEqual([]);
  } finally {
    vi.mocked(perfIngestOff).mockReturnValue(false);
  }
});

it("a cached one-message thread settles chat.open after a paint, not in the commit", async () => {
  chatOpenStart(DOWN.id, 200000002);
  renderWithProviders(thread({ messages: [msg({ id: 2, text: "cached hi", fromUser: { id: 200000002 } })], hasRealHistory: true }));
  expect(screen.getByText("cached hi")).toBeInTheDocument();
  expect(terminal()).toEqual([]);
  await waitFor(() => expect(terminal().map((r) => [r.phase, r.meta?.empty])).toEqual([["done", false]]));
});

it("a seeded list preview alone does not settle chat.open: done waits for OF's page", async () => {
  chatOpenStart(DOWN.id, 200000002);
  const preview = msg({ id: 7, text: "preview hi", fromUser: { id: 200000002 } });
  const view = renderWithProviders(thread({ messages: [preview] }));
  expect(screen.getByText("preview hi")).toBeInTheDocument();
  await frames();
  await frames();
  expect(terminal()).toEqual([]);
  view.rerender(thread({ messages: [msg({ id: 6, text: "of hi", fromUser: { id: 200000002 } }), preview], fetchSettled: true }));
  await waitFor(() => expect(terminal().map((r) => [r.phase, r.meta?.empty])).toEqual([["done", false]]));
});

it("a grey wait over 60 s stores its checkpoint while the Creator set keeps changing", async () => {
  vi.useFakeTimers();
  try {
    const view = renderHook(({ ids }) => useVisibleWait(ids), { initialProps: { ids: ["c1"] } });
    for (let t = 0; t < 22; t++) {
      await act(async () => { await vi.advanceTimersByTimeAsync(3_000); });
      view.rerender({ ids: t % 2 ? ["c1"] : ["c1", "c2"] });
    }
    const waits = rows("wait.inbox.grey").filter((r) => r.phase === "waiting");
    expect(waits.map((r) => [r.meta?.accountId, r.meta?.fgMs])).toEqual([["c1", 60_000]]);
  } finally {
    vi.useRealTimers();
  }
});

function GreyProbe({ ids, lost }: { ids: string[] | null; lost?: string[] }) {
  useVisibleWait(ids, lost);
  return null;
}

it("hidden time excluded: a grey wait's fgMs leaves out the time the fg clock stood still", async () => {
  let fg = 1_000;
  vi.mocked(perfFgNow).mockImplementation(() => fg);
  vi.useFakeTimers();
  try {
    const view = render(<GreyProbe ids={["c1"]} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    fg += 250;
    view.rerender(<GreyProbe ids={[]} />);
    expect(rows("wait.inbox.grey").map((r) => [r.phase, r.meta])).toEqual([
      ["start", { accountId: "c1" }], ["done", { accountId: "c1", fgMs: 250 }],
    ]);
  } finally {
    vi.useRealTimers();
  }
});

it("a Creator dropped from grey because its Cell went down ends in error, not done", () => {
  const view = render(<GreyProbe ids={["c1"]} />);
  view.rerender(<GreyProbe ids={[]} lost={["c1"]} />);
  expect(rows("wait.inbox.grey").map((r) => [r.phase, r.meta?.errName])).toEqual([["start", undefined], ["error", "timeout"]]);
});

it("an inbox hidden behind a phone thread abandons its grey waits and restarts them when shown", () => {
  const view = render(<GreyProbe ids={["c1"]} />);
  view.rerender(<GreyProbe ids={null} />);
  view.rerender(<GreyProbe ids={["c1"]} />);
  expect(rows("wait.inbox.grey").map((r) => [r.phase, r.meta?.errName])).toEqual([
    ["start", undefined], ["error", "aborted"], ["start", undefined],
  ]);
});

it("a replacing inbox keeps a still-grey Creator's span; it ends once when the Creator clears", () => {
  const view = render(<GreyProbe key="phone" ids={["c1"]} />);
  view.rerender(<GreyProbe key="desktop" ids={["c1"]} />);
  expect(rows("wait.inbox.grey").map((r) => r.phase)).toEqual(["start"]);
  view.rerender(<GreyProbe key="desktop" ids={[]} />);
  expect(rows("wait.inbox.grey").map((r) => r.phase)).toEqual(["start", "done"]);
});

it.each([
  ["live", {}, false, { grey: ["a"], loading: ["b"], lost: [], cellDown: [] }],
  ["session dead", { session_dead_at: "2026-12-09T00:00:00Z" }, false, { grey: [], loading: ["b"], lost: ["a"], cellDown: [] }],
  ["Cell down", {}, true, { grey: [], loading: ["b"], lost: ["a"], cellDown: ["a"] }],
] as const)("splitWaits: a %s Creator leaving grey lands in lost", (_n, extra, cellDown, want) => {
  const accounts = new Map([["a", { platform: "onlyfans", ...extra }], ["b", { platform: "onlyfans" }]]);
  expect(splitWaits(["a"], ["b"], accounts, new Set(cellDown ? ["onlyfans:a"] : []))).toEqual(want);
});

it.each([
  ["visible list settles it once that Creator's rows paint", false, [["start", undefined], ["done", undefined]]],
  ["hidden list (phone, thread open) aborts it instead", true, [["start", undefined], ["error", "aborted"]]],
])("model.switch: %s", async (_n, hidden, want) => {
  scope = { kind: "model", accountId: UP.id };
  routeRelay("/api/of/v2/chats?", () => ({ list: [chat(UP.id, 200000001, "Fan On Up")], hasMore: false }));
  modelSwitchStart(UP.id);
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} hidden={hidden} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
  await waitFor(() => expect(rows("model.switch").map((r) => [r.phase, r.meta?.errName])).toEqual(want));
  await frames();
  expect(rows("model.switch")).toHaveLength(2);
});

it("model.switch: All Models aborts the held switch; clicking the Creator again starts a new one", async () => {
  scope = { kind: "model", accountId: UP.id };
  routeRelay("/api/of/v2/chats?", () => new Promise(() => {}));
  modelSwitchStart(UP.id);
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const view = renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
  await frames();
  expect(rows("model.switch").map((r) => r.phase)).toEqual(["start"]);
  scope = { kind: "all" };
  view.rerender(<FanList selected={null} onSelect={vi.fn()} />);
  await waitFor(() => expect(rows("model.switch").map((r) => [r.phase, r.meta?.errName])).toEqual([["start", undefined], ["error", "aborted"]]));
  scope = { kind: "model", accountId: UP.id };
  act(() => modelSwitchStart(UP.id));
  view.rerender(<FanList selected={null} onSelect={vi.fn()} />);
  await frames();
  const starts = rows("model.switch").filter((r) => r.phase === "start");
  expect(starts).toHaveLength(2);
  expect(starts[1].opId).not.toBe(starts[0].opId);
  expect(rows("model.switch").map((r) => r.phase)).toEqual(["start", "error", "start"]);
});

it("model.switch: a failed Creator list with no rows ends it in error with a bounded code", async () => {
  scope = { kind: "model", accountId: UP.id };
  routeRelay("/api/of/v2/chats?", () => Promise.reject(new TypeError("Failed to fetch")));
  modelSwitchStart(UP.id);
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await waitFor(() => expect(rows("model.switch").map((r) => [r.phase, r.meta?.errName])).toEqual([["start", undefined], ["error", "network"]]), { timeout: 4_000 });
});

it("model.switch: accepts an explicit click fg timestamp for fgMs measurement", async () => {
  scope = { kind: "model", accountId: UP.id };
  routeRelay("/api/of/v2/chats?", () => ({ list: [chat(UP.id, 200000001, "Fan On Up")], hasMore: false }));
  modelSwitchStart(UP.id, Math.max(0, perfFgNow() - 250));
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
  await waitFor(() => expect(rows("model.switch").map((r) => r.phase)).toEqual(["start", "done"]));
  expect(Number(rows("model.switch")[1].meta?.fgMs)).toBeGreaterThanOrEqual(200);
});

it("NIZ count guard: unread badge age updates re-render only the Unread chip, not FanList", async () => {
  scope = { kind: "model", accountId: UP.id };
  routeRelay("/api/of/v2/chats?", () => ({ list: [chat(UP.id, 200000001, "Fan On Up")], hasMore: false }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  let fanListRenders = 0;
  renderWithProviders(
    <FanList selected={null} onSelect={vi.fn()} actions={() => { fanListRenders += 1; return null; }} />,
    qc,
  );
  await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
  const now = Date.now();
  const staleAt = now - 4 * 60_000 - 30_000;
  act(() => {
    dispatchCreatorFreshness(qc, "u1", {
      type: "seeded",
      rows: [{
        id: UP.id,
        freshness: {
          account_id: UP.id, boot: 1, seq: 1, now, at: staleAt, cycle_s: 60, live: "up", live_since: 0,
          values: { unread_total: { n: 2, at: staleAt } },
        },
      }],
      receivedAt: now,
    });
  });
  await screen.findByText("as of 4 min");
  await frames();
  const settled = fanListRenders;

  const freshNow = Date.now();
  act(() => {
    dispatchCreatorFreshness(qc, "u1", {
      type: "refreshed",
      body: {
        account_id: UP.id, boot: 1, seq: 2, now: freshNow, at: freshNow, cycle_s: 60, live: "up", live_since: 0,
        values: { unread_total: { n: 2, at: freshNow } },
      },
      receivedAt: freshNow,
    });
  });
  await waitFor(() => expect(screen.queryByText("as of 4 min")).toBeNull());
  await frames();
  expect(fanListRenders).toBe(settled);
});
