import { describe, expect, it } from "vitest";

import type { FanvueMassMessage, FanvueQueueItem, MassQueueResp, PageParams } from "@/lib/fanvueReads";

import { MASS_INITIAL, massStatus, selectMass } from "./massMessagesView";
import { isDay } from "./fanvueListView";
import {
  buildQueueQuery, byDay, dayQuery, isMonth, massPaging, monthGrid, monthRange, queueEntries, queueFromSearch, queueInitial, queuePartial, queueToSearch, readQueueMass, shiftMonth,
  type MassPaging,
} from "./queueView";

const sched = (id: number, type: string, at: string): FanvueQueueItem => ({ id, type, publishDateTime: at, entity: { id, text: `t${id}`, mediaCount: 1 } });
const mass = (id: string, at: string, price = 0): FanvueMassMessage => ({ id, text: `m${id}`, scheduledDate: at, price, mediaCount: 0 });

describe("queue url", () => {
  it.each([
    ["", { month: "2026-12", filter: "all" }],
    ["month=2026-11", { month: "2026-11", filter: "all" }],
    ["month=2026-13&filter=bogus", { month: "2026-12", filter: "all" }],
    ["month=2026-02&filter=posts", { month: "2026-02", filter: "posts" }],
    ["month=0099-12", { month: "2026-12", filter: "all" }],
    ["month=0999-12", { month: "2026-12", filter: "all" }],
  ])("%s", (search, want) => {
    const v = queueFromSearch(search, "2026-12-02");
    expect(v).toEqual(queueInitial(want.month, want.filter as never));
    expect(new URLSearchParams(queueToSearch(v, "creator=c1")).get("month")).toBe(want.month);
  });

  it("all drops the filter param", () => {
    expect(queueToSearch(queueInitial("2026-11"), "filter=posts")).toBe("month=2026-11");
  });
});

describe("months", () => {
  it.each([
    ["2026-11", { from: "2026-11-01", to: "2026-11-30" }],
    ["2026-02", { from: "2026-02-01", to: "2026-02-28" }],
    ["2028-02", { from: "2028-02-01", to: "2028-02-29" }],
  ])("range %s", (m, want) => expect(monthRange(m)).toEqual(want));

  it.each([
    ["2026-12", 1, "2027-01"],
    ["2026-01", -1, "2025-12"],
    ["1000-01", -1, "1000-01"],
    ["9999-12", 1, "9999-12"],
  ])("shift %s %d", (m, n, want) => expect(shiftMonth(m, n)).toBe(want));

  it.each([
    ["2026-11", true, "2026-11-17", true],
    ["1000-01", true, "1000-01-01", true],
    ["0999-12", false, "0999-12-31", false],
    ["0099-12", false, "0099-12-31", false],
    ["2026-13", false, "2026-02-30", false],
  ])("one year rule: month %s %s, day %s %s", (m, monthOk, d, dayOk) => {
    expect(isMonth(m)).toBe(monthOk);
    expect(isDay(d)).toBe(dayOk);
    expect(dayQuery(d, "UTC") !== null).toBe(dayOk);
  });

  it("grid starts Monday and covers the month", () => {
    const g = monthGrid("2026-11");
    expect(g[0][0]).toEqual({ day: "2026-10-26", inMonth: false });
    expect(g.at(-1)!.at(-1)!.day! >= "2026-11-30").toBe(true);
    expect(g.flat().filter((d) => d.inMonth)).toHaveLength(30);
    expect(g.every((w) => w.length === 7)).toBe(true);
    expect(g.flat().every((d) => d.day !== null)).toBe(true);
  });

  it.each([
    ["1000-01", "first", 2],
    ["9999-12", "last", 2],
  ] as const)("%s: spillover days outside the supported years are blank", (m, end, blanks) => {
    const g = monthGrid(m).flat();
    const outside = g.filter((d) => d.day === null);
    expect(outside).toHaveLength(blanks);
    expect(outside.every((d) => !d.inMonth)).toBe(true);
    expect(g.filter((d) => d.inMonth)).toHaveLength(31);
    expect(g.every((d) => d.day === null || isDay(d.day))).toBe(true);
    expect((end === "first" ? g[0] : g.at(-1))!.day).toBeNull();
  });
});

describe("queueEntries", () => {
  const r = monthRange("2026-11");
  const s = [sched(1, "chat", "2026-11-16T13:00:00Z"), sched(2, "post", "2026-11-17T13:00:00Z"), sched(3, "stream", "2026-11-17T13:00:00Z"), sched(4, "post", "2026-12-17T13:00:00Z")];
  const m = [mass("1", "2026-11-16T13:00:00Z"), mass("9", "2026-11-18T14:00:00Z", 12)];

  it.each([
    ["all", ["s-1", "s-2", "m-9"]],
    ["posts", ["s-2"]],
    ["messages", ["s-1", "m-9"]],
  ] as const)("%s", (filter, keys) => {
    expect(queueEntries(s, m, filter, r).map((e) => e.key)).toEqual(keys);
  });

  it("mass rows carry the price", () => {
    expect(queueEntries([], m, "all", r).find((e) => e.key === "m-9")?.price).toBe(12);
  });

  it("groups by day", () => {
    expect([...byDay(queueEntries(s, m, "all", r)).keys()]).toEqual(["2026-11-16", "2026-11-17", "2026-11-18"]);
  });

  it("day query refuses bad days", () => {
    expect(dayQuery("2026-02-30", "UTC")).toBeNull();
    expect(dayQuery("2026-11-17", "UTC")?.schedules).toMatchObject({ publish_date: "2026-11-17", publish_date_end: "2026-11-17" });
    expect(dayQuery("9999-12-31", "UTC")?.schedules).toMatchObject({ publish_date: "9999-12-31" });
    expect(buildQueueQuery(queueInitial("9999-12"), "UTC")?.schedules).toMatchObject({ publish_date: "9999-12-01", publish_date_end: "9999-12-31" });
  });
});

describe("selectMass", () => {
  const now = new Date("2026-11-17T00:00:00Z");
  const rows = [mass("a", "2026-11-16T14:00:00Z"), mass("b", "2026-11-18T14:00:00Z"), mass("c", "2026-11-10T14:00:00Z")];

  it("status splits on now", () => {
    expect(rows.map((m) => massStatus(m, now))).toEqual(["sent", "scheduled", "sent"]);
  });

  const sent = (id: string, date: string): FanvueMassMessage => ({ id, text: `m${id}`, date, canUnsend: true });
  const mixed = [...rows, sent("d", "2026-11-16T10:00:00.000Z"), sent("e", "2026-11-01T12:00:00.000Z"), { id: "f", text: "no date" }];

  it("a sent row is sent at its date; no date at all is sent", () => {
    expect(mixed.map((m) => massStatus(m, now))).toEqual(["sent", "scheduled", "sent", "sent", "sent", "sent"]);
  });

  it.each([
    [MASS_INITIAL, ["b", "a", "d", "c", "e", "f"]],
    [{ ...MASS_INITIAL, sort: "oldest" as const }, ["f", "e", "c", "d", "a", "b"]],
    [{ ...MASS_INITIAL, filter: "sent" as const }, ["a", "d", "c", "e", "f"]],
    [{ ...MASS_INITIAL, filter: "scheduled" as const }, ["b"]],
    [{ ...MASS_INITIAL, range: { from: "2026-11-16", to: "2026-11-16" } }, ["a", "d"]],
    [{ ...MASS_INITIAL, range: { from: "2026-11-01", to: "2026-11-01" } }, ["e"]],
  ])("sent rows: %j", (v, ids) => {
    expect(selectMass(mixed, v, now).map((m) => m.id)).toEqual(ids);
  });

  it.each([
    [MASS_INITIAL, ["b", "a", "c"]],
    [{ ...MASS_INITIAL, sort: "oldest" as const }, ["c", "a", "b"]],
    [{ ...MASS_INITIAL, filter: "sent" as const }, ["a", "c"]],
    [{ ...MASS_INITIAL, filter: "scheduled" as const }, ["b"]],
    [{ ...MASS_INITIAL, range: { from: "2026-11-15", to: "2026-11-17" } }, ["a"]],
  ])("%j", (v, ids) => {
    expect(selectMass(rows, v, now).map((m) => m.id)).toEqual(ids);
  });
});

describe("queue mass paging", () => {
  const P: MassPaging = { limit: 2, maxPages: 3 };
  const page = (hasMore: boolean, ...days: string[]): MassQueueResp => ({
    hasMore, list: days.map((d, i) => mass(`${d}-${i}`, `${d}T12:00:00Z`)),
  });

  it.each<[string, MassQueueResp[], ReturnType<typeof massPaging>]>([
    ["first page", [], { next: { limit: 2, offset: 0 }, partial: false }],
    ["follows hasMore", [page(true, "2026-11-01", "2026-11-02")], { next: { limit: 2, offset: 2 }, partial: false }],
    ["stops when done", [page(false, "2026-11-01", "2026-11-02")], { next: null, partial: false }],
    ["no order is assumed: rows past the month still page on", [page(true, "2026-11-03", "2026-10-01")], { next: { limit: 2, offset: 2 }, partial: false }],
    ["nor rows after it", [page(true, "2026-11-29", "2027-01-01")], { next: { limit: 2, offset: 2 }, partial: false }],
    ["cap marks partial", [page(true, "2026-11-01"), page(true, "2026-11-02"), page(true, "2026-11-03")], { next: null, partial: true }],
    ["a sent row ends the scheduled rows: no more pages", [{ hasMore: true, list: [mass("1", "2026-11-20T12:00:00Z"), { id: "2", date: "2026-11-01T12:00:00Z" }] }], { next: null, partial: false }],
    ["cap with nothing more is complete", [page(true, "2026-11-01"), page(true, "2026-11-02"), page(false, "2026-11-03")], { next: null, partial: false }],
  ])("%s", (_n, got, want) => {
    expect(massPaging(P, got)).toEqual(want);
  });

  it("reads pages in order until the cap", async () => {
    const calls: PageParams[] = [];
    const out = await readQueueMass(async (p) => {
      calls.push(p);
      return page(true, "2026-11-10", "2026-11-10");
    }, P);
    expect(calls).toEqual([{ limit: 2, offset: 0 }, { limit: 2, offset: 2 }, { limit: 2, offset: 4 }]);
    expect(out.list).toHaveLength(6);
    expect(out.partial).toBe(true);
  });

  it.each([
    [{ hasMore: true }, undefined, true],
    [{ hasMore: false }, { list: [], partial: true }, true],
    [{}, { list: [], partial: false }, false],
    [{ hasMore: false }, undefined, false],
  ])("partial: schedules %j, mass %j → %s", (sch, m, want) => {
    expect(queuePartial(sch, m)).toBe(want);
  });

  it("one page with no more is complete", async () => {
    const out = await readQueueMass(async () => page(false, "2026-11-10"), P);
    expect(out).toMatchObject({ partial: false, list: [{ scheduledDate: "2026-11-10T12:00:00Z" }] });
  });
});
