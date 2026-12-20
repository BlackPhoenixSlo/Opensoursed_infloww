import { describe, expect, it } from "vitest";

import { CLOSED, isOpen, wordCardReducer, type Action, type WordCardState } from "./wordCard";

const A = {
  enter: { type: "enter" },
  leave: { type: "leave" },
  mouse: { type: "down", pointerType: "mouse" },
  touch: { type: "down", pointerType: "touch" },
  pen: { type: "down", pointerType: "pen" },
  focus: { type: "focus" },
  blur: { type: "blur" },
  click: { type: "click" },
  pick: { type: "pick" },
  dismiss: { type: "dismiss" },
} satisfies Record<string, Action>;
type Step = keyof typeof A;

const run = (steps: Step[], from: WordCardState = CLOSED) => steps.map((s) => A[s] as Action).reduce(wordCardReducer, from);
const touchTap: Step[] = ["touch", "enter", "focus", "click"];
const mouseClick: Step[] = ["enter", "mouse", "focus", "click"];

describe("wordCardReducer", () => {
  it.each<[string, Step[], boolean]>([
    ["hover opens", ["enter"], true],
    ["mouse leave closes", ["enter", "leave"], false],
    ["keyboard focus opens", ["focus"], true],
    ["blur closes", ["focus", "blur"], false],
    ["blur keeps it open while the pointer is over the card", ["enter", "focus", "blur"], true],
    ["touch tap opens", touchTap, true],
    ["pen tap opens", ["pen", "click"], true],
    ["second touch tap closes despite emulated hover and focus", [...touchTap, ...touchTap], false],
    ["third touch tap reopens", [...touchTap, ...touchTap, ...touchTap], true],
    ["a mouse click does not latch after leave", [...mouseClick, "leave"], false],
    ["mouse-caused focus does not open", ["mouse", "focus"], false],
    ["keyboard focus after a blur opens again", ["mouse", "focus", "blur", "focus"], true],
    ["leave after a touch tap keeps it open", [...touchTap, "leave"], true],
    ["dismiss clears focus and hover", ["enter", "focus", "dismiss"], false],
    ["dismiss clears a tap", [...touchTap, "dismiss"], false],
    ["pick on a tapped card closes it", ["touch", "click", "pick"], false],
    ["pick keeps keyboard focus open", ["focus", "touch", "click", "pick"], true],
    ["pick after a mouse press lets keyboard focus open", ["mouse", "pick", "focus"], true],
  ])("%s", (_name, steps, open) => {
    expect(isOpen(run(steps))).toBe(open);
  });

  it("dismiss and tap-close clear every flag", () => {
    expect(run([...touchTap, ...touchTap])).toEqual(CLOSED);
    expect(run([...touchTap, "dismiss"])).toEqual(CLOSED);
  });

  it("a no-op action keeps the same state object", () => {
    const s = run(["enter"]);
    expect(wordCardReducer(s, A.enter)).toBe(s);
    expect(wordCardReducer(CLOSED, A.dismiss)).toBe(CLOSED);
    expect(wordCardReducer(CLOSED, A.click)).toBe(CLOSED);
  });
});
