import type { PointerEvent as ReactPointerEvent } from "react";
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ORDER_HOLD_IDLE_MS } from "./fanListOrderHold";
import { useFanListOrderHold } from "./useFanListOrderHold";

const keyOf = (row: string) => row;
const live = (rows: string[], view = "all") => ({ rows, view });

let row: HTMLElement;
const mouse = (buttons: number) =>
  ({ pointerType: "mouse", button: 0, buttons, ctrlKey: false, target: row }) as unknown as ReactPointerEvent<HTMLDivElement>;

function mount() {
  const hook = renderHook(({ rows, view }) => useFanListOrderHold(rows, view, keyOf), { initialProps: live(["a", "b"]) });
  return {
    ...hook,
    shown: () => hook.result.current.shownRows,
    move: () => act(() => hook.result.current.onPointerMove(mouse(0))),
    press: () => act(() => hook.result.current.onPointerDown(mouse(1))),
    pointerUp: () => act(() => { window.dispatchEvent(new Event("pointerup")); }),
  };
}

beforeEach(() => {
  row = document.createElement("button");
  row.setAttribute("data-chat-row", "");
  vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("useFanListOrderHold", () => {
  it.each(["unmount", "view change"])("%s clears a pending press release", (how) => {
    const h = mount();
    h.press();
    h.pointerUp();
    expect(vi.getTimerCount()).toBe(1);
    if (how === "unmount") h.unmount();
    else h.rerender(live(["b", "a"], "unread"));
    expect(vi.getTimerCount()).toBe(0);
  });

  it("a view change mid-move clears the idle timer, and the next move holds the new view", () => {
    const h = mount();
    h.move();
    h.rerender(live(["b", "a"], "unread"));
    expect(h.shown()).toEqual(["b", "a"]);
    expect(vi.getTimerCount()).toBe(0);

    h.move();
    h.rerender(live(["c", "b", "a"], "unread"));
    expect(h.shown()).toEqual(["b", "a"]);
    act(() => { vi.advanceTimersByTime(ORDER_HOLD_IDLE_MS); });
    expect(h.shown()).toEqual(["c", "b", "a"]);
  });

  it("a view change mid-press drops its listeners, and the next press holds and ends in the new view", () => {
    const h = mount();
    h.press();
    h.rerender(live(["b", "a"], "unread"));
    expect(h.shown()).toEqual(["b", "a"]);
    h.pointerUp();
    expect(vi.getTimerCount()).toBe(0);

    h.press();
    h.rerender(live(["c", "b", "a"], "unread"));
    expect(h.shown()).toEqual(["b", "a"]);
    h.pointerUp();
    act(() => { vi.advanceTimersByTime(0); });
    expect(h.shown()).toEqual(["c", "b", "a"]);
  });
});
