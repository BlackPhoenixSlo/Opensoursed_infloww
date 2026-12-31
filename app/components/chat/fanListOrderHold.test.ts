import { describe, expect, it } from "vitest";

import {
  applyHeldOrder,
  initialOrderHold,
  orderHoldReducer,
  orderHoldView,
  type OrderHoldAction,
  type OrderHoldState,
} from "./fanListOrderHold";

interface Row {
  key: string;
  text: string;
}

const r = (key: string, text = key): Row => ({ key, text });
const keyOf = (row: Row) => row.key;
const A = r("a:1", "A");
const B = r("a:2", "B");
const C = r("a:3", "C");
const D = r("a:4", "D");
const E = r("a:5", "E");
const X = r("b:9", "X");
const SNAP = [A, B, C];

type View = Parameters<typeof orderHoldView>[0];
const baseView: View = {
  pagingView: '["all","1,2","b:all",""]',
  sortMode: "recent",
  aiReplies: false,
  hidden: false,
  inboxPickKey: "1:,2:",
};
const V0 = orderHoldView(baseView);
const run = (actions: OrderHoldAction<Row>[], from = initialOrderHold<Row>(V0)): OrderHoldState<Row> =>
  actions.reduce(orderHoldReducer, from);

describe("orderHoldReducer", () => {
  it.each<[string, OrderHoldAction<Row>[], Partial<OrderHoldState<Row>>]>([
    ["starts unheld", [], { view: V0, moving: false, pressing: false, held: null }],
    ["move on empty list does not hold", [{ type: "move", rows: [] }], { moving: false, pressing: false, held: null }],
    ["pressStart on empty list does not hold", [{ type: "pressStart", rows: [] }], { moving: false, pressing: false, held: null }],
    ["move captures rows", [{ type: "move", rows: SNAP }], { moving: true, pressing: false, held: SNAP }],
    ["idle releases a move hold", [{ type: "move", rows: SNAP }, { type: "idle" }], { moving: false, pressing: false, held: null }],
    ["leave releases a move hold", [{ type: "move", rows: SNAP }, { type: "leave" }], { moving: false, pressing: false, held: null }],
    ["pressStart captures rows without move", [{ type: "pressStart", rows: SNAP }], { moving: false, pressing: true, held: SNAP }],
    ["pressEnd releases a press-only hold", [{ type: "pressStart", rows: SNAP }, { type: "pressEnd" }], { moving: false, pressing: false, held: null }],
    ["idle during press keeps hold until pressEnd",
      [{ type: "move", rows: SNAP }, { type: "pressStart", rows: [X] }, { type: "idle" }],
      { moving: false, pressing: true, held: SNAP }],
    ["leave during press keeps hold until pressEnd",
      [{ type: "move", rows: SNAP }, { type: "pressStart", rows: [X] }, { type: "leave" }],
      { moving: false, pressing: true, held: SNAP }],
    ["pressEnd after idle releases hold",
      [{ type: "move", rows: SNAP }, { type: "pressStart", rows: [X] }, { type: "idle" }, { type: "pressEnd" }],
      { moving: false, pressing: false, held: null }],
    ["pressEnd while still moving keeps hold until idle",
      [{ type: "move", rows: SNAP }, { type: "pressStart", rows: [X] }, { type: "pressEnd" }],
      { moving: true, pressing: false, held: SNAP }],
    ["move during press keeps existing snapshot",
      [{ type: "pressStart", rows: SNAP }, { type: "move", rows: [X] }],
      { moving: true, pressing: true, held: SNAP }],
    ["adoptTail appends rows to held snapshot",
      [{ type: "move", rows: SNAP }, { type: "adoptTail", tail: [D, E] }],
      { moving: true, pressing: false, held: [A, B, C, D, E] }],
    ["adoptTail when unheld is a no-op", [{ type: "adoptTail", tail: [D] }], { held: null }],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });

  it("repeated move / idle / leave / pressStart / pressEnd / same-view resetFor keep state identity", () => {
    const idle = initialOrderHold<Row>(V0);
    expect(orderHoldReducer(idle, { type: "idle" })).toBe(idle);
    expect(orderHoldReducer(idle, { type: "leave" })).toBe(idle);
    expect(orderHoldReducer(idle, { type: "pressEnd" })).toBe(idle);
    expect(orderHoldReducer(idle, { type: "resetFor", view: V0 })).toBe(idle);

    const moving = orderHoldReducer(idle, { type: "move", rows: SNAP });
    expect(orderHoldReducer(moving, { type: "move", rows: [X] })).toBe(moving);
    expect(orderHoldReducer(moving, { type: "adoptTail", tail: [] })).toBe(moving);

    const pressed = orderHoldReducer(idle, { type: "pressStart", rows: SNAP });
    expect(orderHoldReducer(pressed, { type: "pressStart", rows: [X] })).toBe(pressed);
  });

  it.each<[string, Partial<View>]>([
    ["filter / search / scope (pagingView)", { pagingView: '["all","1,2","b:unread",""]' }],
    ["sortMode", { sortMode: "spend" }],
    ["aiReplies", { aiReplies: true }],
    ["hidden", { hidden: true }],
    ["Split Inbox group", { inboxPickKey: "1:1,2:1" }],
  ])("resetFor releases hold at once on %s change", (_name, change) => {
    const held = run([{ type: "move", rows: SNAP }, { type: "pressStart", rows: SNAP }]);
    const nextView = orderHoldView({ ...baseView, ...change });
    expect(orderHoldReducer(held, { type: "resetFor", view: nextView })).toEqual(initialOrderHold(nextView));
  });
});

describe("applyHeldOrder", () => {
  const C2 = r("a:3", "C-updated");
  const A2 = r("a:1", "A-updated");

  it.each<[string, readonly Row[], readonly Row[] | null, readonly Row[], readonly Row[]]>([
    ["unheld returns live unchanged", [X, A, B], null, [X, A, B], []],
    ["new row on top waits until release", [X, A, B, C], SNAP, [A, B, C], []],
    ["new row in middle waits until release", [A, X, B, C], SNAP, [A, B, C], []],
    ["existing row jumping to top stays in place with live content", [C2, A, B], SNAP, [A, B, C2], []],
    ["existing row moving down stays in place with live content", [B, C, A2], SNAP, [A2, B, C], []],
    ["dropped top row keeps its place", [B, C], SNAP, [A, B, C], []],
    ["dropped middle row keeps its place", [A, C], SNAP, [A, B, C], []],
    ["all held rows dropped with new arrival keeps held set only", [X], SNAP, [A, B, C], []],
    ["all held rows dropped with empty live keeps held set", [], SNAP, [A, B, C], []],
    ["load more appends older rows at end at once", [A, B, C, D, E], SNAP, [A, B, C, D, E], [D, E]],
    ["top arrival waits while load more still appends at end", [X, C2, A, B, D, E], SNAP, [A, B, C2, D, E], [D, E]],
    ["dropped row kept while load more appends at end", [A, B, D, E], SNAP, [A, B, C, D, E], [D, E]],
    ["duplicate keys in tail are deduplicated", [A, B, C, D, r("a:4", "D-dup"), E], SNAP, [A, B, C, D, E], [D, E]],
  ])("%s", (_name, live, held, wantRows, wantTail) => {
    const out = applyHeldOrder(live, held, keyOf);
    expect(out.rows).toEqual(wantRows);
    expect(out.tail).toEqual(wantTail);
  });

  it("keeps live array identity when unheld or when held matches live identically", () => {
    const live = [A, B, C];
    expect(applyHeldOrder(live, null, keyOf).rows).toBe(live);
    expect(applyHeldOrder(live, [A, B, C], keyOf).rows).toBe(live);
  });
});
