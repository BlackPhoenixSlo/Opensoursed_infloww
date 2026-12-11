import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { useSendMessage } from "@/hooks/useSendMessage";
import { discardQueued, savedOutbox, sendVia, setOutboxPrincipal, warmOutbox } from "@/lib/outboxFlusher";
import { RelayError, type OFMessage } from "@/lib/relay";
import type { StoredRow } from "@/lib/outboxStore";

const who = vi.hoisted(() => ({ user: { user_id: "u1", username: "a" } as { user_id: string; username: string } | null }));
const outbox = vi.hoisted(() => ({
  saved: [] as unknown[],
  wait: null as Promise<unknown> | null,
}));
vi.mock("@/lib/outboxFlusher", () => ({
  savedOutbox: vi.fn(async () => outbox.saved),
  adoptOutbox: vi.fn(() => outbox.wait),
  discardQueued: vi.fn(async () => true),
  isOutboxDeleted: (e: unknown) => (e as { deleted?: boolean } | null)?.deleted === true,
  isOutboxNotSent: (e: unknown) => (e as { notSent?: boolean } | null)?.notSent === true,
  isOutboxCheckChat: (e: unknown) => (e as { checkChat?: boolean } | null)?.checkChat === true,
  sendVia: vi.fn((_send: unknown, post: () => Promise<unknown>) => post()),
  setOutboxPrincipal: vi.fn(),
  warmOutbox: vi.fn(async () => {}),
}));
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/relay")>(),
  relay: { get: vi.fn(), uploadFile: vi.fn(), post: vi.fn(() => Promise.resolve({ id: 999, media: [] })) },
}));
vi.mock("@/lib/events", () => ({ eventBus: { isConnected: () => false, onStateChange: () => () => {} } }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: { id: 3 } }) }));
vi.mock("@/contexts/UserContext", () => ({ useOptionalUser: () => ({ user: who.user }) }));
vi.mock("@/contexts/ChatterContext", () => ({
  useOptionalChatter: () => ({ chatter: { chatter_id: "c1" }, accounts: [{ account_id: "acct1", owner_id: "agA" }] }),
}));

const ACCT = "acct1";
const FAN = 42;
const BODY = { text: "hey", locked_text: false, price: 0, media_files: [7], reply_to_message_id: 5 };
const ROW: StoredRow = {
  opId: "op1", fan: `${ACCT}:${FAN}`, principal: "u1:3", createdAt: Date.parse("2026-12-10T10:00:00Z"), status: "queued",
  request: { accountId: ACCT, fanId: String(FAN), employeeId: 3, agency: "u1", body: JSON.stringify(BODY) },
};

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

type Handle = Parameters<typeof useSendMessage>[0]["hookHandle"];
const stubHandle = () => ({
  appendLocal: vi.fn(), reconcileLocal: vi.fn(), failLocal: vi.fn(), queueLocal: vi.fn(), dropLocal: vi.fn(),
}) as unknown as Handle;

function deferred() {
  let resolve!: (v: unknown) => void, reject!: (e: unknown) => void;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

async function reloaded() {
  const d = deferred();
  outbox.saved = [ROW];
  outbox.wait = d.promise;
  const handle = stubHandle();
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  const shown = vi.mocked(handle.appendLocal).mock.calls[0]?.[0] as OFMessage | undefined;
  return { handle, result, d, tempId: shown?._tempId as number, shown };
}

const flush = () => act(async () => { for (let i = 0; i < 5; i++) await Promise.resolve(); });

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
});
afterEach(() => {
  cleanup(); vi.clearAllMocks(); outbox.saved = []; outbox.wait = null; who.user = { user_id: "u1", username: "a" };
});

describe("outbox principal", () => {
  it("a chatter session (no owner user) still saves sends to the outbox", async () => {
    who.user = null;
    renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    await flush();
    expect(setOutboxPrincipal).toHaveBeenLastCalledWith("chatter:c1:3");
  });

  it.each<[string, { user_id: string; username: string } | null, string, string | null]>([
    ["owner → the owner's agency", { user_id: "u1", username: "a" }, ACCT, "u1"],
    ["chatter → the agency that owns this Creator", null, ACCT, "agA"],
    ["chatter, Creator not in the chatter's list → no agency (direct send)", null, "other", null],
  ])("each saved send names the agency it is for: %s", async (_, user, account, agency) => {
    who.user = user;
    const { result } = renderHook(() => useSendMessage({ accountId: account, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    await flush();
    await act(async () => { await result.current.send({ text: "hi", attached: [] }); });
    expect(vi.mocked(sendVia).mock.calls[0]?.[0]).toMatchObject({ accountId: account, agency });
  });
});

describe("outbox effect", () => {
  it("re-renders with a new hook handle each time do not re-read the outbox or re-probe the Cell", async () => {
    const { rerender } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: stubHandle() }), { wrapper });
    await flush();
    for (let i = 0; i < 5; i++) rerender();
    await flush();
    expect(savedOutbox).toHaveBeenCalledTimes(1);
    expect(warmOutbox).toHaveBeenCalledTimes(1);
    expect(setOutboxPrincipal).toHaveBeenCalledTimes(1);
  });
});

describe("after a reload, saved sends for this fan come back as Waiting to send", () => {
  it("rebuilds the bubble from the saved row and marks it queued", async () => {
    const { handle, shown, tempId } = await reloaded();
    expect(shown).toMatchObject({ text: "hey", _pending: true, replyToMessageId: 5, createdAt: "2026-12-10T10:00:00.000Z" });
    expect(shown?.media?.map((m) => m.id)).toEqual([7]);
    expect(handle.queueLocal).toHaveBeenCalledWith(tempId);
  });

  it("sent → the bubble becomes the server message", async () => {
    const { handle, d, tempId } = await reloaded();
    d.resolve({ id: 55, text: "hey", media: [] });
    await flush();
    expect(handle.reconcileLocal).toHaveBeenCalledWith(tempId, { id: 55, text: "hey", media: [] });
  });

  it("check the chat → the bubble shows may-have-sent, no Retry", async () => {
    const { handle, d, tempId, result } = await reloaded();
    d.reject(Object.assign(new Error("May have sent — check the chat"), { checkChat: true }));
    await flush();
    expect(vi.mocked(handle.failLocal).mock.calls[0]).toEqual([tempId, expect.objectContaining({ uncertain: true })]);
    expect(vi.mocked(handle.failLocal).mock.calls[0][1]).not.toHaveProperty("updating");
    await expect(result.current.retry(tempId)).resolves.toMatchObject({ sent: false, failure: { uncertain: true } });
  });

  it("not sent → the bubble shows the server's reason", async () => {
    const { handle, d, tempId } = await reloaded();
    d.reject(new RelayError(400, { detail: { message: "media gone" } }));
    await flush();
    expect(vi.mocked(handle.failLocal).mock.calls[0][0]).toBe(tempId);
    expect(vi.mocked(handle.failLocal).mock.calls[0][1]).not.toMatchObject({ uncertain: true });
  });

  it("not sent with no server answer → retryable failure, not may-have-sent", async () => {
    const { handle, d, tempId } = await reloaded();
    d.reject(Object.assign(new Error("Not sent: the server stayed unavailable"), { notSent: true }));
    await flush();
    expect(vi.mocked(handle.failLocal).mock.calls[0]).toEqual([tempId, { reason: "Not sent: the server stayed unavailable" }]);
  });

  it("deleted in another tab → the bubble goes away", async () => {
    const { handle, d, tempId } = await reloaded();
    d.reject({ deleted: true });
    await flush();
    expect(handle.dropLocal).toHaveBeenCalledWith(tempId);
  });
});

describe("deleting a Waiting to send bubble", () => {
  it.each<[string, () => Promise<boolean>, boolean]>([
    ["row deleted", async () => true, true],
    ["row already flushing", async () => false, false],
    ["IndexedDB delete aborted", async () => { throw new Error("abort"); }, false],
  ])("%s → bubble dropped: %s", async (_, answer, dropped) => {
    const { handle, tempId, result } = await reloaded();
    vi.mocked(discardQueued).mockImplementationOnce(answer);
    act(() => { result.current.cancelOptimistic(tempId); });
    await flush();
    expect(discardQueued).toHaveBeenCalledWith("op1");
    expect(vi.mocked(handle.dropLocal).mock.calls.some(([t]) => t === tempId)).toBe(dropped);
  });

  it("server may be sending → Discard keeps the bubble and it turns may-have-sent", async () => {
    const { handle, tempId, result, d } = await reloaded();
    vi.mocked(discardQueued).mockImplementationOnce(async () => {
      d.reject(Object.assign(new Error("May have sent — check the chat"), { checkChat: true }));
      return false;
    });
    act(() => { result.current.cancelOptimistic(tempId); });
    await flush();
    expect(vi.mocked(handle.dropLocal).mock.calls.some(([t]) => t === tempId)).toBe(false);
    expect(vi.mocked(handle.failLocal).mock.calls[0]).toEqual([tempId, expect.objectContaining({ uncertain: true })]);
  });
});

describe("a live send the outbox queues", () => {
  async function queuedSend() {
    const d = deferred();
    vi.mocked(sendVia).mockImplementationOnce((_send, _post, onQueued) => { onQueued(); return d.promise as never; });
    const handle = stubHandle();
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
    await flush();
    act(() => { void result.current.send({ text: "hi" }); });
    await flush();
    const tempId = (vi.mocked(handle.appendLocal).mock.calls[0][0] as OFMessage)._tempId as number;
    return { handle, result, d, tempId };
  }

  it("shows Waiting to send, no red", async () => {
    const { handle, tempId } = await queuedSend();
    expect(handle.queueLocal).toHaveBeenCalledWith(tempId);
    expect(handle.failLocal).not.toHaveBeenCalled();
  });

  it.each<[string, boolean, boolean]>([
    ["row mid-flush → bubble kept", false, false],
    ["row deleted → bubble dropped", true, true],
  ])("Discard: %s", async (_, deleted, dropped) => {
    const { handle, result, tempId } = await queuedSend();
    vi.mocked(discardQueued).mockImplementationOnce(async () => deleted);
    act(() => { result.current.cancelOptimistic(tempId); });
    await flush();
    expect(vi.mocked(handle.dropLocal).mock.calls.some(([t]) => t === tempId)).toBe(dropped);
  });
});
