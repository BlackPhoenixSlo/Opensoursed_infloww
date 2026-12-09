import { describe, expect, it } from "vitest";

import { RelayError } from "@/lib/relay";

import {
  addedNote, buildAddPayload, buildNameWrite, canSubmitAdd, canSubmitName, LISTS_WRITES, listsWrites, MEMBERS_WRITES, membersWrites,
  writeError, type ListsAction, type ListsWrites, type MembersAction, type MembersWrites, type NameWrite,
} from "./listWritesForm";

const runLists = (actions: ListsAction[]) => actions.reduce(listsWrites, LISTS_WRITES);
const runMembers = (actions: MembersAction[]) => actions.reduce(membersWrites, MEMBERS_WRITES);
const edit = (name: string): ListsAction => ({ type: "edit", name });
const rename: ListsAction = { type: "rename", id: 7, was: "VIP" };

describe("listsWrites", () => {
  it.each<[string, ListsAction[], Partial<ListsWrites>]>([
    ["create opens empty and clears the note", [{ type: "done", note: "old" }, { type: "create" }], { dialog: { kind: "create" }, name: "", note: null }],
    ["rename opens prefilled", [rename], { dialog: { kind: "rename", id: 7, was: "VIP" }, name: "VIP" }],
    ["edit clears a shown error", [{ type: "create" }, { type: "failed", error: "x" }, edit("A")], { name: "A", error: null }],
    ["failed keeps the dialog and the name", [{ type: "create" }, edit("A"), { type: "failed", error: "nope" }],
      { dialog: { kind: "create" }, name: "A", error: "nope" }],
    ["close drops dialog, name and error, keeps the note", [{ type: "done", note: "n" }, rename, { type: "close" }],
      { dialog: null, name: "", error: null, note: null }],
    ["done closes and sets the note", [{ type: "create" }, edit("A"), { type: "done", note: "Created \"A\"" }],
      { dialog: null, name: "", error: null, note: "Created \"A\"" }],
  ])("%s", (_n, actions, want) => {
    expect(runLists(actions)).toMatchObject(want);
  });

  it.each<[string, ListsAction[], boolean, NameWrite | null]>([
    ["closed", [], false, null],
    ["create, empty", [{ type: "create" }], false, null],
    ["create, blank", [{ type: "create" }, edit("   ")], false, null],
    ["create, trimmed", [{ type: "create" }, edit("  Whales ")], true, { kind: "create", name: "Whales" }],
    ["rename, unchanged", [rename], false, null],
    ["rename, only spaces added", [rename, edit(" VIP ")], false, null],
    ["rename, new name", [rename, edit("VIP 2")], true, { kind: "rename", id: 7, name: "VIP 2" }],
  ])("canSubmitName/buildNameWrite: %s", (_n, actions, ok, write) => {
    const s = runLists(actions);
    expect(canSubmitName(s)).toBe(ok);
    expect(buildNameWrite(s)).toEqual(write);
  });
});

describe("membersWrites", () => {
  it.each<[string, MembersAction[], Partial<MembersWrites>]>([
    ["add opens with nothing picked", [{ type: "done", note: "n" }, { type: "add" }], { adding: true, picked: [], note: null }],
    ["toggle picks then unpicks across id types", [{ type: "add" }, { type: "toggle", id: 1 }, { type: "toggle", id: 2 }, { type: "toggle", id: "1" }],
      { picked: [2] }],
    ["failed keeps the picks", [{ type: "add" }, { type: "toggle", id: 1 }, { type: "failed", error: "x" }], { adding: true, picked: [1], error: "x" }],
    ["toggle clears an error", [{ type: "add" }, { type: "failed", error: "x" }, { type: "toggle", id: 1 }], { error: null }],
    ["close resets the dialog", [{ type: "add" }, { type: "toggle", id: 1 }, { type: "close" }], { adding: false, picked: [], error: null }],
    ["done closes with a note", [{ type: "add" }, { type: "toggle", id: 1 }, { type: "done", note: "Added 1 fan" }],
      { adding: false, picked: [], note: "Added 1 fan" }],
  ])("%s", (_n, actions, want) => {
    expect(runMembers(actions)).toMatchObject(want);
  });

  it.each<[string, MembersAction[], boolean]>([
    ["closed", [], false],
    ["open, none picked", [{ type: "add" }], false],
    ["open, one picked", [{ type: "add" }, { type: "toggle", id: 1 }], true],
  ])("canSubmitAdd: %s", (_n, actions, ok) => {
    expect(canSubmitAdd(runMembers(actions))).toBe(ok);
  });

  it("buildAddPayload keys the picks by list id", () => {
    expect(buildAddPayload("55", [1, "2"])).toEqual({ "55": [1, "2"] });
  });
});

describe("addedNote", () => {
  it.each<[string, Record<string, (number | string)[]> | null, (number | string)[], string]>([
    ["all confirmed", { "55": [1, 2] }, [1, 2], "Added 2 fans"],
    ["one fan", { "55": ["1"] }, [1], "Added 1 fan"],
    ["partial", { "55": [1] }, [1, 2, 3], "Added 1 of 3; 2 not confirmed"],
    ["no echo counts as confirmed", null, [1, 2], "Added 2 fans"],
  ])("%s", (_n, out, picked, want) => {
    expect(addedNote(out, "55", picked)).toBe(want);
  });
});

describe("writeError", () => {
  it.each<[string, unknown, string]>([
    ["platform lacks", new RelayError(501, {}, "platform_lacks:smart_list_write"), "Fanvue doesn't support this"],
    ["not built", new RelayError(501, {}, "not_built:list_delete"), "Not available on Fanvue yet"],
    ["live-check refusal reads as sent", new RelayError(409, {}, "List is in use by a live automation"), "List is in use by a live automation"],
    ["bare 501", new RelayError(501, {}, ""), "Not available on Fanvue yet"],
    ["not an error", "boom", "Something went wrong. Try again."],
  ])("%s", (_n, e, want) => {
    expect(writeError(e)).toBe(want);
  });
});
