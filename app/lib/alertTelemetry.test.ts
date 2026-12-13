import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

type Row = { kind: string; meta?: Record<string, unknown> };
let rows: Row[];
let unsub = () => {};
let t: typeof import("./alertTelemetry");

beforeEach(async () => {
  vi.resetModules();
  rows = [];
  t = await import("./alertTelemetry");
  unsub = (await import("./perfLog")).perfLogSubscribe((e) => { rows.push(e as Row); });
});

afterEach(() => unsub());

const outcomes = () => rows.filter((r) => r.kind === "purchase.toast").map((r) => r.meta?.outcome);

describe("purchase.toast bookkeeping", () => {
  it("noteAlert after the frame waited → emits then; a toast beats a later off", () => {
    const seen = t.purchaseSeen("100", { source: "live" }, undefined, false);
    t.purchaseShownAsNoted("31013", seen);
    expect(outcomes()).toEqual([]);
    t.noteAlert("100", "31013");
    t.noteAlert("100", "31014");
    t.noteAlert("100", "31014", "off");
    t.purchaseShownAsNoted("31014", seen);
    expect(outcomes()).toEqual(["toast", "toast"]);
  });

  it("unmatched notes are capped at 500, oldest dropped", () => {
    for (let i = 0; i <= 500; i++) t.noteAlert("100", `n${i}`);
    const seen = t.purchaseSeen("100", {}, undefined, false);
    t.purchaseShownAsNoted("n0", seen);
    t.purchaseShownAsNoted("n1", seen);
    expect(outcomes()).toEqual(["toast"]);
  });

  it("sent rows are capped at 5000, oldest dropped", () => {
    const seen = t.purchaseSeen("100", {}, undefined, false);
    for (let i = 0; i <= 5_000; i++) t.purchaseShown(`s${i}`, seen);
    rows = [];
    t.purchaseShown("s1", seen);
    t.purchaseShown("s0", seen);
    expect(outcomes()).toEqual(["toast"]);
  });
});
