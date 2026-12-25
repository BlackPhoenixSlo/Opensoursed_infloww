import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { buildSendArgs, EMPTY_DRAFT } from "@/components/chat/composerDraft";
import { resolveStatus } from "@/components/chat/vaultTileStatus";
import type { FanVaultHistoryResp } from "@/hooks/useFanVaultHistory";
import { useSendMessage } from "@/hooks/useSendMessage";
import type { FanId } from "@/lib/fanId";
import { scriptPickWarning } from "@/lib/messageScripts";
import { relay, RelayError, type VaultMedia } from "@/lib/relay";
import { parseSendFailure } from "@/lib/sendFailure";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/relay")>(),
  relay: { get: vi.fn(), uploadFile: vi.fn(), post: vi.fn() },
}));
vi.mock("@/lib/events", () => ({
  eventBus: { isConnected: () => false, onStateChange: () => () => {} },
}));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));

const ACCT = "900539700124344111";
const FAN = "900539700124344321";
const LONG = "900539700124344399";
const NEAR = "900539700124344401";
const MSG = "900539700124344777";
const SMALL = 4390218143;

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={client}>{children}</QueryClientProvider>
);
const stubHandle = () => ({
  appendLocal: vi.fn(), reconcileLocal: vi.fn(), failLocal: vi.fn(), dropLocal: vi.fn(),
}) as unknown as Parameters<typeof useSendMessage>[0]["hookHandle"];
const media = (id: FanId): VaultMedia => ({ id: id as number, type: "photo", files: null });
const posts = (path: string) => vi.mocked(relay.post).mock.calls.filter(([p]) => p === path).map(([, body]) => body);

async function sendWith(answer: () => Promise<unknown>, attached: VaultMedia[]) {
  vi.mocked(relay.post).mockImplementation((path) => (String(path).endsWith("/messages") ? answer() : Promise.resolve({ ok: true })));
  const handle = stubHandle();
  const { result } = renderHook(() => useSendMessage({ accountId: ACCT, fanId: FAN, hookHandle: handle }), { wrapper });
  await act(async () => { await result.current.send({ text: "x", price: 5, attached }); });
  return handle;
}

beforeEach(() => { client = new QueryClient({ defaultOptions: { queries: { retry: false } } }); });
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it("LONG and NEAR round to the same number", () => {
  expect(Number(LONG)).toBe(Number(NEAR));
});

describe("the sent mark", () => {
  it("posts exactly the digits of a long media id and message id", async () => {
    await sendWith(() => Promise.resolve({ id: MSG, media: [{ id: LONG }] }), [media(LONG)]);
    expect(posts(`/api/of/v2/chats/${FAN}/messages`)).toEqual([expect.objectContaining({ media_files: [LONG] })]);
    await waitFor(() => expect(posts("/admin/vault/sends")).toHaveLength(1));
    expect(posts("/admin/vault/sends")).toEqual([
      { account_id: ACCT, fan_id: FAN, media_ids: [LONG], message_id: MSG, price_cents: 500 },
    ]);
  });

  it("keeps number ids as plain numbers", async () => {
    await sendWith(() => Promise.resolve({ id: 999, media: [{ id: SMALL }, { id: "77" }] }), [media(SMALL)]);
    await waitFor(() => expect(posts("/admin/vault/sends")).toHaveLength(1));
    expect(posts("/admin/vault/sends")).toEqual([expect.objectContaining({ media_ids: [SMALL, 77], message_id: 999 })]);
  });

  it("drops what is not an id, an already rounded number included", async () => {
    const junk = [true, "", " ", -5, "-5", 1.5, "1.5", "abc", null, 0, Number(LONG)];
    await sendWith(() => Promise.resolve({ id: Number(MSG), media: [...junk, LONG].map((id) => ({ id })) }), [media(LONG)]);
    await waitFor(() => expect(posts("/admin/vault/sends")).toHaveLength(1));
    expect(posts("/admin/vault/sends")).toEqual([expect.objectContaining({ media_ids: [LONG], message_id: null })]);
  });
});

describe("the second-send guard", () => {
  const history = JSON.parse(
    `{"by_media":{"${LONG}":{"send_count":1,"last_price_cents":500,"was_purchased":true,"total_paid_cents":500}}}`,
  ) as FanVaultHistoryResp;
  const template = (id: string) => ({ media: [media(id)] }) as unknown as Parameters<typeof scriptPickWarning>[0];

  it.each([[LONG, true], [NEAR, false]])("%s warns and is marked: %s", (id, seen) => {
    expect(scriptPickWarning(template(id), history.by_media) !== null).toBe(seen);
    expect(resolveStatus(history.by_media[id], false)).toBe(seen ? "unlocked" : null);
  });
});

describe("a refused media", () => {
  const RAW = `{"detail":{"error":"owned_video","message":"already paid","owned_media":["${LONG}",${SMALL}]}}`;

  it("keeps every digit from the raw refusal", async () => {
    const handle = await sendWith(() => Promise.reject(new RelayError(409, JSON.parse(RAW))), [media(LONG)]);
    const [, failure] = vi.mocked(handle.failLocal).mock.calls[0];
    expect(failure).toMatchObject({ refusedMediaIds: [LONG, SMALL] });
  });

  it("drops an id the wire already rounded instead of marking a neighbour", () => {
    expect(parseSendFailure({ detail: { message: "m", owned_media: [Number(LONG), true, SMALL] } }).refusedMediaIds)
      .toEqual([SMALL]);
  });
});

it("a long id can be the free preview of a paid send", () => {
  const args = buildSendArgs(
    { ...EMPTY_DRAFT, attached: [media(LONG), media(NEAR)], price: "10", previewCount: 1 },
    { text: "x", now: 0, caps: { lockedText: true, taggedUsers: true } },
  );
  expect(args.previews).toEqual([LONG]);
});
