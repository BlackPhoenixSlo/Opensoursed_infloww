import { describe, expect, it } from "vitest";

import { scheduledRows, type SchedulesResp } from "@/hooks/scheduledRows";

const WHEN = "2099-01-01T10:00:00Z";
const broadcast = (id: string) => ({
  type: "chat", publishDateTime: WHEN,
  entity: { id, text: "hi list", userIds: [], userLists: [], groups: [], price: 0, mediaCount: 0, lockedText: false },
});

const MIXED: SchedulesResp = {
  list: [
    { type: "post", publishDateTime: WHEN, entity: { id: "900546198725955583", text: "a post" } },
    broadcast("900546198725955584"),
    broadcast("900546198725955585"),
    { type: "chat", publishDateTime: WHEN, entity: { id: 77, text: "of single", userIds: [5], price: 3, mediaCount: 1 } },
    { type: "chat", publishDateTime: WHEN, entity: { id: "abc", text: "bad id" } },
    { type: "chat", publishDateTime: WHEN, entity: { id: "", text: "empty id" } },
    { type: "chat", publishDateTime: WHEN, entity: { id: "12a", text: "mixed id" } },
    { type: "chat", publishDateTime: WHEN },
  ],
};

describe("scheduledRows", () => {
  it("keeps chat rows with a digit-string or safe-integer id, ids as strings digit for digit", () => {
    expect(scheduledRows(MIXED, "acc-f").rows.map((r) => r.id))
      .toEqual(["900546198725955584", "900546198725955585", "77"]);
  });

  it("keeps the two adjacent snowflakes distinct", () => {
    const [a, b] = scheduledRows(MIXED, "acc-f").rows;
    expect(a.id).toBe("900546198725955584");
    expect(b.id).toBe("900546198725955585");
    expect(a.id).not.toBe(b.id);
  });

  it("maps the other fields as before", () => {
    expect(scheduledRows(MIXED, "acc-o").rows[2]).toStrictEqual({
      id: "77", type: "chat", text: "of single", scheduledDate: WHEN, price: 3, lockedText: false, mediaCount: 1,
      media: [], userIds: [5], userLists: [], groups: [], __accountId: "acc-o",
    });
  });

  it("keeps the currency a row carries, and adds none", () => {
    const at = (currency?: string) => ({
      type: "chat", publishDateTime: WHEN, entity: { id: 78, text: "eur", userIds: [5], price: 3, ...(currency && { currency }) },
    });
    expect(scheduledRows({ list: [at("EUR")] }, "acc-p").rows[0].currency).toBe("EUR");
    expect(scheduledRows({ list: [at()] }, "acc-p").rows[0]).not.toHaveProperty("currency");
  });

  it.each([
    ["absent", {}, false],
    ["true", { incomplete: true }, true],
    ["false", { incomplete: false }, false],
    ["truthy non-boolean", { incomplete: "yes" }, false],
  ])("incomplete %s passes through", (_name, extra, want) => {
    expect(scheduledRows({ ...MIXED, ...extra } as SchedulesResp, "acc-f").incomplete).toBe(want);
  });

  it.each([900546198725955585, 1.5, Number.NaN, Infinity])("flags invalid numeric id %s as incomplete", (id) => {
    const exact = broadcast("900546198725955585");
    const lossy = { ...exact, entity: { ...exact.entity, id } };
    const { rows, incomplete } = scheduledRows({ list: [exact, lossy] }, "acc-f");
    expect(rows.map((row) => row.id)).toEqual([exact.entity.id]);
    expect(incomplete).toBe(true);
  });

  it("an empty response has no rows", () => {
    expect(scheduledRows({}, "acc-f")).toStrictEqual({ rows: [], incomplete: false });
  });
});
