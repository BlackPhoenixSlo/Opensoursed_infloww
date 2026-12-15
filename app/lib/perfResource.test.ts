import { describe, expect, it } from "vitest";

import { isHeadMessagesUrl } from "@/hooks/useChatMessages";
import { wireTimingOf, type WireEntry } from "@/lib/perfResource";

const URL_PART = "/api/of/v2/chats/42/messages?";
const entry = (name: string, startTime: number, responseEnd: number, o: Partial<WireEntry> = {}): WireEntry => ({
  name, startTime, fetchStart: startTime, requestStart: startTime + 10, responseStart: responseEnd - 5, responseEnd,
  transferSize: 1000, ...o,
});
const thread = (start: number, end: number, o: Partial<WireEntry> = {}) =>
  entry(`https://x.test/api/of/v2/chats/42/messages?limit=30&order=desc&peek=1`, start, end, o);

describe("wireTimingOf", () => {
  it.each<[string, WireEntry[], number, ReturnType<typeof wireTimingOf>]>([
    ["no entry", [], 0, undefined],
    ["other fan only", [entry("https://x.test/api/of/v2/chats/420/messages?limit=30", 100, 200)], 0, undefined],
    ["entry older than the send", [thread(50, 200)], 100, undefined],
    [
      "splits queue / ttfb / download",
      [thread(100, 3000, { fetchStart: 100, requestStart: 900, responseStart: 2000, transferSize: 41_000 })],
      100,
      { queueMs: 800, ttfbMs: 1100, dlMs: 1000, xferBytes: 41_000, overlap: 0 },
    ],
    [
      "counts requests that overlapped it, not ones before or after",
      [
        entry("https://x.test/a.jpg", 0, 50), entry("https://x.test/b.jpg", 90, 500),
        thread(100, 1000), entry("https://x.test/c.jpg", 900, 1200), entry("https://x.test/d.jpg", 1000, 1300),
      ],
      100,
      { queueMs: 10, ttfbMs: 885, dlMs: 5, xferBytes: 1000, overlap: 2 },
    ],
    ["latest read wins", [thread(100, 400), thread(500, 900, { transferSize: 7 })], 0, { queueMs: 10, ttfbMs: 385, dlMs: 5, xferBytes: 7, overlap: 0 }],
    ["no request timing (opaque)", [thread(100, 400, { requestStart: 0, responseStart: 0 })], 0, undefined],
    ["clamps negative queueMs from clock coarsening", [thread(100, 400, { fetchStart: 105, requestStart: 100 })], 100,
      { queueMs: 0, ttfbMs: 295, dlMs: 5, xferBytes: 1000, overlap: 0 }],
  ])("%s", (_name, entries, since, want) => {
    expect(wireTimingOf(entries, URL_PART, since)).toEqual(want);
  });

  it("isHeadMessagesUrl ignores concurrent older-page reads and send POSTs while honoring share tokens", () => {
    const head = entry("https://x.test/api/of/v2/chats/42/messages?limit=30&order=desc&t=tok", 100, 900, { transferSize: 4000 });
    const older = entry("https://x.test/api/of/v2/chats/42/messages?limit=30&order=desc&before_id=99&t=tok", 120, 300, { transferSize: 200 });
    const peek = entry("https://x.test/api/of/v2/chats/42/messages?limit=30&order=desc&peek=1", 130, 310, { transferSize: 300 });
    const sendPost = entry("https://x.test/api/of/v2/chats/42/messages?t=tok", 140, 250, { transferSize: 150 });
    expect(wireTimingOf([head, older, peek, sendPost], isHeadMessagesUrl(42, false), 100)).toEqual({
      queueMs: 10, ttfbMs: 785, dlMs: 5, xferBytes: 4000, overlap: 3,
    });
  });
});
