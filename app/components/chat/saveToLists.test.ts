import { describe, expect, it } from "vitest";

import type { OFListState } from "@/hooks/useOFUser";
import {
  buildPayload, canCreate, createdListId, INITIAL_LIST_DROP, INITIAL_SAVE_TO_LISTS, listDropFor, listDropReducer, listRows, rowLocked, saveToListsReducer, subline, withMembership,
  type Action, type ListDropAction, type ListDropState, type SaveToLists,
} from "./saveToLists";

const run = (actions: Action[], from: SaveToLists = INITIAL_SAVE_TO_LISTS) => actions.reduce(saveToListsReducer, from);

const STATES: OFListState[] = [
  { id: 1, type: "custom", name: "Auto_Exclude", hasUser: false, canAddUser: true },
  { id: 2, type: "custom", name: "DNI", hasUser: true, canAddUser: true },
  { id: "following", type: "following", name: "Following", hasUser: true, canAddUser: false },
  { id: 4, type: "custom", name: "Hidden", hasUser: false, canAddUser: false },
];

const view = (s: SaveToLists) => listRows(STATES, s).map((r) => [r.id, r.on, r.pending, r.locked, r.error]);

describe("saveToListsReducer", () => {
  it.each<[string, Action[], ReturnType<typeof view>]>([
    ["every listsState is a row; ones that cannot take the fan are locked", [], [
      ["1", false, false, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null],
    ]],
    ["toggle is optimistic and pending", [{ type: "toggle", id: "1", on: true }], [
      ["1", true, true, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null],
    ]],
    ["saved clears pending", [{ type: "toggle", id: "1", on: true }, { type: "saved", id: "1" }], [
      ["1", true, false, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null],
    ]],
    ["failed reverts the row and keeps the error", [
      { type: "toggle", id: "2", on: false }, { type: "failed", id: "2", name: "DNI", message: "boom" },
    ], [
      ["1", false, false, false, null], ["2", true, false, false, "Could not remove from DNI: boom"], ["following", true, false, true, null], ["4", false, false, true, null],
    ]],
    ["a new toggle clears the old error", [
      { type: "toggle", id: "1", on: true }, { type: "failed", id: "1", name: "Auto_Exclude", message: "x" },
      { type: "toggle", id: "1", on: true },
    ], [
      ["1", true, true, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null],
    ]],
    ["search filters by name, any case", [{ type: "q", q: "dn" }], [["2", true, false, false, null]]],
    ["sort orders by name", [{ type: "sort" }], [
      ["1", false, false, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null],
    ]],
    ["a created list joins the rows, on and pending", [{ type: "created", id: "9", name: "VIP" }], [
      ["1", false, false, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null], ["9", true, true, false, null],
    ]],
  ])("%s", (_name, actions, want) => {
    expect(view(run(actions))).toEqual(want);
  });

  it.each<[string, Action[], ReturnType<typeof view>]>([
    ["a list missing from listsStates is one the fan isn't in: unchecked even when the folder preview shows him; OF's own types stay locked", [], [
      ["1", false, false, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null],
      ["50", false, false, false, null], ["51", false, false, false, null], ["53", false, false, true, null],
    ]],
    ["it toggles on", [{ type: "toggle", id: "50", on: true }], [
      ["1", false, false, false, null], ["2", true, false, false, null], ["following", true, false, true, null], ["4", false, false, true, null],
      ["50", true, true, false, null], ["51", false, false, false, null], ["53", false, false, true, null],
    ]],
  ])("folders: %s", (_name, actions, want) => {
    const folders = [
      { id: 2, name: "DNI", canAddUsers: true, users: [] },
      { id: 50, name: "Whales", canAddUsers: true, users: [{ id: 8 }] },
      { id: 51, name: "Regulars", canAddUsers: true, users: [{ id: 7 }] },
      { id: 52, name: "Locked", canAddUsers: false, users: [] },
      { id: 53, name: "Recent", type: "recent", canAddUsers: true, users: [] },
    ];
    expect(listRows(STATES, run(actions), folders).map((r) => [r.id, r.on, r.pending, r.locked, r.error])).toEqual(want);
  });

  it("sort puts names A to Z", () => {
    const s = run([{ type: "sort" }]);
    const rows = listRows([{ id: 5, type: "custom", name: "zed", canAddUser: true }, { id: 6, type: "custom", name: "Alpha", canAddUser: true }], s);
    expect(rows.map((r) => r.name)).toEqual(["Alpha", "zed"]);
    expect(listRows([{ id: 5, type: "custom", name: "zed", canAddUser: true }, { id: 6, type: "custom", name: "Alpha", canAddUser: true }], INITIAL_SAVE_TO_LISTS)
      .map((r) => r.name)).toEqual(["zed", "Alpha"]);
  });

  it.each<[string, Action[], Partial<SaveToLists>]>([
    ["search opens and closing it clears the query", [{ type: "search" }, { type: "q", q: "a" }, { type: "search" }], { searching: false, q: "" }],
    ["new list opens naming", [{ type: "naming" }, { type: "name", name: "VIP" }], { naming: true, name: "VIP" }],
    ["create sets creating", [{ type: "naming" }, { type: "name", name: "VIP" }, { type: "create" }], { creating: true, createError: null }],
    ["created resets naming", [{ type: "naming" }, { type: "name", name: "VIP" }, { type: "create" }, { type: "created", id: "9", name: "VIP" }],
      { naming: false, name: "", creating: false }],
    ["createFailed keeps the name and shows the error", [{ type: "naming" }, { type: "name", name: "VIP" }, { type: "create" },
      { type: "createFailed", message: "taken" }], { naming: true, name: "VIP", creating: false, createError: "Could not create VIP: taken" }],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });
});

describe("canCreate / buildPayload", () => {
  it.each<[string, Action[], boolean]>([
    ["empty name", [{ type: "naming" }], false],
    ["blank name", [{ type: "naming" }, { type: "name", name: "  " }], false],
    ["name", [{ type: "naming" }, { type: "name", name: "VIP" }], true],
    ["while creating", [{ type: "naming" }, { type: "name", name: "VIP" }, { type: "create" }], false],
  ])("%s", (_name, actions, want) => {
    expect(canCreate(run(actions))).toBe(want);
  });

  it("trims the name", () => {
    expect(buildPayload(run([{ type: "naming" }, { type: "name", name: " VIP " }]))).toEqual({ name: "VIP" });
  });
});

describe("rowLocked", () => {
  it.each<[string, OFListState, boolean]>([
    ["custom list", { id: 1, type: "custom", hasUser: false, canAddUser: true }, false],
    ["custom list the fan is in", { id: 1, type: "custom", hasUser: true, canAddUser: true }, false],
    ["OF's own list", { id: "fans", type: "fans", hasUser: true, canAddUser: false }, true],
    ["cannot take the user", { id: 1, type: "custom", hasUser: false, canAddUser: false }, true],
  ])("%s", (_name, l, want) => {
    expect(rowLocked(l)).toBe(want);
  });
});

describe("subline", () => {
  const lists = [
    { id: 1, usersCount: 19, postsCount: 8 },
    { id: 2, usersCount: 5, postsCount: 0 },
    { id: 3, usersCount: 0 },
  ];
  it.each<[string, string, string | null]>([
    ["users and posts", "1", "19 users · 8 posts"],
    ["users only", "2", "5 users"],
    ["empty", "3", "empty"],
    ["unknown list", "7", null],
  ])("%s", (_name, id, want) => {
    expect(subline(id, lists)).toBe(want);
  });
});

describe("withMembership", () => {
  it("flips the list the fan joined or left", () => {
    expect(withMembership(STATES, "1", "Auto_Exclude", true)[0]).toEqual({ ...STATES[0], hasUser: true });
    expect(withMembership(STATES, "2", "DNI", false)[1]).toEqual({ ...STATES[1], hasUser: false });
  });

  it("adds a list it has not seen", () => {
    expect(withMembership(STATES, "9", "VIP", true).at(-1)).toEqual({ id: "9", type: "custom", name: "VIP", hasUser: true, canAddUser: true });
  });
});

describe("createdListId", () => {
  const LISTS = [{ id: 2, name: "DNI" }, { id: 30, name: "Whales" }, { id: 31, name: "Whales" }];
  it.each([
    ["the create answer's id", { id: 9 }, undefined, "Whales", [], "9"],
    ["a string id", { id: "12" }, undefined, "Whales", [], "12"],
    ["no id: the refetched row with that name not already known", {}, LISTS, "Whales", ["31"], "30"],
    ["no id: the last row with that name", null, LISTS, "Whales", [], "31"],
    ["no id and no row by that name", {}, LISTS, "VIP", [], null],
    ["no id and no lists", undefined, undefined, "VIP", [], null],
  ])("%s", (_t, made, lists, name, known, want) => {
    expect(createdListId(made as never, lists, name as string, new Set(known as string[]))).toBe(want);
  });
});

describe("listDropReducer", () => {
  const drop = (actions: ListDropAction[]) => actions.reduce(listDropReducer, INITIAL_LIST_DROP);
  it.each<[string, ListDropAction[], ListDropState]>([
    ["start marks list pending and clears prior error", [
      { type: "start", fanKey: "a:7", id: "2" },
      { type: "failed", fanKey: "a:7", id: "2", name: "DNI", message: "boom" },
      { type: "start", fanKey: "a:7", id: "3" },
    ], { fanKey: "a:7", pending: { "3": true }, error: null }],
    ["done clears only that list from pending", [
      { type: "start", fanKey: "a:7", id: "2" },
      { type: "start", fanKey: "a:7", id: "3" },
      { type: "done", fanKey: "a:7", id: "2" },
    ], { fanKey: "a:7", pending: { "3": true }, error: null }],
    ["failed clears pending and records error", [
      { type: "start", fanKey: "a:7", id: "2" },
      { type: "failed", fanKey: "a:7", id: "2", name: "DNI", message: "denied" },
    ], { fanKey: "a:7", pending: {}, error: "Could not remove from DNI: denied" }],
    ["new fanKey resets pending and ignores stale completions from the old fan", [
      { type: "start", fanKey: "a:7", id: "2" },
      { type: "start", fanKey: "a:8", id: "5" },
      { type: "failed", fanKey: "a:7", id: "2", name: "DNI", message: "late" },
    ], { fanKey: "a:8", pending: { "5": true }, error: null }],
  ])("%s", (_name, actions, want) => {
    expect(drop(actions)).toEqual(want);
  });
});

describe("listDropFor", () => {
  const s: ListDropState = { fanKey: "a:7", pending: { "2": true }, error: "boom" };
  it.each<[string, string, Pick<ListDropState, "pending" | "error">]>([
    ["the drawer's fan sees its pending and error", "a:7", { pending: { "2": true }, error: "boom" }],
    ["another fan sees nothing", "a:8", { pending: {}, error: null }],
  ])("%s", (_name, fanKey, want) => {
    const { pending, error } = listDropFor(s, fanKey);
    expect({ pending, error }).toEqual(want);
  });
});
