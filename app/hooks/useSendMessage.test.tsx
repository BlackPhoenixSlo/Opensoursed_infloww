import { sendKey, withRetainedOp } from "@/lib/opId";
import { fanSentKey } from "@/hooks/useSavedReplies";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { act, cleanup, render as renderUi, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { dehydrate, hydrate, QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { learnSendOrder, scriptSendBlock, useSendInflight, useSendMessage } from "@/hooks/useSendMessage";
import { rosterCountsKey, resetRosterCountsModuleState } from "@/hooks/useRosterCounts";
import { relay, RelayError, sendTransportOutcome, type OFChatItem, type RelayContext, type OFMessage, type VaultMedia } from "@/lib/relay";
import { failMsg, insertOutboundEcho } from "@/lib/threadCache";
import { BubbleStatusRow } from "@/components/chat/BubbleMeta";
import { clearSendStash, sendStash } from "@/lib/sendStash";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { chatDraftKey } from "@/lib/chatDrafts";
import { runIdentityResets } from "@/lib/identityReset";
import { setPerfIdentity } from "@/lib/perfIdentity";
import { staleGuards } from "@/lib/staleTab";
import { noteSendInput } from "@/lib/sendPerf";
import { relayNow, setRelayOffset } from "@/lib/ageClock";
import { UNCERTAIN_REASON } from "@/lib/sendFailure";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import { snapshotOptions } from "@/lib/persistPolicy";
import { previewText } from "@/components/chat/fanRowPreview";
import { cellQuietLeftMs, cellQuietWait, noteAccountRead } from "@/lib/cellMap";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/relay")>(),
  relay: { get: vi.fn(), uploadFile: vi.fn(), post: vi.fn(() => Promise.resolve({ id: 999, media: [] })) },
}));
vi.mock("@/lib/cellMap", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/cellMap")>()),
  cellQuietLeftMs: vi.fn(() => 0),
  cellQuietWait: vi.fn(() => Promise.resolve()),
  noteAccountRead: vi.fn(),
}));

vi.mock("@/lib/events", () => ({
  eventBus: { isConnected: () => false, onStateChange: () => () => {} },
}));
it.each([
  ["bare 502", 502, "Bad Gateway", "updating"],
  ["bare 503", 503, "Unavailable", "updating"],
  ["bare 500", 500, "Internal Server Error", "uncertain"],
  ["bare 599", 599, "Unknown Server Error", "uncertain"],
  ["JSON 503 without a refusal code", 503, { detail: "Unavailable" }, "uncertain"],
  ["JSON 500 without a refusal code", 500, { detail: "Error" }, "uncertain"],
  ["relay timeout", 504, { detail: { upstream_status: "timeout" } }, "uncertain"],
  ["relay network error", 502, { detail: { upstream_status: "network" } }, "uncertain"],
  ["proxy unreachable", 502, { detail: { upstream_status: "proxy_unreachable" } }, null],
  ["send budget spent", 502, { detail: { upstream_status: "send_budget_spent" } }, null],
  ["signed pool busy", 503, { detail: { upstream_status: "signed_pool_busy" } }, null],
  ["session retired", 503, { detail: { upstream_status: "session_retired" } }, null],
  ["writes paused", 503, { detail: { error: "writes_paused" } }, null],
  ["send window expired", 504, { detail: { upstream_status: "send_window_expired" } }, null],
  ["upstream numeric error", 502, { detail: { upstream_status: 500 } }, null],
  ["upstream 429", 502, { detail: { upstream_status: 429 } }, null],
  ["HTTP 429", 429, "Too Many Requests", null],
  ["HTTP 403", 403, { detail: "Forbidden" }, null],
  ["Fanvue grant expired", 502, { detail: { error: "reauth_required", message: "Reconnect Fanvue" } }, null],
  ["Fanvue app not configured", 503, { detail: { error: "fanvue_app_not_configured", message: "x" } }, null],
])("classifies send transport for %s", (_label, status, body, want) => {
  expect(sendTransportOutcome(new RelayError(status, body))).toBe(want);
});

it.each([new TypeError("Failed to fetch"), new Error("Message send returned no receipt")])(
  "classifies %s as uncertain",
  (error) => expect(sendTransportOutcome(error)).toBe("uncertain"),
);

const perf = vi.hoisted(() => ({
  n: 0,
  throwOn: null as string | null,
  events: [] as Array<{ opId: string; kind: string; phase: string; meta?: Record<string, unknown> }>,
}));
vi.mock("@/lib/perfLog", () => {
  const push = (opId: string, kind: string, phase: string, meta?: Record<string, unknown>) => {
    if (perf.throwOn === phase) throw new Error(`perf ${phase} broke`);
    perf.events.push({ opId, kind, phase, meta });
  };
  return {
    nowMs: () => Date.now(),
    perfOpId: (scope: string) => `${scope}:${++perf.n}`,
    perfLog: push,
    perfDelivered: (opId: string, kind: string, meta?: Record<string, unknown>) => push(opId, kind, "delivered", meta),
    perfError: (opId: string, kind: string, meta?: Record<string, unknown>) => push(opId, kind, "error", meta),
    perfIngestOff: () => true,
  };
});
vi.mock("@/contexts/EmployeeContext", () => ({
  useEmployee: () => ({ current: null }),
}));

const ACCT = "acct1";
const FAN = 42;
const OTHER = 7;

function chatRow(fanId: number): OFChatItem {
  return {
    withUser: { id: fanId, name: `fan${fanId}` },
    __accountId: ACCT,
    hasUnread: true,
    unreadMessagesCount: 1,
    lastMessage: {
      id: 1,
      text: "old",
      fromUser: { id: fanId },
      createdAt: "2026-06-04T00:00:00.000Z",
    },
  };
}

type Page = { rows: OFChatItem[]; hasMore: boolean };
type Infinite = { pages: Page[]; pageParams: unknown[] };
const infinite = (rows: OFChatItem[]): Infinite => ({
  pages: [{ rows, hasMore: false }],
  pageParams: [undefined],
});

const KEY_UNFILTERED = ["chats", "all", ACCT, null, null, null, 30] as const;
const KEY_FILTERED_PRESENT = ["chats", "all", ACCT, "unread", null, null, 30] as const;
const KEY_FILTERED_ABSENT = ["chats", "all", ACCT, "ppv", null, null, 30] as const;

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

type Handle = Parameters<typeof useSendMessage>[0]["hookHandle"];
function stubHandle(): Handle {
  return {
    appendLocal: vi.fn(),
    reconcileLocal: vi.fn(),
    failLocal: vi.fn(),
    dropLocal: vi.fn(),
  } as unknown as Handle;
}

const rowIds = (inf: Infinite | undefined) =>
  (inf?.pages[0].rows ?? []).map((r) => r.withUser.id);

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  learnSendOrder(ACCT, true);
});
afterEach(() => { cleanup(); vi.clearAllMocks(); perf.events.length = 0; perf.throwOn = null; });

const chatPosts = () => vi.mocked(relay.post).mock.calls.filter(([p]) => String(p).endsWith("/messages"));

it.each([false, true])("fires a same-fan POST before the first answers, ordered after it (first rejects: %s)", async (rejects) => {
  let finish!: () => void;
  vi.mocked(relay.post).mockImplementationOnce(() => new Promise((resolve, reject) => {
    finish = () => rejects ? reject(new TypeError("Failed to fetch")) : resolve({ id: 998, media: [] });
  }));
  const hookHandle = stubHandle();
  const { result } = renderHook(() => ({
    first: useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle }),
    second: useSendMessage({ accountId: ACCT, fanId: String(FAN), hookHandle }),
  }), { wrapper });
  await act(async () => {
    void result.current.first.send({ text: "first" });
    void result.current.second.send({ text: "second" });
  });
  const [[, one, first], [, two, second]] = chatPosts();
  expect([one, two]).toEqual([expect.objectContaining({ text: "first" }), expect.objectContaining({ text: "second" })]);
  expect(first?.afterOp).toBeUndefined();
  expect(second?.afterOp).toBe(first?.opId);
  await act(async () => finish());
  await act(async () => { await result.current.first.send({ text: "third" }); });
  expect(chatPosts()[2][2]?.afterOp).toBeUndefined();
});

function withCellMode(): () => void {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  return () => { meta.remove(); resetCellFlagForTests(); };
}

it("single-box sends never touch cellQuietWait", async () => {
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  await act(async () => { await result.current.send({ text: "single box" }); });
  expect(cellQuietWait).not.toHaveBeenCalled();
});

it("same-fan sends held by a quiet Cell outage keep their order after it", async () => {
  const offCells = withCellMode();
  vi.useFakeTimers();
  let up!: () => void;
  const outage = new Promise<void>((resolve) => { up = resolve; });
  vi.mocked(cellQuietWait).mockReturnValue(outage);
  let finish!: (receipt: unknown) => void;
  vi.mocked(relay.post).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  try {
    await act(async () => {
      void result.current.send({ text: "first" });
      void result.current.send({ text: "second" });
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(chatPosts()).toHaveLength(0);
    await act(async () => { up(); await vi.advanceTimersByTimeAsync(0); });
    const [[, one, first], [, two, second]] = chatPosts();
    expect([one, two]).toEqual([expect.objectContaining({ text: "first" }), expect.objectContaining({ text: "second" })]);
    expect(second?.afterOp).toBe(first?.opId);
  } finally {
    await act(async () => { finish({ id: 998, media: [] }); });
    vi.mocked(cellQuietWait).mockImplementation(() => Promise.resolve());
    vi.useRealTimers();
    offCells();
  }
});

it("a second same-fan send never overtakes a predecessor still held pre-dispatch", async () => {
  const offCells = withCellMode();
  vi.useFakeTimers();
  let releaseFirst!: () => void;
  vi.mocked(cellQuietWait)
    .mockImplementationOnce(() => new Promise<void>((resolve) => { releaseFirst = resolve; }))
    .mockImplementation(() => Promise.resolve());
  let finish!: (receipt: unknown) => void;
  vi.mocked(relay.post).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  try {
    await act(async () => {
      void result.current.send({ text: "first" });
      void result.current.send({ text: "second" });
      await vi.advanceTimersByTimeAsync(5_000);
    });
    expect(chatPosts()).toHaveLength(0);
    await act(async () => { releaseFirst(); await vi.advanceTimersByTimeAsync(0); });
    const [[, one, first], [, two, second]] = chatPosts();
    expect([one, two]).toEqual([expect.objectContaining({ text: "first" }), expect.objectContaining({ text: "second" })]);
    expect(second?.afterOp).toBe(first?.opId);
  } finally {
    await act(async () => { finish({ id: 998, media: [] }); });
    vi.mocked(cellQuietWait).mockImplementation(() => Promise.resolve());
    vi.useRealTimers();
    offCells();
  }
});

it("third same-fan send keeps afterOp when second enters a post-predecessor quiet wait", async () => {
  const offCells = withCellMode();
  vi.useFakeTimers();
  learnSendOrder(ACCT, false);
  let failA!: () => void;
  let finishB!: (receipt: unknown) => void;
  let releaseQuiet!: () => void;
  const quietP = new Promise<void>((resolve) => { releaseQuiet = resolve; });
  vi.mocked(relay.post)
    .mockImplementationOnce(() => new Promise((_res, rej) => { failA = () => rej(new RelayError(502, "Bad Gateway")); }))
    .mockImplementationOnce(() => new Promise((res) => { finishB = res; }));
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  try {
    await act(async () => {
      void result.current.send({ text: "A" });
      void result.current.send({ text: "B" });
      void result.current.send({ text: "C" });
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(chatPosts()).toHaveLength(1);
    vi.mocked(cellQuietLeftMs).mockReturnValue(20_000);
    vi.mocked(cellQuietWait).mockReturnValue(quietP);
    await act(async () => { failA(); await vi.advanceTimersByTimeAsync(5_000); });
    expect(chatPosts()).toHaveLength(1);
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    learnSendOrder(ACCT, true);
    await act(async () => { releaseQuiet(); await vi.advanceTimersByTimeAsync(0); });
    const [, [, bBody, bCtx], [, cBody, cCtx]] = chatPosts();
    expect([bBody, cBody]).toEqual([expect.objectContaining({ text: "B" }), expect.objectContaining({ text: "C" })]);
    expect(cCtx?.afterOp).toBe(bCtx?.opId);
    await act(async () => { finishB({ id: 997, media: [] }); await vi.advanceTimersByTimeAsync(0); });
  } finally {
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    vi.mocked(cellQuietWait).mockImplementation(() => Promise.resolve());
    vi.useRealTimers();
    offCells();
  }
});

it("queued send during quiet outage cannot be stolen by an identical echo and persists as failed + restores draft on pagehide", async () => {
  const offCells = withCellMode();
  vi.useFakeTimers();
  let up!: () => void;
  vi.mocked(cellQuietLeftMs).mockReturnValue(20_000);
  vi.mocked(cellQuietWait).mockImplementationOnce(() => new Promise<void>((resolve) => { up = resolve; }));
  vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(502, "Bad Gateway"));
  client.setQueryData(KEY_UNFILTERED, infinite([chatRow(FAN)]));
  client.setQueryData<OFMessage[]>(["messages", ACCT, FAN], []);
  const hookHandle = {
    appendLocal: (m: OFMessage) => client.setQueryData<OFMessage[]>(["messages", ACCT, FAN], (prev = []) => [...prev, m]),
    reconcileLocal: vi.fn(),
    failLocal: (tid: number, f?: unknown) =>
      client.setQueryData<OFMessage[]>(["messages", ACCT, FAN], (prev = []) => failMsg(prev, tid, f as never)),
    dropLocal: vi.fn(),
  } as unknown as Handle;
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle }), { wrapper });
  try {
    let settled!: Promise<unknown>;
    await act(async () => {
      settled = result.current.send({ text: "hey babe" });
      await vi.advanceTimersByTimeAsync(100);
    });
    const echo: OFMessage = { id: 555, text: "hey babe", fromUser: { id: 1 }, createdAt: new Date().toISOString(), media: [], mediaCount: 0, price: 0 };
    client.setQueryData<OFMessage[]>(["messages", ACCT, FAN], (prev = []) => insertOutboundEcho(prev, echo));
    const mid = client.getQueryData<OFMessage[]>(["messages", ACCT, FAN])!;
    expect(mid.some((m) => m._tempId != null && m._pending && m._queued)).toBe(true);
    expect(mid.some((m) => String(m.id) === "555" && m._tempId == null)).toBe(true);

    const snap = dehydrate(client, snapshotOptions(() => Date.now(), Date.now()));
    const chats = snap.queries.find((q) => q.queryKey[0] === "chats")!.state.data as Infinite;
    expect(chats.pages[0].rows[0].lastMessage?._sendState).toBe("failed");

    setPerfIdentity("user", "u1");
    const bfEvent = Object.assign(new Event("pagehide"), { persisted: true });
    window.dispatchEvent(bfEvent);
    expect(window.sessionStorage.getItem(chatDraftKey(ACCT, FAN))).toBeNull();

    window.dispatchEvent(new Event("pagehide"));
    expect(JSON.parse(window.sessionStorage.getItem(chatDraftKey(ACCT, FAN))!)).toMatchObject({ text: "hey babe" });

    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    await act(async () => { up(); await settled; });
    expect(window.sessionStorage.getItem(chatDraftKey(ACCT, FAN))).toBeNull();
    setPerfIdentity("user", null);
    const after = client.getQueryData<OFMessage[]>(["messages", ACCT, FAN])!;
    expect(after.find((m) => m._tempId != null)?._failedUncertain).toBe(true);
    expect(noteAccountRead).toHaveBeenCalledWith(ACCT, expect.any(RelayError), false, null);
  } finally {
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    vi.mocked(cellQuietWait).mockImplementation(() => Promise.resolve());
    vi.useRealTimers();
    offCells();
  }
});

it("paid queued send never downgrades into plain text sessionStorage draft on pagehide", async () => {
  const offCells = withCellMode();
  setPerfIdentity("user", "u1");
  let up!: () => void;
  vi.mocked(cellQuietLeftMs).mockReturnValue(20_000);
  vi.mocked(cellQuietWait).mockImplementationOnce(() => new Promise<void>((resolve) => { up = resolve; }));
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  try {
    let p!: Promise<unknown>;
    await act(async () => { p = result.current.send({ text: "paid text", price: 10, lockedText: true }); await Promise.resolve(); });
    window.dispatchEvent(new Event("pagehide"));
    expect(window.sessionStorage.getItem(chatDraftKey(ACCT, FAN))).toBeNull();
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    await act(async () => { up(); await p; });
  } finally {
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    vi.mocked(cellQuietWait).mockImplementation(() => Promise.resolve());
    setPerfIdentity("user", null);
    offCells();
  }
});

it("scheduled sends claim script step before waiting, reject if expired or identity resets during wait", async () => {
  const offCells = withCellMode();
  vi.useFakeTimers();
  const script = { scriptId: "sc1", scriptStep: 1 };
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  try {
    let up1!: () => void;
    vi.mocked(cellQuietLeftMs).mockReturnValue(20_000);
    vi.mocked(cellQuietWait).mockImplementationOnce(() => new Promise<void>((resolve) => { up1 = resolve; }));
    const soon = new Date(Date.now() + 5_000).toISOString();
    let p1!: Promise<unknown>;
    await act(async () => {
      p1 = result.current.send({ text: "later", scheduledAt: soon, script });
      expect(scriptSendBlock(ACCT, FAN, script)).toEqual({ reason: "This script step is still sending" });
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(relay.post).not.toHaveBeenCalled();
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    const err1 = p1.catch((e) => e);
    await act(async () => { up1(); await err1; });
    expect(((await err1) as Error).message).toMatch(/already passed/);
    expect(relay.post).not.toHaveBeenCalled();

    let up2!: () => void;
    vi.mocked(cellQuietLeftMs).mockReturnValue(20_000);
    vi.mocked(cellQuietWait).mockImplementationOnce(() => new Promise<void>((resolve) => { up2 = resolve; }));
    const far = new Date(Date.now() + 60 * 60_000).toISOString();
    let p2!: Promise<unknown>;
    await act(async () => { p2 = result.current.send({ text: "later2", scheduledAt: far }); await Promise.resolve(); });
    runIdentityResets();
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    const err2 = p2.catch((e) => e);
    await act(async () => { up2(); await err2; });
    expect(((await err2) as Error).message).toMatch(/cancelled/i);
    expect(relay.post).not.toHaveBeenCalled();

    let up3!: () => void;
    vi.mocked(cellQuietWait).mockImplementationOnce(() => new Promise<void>((resolve) => { up3 = resolve; }));
    let p3!: Promise<unknown>;
    await act(async () => { p3 = result.current.send({ text: "later3", scheduledAt: far }); await Promise.resolve(); });
    expect(relay.post).not.toHaveBeenCalled();
    await act(async () => { up3(); await p3; });
    expect(relay.post).toHaveBeenCalledTimes(1);
  } finally {
    vi.mocked(cellQuietLeftMs).mockReturnValue(0);
    vi.mocked(cellQuietWait).mockImplementation(() => Promise.resolve());
    vi.useRealTimers();
    offCells();
  }
});

it("back-to-back GIFs both post at once, the second naming the first", async () => {
  const answers: Array<() => void> = [];
  const held = (_p: string, body: unknown) => new Promise((resolve) => {
    answers.push(() => resolve({ id: Number((body as { giphy_id: string }).giphy_id), media: [] }));
  });
  vi.mocked(relay.post).mockImplementationOnce(held).mockImplementationOnce(held);
  const handle = stubHandle();
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
  let sends: Array<Promise<unknown>> = [];
  await act(async () => {
    sends = [result.current.send({ text: "", giphyId: "1" }), result.current.send({ text: "", giphyId: "2" })];
  });
  const posts = chatPosts();
  expect(posts.map(([, body]) => (body as { giphy_id: string }).giphy_id)).toEqual(["1", "2"]);
  expect(posts[1][2]?.afterOp).toBe(posts[0][2]?.opId);
  await act(async () => { answers.forEach((answer) => answer()); await Promise.all(sends); });
  expect(vi.mocked(handle.reconcileLocal).mock.calls.map(([tempId, msg]) => [tempId, msg.id]))
    .toEqual([[expect.any(Number), 1], [expect.any(Number), 2]]);
});

it("failures answered out of order land on their own bubbles, each with Retry", async () => {
  const fail: Array<(e: unknown) => void> = [];
  const held = () => new Promise((_resolve, reject) => { fail.push(reject); });
  vi.mocked(relay.post).mockImplementationOnce(held).mockImplementationOnce(held);
  const handle = stubHandle();
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
  let sends: Array<Promise<Awaited<ReturnType<typeof result.current.send>>>> = [];
  await act(async () => { sends = [result.current.send({ text: "hi" }), result.current.send({ text: "ppv", price: 5 })]; });
  expect(fail).toHaveLength(2);
  const price = "This fan already paid for video in this message. Remove it, or send at price 0.";
  await act(async () => {
    fail[1](new RelayError(409, { detail: { error: "owned_video", message: price } }));
    fail[0](new RelayError(502, { detail: { upstream_status: 400, upstream_body: JSON.stringify({ error: { message: "User is not subscribed" } }) } }));
    await Promise.all(sends);
  });
  const [hi, ppv] = await Promise.all(sends);
  expect(vi.mocked(handle.failLocal).mock.calls).toEqual(expect.arrayContaining([
    [hi!.tempId, { reason: "User is not subscribed" }],
    [ppv!.tempId, { reason: price, refusedMediaIds: undefined }],
  ]));
  for (const { tempId, failure } of [hi!, ppv!]) {
    const msg = failMsg([{ id: tempId, _tempId: tempId, text: "x" } as OFMessage], tempId, failure!)[0];
    const view = renderUi(<BubbleStatusRow msg={msg} side="right" scheduled={false} pending={false} failed onRetry={() => {}} />);
    expect(view.queryByRole("button", { name: /retry/ })).not.toBeNull();
    view.unmount();
  }
  await act(async () => { expect((await result.current.retry(hi!.tempId)).sent).toBe(true); });
  const retried = chatPosts()[2][2];
  expect(retried?.opId).toBe(chatPosts()[0][2]?.opId);
  expect(retried?.afterOp).toBeUndefined();
});

it("a retry never names a send that is itself waiting on the retried one", async () => {
  const held: Array<{ ok: (v: unknown) => void; no: (e: unknown) => void }> = [];
  const hold = () => new Promise((ok, no) => { held.push({ ok, no }); });
  vi.mocked(relay.post).mockImplementationOnce(hold).mockImplementationOnce(hold);
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  let sends: Array<Promise<Awaited<ReturnType<typeof result.current.send>>>> = [];
  await act(async () => { sends = [result.current.send({ text: "x" }), result.current.send({ text: "y" })]; });
  const [[, , x], [, , y]] = chatPosts();
  expect(y?.afterOp).toBe(x?.opId);
  const unsub = { detail: { upstream_status: 400, upstream_body: JSON.stringify({ error: { message: "User is not subscribed" } }) } };
  await act(async () => { held[0].no(new RelayError(502, unsub)); await sends[0]; });
  const failed = await sends[0];
  await act(async () => { await result.current.retry(failed!.tempId); });
  const retried = chatPosts()[2][2];
  expect(retried?.opId).toBe(x?.opId);
  expect(retried?.afterOp).toBeUndefined();
  await act(async () => { held[1].ok({ id: 2, media: [] }); await sends[1]; });
});

it("presends only for an account whose own last send answer said its relay orders sends", async () => {
  const held: Array<() => void> = [];
  const hold = (ordered: boolean) => (_p: string, _b: unknown, ctx?: RelayContext) => new Promise((resolve) => {
    held.push(() => { if (ctx && "ordered" in ctx) ctx.ordered = ordered; resolve({ id: held.length, media: [] }); });
  });
  vi.mocked(relay.post).mockImplementationOnce(hold(true)).mockImplementationOnce(hold(true)).mockImplementationOnce(hold(true));
  const { result } = renderHook(() => useSendMessage({ accountId: "acct-unseen", fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  const texts = () => chatPosts().map(([, body]) => (body as { text: string }).text);
  await act(async () => { void result.current.send({ text: "a" }); void result.current.send({ text: "b" }); });
  expect(texts()).toEqual(["a"]);
  await act(async () => { held[0](); });
  await act(async () => { held[1](); });
  await act(async () => { void result.current.send({ text: "c" }); void result.current.send({ text: "d" }); });
  expect(texts()).toEqual(["a", "b", "c", "d"]);
  await act(async () => { held[2](); });
});

describe("with a relay that cannot order sends", () => {
  beforeEach(() => { learnSendOrder(ACCT, false); });

  it.each([false, true])("the 2nd same-fan POST waits for the 1st reply (first rejects: %s)", async (rejects) => {
    let finish!: () => void;
    vi.mocked(relay.post).mockImplementationOnce(() => new Promise((resolve, reject) => {
      finish = () => rejects ? reject(new TypeError("Failed to fetch")) : resolve({ id: 998, media: [] });
    }));
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    await act(async () => {
      void result.current.send({ text: "first" });
      void result.current.send({ text: "second" });
    });
    expect(chatPosts().map(([, body]) => (body as { text: string }).text)).toEqual(["first"]);
    await act(async () => finish());
    expect(chatPosts().map(([, body]) => (body as { text: string }).text)).toEqual(["first", "second"]);
  });

  it("a stalled POST holds the next same-fan POSTs 3 s at most, not stacked, and the held one names no op", async () => {
    vi.useFakeTimers();
    let finish!: (receipt: unknown) => void;
    vi.mocked(relay.post).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const hookHandle = stubHandle();
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle }), { wrapper });
    try {
      await act(async () => {
        void result.current.send({ text: "first" });
        void result.current.send({ text: "second" });
        void result.current.send({ text: "third" });
        await vi.advanceTimersByTimeAsync(2_999);
      });
      expect(chatPosts()).toHaveLength(1);
      await act(async () => { await vi.advanceTimersByTimeAsync(1); });
      expect(chatPosts().map(([, body]) => (body as { text: string }).text)).toEqual(["first", "second", "third"]);
      expect(chatPosts()[1][2]?.afterOp).toBeUndefined();
      expect(hookHandle.reconcileLocal).toHaveBeenCalledTimes(2);
    } finally {
      await act(async () => { finish({ id: 998, media: [] }); });
      vi.useRealTimers();
    }
  });
});

it("blocks the same script step across remount, while allowing another step or fan", async () => {
  let finish!: (receipt: unknown) => void;
  vi.mocked(relay.post).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  const hookHandle = stubHandle();
  const render = (fanId: number | string) =>
    renderHook(() => useSendMessage({ accountId: ACCT, fanId, hookHandle }), { wrapper });
  const first = render(FAN);
  const step = { text: "first", script: { scriptId: "promo", scriptStep: 1 }, savedReplyId: 1 };
  let sending!: ReturnType<typeof first.result.current.send>;
  await act(async () => { sending = first.result.current.send(step); });
  first.unmount();
  const remounted = render(String(FAN));
  const otherFan = render(OTHER);
  try {
    await act(async () => {
      expect(scriptSendBlock(ACCT, String(FAN), step.script)).toBeDefined();
      expect(scriptSendBlock(ACCT, OTHER, step.script)).toBeUndefined();
      void remounted.result.current.send({ ...step, script: { ...step.script, scriptStep: 2 } });
      await otherFan.result.current.send(step);
    });
  } finally {
    await act(async () => { finish({ id: 998, media: [] }); await sending; });
  }
  expect(vi.mocked(relay.post).mock.calls.filter(([path]) => path.endsWith("/messages")).map(([path, body]) =>
    [path, (body as { text: string }).text]).sort()).toEqual([
    [`/api/of/v2/chats/${FAN}/messages`, "first"],
    [`/api/of/v2/chats/${FAN}/messages`, "first"],
    [`/api/of/v2/chats/${OTHER}/messages`, "first"],
  ]);
});

it.each([false, true])("only releases a failed script step for resubmission when certain: %s", async (uncertain) => {
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  const step = { text: "promo", script: { scriptId: "failed promo", scriptStep: uncertain ? 2 : 1 } };
  vi.mocked(relay.post).mockRejectedValueOnce(uncertain ? new TypeError("Failed to fetch") : new RelayError(400, {}));
  await act(async () => {
    const outcome = await result.current.send(step);
    expect(scriptSendBlock(ACCT, FAN, step.script)?.uncertain).toBe(uncertain ? true : undefined);
    await result.current.retry(outcome!.tempId);
  });
  expect(relay.post).toHaveBeenCalledTimes(uncertain ? 1 : 2);
});

it.each([false, true])("holds a scheduled step through its enqueue (uncertain: %s)", async (uncertain) => {
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  const script = { scriptId: "scheduled promo", scriptStep: uncertain ? 2 : 1 };
  let fail!: (error: unknown) => void;
  vi.mocked(relay.post).mockImplementationOnce(() => new Promise((_resolve, reject) => { fail = reject; }));
  const error = uncertain ? new TypeError("Failed to fetch") : new RelayError(400, {});
  await act(async () => {
    const sending = result.current.send({ text: "later", scheduledAt: new Date(Date.now() + 60_000).toISOString(), script });
    expect(scriptSendBlock(ACCT, FAN, script)).toEqual({ reason: "This script step is still sending" });
    fail(error);
    await expect(sending).rejects.toBe(error);
  });
  const block = scriptSendBlock(ACCT, FAN, script);
  if (uncertain) expect(block?.uncertain).toBe(true);
  else expect(block).toBeUndefined();
  expect(relay.post).toHaveBeenCalledTimes(1);
});

it.each([
  ["privacy", "platform_lacks:price", false],
  [null, "platform_lacks:media_files", false],
  ["fanvue", "platform_lacks:tagged_users", false],
  ["fanvue", "not_built:send_media_message", false],
  ["fansly", "platform_lacks:locked_text", true],
  ["onlyfans", "platform_lacks:tagged_users", true],
] as const)("a schedule refused on a %s Creator with %s holds its script step: %s", async (platform, detail, held) => {
  if (platform) client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: ACCT, platform }]);
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
  const script = { scriptId: `refused ${platform}`, scriptStep: 1 };
  const error = new RelayError(501, { detail });
  vi.mocked(relay.post).mockRejectedValueOnce(error);
  await act(async () => {
    await expect(result.current.send({ text: "later", scheduledAt: new Date(Date.now() + 60_000).toISOString(), script }))
      .rejects.toBe(error);
  });
  expect(scriptSendBlock(ACCT, FAN, script)?.uncertain ?? false).toBe(held);
});

describe("useSendMessage chat-list cache scoping", () => {
  it("lifts the row to the top of the UNFILTERED cache but patches filtered caches in place", async () => {
    client.setQueryData(KEY_UNFILTERED, infinite([chatRow(OTHER), chatRow(FAN)]));
    client.setQueryData(KEY_FILTERED_PRESENT, infinite([chatRow(OTHER), chatRow(FAN)]));
    client.setQueryData(KEY_FILTERED_ABSENT, infinite([chatRow(OTHER)]));

    const { result } = renderHook(
      () =>
        useSendMessage({
          accountId: ACCT,
          fanId: FAN,
          fromUserId: 100,
          fromUserName: "you",
          hookHandle: stubHandle(),
        }),
      { wrapper },
    );

    await act(async () => { await result.current.send({ text: "hi there" }); });

    const unfiltered = client.getQueryData<Infinite>(KEY_UNFILTERED)!;
    expect(rowIds(unfiltered)).toEqual([FAN, OTHER]);
    const lifted = unfiltered.pages[0].rows[0];
    expect(lifted.lastMessage?.text).toBe("hi there");
    expect(lifted.hasUnread).toBe(false);
    expect(lifted.unreadMessagesCount).toBe(0);

    const filtered = client.getQueryData<Infinite>(KEY_FILTERED_PRESENT)!;
    expect(rowIds(filtered)).toEqual([OTHER, FAN]);
    const patched = filtered.pages[0].rows.find((r) => r.withUser.id === FAN)!;
    expect(patched.lastMessage?.text).toBe("hi there");
    expect(patched.hasUnread).toBe(false);

    const absent = client.getQueryData<Infinite>(KEY_FILTERED_ABSENT)!;
    expect(rowIds(absent)).toEqual([OTHER]);
    expect(absent.pages[0].rows[0].lastMessage?.text).toBe("old");
  });

  it("patches the chat list after the bubble's paint, and a settle before that paint patches first", async () => {
    client.setQueryData(KEY_UNFILTERED, infinite([chatRow(OTHER), chatRow(FAN)]));
    const frames: FrameRequestCallback[] = [];
    const raf = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => frames.push(cb));
    let finish!: (v: unknown) => void;
    vi.mocked(relay.post).mockImplementationOnce(() => new Promise((r) => { finish = r; }));
    try {
      const { result } = renderHook(
        () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle() }),
        { wrapper },
      );
      let sending!: Promise<unknown>;
      act(() => { sending = result.current.send({ text: "after paint" })!; });
      expect(rowIds(client.getQueryData<Infinite>(KEY_UNFILTERED)!)).toEqual([OTHER, FAN]);
      act(() => { frames.shift()!(0); frames.shift()!(0); });
      const top = client.getQueryData<Infinite>(KEY_UNFILTERED)!.pages[0].rows[0];
      expect([top.withUser.id, top.lastMessage?.text, top.lastMessage?._sendState]).toEqual([FAN, "after paint", "pending"]);

      await vi.waitFor(() => expect(finish).toBeTypeOf("function"));
      await act(async () => { finish({ id: 777, media: [] }); await sending; });

      await act(async () => { await result.current.send({ text: "settled first" }); });
      expect(frames.length).toBeGreaterThan(0);
      const settled = client.getQueryData<Infinite>(KEY_UNFILTERED)!.pages[0].rows[0];
      expect([settled.withUser.id, settled.lastMessage?.text, settled.lastMessage?._sendState]).toEqual([FAN, "settled first", undefined]);
    } finally {
      raf.mockRestore();
    }
  });

  it("does not bleed the patch into another account's chat-list cache", async () => {
    const KEY_OTHER_ACCT = ["chats", "all", "acct2", null, null, null, 30] as const;
    const otherRow: OFChatItem = { ...chatRow(FAN), __accountId: "acct2" };
    client.setQueryData(KEY_UNFILTERED, infinite([chatRow(FAN)]));
    client.setQueryData(KEY_OTHER_ACCT, infinite([otherRow]));

    const { result } = renderHook(
      () =>
        useSendMessage({
          accountId: ACCT,
          fanId: FAN,
          fromUserId: 100,
          fromUserName: "you",
          hookHandle: stubHandle(),
        }),
      { wrapper },
    );

    await act(async () => { await result.current.send({ text: "scoped" }); });

    expect(
      client.getQueryData<Infinite>(KEY_UNFILTERED)!.pages[0].rows[0].lastMessage?.text,
    ).toBe("scoped");
    expect(
      client.getQueryData<Infinite>(KEY_OTHER_ACCT)!.pages[0].rows[0].lastMessage?.text,
    ).toBe("old");
  });
});

describe("useSendMessage chat-list preview after a lost ack", () => {
  it("never says not sent for a send that may have landed, before or after a reload", async () => {
    client.setQueryData(KEY_UNFILTERED, infinite([chatRow(FAN)]));
    vi.mocked(relay.post).mockRejectedValueOnce(new TypeError("Failed to fetch"));
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: ACCT, fromUserName: "you", hookHandle: stubHandle() }),
      { wrapper },
    );
    await act(async () => { expect((await result.current.send({ text: "hi" }))?.failure?.uncertain).toBe(true); });
    expect(previewText(client.getQueryData<Infinite>(KEY_UNFILTERED)!.pages[0].rows[0])).toBe("not confirmed: hi");
    const saved = JSON.parse(JSON.stringify(dehydrate(client, snapshotOptions(() => Date.now()))));
    expect(saved.queries.map((q: { queryKey: unknown[]; state: { data: unknown } }) => [q.queryKey, q.state.data])).toEqual([[KEY_UNFILTERED, {
      pages: [{ rows: [{ ...chatRow(FAN), hasUnread: false, unreadMessagesCount: 0, lastMessage: {
        id: 0, text: "", fromUser: { id: ACCT, name: "you" }, createdAt: expect.any(String), mediaCount: 0, isFree: true, price: 0, _sendState: "uncertain",
      } }], hasMore: false }],
      pageParams: [null],
    }]]);
    const restored = new QueryClient();
    hydrate(restored, saved);
    expect(previewText(restored.getQueryData<Infinite>(KEY_UNFILTERED)!.pages[0].rows[0])).toBe("not confirmed:");
  });
});

describe("useSendMessage lost ack whose echo already landed", () => {
  it("the row it patched after paint ends settled, never stuck pending", async () => {
    client.setQueryData(KEY_UNFILTERED, infinite([chatRow(OTHER), chatRow(FAN)]));
    const frames: (FrameRequestCallback | null)[] = [];
    const raf = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => frames.push(cb));
    const caf = vi.spyOn(window, "cancelAnimationFrame").mockImplementation((id) => { if (id) frames[id - 1] = null; });
    const handle = stubHandle();
    vi.mocked(relay.post).mockImplementationOnce(async () => {
      const opt = vi.mocked(handle.appendLocal).mock.calls[0][0] as OFMessage;
      client.setQueryData(["messages", ACCT, FAN], [{ ...opt, id: 555 }]);
      throw new TypeError("Failed to fetch");
    });
    try {
      const { result } = renderHook(
        () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: handle }),
        { wrapper },
      );
      await act(async () => { await result.current.send({ text: "echoed first" }); });
      act(() => { for (let i = 0; i < frames.length; i++) frames[i]?.(0); });
      const top = client.getQueryData<Infinite>(KEY_UNFILTERED)!.pages[0].rows[0];
      expect([top.withUser.id, top.lastMessage?.text, top.lastMessage?._sendState]).toEqual([FAN, "echoed first", undefined]);
    } finally {
      raf.mockRestore();
      caf.mockRestore();
    }
  });
});

describe("useSendMessage leaves the cached count to the Relay", () => {
  const rosterReads = () => vi.mocked(relay.get).mock.calls.map(([p]) => String(p)).filter((p) => p.includes("roster-counts"));

  it("a send, a failed send and its retry: roster-counts untouched, no roster-counts request", async () => {
    resetRosterCountsModuleState();
    const counts = { value: { counts: { [ACCT]: { unread: 3, owe_reply: 1 } } }, missing: [] };
    client.setQueryData(KEY_UNFILTERED, infinite([chatRow(FAN)]));
    client.setQueryData(rosterCountsKey("anon"), counts);
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle() }),
      { wrapper },
    );

    await act(async () => { await result.current.send({ text: "hi" }); });
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "OF said no" } }));
    let failed = 0;
    await act(async () => { failed = (await result.current.send({ text: "again" }))?.tempId ?? 0; });
    await act(async () => { await result.current.retry(failed); });
    await act(async () => { await Promise.resolve(); });

    expect(client.getQueryData(rosterCountsKey("anon"))).toBe(counts);
    expect(rosterReads()).toEqual([]);
  });
});

describe("useSendMessage scheduled-send failure surfacing", () => {
  it.each([
    ["near-term (our executor queue)", 5 * 60_000],
    ["long-delay (OF's native queue)", 60 * 60_000],
  ])("rejects when the %s enqueue fails", async (_label, delayMs) => {
    const { relay } = await import("@/lib/relay");
    (relay.post as ReturnType<typeof vi.fn>).mockRejectedValueOnce(
      new Error("Fansly scheduled sends support text and GIFs for now"),
    );

    const { result } = renderHook(
      () =>
        useSendMessage({
          accountId: ACCT,
          fanId: FAN,
          fromUserId: 100,
          fromUserName: "you",
          hookHandle: stubHandle(),
        }),
      { wrapper },
    );

    await expect(
      act(async () => {
        await result.current.send({
          text: "unlock me",
          price: 20,
          scheduledAt: new Date(Date.now() + delayMs).toISOString(),
        });
      }),
    ).rejects.toThrow(/Fansly scheduled sends/);
  });

  it("still resolves when the enqueue succeeds", async () => {
    const { result } = renderHook(
      () =>
        useSendMessage({
          accountId: ACCT,
          fanId: FAN,
          fromUserId: 100,
          fromUserName: "you",
          hookHandle: stubHandle(),
        }),
      { wrapper },
    );

    await expect(
      act(async () => {
        await result.current.send({
          text: "in a bit",
          scheduledAt: new Date(Date.now() + 5 * 60_000).toISOString(),
        });
      }),
    ).resolves.toBeUndefined();
  });
});

describe("useSendMessage sends one X-Op-Id per action", () => {
  const msgPosts = () => vi.mocked(relay.post).mock.calls.filter(([p]) => String(p) === `/api/of/v2/chats/${FAN}/messages`);
  const opIds = () => msgPosts().map(([, , ctx]) => ctx?.opId);
  const render = (handle = stubHandle()) => renderHook(
    () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: handle }),
    { wrapper },
  ).result;

  it("mints the id before the upload lands and the POST after it carries that id", async () => {
    let land!: (m: VaultMedia[]) => void;
    const done = new Promise<VaultMedia[]>((r) => { land = r; });
    const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
    const result = render();
    let tempId = 0;
    await act(async () => {
      tempId = (await result.current.send({ text: "pic", uploads: [{ file, previewUrl: null, done, cancel: () => {} }] }))!.tempId;
    });
    const minted = sendStash.get(tempId)?.opId;
    expect(minted).toMatch(/^[0-9a-f-]{36}$/);
    expect(msgPosts()).toHaveLength(0);
    await act(async () => { land([{ id: 5, type: "photo", files: null }]); await done; });
    await act(async () => { await Promise.resolve(); });
    expect(opIds()).toEqual([minted]);
  });

  it("two sends carry two different ids", async () => {
    const result = render();
    await act(async () => { await result.current.send({ text: "one" }); });
    await act(async () => { await result.current.send({ text: "two" }); });
    const [a, b] = opIds();
    expect(a).toBeTruthy();
    expect(b).toBeTruthy();
    expect(a).not.toBe(b);
  });

  it("a failed send's red Retry bubble blocks the stale-tab reload until the retry delivers", async () => {
    clearSendStash();
    const result = render();
    expect(staleGuards().stash).toBe(false);
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "no" } }));
    let tempId = 0;
    await act(async () => { tempId = (await result.current.send({ text: "keep me" }))!.tempId; });
    expect(staleGuards().stash).toBe(true);
    await act(async () => { await result.current.retry(tempId); });
    expect(staleGuards().stash).toBe(false);
  });

  it("bubble Retry after a definite failure resubmits the same id", async () => {
    const result = render();
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "no" } }));
    let tempId = 0;
    await act(async () => { tempId = (await result.current.send({ text: "again" }))!.tempId; });
    await act(async () => { await result.current.retry(tempId); });
    const [first, second] = opIds();
    expect(first).toBeTruthy();
    expect(second).toBe(first);
  });

  it.each([
    ["fanvue", "platform_lacks:tagged_users", "Fanvue has no tagged users"],
    ["fanvue", "not_built:send_media_message", "Not available on Fanvue yet"],
    ["privacy", "platform_lacks:price", "privacy.com.br has no photo, video or PPV messages"],
  ] as const)("a 501 on a %s Creator's send reads %s as %s", async (platform, detail, want) => {
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: ACCT, platform }]);
    const handle = stubHandle();
    const result = render(handle);
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(501, { detail }));
    await act(async () => { await result.current.send({ text: "x" }); });
    expect(handle.failLocal).toHaveBeenCalledWith(expect.any(Number), expect.objectContaining({ reason: want }));
  });

  it.each([
    ["fanvue", "platform_lacks:tagged_users", false],
    ["fanvue", "not_built:send_media_message", false],
    ["fanvue", undefined, true],
    ["fanvue", "locked text: not on this platform", true],
    ["onlyfans", undefined, true],
    ["onlyfans", "platform_lacks:tagged_users", true],
    ["fansly", "platform_lacks:locked_text", true],
    ["fansly", "locked text: not on this platform", true],
    ["privacy", "platform_lacks:price", false],
    ["privacy", "platform_lacks:tagged_users", true],
    [null, "platform_lacks:x", true],
    [null, "platform_lacks:price", false],
  ] as const)("a 501 on a %s Creator's send with %s settles uncertain=%s and Retry follows it", async (platform, detail, uncertain) => {
    if (platform) client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: ACCT, platform }]);
    const roster = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify([{ account_id: ACCT, platform: "fanvue" }]), { status: 200 }));
    const handle = stubHandle();
    const result = render(handle);
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(501, { detail }));
    let tempId = 0;
    await act(async () => { tempId = (await result.current.send({ text: "x" }))!.tempId; });
    expect(roster).not.toHaveBeenCalled();
    const failure = vi.mocked(handle.failLocal).mock.calls[0][1];
    expect(Boolean(failure?.uncertain)).toBe(uncertain);
    const msg = failMsg([{ id: tempId, _tempId: tempId, text: "x" } as OFMessage], tempId, failure)[0];
    const view = renderUi(
      <BubbleStatusRow msg={msg} side="right" scheduled={false} pending={false} failed onRetry={() => {}} />);
    expect(view.queryByRole("button", { name: /retry/ }) !== null).toBe(!uncertain);
    view.unmount();
    vi.mocked(relay.post).mockClear();
    await act(async () => { await result.current.retry(tempId); });
    expect(vi.mocked(relay.post).mock.calls.length).toBe(uncertain ? 0 : 1);
    roster.mockRestore();
  });

  it("a platform_lacks detail on a non-501 status still names the Platform", async () => {
    client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: ACCT, platform: "fanvue" }]);
    const handle = stubHandle();
    const result = render(handle);
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(422, { detail: "platform_lacks:tagged_users" }));
    await act(async () => { await result.current.send({ text: "x" }); });
    expect(handle.failLocal).toHaveBeenCalledWith(expect.any(Number), expect.objectContaining({ reason: "Fanvue has no tagged users" }));
  });

  it.each([
    ["a 502 the relay marked uncertain", () => new RelayError(502, { detail: { upstream_status: 502, op_state: "uncertain" } })],
    ["a proxy timeout", () => new RelayError(504, "Gateway Timeout")],
    ["a relay timeout", () => new RelayError(504, { detail: { upstream_status: "timeout" } })],
    ["a relay network error", () => new RelayError(502, { detail: { upstream_status: "network" } })],
    ["a lost network response", () => new TypeError("Failed to fetch")],
    ["a bare 500", () => new RelayError(500, "Internal Server Error")],
    ["a resubmit the relay answers op_uncertain", () => new RelayError(409, { detail: { error: "op_uncertain", op_id: "x" } })],
  ])("%s: one POST, shown as uncertain, never re-sent", async (_label, err) => {
    vi.useFakeTimers();
    try {
      const handle = stubHandle();
      const result = render(handle);
      vi.mocked(relay.post).mockRejectedValueOnce(err());
      let sent: Awaited<ReturnType<typeof result.current.send>>;
      await act(async () => { sent = await result.current.send({ text: "maybe" }); });
      const { tempId, failure } = sent!;
      expect(failure).toEqual({ reason: UNCERTAIN_REASON, uncertain: true });
      expect(handle.failLocal).toHaveBeenCalledWith(tempId, expect.objectContaining({ uncertain: true }));
      await act(async () => { expect((await result.current.retry(tempId)).sent).toBe(false); });
      await act(async () => { await vi.runAllTimersAsync(); });
      expect(msgPosts()).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a send window expiry keeps Retry and the relay reason", async () => {
    const handle = stubHandle();
    const result = render(handle);
    const reason = "Send window expired before dispatch.";
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(504, {
      detail: { upstream_status: "send_window_expired", upstream_body: reason },
    }));
    await act(async () => {
      expect((await result.current.send({ text: "expired" }))!.failure).toEqual({ reason });
    });
    const tempId = vi.mocked(handle.failLocal).mock.calls[0][0];
    await act(async () => { expect((await result.current.retry(tempId)).sent).toBe(true); });
    expect(msgPosts()).toHaveLength(2);
  });

  it("a proxy 502 mid-deploy: marked updating and uncertain after one POST", async () => {
    vi.useFakeTimers();
    try {
      const handle = stubHandle();
      const result = render(handle);
      vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(502, "Bad Gateway"));
      let failure: unknown;
      await act(async () => { failure = (await result.current.send({ text: "deploying" }))!.failure; });
      expect(failure).toEqual({ reason: UNCERTAIN_REASON, uncertain: true, updating: true });
      await act(async () => { await vi.runAllTimersAsync(); });
      expect(msgPosts()).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("useSendMessage carries the Script link", () => {
  const posts = () => vi.mocked(relay.post).mock.calls.map(([p, body]) => [String(p), body as Record<string, unknown>] as const);
  const msgBodies = () => posts().filter(([p]) => p === `/api/of/v2/chats/${FAN}/messages`).map(([, b]) => b);
  const render = () => renderHook(
    () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle() }),
    { wrapper },
  ).result;

  it("the immediate POST carries saved_reply_id; a send without one has no key", async () => {
    const result = render();
    await act(async () => { await result.current.send({ text: "script", price: 12, savedReplyId: 7 }); });
    await act(async () => { await result.current.send({ text: "typed" }); });
    const [linked, typed] = msgBodies();
    expect(linked).toMatchObject({ text: "script", price: 12, saved_reply_id: 7 });
    expect(typed).not.toHaveProperty("saved_reply_id");
  });

  it.each([
    ["near-term (our executor queue)", 5 * 60_000, "/api/of/v2/scheduled-sends"],
    ["long-delay (OF's native queue)", 60 * 60_000, `/api/of/v2/chats/${FAN}/messages/scheduled`],
  ])("a %s schedule body never carries it", async (_label, delayMs, path) => {
    const result = render();
    await act(async () => {
      await result.current.send({ text: "later", savedReplyId: 7, scheduledAt: new Date(Date.now() + delayMs).toISOString() });
    });
    const [[sent, body]] = posts();
    expect(sent).toBe(path);
    expect(body).not.toHaveProperty("saved_reply_id");
  });

  it("Retry keeps the Script link and refreshes only that fan after delivery", async () => {
    const key = fanSentKey(ACCT, FAN);
    const other = fanSentKey(ACCT, OTHER);
    client.setQueryData(key, []);
    client.setQueryData(other, []);
    const result = render();
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "no" } }));
    let tempId = 0;
    await act(async () => { tempId = (await result.current.send({ text: "again", savedReplyId: 9 }))!.tempId; });
    expect(client.getQueryState(key)?.isInvalidated).toBe(false);
    await act(async () => { await result.current.retry(tempId); });
    expect(msgBodies().map((b) => b.saved_reply_id)).toEqual([9, 9]);
    expect(client.getQueryState(key)?.isInvalidated).toBe(true);
    expect(client.getQueryState(other)?.isInvalidated).toBe(false);
  });

  it("accept-consent Retry adds accept_consent only to the forced resend", async () => {
    const result = render();
    const consent = () => new RelayError(400, { detail: { message: "Consent not accepted" } });
    vi.mocked(relay.post).mockRejectedValueOnce(consent()).mockRejectedValueOnce(consent());
    let tempId = 0;
    await act(async () => { tempId = (await result.current.send({ text: "set", price: 20 }))!.tempId; });
    await act(async () => { await result.current.retry(tempId, { acceptConsent: true }); });
    await act(async () => { await result.current.retry(tempId); });
    expect(msgBodies().map((b) => b.accept_consent)).toEqual([undefined, true, undefined]);
  });

  it("counts a Script once after a failed upload succeeds on bubble Retry", async () => {
    const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
    vi.mocked(relay.uploadFile).mockResolvedValueOnce({ ready: true, send_with: [5] });
    const result = render();
    let tempId = 0;
    const counts = () => posts().filter(([path]) => path === "/admin/saved-replies/sent");
    await act(async () => {
      const done = Promise.reject(new Error("upload failed"));
      const send = (await result.current.send({
        text: "pic", savedReplyId: 4, uploads: [{ file, previewUrl: null, done, cancel: () => {} }],
      }))!;
      tempId = send.tempId;
      expect((await send.settled).sent).toBe(false);
    });
    expect(counts()).toEqual([]);
    await act(async () => { expect((await result.current.retry(tempId)).sent).toBe(true); });
    await act(async () => { expect((await result.current.retry(tempId)).sent).toBe(false); });
    expect(msgBodies()).toEqual([expect.objectContaining({ media_files: [5], saved_reply_id: 4 })]);
    expect(counts()).toEqual([["/admin/saved-replies/sent", { id: 4 }]]);
  });

  it("an upload send carries it on the POST made after the upload lands", async () => {
    let land!: (m: VaultMedia[]) => void;
    const done = new Promise<VaultMedia[]>((r) => { land = r; });
    const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
    const result = render();
    await act(async () => {
      await result.current.send({ text: "pic", savedReplyId: 4, uploads: [{ file, previewUrl: null, done, cancel: () => {} }] });
    });
    expect(msgBodies()).toHaveLength(0);
    await act(async () => { land([{ id: 5, type: "photo", files: null }]); await done; });
    await act(async () => { await Promise.resolve(); });
    expect(msgBodies()).toEqual([expect.objectContaining({ media_files: [5], saved_reply_id: 4 })]);
  });
});

it("clears a reconciled optimistic bubble without inventing a receipt", async () => {
  const hookHandle = stubHandle();
  const { result } = renderHook(
    () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle }),
    { wrapper },
  );
  vi.mocked(relay.post).mockResolvedValueOnce({ status: "reconciled" });
  await act(async () => { await result.current.send({ text: "already delivered" }); });
  expect(hookHandle.dropLocal).toHaveBeenCalledOnce();
  expect(hookHandle.reconcileLocal).not.toHaveBeenCalled();
  expect(hookHandle.failLocal).not.toHaveBeenCalled();
});

describe.each([
  ["native", `/api/of/v2/chats/${FAN}/messages/scheduled`, 60],
  ["near-term", "/api/of/v2/scheduled-sends", 5],
] as const)("%s schedule op ids", (_kind, path, delay) => {
  const schedPosts = () => vi.mocked(relay.post).mock.calls
    .filter(([p]) => p === path).map(([, , ctx]) => ctx?.opId);
  const at = new Date(Date.now() + delay * 60_000).toISOString();

  it("a resubmit of the same schedule after a failure reuses the op; the next schedule gets a new one", async () => {
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle() }),
      { wrapper },
    );
    vi.mocked(relay.post).mockRejectedValueOnce(new Error("timeout"));
    await expect(act(() => result.current.send({ text: "later", scheduledAt: at }))).rejects.toThrow();
    await act(async () => { await result.current.send({ text: "later", scheduledAt: at }); });
    await act(async () => { await result.current.send({ text: "later", scheduledAt: at }); });
    const [a, b, c] = schedPosts();
    expect(a).toMatch(/^[0-9a-f-]{36}$/);
    expect(b).toBe(a);
    expect(c).toBeTruthy();
    expect(c).not.toBe(a);
  });
});


it("retries a lost native schedule response on the native route after the cutoff", async () => {
  const now = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(now);
  try {
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle() }),
      { wrapper },
    );
    const draft = { text: "later", scheduledAt: new Date(now + 16 * 60_000).toISOString() };
    vi.mocked(relay.post).mockRejectedValueOnce(new Error("timeout"));
    await expect(act(() => result.current.send(draft))).rejects.toThrow("timeout");
    clock.mockReturnValue(now + 2 * 60_000);
    await act(async () => { await result.current.send(draft); });
    const [first, retry] = vi.mocked(relay.post).mock.calls;
    expect(first[0]).toBe(`/api/of/v2/chats/${FAN}/messages/scheduled`);
    expect(retry).toEqual(first);
  } finally {
    clock.mockRestore();
  }
});

it("retains the mirror send op when another chat sends before retry", async () => {
  const ops = { current: null };
  const pathA = "/api/of/v2/chats/1/messages";
  const pathB = "/api/of/v2/chats/2/messages";
  const body = { text: "same draft" };
  const submit = (path: string) => withRetainedOp(ops, sendKey(ACCT, path, body), (opId) =>
    relay.post(path, body, { accountId: ACCT, opId }));
  vi.mocked(relay.post).mockRejectedValueOnce(new Error("timeout"));
  await expect(submit(pathA)).rejects.toThrow("timeout");
  await submit(pathB);
  await submit(pathA);
  const [first, other, retry] = vi.mocked(relay.post).mock.calls;
  expect(other[2]?.opId).not.toBe(first[2]?.opId);
  expect(retry).toEqual(first);
});

describe("useSendMessage chat.send timing", () => {
  const sendEvents = () => perf.events.filter((e) => e.kind === "chat.send");
  const render = (handle = stubHandle()) => renderHook(
    () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: handle }),
    { wrapper },
  ).result;

  it("a text send logs requested then done on one op with POST timing", async () => {
    const result = render();
    await act(async () => { await result.current.send({ text: "hi" }); });
    const [req, del] = sendEvents();
    expect(sendEvents()).toHaveLength(2);
    expect(req).toMatchObject({ phase: "requested", meta: { accountId: ACCT, hasMedia: false, retry: false } });
    expect(del.opId).toBe(req.opId);
    expect(del).toMatchObject({ phase: "done", meta: { accountId: ACCT, hasMedia: false, confirmed: true } });
    expect(del.meta).toEqual(expect.objectContaining({
      uploadWaitMs: expect.any(Number), postMs: expect.any(Number), totalMs: expect.any(Number),
    }));
  });

  it("measures the upload wait before the POST", async () => {
    const now = 1_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    try {
      let land!: (m: VaultMedia[]) => void;
      const done = new Promise<VaultMedia[]>((r) => { land = r; });
      const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
      const result = render();
      await act(async () => {
        await result.current.send({ text: "pic", uploads: [{ file, previewUrl: null, done, cancel: () => {} }] });
      });
      clock.mockReturnValue(now + 4_000);
      await act(async () => { land([{ id: 5, type: "photo", files: null }]); await done; });
      await act(async () => { await Promise.resolve(); });
      const del = sendEvents().find((e) => e.phase === "done")!;
      expect(del.meta).toMatchObject({ hasMedia: true, uploadWaitMs: 4_000, mediaWaitMs: 4_000, postMs: 0, totalMs: 4_000 });
    } finally {
      clock.mockRestore();
    }
  });

  it.each([
    ["rejected", () => new RelayError(400, { detail: { message: "no" } }), { outcome: "rejected", status: 400 }],
    ["updating", () => new RelayError(502, "Bad Gateway"), { outcome: "updating", status: 502 }],
    ["gateway timeout", () => new RelayError(504, "Gateway Timeout"), { outcome: "updating", status: 504 }],
    ["bare 500", () => new RelayError(500, "Internal Server Error"), { outcome: "updating", status: 500 }],
    ["transport", () => new TypeError("Failed to fetch"), { outcome: "transport" }],
  ])("a %s failure logs its end with outcome", async (_l, err, want) => {
    vi.mocked(relay.post).mockRejectedValueOnce(err());
    const result = render();
    await act(async () => { await result.current.send({ text: "x" }); });
    const errEv = sendEvents().find((e) => e.phase !== "requested")!;
    expect(errEv.phase).toBe(want.outcome === "rejected" ? "error" : "done");
    expect(errEv.meta).toMatchObject(want);
    if (!("status" in want)) expect(errEv.meta).not.toHaveProperty("status");
  });

  it("a failed upload logs upload_failed with no POST timing", async () => {
    const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
    const result = render();
    await act(async () => {
      const s = (await result.current.send({
        text: "pic", uploads: [{ file, previewUrl: null, done: Promise.reject(new Error("boom")), cancel: () => {} }],
      }))!;
      await s.settled;
    });
    expect(sendEvents().map((e) => e.phase)).toEqual(["requested", "error"]);
    expect(sendEvents()[1].meta).toMatchObject({ outcome: "upload_failed", postMs: null });
  });

  it("a script send cancelled during upload releases its step and logs cancelled", async () => {
    let land!: (m: VaultMedia[]) => void;
    const done = new Promise<VaultMedia[]>((r) => { land = r; });
    const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
    const result = render();
    const script = { scriptId: "cancelled promo", scriptStep: 1 };
    let tempId = 0;
    await act(async () => {
      tempId = (await result.current.send({ text: "pic", script, uploads: [{ file, previewUrl: null, done, cancel: () => {} }] }))!.tempId;
    });
    expect(scriptSendBlock(ACCT, FAN, script)).toBeDefined();
    act(() => { result.current.cancelOptimistic(tempId); });
    await act(async () => { land([{ id: 5, type: "photo", files: null }]); await done; });
    await act(async () => { await Promise.resolve(); });
    expect(scriptSendBlock(ACCT, FAN, script)).toBeUndefined();
    expect(relay.post).not.toHaveBeenCalled();
    expect(sendEvents()[1]).toMatchObject({ phase: "error", meta: { outcome: "cancelled" } });
  });

  it.each(["requested", "done"])("a telemetry throw at %s never blocks or fails the send", async (phase) => {
    perf.throwOn = phase;
    const handle = stubHandle();
    const result = render(handle);
    await act(async () => { await result.current.send({ text: "hi" }); });
    expect(relay.post).toHaveBeenCalledTimes(1);
    expect(handle.reconcileLocal).toHaveBeenCalledTimes(1);
    expect(handle.failLocal).not.toHaveBeenCalled();
    expect(sendEvents().filter((e) => e.phase === "error")).toHaveLength(0);
  });

  it("a local bookkeeping throw after the receipt logs one terminal event", async () => {
    const handle = stubHandle();
    vi.mocked(handle.reconcileLocal).mockImplementationOnce(() => { throw new Error("cache broke"); });
    const result = render(handle);
    await act(async () => { await result.current.send({ text: "hi" }); });
    expect(sendEvents().map((e) => e.phase)).toEqual(["requested", "done"]);
    expect(sendEvents()[1].meta).toMatchObject({ confirmed: false });
  });

  it("splits a send into queue, net and reconcile, no path or outbox fields", async () => {
    const now = 1_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    try {
      let answerFirst!: (m: OFMessage) => void;
      vi.mocked(relay.post)
        .mockImplementationOnce(() => new Promise((r) => { answerFirst = r as (m: OFMessage) => void; }))
        .mockImplementationOnce(() => { clock.mockReturnValue(now + 4_200); return Promise.resolve({ id: 2, media: [] } as unknown as OFMessage); });
      const handle = stubHandle();
      vi.mocked(handle.reconcileLocal).mockImplementation(() => { clock.mockReturnValue(Date.now() + 700); });
      const result = render(handle);
      let sends: Array<Promise<unknown>> = [];
      await act(async () => { sends = [result.current.send({ text: "one" }), result.current.send({ text: "two" })]; await Promise.resolve(); });
      clock.mockReturnValue(now + 3_000);
      await act(async () => { answerFirst({ id: 1, media: [] } as unknown as OFMessage); await Promise.all(sends); });
      const [second, first] = sendEvents().filter((e) => e.phase === "done");
      expect(first.meta).toMatchObject({ queueMs: 0, netMs: 3_000, reconcileMs: 700, totalMs: 3_700 });
      expect(second.meta).toMatchObject({ queueMs: 0, queueOn: "post", netMs: 4_200, reconcileMs: 700, totalMs: 4_900 });
      expect(first.meta).not.toHaveProperty("queueOn");
      for (const f of ["holdMs", "preIdbMs", "postIdbMs", "path"]) expect(second.meta).not.toHaveProperty(f);
    } finally {
      clock.mockRestore();
    }
  });

  it("an upload wait stays out of queueMs", async () => {
    const now = 1_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    try {
      let land!: (m: VaultMedia[]) => void;
      const done = new Promise<VaultMedia[]>((r) => { land = r; });
      const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
      const result = render();
      await act(async () => {
        await result.current.send({ text: "pic", uploads: [{ file, previewUrl: null, done, cancel: () => {} }] });
      });
      clock.mockReturnValue(now + 4_000);
      await act(async () => { land([{ id: 5, type: "photo", files: null }]); await done; });
      await act(async () => { await Promise.resolve(); });
      const del = sendEvents().find((e) => e.phase === "done")!;
      expect(del.meta).toMatchObject({ uploadWaitMs: 4_000, queueMs: 0, netMs: 0, reconcileMs: 0 });
    } finally {
      clock.mockRestore();
    }
  });

  it("a send that fails on the wire logs netMs and no reconcileMs", async () => {
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "no" } }));
    const result = render();
    await act(async () => { await result.current.send({ text: "x" }); });
    const errEv = sendEvents().find((e) => e.phase === "error")!;
    expect(errEv.meta).toMatchObject({ netMs: expect.any(Number), queueMs: expect.any(Number) });
    expect(errEv.meta).not.toHaveProperty("reconcileMs");
  });

  it("carries the input delay noted at the click to the done row", async () => {
    const origin = vi.spyOn(performance, "timeOrigin", "get").mockReturnValue(0);
    onTestFinished(() => origin.mockRestore());
    const clickedAt = Date.now();
    noteSendInput(clickedAt, clickedAt - 40);
    const result = render();
    await act(async () => { await result.current.send({ text: "hi", clickedAt }); });
    const [req, done] = sendEvents();
    expect(req).toMatchObject({ phase: "requested" });
    expect(req.opId).toMatch(/^chat\.send:/);
    expect(done).toMatchObject({ opId: req.opId, phase: "done", meta: { inputDelayMs: 40 } });
  });

  it.each(["markSendQueued", "markSendAnswered"])("a throw at %s leaves the send delivered and confirmed", async (mark) => {
    const real = Date.now.bind(Date);
    let thrown = 0;
    const clock = vi.spyOn(Date, "now").mockImplementation(() => {
      if (new Error().stack?.includes(mark)) { thrown += 1; throw new Error("clock broke"); }
      return real();
    });
    onTestFinished(() => clock.mockRestore());
    const handle = stubHandle();
    const result = render(handle);
    let outcome: Awaited<ReturnType<typeof result.current.send>>;
    await act(async () => { outcome = await result.current.send({ text: "hi" }); });
    expect(outcome!).toMatchObject({ failure: null });
    expect(handle.reconcileLocal).toHaveBeenCalledTimes(1);
    expect(handle.failLocal).not.toHaveBeenCalled();
    expect(sendEvents().map((e) => e.phase)).toEqual(["requested", "done"]);
    expect(sendEvents()[1].meta).toMatchObject({ confirmed: true });
    expect(thrown).toBeGreaterThan(0);
  });

  it("a throw at markMediaWait leaves an upload send delivered and confirmed", async () => {
    const real = Date.now.bind(Date);
    let thrown = 0;
    const clock = vi.spyOn(Date, "now").mockImplementation(() => {
      if (new Error().stack?.includes("markMediaWait")) { thrown += 1; throw new Error("clock broke"); }
      return real();
    });
    onTestFinished(() => clock.mockRestore());
    const handle = stubHandle();
    const result = render(handle);
    const file = new File(["x"], "a.jpg", { type: "image/jpeg" });
    await act(async () => {
      const s = (await result.current.send({
        text: "pic", uploads: [{ file, previewUrl: null, done: Promise.resolve([{ id: 5, type: "photo", files: null }]), cancel: () => {} }],
      }))!;
      await s.settled;
    });
    expect(relay.post).toHaveBeenCalledTimes(1);
    expect(handle.reconcileLocal).toHaveBeenCalledTimes(1);
    expect(sendEvents().map((e) => e.phase)).toEqual(["requested", "done"]);
    expect(sendEvents()[1].meta).toMatchObject({ confirmed: true });
    expect(sendEvents()[1].meta).not.toHaveProperty("mediaWaitMs");
    expect(thrown).toBe(2);
  });

  it("a failed POST ends netMs at the wire failure, not after error handling", async () => {
    const now = 1_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    onTestFinished(() => clock.mockRestore());
    const warn = vi.spyOn(console, "warn").mockImplementation(() => { clock.mockReturnValue(now + 2_500); });
    onTestFinished(() => warn.mockRestore());
    vi.mocked(relay.post).mockImplementationOnce(() => {
      clock.mockReturnValue(now + 2_000);
      return Promise.reject(new RelayError(400, { detail: { message: "no" } }));
    });
    const result = render();
    await act(async () => { await result.current.send({ text: "x" }); });
    expect(sendEvents().find((e) => e.phase === "error")!.meta).toMatchObject({ netMs: 2_000, totalMs: 2_500 });
  });

  it("Retry is a new telemetry attempt but keeps the send X-Op-Id", async () => {
    const result = render();
    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "no" } }));
    let tempId = 0;
    await act(async () => { tempId = (await result.current.send({ text: "again" }))!.tempId; });
    await act(async () => { await result.current.retry(tempId); });
    const ev = sendEvents();
    expect(ev.map((e) => e.phase)).toEqual(["requested", "error", "requested", "done"]);
    expect(ev[2].opId).not.toBe(ev[0].opId);
    expect(ev[3].opId).toBe(ev[2].opId);
    expect(ev[2].meta).toMatchObject({ retry: true });
    const ops = vi.mocked(relay.post).mock.calls.map(([, , ctx]) => ctx?.opId);
    expect(ops[1]).toBe(ops[0]);
  });
});

describe("useSendInflight", () => {
  it("tracks inflight sends per (accountId, fanId), never re-renders other chats, counts down on failure, and sends once per call", async () => {
    const pending: Array<{ resolve: (v: unknown) => void; reject: (e: unknown) => void }> = [];
    const answers = vi.mocked(relay.post).getMockImplementation()!;
    vi.mocked(relay.post).mockImplementation((path: string) =>
      path.endsWith("/messages")
        ? new Promise((resolve, reject) => { pending.push({ resolve, reject }); })
        : Promise.resolve({}));

    let otherFanRenders = 0;
    let otherAcctRenders = 0;
    const sender = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle() }),
      { wrapper },
    );
    const sameChat = renderHook(
      ({ accountId, fanId }: { accountId: string | null; fanId: number | null }) => useSendInflight(accountId, fanId),
      { initialProps: { accountId: ACCT, fanId: FAN } },
    );
    const otherFan = renderHook(() => {
      otherFanRenders++;
      return useSendInflight(ACCT, OTHER);
    });
    const otherAcct = renderHook(() => {
      otherAcctRenders++;
      return useSendInflight("acct2", FAN);
    });

    otherFanRenders = 0;
    otherAcctRenders = 0;
    expect(sameChat.result.current).toBe(0);
    expect(otherFan.result.current).toBe(0);
    expect(otherAcct.result.current).toBe(0);

    let first!: Promise<unknown>;
    let second!: Promise<unknown>;
    try {
      await act(async () => {
        first = sender.result.current.send({ text: "first" });
        second = sender.result.current.send({ text: "second" });
        await new Promise((r) => setTimeout(r, 0));
      });

      expect(sameChat.result.current).toBe(2);
      expect(otherFan.result.current).toBe(0);
      expect(otherAcct.result.current).toBe(0);
      expect(otherFanRenders).toBe(0);
      expect(otherAcctRenders).toBe(0);

      sameChat.rerender({ accountId: ACCT, fanId: OTHER });
      expect(sameChat.result.current).toBe(0);
      sameChat.rerender({ accountId: ACCT, fanId: FAN });
      expect(sameChat.result.current).toBe(2);

      expect(pending).toHaveLength(2);
      await act(async () => {
        pending.shift()!.reject(new RelayError(400, { detail: { message: "rejected" } }));
        await first;
      });
      expect(sameChat.result.current).toBe(1);

      await act(async () => {
        pending.shift()!.resolve({ id: 701, media: [] });
        await second;
      });
      expect(sameChat.result.current).toBe(0);
      expect(otherFanRenders).toBe(0);
      expect(otherAcctRenders).toBe(0);
      const posts = chatPosts();
      expect(posts).toHaveLength(2);
      expect(posts[0][2]?.opId).not.toBe(posts[1][2]?.opId);
    } finally {
      while (pending.length > 0) pending.shift()!.reject(new Error("cleanup"));
      vi.mocked(relay.post).mockImplementation(answers);
    }
  });
});

describe("useSendMessage onSettled uncertain status", () => {
  it("reports uncertain on a 502 and on retry of an uncertain entry without re-posting, and failed on a 400", async () => {
    const onSettled = vi.fn();
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle(), onSettled }),
      { wrapper },
    );

    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(502, "Bad Gateway"));
    let uncertainTempId = 0;
    await act(async () => { uncertainTempId = (await result.current.send({ text: "lost ack" }))!.tempId; });
    await act(async () => { await Promise.resolve(); });
    expect(onSettled).toHaveBeenLastCalledWith("uncertain");

    await act(async () => { await result.current.retry(uncertainTempId); });
    expect(onSettled).toHaveBeenLastCalledWith("uncertain");
    expect(relay.post).toHaveBeenCalledTimes(1);

    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "OF said no" } }));
    await act(async () => { await result.current.send({ text: "refused" }); });
    await act(async () => { await Promise.resolve(); });
    expect(onSettled).toHaveBeenLastCalledWith("failed");
  });

  it("reports uncertain when retry is blocked by an uncertain script step", async () => {
    const onSettled = vi.fn();
    const script = { scriptId: "uncertain-test-99001", scriptStep: 1 };
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, fromUserId: 100, fromUserName: "you", hookHandle: stubHandle(), onSettled }),
      { wrapper },
    );

    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(400, { detail: { message: "OF said no" } }));
    let retryableTempId = 0;
    await act(async () => { retryableTempId = (await result.current.send({ text: "step", script }))!.tempId; });
    await act(async () => { await Promise.resolve(); });
    expect(onSettled).toHaveBeenLastCalledWith("failed");

    vi.mocked(relay.post).mockRejectedValueOnce(new RelayError(502, "Bad Gateway"));
    await act(async () => { await result.current.send({ text: "step", script }); });
    await act(async () => { await Promise.resolve(); });
    expect(onSettled).toHaveBeenLastCalledWith("uncertain");

    onSettled.mockClear();
    await act(async () => { await result.current.retry(retryableTempId); });
    expect(onSettled).toHaveBeenCalledWith("uncertain");
    expect(relay.post).toHaveBeenCalledTimes(2);
  });

  it.each([
    ["a lost answer", new TypeError("Failed to fetch"), "uncertain"],
    ["a refusal", new RelayError(400, { detail: { message: "OF said no" } }), "failed"],
  ] as const)("a schedule ending in %s reports its outcome and still throws", async (_name, error, status) => {
    const onSettled = vi.fn();
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle(), onSettled }), { wrapper },
    );
    vi.mocked(relay.post).mockRejectedValueOnce(error);
    await act(async () => {
      await expect(result.current.send({ text: "later", scheduledAt: new Date(Date.now() + 60_000).toISOString() })).rejects.toBe(error);
    });
    expect(onSettled.mock.calls).toEqual([[status]]);
  });

  it("a schedule refused before any request reports failed", async () => {
    const onSettled = vi.fn();
    const { result } = renderHook(
      () => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle(), onSettled }), { wrapper },
    );
    const uploads = [{ file: new File(["x"], "a.jpg"), previewUrl: null, done: Promise.resolve([]), cancel: () => {} }];
    await act(async () => {
      await expect(result.current.send({ text: "", uploads, scheduledAt: new Date(Date.now() + 60_000).toISOString() })).rejects.toThrow();
    });
    expect(onSettled.mock.calls).toEqual([["failed"]]);
  });
});

it("stamps the bubble with server time when the PC clock is off", async () => {
  setRelayOffset(10 * 60_000);
  try {
    const hookHandle = stubHandle();
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle }), { wrapper });
    await act(async () => { await result.current.send({ text: "hi" }); });
    const bubble = vi.mocked(hookHandle.appendLocal).mock.calls[0][0];
    expect(Math.abs(Date.parse(bubble.createdAt) - relayNow())).toBeLessThan(5_000);
  } finally {
    setRelayOffset(0);
  }
});
