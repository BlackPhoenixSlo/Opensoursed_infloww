import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { useSendMessage } from "@/hooks/useSendMessage";
import { fanSentKey } from "@/hooks/useSavedReplies";
import { adoptOutbox, discardQueued, holdOutbox, savedOutbox, setOutboxPrincipal, warmOutbox } from "@/lib/outboxFlusher";
import { relay, type OFMessage } from "@/lib/relay";
import type { FanId } from "@/lib/fanId";

const stalled = vi.hoisted(() => () => new Promise<never>(() => {}));
vi.mock("@/lib/outboxFlusher", () => ({
  savedOutbox: vi.fn(async () => []),
  adoptOutbox: vi.fn(() => null),
  discardQueued: vi.fn(async () => true),
  holdOutbox: vi.fn(async () => null),
  isOutboxDeleted: () => false,
  isOutboxNotSent: () => false,
  isOutboxCheckChat: () => false,
  setOutboxPrincipal: vi.fn(),
  warmOutbox: vi.fn(async () => {}),
}));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/relay")>(),
  relay: { get: vi.fn(), uploadFile: vi.fn(), post: vi.fn(() => Promise.resolve({ id: 999, media: [] })) },
}));
vi.mock("@/lib/events", () => ({ eventBus: { isConnected: () => false, onStateChange: () => () => {} } }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: { id: 3 } }) }));
vi.mock("@/contexts/UserContext", () => ({ useOptionalUser: () => ({ user: { user_id: "u1", username: "a" } }) }));

const ACCT = "acct1";
const FAN = 42;

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

type Handle = Parameters<typeof useSendMessage>[0]["hookHandle"];
const stubHandle = () => ({
  appendLocal: vi.fn(), reconcileLocal: vi.fn(), failLocal: vi.fn(), queueLocal: vi.fn(), dropLocal: vi.fn(),
}) as unknown as Handle;

const outboxCalls = () => [holdOutbox, savedOutbox, warmOutbox, adoptOutbox, discardQueued, setOutboxPrincipal]
  .reduce((n, fn) => n + vi.mocked(fn).mock.calls.length, 0);
const msgPosts = () => vi.mocked(relay.post).mock.calls.filter(([p]) => String(p).endsWith("/messages"));
const flush = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); });

let locks: ReturnType<typeof vi.fn>;
let idbOpen: ReturnType<typeof vi.fn>;
beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  locks = vi.fn(stalled);
  idbOpen = vi.fn();
  vi.stubGlobal("navigator", { ...navigator, locks: { request: locks } });
  vi.stubGlobal("indexedDB", { open: idbOpen });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

describe("a text send never touches the outbox", () => {
  it("posts straight away with no outbox, IndexedDB or Web Lock call, and send() settles on the POST alone", async () => {
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    let outcome: Awaited<ReturnType<typeof result.current.send>>;
    await act(async () => { outcome = await result.current.send({ text: "hi" }); });
    expect(outcome!.failure).toBeNull();
    expect(msgPosts()).toHaveLength(1);
    expect(msgPosts()[0][2]).toMatchObject({ opId: expect.any(String) });
    expect([outboxCalls(), locks.mock.calls.length, idbOpen.mock.calls.length]).toEqual([0, 0, 0]);
  });

  it("send() takes no saved-copy callback, so the composer has nothing to wait on", () => {
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    expect(result.current.send.length).toBe(1);
  });
});

describe("opening and switching chats", () => {
  it("reads and warms no outbox", async () => {
    const handle = stubHandle();
    const { rerender } = renderHook(
      ({ fanId }: { fanId: FanId }) => useSendMessage({ accountId: ACCT, fanId, hookHandle: handle }),
      { wrapper, initialProps: { fanId: FAN } },
    );
    for (const fanId of [7, 8, FAN]) rerender({ fanId });
    await flush();
    expect([outboxCalls(), locks.mock.calls.length, idbOpen.mock.calls.length]).toEqual([0, 0, 0]);
  });
});

describe("same-fan order", () => {
  it("the 2nd POST waits for the 1st and starts as soon as the 1st returns, before its reconcile work settles", async () => {
    let finish!: (v: unknown) => void;
    let idbDeleted!: () => void;
    const idbDelete = new Promise<void>((resolve) => { idbDeleted = resolve; });
    vi.mocked(holdOutbox).mockImplementation(async () => ({
      send: async <T,>(_body: string, post: () => Promise<T>) => { const r = await post(); await idbDelete; return r; },
      cancel: async () => {}, uploadFailed: async () => {}, end: () => {},
    }));
    vi.mocked(relay.post).mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const handle = stubHandle();
    const order: string[] = [];
    vi.mocked(handle.reconcileLocal).mockImplementation((tempId) => { order.push(`reconcile ${tempId}`); });
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
    await act(async () => {
      void result.current.send({ text: "first" });
      void result.current.send({ text: "second" });
    });
    await flush();
    expect(msgPosts().map(([, b]) => (b as { text: string }).text)).toEqual(["first"]);
    await act(async () => { finish({ id: 1001, media: [] }); });
    const posted = msgPosts().map(([, b]) => (b as { text: string }).text);
    await act(async () => { idbDeleted(); });
    expect(posted).toEqual(["first", "second"]);
    expect(order).toHaveLength(2);
  });
});

describe("Saved list refresh", () => {
  it.each([[undefined, false], [9, true]])("savedReplyId %s → fan's sent-scripts refreshed: %s", async (savedReplyId, refreshed) => {
    const key = fanSentKey(ACCT, FAN);
    client.setQueryData(key, []);
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    await act(async () => { await result.current.send({ text: "hi", savedReplyId }); });
    expect(client.getQueryState(key)?.isInvalidated).toBe(refreshed);
  });
});

describe("delivered upload previews", () => {
  const upload = (previewUrl: string) => ({
    file: new File(["x"], "a.png", { type: "image/png" }), previewUrl,
    done: Promise.resolve([{ id: 5, type: "photo" as const, files: null, _localPreview: previewUrl }]),
  });

  it.each([
    ["server media has its own URLs → blob revoked", { files: { thumb: { url: "https://cdn/x" }, source: { url: "https://cdn/x" } } }, true],
    ["server media has no URL yet (bubble still shows the blob) → kept", { files: null }, false],
  ])("%s", async (_label, serverMedia, revoked) => {
    const revoke = vi.fn();
    vi.stubGlobal("URL", Object.assign(Object.create(URL), { revokeObjectURL: revoke, createObjectURL: vi.fn() }));
    const handle = stubHandle();
    const key = ["messages", ACCT, FAN];
    vi.mocked(handle.appendLocal).mockImplementation((m: OFMessage) => {
      client.setQueryData<OFMessage[]>(key, (prev = []) => [...prev.filter((x) => x._tempId !== m._tempId), m]);
    });
    vi.mocked(handle.reconcileLocal).mockImplementation((tempId: number, server: OFMessage) => {
      client.setQueryData<OFMessage[]>(key, (prev = []) => prev.map((m) => {
        if (m._tempId !== tempId) return m;
        const media = server.media.map((sm, i) => (sm.files ? sm : { ...sm, files: m.media[i]?.files }));
        return { ...server, media, _tempId: tempId, _pending: false } as OFMessage;
      }));
    });
    vi.mocked(relay.post).mockResolvedValueOnce({ id: 1002, media: [{ id: 5, type: "photo", ...serverMedia }] });
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
    await act(async () => {
      const outcome = await result.current.send({ text: "pic", uploads: [upload("blob:p1") as never] });
      await outcome!.settled;
    });
    expect(revoke.mock.calls.some(([u]) => u === "blob:p1")).toBe(revoked);
  });
});
