import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, render, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import type { OFMessage, VaultMedia } from "@/lib/relay";
import { UNCERTAIN } from "@/lib/sendFailure";
import { echoSettled, evictMessage, failMsg, insertOutboundEcho, reconcileMsg, tombstoneMessage } from "@/lib/threadCache";
import { mergeTopPage, prefetchChatMessages, useChatMessages } from "@/hooks/useChatMessages";
import { uploadToVault } from "@/hooks/useComposerUploads";
import { useMediaReadyRetry } from "@/hooks/useMediaReadyRetry";
import { learnSendOrder, useSendMessage } from "@/hooks/useSendMessage";
import { VoicePlayer, voiceUrl } from "@/components/chat/VoicePlayer";

const A = "1000001";
const FAN = 9001001;
const THREAD_KEY = ["messages", A, FAN] as const;

type Handler = (env: unknown) => void;
const handlers = new Map<string, Set<Handler>>();
vi.mock("@/lib/events", () => ({
  eventBus: {
    on(type: string, fn: Handler) {
      let set = handlers.get(type);
      if (!set) { set = new Set(); handlers.set(type, set); }
      set.add(fn);
      return () => set!.delete(fn);
    },
    isConnected: () => true,
    onStateChange: () => () => {},
  },
}));
vi.mock("@/hooks/useAccounts", () => ({ useActiveAccounts: () => [{ id: A }] }));
vi.mock("@/hooks/useServerScheduledSends", () => ({
  scheduledSendsKey: (a: string, f: number) => ["scheduled-sends", a, f],
}));
vi.mock("@/lib/relay", async (orig) => ({
  ...(await orig<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), post: vi.fn(), uploadFile: vi.fn() },
}));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
vi.mock("@/lib/voiceFile", async (orig) => ({
  ...(await orig<typeof import("@/lib/voiceFile")>()),
  voiceFile: async (f: File) => f,
}));

import { relay } from "@/lib/relay";
import { useInboxRealtime } from "@/hooks/useInboxRealtime";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayUpload = relay.uploadFile as unknown as Mock;

const msg = (id: number, extra: Partial<OFMessage> = {}): OFMessage => ({
  id,
  text: "",
  fromUser: { id: Number(A), name: "Creator" },
  createdAt: `2026-12-29T12:00:0${Math.abs(id) % 10}Z`,
  media: [],
  ...extra,
}) as OFMessage;

const opt = (tempId: number, extra: Partial<OFMessage> = {}) =>
  msg(tempId, { _tempId: tempId, _pending: true, ...extra });

let client: QueryClient;
const wrapper = ({ children }: { children: ReactNode }) =>
  <QueryClientProvider client={client}>{children}</QueryClientProvider>;
const fireMsg = (payload: Record<string, unknown>) =>
  act(() => {
    handlers.get("api2_chat_message")?.forEach((h) => h({
      __account_id: A,
      __fan_id: FAN,
      api2_chat_message: {
        fromUser: { id: Number(A), name: "Creator" },
        createdAt: "2026-12-29T12:00:05Z",
        ...payload,
      },
    }));
  });

beforeEach(() => {
  handlers.clear();
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("NSL3 SSE-before-HTTP-ack & poll-race reconciliation guards", () => {
  it("vault media SSE echo omitting mediaCount reconciles into 1 bubble and keeps local preview", () => {
    const localMedia = [{ id: 9400, files: { thumb: { url: "blob:thumb-9400" } } }] as unknown as OFMessage["media"];
    const bareMedia = [{ id: 9400, files: {} }] as unknown as OFMessage["media"];
    client.setQueryData(THREAD_KEY, [
      msg(1, { fromUser: { id: FAN }, text: "hey" }),
      opt(-5, { text: "pic for you", media: localMedia, mediaCount: 1, price: 0 }),
    ]);
    renderHook(() => useInboxRealtime(), { wrapper });

    fireMsg({ id: 9001, text: "<p>pic for you</p>", media: bareMedia });

    const afterSse = client.getQueryData<OFMessage[]>(THREAD_KEY)!;
    expect(afterSse.map((m) => m.id)).toEqual([1, 9001]);
    expect(afterSse[1]).toMatchObject({ _tempId: -5, _pending: false, mediaCount: 1 });
    expect(afterSse[1].media[0].files).toEqual(localMedia[0].files);

    const afterAck = reconcileMsg(afterSse, -5, msg(9001, { text: "<p>pic for you</p>", media: bareMedia, mediaCount: 1 }));
    expect(afterAck.map((m) => m.id)).toEqual([1, 9001]);
    expect(afterAck[1].media[0].files).toEqual(localMedia[0].files);
  });

  it("PPV SSE echo with string price '15.00' reconciles into 1 bubble without duplicate", () => {
    const localMedia = [{ id: 9401, files: { thumb: { url: "blob:thumb-9401" } } }] as unknown as OFMessage["media"];
    client.setQueryData(THREAD_KEY, [
      opt(-7, { text: "unlock this", media: localMedia, mediaCount: 1, price: 15 }),
    ]);
    renderHook(() => useInboxRealtime(), { wrapper });

    fireMsg({ id: 9002, text: "<p>unlock this</p>", media: [{ id: 9401, files: {} }], price: "15.00" });

    const afterSse = client.getQueryData<OFMessage[]>(THREAD_KEY)!;
    expect(afterSse.map((m) => m.id)).toEqual([9002]);
    expect(afterSse[0]).toMatchObject({ _tempId: -7, _pending: false, price: 15 });
    expect(echoSettled(afterSse, -7)).toBe(true);
  });

  it("GIF SSE echo preserves giphyId and matches the exact pending GIF bubble", () => {
    client.setQueryData(THREAD_KEY, [
      opt(-8, { text: "", giphyId: "gif-first", mediaCount: 0, price: 0 }),
      opt(-9, { text: "", giphyId: "gif-second", mediaCount: 0, price: 0 }),
    ]);
    renderHook(() => useInboxRealtime(), { wrapper });

    fireMsg({ id: 9003, text: "", giphyId: "gif-second", mediaCount: 0, price: 0 });

    const afterSse = client.getQueryData<OFMessage[]>(THREAD_KEY)!;
    expect(afterSse.map((m) => m.id)).toEqual([-8, 9003]);
    expect(afterSse[1]).toMatchObject({ id: 9003, _tempId: -9, giphyId: "gif-second" });
  });

  it("poll landing after SSE-before-HTTP-ack keeps _tempId, _echo, quote, and local preview for uncertain & refused recovery", () => {
    const localMedia = [{ id: 9400, files: { thumb: { url: "blob:thumb-9400" } } }] as unknown as OFMessage["media"];
    const quote = { id: 1, text: "fan line" };
    const pending = opt(-11, {
      text: "quoted media",
      media: localMedia,
      mediaCount: 1,
      replyToMessageId: 1,
      replyToMessage: quote,
    });
    const echo = msg(9010, { createdAt: "2026-12-29T12:00:05Z", text: "<p>quoted media</p>", media: [{ id: 9400, files: {} }] as unknown as OFMessage["media"], mediaCount: 1 });
    const afterSse = insertOutboundEcho([msg(1, { fromUser: { id: FAN }, text: "fan line" }), pending], echo);

    const freshFromPoll = [
      msg(1, { fromUser: { id: FAN }, text: "fan line" }),
      msg(9010, { createdAt: "2026-12-29T12:00:05Z", text: "<p>quoted media</p>", media: [{ id: 9400, files: {} }] as unknown as OFMessage["media"], mediaCount: 1 }),
    ];
    const afterPoll = mergeTopPage(afterSse, freshFromPoll);

    expect(afterPoll.map((m) => m.id)).toEqual([1, 9010]);
    expect(echoSettled(afterPoll, -11)).toBe(true);
    expect(afterPoll[1].replyToMessage).toEqual(quote);
    expect(afterPoll[1].media[0].files).toEqual(localMedia[0].files);

    const afterUncertain = failMsg(afterPoll, -11, UNCERTAIN);
    expect(afterUncertain.map((m) => m.id)).toEqual([1, 9010]);
    expect(afterUncertain[1]._failed).toBeFalsy();

    const afterForeignRefused = failMsg(afterPoll, -11, { reason: "refused" });
    expect(afterForeignRefused).toHaveLength(3);
    expect(afterForeignRefused.find((m) => m._tempId === -11)).toMatchObject({ id: -11, _failed: true, replyToMessage: quote });
    expect(afterForeignRefused.find((m) => m.id === 9010)?._tempId).toBeUndefined();
  });

  it("poll landing with outbound message before SSE & HTTP ack absorbs matching optimistic row without duplicate", () => {
    const pending = opt(-12, { text: "fast poll race", mediaCount: 0, price: 0 });
    const prev = [msg(1, { fromUser: { id: FAN }, text: "hi" }), pending];
    const fresh = [
      msg(1, { fromUser: { id: FAN }, text: "hi" }),
      msg(9020, { createdAt: "2026-12-29T12:00:05Z", text: "<p>fast poll race</p>", mediaCount: 0, price: 0 }),
    ];
    const merged = mergeTopPage(prev, fresh);
    expect(merged.map((m) => m.id)).toEqual([1, 9020]);
    expect(echoSettled(merged, -12)).toBe(true);

    const done = reconcileMsg(merged, -12, msg(9020, { text: "<p>fast poll race</p>" }));
    expect(done.map((m) => m.id)).toEqual([1, 9020]);
  });

  const fanMsg = msg(1, { fromUser: { id: FAN, name: "Fan" }, text: "yo", createdAt: "2026-12-29T09:00:00Z" });
  const T = "2026-12-29T12:00:00Z";
  const T2 = "2026-12-29T12:00:01Z";
  const hi = (id: number, at: string, extra: Partial<OFMessage> = {}) =>
    msg(id, { text: "hi", createdAt: at, mediaCount: 0, price: 0, ...extra });
  const pendingHi = (id: number, at: string) => opt(id, { text: "hi", createdAt: at, mediaCount: 0, price: 0 });
  const ids = (l: OFMessage[] | undefined) => (l ?? []).map((r) => r.id);
  const marks = (l: OFMessage[]) => l.filter((m) => m._failedUncertain).map((m) => m._tempId);
  const viaEcho = (list: OFMessage[], row: OFMessage) => insertOutboundEcho(list, row);
  const viaPoll = (list: OFMessage[], row: OFMessage) => mergeTopPage(list, [fanMsg, row]);
  const PATHS = [["live echo", viaEcho], ["poll", viaPoll]] as const;

  it("identical sends: two pending with partial poll, full poll + acks, and first settled + second pending stay two bubbles", () => {
    const partial = mergeTopPage([fanMsg, pendingHi(-1, T), pendingHi(-2, T2)], [fanMsg, hi(100, T)]);
    expect(ids(partial)).toEqual([1, 100, -2]);

    let both = mergeTopPage([fanMsg, pendingHi(-1, T), pendingHi(-2, T2)], [fanMsg, hi(100, T), hi(101, T2)]);
    both = reconcileMsg(both, -1, hi(100, T));
    both = reconcileMsg(both, -2, hi(101, T2));
    expect(ids(both)).toEqual([1, 100, 101]);

    let seq = reconcileMsg([fanMsg, pendingHi(-1, T), pendingHi(-2, T2)], -1, hi(100, T));
    seq = mergeTopPage(seq, [fanMsg, hi(100, T)]);
    expect(ids(seq)).toEqual([1, 100, -2]);
    seq = insertOutboundEcho(seq, hi(101, T2));
    expect(ids(seq)).toEqual([1, 100, 101]);
  });

  it("old identical outbound row missing from cache keeps pending send visible", () => {
    const old = hi(50, "2026-12-29T10:00:00Z");
    const merged = mergeTopPage([fanMsg, pendingHi(-1, T)], [fanMsg, old]);
    expect(ids(merged)).toEqual([1, 50, -1]);
  });

  it("old identical outbound row missing from cache keeps unconfirmed mark on timeout and preserves already-uncertain bubble", () => {
    const old = hi(50, "2026-12-29T10:00:00Z");
    const merged = mergeTopPage([fanMsg, pendingHi(-1, T)], [fanMsg, old]);
    expect(echoSettled(merged, -1)).toBe(false);
    expect(failMsg(merged, -1, UNCERTAIN).some((r) => r._failedUncertain)).toBe(true);

    const alreadyUncertain = failMsg([fanMsg, pendingHi(-1, T)], -1, UNCERTAIN);
    expect(mergeTopPage(alreadyUncertain, [fanMsg, old]).some((r) => r._failedUncertain)).toBe(true);
  });

  it("unsent tombstoned row in a racing poll never absorbs a resend or hides a refusal (prefetch + useChatMessages)", async () => {
    const deleted = hi(200, T);
    relayGet.mockResolvedValue({ list: [deleted, fanMsg], hasMore: false });

    let seeded = evictMessage([fanMsg, deleted], 200);
    tombstoneMessage(A, 200);
    seeded = [...seeded, pendingHi(-3, T2)];
    client.setQueryData(THREAD_KEY, seeded);

    await prefetchChatMessages(client, A, FAN, { staleTime: 0, yieldOnOpen: false });
    const afterPrefetch = client.getQueryData<OFMessage[]>(THREAD_KEY)!;
    expect(ids(afterPrefetch)).toEqual([1, -3]);
    expect(failMsg(afterPrefetch, -3, { reason: "refused" }).some((r) => r._failed)).toBe(true);

    const deleted2 = hi(201, T);
    relayGet.mockResolvedValue({ list: [deleted2, fanMsg], hasMore: false });
    let seeded2 = evictMessage([fanMsg, deleted2], 201);
    tombstoneMessage(A, 201);
    seeded2 = [...seeded2, pendingHi(-4, T2)];
    client.setQueryData(THREAD_KEY, seeded2);

    const { result } = renderHook(() => useChatMessages({ accountId: A, fanId: FAN }), { wrapper });
    await act(async () => { await result.current.refetch(); });
    await waitFor(() => expect(relayGet).toHaveBeenCalledTimes(2));

    const afterPoll = client.getQueryData<OFMessage[]>(THREAD_KEY)!;
    expect(ids(afterPoll)).toEqual([1, -4]);
    expect(failMsg(afterPoll, -4, { reason: "refused" }).some((r) => r._failed)).toBe(true);
  });

  it.each([
    ["audio", "voice.mp3", "audio/mpeg"],
    ["video", "clip.mp4", "video/mp4"],
  ] as const)("uploaded %s becomes playable once OF populates files.full.url", async (kind, name, mime) => {
    learnSendOrder(A, true);
    const mp3 = "https://cdn2.onlyfans.com/files/e/e3/x/0223.mp3";
    const serverRow = (ready: boolean): OFMessage => ({
      id: 9001,
      text: "",
      fromUser: { id: Number(A), name: "Creator" },
      createdAt: new Date().toISOString(),
      mediaCount: 1,
      price: 0,
      media: [{
        id: 5000040,
        type: kind,
        canView: true,
        isReady: ready,
        hasError: false,
        duration: 10,
        files: ready
          ? (kind === "audio"
            ? { full: { url: mp3 }, thumb: null, preview: null, squarePreview: null }
            : { full: { url: mp3 }, thumb: { url: "https://t/x.jpg" } })
          : {},
      }],
    }) as unknown as OFMessage;

    let ready = false;
    let sent = false;
    relayGet.mockImplementation(async () => ({ list: sent ? [serverRow(ready)] : [], hasMore: false }));
    relayUpload.mockResolvedValue({ ready: true, send_with: [{ processId: "p1", host: "h", extra: "e" }] });
    relayPost.mockImplementation(async (p: string) => {
      if (!String(p).endsWith("/messages")) return {};
      sent = true;
      return serverRow(false);
    });

    const { result } = renderHook(() => {
      const chat = useChatMessages({ accountId: A, fanId: FAN });
      const send = useSendMessage({ accountId: A, fanId: FAN, fromUserId: A, fromUserName: "Creator", hookHandle: chat });
      useMediaReadyRetry(`${A}:${FAN}`, chat.data, chat.dataUpdatedAt, chat.refetch);
      return { chat, send };
    }, { wrapper });
    await waitFor(() => expect(result.current.chat.isSuccess).toBe(true));

    const file = new File(["x"], name, { type: mime });
    await act(async () => {
      const out = await result.current.send.send({
        text: "",
        uploads: [{ file, previewUrl: null, done: uploadToVault(A, file, null), cancel: () => {} }],
      });
      await out?.settled;
    });
    await waitFor(() => expect(ids(result.current.chat.data)).toEqual([9001]));

    ready = true;
    for (let i = 0; i < 4; i++) await act(async () => { await result.current.chat.refetch(); });
    const media = result.current.chat.data![0].media[0];
    if (kind === "audio") {
      const { container } = render(<VoicePlayer url={voiceUrl(media as never)} accountId={A} />);
      expect(container.querySelector("audio")).not.toBeNull();
    } else {
      expect(media.files?.thumb?.url).toBeTruthy();
    }
  });

  it("vault voice takes the server's fresh files.full.url on poll instead of keeping pick-time URL", async () => {
    learnSendOrder(A, true);
    const voice = (sig: string) => ({
      id: 55,
      type: "audio",
      canView: true,
      isReady: true,
      files: { full: { url: `https://cdn/v.mp3?sig=${sig}` } },
    });
    const serverRow = (sig: string) => msg(900, { createdAt: new Date().toISOString(), media: [voice(sig)] as unknown as OFMessage["media"], mediaCount: 1 });
    let srv: OFMessage[] = [];
    relayGet.mockImplementation(async () => ({ list: srv, hasMore: false }));
    relayPost.mockImplementation(async (p: string) => (String(p).endsWith("/messages") ? serverRow("ack") : {}));

    const { result } = renderHook(() => {
      const chat = useChatMessages({ accountId: A, fanId: FAN });
      const send = useSendMessage({ accountId: A, fanId: FAN, fromUserId: A, fromUserName: "Creator", hookHandle: chat });
      return { chat, send };
    }, { wrapper });
    await waitFor(() => expect(result.current.chat.isSuccess).toBe(true));

    await act(async () => {
      await result.current.send.send({ text: "", attached: [voice("picked") as unknown as VaultMedia] });
    });
    srv = [serverRow("fresh")];
    await act(async () => { await result.current.chat.refetch(); });
    expect(voiceUrl(result.current.chat.data![0].media[0] as never)).toBe("https://cdn/v.mp3?sig=fresh");
  });

  it("poll never drops an uncertain 'May have sent' bubble when a later identical send arrives or two uncertain sends compete", () => {
    const uncertain = failMsg([fanMsg, pendingHi(-2, T)], -2, UNCERTAIN);
    const withLaterPending = [...uncertain, pendingHi(-3, T2)];
    const afterPoll = mergeTopPage(withLaterPending, [fanMsg, hi(101, T2)]);
    const afterAck = reconcileMsg(afterPoll, -3, hi(101, T2));
    expect(afterAck.find((m) => m._tempId === -2)).toMatchObject({ id: -2, _failed: true, _failedUncertain: true });
    expect(afterAck.some((m) => m.id === 101)).toBe(true);

    const twoUncertain = failMsg(failMsg([fanMsg, pendingHi(-1, T), pendingHi(-2, T2)], -1, UNCERTAIN), -2, UNCERTAIN);
    const oneArrived = mergeTopPage(twoUncertain, [fanMsg, hi(100, T)]);
    expect(ids(oneArrived)).toEqual([1, 100, -2]);
    expect(marks(oneArrived)).toEqual([-2]);
    const bothArrived = mergeTopPage(oneArrived, [fanMsg, hi(100, T), hi(101, T2)]);
    expect(ids(bothArrived)).toEqual([1, 100, 101]);
    expect(marks(bothArrived)).toEqual([]);

    const soloUncertain = failMsg([fanMsg, pendingHi(-1, T)], -1, UNCERTAIN);
    const afterSoloPoll = mergeTopPage(soloUncertain, [fanMsg, hi(100, T)]);
    expect(ids(afterSoloPoll)).toEqual([1, 100]);
    expect(afterSoloPoll.some((m) => m._failedUncertain)).toBe(false);
  });

  it.each(PATHS)("%s: an old identical message never settles a new send", (_path, arrive) => {
    const after = arrive([fanMsg, pendingHi(-1, T)], hi(50, "2026-12-29T10:00:00Z"));
    expect(ids(after)).toEqual([1, 50, -1]);
    expect(marks(failMsg(after, -1, UNCERTAIN))).toEqual([-1]);
  });

  it.each(PATHS)("%s: an identical message long after the timeout leaves the unconfirmed mark", (_path, arrive) => {
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.parse("2026-12-29T12:00:30Z"));
    try {
      const uncertain = failMsg([fanMsg, pendingHi(-1, T)], -1, UNCERTAIN);
      expect(marks(arrive(uncertain, hi(100, "2026-12-29T12:10:00Z")))).toEqual([-1]);
      expect(marks(arrive(uncertain, hi(100, "2026-12-29T12:01:30Z")))).toEqual([]);
    } finally {
      clock.mockRestore();
    }
  });

  it.each(PATHS)("%s: a row with an unreadable date still settles the send", (_path, arrive) => {
    expect(ids(arrive([fanMsg, pendingHi(-1, T)], hi(100, "soon"))).sort()).toEqual([1, 100]);
  });

  it.each([
    ["refused", { reason: "refused" }],
    ["timed out", UNCERTAIN],
  ] as const)("an echo given to the wrong twin goes to its owner on the ack; the other twin %s stays visible", (_name, failure) => {
    const both = [fanMsg, pendingHi(-1, T), pendingHi(-2, T2)];
    const lost = expect.objectContaining({ id: -1, _tempId: -1, _failed: true });

    const ackFirst = reconcileMsg(insertOutboundEcho(both, hi(100, T2)), -2, hi(100, T2));
    expect(ids(ackFirst)).toEqual([1, -1, 100]);
    expect(failMsg(ackFirst, -1, failure)).toEqual([fanMsg, lost, expect.objectContaining({ id: 100, _tempId: -2 })]);

    const failFirst = reconcileMsg(failMsg(insertOutboundEcho(both, hi(100, T2)), -1, failure), -2, hi(100, T2));
    expect(ids(failFirst)).toEqual([1, -1, 100]);
    expect(failFirst[1]).toEqual(lost);
  });

  it("an echo its first taker turns out not to own settles the other waiting send", () => {
    const both = [fanMsg, pendingHi(-1, T), pendingHi(-2, T2)];
    const crossed = insertOutboundEcho(insertOutboundEcho(both, hi(100, T)), hi(101, T2));
    const acked = reconcileMsg(crossed, -2, hi(100, T));
    expect(ids(acked).sort()).toEqual([1, 100, 101]);
    expect(echoSettled(acked, -1)).toBe(true);

    const refused = failMsg(insertOutboundEcho(both, hi(100, T)), -1, { reason: "refused" });
    expect(ids(refused)).toEqual([1, -1, 100]);
    expect(echoSettled(refused, -2)).toBe(true);
  });

  it.each(PATHS)("%s: a file still uploading is never settled by another captionless file, and its failed upload keeps Retry", (_path, arrive) => {
    const file = (id: number) => [{ id, files: {} }] as unknown as OFMessage["media"];
    const uploading = opt(-1, { createdAt: T, media: file(-1_000_000_000), mediaCount: 1, price: 0, _uploading: true });
    const after = arrive([fanMsg, uploading], msg(100, { createdAt: T2, media: file(5000), mediaCount: 1, price: 0 }));
    expect(ids(after)).toContain(-1);
    expect(failMsg(after, -1, { reason: "Upload failed" }).find((m) => m.id === -1)).toMatchObject({ _failed: true });
  });

  it("distinct captionless media IDs never cross-absorb and SSE prefers pending over uncertain", () => {
    const media = (id: number) => [{ id, files: { thumb: { url: `blob:${id}` } } }] as unknown as OFMessage["media"];
    const bare = (id: number) => [{ id, files: {} }] as unknown as OFMessage["media"];
    const uncertainPhotoA = failMsg([fanMsg, opt(-2, { text: "", createdAt: T, media: media(5000), mediaCount: 1, price: 0 })], -2, UNCERTAIN);
    const withPhotoB = [...uncertainPhotoA, opt(-3, { text: "", createdAt: T2, media: media(5001), mediaCount: 1, price: 0 })];
    const srvPhotoB = msg(101, { text: "", createdAt: T2, media: bare(5001), mediaCount: 1, price: 0 });

    const afterPoll = mergeTopPage(withPhotoB, [fanMsg, srvPhotoB]);
    expect(afterPoll.find((m) => m._tempId === -2)).toMatchObject({ id: -2, _failed: true, _failedUncertain: true });
    expect(afterPoll.find((m) => m.id === 101)).toMatchObject({ _tempId: -3, _pending: false });

    const sseThread = [...failMsg([fanMsg, pendingHi(-1, T)], -1, UNCERTAIN), pendingHi(-2, T2)];
    const afterSse = insertOutboundEcho(sseThread, hi(102, T2));
    expect(afterSse.find((m) => m._tempId === -1)).toMatchObject({ id: -1, _failed: true, _failedUncertain: true });
    expect(afterSse.find((m) => m.id === 102)).toMatchObject({ _tempId: -2, _pending: false });
  });
});
