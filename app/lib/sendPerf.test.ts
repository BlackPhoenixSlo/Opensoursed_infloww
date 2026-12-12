import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { act, cleanup, createEvent, fireEvent, renderHook, screen, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));
vi.mock("@/contexts/ScopeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/ScopeContext")>()),
  useScope: () => ({ accountId: null }),
}));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/contexts/EmployeeContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/EmployeeContext")>()),
  useEmployee: () => ({ current: null }),
}));
vi.mock("@/lib/events", async () => (await import("@/components/chat/composerTestHarness")).mockEventsModule());
vi.mock("@/lib/relay", async (orig) =>
  (await import("@/components/chat/composerTestHarness")).mockRelayModule(await orig()));
const vaultProps = vi.hoisted(() => ({ last: null as null | { openedAt?: number | null } }));
vi.mock("@/components/chat/VaultPicker", () => ({
  VaultPicker: (props: { openedAt?: number | null }) => { vaultProps.last = props; return null; },
}));

import { relayPost, renderComposer, resetComposerHarness, routeRelay } from "@/components/chat/composerTestHarness";
import { Bubble } from "@/components/chat/MessageBubble";
import { TemplatePicker } from "@/components/chat/TemplatePicker";
import { useSendMessage } from "@/hooks/useSendMessage";
import { nowMs, perfLogSubscribe, type PerfEvent } from "@/lib/perfLog";
import { RelayError, request, type OFMessage, type RelayContext } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { fanLanguageKey } from "@/lib/fanLanguage";
import {
  classifySendError, eventMs, markMediaWait, markSendAnswered, markSendPosting, markSendQueued, markSendQueueOn, noteSendInput, noteSendTranslated,
  readRid, readWithRid, resetSendPathWatch, sendPerfDone, sendPerfFailed, sendPerfPainted, startSendPerf, watchSendPath, worstRead,
  type SendPerf,
} from "./sendPerf";

const RID = "a1b2c3d4e5";
let events: PerfEvent[] = [];
let stop = () => {};
beforeEach(() => {
  events = [];
  stop = perfLogSubscribe((e) => { events.push(e); });
  resetComposerHarness();
});
afterEach(() => {
  stop();
  resetSendPathWatch();
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
const of = (kind: string) => events.filter((e) => e.kind === kind);

function answer(status: number, body: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), {
    status, headers: { "content-type": "application/json", "x-request-id": RID },
  })));
}

describe("chat.send", () => {
  it("paints at the bubble and ends confirmed on the receipt", () => {
    const p = startSendPerf("acct-1", false, false, -7);
    sendPerfPainted(-7);
    sendPerfPainted(-7);
    markSendPosting(p);
    sendPerfDone(p);
    const ev = of("chat.send");
    expect(ev.map((e) => e.phase)).toEqual(["requested", "painted", "done"]);
    expect(new Set(ev.map((e) => e.opId)).size).toBe(1);
    expect(ev[1].meta).toMatchObject({ accountId: "acct-1" });
    expect(ev[2].meta).toMatchObject({ confirmed: true });
    expect(ev[2].meta).not.toHaveProperty("rid");
  });

  it("a lost ack ends done, not confirmed, with no rid", () => {
    const p = startSendPerf("acct-1", false);
    const { outcome, status } = classifySendError(new TypeError("Failed to fetch"), false);
    sendPerfFailed(p, outcome, status, { uncertain: true });
    expect(of("chat.send").map((e) => e.phase)).toEqual(["requested", "done"]);
    expect(of("chat.send")[1]).toMatchObject({ phase: "done", meta: { outcome: "transport", confirmed: false } });
    expect(of("chat.send")[1].meta).not.toHaveProperty("rid");
  });

  it.each(["rejected", "cancelled", "upload_failed"] as const)("%s is an error with no confirmed key", (outcome) => {
    sendPerfFailed(startSendPerf("acct-1", false), outcome, outcome === "rejected" ? 400 : undefined, { rid: RID });
    expect(of("chat.send")[1].phase).toBe("error");
    const meta = of("chat.send")[1].meta;
    expect(meta).toMatchObject({ outcome, rid: RID });
    expect(meta).not.toHaveProperty("confirmed");
  });

  it("request writes x-request-id onto a ctx that asks for it, on errors and 200s", async () => {
    answer(503, { detail: "down" });
    const failed: RelayContext = { rid: undefined };
    expect(await request("/api/of/v2/chats/9/messages", { method: "POST", body: "{}" }, failed).catch((e: unknown) => e))
      .toBeInstanceOf(RelayError);
    expect(failed.rid).toBe(RID);
    answer(200, { id: 1 });
    const ok: RelayContext = { rid: undefined };
    await request("/api/of/v2/chats/9/messages", { method: "POST", body: "{}" }, ok);
    expect(ok.rid).toBe(RID);
  });

  it("a shared or frozen ctx without the rid key is never written", async () => {
    answer(200, { id: 1 });
    const shared: RelayContext = { priority: "background" };
    await request("/api/of/v2/chats", {}, shared);
    expect(shared).toEqual({ priority: "background" });
    await expect(request("/api/of/v2/chats", {}, Object.freeze({ priority: "background" as const }))).resolves.toBeDefined();
  });

  it("the send clock starts at the click, not when the send is handed over", () => {
    const t0 = performance.now();
    const clock = vi.spyOn(performance, "now").mockReturnValue(t0);
    const clickedAt = nowMs();
    clock.mockReturnValue(t0 + 400);
    startSendPerf("acct-1", false, false, undefined, clickedAt);
    expect(of("chat.send")[0].ts).toBe(clickedAt);
    startSendPerf("acct-1", false);
    expect(of("chat.send")[1].ts).toBe(nowMs());
    startSendPerf("acct-1", false, false, undefined, nowMs() + 50);
    expect(of("chat.send")[2].ts).toBe(nowMs());
  });

  it("inputDelayMs is handler start minus the event timeStamp on one clock", () => {
    vi.spyOn(performance, "timeOrigin", "get").mockReturnValue(1_000_000);
    expect(eventMs(250)).toBe(1_000_250);
    noteSendInput(1_000_268, 250);
    noteSendInput(1_000_100, 250);
    const p = startSendPerf("acct-1", false, false, undefined, 1_000_268);
    markSendPosting(p);
    sendPerfDone(p);
    expect(of("chat.send").at(-1)!.meta).toMatchObject({ inputDelayMs: 18 });
    sendPerfDone(startSendPerf("acct-1", false, false, undefined, 1_000_268));
    sendPerfDone(startSendPerf("acct-1", false, false, undefined, 1_000_100));
    sendPerfDone(startSendPerf("acct-1", false));
    for (const e of of("chat.send").filter((x) => x.phase === "done").slice(1)) expect(e.meta).not.toHaveProperty("inputDelayMs");
  });

  it.each([
    ["0", 0], ["negative", -5], ["NaN", NaN], ["-Infinity", -Infinity], ["in the future", 300], ["over 60 s old", 1],
  ])("a %s event timeStamp leaves inputDelayMs out", (_l, ts) => {
    vi.spyOn(performance, "timeOrigin", "get").mockReturnValue(1_000_000);
    const clickedAt = ts === 1 ? 1_070_000 : 1_000_268;
    noteSendInput(clickedAt, ts);
    sendPerfDone(startSendPerf("acct-1", false, false, undefined, clickedAt));
    expect(of("chat.send").at(-1)!.meta).not.toHaveProperty("inputDelayMs");
  });

  it.each([
    ["negative queue", { queueAt: 1_500, postAt: 1_200 }, ["queueMs"]],
    ["queue over total", { queueAt: -10_000, postAt: 1_200 }, ["queueMs"]],
    ["negative net", { postAt: 1_200, answerAt: 1_100 }, ["netMs"]],
    ["reconcile over total", { postAt: 1_200, answerAt: 1_300, startedAt: 1_800 }, ["reconcileMs"]],
  ] as const)("a %s split is left out", (_l, marks, gone) => {
    vi.spyOn(Date, "now").mockReturnValue(2_000);
    const p = { ...startSendPerf("acct-1", false), startedAt: 1_000, ...marks };
    sendPerfDone(p);
    const meta = of("chat.send").at(-1)!.meta;
    for (const f of gone) expect(meta).not.toHaveProperty(f);
  });

  it("a send cancelled while queued keeps its queueMs up to the end", () => {
    const now = 2_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    const p = startSendPerf("acct-1", false);
    markSendQueued(p);
    clock.mockReturnValue(now + 800);
    sendPerfFailed(p, "cancelled");
    const meta = of("chat.send").at(-1)!.meta;
    expect(meta).toMatchObject({ queueMs: 800, totalMs: 800 });
    for (const f of ["netMs", "path"]) expect(meta).not.toHaveProperty(f);
  });

  it("a throwing performance.memory getter keeps the slow row", () => {
    Object.defineProperty(performance, "memory", { get: () => { throw new Error("shim"); }, configurable: true });
    onTestFinished(() => { delete (performance as { memory?: unknown }).memory; });
    const now = 5_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    const p = startSendPerf("acct-1", false);
    markSendPosting(p);
    clock.mockReturnValue(now + 3_000);
    sendPerfDone(p);
    const done = of("chat.send").at(-1)!;
    expect(done).toMatchObject({ phase: "done", meta: { totalMs: 3_000 } });
    expect(done.meta).not.toHaveProperty("heapUsedMb");
  });

  it("queue, net and reconcile split the send between its marks", () => {
    const now = 2_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    const p = startSendPerf("acct-1", false);
    markSendQueued(p);
    clock.mockReturnValue(now + 1_200);
    markSendPosting(p);
    clock.mockReturnValue(now + 1_500);
    markSendAnswered(p);
    clock.mockReturnValue(now + 1_900);
    sendPerfDone(p);
    expect(of("chat.send").at(-1)!.meta).toMatchObject({
      queueMs: 1_200, netMs: 300, reconcileMs: 400, uploadWaitMs: 1_200, postMs: 700, totalMs: 1_900,
    });
  });

  it("a send cancelled before its POST has no split fields", () => {
    const p = startSendPerf("acct-1", false);
    sendPerfFailed(p, "cancelled");
    const meta = of("chat.send").at(-1)!.meta;
    for (const f of ["queueMs", "netMs", "reconcileMs", "path"]) expect(meta).not.toHaveProperty(f);
  });

  it.each([
    ["slow, heap readable", 5_000, true, { heapUsedMb: 48.5, heapLimitMb: 4096 }],
    ["fast, heap readable", 10, true, null],
    ["slow, no performance.memory", 5_000, false, null],
  ] as const)("heap fields: %s", (_l, ms, readable, want) => {
    const now = 3_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    const mem = { usedJSHeapSize: 48.5 * 1024 * 1024, jsHeapSizeLimit: 4096 * 1024 * 1024, totalJSHeapSize: 0 };
    if (readable) Object.defineProperty(performance, "memory", { value: mem, configurable: true });
    onTestFinished(() => { delete (performance as { memory?: unknown }).memory; });
    const p = startSendPerf("acct-1", false);
    markSendPosting(p);
    clock.mockReturnValue(now + ms);
    sendPerfDone(p);
    const meta = of("chat.send").at(-1)!.meta;
    if (want) expect(meta).toMatchObject(want);
    else for (const f of ["heapUsedMb", "heapLimitMb"]) expect(meta).not.toHaveProperty(f);
  });

  it("a slow failed send carries heap too", () => {
    Object.defineProperty(performance, "memory", {
      value: { usedJSHeapSize: 10 * 1024 * 1024, jsHeapSizeLimit: 2048 * 1024 * 1024 }, configurable: true,
    });
    onTestFinished(() => { delete (performance as { memory?: unknown }).memory; });
    const now = 4_000_000;
    const clock = vi.spyOn(Date, "now").mockReturnValue(now);
    const p = startSendPerf("acct-1", false);
    clock.mockReturnValue(now + 2_000);
    sendPerfFailed(p, "transport", undefined, { uncertain: true });
    expect(of("chat.send").at(-1)!.meta).toMatchObject({ heapUsedMb: 10, heapLimitMb: 2048 });
  });

  it("a 200 under budget stores no rid, over budget stores it", () => {
    const fast = startSendPerf("acct-1", false);
    markSendPosting(fast);
    sendPerfDone(fast, RID);
    const slow = startSendPerf("acct-1", false);
    markSendPosting(slow);
    const now = Date.now();
    vi.spyOn(Date, "now").mockReturnValue(now + 5_000);
    sendPerfDone(slow, RID);
    const [fastDone, slowDone] = of("chat.send").filter((e) => e.phase === "done");
    expect(fastDone.meta).not.toHaveProperty("rid");
    expect(slowDone.meta).toMatchObject({ rid: RID, confirmed: true });
  });
});

describe("chat.send wiring", () => {
  const msg = { id: -7, _tempId: -7, _pending: true, text: "Synthetic hi", fromUser: { id: 1 }, createdAt: "2026-12-11T00:00:00.000Z", media: [] } as unknown as OFMessage;

  it("a pending Bubble paints the send started for its tempId after a frame", async () => {
    startSendPerf("acct-1", false, false, -7);
    renderWithProviders(createElement(Bubble, {
      msg, replyTo: null, isOutgoing: true, isOptimisticOutgoing: true, accountId: "acct-1", fanId: 9, ownerUserId: null,
      onRetry: vi.fn(), eagerMediaIds: new Set<string>(), target: "en", hideOriginal: false, fanLanguage: null,
      threadTranslate: false, translateAllowed: false, runFirst: true, runLast: true, avatarUrl: null, fanOnline: false,
      mediaView: { blurCls: "", compactMedia: true, fanVaultReady: false },
    }));
    expect(of("chat.send").map((e) => e.phase)).toEqual(["requested"]);
    await waitFor(() => expect(of("chat.send").map((e) => e.phase)).toEqual(["requested", "painted"]));
    expect(of("chat.send")[1].opId).toBe(of("chat.send")[0].opId);
  });

  const sendWith = async (
    post: (ctx: RelayContext) => Promise<unknown>, input: { text: string; clickedAt?: number } = { text: "Synthetic hi" },
  ) => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client }, children);
    const hookHandle = { appendLocal: vi.fn(), reconcileLocal: vi.fn(), failLocal: vi.fn(), dropLocal: vi.fn() } as unknown as
      Parameters<typeof useSendMessage>[0]["hookHandle"];
    relayPost.mockImplementationOnce((_path, _body, ctx) => post(ctx!));
    const { result } = renderHook(() => useSendMessage({ accountId: "acct-1", fanId: 9, hookHandle }), { wrapper });
    await act(async () => { await result.current.send(input); });
    return of("chat.send").at(-1)!;
  };

  it("useSendMessage passes the post's ctx.rid on an unconfirmed send", async () => {
    const done = await sendWith((ctx) => { ctx.rid = RID; return Promise.reject(new RelayError(503, null)); });
    expect(done).toMatchObject({ phase: "done", meta: { status: 503, rid: RID, confirmed: false } });
  });

  it("useSendMessage keeps error for a refusal", async () => {
    const done = await sendWith((ctx) => { ctx.rid = RID; return Promise.reject(new RelayError(400, { detail: "no" })); });
    expect(done).toMatchObject({ phase: "error", meta: { status: 400, rid: RID, outcome: "rejected" } });
    expect(done.meta).not.toHaveProperty("confirmed");
  });

  it("useSendMessage passes the post's ctx.rid on a slow 200 only", async () => {
    const fast = await sendWith((ctx) => { ctx.rid = RID; return Promise.resolve({ id: 999, media: [] }); });
    expect(fast).toMatchObject({ phase: "done", meta: { confirmed: true } });
    expect(fast.meta).not.toHaveProperty("rid");
    const now = Date.now();
    const slow = await sendWith((ctx) => {
      ctx.rid = RID;
      vi.spyOn(Date, "now").mockReturnValue(now + 5_000);
      return Promise.resolve({ id: 1000, media: [] });
    });
    expect(slow).toMatchObject({ phase: "done", meta: { confirmed: true, rid: RID } });
  });

  it("useSendMessage stores the send's OF time and our DB time from its Server-Timing", async () => {
    const done = await sendWith(async (ctx) => {
      vi.stubGlobal("fetch", vi.fn(async () => new Response("{\"id\":1002}", { status: 200, headers: {
        "content-type": "application/json", "x-request-id": RID, "server-timing": "up;dur=640, upn;dur=1, lane;dur=3, sign;dur=0, db;dur=12, total;dur=671",
      } })));
      return request("/api/of/v2/chats/9/messages", { method: "POST", body: "{}" }, ctx);
    });
    expect(done).toMatchObject({ phase: "done", meta: { confirmed: true, upMs: 640, upCalls: 1, laneMs: 3, signMs: 0, dbMs: 12, serverMs: 671 } });
    expect(done.meta).not.toHaveProperty("rid");
  });

  it("a send with no Server-Timing stores no upstream keys", async () => {
    const done = await sendWith(() => Promise.resolve({ id: 1003, media: [] }));
    expect(done.meta).not.toHaveProperty("upMs");
    expect(done.meta).not.toHaveProperty("dbMs");
  });

  it("useSendMessage starts the clock at the clickedAt it is handed and keeps it out of the POST", async () => {
    const t0 = performance.now();
    const clock = vi.spyOn(performance, "now").mockReturnValue(t0);
    const clickedAt = nowMs();
    clock.mockReturnValue(t0 + 500);
    await sendWith(() => Promise.resolve({ id: 1001, media: [] }), { text: "Synthetic hi", clickedAt });
    expect(of("chat.send")[0].ts).toBe(clickedAt);
    expect(relayPost.mock.calls.find(([path]) => path.endsWith("/messages"))![1]).not.toHaveProperty("clickedAt");
  });

  it("an aborted Composer send leaves no click behind to backdate the next send", async () => {
    relayPost.mockImplementation(async (path) => (path === "/admin/translate" ? { results: [null] } : {}));
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });
    const t0 = performance.now();
    const clock = vi.spyOn(performance, "now").mockReturnValue(t0);
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ detectedLanguage: "de" });
    await user.type(screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts'), "hello");
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Translation failed — nothing sent.");
    expect(onSend).not.toHaveBeenCalled();
    clock.mockReturnValue(t0 + 400);
    startSendPerf("acct-1", false);
    expect(of("chat.send")[0].ts).toBe(nowMs());
  });

  it("the Composer starts the send clock at the Enter/Send handler", async () => {
    const t0 = performance.now();
    const clock = vi.spyOn(performance, "now").mockReturnValue(t0);
    const clickedAt = nowMs();
    const { onSend } = await renderComposer();
    onSend.mockImplementation(async (args) => {
      clock.mockReturnValue(t0 + 700);
      startSendPerf("acct-1", false, false, undefined, args.clickedAt);
    });
    const box = screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts');
    fireEvent.change(box, { target: { value: "Synthetic hi" } });
    await act(async () => { fireEvent.keyDown(box, { key: "Enter" }); });
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(of("chat.send")[0].ts).toBe(clickedAt);
  });

  it.each(["Enter", "Send click"] as const)("the Composer notes the %s input delay from the event timeStamp", async (how) => {
    const t0 = performance.now();
    vi.spyOn(performance, "now").mockReturnValue(t0);
    const { onSend } = await renderComposer();
    onSend.mockImplementation(async (args) => {
      const p = startSendPerf("acct-1", false, false, undefined, args.clickedAt);
      sendPerfDone(p);
    });
    const box = screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts');
    fireEvent.change(box, { target: { value: "Synthetic hi" } });
    const el = how === "Enter" ? box : screen.getByRole("button", { name: /^Send$/ });
    const ev = how === "Enter" ? createEvent.keyDown(el, { key: "Enter" }) : createEvent.click(el);
    Object.defineProperty(ev, "timeStamp", { value: t0 - 30 });
    await act(async () => { fireEvent(el, ev); });
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(of("chat.send").at(-1)!.meta).toMatchObject({ inputDelayMs: 30 });
  });

  it.each(["Retry", "Send in English"] as const)("the Composer's %s button notes its input delay", async (how) => {
    let ok = false;
    relayPost.mockImplementation(async (path) => (path === "/admin/translate" ? { results: [ok ? { text: "Hallo", lang: "en" } : null] } : {}));
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ detectedLanguage: "de" });
    onSend.mockImplementation(async (args) => { sendPerfDone(startSendPerf("acct-1", false, false, undefined, args.clickedAt)); });
    await user.type(screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts'), "hello");
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("Translation failed — nothing sent.");
    ok = true;
    const t0 = performance.now();
    vi.spyOn(performance, "now").mockReturnValue(t0);
    const el = screen.getByRole("button", { name: how });
    const ev = createEvent.click(el);
    Object.defineProperty(ev, "timeStamp", { value: t0 - 30 });
    await act(async () => { fireEvent(el, ev); });
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    const meta = of("chat.send").at(-1)!.meta;
    expect(meta).toMatchObject({ inputDelayMs: 30 });
    if (how === "Retry") expect(meta).toHaveProperty("translateMs");
    else expect(meta).not.toHaveProperty("translateMs");
  });

  it.each(["Send translation", "Ctrl+Enter"] as const)("a %s translation send notes its input delay", async (how) => {
    localStorage.setItem(fanLanguageKey("acct-1", 9), "es");
    onTestFinished(() => localStorage.clear());
    relayPost.mockImplementation(async (path, body) => (path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((t) => ({ text: `[es] ${t}`, lang: "en" })) } : {}));
    onTestFinished(() => { relayPost.mockImplementation(() => Promise.resolve({})); });
    const user = userEvent.setup();
    const { onSend } = await renderComposer({ fanId: 9 });
    onSend.mockImplementation(async (args) => { sendPerfDone(startSendPerf("acct-1", false, false, undefined, args.clickedAt)); });
    const box = screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts');
    await user.type(box, "hello");
    await waitFor(() => expect(screen.getByRole("button", { name: "Send translation" })).toBeEnabled(), { timeout: 5_000 });
    const t0 = performance.now();
    vi.spyOn(performance, "now").mockReturnValue(t0);
    const el = how === "Ctrl+Enter" ? box : screen.getByRole("button", { name: "Send translation" });
    const ev = how === "Ctrl+Enter" ? createEvent.keyDown(el, { key: "Enter", ctrlKey: true }) : createEvent.click(el);
    Object.defineProperty(ev, "timeStamp", { value: t0 - 25 });
    await act(async () => { fireEvent(el, ev); });
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(1));
    expect(onSend.mock.calls[0][0]).toMatchObject({ text: "[es] hello" });
    expect(of("chat.send").at(-1)!.meta).toMatchObject({ inputDelayMs: 25 });
  });

  it("the Composer hands the Vault click time to the picker", async () => {
    const t0 = performance.now();
    const clock = vi.spyOn(performance, "now").mockReturnValue(t0);
    await renderComposer();
    fireEvent.click(screen.getByRole("button", { name: "Vault" }));
    const clickedAt = performance.timeOrigin + t0;
    clock.mockReturnValue(t0 + 900);
    await waitFor(() => expect(vaultProps.last).not.toBeNull());
    expect(vaultProps.last!.openedAt).toBe(clickedAt);
  });
});

class FakeObserver {
  static supportedEntryTypes = ["longtask", "resource"];
  static all: FakeObserver[] = [];
  static failing = false;
  type = "";
  pending: object[] = [];
  constructor(readonly cb: (list: { getEntries: () => object[] }) => void) { FakeObserver.all.push(this); }
  observe(o: { type: string }) { this.type = o.type; }
  disconnect() {}
  takeRecords() {
    if (FakeObserver.failing) throw new Error("observer broke");
    return this.pending.splice(0);
  }
}

describe("chat.send pre-POST split", () => {
  const DATE0 = 2_000_000;
  const PERF0 = 1_000;
  let at = 0;
  const step = (ms: number) => { at += ms; };
  beforeEach(() => {
    at = 0;
    FakeObserver.all = [];
    FakeObserver.failing = false;
    vi.spyOn(Date, "now").mockImplementation(() => DATE0 + at);
    vi.spyOn(performance, "now").mockImplementation(() => PERF0 + at);
    vi.spyOn(performance, "timeOrigin", "get").mockReturnValue(0);
    vi.stubGlobal("PerformanceObserver", FakeObserver);
  });
  const queue = (type: string, e: object) => FakeObserver.all.findLast((o) => o.type === type)!.pending.push(e);
  const longTask = (fromClick: number, ms: number) => queue("longtask", { startTime: PERF0 + fromClick, duration: ms });
  const sendEntry = (fromClick: number, stall: number) => queue("resource", {
    name: "https://x.test/api/of/v2/chats/9/messages", startTime: PERF0 + fromClick, requestStart: PERF0 + fromClick + stall,
  });

  interface Plan {
    translate?: number; hand?: number; media?: [number, number]; handoff?: number; queue?: number; behind?: "post" | "answer"; net?: number;
    retry?: boolean; watch?: boolean; tasks?: Array<[number, number]>; stall?: number; reconcile?: number;
  }
  const run = (plan: Plan): Record<string, unknown> => {
    if (plan.watch) watchSendPath();
    const clickedAt = performance.now();
    const click = at;
    if (plan.translate != null) noteSendTranslated(clickedAt, plan.translate);
    step(plan.hand ?? 100);
    const p = startSendPerf("acct-1", false, false, undefined, plan.retry ? undefined : clickedAt);
    if (plan.media) {
      step(plan.media[0]);
      markMediaWait(p, false);
      step(plan.media[1]);
      markMediaWait(p, true);
    }
    step(plan.handoff ?? 0);
    markSendQueued(p);
    markSendQueueOn(p, plan.behind);
    step(plan.queue ?? 0);
    const postFromClick = at;
    markSendPosting(p);
    for (const [from, ms] of plan.tasks ?? []) longTask(click + from, ms);
    if (plan.stall != null) sendEntry(postFromClick, plan.stall);
    step(plan.net ?? 300);
    markSendAnswered(p);
    step(plan.reconcile ?? 50);
    sendPerfDone(p);
    return of("chat.send").at(-1)!.meta!;
  };

  it.each<[string, Plan, Record<string, unknown>, string[]]>([
    ["translate measured", { translate: 600, hand: 800 }, { translateMs: 600, checkMs: 200 }, []],
    ["translate not measured", { hand: 800 }, { checkMs: 800 }, ["translateMs"]],
    ["translate over the click-to-handoff time", { translate: 900, hand: 800 }, {}, ["translateMs", "checkMs"]],
    ["translate negative", { translate: -5, hand: 800 }, {}, ["translateMs", "checkMs"]],
    ["checks with no click (bubble Retry)", { retry: true }, {}, ["checkMs", "translateMs"]],
    ["upload wait measured", { media: [5, 4_000] }, { mediaWaitMs: 4_000, checkMs: 100 }, []],
    ["no upload", {}, {}, ["mediaWaitMs"]],
    ["upload ending before it began", { media: [5, -50] }, {}, ["mediaWaitMs"]],
    ["handoff measured", { hand: 50, handoff: 900 }, { checkMs: 50, handoffMs: 900 }, []],
    ["handoff after an upload starts at its end", { media: [5, 2_000], handoff: 300 }, { mediaWaitMs: 2_000, handoffMs: 300 }, []],
    ["handoff with no click (bubble Retry)", { retry: true, handoff: 300 }, {}, ["handoffMs"]],
    ["handoff running backwards", { handoff: -60 }, {}, ["handoffMs"]],
    ["queued behind an unanswered send", { queue: 900, behind: "answer" }, { queueMs: 900, queueOn: "answer" }, []],
    ["no send ahead", { queue: 0 }, { queueMs: 0 }, ["queueOn"]],
    ["queue running backwards", { queue: -500, behind: "post" }, {}, ["queueMs", "queueOn"]],
    ["main thread busy", { watch: true, hand: 800, tasks: [[100, 400], [700, 300], [-200, 250]] }, { busyMs: 50 + 400 + 100 }, []],
    ["busy not watched", { tasks: [] }, {}, ["busyMs"]],
    ["stall measured", { watch: true, stall: 120, net: 400 }, { stallMs: 120, netMs: 400 }, []],
    ["no resource entry", { watch: true }, {}, ["stallMs"]],
    ["stall longer than the POST", { watch: true, stall: 500, net: 400 }, { netMs: 400 }, ["stallMs"]],
  ])("%s", (_l, plan, want, gone) => {
    const meta = run(plan);
    expect(meta).toMatchObject(want);
    for (const f of gone) expect(meta).not.toHaveProperty(f);
  });

  it("busy time lost off the ring is left out, not undercounted", () => {
    const many = Array.from({ length: 70 }, (_, i): [number, number] => [10 + i, 1]);
    expect(run({ watch: true, tasks: many })).not.toHaveProperty("busyMs");
    resetSendPathWatch();
    const old = Array.from({ length: 70 }, (_, i): [number, number] => [-100_000 + i, 1]);
    expect(run({ watch: true, tasks: [...old, [20, 30]] })).toMatchObject({ busyMs: 30 });
  });

  it("watching without longtask support still starts one observer per tab", () => {
    FakeObserver.supportedEntryTypes = ["resource"];
    try {
      for (let i = 0; i < 5; i++) watchSendPath();
      expect(FakeObserver.all.map((o) => o.type)).toEqual(["resource"]);
      expect(run({ tasks: [] })).not.toHaveProperty("busyMs");
    } finally {
      FakeObserver.supportedEntryTypes = ["longtask", "resource"];
    }
  });

  it("a watcher started after the click leaves busyMs out", () => {
    const clickedAt = performance.now();
    step(100);
    watchSendPath();
    const p = startSendPerf("acct-1", false, false, undefined, clickedAt);
    markSendPosting(p);
    sendPerfDone(p);
    expect(of("chat.send").at(-1)!.meta).not.toHaveProperty("busyMs");
  });

  it.each<[string, Plan]>([
    ["text send", { translate: 300, hand: 400, handoff: 900, queue: 250, behind: "answer", net: 700 }],
    ["upload send", { hand: 60, media: [10, 2_000], handoff: 40, queue: 30, net: 500, reconcile: 900 }],
    ["everything", { watch: true, translate: 1_000, hand: 1_200, media: [0, 3_000], queue: 800, net: 1_500, stall: 200,
      tasks: [[0, 5_000]] }],
  ])("split fields plus queueMs and netMs stay within totalMs: %s", (_l, plan) => {
    const m = run(plan) as Record<string, number>;
    const sum = ["translateMs", "checkMs", "mediaWaitMs", "handoffMs", "queueMs", "netMs"].reduce((n, f) => n + (m[f] ?? 0), 0);
    expect(sum).toBeLessThanOrEqual(m.totalMs);
    expect(m.busyMs ?? 0).toBeLessThanOrEqual(m.uploadWaitMs);
    expect(m.stallMs ?? 0).toBeLessThanOrEqual(m.netMs);
  });

  it("marks that overlap and would overfill totalMs drop the pre-POST split", () => {
    const p = { ...startSendPerf("acct-1", false), startedAt: DATE0, handAt: DATE0 + 100, mediaFrom: DATE0 + 100,
      mediaTo: DATE0 + 990, queueAt: DATE0 + 900, postAt: DATE0 + 950, answerAt: DATE0 + 1_000 } as SendPerf;
    step(1_000);
    sendPerfDone(p);
    const meta = of("chat.send").at(-1)!.meta!;
    expect(meta).toMatchObject({ totalMs: 1_000, queueMs: 50, netMs: 50 });
    for (const f of ["checkMs", "mediaWaitMs", "handoffMs"]) expect(meta).not.toHaveProperty(f);
  });

  it("a throw in any new mark never throws and the send still ends confirmed", () => {
    const p = startSendPerf("acct-1", false);
    const poisoned = new Proxy(p, { set: () => { throw new Error("mark broke"); } });
    expect(() => markMediaWait(poisoned, false)).not.toThrow();
    expect(() => markMediaWait(poisoned, true)).not.toThrow();
    expect(() => markSendQueued(poisoned)).not.toThrow();
    expect(() => markSendQueueOn(poisoned, "answer")).not.toThrow();
    const set = vi.spyOn(Map.prototype, "set").mockImplementation(() => { throw new Error("map broke"); });
    expect(() => noteSendTranslated(performance.now(), 10)).not.toThrow();
    set.mockRestore();
    FakeObserver.all = [];
    vi.stubGlobal("PerformanceObserver", class { constructor() { throw new Error("no observers"); } });
    expect(() => watchSendPath()).not.toThrow();
    resetSendPathWatch();
    vi.stubGlobal("PerformanceObserver", FakeObserver);
    watchSendPath();
    FakeObserver.failing = true;
    markSendPosting(p);
    expect(() => sendPerfDone(p)).not.toThrow();
    expect(of("chat.send").at(-1)).toMatchObject({ phase: "done", meta: { confirmed: true } });
  });
});

describe("read rids", () => {
  it("readWithRid reports the read's rid, time and failure", async () => {
    const seen: unknown[] = [];
    const ctx: RelayContext = { rid: undefined };
    await readWithRid((r) => seen.push(r), ctx, async () => { ctx.rid = RID; return 1; });
    await readWithRid((r) => seen.push(r), ctx, () => Promise.reject(new Error("x"))).catch(() => {});
    expect(seen).toMatchObject([{ rid: RID, failed: false }, { rid: RID, failed: true }]);
  });

  it("worstRead keeps a failure first, else the slowest", () => {
    const fast = { rid: "f", ms: 10, failed: false };
    const slow = { rid: "s", ms: 9_000, failed: false };
    const bad = { rid: "b", ms: 1, failed: true };
    expect(worstRead(worstRead(null, slow), fast)).toBe(slow);
    expect(worstRead(worstRead(fast, bad), slow)).toBe(bad);
  });
});

describe("scripts.open / scripts.step", () => {
  const cache = () => {
    const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
    c.setQueryData(["accounts", "owner-A"], { accounts: [{ id: "acct-1", platform: "onlyfans" }], active_account_id: null });
    return c;
  };
  const reply = { id: 1, account_id: "acct-1", title: "T", text: "Synthetic hello", price: 0, locked_text: false, media: [] };

  it("open paints at the list; a pick hands the click time to the composer", async () => {
    routeRelay("/admin/saved-replies", () => ({ list: [reply] }));
    routeRelay("/messages/templates", () => []);
    const onPick = vi.fn();
    renderWithProviders(createElement(TemplatePicker, { accountId: "acct-1", onPick }), cache());
    fireEvent.click(screen.getByTitle("Insert saved template"));
    await waitFor(() => expect(of("scripts.open").map((e) => e.phase)).toEqual(["requested", "painted"]));
    expect(screen.getByText("Synthetic hello")).toBeInTheDocument();
    expect(of("scripts.open")[1].meta).toMatchObject({ accountId: "acct-1", count: 1, hadError: false });
    expect(of("scripts.open")[1].meta).not.toHaveProperty("rid");
    fireEvent.click(screen.getByText("Synthetic hello"));
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ text: "Synthetic hello" }), expect.any(Number));
    expect(of("scripts.step")).toEqual([]);
  });

  const openWith = async (route: (ctx?: RelayContext) => unknown) => {
    routeRelay("/admin/saved-replies", (_path, ctx) => route(ctx));
    routeRelay("/messages/templates", () => []);
    renderWithProviders(createElement(TemplatePicker, { accountId: "acct-1", onPick: vi.fn() }), cache());
    fireEvent.click(screen.getByTitle("Insert saved template"));
    await waitFor(() => expect(of("scripts.open").map((e) => e.phase)).toEqual(["requested", "painted"]));
    return of("scripts.open")[1].meta;
  };

  it("a failed list read carries the read's ctx.rid", async () => {
    const meta = await openWith((ctx) => { ctx!.rid = RID; return Promise.reject(new RelayError(503, null)); });
    expect(meta).toMatchObject({ hadError: true, rid: RID });
  });

  it("keeps the slowest read's rid and judges the budget on request time", async () => {
    const t0 = performance.now();
    let at = t0;
    vi.spyOn(performance, "now").mockImplementation(() => at);
    routeRelay("/messages/templates", (_path, ctx) => {
      ctx!.rid = "5106a7e001";
      return new Promise((r) => setTimeout(() => { at = t0 + 60_000; r([]); }, 0));
    });
    routeRelay("/admin/saved-replies", (_path, ctx) => { ctx!.rid = "fa57e00001"; return { list: [reply] }; });
    renderWithProviders(createElement(TemplatePicker, { accountId: "acct-1", onPick: vi.fn() }), cache());
    fireEvent.click(screen.getByTitle("Insert saved template"));
    await waitFor(() => expect(of("scripts.open").map((e) => e.phase)).toEqual(["requested", "painted"]));
    expect(of("scripts.open")[1].meta).toMatchObject({ rid: "5106a7e001", hadError: false });
  });

  it("the rid budget is the read's own time, not the panel's", () => {
    expect(readRid("scripts.open", { rid: RID, ms: 400, failed: false })).toEqual({});
    expect(readRid("scripts.open", { rid: RID, ms: 600, failed: false })).toEqual({ rid: RID });
    expect(readRid("scripts.open", { rid: RID, ms: 1, failed: true })).toEqual({ rid: RID });
  });

  it("a slow 200 list read carries the read's ctx.rid", async () => {
    const t0 = performance.now();
    const now = vi.spyOn(performance, "now");
    const meta = await openWith((ctx) => {
      ctx!.rid = RID;
      return new Promise((r) => setTimeout(() => { now.mockReturnValue(t0 + 60_000); r({ list: [reply] }); }, 0));
    });
    expect(meta).toMatchObject({ hadError: false, count: 1, rid: RID });
  });
});
