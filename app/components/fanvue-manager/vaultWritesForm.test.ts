import { describe, expect, it } from "vitest";

import { RelayError } from "@/lib/relay";

import {
  addedNote, buildAddPayload, buildNameWrite, buildRemovePayload, canRemove, canSubmitAdd, canSubmitName, folderError, moveOutcome, uploadedIds,
  uploading, uploadNote, VAULT_WRITES, vaultWrites, type FolderNameWrite, type MediaMove, type MediaWrite, type MoveDone, type VaultWrites,
  type VaultWritesAction,
} from "./vaultWritesForm";

const run = (actions: VaultWritesAction[]) => actions.reduce(vaultWrites, VAULT_WRITES);
const edit = (name: string): VaultWritesAction => ({ type: "edit", name });
const FOLDERS = [{ id: 1, name: "Beach day" }, { id: 2, name: "Outfits" }];
const rename: VaultWritesAction = { type: "rename", id: 1, was: "Beach day" };
const pick = (...ids: number[]): VaultWritesAction[] => [{ type: "selecting", on: true }, ...ids.map((id): VaultWritesAction => ({ type: "toggle", id }))];

describe("vaultWrites", () => {
  it.each<[string, VaultWritesAction[], Partial<VaultWrites>]>([
    ["folder change clears the selection", [{ type: "folder", id: 1 }, ...pick(5, 6), { type: "folder", id: 2 }],
      { folder: 2, selecting: true, picked: [] }],
    ["picking the same folder keeps the selection", [{ type: "folder", id: 1 }, ...pick(5), { type: "folder", id: "1" }], { folder: 1, picked: [5] }],
    ["toggle picks then unpicks", [...pick(5, 6, 5)], { picked: [6] }],
    ["leaving select mode drops the picks", [...pick(5), { type: "selecting", on: false }], { selecting: false, picked: [] }],
    ["create opens empty and clears the note", [{ type: "note", note: "old" }, { type: "create" }], { dialog: { kind: "create" }, name: "", note: null }],
    ["rename opens prefilled", [rename], { dialog: { kind: "rename", id: 1, was: "Beach day" }, name: "Beach day" }],
    ["failed keeps the dialog and the name", [{ type: "create" }, edit("A"), { type: "failed", error: "nope" }],
      { dialog: { kind: "create" }, name: "A", error: "nope" }],
    ["edit clears the error", [{ type: "create" }, { type: "failed", error: "x" }, edit("A")], { error: null }],
    ["done closes and sets the note, rename keeps the folder", [{ type: "folder", id: 1 }, rename, edit("Sun"), { type: "done", note: "Renamed" }],
      { folder: 1, dialog: null, name: "", note: "Renamed" }],
    ["deleting the open folder goes back to All media", [{ type: "folder", id: 1 }, ...pick(5), { type: "deleted", id: 1, note: "Deleted" }],
      { folder: null, picked: [], note: "Deleted" }],
    ["deleting another folder keeps the open one", [{ type: "folder", id: 2 }, { type: "deleted", id: 1, note: "Deleted" }], { folder: 2 }],
    ["addTo opens the picker with no target", [...pick(5), { type: "target", id: 2 }, { type: "close" }, { type: "addTo" }],
      { dialog: { kind: "add" }, target: null, picked: [5] }],
    ["moved closes, leaves select mode and clears picks", [...pick(5), { type: "addTo" }, { type: "target", id: 2 }, { type: "moved", note: "Added" }],
      { dialog: null, selecting: false, picked: [], note: "Added" }],
    ["kept closes the picker but keeps select mode with only the ids left to act on",
      [{ type: "folder", id: 1 }, ...pick(5, 6), { type: "addTo" }, { type: "target", id: 2 }, { type: "kept", picked: [6], note: "Moved 1 of 2" }],
      { dialog: null, target: null, selecting: true, picked: [6], note: "Moved 1 of 2" }],
    ["note leaves an open dialog alone", [{ type: "create" }, edit("A"), { type: "note", note: "Uploaded" }],
      { dialog: { kind: "create" }, name: "A", note: "Uploaded" }],
    ["upload rows settle one by one", [
      { type: "uploadStart", rows: [{ key: "a", name: "a.jpg" }, { key: "b", name: "b.mp4" }] },
      { type: "uploadDone", key: "a" }, { type: "uploadFailed", key: "b", error: "Fanvue doesn't support this" },
    ], { uploads: [{ key: "a", name: "a.jpg", status: "done" }, { key: "b", name: "b.mp4", status: "failed", error: "Fanvue doesn't support this" }] }],
    ["a new batch drops settled rows, keeps running ones", [
      { type: "uploadStart", rows: [{ key: "a", name: "a.jpg" }, { key: "b", name: "b.jpg" }] }, { type: "uploadDone", key: "a" },
      { type: "uploadStart", rows: [{ key: "c", name: "c.jpg" }] },
    ], { uploads: [{ key: "b", name: "b.jpg", status: "uploading" }, { key: "c", name: "c.jpg", status: "uploading" }] }],
  ])("%s", (_n, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });

  it("uploading is true while any row runs", () => {
    const s = run([{ type: "uploadStart", rows: [{ key: "a", name: "a" }] }]);
    expect(uploading(s)).toBe(true);
    expect(uploading(vaultWrites(s, { type: "uploadFailed", key: "a", error: "x" }))).toBe(false);
  });
});

describe("canSubmitName / buildNameWrite", () => {
  it.each<[string, VaultWritesAction[], boolean, FolderNameWrite | null]>([
    ["closed", [], false, null],
    ["create, blank", [{ type: "create" }, edit("   ")], false, null],
    ["create, trimmed", [{ type: "create" }, edit("  Gym ")], true, { kind: "create", name: "Gym" }],
    ["create, duplicate in another case", [{ type: "create" }, edit("outfits")], false, null],
    ["create, over 120", [{ type: "create" }, edit("x".repeat(121))], false, null],
    ["create, exactly 120", [{ type: "create" }, edit("x".repeat(120))], true, { kind: "create", name: "x".repeat(120) }],
    ["rename, unchanged", [rename], false, null],
    ["rename, only spaces added", [rename, edit(" Beach day ")], false, null],
    ["rename, case change of itself", [rename, edit("beach day")], true, { kind: "rename", id: 1, name: "beach day" }],
    ["rename, onto another folder's name", [rename, edit("OUTFITS")], false, null],
    ["rename, new name", [rename, edit("Sun")], true, { kind: "rename", id: 1, name: "Sun" }],
    ["add picker is not a name dialog", [...pick(5), { type: "addTo" }, edit("x")], false, null],
  ])("%s", (_n, actions, ok, write) => {
    const s = run(actions);
    expect(canSubmitName(s, FOLDERS)).toBe(ok);
    expect(buildNameWrite(s, FOLDERS)).toEqual(write);
  });
});

describe("add / remove payloads", () => {
  it.each<[string, VaultWritesAction[], MediaWrite | null]>([
    ["closed", pick(5), null],
    ["no target", [...pick(5), { type: "addTo" }], null],
    ["nothing picked", [{ type: "addTo" }, { type: "target", id: 2 }], null],
    ["target is the open folder", [{ type: "folder", id: 2 }, ...pick(5), { type: "addTo" }, { type: "target", id: 2 }], null],
    ["picked ids to the target", [...pick(5, 6), { type: "addTo" }, { type: "target", id: 2 }], { listId: 2, mediaIds: [5, 6] }],
  ])("add: %s", (_n, actions, want) => {
    const s = run(actions);
    expect(canSubmitAdd(s)).toBe(want !== null);
    expect(buildAddPayload(s)).toEqual(want);
  });

  it.each<[string, VaultWritesAction[], MediaWrite | null]>([
    ["All media", pick(5), null],
    ["folder, nothing picked", [{ type: "folder", id: 1 }, { type: "selecting", on: true }], null],
    ["folder with picks", [{ type: "folder", id: 1 }, ...pick(5, 6)], { listId: 1, mediaIds: [5, 6] }],
  ])("remove: %s", (_n, actions, want) => {
    const s = run(actions);
    expect(canRemove(s)).toBe(want !== null);
    expect(buildRemovePayload(s)).toEqual(want);
  });
});

describe("notes and errors", () => {
  it("uploadedIds takes each media id", () => {
    expect(uploadedIds([[{ id: 11 }], [{ id: 12 }]])).toEqual([11, 12]);
  });

  it.each<[string, number | undefined, number, string]>([
    ["Fanvue's added count wins", 1, 3, 'Added 1 item to "Gym"'],
    ["no count falls back to the sent count", undefined, 2, 'Added 2 items to "Gym"'],
  ])("addedNote: %s", (_n, added, sent, want) => {
    expect(addedNote(added, sent, "Gym")).toBe(want);
  });

  const add = (...ids: number[]): MediaMove => ({ add: { listId: 2, mediaIds: ids }, remove: null });
  const move = (...ids: number[]): MediaMove => ({ add: { listId: 2, mediaIds: ids }, remove: { listId: 1, mediaIds: ids } });
  it.each<[string, MediaMove, MoveDone, VaultWritesAction]>([
    ["add only uses the added count", add(5, 6), { kind: "added", added: 1 }, { type: "moved", note: 'Added 1 item to "Gym"' }],
    ["all landed and taken out", move(5, 6), { kind: "checked", landed: [5, 6] }, { type: "moved", note: 'Moved 2 items to "Gym"' }],
    ["some missed the target: they stay picked", move(5, 6), { kind: "checked", landed: [5] },
      { type: "kept", picked: [6], note: 'Moved 1 of 2 to "Gym". 1 item didn\'t reach it. They stay in "Beach".' }],
    ["take-out failed: the landed ones stay picked for Remove", move(5, 6), { kind: "checked", landed: [5, 6], removeError: "nope" },
      { type: "kept", picked: [5, 6], note: 'Added 2 items to "Gym", but couldn\'t take them out of "Beach": nope.' }],
    ["the landing check failed: nothing taken out", move(5), { kind: "checkFailed", error: "timed out" },
      { type: "kept", picked: [5], note: 'Added to "Gym", but couldn\'t check it, so nothing left "Beach": timed out' }],
  ])("moveOutcome: %s", (_n, x, done, want) => {
    expect(moveOutcome(x, done, "Gym", "Beach")).toEqual(want);
  });

  it.each<[string, Parameters<typeof uploadNote>, string]>([
    ["all failed", [0, 2, "Gym", null], "Upload failed"],
    ["no folder", [2, 0, null, null], "Uploaded 2 items"],
    ["some failed", [1, 1, null, null], "Uploaded 1 of 2"],
    ["into a folder", [2, 0, "Gym", { added: 2 }], 'Uploaded 2 items. Added 2 items to "Gym"'],
    ["add failed reads as its own line", [1, 0, "Gym", { error: "nope" }], "Uploaded 1 item. Couldn't add to the folder: nope"],
  ])("uploadNote: %s", (_n, args, want) => {
    expect(uploadNote(...args)).toBe(want);
  });

  it.each<[string, unknown, string]>([
    ["not in mirror", new RelayError(404, { detail: { error: "not_in_mirror", detail: "x" } }, "{}"), "the vault list hasn't picked up this media yet"],
    ["platform lacks", new RelayError(501, { detail: "platform_lacks:clear_media" }, "platform_lacks:clear_media"), "Fanvue doesn't support this"],
    ["plain error", new Error("timed out"), "timed out"],
  ])("folderError: %s", (_n, e, want) => {
    expect(folderError(e)).toBe(want);
  });
});
