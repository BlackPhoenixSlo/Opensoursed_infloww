import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, renderHook, screen, waitFor, within } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

import type { Scope } from "@/contexts/ScopeContext";
import { RelayError, type AccountMeta, type OFChatItem } from "@/lib/relay";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { FOLLOW_UP_MS } from "@/lib/cellInbox";
import { CELL_QUIET_MS } from "@/lib/cellUpdating";
import { forgetCellMap, setStreamGrey, useInboxCellStatus, setCellQuietMsForTests } from "@/lib/cellMap";
import { renderWithProviders } from "@/test-utils";
import { observerStub, relayGet, resetComposerHarness, routeRelay } from "./composerTestHarness";
import { FanList } from "./FanList";

beforeEach(() => setCellQuietMsForTests(0));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/lib/perfLog");
vi.mock("@/lib/events", async () => (await import("./composerTestHarness")).mockEventsModule());
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));
vi.mock("@/hooks/useHeldFor", () => ({ useHeldFor: (active: boolean) => active }));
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
let s03Down = true;
let downFails = false;
let downDeadAt: string | null = null;
let s03DelayMs = 0;
let downLate = false;
let heldUnread = false;
let upEmpty = false;
let downEmpty = false;
let scope: Scope;
let meta: HTMLMetaElement;

function everShown(re: RegExp) {
  let hit = false;
  const check = () => { hit ||= re.test(document.body.textContent ?? ""); };
  const mo = new MutationObserver(check);
  mo.observe(document.body, { subtree: true, childList: true, characterData: true });
  return () => { check(); mo.disconnect(); return hit; };
}

const livez = (ready: (cell: string) => boolean) => vi.fn(async (url: string) => {
  const cell = new URL(url, "http://x").searchParams.get("cell") ?? "";
  return Response.json({ cell, ready: ready(cell) });
});

beforeEach(() => {
  resetComposerHarness();
  vi.stubGlobal("IntersectionObserver", observerStub);
  Element.prototype.scrollIntoView = vi.fn();
  meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  s03Down = true;
  vi.stubGlobal("fetch", livez((cell) => cell !== "s03" || !s03Down));
  downFails = false;
  downDeadAt = null;
  s03DelayMs = 0;
  downLate = false;
  heldUnread = false;
  upEmpty = false;
  downEmpty = false;
  scope = { kind: "all" };
  const late = <T,>(ctx: { cellId?: string | null } | undefined, reply: () => T) => ctx?.cellId === "s03" && s03DelayMs
    ? new Promise<T>((resolve) => setTimeout(() => resolve(reply()), s03DelayMs)) : reply();
  const down = (ctx?: { cellId?: string | null }) => ctx?.cellId === "s03" && s03Down;
  routeRelay("/auth/cells", () => MAP);
  routeRelay("/admin/accounts", (_p, ctx) => down(ctx) ? Promise.reject(new RelayError(502, null, "HTTP 502"))
    : late(ctx, () => ({ accounts: [ctx?.cellId === "s03" ? { ...DOWN, session_dead_at: downDeadAt } : UP], active_account_id: null })));
  routeRelay("/admin/screens/inbox", (path, ctx) => {
    if (down(ctx)) return Promise.reject(new RelayError(502, null, "HTTP 502"));
    const ids = new URLSearchParams(path.split("?")[1]).get("accounts")!.split(",");
    const answers = ids.map((id) => {
      if (downFails && id === DOWN.id) return { accountId: id, read: "chats", status: 502, detail: "Wrong user." };
      if (downLate && id === DOWN.id) return { accountId: id, read: "chats", status: 504, detail: { upstream_status: "bundle_deadline" } };
      if ((upEmpty && id === UP.id) || (downEmpty && id === DOWN.id)) return { accountId: id, read: "chats", body: { list: [], hasMore: false } };
      const row = id === UP.id ? chat(id, 200000001, "Fan On Up") : chat(id, 200000002, "Fan On Down");
      return { accountId: id, read: "chats", refreshing: heldUnread && id === DOWN.id,
        body: { list: [heldUnread ? { ...row, hasUnread: true, unreadMessagesCount: 1 } : row], hasMore: false } };
    });
    return late(ctx, () => ({ answers }));
  });
  routeRelay("/admin/chats/recent", (_p, ctx) => down(ctx) ? Promise.reject(new RelayError(502, null, "HTTP 502")) : late(ctx, () => ({ list: [] })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); forgetCellMap(); meta.remove(); resetCellFlagForTests(); });

it("All inbox (GET /admin/screens/inbox, GET /admin/chats/recent) with Cell s03 down: its Creator shows 'Cell down', Retry brings it back", async () => {
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  const note = await screen.findByText("Cell s03: Cell down", undefined, { timeout: 4_000 });
  const box = note.closest("[data-cells-down]") as HTMLElement;
  expect(box).toHaveAttribute("data-cells-down", "s03");
  expect(box.querySelector(`[data-cell-down="${DOWN.id}"]`)).toHaveTextContent(`${DOWN.id} · updating, sends wait`);
  expect(screen.queryByText(/Not loaded right now/)).toBeNull();
  await screen.findByText("Fan On Up");
  s03Down = false;
  await act(async () => { fireEvent.click(within(box).getByRole("button", { name: "Retry" })); });
  await waitFor(() => expect(screen.queryByText("Cell s03: Cell down")).toBeNull());
  await screen.findByText("Fan On Down", undefined, { timeout: 4_000 });
}, 15_000);

it("All inbox: a Creator whose Cell goes down keeps its cached rows in full colour (chip, not grey)", async () => {
  s03Down = false;
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, qc);
  const row = () => screen.getByText("Fan On Down").closest("[data-stale]");
  await screen.findByText("Fan On Down", undefined, { timeout: 4_000 });
  s03Down = true;
  await act(async () => { await qc.invalidateQueries(); });
  await screen.findByText("Cell s03: Cell down", undefined, { timeout: 4_000 });
  expect(screen.getByText("Fan On Down")).toBeInTheDocument();
  expect(row()).toBeNull();
  expect(screen.getByText("Fan On Up").closest("[data-stale]")).toBeNull();
}, 15_000);

it("All inbox: a Cell's stream reconnecting keeps answered rows in full colour with a quiet hint", async () => {
  s03Down = false;
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Down", undefined, { timeout: 4_000 });
  act(() => setStreamGrey(new Set([DOWN.id])));
  expect(await screen.findByText("Live updates reconnecting: Nova Down.")).toBeInTheDocument();
  expect(screen.getByText("Fan On Down").closest("[data-stale]")).toBeNull();
  expect(screen.queryByText(/Not loaded right now/)).toBeNull();
  act(() => setStreamGrey(new Set()));
  await waitFor(() => expect(screen.queryByText(/Live updates reconnecting/)).toBeNull());
}, 15_000);

it("warms a fresh Creator thread after skipping its held All inbox row", async () => {
  s03Down = false;
  heldUnread = true;
  const messages = (fan: number) => `/api/of/v2/chats/${fan}/messages?limit=30&order=desc&peek=1`;
  routeRelay("/api/of/v2/chats/", () => ({ list: [] }));
  routeRelay("/api/of/v2/chats?", () => ({
    list: [{ ...chat(DOWN.id, 200000002, "Fresh Creator Fan"), hasUnread: true, unreadMessagesCount: 1 }],
    hasMore: false,
  }));
  const view = <FanList selected={null} onSelect={vi.fn()} />;
  const { rerender } = renderWithProviders(view, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Down");
  await waitFor(() => expect(relayGet.mock.calls.some(([path]) => path === messages(200000001))).toBe(true));
  await act(async () => { await Promise.resolve(); });
  expect(relayGet.mock.calls.some(([path]) => path === messages(200000002))).toBe(false);
  scope = { kind: "model", accountId: DOWN.id };
  rerender(<FanList selected={null} onSelect={vi.fn()} />);
  await screen.findByText("Fresh Creator Fan");
  await waitFor(() => expect(relayGet.mock.calls.some(([path]) => path === messages(200000002))).toBe(true));
});

it("one Creator's view (GET /api/of/v2/chats) behind a Cell's edge 502: the 'updating, sends wait' chip, never a raw 'HTTP 502'", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const probe = livez(() => false);
    vi.stubGlobal("fetch", probe);
    routeRelay("/api/of/v2/chats?", () => Promise.reject(new RelayError(502, "", "HTTP 502")));
    scope = { kind: "model", accountId: DOWN.id };
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    const box = await screen.findByText("Cell s03: Cell down", undefined, { timeout: 4_000 });
    expect(box.closest("[data-cells-down]")!.querySelector(`[data-cell-down="${DOWN.id}"]`)).toHaveTextContent("updating, sends wait");
    await act(async () => { await vi.advanceTimersByTimeAsync(2_500); });
    expect(probe.mock.calls.map(([u]) => u)).toContain("/livez?cell=s03");
    expect(screen.queryByText(/HTTP 502|Couldn't refresh/)).toBeNull();
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it.each([
  ["live", null, true],
  ["dead (already shown Disconnected)", "2026-12-02T21:14:18Z", false],
])("All inbox: a %s Creator whose chats failed is listed as 'Not loaded right now': %s", async (_n, deadAt, listed) => {
  s03Down = false;
  downFails = true;
  downDeadAt = deadAt;
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
  if (listed) expect(await screen.findByText(/Not loaded right now: Nova Down\./, undefined, { timeout: 4_000 })).toBeInTheDocument();
  else {
    const grey = renderHook(() => useInboxCellStatus(undefined).grey);
    await waitFor(() => expect(grey.result.current.has(DOWN.id)).toBe(true));
    expect(screen.queryByText(/Not loaded right now/)).toBeNull();
  }
}, 15_000);

it("All inbox: a Cell slower than the 1 s roster wait is 'Still loading', never 'Not loaded', then its chats paint", async () => {
  s03Down = false;
  s03DelayMs = 2_000;
  const orange = everShown(/Not loaded right now/);
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  expect(await screen.findByText(`Still loading: ${DOWN.id}…`, undefined, { timeout: 1_900 })).toBeInTheDocument();
  await screen.findByText("Fan On Down", undefined, { timeout: 6_000 });
  await waitFor(() => expect(screen.queryByText(/Still loading/)).toBeNull());
  expect(orange()).toBe(false);
}, 15_000);

it.each([
  ["502 without upstream", () => Promise.reject(new RelayError(502, null, "HTTP 502"))],
  ["network error", () => Promise.reject(new TypeError("Failed to fetch"))],
  ["read timeout", () => Promise.reject(new DOMException("signal timed out", "TimeoutError"))],
  ["hang past the Cell paint deadline", () => new Promise(() => {})],
] as const)("All inbox Unread (GET /api/of/v2/chats?filter=unread): every Cell's read fails (%s), then answers 200 with 0 rows: 'Not loaded' clears with no user action", async (_n, fail) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const timeout = vi.spyOn(AbortSignal, "timeout").mockImplementation((ms) => {
    const c = new AbortController();
    setTimeout(() => c.abort(new DOMException("signal timed out", "TimeoutError")), ms);
    return c.signal;
  });
  try {
    s03Down = false;
    let failing = false;
    vi.stubGlobal("fetch", livez(() => !failing));
    routeRelay("/api/of/v2/chats?", () => failing ? fail() : { list: [], hasMore: false });
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    failing = true;
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Unread/ })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(4_000); });
    expect(screen.queryAllByText(/Not loaded right now|Cell down/).length).toBeGreaterThan(0);
    failing = false;
    const orange = everShown(/Not loaded right now/);
    await act(async () => { await vi.advanceTimersByTimeAsync(11_000); });
    await waitFor(() => expect(screen.queryAllByText(/Not loaded right now|Cell down/)).toEqual([]));
    expect(orange()).toBe(false);
    expect(screen.getByText(/No conversations found/)).toBeInTheDocument();
  } finally {
    timeout.mockRestore();
    vi.useRealTimers();
  }
}, 20_000);

it("All inbox Unread: a Cell that stays down is probed via /livez?cell= with backoff (2 s growing to 10 s), its chats not re-read", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    s03Down = false;
    const probe = livez(() => false);
    vi.stubGlobal("fetch", probe);
    routeRelay("/api/of/v2/chats?", () => Promise.reject(new RelayError(502, null, "HTTP 502")));
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Unread/ })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    const calls = (part: string) => relayGet.mock.calls.filter(([p]) => p.includes(part)).length;
    const probes = (cell: string) => probe.mock.calls.filter(([u]) => u === `/livez?cell=${cell}`).length;
    expect(calls("filter=unread")).toBe(2);
    expect(probes("s02")).toBe(7);
    expect(probes("s03")).toBe(7);
    expect(screen.getByText("Cell s02, Cell s03: Cell down")).toBeInTheDocument();
    expect(screen.queryByText(/No conversations found/)).toBeNull();
  } finally {
    vi.useRealTimers();
  }
}, 20_000);

it("All inbox Unread: every Creator's read answered by its Cell with a 502 (proxy unreachable) stays 'Not loaded', never 'Cell down'", async () => {
  s03Down = false;
  routeRelay("/api/of/v2/chats?", () => Promise.reject(new RelayError(502, { detail: { upstream_status: "proxy_unreachable" } }, "HTTP 502")));
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Unread/ })); });
  expect(await screen.findByText(/Not loaded right now: Nova Down, Nova Up\./)).toBeInTheDocument();
  expect(screen.queryByText(/Cell down/)).toBeNull();
  expect(screen.queryByText(/No conversations found/)).toBeNull();
});

it("All inbox: 0 rows while a Creator is 'Still loading' shows the loading line, never 'No conversations found'", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    s03Down = false;
    downLate = true;
    upEmpty = true;
    const empty = everShown(/No conversations found/);
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    expect(await screen.findByText(/Still loading: Nova Down/, undefined, { timeout: 4_000 })).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000); });
    expect(screen.getByText(/Still loading: Nova Down/)).toBeInTheDocument();
    expect(empty()).toBe(false);
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it("All inbox: switching to Unread while a Creator is 'Still loading' on All never flashes 'Not loaded'", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    s03Down = false;
    downLate = true;
    routeRelay("/api/of/v2/chats?", () => new Promise((resolve) => setTimeout(() => resolve({ list: [], hasMore: false }), 1_000)));
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    expect(await screen.findByText(/Still loading: Nova Down/)).toBeInTheDocument();
    const orange = everShown(/Not loaded right now/);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: /^Unread/ })); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1_500); });
    expect(await screen.findByText(/No conversations found/)).toBeInTheDocument();
    expect(orange()).toBe(false);
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it("All inbox: chats past the bundle deadline are 'Still loading' while follow-ups are due, 'Not loaded' once they run out", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    s03Down = false;
    downLate = true;
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    expect(await screen.findByText(/Still loading: Nova Down/)).toBeInTheDocument();
    expect(screen.queryByText(/Not loaded right now/)).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(31_000); });
    expect(screen.getByText(/Still loading: Nova Down/)).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(FOLLOW_UP_MS.reduce<number>((a, b) => a + b, 0) - 30_000); });
    expect(await screen.findByText(/Not loaded right now: Nova Down\./)).toBeInTheDocument();
    expect(screen.queryByText(/Still loading/)).toBeNull();
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it.each([
  ["Cell s03 down, the reachable Creator settled with 0 rows", false, true, null],
  ["every Cell reachable, every Creator settled with 0 rows", true, false, null],
  ["a dead Creator's read failed, the live one settled with 0 rows", true, false, "2026-12-02T21:14:18Z"],
])("All inbox with 0 rows: %s → 'No conversations found' shown: %s", async (_n, shown, s03, deadAt) => {
  s03Down = s03;
  downFails = !!deadAt;
  downDeadAt = deadAt;
  upEmpty = true;
  downEmpty = true;
  const empty = everShown(/No conversations found/);
  renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  if (shown) expect(await screen.findByText(/No conversations found/, undefined, { timeout: 4_000 })).toBeInTheDocument();
  else {
    expect(await screen.findByText("Cell s03: Cell down", undefined, { timeout: 4_000 })).toBeInTheDocument();
    await act(async () => { await new Promise((r) => setTimeout(r, 300)); });
    expect(empty()).toBe(false);
  }
}, 15_000);

it("All inbox during the 37 s quiet window: no 'Not loaded', no grey row, no Cell chip until 37 s", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  setCellQuietMsForTests(CELL_QUIET_MS);
  try {
    s03Down = true;
    vi.stubGlobal("fetch", livez((cell) => cell !== "s03"));
    const orange = everShown(/Not loaded right now/);
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await screen.findByText("Fan On Up", undefined, { timeout: 4_000 });
    await act(async () => { await vi.advanceTimersByTimeAsync(CELL_QUIET_MS - 1_000); });
    expect(orange()).toBe(false);
    expect(screen.queryByText(/Not loaded right now|Cell down/)).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(1_100); });
    expect(await screen.findByText("Cell s03: Cell down", undefined, { timeout: 4_000 })).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
}, 15_000);

it("single Creator view during the 37 s quiet window: suppresses raw HTTP 502 and hides Cell chip until 37 s", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  setCellQuietMsForTests(CELL_QUIET_MS);
  try {
    vi.stubGlobal("fetch", livez(() => false));
    routeRelay("/api/of/v2/chats?", () => Promise.reject(new RelayError(502, "", "HTTP 502")));
    scope = { kind: "model", accountId: DOWN.id };
    renderWithProviders(<FanList selected={null} onSelect={vi.fn()} />, new QueryClient({ defaultOptions: { queries: { retry: false } } }));
    await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
    expect(screen.queryByText(/HTTP 502|Couldn't refresh|Cell down/)).toBeNull();
    await act(async () => { await vi.advanceTimersByTimeAsync(CELL_QUIET_MS - 4_000); });
    expect(await screen.findByText("Cell s03: Cell down", undefined, { timeout: 4_000 })).toBeInTheDocument();
    expect(screen.queryByText(/HTTP 502|Couldn't refresh/)).toBeNull();
  } finally {
    vi.useRealTimers();
  }
}, 15_000);
