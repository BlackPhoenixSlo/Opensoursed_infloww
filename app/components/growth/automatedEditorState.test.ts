import { describe, expect, it } from "vitest";

import { automatedEditorReducer, initAutomatedEditor, isDirty, showSaved, type EditorAction, type EditorState } from "./automatedEditorState";

const start = initAutomatedEditor("Purchased", "acc-1");
const run = (actions: EditorAction[], s: EditorState = start) => actions.reduce(automatedEditorReducer, s);

describe("automatedEditorReducer", () => {
  it.each<[string, EditorAction[], Partial<EditorState>, boolean]>([
    ["opens clean on its trigger and Creator", [], { trigger: "Purchased", accountId: "acc-1", pendingSwitch: null }, false],
    ["a touch dirties", [{ type: "touch" }], {}, true],
    ["saved after a touch cleans", [{ type: "touch" }, { type: "saveStart", run: "save" }, { type: "saved" }], {}, false],
    ["a touch while saving stays dirty after saved", [{ type: "touch" }, { type: "saveStart", run: "save" }, { type: "touch" }, { type: "saved" }], {}, true],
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
    ["Turn off keeps unsaved edits dirty", [{ type: "touch" }, { type: "saveStart", run: "turnOff" }, { type: "saved" }],
      { savingAt: null, running: null, savedAt: null }, true],
    ["a cancelled dirty close keeps the draft open", [{ type: "touch" }, { type: "close" }, { type: "cancel" }],
      { closed: false, pendingSwitch: null, discarded: null }, true],
  ])("%s", (_name, actions, want, dirty) => {
    const s = run(actions);
    expect(s).toMatchObject(want);
    expect(isDirty(s)).toBe(dirty);
  });

  it.each<[string, EditorAction[], boolean]>([
    ["never saved", [{ type: "touch" }], false],
    ["saved and untouched since", [{ type: "touch" }, { type: "saveStart", run: "save" }, { type: "saved" }], true],
    ["saved, then touched", [{ type: "saveStart", run: "save" }, { type: "saved" }, { type: "touch" }], false],
    ["saved, then a failed save", [{ type: "saveStart", run: "save" }, { type: "saved" }, { type: "saveStart", run: "save" }, { type: "saveFailed" }], false],
    ["saved, then switched", [{ type: "saveStart", run: "save" }, { type: "saved" }, { type: "switch", to: { trigger: "Expired" } }], false],
  ])("showSaved: %s", (_name, actions, want) => {
    expect(showSaved(run(actions))).toBe(want);
  });
});
