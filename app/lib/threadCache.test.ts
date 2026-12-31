import { describe, expect, it } from "vitest";

import {
  appendMsg, dropMsg, dropTombstoned, echoSettled, evictMessage, failMsg, insertByCreatedAt, insertMsg, insertOutboundEcho, previewAfterDelete, reconcileMsg, tombstoneMessage, trimThread,
} from "@/lib/threadCache";
import type { OFMessage } from "@/lib/relay";
import { UNCERTAIN } from "@/lib/sendFailure";

const msg = (id: number, extra: Partial<OFMessage> = {}): OFMessage =>
  ({ id, text: `m${id}`, createdAt: `2026-10-01T00:00:0${Math.abs(id) % 10}Z`, media: [], ...extra }) as OFMessage;
const opt = (tempId: number, extra: Partial<OFMessage> = {}) => msg(tempId, { _tempId: tempId, _pending: true, ...extra });
const idsOf = (l: OFMessage[]) => l.map((m) => m.id);

describe("appendMsg", () => {
  it.each([
    ["new id appended", [msg(1)], msg(2), [1, 2], false],
    ["id already there → same ref", [msg(1), msg(2)], msg(2), [1, 2], true],
    ["string id '2' vs 2 → same ref", [msg(2)], { ...msg(2), id: "2" as unknown as number }, [2], true],
    ["empty", [], msg(1), [1], false],
  ] as const)("%s", (_n, prev, m, want, same) => {
    const p = [...prev];
    const out = appendMsg(p, m);
    expect(idsOf(out)).toEqual(want);
    expect(out === p).toBe(same);
  });
});

describe("reconcileMsg", () => {
  const media = [{ id: 7, files: { thumb: { url: "blob:t" } } }] as unknown as OFMessage["media"];
  const bare = [{ id: 7, files: {} }] as unknown as OFMessage["media"];
  it.each([
    ["optimistic row takes the server id", [msg(1), opt(-5)], -5, msg(9), [1, 9]],
    ["SSE echo first: optimistic dropped, echo kept once", [msg(1), msg(9), opt(-5)], -5, msg(9), [1, 9]],
    ["unknown tempId: nothing replaced", [msg(1)], -5, msg(9), [1]],
  ] as const)("%s", (_n, prev, tempId, server, want) => {
    expect(idsOf(reconcileMsg([...prev], tempId, server))).toEqual(want);
  });
  it("keeps the optimistic media urls while the CDN has none, stamped with its tempId", () => {
    const out = reconcileMsg([opt(-5, { media })], -5, msg(9, { media: bare }));
    expect(out[0]).toMatchObject({ id: 9, _pending: false, _tempId: -5 });
    expect(out[0].media[0].files).toEqual(media[0].files);
  });
  it("SSE echo first: the echo row gets the optimistic media fallback", () => {
    const out = reconcileMsg([msg(9, { media: bare }), opt(-5, { media })], -5, msg(9));
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ id: 9, _tempId: -5 });
    expect(out[0].media[0].files).toEqual(media[0].files);
  });
});

describe("outbound SSE echo before the POST reply", () => {
  const quote = { id: 3, text: "fan line" };
  const reply = { replyToMessageId: 3, replyToMessage: quote };
  const pending = () => opt(-5, { text: "hey you", price: 0, mediaCount: 0, ...reply });
  const echo = (extra: Partial<OFMessage> = {}) => msg(9, { text: "<p>hey you</p>", price: 0, mediaCount: 0, ...extra });

  it("echo takes over the pending row: 1 bubble, quote kept, then reconcile stays 1 with quote", () => {
    const afterEcho = insertOutboundEcho([msg(1), pending()], echo());
    expect(idsOf(afterEcho)).toEqual([1, 9]);
    expect(afterEcho[1]).toMatchObject({ _tempId: -5, _pending: false, ...reply });
    const done = reconcileMsg(afterEcho, -5, msg(9, { text: "<p>hey you</p>" }));
    expect(idsOf(done)).toEqual([1, 9]);
    expect(done[1]).toMatchObject({ _tempId: -5, _pending: false, ...reply });
  });
  it("keeps the local media previews while the echo has none", () => {
    const media = [{ id: 7, files: { thumb: { url: "blob:t" } } }] as unknown as OFMessage["media"];
    const out = insertOutboundEcho([opt(-5, { text: "x", media, mediaCount: 1 })], echo({ text: "x", mediaCount: 1 }));
    expect(out).toHaveLength(1);
    expect(out[0].media).toEqual(media);
  });
  it("matches the oldest of two identical pending rows", () => {
    const out = insertOutboundEcho([opt(-5, { text: "a" }), opt(-6, { text: "a" })], echo({ text: "a" }));
    expect(idsOf(out)).toEqual([9, -6]);
  });
  it.each([
    ["different text", echo({ text: "other" })],
    ["different price", echo({ price: 10 })],
    ["different mediaCount", echo({ mediaCount: 2 })],
  ] as const)("%s: no merge, 2 bubbles", (_n, e) => {
    const out = insertOutboundEcho([pending()], e);
    expect(out).toHaveLength(2);
    expect(out.find((m) => m._tempId === -5)).toMatchObject({ id: -5, _pending: true });
  });
  it("failed row never absorbs the echo", () => {
    const failed = failMsg([pending()], -5);
    expect(insertOutboundEcho(failed, echo())).toHaveLength(2);
  });
  it("echo id already there → same ref", () => {
    const prev = [msg(9)];
    expect(insertOutboundEcho(prev, echo())).toBe(prev);
  });
  it("echoed row survives a later uncertain fail or drop (it was delivered)", () => {
    const afterEcho = insertOutboundEcho([pending()], echo());
    const [row] = failMsg(afterEcho, -5, UNCERTAIN);
    expect(row).toMatchObject({ id: 9, _tempId: -5, _pending: false });
    expect(row._failed).toBeFalsy();
    expect(idsOf(dropMsg(afterEcho, -5))).toEqual([9]);
  });
  it("uncertain-failed row absorbs its echo and shows delivered", () => {
    const lost = failMsg([msg(1), pending()], -5, UNCERTAIN);
    const out = insertOutboundEcho(lost, echo());
    expect(idsOf(out)).toEqual([1, 9]);
    expect(out[1]).toMatchObject({ _tempId: -5, _pending: false, ...reply });
    expect(out[1]._failed).toBeFalsy();
    expect(out[1]._failedUncertain).toBeFalsy();
  });
  it.each([
    ["refused", { reason: "nope" }],
    ["no failure given", undefined],
  ] as const)("foreign echo took the row, POST %s: echo kept as its own row, ours failed with Retry", (_n, failure) => {
    const afterEcho = insertOutboundEcho([msg(1), pending()], echo());
    const out = failMsg(afterEcho, -5, failure);
    expect(out).toHaveLength(3);
    const ours = out.find((m) => m._tempId === -5)!;
    expect(ours).toMatchObject({ id: -5, _failed: true, _pending: false, _failedReason: failure?.reason, ...reply });
    expect(ours._echo).toBeUndefined();
    const theirs = out.find((m) => m.id === 9)!;
    expect(theirs._tempId).toBeUndefined();
    expect(theirs.text).toBe("<p>hey you</p>");
    expect(idsOf(dropMsg(out, -5))).toEqual([1, 9]);
  });
  it("foreign echo took the row, POST lands with another id: both messages show", () => {
    const afterEcho = insertOutboundEcho([msg(1), pending()], echo());
    const out = reconcileMsg(afterEcho, -5, msg(12, { text: "<p>hey you</p>" }));
    expect(idsOf(out).map(Number).sort((a, b) => a - b)).toEqual([1, 9, 12]);
    expect(out.find((m) => m.id === 12)).toMatchObject({ _tempId: -5, _pending: false, ...reply });
    expect(out.find((m) => m.id === 12)?._echo).toBeUndefined();
    expect(out.find((m) => m.id === 9)?._tempId).toBeUndefined();
  });
  it("foreign echo took the row, POST id already in the thread: foreign echo restored, no duplicate", () => {
    const afterEcho = insertOutboundEcho([msg(1), pending()], echo());
    const out = reconcileMsg([...afterEcho, msg(12)], -5, msg(12));
    expect(idsOf(out).map(Number).sort((a, b) => a - b)).toEqual([1, 9, 12]);
    expect(out.find((m) => m.id === 9)?._tempId).toBeUndefined();
  });
  it("our own echo, POST lands with the same id: one row, echo not duplicated", () => {
    const afterEcho = insertOutboundEcho([msg(1), pending()], echo());
    const out = reconcileMsg(afterEcho, -5, msg(9, { text: "<p>hey you</p>" }));
    expect(idsOf(out)).toEqual([1, 9]);
    expect(out[1]._echo).toBeUndefined();
  });
  it("two identical quick sends then two echoes: two bubbles", () => {
    const one = insertOutboundEcho([opt(-5, { text: "a" }), opt(-6, { text: "a" })], echo({ text: "a" }));
    const two = insertOutboundEcho(one, msg(10, { text: "a", price: 0, mediaCount: 0 }));
    expect(idsOf(two)).toEqual([9, 10]);
  });
  it("echoSettled is true only once an echo took the row", () => {
    const prev = [pending()];
    expect(echoSettled(prev, -5)).toBe(false);
    expect(echoSettled(insertOutboundEcho(prev, echo()), -5)).toBe(true);
    expect(echoSettled(undefined, -5)).toBe(false);
  });
  it("reconcile against an existing real row without a quote keeps the reply quote", () => {
    const out = reconcileMsg([msg(9), pending()], -5, msg(9));
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({ id: 9, ...reply });
  });
  it("reconcile prefers the server's quote", () => {
    const serverQuote = { id: 3, text: "fan line (server)" };
    const out = reconcileMsg([msg(9), pending()], -5, msg(9, { replyToMessageId: 3, replyToMessage: serverQuote }));
    expect(out[0].replyToMessage).toEqual(serverQuote);
  });
  it("direct reconcile keeps the optimistic quote when the server omits it", () => {
    const out = reconcileMsg([pending()], -5, msg(9));
    expect(out[0]).toMatchObject({ id: 9, ...reply });
  });
});

describe("failMsg / dropMsg", () => {
  it("fail marks only its row", () => {
    const prev = [msg(1), opt(-5), opt(-6)];
    const out = failMsg(prev, -5, { reason: "nope", refusedMediaIds: [3] } as never);
    expect(out[1]).toMatchObject({ _failed: true, _pending: false, _failedReason: "nope", _failedMediaIds: [3] });
    expect(out[0]).toBe(prev[0]);
    expect(out[2]).toBe(prev[2]);
  });
  it("fail without a failure leaves reason/ids undefined", () => {
    const out = failMsg([opt(-5)], -5);
    expect(out[0]).toMatchObject({ _failed: true, _failedReason: undefined, _failedMediaIds: undefined });
  });
  it.each([
    ["drops its row", [msg(1), opt(-5)], -5, [1]],
    ["unknown tempId keeps every row", [msg(1), opt(-5)], -6, [1, -5]],
  ] as const)("drop: %s", (_n, prev, tempId, want) => {
    expect(idsOf(dropMsg([...prev], tempId))).toEqual(want);
  });
});

describe("insertByCreatedAt", () => {
  it.each([
    ["newest goes last", [msg(1), msg(2)], msg(3), [1, 2, 3]],
    ["older slots in by time", [msg(1), msg(3)], msg(2), [1, 2, 3]],
    ["tie keeps arrival order", [msg(1), msg(2)], { ...msg(12), createdAt: msg(2).createdAt }, [1, 2, 12]],
    ["zone-less live row sorts as UTC", [msg(1), msg(3)], { ...msg(2), createdAt: "2026-10-01 00:00:02" }, [1, 2, 3]],
  ] as const)("%s", (_n, prev, row, want) => {
    expect(idsOf(insertByCreatedAt([...prev], row))).toEqual(want);
  });
});

describe("insertMsg", () => {
  it.each([
    ["new id slots in by time", [msg(1), msg(3)], msg(2), [1, 2, 3], false],
    ["newest goes last", [msg(1)], msg(2), [1, 2], false],
    ["id already there → same ref", [msg(1), msg(2)], msg(2), [1, 2], true],
    ["string id '2' vs 2 → same ref", [msg(2)], { ...msg(2), id: "2" as unknown as number }, [2], true],
    ["empty", [], msg(1), [1], false],
  ] as const)("%s", (_n, prev, m, want, same) => {
    const p = [...prev];
    const out = insertMsg(p, m);
    expect(idsOf(out)).toEqual(want);
    expect(out === p).toBe(same);
  });
});

describe("trimThread", () => {
  const ids = (...xs: number[]) => xs.map((id) => (id <= 0 ? opt(id) : msg(id)));
  it.each<[string, OFMessage[], number, number[]]>([
    ["under the cap: untouched", ids(1, 2, 3), 5, [1, 2, 3]],
    ["exactly the cap: untouched", ids(1, 2, 3), 3, [1, 2, 3]],
    ["over the cap: keeps the newest", ids(1, 2, 3, 4, 5), 2, [4, 5]],
    ["optimistic tail rows ride along, not counted", ids(1, 2, 3, -1, -2), 2, [2, 3, -1, -2]],
    ["an optimistic row inside the cut is kept", ids(1, -3, 2, 3, 4), 2, [-3, 3, 4]],
    ["keep 0 leaves only optimistic rows", ids(1, 2, -1), 0, [-1]],
    ["empty", [], 3, []],
  ])("%s", (_n, list, keep, want) => {
    expect(idsOf(trimThread(list, keep))).toEqual(want);
  });

  it("returns the same reference when nothing is cut", () => {
    const list = ids(1, 2, 3);
    expect(trimThread(list, 3)).toBe(list);
  });

  it("keeps row identity (structural sharing)", () => {
    const list = ids(1, 2, 3);
    expect(trimThread(list, 2)[0]).toBe(list[1]);
  });

  it("a reconciled send (real id, _tempId kept) counts as real and can be cut", () => {
    const list = [msg(1, { _tempId: -9 }), msg(2), msg(3)];
    expect(idsOf(trimThread(list, 2))).toEqual([2, 3]);
  });

  it("snowflake string ids count as real", () => {
    const list = [{ ...msg(1), id: "900000000000000001" }, { ...msg(2), id: "900000000000000002" }] as unknown as OFMessage[];
    expect(trimThread(list, 1).map((m) => String(m.id))).toEqual(["900000000000000002"]);
  });
});

describe("evictMessage", () => {
  const snow = (id: string) => ({ ...msg(1), id }) as unknown as OFMessage;
  it.each([
    ["[A,B] minus B is [A]", [msg(1), msg(2)], 2, [1]],
    ["[A,B] minus A is [B]", [msg(1), msg(2)], 1, [2]],
    ["numeric row, string id", [msg(1), msg(2)], "2", [1]],
    ["string row, numeric id", [{ ...msg(1), id: "1" } as unknown as OFMessage, msg(2)], 1, [2]],
    ["snowflake string id", [snow("900000000000000001"), snow("900000000000000002")], "900000000000000002", ["900000000000000001"]],
  ] as const)("%s", (_n, list, id, want) => {
    expect(idsOf(evictMessage([...list], id))).toEqual(want);
  });

  it("a missing id leaves the list as the same reference", () => {
    const list = [msg(1), msg(2)];
    expect(evictMessage(list, 3)).toBe(list);
  });

  it("another Thread's list is untouched by an id it does not hold", () => {
    const a = [msg(1), msg(2)];
    const b = [msg(3), msg(4)];
    evictMessage(a, 2);
    expect(evictMessage(b, 2)).toBe(b);
    expect(idsOf(b)).toEqual([3, 4]);
  });
});

describe("message tombstones", () => {
  it("drop a tombstoned id for that account only, by string id", () => {
    tombstoneMessage("tomb-a", "900000000000000007");
    const list = [{ ...msg(1), id: "900000000000000007" }, msg(2)] as unknown as OFMessage[];
    expect(idsOf(dropTombstoned("tomb-a", list))).toEqual([2]);
    expect(dropTombstoned("tomb-b", list)).toBe(list);
  });

  it("an account with no tombstones gets the same reference back", () => {
    const list = [msg(1)];
    expect(dropTombstoned("tomb-none", list)).toBe(list);
  });

  it("hold at most 500 ids per account: the oldest falls out first", () => {
    for (let i = 1; i <= 501; i++) tombstoneMessage("tomb-cap", i);
    expect(idsOf(dropTombstoned("tomb-cap", [msg(1), msg(2), msg(501)]))).toEqual([1]);
  });
});

describe("previewAfterDelete", () => {
  const m = (id: number | string, createdAt: string, extra: Partial<OFMessage> = {}) =>
    ({ id, createdAt, text: `t${id}`, fromUser: { id: 1 }, media: [], ...extra }) as unknown as OFMessage;

  it.each([
    ["newest left after the gone one", [m(1, "2026-12-10T09:00:00Z"), m(2, "2026-12-10T10:00:00Z"), m(3, "2026-12-10T17:00:00Z")], 3, 2],
    ["order-independent", [m(2, "2026-12-10T10:00:00Z"), m(1, "2026-12-10T09:00:00Z"), m(3, "2026-12-10T17:00:00Z")], 3, 2],
    ["string snowflake id", [m("900000000000000001", "2026-12-10T09:00:00Z"), m("900000000000000002", "2026-12-10T10:00:00Z")], "900000000000000002", "900000000000000001"],
    ["skips optimistic/failed/scheduled", [m(1, "2026-12-10T09:00:00Z"), m(-9, "2026-12-10T11:00:00Z", { _tempId: -9 }),
      m(5, "2026-12-10T12:00:00Z", { _failed: true }), m(6, "2026-12-10T13:00:00Z", { _isFutureScheduled: true }), m(3, "2026-12-10T17:00:00Z")], 3, 1],
    ["keeps reconciled messages that still carry _tempId", [m(1, "2026-12-10T09:00:00Z"), m(4, "2026-12-10T11:00:00Z", { _tempId: -9 }), m(3, "2026-12-10T17:00:00Z")], 3, 4],
    ["only the gone one", [m(3, "2026-12-10T17:00:00Z")], 3, undefined],
    ["no thread", undefined, 3, undefined],
  ] as const)("%s", (_, list, gone, want) => {
    expect(previewAfterDelete(list as OFMessage[] | undefined, gone)?.id).toBe(want);
  });

  it("carries the preview fields and counts media when mediaCount is missing", () => {
    const got = previewAfterDelete([m(1, "2026-12-10T09:00:00Z", { media: [{} as never, {} as never], price: 5 })], 9);
    expect(got).toMatchObject({ id: 1, text: "t1", createdAt: "2026-12-10T09:00:00Z", mediaCount: 2, price: 5, fromUser: { id: 1 } });
  });
});
