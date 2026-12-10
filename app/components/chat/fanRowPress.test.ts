import { describe, expect, it } from "vitest";

import { IDLE_PRESS, pressStep, type Press, type PressAction, type PressEffect } from "./fanRowPress";

const down = (over: Partial<Extract<PressAction, { type: "down" }>> = {}): PressAction =>
  ({ type: "down", pointerType: "mouse", button: 0, mods: false, ...over });
const up = (inside = true): PressAction => ({ type: "up", inside });
const click: PressAction = { type: "click", pointer: true };
const keyClick: PressAction = { type: "click", pointer: false };
const settle: PressAction = { type: "settle" };

const run = (actions: PressAction[]) => {
  let s: Press = IDLE_PRESS;
  const effects: PressEffect[] = [];
  for (const a of actions) {
    const [next, effect] = pressStep(s, a);
    s = next;
    effects.push(effect);
  }
  return { state: s.kind, effects };
};

describe("pressStep", () => {
  it.each<[string, PressAction[], Press["kind"], PressEffect[]]>([
    ["mouse press selects, its click is swallowed", [down(), up(), click], "idle", ["select", null, "swallow"]],
    ["released outside the row reverts, no click follows", [down(), up(false)], "idle", ["select", "revert"]],
    ["pointercancel mid-press reverts", [down(), { type: "cancel" }], "idle", ["select", "revert"]],
    ["touch: click selects as before", [down({ pointerType: "touch" }), up(), click], "idle", [null, null, "select"]],
    ["pen: click selects as before", [down({ pointerType: "pen" }), up(), click], "idle", [null, null, "select"]],
    ["right button: no press select", [down({ button: 2 }), up(), click], "idle", [null, null, "select"]],
    ["middle button: no press select", [down({ button: 1 }), up(), click], "idle", [null, null, "select"]],
    ["modifier key: click selects as before", [down({ mods: true }), up(), click], "idle", [null, null, "select"]],
    ["keyboard click (no pointer) selects", [keyClick], "idle", ["select"]],
    ["keyboard click while a press is still held selects", [down(), up(), keyClick], "idle", ["select", null, "select"]],
    ["no click after the release: settle clears, the next click selects", [down(), up(), settle, click], "idle",
      ["select", null, null, "select"]],
    ["keyboard click after a reverted press selects", [down(), up(false), click], "idle", ["select", "revert", "select"]],
    ["up without a press does nothing", [up(false)], "idle", [null]],
    ["pressed until the click lands", [down(), up()], "pressed", ["select", null]],
  ])("%s", (_name, actions, state, effects) => {
    expect(run(actions)).toEqual({ state, effects });
  });
});
