import { describe, expect, it } from "vitest";

import type { OFMessage } from "@/lib/relay";
import {
  grownAnchor, includeAnchor, settleAnchor, THREAD_ROWS_KEEP, THREAD_ROWS_MAX, THREAD_WINDOW, THREAD_WINDOW_INIT, THREAD_WINDOW_STEP,
  threadWindowReducer, windowStart, type ThreadWindow, type ThreadWindowAction,
} from "./threadWindow";

const rows = (n: number) => Array.from({ length: n }, (_, i) => ({ id: i + 1 }) as OFMessage);
const N = THREAD_WINDOW;

describe("settleAnchor", () => {
  it.each([
    ["short + loading: undecided", 3, false, undefined],
    ["short + settled: everything", 3, true, null],
    ["empty + settled: undecided", 0, true, undefined],
    ["exactly the window: undecided until settled", N, false, undefined],
    ["long: the newest window", 40, false, String(40 - N + 1)],
  ])("%s", (_, n, settled, want) => {
    expect(settleAnchor(rows(n), undefined, settled)).toBe(want);
  });

  it("keeps a decided anchor", () => {
    expect(settleAnchor(rows(40), "5", true)).toBe("5");
    expect(settleAnchor(rows(40), null, false)).toBe(null);
  });
});

describe("windowStart", () => {
  it("renders from the anchor and keeps appended rows", () => {
    const list = rows(40);
    expect(windowStart(list, "29")).toBe(28);
    expect(windowStart([...list, { id: 41 } as OFMessage], "29")).toBe(28);
  });

  it("a vanished anchor renders everything", () => {
    expect(windowStart(rows(40), "999")).toBe(0);
  });

  it("undecided shows at most the window", () => {
    expect(windowStart(rows(5), undefined)).toBe(0);
    expect(windowStart(rows(40), undefined)).toBe(40 - N);
  });
});

describe("grownAnchor", () => {
  it("moves the anchor up one step", () => {
    const list = rows(100);
    expect(grownAnchor(list, "80")).toBe(String(80 - THREAD_WINDOW_STEP));
  });

  it("reaching the top renders everything", () => {
    expect(grownAnchor(rows(40), String(THREAD_WINDOW_STEP))).toBe(null);
  });
});

describe("includeAnchor", () => {
  const list = rows(40);
  it("widens to a hidden target with two rows of context", () => {
    expect(includeAnchor(list, "29", 10)).toBe("8");
    expect(includeAnchor(list, "29", 2)).toBe(null);
  });

  it("leaves the window alone for visible, unknown or no targets", () => {
    expect(includeAnchor(list, "29", 35)).toBe("29");
    expect(includeAnchor(list, "29", 999)).toBe("29");
    expect(includeAnchor(list, "29", null)).toBe("29");
  });
});

describe("threadWindowReducer", () => {
  const list = rows(40);
  const settle = (messages: OFMessage[], extra: Partial<{ headSettled: boolean; highlightId: number }> = {}) =>
    ({ type: "settle", messages, headSettled: false, ...extra }) as ThreadWindowAction;
  const run = (actions: ThreadWindowAction[]) => actions.reduce(threadWindowReducer, THREAD_WINDOW_INIT);
  const start = (s: ThreadWindow, messages: OFMessage[]) => windowStart(messages, s.anchor);
  const without = (id: number) => list.filter((m) => m.id !== id);

  it.each<[string, ThreadWindowAction[], OFMessage[], number]>([
    ["settle: newest window", [settle(list)], list, 40 - N],
    ["grow: one step up", [settle(list), { type: "grow", messages: list }], list, 40 - N - THREAD_WINDOW_STEP],
    ["highlight widens to it", [settle(list, { highlightId: 10 })], list, 7],
    ["jump widens to it", [settle(list), { type: "jump", id: "5" }, settle(list)], list, 2],
    ["appended row joins", [settle(list), settle([...list, { id: 41 } as OFMessage])], [...list, { id: 41 } as OFMessage], 40 - N],
    ["vanished anchor hands over to its successor", [settle(list), settle(without(29))], without(29), 28],
    ["vanished grown anchor keeps the grown size", [settle(list), { type: "grow", messages: list }, settle(without(5))], without(5), 4],
    ["grow after a vanished anchor still steps from it", [settle(list), { type: "grow", messages: without(29) }], without(29), 28 - THREAD_WINDOW_STEP],
    ["emptied list: undecided again", [settle(list), settle([])], [], 0],
  ])("%s", (_, actions, messages, want) => {
    expect(start(run(actions), messages)).toBe(want);
  });

  const shrink = (messages: OFMessage[]): ThreadWindowAction => ({ type: "shrink", messages });
  const long = rows(200);
  const reading = [settle(list), ...Array.from({ length: 160 }, (_, i) => settle(rows(41 + i)))];
  it.each<[string, ThreadWindowAction[], OFMessage[], number]>([
    ["a day of appended rows: back to the newest rows", [...reading, shrink(long)], long, 200 - THREAD_ROWS_KEEP],
    ["history paged in, back at the bottom", [settle(long), ...Array.from({ length: 9 }, () => ({ type: "grow", messages: long }) as const), shrink(long)], long, 200 - THREAD_ROWS_KEEP],
    ["on the way to a jump target: untouched", [settle(long), { type: "jump", id: "5" }, settle(long), shrink(long), settle(long)], long, 2],
    ["once the jump landed: back to the newest rows", [settle(long), { type: "jump", id: "5" }, settle(long), { type: "landed" }, shrink(long), settle(long)], long, 200 - THREAD_ROWS_KEEP],
    ["up to the limit: untouched", [settle(rows(THREAD_ROWS_MAX)), { type: "grow", messages: rows(THREAD_ROWS_MAX) }, { type: "grow", messages: rows(THREAD_ROWS_MAX) }, shrink(rows(THREAD_ROWS_MAX))], rows(THREAD_ROWS_MAX), 0],
  ])("shrink — %s", (_, actions, messages, want) => {
    expect(start(run(actions), messages)).toBe(want);
  });

  it("settle is idempotent (no render loop)", () => {
    for (const [prior, a] of [[[], settle(list)], [[settle(list)], settle(without(29))], [[], settle(rows(3))]] as const) {
      const once = threadWindowReducer(run([...prior]), a);
      expect(threadWindowReducer(once, a)).toBe(once);
    }
  });
});
