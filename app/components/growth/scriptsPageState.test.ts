import { describe, expect, expectTypeOf, it } from "vitest";

import type { SavedReply, SavedReplySequenceMeta } from "@/lib/relay";

import {
  ALL, INITIAL, UNCATEGORIZED, activeEntry, byName, chipsOf, entryIds, firstGap, kindOf, livePending, neighbour,
  nextStep, scriptRows, scriptsPageReducer, searchIdle, searchRows, visibleEntries, selectionOf, sequenceDates, sequenceHeader, sequenceOrder,
  sequencesOf, sequencesOnlyView, showsChips, sidebarItems, tagCountsOf, tagOrder,
  type Action, type EntryKind, type Modal, type ScriptsPageState, type SearchField, type SeqSort, type SidebarItem, type SortBy,
  type SortOrder, type View,
} from "./scriptsPageState";
import { INITIAL_FILL, fillKey } from "./scriptFillState";
import { sequenceSteps } from "@/lib/sequenceSteps";

const TAGS = [ALL, "Night", "Opener", "VIP", UNCATEGORIZED];
const SEQS = ["A", "B", "C"];
const st = (over: Partial<ScriptsPageState> = {}): ScriptsPageState => ({ ...INITIAL, ...over });
const opened = (tag: string | null, sequence: string | null = null) => ({ open: { tag, sequence } });
const ids = (s: ScriptsPageState) => [...s.checked].sort((a, b) => a - b);

describe("activeEntry", () => {
  it.each<[string, string | null, readonly string[], string | null]>([
    ["a listed pick", "VIP", TAGS, "VIP"],
    ["a pick no longer listed falls to the first", "Gone", TAGS, ALL],
    ["no pick on Tag is All scripts", null, TAGS, ALL],
    ["no pick on Sequence is the first", null, SEQS, "A"],
    ["nothing listed is none", null, [], null],
  ])("%s", (_n, sel, order, want) => expect(activeEntry(sel, order)).toBe(want));
});

describe("neighbour", () => {
  it.each<[string, readonly string[], string, string | null]>([
    ["the next", SEQS, "A", "B"],
    ["the next, from the middle", SEQS, "B", "C"],
    ["the previous when last", SEQS, "C", "B"],
    ["none when alone", ["A"], "A", null],
    ["none when not listed", SEQS, "Z", null],
    ["the last tag's next is Uncategorized, as drawn", TAGS, "VIP", UNCATEGORIZED],
  ])("%s", (_n, order, name, want) => expect(neighbour(order, name)).toBe(want));
});

describe("livePending", () => {
  it.each<[string, string[], Array<{ tags?: string[] | null }>, string[]]>([
    ["a tag no script carries stays pending", ["Night"], [{ tags: ["VIP"] }, {}], ["Night"]],
    ["a tag a script took is no longer pending", ["Night", "Late"], [{ tags: ["Night"] }, { tags: null }], ["Late"]],
    ["no scripts keeps every pending tag", ["Night"], [], ["Night"]],
  ])("%s", (_n, pending, replies, want) => expect(livePending(pending, replies)).toEqual(want));
});

describe("view and open clear the checked scripts", () => {
  it.each<[string, Partial<ScriptsPageState>, Action, Partial<ScriptsPageState>]>([
    ["a tab", {}, { type: "view", view: "sequences" }, { view: "sequences" }],
    ["Manage scripts", {}, { type: "view", view: "manage" }, { view: "manage" }],
    ["a tab keeps both picks", opened("VIP", "B"), { type: "view", view: "sequences" }, opened("VIP", "B")],
    ["a tag in the sidebar", {}, { type: "open", kind: "tag", name: "VIP" }, { view: "tags", ...opened("VIP") }],
    ["a sequence chip from Tag", opened("VIP"), { type: "open", kind: "sequence", name: "B" },
      { view: "sequences", ...opened("VIP", "B") }],
    ["the open entry again", opened("VIP"), { type: "open", kind: "tag", name: "VIP" }, opened("VIP")],
  ])("%s", (_n, start, action, want) => {
    for (const checked of [new Set([1, 2]), new Set<number>()]) {
      const next = scriptsPageReducer(st({ ...start, checked }), action);
      expect(next).toMatchObject(want);
      expect(next.checked.size).toBe(0);
    }
  });
});

describe("addTag opens the tag and clears the checked scripts", () => {
  it.each<[string, Partial<ScriptsPageState>, Action, Partial<ScriptsPageState>]>([
    ["a new tag (pending)", {}, { type: "addTag", name: "New", pending: true },
      { view: "tags", pendingTags: ["New"], ...opened("New") }],
    ["Add to tag (on the server)", { view: "manage" }, { type: "addTag", name: "VIP", pending: false },
      { view: "tags", pendingTags: [], ...opened("VIP") }],
    ["a second pending tag", { pendingTags: ["New"] }, { type: "addTag", name: "Late", pending: true },
      { pendingTags: ["New", "Late"], ...opened("Late") }],
  ])("%s", (_n, start, action, want) => {
    const next = scriptsPageReducer(st({ ...start, checked: new Set([1]) }), action);
    expect(next).toMatchObject(want);
    expect(next.checked.size).toBe(0);
  });
});

describe("checking scripts", () => {
  it.each<[string, number[], Action, number[]]>([
    ["check adds", [1], { type: "check", ids: [2], on: true }, [1, 2]],
    ["check an already checked", [1], { type: "check", ids: [1], on: true }, [1]],
    ["uncheck one", [1, 2], { type: "check", ids: [1], on: false }, [2]],
    ["uncheck after a delete or remove: only those ids", [1, 2, 3], { type: "check", ids: [1, 3], on: false }, [2]],
    ["uncheck ids not checked", [1], { type: "check", ids: [5], on: false }, [1]],
    ["select all replaces", [9], { type: "setChecked", ids: [1, 2, 3] }, [1, 2, 3]],
    ["select none clears", [1, 2], { type: "setChecked", ids: [] }, []],
    ["a card toggle checks", [1], { type: "toggle", id: 2, epoch: 0 }, [1, 2]],
    ["a card toggle unchecks", [1, 2], { type: "toggle", id: 2, epoch: 0 }, [1]],
    ["a card toggle queued before Clear or Select all is void", [1], { type: "toggle", id: 2, epoch: -1 }, [1]],
  ])("%s", (_n, start, action, want) => {
    expect(ids(scriptsPageReducer(st({ checked: new Set(start) }), action))).toEqual(want);
  });

  it.each<[string, Action]>([
    ["Clear", { type: "setChecked", ids: [] }],
    ["Select all", { type: "setChecked", ids: [1, 2, 3] }],
    ["a view switch", { type: "view", view: "manage" }],
    ["opening the Search view", { type: "searchOpen" }],
    ["a tag or Sequence switch", { type: "open", kind: "tag", name: "VIP" }],
    ["deleting the open tag", { type: "deleteEntry", kind: "tag", name: "VIP", order: ["VIP", "B"], account: null }],
    ["a Creator reset", { type: "reset", account: "b" }],
    ["All creators", { type: "allModels" }],
  ])("%s voids the card toggles queued before it", (_n, reset) => {
    const after = scriptsPageReducer(st({ open: { tag: "VIP", sequence: null } }), reset);
    expect(scriptsPageReducer(after, { type: "toggle", id: 2, epoch: INITIAL.selEpoch })).toBe(after);
  });
});

describe("kindOf", () => {
  it.each([["tags", "tag"], ["sequences", "sequence"], ["manage", null], ["search", null]] as const)("%s → %s", (view, want) => {
    expect(kindOf(view)).toBe(want);
  });
});

describe("deleteEntry", () => {
  type Row = [string, Partial<ScriptsPageState>, Action, Partial<ScriptsPageState>, boolean];
  it.each<Row>([
    ["the open tag opens the next", opened("Opener"),
      { type: "deleteEntry", kind: "tag", name: "Opener", order: TAGS, account: null }, opened("VIP"), true],
    ["the open last tag opens Uncategorized (the next drawn)", opened("VIP"),
      { type: "deleteEntry", kind: "tag", name: "VIP", order: TAGS, account: null }, opened(UNCATEGORIZED), true],
    ["another tag keeps the open one", opened("VIP"),
      { type: "deleteEntry", kind: "tag", name: "Night", order: TAGS, account: null }, opened("VIP"), false],
    ["a tag while All scripts is open keeps All scripts", {},
      { type: "deleteEntry", kind: "tag", name: "Night", order: TAGS, account: null }, opened(null), false],
    ["a pending tag drops it", { pendingTags: ["Night"] },
      { type: "deleteEntry", kind: "tag", name: "Night", order: TAGS, account: null }, { pendingTags: [], ...opened(null) }, false],
    ["the open pending tag drops it and opens the next", { pendingTags: ["Night"], ...opened("Night") },
      { type: "deleteEntry", kind: "tag", name: "Night", order: TAGS, account: null }, { pendingTags: [], ...opened("Opener") }, true],
    ["the open sequence opens the next", opened(null, "A"),
      { type: "deleteEntry", kind: "sequence", name: "A", order: SEQS, account: null }, opened(null, "B"), true],
    ["the open last sequence opens the previous", opened(null, "C"),
      { type: "deleteEntry", kind: "sequence", name: "C", order: SEQS, account: null }, opened(null, "B"), true],
    ["the only sequence opens none", opened(null, "A"),
      { type: "deleteEntry", kind: "sequence", name: "A", order: ["A"], account: null }, opened(null, null), true],
    ["the first sequence shown by default opens the next", opened(null, null),
      { type: "deleteEntry", kind: "sequence", name: "A", order: SEQS, account: null }, opened(null, "B"), true],
    ["another sequence keeps the open one", opened("VIP", "C"),
      { type: "deleteEntry", kind: "sequence", name: "A", order: SEQS, account: null }, opened("VIP", "C"), false],
    ["a sequence keeps the open tag", opened("VIP", "A"),
      { type: "deleteEntry", kind: "sequence", name: "A", order: SEQS, account: null }, opened("VIP", "B"), true],
  ])("%s", (_n, start, action, want, clears) => {
    const next = scriptsPageReducer(st({ checked: new Set([7]), ...start }), action);
    expect(next).toMatchObject(want);
    expect(ids(next)).toEqual(clears ? [] : [7]);
  });
});

describe("renameEntry keeps the checked scripts", () => {
  type Row = [string, Partial<ScriptsPageState>, Action, Partial<ScriptsPageState>];
  it.each<Row>([
    ["the open tag stays open, renamed", opened("VIP"),
      { type: "renameEntry", kind: "tag", from: "VIP", to: "VIPs", order: TAGS, account: null }, opened("VIPs")],
    ["another tag keeps the open one", opened("VIP"),
      { type: "renameEntry", kind: "tag", from: "Night", to: "Late", order: TAGS, account: null }, opened("VIP")],
    ["another tag while All scripts is open keeps All scripts", {},
      { type: "renameEntry", kind: "tag", from: "Night", to: "Late", order: TAGS, account: null }, opened(null)],
    ["an open pending tag no script carries is renamed in place", { pendingTags: ["Night", "X"], ...opened("Night") },
      { type: "renameEntry", kind: "tag", from: "Night", to: "Late", order: TAGS, account: null },
      { pendingTags: ["Late", "X"], ...opened("Late") }],
    ["a pending tag renamed onto an existing tag opens that tag", { pendingTags: ["Night"], ...opened("Night") },
      { type: "renameEntry", kind: "tag", from: "Night", to: "VIP", order: TAGS, account: null },
      { pendingTags: ["VIP"], ...opened("VIP") }],
    ["the open sequence stays open, renamed", opened(null, "B"),
      { type: "renameEntry", kind: "sequence", from: "B", to: "Bee", order: SEQS, account: null }, opened(null, "Bee")],
    ["the first sequence shown by default stays open, renamed", opened(null, null),
      { type: "renameEntry", kind: "sequence", from: "A", to: "Aa", order: SEQS, account: null }, opened(null, "Aa")],
    ["another sequence keeps the open one", opened("VIP", "B"),
      { type: "renameEntry", kind: "sequence", from: "C", to: "Cee", order: SEQS, account: null }, opened("VIP", "B")],
  ])("%s", (_n, start, action, want) => {
    const next = scriptsPageReducer(st({ checked: new Set([7]), ...start }), action);
    expect(next).toMatchObject(want);
    expect(ids(next)).toEqual([7]);
  });
});

describe("reset (another Creator)", () => {
  it("drops the picks, checked scripts and pending tags, keeps the view and takes the Creator", () => {
    const s = st({ view: "sequences", ...opened("VIP", "B"), checked: new Set([1]), pendingTags: ["N"], account: "a" });
    expect(scriptsPageReducer(s, { type: "reset", account: "b" }))
      .toEqual({ ...INITIAL, selEpoch: 1, view: "sequences", account: "b", fill: { ...INITIAL_FILL, account: "b" } });
  });

  it("keeps the busy ids: a run still out on the last Creator's scripts keeps their rows waiting on return", () => {
    const next = scriptsPageReducer(st({ busy: new Set([1, 2]) }), { type: "reset", account: "b" });
    expect([...next.busy]).toEqual([1, 2]);
  });

  it.each<[string, Partial<ScriptsPageState>]>([
    ["a failed run's error", { error: "HTTP 500" }],
    ["an open name prompt", { modal: { kind: "name", prompt: { kind: "rename", entry: "tag", from: "VIP" } } }],
    ["an open Share dialog", { modal: { kind: "share", ids: [1] } }],
    ["a search with text", { search: { q: "9pm", field: "tag", from: "manage" } }],
    ["all of them at once", {
      error: "HTTP 500", modal: { kind: "excel" }, search: { q: "x", field: "all", from: "tags" },
    }],
  ])("clears %s", (_n, start) => {
    const next = scriptsPageReducer(st(start), { type: "reset", account: "b" });
    expect(next).toMatchObject({ error: null, modal: null, search: INITIAL.search });
  });

  it.each<[string, Exclude<View, "search">, View]>([
    ["the Search view returns to the view it came from", "manage", "manage"],
    ["a Search view from the Sequence tab returns there", "sequences", "sequences"],
  ])("%s", (_n, from, want) => {
    const s = st({ view: "search", search: { q: "9pm", field: "name", from }, checked: new Set([1]) });
    const next = scriptsPageReducer(s, { type: "reset", account: "b" });
    expect({ view: next.view, search: next.search, checked: ids(next) }).toEqual({ view: want, search: INITIAL.search, checked: [] });
  });

  it.each<[SortBy, SortOrder]>([["name", "asc"], ["recent", "asc"], ["name", "desc"]])(
    "keeps the sort (%s, %s): a view preference",
    (by, order) => {
      const next = scriptsPageReducer(st({ sort: { by, order }, error: "x" }), { type: "reset", account: "b" });
      expect(next.sort).toEqual({ by, order });
    },
  );
});

const end = (ids: number[], error: string | null = null, account: string | null = null): Action =>
  ({ type: "runEnd", ids, error, account });

describe("All models", () => {
  it.each<[string, Partial<ScriptsPageState>, Action, Partial<ScriptsPageState>]>([
    ["opening it closes the Creator's overlay and drops its checked scripts",
      { account: "a", modal: { kind: "share", ids: [1] }, checked: new Set([1, 2]) }, { type: "allModels" },
      { account: "a", allModels: true, modal: null, checked: new Set() }],
    ["opening it keeps the Creator's view and open entries",
      { account: "a", view: "sequences", ...opened("VIP", "B") }, { type: "allModels" },
      { account: "a", allModels: true, view: "sequences", ...opened("VIP", "B") }],
    ["a Creator's pick leaves it", { account: "a", allModels: true }, { type: "reset", account: "b" },
      { account: "b", allModels: false, fill: { ...INITIAL_FILL, account: "b" } }],
    ["the same Creator's pick leaves it too", { account: "a", allModels: true }, { type: "reset", account: "a" },
      { account: "a", allModels: false, fill: { ...INITIAL_FILL, account: "a" } }],
    ["a roster-driven account change keeps it", { account: null, allModels: true },
      { type: "reset", account: "b", keepAll: true },
      { account: "b", allModels: true, fill: { ...INITIAL_FILL, account: "b" } }],
  ])("%s", (_n, start, action, want) => {
    expect(scriptsPageReducer(st(start), action)).toEqual(st({ selEpoch: 1, ...want }));
  });
});

describe("runs: busy ids, the last error and the ticks", () => {
  type Row = [string, Partial<ScriptsPageState>, Action[], number[], string | null, number[]];
  it.each<Row>([
    ["start marks its ids busy", {}, [{ type: "runStart", ids: [1, 2] }], [1, 2], null, []],
    ["start clears the last error", { error: "old" }, [{ type: "runStart", ids: [1] }], [1], null, []],
    ["a tag delete's run (no ids) clears the error, nothing busy", { error: "old" },
      [{ type: "runStart", ids: [] }], [], null, []],
    ["end frees its ids and unchecks them (the server took them)", { checked: new Set([1, 2, 7]) },
      [{ type: "runStart", ids: [1, 2] }, end([1, 2])], [], null, [7]],
    ["a failed run's end frees its ids, sets the error and keeps the ticks", { checked: new Set([1]) },
      [{ type: "runStart", ids: [1] }, end([1], "HTTP 500")], [], "HTTP 500", [1]],
    ["overlapping runs: the first's end keeps the other's ids busy", {},
      [{ type: "runStart", ids: [1] }, { type: "runStart", ids: [2, 3] }, end([1])], [2, 3], null, []],
    ["overlapping runs: the second's end keeps the first's", {},
      [{ type: "runStart", ids: [1] }, { type: "runStart", ids: [2] }, end([2])], [1], null, []],
    ["a second run's start clears the first's failure", {},
      [{ type: "runStart", ids: [1] }, end([1], "boom"), { type: "runStart", ids: [2] }], [2], null, []],
  ])("%s", (_n, start, actions, busy, error, checked) => {
    const next = actions.reduce(scriptsPageReducer, st(start));
    expect([...next.busy].sort((a, b) => a - b)).toEqual(busy);
    expect(next.error).toBe(error);
    expect(ids(next)).toEqual(checked);
  });
});

describe("an answer asked on another Creator than the page shows is dropped", () => {
  type Row = [string, Action[], { busy: number[]; error: string | null; checked: number[]; open: Partial<Record<string, string | null>> }];
  const onA = st({ ...opened("VIP", "B"), checked: new Set([1, 7]), account: "a" });
  const toB: Action = { type: "reset", account: "b" };
  const toA: Action = { type: "reset", account: "a" };
  it.each<Row>([
    ["a's failure landing on b: no error, its ids freed",
      [{ type: "runStart", ids: [1] }, toB, end([1], "HTTP 500", "a")],
      { busy: [], error: null, checked: [], open: opened(null).open }],
    ["a's run out at the switch keeps its ids busy until its end",
      [{ type: "runStart", ids: [1] }, toB],
      { busy: [1], error: null, checked: [], open: opened(null).open }],
    ["a's run ending while on b: back on a, no error and nothing busy",
      [{ type: "runStart", ids: [1] }, toB, end([1], "HTTP 500", "a"), toA],
      { busy: [], error: null, checked: [], open: opened(null).open }],
    ["a's run ending after leaving a and coming back: its error shows on a",
      [{ type: "runStart", ids: [1] }, toB, toA, end([1], "HTTP 500", "a")],
      { busy: [], error: "HTTP 500", checked: [], open: opened(null).open }],
    ["a re-pick of a itself keeps a's answers",
      [{ type: "runStart", ids: [1] }, toA, end([1], "HTTP 500", "a")],
      { busy: [], error: "HTTP 500", checked: [], open: opened(null).open }],
    ["b's own failure shows on b",
      [toB, { type: "runStart", ids: [9] }, end([9], "HTTP 500", "b")],
      { busy: [], error: "HTTP 500", checked: [], open: opened(null).open }],
    ["a's success landing on b unchecks nothing of b's",
      [toB, { type: "check", ids: [1], on: true }, end([1], null, "a")],
      { busy: [], error: null, checked: [1], open: opened(null).open }],
    ["a's entry delete landing on b keeps b's open entries",
      [toB, { type: "open", kind: "tag", name: "Night" }, { type: "check", ids: [3], on: true },
        { type: "deleteEntry", kind: "tag", name: "Night", order: TAGS, account: "a" }],
      { busy: [], error: null, checked: [3], open: opened("Night").open }],
    ["a's entry rename landing on b renames nothing",
      [toB, { type: "open", kind: "tag", name: "VIP" },
        { type: "renameEntry", kind: "tag", from: "VIP", to: "VIPs", order: TAGS, account: "a" }],
      { busy: [], error: null, checked: [], open: opened("VIP").open }],
    ["the same answers on a apply",
      [end([1], null, "a"), { type: "deleteEntry", kind: "sequence", name: "B", order: SEQS, account: "a" }],
      { busy: [], error: null, checked: [], open: opened("VIP", "C").open }],
  ])("%s", (_n, actions, want) => {
    const next = actions.reduce(scriptsPageReducer, onA);
    expect([...next.busy].sort((a, b) => a - b)).toEqual(want.busy);
    expect(next.error).toBe(want.error);
    expect(ids(next)).toEqual(want.checked);
    expect(next.open).toEqual(want.open);
  });
});

describe("the overlay and the search", () => {
  it.each<[string, Partial<ScriptsPageState>, Action, Partial<ScriptsPageState>]>([
    ["a name prompt opens", {}, { type: "openModal", modal: { kind: "name", prompt: { kind: "sequence" } } },
      { modal: { kind: "name", prompt: { kind: "sequence" } } }],
    ["Share replaces an open name prompt (one overlay)", { modal: { kind: "name", prompt: { kind: "tag" } } },
      { type: "openModal", modal: { kind: "share" } }, { modal: { kind: "share" } }],
    ["close clears any overlay", { modal: { kind: "import" } }, { type: "closeModal" }, { modal: null }],
    ["the Manage sort defaults to Recent descending", {}, { type: "closeModal" }, { sort: { by: "recent", order: "desc" } }],
    ["the Manage sort takes the picked value", {}, { type: "sort", by: "name", order: "asc" },
      { sort: { by: "name", order: "asc" } }],
  ])("%s", (_n, start, action, want) => {
    expect(scriptsPageReducer(st(start), action)).toMatchObject(want);
  });

  const PRESSED = { ...INITIAL_FILL, account: "a", open: "New Sub", inflight: { [fillKey("a", "New Sub")]: 1 } };
  const FILL_OPEN = { ...INITIAL_FILL, account: "a", open: "New Sub", dialog: { sequence: "New Sub", req: 1, status: "no_fit" as const, refusal: null } };
  const answer: Action = { type: "fill", action: { type: "answered", account: "a", sequence: "New Sub", req: 1, status: "no_fit" } };
  it.each<[string, Partial<ScriptsPageState>, Action, { modal: Modal | null; dialog: boolean }]>([
    ["a Fill answer that opens the dialog replaces an open Share", { account: "a", modal: { kind: "share" }, fill: PRESSED },
      answer, { modal: null, dialog: true }],
    ["a dropped Fill answer keeps the open Share", { account: "a", modal: { kind: "share" }, fill: { ...PRESSED, open: "Old Sub" } },
      answer, { modal: { kind: "share" }, dialog: false }],
    ["an ok (no dialog) keeps the open Share", { account: "a", modal: { kind: "share" }, fill: PRESSED },
      { type: "fill", action: { type: "applied", account: "a", sequence: "New Sub", req: 1, result: { applied: [], undo: [] } } },
      { modal: { kind: "share" }, dialog: false }],
    ["opening Share replaces the Fill dialog", { account: "a", fill: FILL_OPEN },
      { type: "openModal", modal: { kind: "share" } }, { modal: { kind: "share" }, dialog: false }],
    ["closing the Fill dialog", { account: "a", fill: FILL_OPEN }, { type: "fill", action: { type: "close" } },
      { modal: null, dialog: false }],
    ["another Creator closes the Fill dialog", { account: "a", fill: FILL_OPEN }, { type: "reset", account: "b" },
      { modal: null, dialog: false }],
    ["All creators closes the Fill dialog", { account: "a", fill: FILL_OPEN }, { type: "allModels" },
      { modal: null, dialog: false }],
  ])("%s", (_n, start, action, want) => {
    const next = scriptsPageReducer(st(start), action);
    expect({ modal: next.modal, dialog: next.fill.dialog != null }).toEqual(want);
  });

  it("a Fill action that changes nothing returns the same state", () => {
    const s = st({ account: "a", fill: PRESSED });
    expect(scriptsPageReducer(s, { type: "fill", action: { type: "close" } })).toBe(s);
  });

  it("typing, a field tab and an overlay keep the checked scripts", () => {
    const s = st({ view: "search", checked: new Set([4]) });
    for (const a of [{ type: "searchQ", q: "x" }, { type: "searchField", field: "tag" }, { type: "openModal", modal: { kind: "excel" } },
      { type: "closeModal" }] as Action[]) expect(ids(scriptsPageReducer(s, a))).toEqual([4]);
  });
});

describe("the Search view", () => {
  const searching = (from: Exclude<View, "search">, over: Partial<ScriptsPageState["search"]> = {}) =>
    ({ view: "search" as const, search: { ...INITIAL.search, from, ...over } });
  it.each<[string, Partial<ScriptsPageState>, Action, Partial<ScriptsPageState>]>([
    ["opening from Tag records Tag, no text, All", {}, { type: "searchOpen" }, searching("tags")],
    ["opening from Manage records Manage", { view: "manage" }, { type: "searchOpen" }, searching("manage")],
    ["opening from Sequence records Sequence", { view: "sequences" }, { type: "searchOpen" }, searching("sequences")],
    ["opening again while open changes nothing", searching("manage", { q: "x" }), { type: "searchOpen" },
      searching("manage", { q: "x" })],
    ["typing sets the text", searching("tags"), { type: "searchQ", q: "9pm" }, searching("tags", { q: "9pm" })],
    ["a field tab keeps the text", searching("tags", { q: "9pm" }), { type: "searchField", field: "name" },
      searching("tags", { q: "9pm", field: "name" })],
    ["back returns to Tag and clears the search", searching("tags", { q: "9pm", field: "tag" }), { type: "searchBack" },
      { view: "tags", search: INITIAL.search }],
    ["back returns to Manage", searching("manage", { q: "9pm" }), { type: "searchBack" },
      { view: "manage", search: INITIAL.search }],
    ["back returns to Sequence, its open Sequence kept", { ...searching("sequences"), ...opened("VIP", "B") },
      { type: "searchBack" }, { view: "sequences", ...opened("VIP", "B") }],
    ["back outside the Search view changes nothing", { view: "manage" }, { type: "searchBack" }, { view: "manage" }],
    ["a chip to a tag leaves the search, cleared", searching("manage", { q: "9pm", field: "tag" }),
      { type: "open", kind: "tag", name: "VIP" }, { view: "tags", search: INITIAL.search, ...opened("VIP") }],
    ["a chip to a Sequence leaves the search, cleared", searching("tags", { q: "ask" }),
      { type: "open", kind: "sequence", name: "B" }, { view: "sequences", search: INITIAL.search, ...opened(null, "B") }],
    ["a view switch leaves the search, cleared", searching("tags", { q: "ask", field: "name" }),
      { type: "view", view: "manage" }, { view: "manage", search: INITIAL.search }],
  ])("%s", (_n, start, action, want) => {
    expect(scriptsPageReducer(st(start), action)).toMatchObject(want);
  });

  it.each<[string, Partial<ScriptsPageState>, Action, number[]]>([
    ["opening clears the checked scripts", { view: "tags" }, { type: "searchOpen" }, []],
    ["back clears the checked scripts", searching("tags", { q: "x" }), { type: "searchBack" }, []],
    ["back outside the Search view keeps them", { view: "tags" }, { type: "searchBack" }, [4]],
  ])("%s", (_n, start, action, want) => {
    expect(ids(scriptsPageReducer(st({ ...start, checked: new Set([4]) }), action))).toEqual(want);
  });

  it("back voids a card toggle queued before it", () => {
    const after = scriptsPageReducer(st(searching("tags", { q: "x" })), { type: "searchBack" });
    expect(scriptsPageReducer(after, { type: "toggle", id: 2, epoch: INITIAL.selEpoch })).toBe(after);
  });
});


const sr = (id: number, over: Partial<SavedReply> = {}): SavedReply =>
  ({ id, account_id: "a", title: `t${id}`, text: `text ${id}`, price: 0, locked_text: false, media: [], ...over });

const LIB: SavedReply[] = [
  sr(1, { title: "Greeting", tags: ["Opener", "VIP"], notes: "use after 9pm", updated_at: "2026-10-01" }),
  sr(2, { title: "Unlock", tags: [], updated_at: "2026-10-02" }),
  sr(3, { title: "ask location", tags: ["Opener"], script_id: "New Sub", script_step: 1, updated_at: "2026-09-01" }),
  sr(4, { title: "answer job", script_id: "New Sub", script_step: 2, updated_at: "2026-09-02" }),
  sr(5, { title: "ask fantasy", script_id: "New Sub", script_step: 2, updated_at: "2026-09-03" }),
];

describe("tagCountsOf and sequencesOf", () => {
  it.each<[string, SavedReply[], string[], Array<[string, number]>]>([
    ["each tag's scripts", LIB, [], [["Opener", 2], ["VIP", 1]]],
    ["a pending tag at 0, first", LIB, ["Night"], [["Night", 0], ["Opener", 2], ["VIP", 1]]],
    ["a pending tag a script carries counts its scripts", LIB, ["VIP"], [["VIP", 1], ["Opener", 2]]],
    ["no scripts: only the pending", [], ["Night"], [["Night", 0]]],
  ])("%s", (_n, replies, pending, want) => expect([...tagCountsOf(replies, pending)]).toEqual(want));

  it("groups by sequence in list order, unsequenced left out", () => {
    const m = sequencesOf([...LIB, sr(6, { script_id: "Alpha", script_step: 1 })]);
    expect([...m.keys()]).toEqual(["New Sub", "Alpha"]);
    expect(m.get("New Sub")!.map((r) => r.id)).toEqual([3, 4, 5]);
  });
});

describe("sequenceSteps and firstGap", () => {
  const seq = (steps: Array<[number, number | null]>) => steps.map(([id, step]) => sr(id, { script_step: step }));
  it.each<[string, Array<[number, number | null]>, string[], number[], number | null]>([
    ["one script a step", [[1, 1], [2, 2], [3, 3]], ["1", "2", "3"], [1, 2, 3], null],
    ["out of order: step order", [[3, 3], [1, 1], [2, 2]], ["1", "2", "3"], [1, 2, 3], null],
    ["a step with options: step.option, by id", [[5, 2], [3, 1], [4, 2]], ["1", "2.1", "2.2"], [3, 4, 5], null],
    ["a skipped step", [[1, 1], [2, 3]], ["1", "3"], [1, 2], 2],
    ["no step 1", [[1, 2]], ["2"], [1], 1],
    ["no step at all reads as no step", [[1, null]], ["–"], [1], null],
    ["a missing step never makes Options with step 0 and sorts last", [[2, null], [1, 0], [3, null], [4, 1]],
      ["0", "1", "–", "–"], [1, 4, 2, 3], null],
    ["empty", [], [], [], null],
  ])("%s", (_n, steps, labels, order, gap) => {
    const rows = sequenceSteps(seq(steps));
    expect(rows.map((x) => x.label)).toEqual(labels);
    expect(rows.map((x) => x.r.id)).toEqual(order);
    expect(firstGap(seq(steps))).toBe(gap);
  });
});

describe("nextStep and sequenceDates", () => {
  it.each<[string, SavedReply[], number, { created?: string; modified?: string }]>([
    ["one past the last step", [sr(1, { script_step: 1, created_at: "2026-09-02", updated_at: "2026-09-05" }),
      sr(2, { script_step: 3, created_at: "2026-09-01", updated_at: "2026-09-03" })], 4,
      { created: "2026-09-01", modified: "2026-09-05" }],
    ["a step with options counts once", [sr(1, { script_step: 2 }), sr(2, { script_step: 2 })], 3, {}],
    ["no step at all is step 0", [sr(1, { script_step: null })], 1, {}],
    ["an empty sequence starts at 1, no dates", [], 1, {}],
  ])("%s", (_n, rows, step, dates) => {
    expect(nextStep(rows)).toBe(step);
    expect(sequenceDates(rows)).toEqual({ created: undefined, modified: undefined, ...dates });
  });
});

const meta = (name: string, over: Partial<SavedReplySequenceMeta> = {}): SavedReplySequenceMeta => ({
  name, position: 0, created_by: null, description: null, created_at: null, updated_at: null, ...over,
});

describe("sequenceHeader", () => {
  const rows = [sr(1, { created_at: "2026-09-02", updated_at: "2026-09-05" }), sr(2, { created_at: "2026-09-01" })];
  it.each<[string, SavedReplySequenceMeta | undefined, SavedReply[], ReturnType<typeof sequenceHeader>]>([
    ["no meta: the scripts' dates, no author", undefined, rows,
      { createdBy: undefined, created: "2026-09-01", modified: "2026-09-05" }],
    ["meta dates win for Created on; Last modified is the later", meta("A", {
      created_by: "Ana", created_at: "2025-01-01", updated_at: "2025-02-01" }), rows,
      { createdBy: "Ana", created: "2025-01-01", modified: "2026-09-05" }],
    ["a meta edit after the scripts' is Last modified", meta("A", { updated_at: "2026-10-01" }), rows,
      { createdBy: undefined, created: "2026-09-01", modified: "2026-10-01" }],
    ["empty everything", undefined, [], { createdBy: undefined, created: undefined, modified: undefined }],
  ])("%s", (_n, m, r, want) => expect(sequenceHeader(m, r)).toEqual(want));
});

describe("sequenceOrder", () => {
  const metas = new Map([
    ["Seq 10", meta("Seq 10", { position: 1 })],
    ["Seq 2", meta("Seq 2", { position: 2, updated_at: "2026-01-01" })],
    ["b", meta("b", { position: 0 })],
  ]);
  const seqs = new Map<string, SavedReply[]>([
    ["Seq 10", [sr(1, { updated_at: "2026-05-01" })]],
    ["Seq 2", [sr(2, { updated_at: "2025-01-01" })]],
    ["b", [sr(3, { updated_at: "2026-03-01" })]],
    ["a", [sr(4, { updated_at: "2026-04-01" })]],
  ]);
  it.each<[SeqSort, string[]]>([
    [{ by: "custom", order: "asc" }, ["b", "Seq 10", "Seq 2", "a"]],
    [{ by: "custom", order: "desc" }, ["a", "Seq 2", "Seq 10", "b"]],
    [{ by: "name", order: "asc" }, ["a", "b", "Seq 2", "Seq 10"]],
    [{ by: "name", order: "desc" }, ["Seq 10", "Seq 2", "b", "a"]],
    [{ by: "recent", order: "desc" }, ["Seq 10", "a", "b", "Seq 2"]],
    [{ by: "recent", order: "asc" }, ["Seq 2", "b", "a", "Seq 10"]],
  ])("%j", (sort, want) => expect(sequenceOrder(metas, seqs, sort)).toEqual(want));

  it.each<[string, string, number]>([
    ["Step 2", "Step 10", -1], ["step 1", "STEP 1", 0], ["b", "a", 1],
  ])("byName(%s, %s) is %i", (a, b, sign) => expect(Math.sign(byName(a, b))).toBe(sign));

  it("no meta at all: Custom is by name, numbers by value", () => {
    const seqs = new Map(["x 10", "x 9", "X 1"].map((n) => [n, []]));
    expect(sequenceOrder(new Map(), seqs, INITIAL.entrySort.sequence)).toEqual(["X 1", "x 9", "x 10"]);
  });
});

describe("entrySort", () => {
  it("defaults: Tag by Name ascending, Sequence by Custom ascending", () => {
    expect(INITIAL.entrySort).toEqual({ tag: { by: "name", order: "asc" }, sequence: { by: "custom", order: "asc" } });
  });

  type Change = Omit<Extract<Action, { type: "entrySort" }>, "type">;
  it.each<[string, Partial<Record<EntryKind, SeqSort>>, Change, Record<EntryKind, SeqSort>]>([
    ["a by change keeps the order", { sequence: { by: "custom", order: "desc" } }, { kind: "sequence", by: "name" },
      { tag: { by: "name", order: "asc" }, sequence: { by: "name", order: "desc" } }],
    ["an order change keeps the by", {}, { kind: "tag", order: "desc" },
      { tag: { by: "name", order: "desc" }, sequence: { by: "custom", order: "asc" } }],
    ["both at once", {}, { kind: "sequence", by: "recent", order: "desc" },
      { tag: { by: "name", order: "asc" }, sequence: { by: "recent", order: "desc" } }],
    ["one tab's sort leaves the other's", { tag: { by: "recent", order: "desc" } }, { kind: "sequence", by: "name" },
      { tag: { by: "recent", order: "desc" }, sequence: { by: "name", order: "asc" } }],
  ])("%s", (_n, over, change, want) => {
    const s = st({ entrySort: { ...INITIAL.entrySort, ...over } });
    expect(scriptsPageReducer(s, { type: "entrySort", ...change }).entrySort).toEqual(want);
  });

  it("survives another Creator", () => {
    const entrySort = { tag: { by: "recent", order: "desc" }, sequence: { by: "name", order: "desc" } } as const;
    expect(scriptsPageReducer(st({ entrySort }), { type: "reset", account: "b" }).entrySort).toEqual(entrySort);
  });
});

describe("sidebarItems", () => {
  const lib = [...LIB, sr(6, { title: "alpha one", script_id: "Alpha", script_step: 1 })];
  const metas = new Map([["New Sub", meta("New Sub", { position: 0 })], ["Alpha", meta("Alpha", { position: 1 })]]);
  const flat = (items: SidebarItem[]) => items.map((i) => `${i.name}:${i.count}${i.fixed ? ":fixed" : ""}`);

  it.each<[string, SavedReply[], string[], string[]]>([
    ["All scripts first, each tag by name with its count, Uncategorized last", lib, [],
      ["All scripts:6:fixed", "Opener:2", "VIP:1", "Uncategorized:4:fixed"]],
    ["a pending tag reads 0 in name order", lib, ["Night"],
      ["All scripts:6:fixed", "Night:0", "Opener:2", "VIP:1", "Uncategorized:4:fixed"]],
    ["no scripts: the fixed rows at 0", [], [], ["All scripts:0:fixed", "Uncategorized:0:fixed"]],
  ])("tag side: %s", (_n, replies, pending, want) => {
    expect(flat(sidebarItems(replies, pending, metas, INITIAL.entrySort).tag)).toEqual(want);
  });

  it("counts take SavedReplies only, so the OF welcome template never reaches them", () => {
    expectTypeOf(sidebarItems).parameter(0).toEqualTypeOf<readonly SavedReply[]>();
  });

  it.each<[string, SeqSort, string[]]>([
    ["Name descending", { by: "name", order: "desc" }, ["All scripts:6:fixed", "VIP:1", "Opener:2", "Uncategorized:4:fixed"]],
    ["Recent descending", { by: "recent", order: "desc" },
      ["All scripts:6:fixed", "Opener:2", "VIP:1", "Uncategorized:4:fixed"]],
    ["Recent ascending", { by: "recent", order: "asc" },
      ["All scripts:6:fixed", "VIP:1", "Opener:2", "Uncategorized:4:fixed"]],
  ])("tag side, %s: All scripts and Uncategorized stay pinned", (_n, tag, want) => {
    const openerNewer = lib.map((r) => (r.id === 3 ? { ...r, updated_at: "2026-11-01" } : r));
    expect(flat(sidebarItems(openerNewer, [], metas, { ...INITIAL.entrySort, tag }).tag)).toEqual(want);
  });

  it("the fixed rows carry the All and Uncategorized ids", () => {
    const { tag } = sidebarItems(lib, [], metas, INITIAL.entrySort);
    expect([tag[0].id, tag.at(-1)!.id]).toEqual([ALL, UNCATEGORIZED]);
  });

  it.each<[string, Map<string, SavedReplySequenceMeta>, SeqSort, string[]]>([
    ["Custom ascending: stored positions, not names", metas, { by: "custom", order: "asc" },
      ["New Sub:3", "Alpha:1"]],
    ["Custom: an unpositioned Sequence sorts last", new Map([["Alpha", meta("Alpha", { position: 0 })]]),
      { by: "custom", order: "asc" }, ["Alpha:1", "New Sub:3"]],
    ["Name ascending", metas, { by: "name", order: "asc" }, ["Alpha:1", "New Sub:3"]],
  ])("sequence side: %s", (_n, m, sequence, want) => {
    expect(flat(sidebarItems(lib, [], m, { ...INITIAL.entrySort, sequence }).sequence)).toEqual(want);
  });
});

describe("sequencesOf at scale", () => {
  it("groups 10k scripts over 700 sequences in list order, linear time", () => {
    const rows = Array.from({ length: 10_000 }, (_, i) => sr(i, { script_id: `S${i % 700}`, script_step: i }));
    const t = performance.now();
    const m = sequencesOf(rows);
    expect(performance.now() - t).toBeLessThan(200);
    expect(m.size).toBe(700);
    expect(m.get("S5")!.map((r) => r.id).slice(0, 3)).toEqual([5, 705, 1405]);
  });
});

describe("tagOrder", () => {
  const lib = [
    sr(1, { tags: ["b"], updated_at: "2026-10-01" }),
    sr(2, { tags: ["a", "b"], updated_at: "2026-10-05" }),
    sr(3, { tags: ["Tag 10"], updated_at: "2026-10-03" }),
    sr(4, { tags: ["Tag 2"], updated_at: "2026-10-03" }),
    sr(5, { tags: ["a"], updated_at: "2026-09-01" }),
  ];
  const names = ["Tag 10", "b", "Tag 2", "a", "pending"];
  it.each<[string, SeqSort, string[]]>([
    ["Name ascending, numbers by value", { by: "name", order: "asc" }, ["a", "b", "pending", "Tag 2", "Tag 10"]],
    ["Name descending", { by: "name", order: "desc" }, ["Tag 10", "Tag 2", "pending", "b", "a"]],
    ["Recent descending: a tag's newest Script, ties by name, a tag with no Script last", { by: "recent", order: "desc" },
      ["a", "b", "Tag 2", "Tag 10", "pending"]],
    ["Recent ascending: a tag with no Script first", { by: "recent", order: "asc" }, ["pending", "Tag 2", "Tag 10", "a", "b"]],
  ])("%s", (_n, sort, want) => expect(tagOrder(names, lib, sort)).toEqual(want));

  it("leaves its input untouched", () => {
    const input = ["b", "a"];
    tagOrder(input, lib, { by: "name", order: "asc" });
    expect(input).toEqual(["b", "a"]);
  });
});

describe("visibleEntries", () => {
  const item = (id: string, fixed = false): SidebarItem => ({ id, name: id, count: 1, ...(fixed ? { fixed } : {}) });
  const tags = [item("All", true), item("a"), item("b"), item("c"), item("Unc", true)];
  const ids = (r: ReturnType<typeof visibleEntries>) => [r.rows.map((i) => i.id), r.left];
  it.each<[string, readonly SidebarItem[], number, string | null, [string[], number]]>([
    ["the cap takes named entries only: both fixed rows stay", tags, 1, null, [["All", "a", "Unc"], 2]],
    ["a cap of 0 still draws the fixed rows", tags, 0, null, [["All", "Unc"], 3]],
    ["everything under the cap", tags, 5, null, [["All", "a", "b", "c", "Unc"], 0]],
    ["a selected entry past the cap is drawn, with the ones before it", tags, 1, "c", [["All", "a", "b", "c", "Unc"], 0]],
    ["a selected fixed row does not widen the cap", tags, 1, "Unc", [["All", "a", "Unc"], 2]],
    ["no fixed rows (Sequences)", [item("x"), item("y")], 1, null, [["x"], 1]],
    ["nothing", [], 200, null, [[], 0]],
  ])("%s", (_n, items, cap, selected, want) => expect(ids(visibleEntries(items, cap, selected))).toEqual(want));
});

describe("searchIdle", () => {
  it.each<[View, string, boolean]>([
    ["search", "", true],
    ["search", "   ", true],
    ["search", "a", false],
    ["tags", "", false],
    ["manage", "", false],
    ["sequences", "", false],
  ])("%s with %j: %s", (view, q, want) => expect(searchIdle(view, q)).toBe(want));
});

describe("searchRows", () => {
  it("counts an untitled Script's text lead as a name in All search", () => {
    const lib = [sr(7, { title: null, text: "Hello there" }), sr(8, { title: "Hello world" })];
    expect(searchRows(lib, "hello", "all").map(({ r }) => r.id)).toEqual([7, 8]);
  });

  it.each<[string, string, SearchField, number[]]>([
    ["no text lists nothing", "", "all", []],
    ["blank text lists nothing", "   ", "name", []],
    ["All: the name, case-blind", "GREET", "all", [1]],
    ["All: the text", "TEXT 2", "all", [2]],
    ["All: the notes", "9pm", "all", [1]],
    ["All: a tag", "opener", "all", [1, 3]],
    ["All: the Sequence name", "new sub", "all", [3, 4, 5]],
    ["Script name: the title only", "ask", "name", [3, 5]],
    ["Script name: not the notes", "9pm", "name", []],
    ["Script text: the plain text only", "text 4", "text", [4]],
    ["Script text: not the title", "greeting", "text", []],
    ["Sequence: the Sequence name", "sub", "sequence", [3, 4, 5]],
    ["Sequence: not a tag", "vip", "sequence", []],
    ["Tag: any tag", "vip", "tag", [1]],
    ["Tag: not the Sequence name", "new sub", "tag", []],
    ["nothing matches", "fantasyland", "all", []],
  ])("%s", (_n, q, field, want) => expect(searchRows(LIB, q, field).map(({ r }) => r.id)).toEqual(want));

  it.each<[SearchField, string, number[]]>([
    ["all", "th", [14, 13]],
    ["name", "th", [14, 13]],
    ["text", "th", [11, 12]],
    ["tag", "ice", [11, 12]],
    ["all", "ha", [13, 14]],
  ])("%s %s: name prefix, then word start; mid-word and other fields only when no name word start", (field, q, want) => {
    const lib = [
      sr(11, { title: "Gym", text: "see the pics", tags: ["ice"] }),
      sr(12, { title: "Birthday", text: "bathroom", tags: ["nice"] }),
      sr(13, { title: "Tip thank-you", text: "x" }),
      sr(14, { title: "Thanks", text: "x" }),
      sr(15, { title: "Late", text: "x", notes: "these" }),
    ];
    expect(searchRows(lib, q, field).map(({ r }) => r.id)).toEqual(want);
  });

  it("a changed reply object is read afresh, never from the last query's parse", () => {
    const before = sr(9, { title: "same", text: "<p>old words</p>" });
    expect(searchRows([before], "old", "text").map(({ r }) => r.id)).toEqual([9]);
    expect(searchRows([before], "old", "all").map(({ r }) => r.id)).toEqual([9]);
    const after = { ...before, text: "<p>new words</p>" };
    expect(searchRows([after], "old", "text")).toEqual([]);
    expect(searchRows([after], "new", "text").map(({ r }) => r.id)).toEqual([9]);
    expect(searchRows([after], "old", "all")).toEqual([]);
  });

  it("Script text reads the plain text, not the markup", () => {
    const rich = [sr(9, { text: "<p>hey <b>you</b></p>" })];
    expect(searchRows(rich, "hey you", "text").map(({ r }) => r.id)).toEqual([9]);
    expect(searchRows(rich, "<b>", "text")).toEqual([]);
  });
});

describe("scriptRows", () => {
  const SEQS = sequencesOf(LIB);
  const rowsOf = (over: Partial<Parameters<typeof scriptRows>[0]>) => scriptRows({
    view: "tags", replies: LIB, sequences: SEQS, activeSeq: null, activeTag: ALL,
    sort: { by: "recent", order: "desc" }, ...over,
  });
  type Row = [string, Partial<Parameters<typeof scriptRows>[0]>, Array<number | string>];
  const view = (v: View) => ({ view: v });
  it.each<Row>([
    ["Tag, All scripts: every script in list order", {}, [1, 2, 3, 4, 5]],
    ["Tag, Uncategorized: the untagged", { activeTag: UNCATEGORIZED }, [2, 4, 5]],
    ["Tag, a tag: its scripts", { activeTag: "Opener" }, [1, 3]],
    ["Tag, a tag no script carries: none", { activeTag: "Night" }, []],
    ["Sequence: the steps, labelled", { ...view("sequences"), activeSeq: "New Sub" }, ["3:1", "4:2.1", "5:2.2"]],
    ["Sequence, none open: none", view("sequences"), []],
    ["Manage, Recent descending: the newest edit first", view("manage"), [2, 1, 5, 4, 3]],
    ["Manage, Recent ascending", { ...view("manage"), sort: { by: "recent", order: "asc" } }, [3, 4, 5, 1, 2]],
    ["Manage, Name ascending, case-blind", { ...view("manage"), sort: { by: "name", order: "asc" } }, [4, 5, 3, 1, 2]],
    ["Manage, Name descending", { ...view("manage"), sort: { by: "name", order: "desc" } }, [2, 1, 3, 5, 4]],
    ["Manage ignores the open tag", { ...view("manage"), activeTag: "VIP" }, [2, 1, 5, 4, 3]],
  ])("%s", (_n, over, want) => {
    expect(rowsOf(over).map(({ r, stepLabel }) => (stepLabel ? `${r.id}:${stepLabel}` : r.id))).toEqual(want);
  });

  it.each<[SortOrder, number[]]>([["desc", [3, 2, 1]], ["asc", [1, 2, 3]]])(
    "Manage, Recent %s: equal edit times by id",
    (order, want) => {
      const same = [2, 1, 3].map((id) => sr(id, { updated_at: "2026-10-01" }));
      expect(rowsOf({ view: "manage", replies: same, sort: { by: "recent", order } }).map(({ r }) => r.id)).toEqual(want);
    },
  );
});

describe("entryIds", () => {
  const list = [sr(1, { tags: ["VIP"], script_id: "A" }), sr(2, { tags: [], script_id: "A" }),
    sr(3, { tags: ["VIP", "N"] }), sr(4, { script_id: "B" })];
  it.each<[string, "tag" | "sequence", string, number[]]>([
    ["a tag's tagged scripts", "tag", "VIP", [1, 3]],
    ["a sequence's steps", "sequence", "A", [1, 2]],
    ["a sequence name is no tag", "tag", "A", []],
    ["an unknown entry", "sequence", "Z", []],
  ])("%s", (_n, kind, name, want) => expect(entryIds(kind, name, list)).toEqual(want));
});

describe("selectionOf", () => {
  const rows = [1, 2, 3].map((id) => ({ r: sr(id) }));
  const none = () => false;
  it.each<[string, number[], number[], { checkedInList: number[]; allChecked: boolean; selBusy: boolean }]>([
    ["nothing checked", [], [], { checkedInList: [], allChecked: false, selBusy: false }],
    ["some checked", [1, 3], [], { checkedInList: [1, 3], allChecked: false, selBusy: false }],
    ["all checked", [1, 2, 3], [], { checkedInList: [1, 2, 3], allChecked: true, selBusy: false }],
    ["a checked id not in the list is left out", [2, 9], [], { checkedInList: [2], allChecked: false, selBusy: false }],
    ["a checked script busy: the bar waits", [1, 2], [2], { checkedInList: [1, 2], allChecked: false, selBusy: true }],
    ["a busy script not checked: the bar does not wait", [1], [2], { checkedInList: [1], allChecked: false, selBusy: false }],
    ["busy only outside the list", [1], [9], { checkedInList: [1], allChecked: false, selBusy: false }],
  ])("%s", (_n, checked, busy, want) => {
    expect(selectionOf(rows, new Set(checked), new Set(busy), none))
      .toEqual({ listIds: [1, 2, 3], selLocked: false, ...want });
  });

  it.each<[string, number[], number[], boolean]>([
    ["no checked script in a Fill-locked sequence", [1, 3], [2], false],
    ["one checked script Fill-locked: the bar locks", [1, 2], [2], true],
    ["Select all takes in a locked script", [1, 2, 3], [3], true],
    ["a locked script not checked", [], [1, 2, 3], false],
  ])("%s", (_n, checked, locked, want) => {
    const lockedIds = new Set(locked);
    expect(selectionOf(rows, new Set(checked), new Set(), (r) => lockedIds.has(r.id)).selLocked).toBe(want);
  });

  it("an empty list is never all checked", () => {
    expect(selectionOf([], new Set([1]), new Set(), none)).toEqual(
      { listIds: [], checkedInList: [], allChecked: false, selBusy: false, selLocked: false });
  });
});

describe("showsChips", () => {
  it.each<[View, boolean]>([["tags", true], ["manage", true], ["search", true], ["sequences", false]])(
    "%s: %s", (view, want) => expect(showsChips(view)).toBe(want));
});

describe("chipsOf", () => {
  it.each<[string, Partial<SavedReply>, ReturnType<typeof chipsOf>]>([
    ["none", {}, { sequence: null, tags: [], rest: [] }],
    ["the Sequence alone", { script_id: "VIP" }, { sequence: "VIP", tags: [], rest: [] }],
    ["up to 3 tags", { tags: ["a", "b", "c"] }, { sequence: null, tags: ["a", "b", "c"], rest: [] }],
    ["the 4th tag on is +N", { tags: ["a", "b", "c", "d", "e"] }, { sequence: null, tags: ["a", "b", "c"], rest: ["d", "e"] }],
    ["the Sequence does not take a tag's place", { script_id: "VIP", tags: ["a", "b", "c", "d"] },
      { sequence: "VIP", tags: ["a", "b", "c"], rest: ["d"] }],
  ])("%s", (_n, over, want) => expect(chipsOf(sr(1, over))).toEqual(want));
});

describe("sequencesOnlyView", () => {
  it.each<[View, boolean, View]>([
    ["tags", true, "sequences"], ["tags", false, "tags"], ["manage", true, "manage"], ["search", true, "search"],
    ["sequences", true, "sequences"],
  ])("%s with the flag %s reads as %s", (view, on, want) => expect(sequencesOnlyView(view, on)).toBe(want));
});
