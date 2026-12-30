import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { learnSendOrder, useSendMessage } from "@/hooks/useSendMessage";
import { useUnsendMessage } from "@/hooks/useUnsendMessage";
import { fanSentKey } from "@/hooks/useSavedReplies";
import { relay, type OFMessage } from "@/lib/relay";
import type { FanId } from "@/lib/fanId";

const stalled = vi.hoisted(() => () => new Promise<never>(() => {}));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/relay")>(),
  relay: { delete: vi.fn(), get: vi.fn(), uploadFile: vi.fn(), post: vi.fn(() => Promise.resolve({ id: 999, media: [] })) },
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
  appendLocal: vi.fn(), reconcileLocal: vi.fn(), failLocal: vi.fn(), dropLocal: vi.fn(),
}) as unknown as Handle;

const msgPosts = () => vi.mocked(relay.post).mock.calls.filter(([p]) => String(p).endsWith("/messages"));
const flush = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); });

let locks: ReturnType<typeof vi.fn>;
let idbOpen: ReturnType<typeof vi.fn>;
beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  locks = vi.fn(stalled);
  idbOpen = vi.fn();
  learnSendOrder(ACCT, true);
  vi.stubGlobal("navigator", { ...navigator, locks: { request: locks } });
  vi.stubGlobal("indexedDB", { open: idbOpen });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); vi.unstubAllGlobals(); });

describe("a text send never touches IndexedDB or Web Locks", () => {
  it("posts straight away with no IndexedDB or Web Lock call, and send() settles on the POST alone", async () => {
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    let outcome: Awaited<ReturnType<typeof result.current.send>>;
    await act(async () => { outcome = await result.current.send({ text: "hi" }); });
    expect(outcome!.failure).toBeNull();
    expect(msgPosts()).toHaveLength(1);
    expect(msgPosts()[0][2]).toMatchObject({ opId: expect.any(String) });
    expect([locks.mock.calls.length, idbOpen.mock.calls.length]).toEqual([0, 0]);
  });

  it("send() takes no saved-copy callback, so the composer has nothing to wait on", () => {
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    expect(result.current.send.length).toBe(1);
  });
});

describe("opening and switching chats", () => {
  it("opens no IndexedDB and takes no Web Lock", async () => {
    const handle = stubHandle();
    const { rerender } = renderHook(
      ({ fanId }: { fanId: FanId }) => useSendMessage({ accountId: ACCT, fanId, hookHandle: handle }),
      { wrapper, initialProps: { fanId: FAN } },
    );
    for (const fanId of [7, 8, FAN]) rerender({ fanId });
    await flush();
    expect([locks.mock.calls.length, idbOpen.mock.calls.length]).toEqual([0, 0]);
  });
});

describe("same-fan order", () => {
  const texts = () => msgPosts().map(([, b]) => (b as { text: string }).text);
  it.each([
    ["returns", (f: { ok: (v: unknown) => void }) => f.ok({ id: 1001, media: [] })],
    ["fails", (f: { no: (e: unknown) => void }) => f.no(new Error("refused"))],
  ] as const)("the 2nd POST goes before the 1st answers and names it; once the 1st %s nothing names it", async (_n, end) => {
    const first = { ok: (_v: unknown) => {}, no: (_e: unknown) => {} };
    vi.mocked(relay.post).mockImplementationOnce(() => new Promise((ok, no) => { first.ok = ok; first.no = no; }));
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    await act(async () => {
      void result.current.send({ text: "first" });
      void result.current.send({ text: "second" });
    });
    await flush();
    expect(texts()).toEqual(["first", "second"]);
    const [[, , one], [, , two]] = msgPosts();
    expect(two?.afterOp).toBe(one?.opId);
    await act(async () => { end(first as never); });
    await act(async () => { await result.current.send({ text: "third" }); });
    expect(msgPosts()[2][2]?.afterOp).toBeUndefined();
    expect([locks.mock.calls.length, idbOpen.mock.calls.length]).toEqual([0, 0]);
  });

  it("another fan's POST does not wait", async () => {
    vi.mocked(relay.post).mockImplementationOnce(stalled);
    const { result, rerender } = renderHook(
      ({ fanId }: { fanId: FanId }) => useSendMessage({ accountId: ACCT, fanId, hookHandle: stubHandle() }),
      { wrapper, initialProps: { fanId: 77 } },
    );
    await act(async () => { void result.current.send({ text: "first" }); });
    rerender({ fanId: 78 });
    await act(async () => { void result.current.send({ text: "other fan" }); });
    await flush();
    expect(texts()).toEqual(["first", "other fan"]);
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
    ["server media has no URL yet → kept while the bubble shows the blob, revoked once OF's URL is in", { files: null }, false],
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
    const freed = () => revoke.mock.calls.some(([u]) => u === "blob:p1");
    expect(freed()).toBe(revoked);
    client.setQueryData(key, [{ id: 1002, media: [{ id: 5, type: "photo", files: { thumb: { url: "https://cdn/x" } } }] }]);
    expect(freed()).toBe(true);
  });

  it("a refused unsend puts the bubble back with a live preview", async () => {
    const revoke = vi.fn();
    vi.stubGlobal("URL", Object.assign(Object.create(URL), { revokeObjectURL: revoke, createObjectURL: vi.fn() }));
    const key = ["messages", ACCT, FAN];
    client.setQueryData<OFMessage[]>(key, []);
    const handle = stubHandle();
    vi.mocked(handle.reconcileLocal).mockImplementation((tempId: number, server: OFMessage) => {
      const files = { thumb: { url: "blob:p1" } };
      client.setQueryData(key, [{ ...server, media: [{ id: 5, type: "photo", files }], _tempId: tempId }]);
    });
    vi.mocked(relay.post).mockResolvedValueOnce({ id: 1002, media: [{ id: 5, type: "photo", files: null }] });
    vi.mocked(relay.delete).mockRejectedValueOnce(new Error("refused"));
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
    await act(async () => {
      const outcome = await result.current.send({ text: "pic", uploads: [upload("blob:p1") as never] });
      await outcome!.settled;
    });
    const unsend = renderHook(() => useUnsendMessage(ACCT, FAN), { wrapper });
    await act(async () => { await unsend.result.current.unsendOne(client.getQueryData<OFMessage[]>(key)![0]).catch(() => null); });
    expect(JSON.stringify(client.getQueryData(key))).toContain("blob:p1");
    expect(revoke.mock.calls.flat()).not.toContain("blob:p1");
  });
});
