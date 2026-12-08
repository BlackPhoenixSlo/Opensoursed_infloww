import { describe, expect, it } from "vitest";

import { buildPayload, canSubmit, modelGroupFormReducer, type Action, type ModelGroupForm } from "./modelGroupForm";

const run = (actions: Action[], from: ModelGroupForm = null) => actions.reduce(modelGroupFormReducer, from);
const saved = { id: "g1", name: "Night shift", accountIds: ["a", "b"] };

describe("modelGroupFormReducer", () => {
  it.each<[string, Action[], ModelGroupForm]>([
    ["closed by default", [], null],
    ["new opens an empty form", [{ type: "new" }], { id: null, name: "", accountIds: [] }],
    ["edit opens the saved group", [{ type: "edit", group: saved }], { id: "g1", name: "Night shift", accountIds: ["a", "b"] }],
    ["rename sets the name", [{ type: "new" }, { type: "rename", name: "Day" }], { id: null, name: "Day", accountIds: [] }],
    ["toggle adds then removes", [{ type: "new" }, { type: "toggle", accountId: "a" }, { type: "toggle", accountId: "c" },
      { type: "toggle", accountId: "a" }], { id: null, name: "", accountIds: ["c"] }],
    ["toggle on a saved group", [{ type: "edit", group: saved }, { type: "toggle", accountId: "a" }],
      { id: "g1", name: "Night shift", accountIds: ["b"] }],
    ["select all adds every listed creator, keeps ticked ones once", [{ type: "edit", group: saved },
      { type: "selectAll", accountIds: ["b", "c"] }], { id: "g1", name: "Night shift", accountIds: ["a", "b", "c"] }],
    ["deselect all clears only listed creators", [{ type: "edit", group: saved }, { type: "deselectAll", accountIds: ["a"] }],
      { id: "g1", name: "Night shift", accountIds: ["b"] }],
    ["select all after deselect all", [{ type: "new" }, { type: "toggle", accountId: "a" }, { type: "deselectAll", accountIds: ["a"] },
      { type: "selectAll", accountIds: ["b", "c"] }], { id: null, name: "", accountIds: ["b", "c"] }],
    ["rename, toggle, select and deselect all do nothing while closed", [{ type: "rename", name: "x" },
      { type: "toggle", accountId: "a" }, { type: "selectAll", accountIds: ["a"] }, { type: "deselectAll", accountIds: ["a"] }], null],
    ["close drops the form", [{ type: "edit", group: saved }, { type: "close" }], null],
    ["new after edit starts clean", [{ type: "edit", group: saved }, { type: "new" }], { id: null, name: "", accountIds: [] }],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toEqual(want);
  });

  it("edit copies the ids: toggling or select all never touches the saved group", () => {
    run([{ type: "edit", group: saved }, { type: "toggle", accountId: "c" }, { type: "selectAll", accountIds: ["d"] }]);
    expect(saved.accountIds).toEqual(["a", "b"]);
  });
});

describe("canSubmit / buildPayload", () => {
  const newId = () => "fresh";
  const visible = new Set(["a"]);
  const known = new Set(["a", "b"]);
  it.each<[string, ModelGroupForm, boolean, ReturnType<typeof buildPayload>]>([
    ["closed", null, false, null],
    ["no name", { id: null, name: "  ", accountIds: ["a"] }, false, null],
    ["no creator", { id: null, name: "Day", accountIds: [] }, false, null],
    ["hidden and deleted members do not enable Save", { id: "g1", name: "Day", accountIds: ["b", "gone"] }, false, null],
    ["save keeps hidden known members and drops deleted ones", { id: "g1", name: "Day", accountIds: ["b", "a", "gone"] }, true,
      { id: "g1", name: "Day", accountIds: ["b", "a"] }],
    ["new group gets a fresh id and a trimmed name", { id: null, name: " Day ", accountIds: ["a"] }, true,
      { id: "fresh", name: "Day", accountIds: ["a"] }],
    ["edit keeps its id", { id: "g1", name: "Night", accountIds: ["b", "a"] }, true, { id: "g1", name: "Night", accountIds: ["b", "a"] }],
  ])("%s", (_name, form, ok, payload) => {
    expect(canSubmit(form, visible)).toBe(ok);
    expect(buildPayload(form, newId, visible, known)).toEqual(payload);
  });
});
