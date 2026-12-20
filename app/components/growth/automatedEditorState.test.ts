import { describe, expect, it } from "vitest";

import { automatedEditorReducer, formatSavedAt, initAutomatedEditor, isDirty, showSaved, type EditorAction, type EditorState } from "./automatedEditorState";

const start = initAutomatedEditor("Purchased", "acc-1");
const run = (actions: EditorAction[], s: EditorState = start) => actions.reduce(automatedEditorReducer, s);
const FIXED_TIME = Date.UTC(2026, 5, 25, 14, 21);

describe("automatedEditorReducer", () => {
  it.each<[string, EditorAction[], Partial<EditorState>, boolean]>([
    ["opens clean on its trigger and Creator", [], { trigger: "Purchased", accountId: "acc-1", pendingSwitch: null }, false],
    ["a touch dirties", [{ type: "touch" }], {}, true],
    ["saved after a touch cleans", [{ type: "touch" }, { type: "saveStart", run: "save" }, { type: "saved", at: FIXED_TIME }], {}, false],
    ["a touch while saving stays dirty after saved", [{ type: "touch" }, { type: "saveStart", run: "save" }, { type: "touch" }, { type: "saved", at: FIXED_TIME }], {}, true],
    ["clean trigger switch applies at once", [{ type: "switch", to: { trigger: "Expired" } }],
      { trigger: "Expired", accountId: "acc-1", pendingSwitch: null }, false],
    ["clean Creator switch applies at once", [{ type: "switch", to: { accountId: "acc-2" } }],
      { trigger: "Purchased", accountId: "acc-2", pendingSwitch: null }, false],
    ["dirty switch waits for an answer", [{ type: "touch" }, { type: "switch", to: { trigger: "Expired" } }],
      { trigger: "Purchased", pendingSwitch: { trigger: "Expired" } }, true],
    ["confirm applies the waiting switch and drops the draft",
      [{ type: "touch" }, { type: "switch", to: { accountId: "acc-2" } }, { type: "confirm" }],
      { trigger: "Purchased", accountId: "acc-2", pendingSwitch: null }, false],
    ["cancel keeps the draft where it was",
      [{ type: "touch" }, { type: "switch", to: { trigger: "Expired" } }, { type: "cancel" }],
      { trigger: "Purchased", pendingSwitch: null }, true],
    ["switching to the same place is a no-op", [{ type: "touch" }, { type: "switch", to: { trigger: "Purchased" } }],
      { pendingSwitch: null }, true],
    ["a switch while saving is refused", [{ type: "touch" }, { type: "saveStart", run: "save" }, { type: "switch", to: { trigger: "Expired" } }],
      { trigger: "Purchased", pendingSwitch: null, savingAt: 1 }, true],
    ["a clean switch discards nothing", [{ type: "switch", to: { trigger: "Expired" } }], { discarded: null }, false],
    ["a confirmed dirty switch names the discarded draft",
      [{ type: "touch" }, { type: "switch", to: { accountId: "acc-2" } }, { type: "confirm" }],
      { discarded: { trigger: "Purchased", accountId: "acc-1" }, closed: false }, false],
    ["a clean close closes at once", [{ type: "close" }], { closed: true, discarded: null }, false],
    ["a dirty close waits for an answer", [{ type: "touch" }, { type: "close" }],
      { closed: false, pendingSwitch: { close: true } }, true],
    ["a confirmed dirty close closes and names the discarded draft", [{ type: "touch" }, { type: "close" }, { type: "confirm" }],
      { closed: true, pendingSwitch: null, discarded: { trigger: "Purchased", accountId: "acc-1" } }, true],
    ["a close while saving is refused", [{ type: "saveStart", run: "save" }, { type: "close" }],
      { closed: false, pendingSwitch: null, savingAt: 0 }, false],
    ["Turn off keeps unsaved edits dirty", [{ type: "touch" }, { type: "saveStart", run: "turnOff" }, { type: "saved", at: FIXED_TIME }],
      { savingAt: null, running: null, savedAt: null }, true],
    ["navAway records where the editor goes and names the draft it drops", [{ type: "touch" }, { type: "navAway", to: { to: "Expired", accountId: "acc-1" } }],
      { leavingTo: { to: "Expired", accountId: "acc-1" }, discarded: { trigger: "Purchased", accountId: "acc-1" }, closed: false }, true],
    ["navAway from a clean editor names no draft", [{ type: "navAway", to: { to: "Expired", accountId: "acc-1" } }],
      { leavingTo: { to: "Expired", accountId: "acc-1" }, discarded: null }, false],
    ["navAway with no Creator names no draft", [{ type: "navAway", to: { to: "Expired", accountId: null } }],
      { leavingTo: { to: "Expired", accountId: null }, discarded: null }, false],
    ["opens with nowhere to leave to", [], { leavingTo: null }, false],
    ["a cancelled dirty close keeps the draft open", [{ type: "touch" }, { type: "close" }, { type: "cancel" }],
      { closed: false, pendingSwitch: null, discarded: null }, true],
  ])("%s", (_name, actions, want, dirty) => {
    const s = run(actions);
    expect(s).toMatchObject(want);
    expect(isDirty(s)).toBe(dirty);
  });

  it.each<[string, EditorAction[], boolean]>([
    ["never saved", [{ type: "touch" }], false],
    ["saved and untouched since", [{ type: "touch" }, { type: "saveStart", run: "save" }, { type: "saved", at: FIXED_TIME }], true],
    ["saved, then touched", [{ type: "saveStart", run: "save" }, { type: "saved", at: FIXED_TIME }, { type: "touch" }], false],
    ["saved, then a failed save", [{ type: "saveStart", run: "save" }, { type: "saved", at: FIXED_TIME }, { type: "saveStart", run: "save" }, { type: "saveFailed" }], false],
    ["saved, then switched", [{ type: "saveStart", run: "save" }, { type: "saved", at: FIXED_TIME }, { type: "switch", to: { trigger: "Expired" } }], false],
  ])("showSaved: %s", (_name, actions, want) => {
    expect(showSaved(run(actions))).toBe(want);
  });

  it("records savedTime on saved, clears on saveFailed/switch, keeps on turnOff", () => {
    const saved = run([{ type: "saveStart", run: "save" }, { type: "saved", at: FIXED_TIME }]);
    expect(saved.savedTime).toBe(FIXED_TIME);
    expect(run([{ type: "saveStart", run: "turnOff" }, { type: "saved", at: FIXED_TIME + 60_000 }], saved).savedTime).toBe(FIXED_TIME);
    expect(run([{ type: "saveStart", run: "save" }, { type: "saveFailed" }], saved).savedTime).toBeNull();
    expect(run([{ type: "switch", to: { trigger: "Expired" } }], saved).savedTime).toBeNull();
  });

  it("formatSavedAt formats in the requested time zone", () => {
    expect(formatSavedAt(FIXED_TIME, "UTC").replace(/\s+/g, " ")).toBe("Jun 25, 2:21 PM");
    expect(formatSavedAt(FIXED_TIME, "Europe/Berlin").replace(/\s+/g, " ")).toBe("Jun 25, 4:21 PM");
  });
});
