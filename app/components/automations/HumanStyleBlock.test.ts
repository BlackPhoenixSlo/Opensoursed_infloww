import { describe, expect, it } from "vitest";
import { renderHook } from "@testing-library/react";

import { usePageSave } from "./HumanStyleBlock";

type Edit = { type: "field"; v: number };

function setup({
  pageFailed = false, pending = false, success = false, pageUnsaved = false,
} = {}) {
  const log: string[] = [];
  const m = {
    isPending: pending, isSuccess: success, isError: pageFailed,
    error: pageFailed ? new Error("page boom") : null,
    reset: () => log.push("reset"),
  };
  const { result } = renderHook(() => usePageSave<Edit>(m, pageUnsaved, (a) => log.push(`dispatch:${a.type}`)));
  return { ps: result.current, log };
}

describe("usePageSave edit", () => {
  it.each([
    { name: "no failed save: only dispatches", pageFailed: false, want: ["dispatch:field"] },
    { name: "failed page save: clears it, then dispatches", pageFailed: true, want: ["reset", "dispatch:field"] },
  ])("$name", ({ pageFailed, want }) => {
    const { ps, log } = setup({ pageFailed });
    ps.edit({ type: "field", v: 1 });
    expect(log).toEqual(want);
  });
});

describe("usePageSave save", () => {
  it("records the draft as sent, then runs the page mutate", () => {
    const { ps, log } = setup();
    ps.save(() => log.push("mutate"));
    expect(log).toEqual(["dispatch:saved", "mutate"]);
  });
});

describe("usePageSave verdict", () => {
  it.each([
    { name: "page saved, form clean", o: { success: true }, saved: true, error: null },
    { name: "edit since save", o: { success: true, pageUnsaved: true }, saved: false, error: null },
    { name: "page save failed", o: { pageFailed: true }, saved: false, error: "page boom" },
  ])("$name", ({ o, saved, error }) => {
    const { ps } = setup(o);
    expect(ps.saved).toBe(saved);
    expect(ps.error).toBe(error);
  });
});
