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
    ["rename and toggle do nothing while closed", [{ type: "rename", name: "x" }, { type: "toggle", accountId: "a" }], null],
    ["close drops the form", [{ type: "edit", group: saved }, { type: "close" }], null],
    ["new after edit starts clean", [{ type: "edit", group: saved }, { type: "new" }], { id: null, name: "", accountIds: [] }],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toEqual(want);
  });

  it("edit copies the ids: toggling never touches the saved group", () => {
    run([{ type: "edit", group: saved }, { type: "toggle", accountId: "c" }]);
    expect(saved.accountIds).toEqual(["a", "b"]);
  });
});

describe("canSubmit / buildPayload", () => {
  const newId = () => "fresh";
  it.each<[string, ModelGroupForm, boolean, ReturnType<typeof buildPayload>]>([
    ["closed", null, false, null],
    ["no name", { id: null, name: "  ", accountIds: ["a"] }, false, null],
    ["no creator", { id: null, name: "Day", accountIds: [] }, false, null],
    ["new group gets a fresh id and a trimmed name", { id: null, name: " Day ", accountIds: ["a"] }, true,
      { id: "fresh", name: "Day", accountIds: ["a"] }],
    ["edit keeps its id", { id: "g1", name: "Night", accountIds: ["b", "a"] }, true, { id: "g1", name: "Night", accountIds: ["b", "a"] }],
  ])("%s", (_name, form, ok, payload) => {
    expect(canSubmit(form)).toBe(ok);
    expect(buildPayload(form, newId)).toEqual(payload);
  });
});
