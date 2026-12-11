import { describe, expect, it } from "vitest";

import type { OFMessage } from "@/lib/relay";
import {
  grownAnchor, includeAnchor, settleAnchor, THREAD_WINDOW, THREAD_WINDOW_STEP, windowStart,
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
