import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

import type { Scope } from "@/contexts/ScopeContext";
import type { AccountMeta, OFChatItem } from "@/lib/relay";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { perfFgNow, perfIngestOff, perfLog, perfOpId } from "@/lib/perfLog";
import { chatOpenStart, resetVisibleWaitForTests, useVisibleWait } from "@/hooks/useVisibleWait";
import { renderWithProviders } from "@/test-utils";
import { observerStub, relayGet, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { FanList, splitWaits } from "./FanList";
import { FanListEmpty } from "./FanListStates";
import { MessageList } from "./MessageList";
import { baseProps, msg } from "./messageListTestHarness";

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/lib/perfLog");
vi.mock("@/lib/events", async () => (await import("./composerTestHarness")).mockEventsModule());
const deferral = vi.hoisted(() => ({ ready: true }));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => deferral.ready }));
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
  deferral.ready = true;
  scope = { kind: "all" };
  routeRelay("/auth/cells", () => MAP);
  const late = <T,>(ctx: { cellId?: string | null } | undefined, reply: () => T) => ctx?.cellId === "s03" && s03DelayMs
    ? new Promise<T>((resolve) => setTimeout(() => resolve(reply()), s03DelayMs)) : reply();
  routeRelay("/admin/accounts", (_p, ctx) => late(ctx, () => ({ accounts: [ctx?.cellId === "s03" ? DOWN : UP], active_account_id: null })));
  routeRelay("/admin/screens/inbox", (path, ctx) => {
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
  routeRelay("/admin/chats/recent", () => ({ list: [] }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); forgetCellMap(); meta.remove(); resetCellFlagForTests(); });

it.each([
  ["loading", () => { downLate = true; }, /Still loading: Nova Down/],
  ["grey", () => { downFails = true; }, /Not loaded right now: Nova Down\./],
])("%s Creator + 0 rows: no empty text and no falseEmpty", async (_n, setup, banner) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    setup();
    upEmpty = true;
    const empty = everShown(/No conversations found/);
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    expect(await screen.findByText(banner, undefined, { timeout: 4_000 })).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(empty()).toBe(false);
    expect(rows("wait.inbox.grey").filter((r) => r.phase === "start").map((r) => r.meta)).toEqual([{ accountId: DOWN.id }]);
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

it("spend chips wait for the deferred mount: no /spend-batch while the first rows land", async () => {
  deferral.ready = false;
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
  await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
  expect(relayGet.mock.calls.filter(([p]) => String(p).includes("/spend-batch"))).toEqual([]);
});

it("grey cleared: the Creator's span ends with its foreground time", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    s03DelayMs = 2_000;
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    expect(await screen.findByText(`Still loading: ${DOWN.id}…`, undefined, { timeout: 1_900 })).toBeInTheDocument();
    const start = rows("wait.inbox.grey").find((r) => r.phase === "start");
    expect(start?.meta).toEqual({ accountId: DOWN.id });
    await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
    await screen.findByText("Fan On Down", undefined, { timeout: 6_000 });
    await waitFor(() => expect(rows("wait.inbox.grey").filter((r) => r.phase === "done").map((r) => r.opId)).toEqual([start!.opId]));
    const done = rows("wait.inbox.grey").find((r) => r.phase === "done")!;
    expect(done.meta).toEqual({ accountId: DOWN.id, fgMs: expect.any(Number) });
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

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
  expect([first.meta, second.meta]).toEqual([{ accountId: UP.id, start: "click" }, { accountId: DOWN.id, start: "click" }]);
  const view = renderWithProviders(thread({ isLoading: true }));
  await frames();
  view.rerender(thread({}));
  await frames();
  expect(terminal()).toEqual([
    { opId: first.opId, phase: "error", meta: { accountId: UP.id, start: "click", fgMs: expect.any(Number), errName: "aborted" } },
  ]);
  view.rerender(thread({ fetchSettled: true }));
  await screen.findByText("No messages yet");
  await waitFor(() => expect(terminal()).toEqual([
    { opId: first.opId, phase: "error", meta: { accountId: UP.id, start: "click", fgMs: expect.any(Number), errName: "aborted" } },
    { opId: second.opId, phase: "done", meta: { accountId: DOWN.id, start: "click", fgMs: expect.any(Number), empty: true } },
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
