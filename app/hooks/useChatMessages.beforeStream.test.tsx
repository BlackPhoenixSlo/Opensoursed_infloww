import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { useChatMessages } from "@/hooks/useChatMessages";
import { accountInlineUrl, threadHeadPath } from "@/lib/bootPaths";
import { inlineKey, resetInline, seedInline, type InlineAnswer } from "@/lib/inlineBoot";

const bus = vi.hoisted(() => {
  const fns = new Set<(up: boolean) => void>();
  const b = {
    up: false,
    isConnected: () => b.up,
    onStateChange: (fn: (up: boolean) => void) => { fns.add(fn); fn(b.up); return () => { fns.delete(fn); }; },
    connect: () => { b.up = true; fns.forEach((fn) => fn(true)); },
  };
  return b;
});
vi.mock("@/lib/events", () => ({ eventBus: bus }));

const ACCT = "193";
let fan = 604;
let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
const page = (...ids: number[]) => JSON.stringify({
  list: ids.map((id) => ({ id, text: `m${id}`, fromUser: { id: fan }, createdAt: "2026-06-04T12:00:00.000Z", media: [] })), hasMore: false,
});
const fetchMock = vi.fn<(url: string) => Promise<Response>>();
const shown = () => (client.getQueryData<{ id: number }[]>(["messages", ACCT, fan]) ?? []).map((m) => m.id);
const seed = (answer: Promise<InlineAnswer>) => seedInline({ [inlineKey(accountInlineUrl(threadHeadPath(fan, true), ACCT))]: answer });
const open = () => renderHook(() => useChatMessages({ accountId: ACCT, fanId: fan }), { wrapper });
const settle = () => act(() => new Promise<void>((r) => { setTimeout(r, 20); }));

beforeEach(() => {
  fan += 1;
  bus.up = false;
  resetInline();
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  fetchMock.mockReset().mockImplementation(() => Promise.resolve(new Response(page(2, 1), { status: 200 })));
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => { cleanup(); client.clear(); vi.unstubAllGlobals(); });

it("message between the inline read and stream connect is shown, by one peek read", async () => {
  seed(Promise.resolve({ status: 200, body: page(1) }));
  open();
  await waitFor(() => expect(shown()).toEqual([1]));
  expect(fetchMock).not.toHaveBeenCalled();
  act(() => bus.connect());
  await waitFor(() => expect(shown()).toEqual([1, 2]));
  act(() => bus.connect());
  await settle();
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([threadHeadPath(fan, true)]);
});

it("an inline answer that lands after the stream connected is re-read too", async () => {
  let answer!: (a: InlineAnswer) => void;
  seed(new Promise((r) => { answer = r; }));
  open();
  act(() => bus.connect());
  await settle();
  expect(fetchMock).not.toHaveBeenCalled();
  answer({ status: 200, body: page(1) });
  await waitFor(() => expect(shown()).toEqual([1, 2]));
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it("a head the browser read itself is not read again when the stream connects", async () => {
  open();
  await waitFor(() => expect(shown()).toEqual([1, 2]));
  act(() => bus.connect());
  await settle();
  expect(fetchMock).toHaveBeenCalledTimes(1);
});
