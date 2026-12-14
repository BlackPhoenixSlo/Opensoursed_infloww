import { describe, expect, it } from "vitest";

import { buildPayload, canSubmit, INITIAL_NOTE, noteFormReducer, type NoteAction } from "./noteForm";

const run = (a: NoteAction[]) => a.reduce(noteFormReducer, INITIAL_NOTE);

describe("note form", () => {
  it.each<[string, NoteAction[], boolean, ReturnType<typeof buildPayload>]>([
    ["empty", [], false, null],
    ["blank text", [{ type: "text", value: "  " }, { type: "about", value: "3" }], false, null],
    ["whole chat", [{ type: "text", value: " slower " }], true, { text: "slower", message_id: null }],
    ["about a line", [{ type: "text", value: "here" }, { type: "about", value: "12" }], true, { text: "here", message_id: 12 }],
  ])("%s", (_n, actions, ok, want) => {
    const f = run(actions);
    expect(canSubmit(f)).toBe(ok);
    expect(buildPayload(f)).toEqual(want);
  });

  it("saved clears text and line together", () => {
    expect(run([{ type: "text", value: "x" }, { type: "about", value: "2" }, { type: "saved" }])).toEqual(INITIAL_NOTE);
  });
});
