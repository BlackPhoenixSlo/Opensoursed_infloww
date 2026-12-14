import { act, renderHook, waitFor } from "@testing-library/react";
import { notifyManager, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { afterEach, beforeAll, describe, expect, it, vi, type Mock } from "vitest";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn() } };
});

import { relay } from "@/lib/relay";
import {
  hirePaths, sessionKey, TrainingPathsContext, useTrainingActions, useTrainingSession, type Msg, type Session,
} from "@/lib/training";
import { makeTestQueryClient } from "@/test-utils";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;

const msg = (id: number, side: Msg["side"] = "trainee"): Msg => ({
  id, side, text: `m${id}`, media: [], price_cents: 0, ppv_status: null, block: null, created_at: "2026-12-14T10:00:00Z",
});
const sess = (p: Partial<Session> = {}): Session => ({
  id: 7, trainee: "Tom", scenario: "cold", fan_type: "whale", difficulty: {}, status: "active", writer: "template",
  fan_name: "Jake", fan_pending: false, next_visible_at: null, score: null, messages: [msg(1, "fan")], ...p,
});
const deferred = <T,>() => {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
};

function setup() {
  const qc = makeTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  const hook = renderHook(() => ({ q: useTrainingSession("7"), a: useTrainingActions("7") }), { wrapper });
  return { qc, hook };
}

beforeAll(() => { notifyManager.setScheduler((cb) => cb()); });
afterEach(() => vi.clearAllMocks());

describe("session cache vs late polls", () => {
  it("a poll that lands after a send never drops or doubles the sent message", async () => {
    let server = sess();
    get.mockImplementation(() => Promise.resolve(server));
    const { qc, hook } = setup();
    await waitFor(() => expect(hook.result.current.q.data).toBeDefined());

    const stale = deferred<Session>();
    get.mockImplementationOnce(() => stale.promise);
    void qc.refetchQueries({ queryKey: sessionKey("7") });
    post.mockImplementation(() => {
      server = sess({ messages: [msg(1, "fan"), msg(2)] });
      return Promise.resolve({ message: msg(2) });
    });
    await act(() => hook.result.current.a.send.mutateAsync({ text: "m2" }));
    await act(async () => { stale.resolve(sess()); });
    await waitFor(() => expect(hook.result.current.q.data?.messages.map((m) => m.id)).toEqual([1, 2]));

    const early = deferred<Session>();
    get.mockImplementationOnce(() => early.promise);
    void qc.refetchQueries({ queryKey: sessionKey("7") });
    const sent = deferred<{ message: Msg }>();
    post.mockImplementation(() => sent.promise);
    const pending = hook.result.current.a.send.mutateAsync({ text: "m3" });
    server = sess({ messages: [msg(1, "fan"), msg(2), msg(3)] });
    await act(async () => { early.resolve(server); });
    await act(async () => { sent.resolve({ message: msg(3) }); await pending; });
    await waitFor(() => expect(hook.result.current.q.data?.messages.map((m) => m.id)).toEqual([1, 2, 3]));
  });

  it("a poll that lands after End never brings the active chat back", async () => {
    get.mockImplementation(() => Promise.resolve(sess()));
    const { qc, hook } = setup();
    await waitFor(() => expect(hook.result.current.q.data).toBeDefined());
    const stale = deferred<Session>();
    get.mockImplementationOnce(() => stale.promise);
    void qc.refetchQueries({ queryKey: sessionKey("7") });
    post.mockImplementation(() => Promise.resolve(sess({ status: "scoring" })));
    get.mockImplementation(() => Promise.resolve(sess({ status: "scoring" })));
    await act(() => hook.result.current.a.end.mutateAsync());
    await act(async () => { stale.resolve(sess()); });
    await act(async () => {});
    expect(qc.getQueryData<Session>(sessionKey("7"))?.status).toBe("scoring");
    expect(hook.result.current.q.data?.status).toBe("scoring");
  });
});

describe("hiring link sessions", () => {
  it("never read a staff session cached under the same id", async () => {
    const qc = makeTestQueryClient();
    qc.setDefaultOptions({ queries: { retry: false, gcTime: Infinity, staleTime: 0 } });
    qc.setQueryData(sessionKey("7"), sess({ messages: [msg(1, "fan"), { ...msg(2), text: "staff only" }], status: "scored" }));
    get.mockImplementation(() => new Promise(() => {}));
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>
        <TrainingPathsContext.Provider value={hirePaths("k1")}>{children}</TrainingPathsContext.Provider>
      </QueryClientProvider>
    );
    const { result } = renderHook(() => useTrainingSession("7"), { wrapper });
    expect(result.current.data).toBeUndefined();
    expect(get).toHaveBeenCalledWith("/hire/k1/api/session");
  });
});
