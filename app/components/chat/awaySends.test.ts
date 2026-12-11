import { describe, expect, it } from "vitest";

import { awaySendsReducer, NO_AWAY_SENDS, type AwaySendsAction, type AwaySendsState } from "./awaySends";

const mia = { accountId: "a", fanId: 1, fanName: "Mia" };
const ann = { accountId: "a", fanId: 2, fanName: "Ann" };
const run = (actions: AwaySendsAction[]): AwaySendsState => actions.reduce(awaySendsReducer, NO_AWAY_SENDS);
const phases = (s: AwaySendsState) => s.sends.map((o) => `${o.id}:${o.fanId}:${o.phase}${o.why ? `:${o.why}` : ""}`);

describe("awaySendsReducer", () => {
  it.each<[string, AwaySendsAction[], string[]]>([
    ["start translates", [{ type: "started", send: mia }], ["1:1:translating"]],
    ["two Fans translate side by side", [{ type: "started", send: mia }, { type: "started", send: ann }], ["1:1:translating", "2:2:translating"]],
    ["a new start replaces that Fan's old entry", [{ type: "started", send: mia }, { type: "failed", id: 1, why: "x" }, { type: "started", send: mia }], ["2:1:translating"]],
    ["failure keeps it as a notice", [{ type: "started", send: mia }, { type: "failed", id: 1, why: "the translation failed" }], ["1:1:failed:the translation failed"]],
    ["end drops it", [{ type: "started", send: mia }, { type: "ended", id: 1 }], []],
    ["a stale id changes nothing", [{ type: "started", send: mia }, { type: "started", send: mia }, { type: "ended", id: 1 }, { type: "failed", id: 1, why: "x" }], ["2:1:translating"]],
    ["a failed notice cannot fail again", [{ type: "started", send: mia }, { type: "failed", id: 1, why: "a" }, { type: "failed", id: 1, why: "b" }], ["1:1:failed:a"]],
    ["cleared empties", [{ type: "started", send: mia }, { type: "started", send: ann }, { type: "cleared" }], []],
  ])("%s", (_name, actions, want) => {
    expect(phases(run(actions))).toEqual(want);
  });

  it("a no-op returns the same state", () => {
    const s = run([{ type: "started", send: mia }]);
    expect(awaySendsReducer(s, { type: "ended", id: 9 })).toBe(s);
    expect(awaySendsReducer(NO_AWAY_SENDS, { type: "cleared" })).toBe(NO_AWAY_SENDS);
  });
});
