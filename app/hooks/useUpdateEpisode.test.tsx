import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";

vi.mock("@/lib/relay", async (orig) =>
  (await import("@/components/chat/composerTestHarness")).mockRelayModule(await orig()));
vi.mock("@/components/chat/VaultPicker", async () =>
  (await import("@/components/chat/composerTestHarness")).vaultPickerStubModule);
vi.mock("@/lib/events", async () => (await import("@/components/chat/composerTestHarness")).mockEventsModule());
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));

const perf = vi.hoisted(() => ({ fg: 0, n: 0, calls: [] as unknown[][] }));
vi.mock("@/lib/perfLog", async (orig) => {
  const capture = (...args: unknown[]) => { perf.calls.push(args); };
  return {
    ...await orig<typeof import("@/lib/perfLog")>(),
    perfLog: capture,
    perfDelivered: capture,
    perfError: capture,
    perfOpId: (scope: string) => `${scope}:${++perf.n}`,
    perfIngestOff: () => false,
    perfFgNow: () => perf.fg,
  };
});

import { HARNESS_FAN, relayPost, renderComposer, resetComposerHarness } from "@/components/chat/composerTestHarness";
import { useSendMessage } from "@/hooks/useSendMessage";
import { RelayError } from "@/lib/relay";
import { relayAnswered, relayUnreachable, relayUpdating, resetRelayUpdating } from "@/lib/relayUpdating";
import { makeTestQueryClient } from "@/test-utils";

const SENTINEL = "zq-sentinel-draft-7781";
const ACCT = "acct-1";
const EPISODE_KINDS = ["wait.send.blocked", "wait.script.blocked", "update.recovery"];
const rows = () => perf.calls.filter(([, kind]) => EPISODE_KINDS.includes(kind as string)).map(([, kind, , meta]) => [kind, meta]);
const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;

function sender() {
  const qc = makeTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  const hookHandle = { appendLocal: vi.fn(), reconcileLocal: vi.fn(), failLocal: vi.fn(), dropLocal: vi.fn() } as unknown as
    Parameters<typeof useSendMessage>[0]["hookHandle"];
  return renderHook(() => useSendMessage({ accountId: ACCT, fanId: HARNESS_FAN, hookHandle }), { wrapper }).result;
}

async function sendAt(fg: number, result: ReturnType<typeof sender>, reply: () => Promise<unknown>) {
  perf.fg = fg;
  relayPost.mockImplementationOnce(reply);
  await act(async () => { await (await result.current.send({ text: SENTINEL }))?.settled; });
}

beforeEach(() => {
  resetComposerHarness();
  perf.calls.length = 0;
});
afterEach(() => {
  cleanup();
  resetRelayUpdating();
  vi.unstubAllGlobals();
});

it("refused send, Composer refusal, then accepted send → wait rows + one recovery; sentinel in no perf call", async () => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
  const user = userEvent.setup();
  await renderComposer();
  await user.type(textbox(), SENTINEL);
  await user.click(screen.getByRole("button", { name: "PPV" }));
  await user.type((await screen.findAllByRole("textbox", { name: "PPV price" }))[0], "2.5");
  const result = sender();

  perf.fg = 500;
  act(() => relayUnreachable());
  await waitFor(() => expect(relayUpdating()).toBe(true));
  await sendAt(1_000, result, () => Promise.reject(new RelayError(502, "Bad Gateway")));
  perf.fg = 2_000;
  await user.type(textbox(), "{Enter}");
  perf.fg = 4_500;
  act(() => relayAnswered());
  await sendAt(5_000, result, () => Promise.resolve({ id: 999, media: [] }));

  expect(rows()).toEqual([
    ["wait.send.blocked", { accountId: ACCT, fgMs: 4_000, reason: "updating" }],
    ["wait.send.blocked", { accountId: ACCT, fgMs: 3_000, reason: "price" }],
    ["update.recovery", {
      accountId: ACCT, blockedMs: 4_000, sendsRefused: 2, draftKept: true, attachKept: true, scriptPlaceKept: true,
    }],
  ]);
  expect(JSON.stringify(perf.calls)).not.toContain(SENTINEL);
  expect(JSON.stringify(perf.calls)).not.toContain("2.5");
});

it("chat switched during an update → start chat's saved draft decides draftKept", async () => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
  const user = userEvent.setup();
  const first = await renderComposer();
  await user.type(textbox(), SENTINEL);
  const result = sender();

  perf.fg = 1_000;
  act(() => relayUnreachable());
  await waitFor(() => expect(relayUpdating()).toBe(true));
  first.unmount();
  await renderComposer({ fanId: HARNESS_FAN + 1 });
  perf.fg = 3_000;
  act(() => relayAnswered());
  await sendAt(4_000, result, () => Promise.resolve({ id: 999, media: [] }));

  expect(rows()).toEqual([["update.recovery", {
    accountId: ACCT, blockedMs: 0, sendsRefused: 0, draftKept: true, attachKept: true, scriptPlaceKept: true,
  }]]);
  expect(JSON.stringify(perf.calls)).not.toContain(SENTINEL);
});

it("scheduled send refused (updating), then retried and accepted → wait.send.blocked + update.recovery", async () => {
  const result = sender();
  const scheduledAt = new Date(Date.now() + 3_600_000).toISOString();
  perf.fg = 1_000;
  relayPost.mockImplementationOnce(() => Promise.reject(new RelayError(502, "Bad Gateway")));
  await act(async () => {
    await expect(result.current.send({ text: SENTINEL, scheduledAt })).rejects.toBeInstanceOf(RelayError);
  });
  perf.fg = 5_000;
  relayPost.mockImplementationOnce(() => Promise.resolve({}));
  await act(async () => { await result.current.send({ text: SENTINEL, scheduledAt }); });

  expect(rows()).toEqual([
    ["wait.send.blocked", { accountId: ACCT, fgMs: 4_000, reason: "updating" }],
    ["update.recovery", {
      accountId: ACCT, blockedMs: 4_000, sendsRefused: 1, draftKept: true, attachKept: true, scriptPlaceKept: true,
    }],
  ]);
  expect(JSON.stringify(perf.calls)).not.toContain(SENTINEL);
});
