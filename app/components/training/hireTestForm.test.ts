import { describe, expect, it } from "vitest";

import { buildPayload, canSubmit, hireFormReducer, INITIAL_HIRE_FORM, type HireAction } from "./hireTestForm";

const run = (a: HireAction[]) => a.reduce(hireFormReducer, INITIAL_HIRE_FORM);

describe("hire test form", () => {
  it.each<[string, HireAction[], boolean, { name: string; contact: string } | null]>([
    ["empty", [], false, null],
    ["blank name", [{ type: "edit", field: "name", value: "   " }, { type: "edit", field: "contact", value: "x" }], false, null],
    ["name only", [{ type: "edit", field: "name", value: " Ann " }], true, { name: "Ann", contact: "" }],
    ["name + contact trimmed", [{ type: "edit", field: "name", value: "Ann" }, { type: "edit", field: "contact", value: " @ann " }], true,
      { name: "Ann", contact: "@ann" }],
  ])("%s", (_n, actions, ok, payload) => {
    const f = run(actions);
    expect(canSubmit(f)).toBe(ok);
    expect(buildPayload(f)).toEqual(payload);
  });
});
