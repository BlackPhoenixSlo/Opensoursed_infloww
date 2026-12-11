import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { useSendMessage } from "@/hooks/useSendMessage";
import { discardQueued, holdOutbox, savedOutbox, setOutboxPrincipal, warmOutbox, type OutboxHold } from "@/lib/outboxFlusher";
import { relay, RelayError, type OFMessage, type VaultMedia } from "@/lib/relay";
import { ATTACH_AGAIN_REASON, UNREACHABLE_REASON } from "@/lib/sendFailure";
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
  holdOutbox: vi.fn(async () => null),
  isOutboxDeleted: (e: unknown) => (e as { deleted?: boolean } | null)?.deleted === true,
  isOutboxNotSent: (e: unknown) => (e as { notSent?: boolean } | null)?.notSent === true,
  isOutboxCheckChat: (e: unknown) => (e as { checkChat?: boolean } | null)?.checkChat === true,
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

type FakeHold = OutboxHold & { [K in keyof OutboxHold]: ReturnType<typeof vi.fn> };
const fakeHold = () => ({
  send: vi.fn((_body: string, post: () => Promise<unknown>) => post()),
  cancel: vi.fn(async () => {}), uploadFailed: vi.fn(async () => {}), end: vi.fn(),
}) as unknown as FakeHold;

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
    expect(vi.mocked(holdOutbox).mock.calls[0]?.[0]).toMatchObject({ accountId: account, agency });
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

  it.each<[string, unknown, string]>([
    ["relay network error → friendly reason, not may-have-sent",
      { upstream_status: "network", upstream_body: "Failed to connect to px.example:8080" }, UNREACHABLE_REASON],
    ["OF refusal → its plain-text reason", { upstream_status: 400, upstream_body: "fan blocked you" }, "fan blocked you"],
  ])("not sent after a replay, %s", async (_, detail, reason) => {
    const { handle, d, tempId } = await reloaded();
    d.reject(Object.assign(new RelayError(502, { detail }), { notSent: true }));
    await flush();
    expect(vi.mocked(handle.failLocal).mock.calls[0][0]).toBe(tempId);
    expect(vi.mocked(handle.failLocal).mock.calls[0][1]).toMatchObject({ reason });
    expect(vi.mocked(handle.failLocal).mock.calls[0][1]?.uncertain).toBeUndefined();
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
    const held = fakeHold();
    held.send.mockImplementationOnce((_body: string, _post: unknown, onQueued: () => void) => { onQueued(); return d.promise; });
    vi.mocked(holdOutbox).mockResolvedValueOnce(held);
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

describe("a send is saved before it waits (reload keeps it)", () => {
  const textOf = (body: string) => (JSON.parse(body) as { text: string }).text;

  async function mounted() {
    const handle = stubHandle();
    const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
    await flush();
    return { handle, result };
  }

  it("2nd send to the same fan is saved while it waits behind the 1st POST, then sent through its saved row", async () => {
    const first = deferred();
    const one = fakeHold();
    one.send.mockImplementationOnce(() => first.promise);
    const held = fakeHold();
    vi.mocked(holdOutbox).mockResolvedValueOnce(one).mockResolvedValueOnce(held);
    const { result } = await mounted();
    act(() => { void result.current.send({ text: "one" }); });
    await flush();
    act(() => { void result.current.send({ text: "two" }); });
    await flush();
    const holds = vi.mocked(holdOutbox).mock.calls;
    expect(holds.map(([send, o]) => [textOf(send.body), o.uploading])).toEqual([["one", false], ["two", false]]);
    expect(holds[1][1].at).toBeGreaterThan(holds[0][1].at);
    expect(one.send).toHaveBeenCalledTimes(1);
    expect(held.send).not.toHaveBeenCalled();
    first.resolve({ id: 1, media: [] });
    await flush();
    expect(held.send).toHaveBeenCalledTimes(1);
    expect(textOf(held.send.mock.calls[0][0])).toBe("two");
    expect(held.end).toHaveBeenCalled();
  });

  function uploading(text = "pic") {
    const up = deferred();
    const upload = { file: new File(["x"], "a.png", { type: "image/png" }), previewUrl: null, done: up.promise as Promise<VaultMedia[]>, cancel: vi.fn() };
    return { up, input: { text, uploads: [upload] } };
  }

  it("send while a file uploads → saved as uploading with its text before the upload ends", async () => {
    const held = fakeHold();
    vi.mocked(holdOutbox).mockResolvedValueOnce(held);
    const { result } = await mounted();
    const { up, input } = uploading();
    act(() => { void result.current.send(input); });
    await flush();
    expect(vi.mocked(holdOutbox).mock.calls.map(([send, o]) => [textOf(send.body), o.uploading])).toEqual([["pic", true]]);
    expect(held.send).not.toHaveBeenCalled();
    up.resolve([{ id: 77, type: "photo", files: null }]);
    await flush();
    expect(JSON.parse(held.send.mock.calls[0][0])).toMatchObject({ text: "pic", media_files: [77] });
  });

  it("upload fails → saved row turns attach again, nothing sent", async () => {
    const held = fakeHold();
    vi.mocked(holdOutbox).mockResolvedValueOnce(held);
    const { result } = await mounted();
    const { up, input } = uploading();
    act(() => { void result.current.send(input); });
    await flush();
    up.reject(new Error("boom"));
    await flush();
    expect(held.uploadFailed).toHaveBeenCalledTimes(1);
    expect(held.send).not.toHaveBeenCalled();
  });

  it("discarded while uploading → saved row dropped, nothing sent", async () => {
    const held = fakeHold();
    vi.mocked(holdOutbox).mockResolvedValueOnce(held);
    const { result, handle } = await mounted();
    const { up, input } = uploading();
    act(() => { void result.current.send(input); });
    await flush();
    const tempId = (vi.mocked(handle.appendLocal).mock.calls[0][0] as OFMessage)._tempId as number;
    act(() => { result.current.cancelOptimistic(tempId); });
    up.resolve([{ id: 77, type: "photo", files: null }]);
    await flush();
    expect(held.cancel).toHaveBeenCalledTimes(1);
    expect(held.send).not.toHaveBeenCalled();
  });

  it.each(["uploading", "attach-again"] as const)("after a reload, a %s row shows attach again with its text; Retry sends nothing", async (status) => {
    outbox.saved = [{ ...ROW, status, request: { ...ROW.request, body: JSON.stringify({ text: "pic", locked_text: false, price: 0, media_files: [] }) } }];
    outbox.wait = new Promise(() => {});
    const { handle, result } = await mounted();
    const shown = vi.mocked(handle.appendLocal).mock.calls[0]?.[0] as OFMessage;
    expect(shown?.text).toBe("pic");
    const tempId = shown._tempId as number;
    expect(handle.queueLocal).not.toHaveBeenCalled();
    expect(vi.mocked(handle.failLocal).mock.calls[0]).toEqual([tempId, { reason: ATTACH_AGAIN_REASON }]);
    await act(async () => {
      await expect(result.current.retry(tempId)).resolves.toEqual({ sent: false, failure: { reason: ATTACH_AGAIN_REASON } });
    });
    expect(relay.post).not.toHaveBeenCalled();
  });

  it("send hands back this send's own save, before send() returns; a later send gets its own", async () => {
    const one = deferred();
    const two = deferred();
    vi.mocked(holdOutbox).mockReturnValueOnce(one.promise as Promise<OutboxHold | null>).mockReturnValueOnce(two.promise as Promise<OutboxHold | null>);
    const { result } = await mounted();
    const saved: Array<Promise<unknown>> = [];
    act(() => { void result.current.send({ text: "one" }, (p) => saved.push(p)); });
    expect(saved).toHaveLength(1);
    act(() => { void result.current.send({ text: "two" }, (p) => saved.push(p)); });
    let done = "";
    void saved[1].then(() => { done += "two"; });
    void saved[0].then(() => { done += "one"; });
    two.resolve(null);
    await flush();
    expect(done).toBe("two");
    one.resolve(null);
    await flush();
    expect(done).toBe("twoone");
  });

  it("IndexedDB unavailable (no hold) → posted direct as before", async () => {
    vi.mocked(holdOutbox).mockResolvedValueOnce(null);
    const { result } = await mounted();
    await act(async () => { await result.current.send({ text: "hi" }); });
    expect(vi.mocked(relay.post).mock.calls[0]?.[0]).toBe(`/api/of/v2/chats/${FAN}/messages`);
    expect(vi.mocked(relay.post).mock.calls[0]?.[1]).toMatchObject({ text: "hi" });
  });

  it("something throws after the hold is taken → the hold is still ended (op lock freed)", async () => {
    const held = fakeHold();
    vi.mocked(holdOutbox).mockResolvedValueOnce(held);
    const { result, handle } = await mounted();
    vi.mocked(handle.dropLocal).mockImplementationOnce(() => { throw new Error("render blew up"); });
    const { up, input } = uploading();
    let settled: Promise<unknown> = Promise.resolve();
    act(() => { void result.current.send(input).then((o) => { settled = o!.settled.catch(() => {}); }); });
    await flush();
    up.resolve([{ id: 77, type: "photo", files: null }]);
    await flush();
    await settled;
    expect(held.send).not.toHaveBeenCalled();
    expect(held.end).toHaveBeenCalled();
  });
});
