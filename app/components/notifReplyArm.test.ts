import { describe, expect, it } from "vitest";

import { REPLY_IDLE, replyArmReducer, type ReplyArm, type ReplyArmAction } from "./notifReplyArm";

const run = (actions: ReplyArmAction[], from: ReplyArm = REPLY_IDLE) => actions.reduce(replyArmReducer, from);

describe("replyArmReducer", () => {
  it.each<[string, ReplyArmAction[], ReplyArm]>([
    ["idle until touched", [], { armed: false, draft: "" }],
    ["focus arms with no text", [{ type: "focus" }], { armed: true, draft: "" }],
    ["a keystroke arms and keeps the text", [{ type: "type", text: "h" }], { armed: true, draft: "h" }],
    ["focus then typing keeps the latest text", [{ type: "focus" }, { type: "type", text: "hi" }, { type: "type", text: "hi!" }],
      { armed: true, draft: "hi!" }],
    ["a refocus keeps the typed text", [{ type: "type", text: "hey" }, { type: "focus" }], { armed: true, draft: "hey" }],
  ])("%s", (_n, actions, want) => {
    expect(run(actions)).toEqual(want);
  });

  it("no-op actions return the same state", () => {
    const armed = run([{ type: "type", text: "x" }]);
    expect(replyArmReducer(armed, { type: "focus" })).toBe(armed);
    expect(replyArmReducer(armed, { type: "type", text: "x" })).toBe(armed);
  });
});
