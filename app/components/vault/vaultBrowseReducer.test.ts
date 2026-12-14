import { describe, expect, it } from "vitest";

import type { VaultMedia } from "@/lib/relay";

import {
  browseFor, browseMapReducer, hiddenByFilter, initialBrowseState, selectionText, vaultBrowseReducer,
  type BrowseAction, type BrowseMap, type BrowseState,
} from "./vaultBrowseReducer";

const m = (id: number, type = "photo") => ({ id, type }) as VaultMedia;
const run = (actions: BrowseAction[], from: BrowseState = initialBrowseState): BrowseState =>
  actions.reduce(vaultBrowseReducer, from);
const ticked = run([{ type: "toggleSelectMode" }, { type: "toggle", media: m(1) }, { type: "toggle", media: m(2, "video") }]);
const ids = (s: BrowseState) => [...s.selected.keys()].sort((a, b) => a - b);

describe("selection", () => {
  it("toggle ticks and unticks, keeping the media", () => {
    expect(ids(ticked)).toEqual([1, 2]);
    expect(ticked.selected.get(2)?.type).toBe("video");
    expect(ids(run([{ type: "toggle", media: m(1) }], ticked))).toEqual([2]);
  });
  it("Select all turns select mode on and ticks exactly the loaded files", () => {
    const s = run([{ type: "selectAll", media: [m(5), m(6), m(7)] }]);
    expect(s.selectMode).toBe(true);
    expect(ids(s)).toEqual([5, 6, 7]);
  });
  it("leaving or entering select mode drops the ticks", () => {
    const off = run([{ type: "toggleSelectMode" }], ticked);
    expect(off.selectMode).toBe(false);
    expect(off.selected.size).toBe(0);
  });
  it("clearSelection empties; on an empty set it is a no-op", () => {
    expect(run([{ type: "clearSelection" }], ticked).selected.size).toBe(0);
    const empty = run([{ type: "clearSelection" }], ticked);
    expect(vaultBrowseReducer(empty, { type: "clearSelection" })).toBe(empty);
  });
});

describe("a new folder or search clears the ticks (select mode stays)", () => {
  it.each<[string, BrowseAction, Partial<BrowseState>]>([
    ["folder", { type: "folder", id: 29271410 }, { folderId: 29271410 }],
    ["Fansly album snowflake", { type: "folder", id: "900605470987055104" }, { folderId: "900605470987055104" }],
    ["search", { type: "query", value: "beach" }, { query: "beach" }],
    ["tag chip picked", { type: "toggleTag", tag: "Feet" }, { tags: ["feet"] }],
  ])("%s", (_name, action, expected) => {
    const s = vaultBrowseReducer(ticked, action);
    expect(s).toMatchObject(expected);
    expect(s.selected.size).toBe(0);
    expect(s.selectMode).toBe(true);
  });

  it("back to All media from a folder clears too", () => {
    const inFolder = run([{ type: "folder", id: 7 }, { type: "toggle", media: m(9) }], ticked);
    const s = vaultBrowseReducer(inFolder, { type: "folder", id: null });
    expect(s.folderId).toBeNull();
    expect(s.selected.size).toBe(0);
  });

  it.each<[string, BrowseAction]>([
    ["folder", { type: "folder", id: null }],
    ["media type", { type: "mediaType", value: "all" }],
    ["search", { type: "query", value: "" }],
  ])("re-picking the same %s keeps the ticks (same object)", (_name, action) => {
    expect(vaultBrowseReducer(ticked, action)).toBe(ticked);
  });
});

describe("type switch vs tag chip (state-reducers VM_TICKS)", () => {
  it.each<[string, BrowseAction[], number[]]>([
    ["Video then All: both kept", [{ type: "mediaType", value: "video" }, { type: "mediaType", value: "all" }], [1, 2]],
    ["a chip after a type switch: cleared", [{ type: "mediaType", value: "video" }, { type: "toggleTag", tag: "slop" }], []],
    ["a chip dropped: cleared", [{ type: "toggleTag", tag: "slop" }, { type: "toggle", media: m(3) },
      { type: "toggleTag", tag: "slop" }], []],
    ["Clear tags: cleared", [{ type: "toggleTag", tag: "slop" }, { type: "toggle", media: m(3) }, { type: "clearTags" }], []],
  ])("%s", (_name, actions, want) => {
    expect(ids(run(actions, ticked))).toEqual(want);
  });
});

describe("the Photo / Video filter keeps the ticks", () => {
  it("photos, then videos: both stay ticked, media and all", () => {
    const s = run([{ type: "mediaType", value: "photo" }, { type: "mediaType", value: "video" },
                   { type: "toggle", media: m(3, "video") }], ticked);
    expect(s.type).toBe("video");
    expect(ids(s)).toEqual([1, 2, 3]);
    expect(s.selected.get(1)?.type).toBe("photo");
  });
});

describe("hiddenByFilter: ticks the filter hides (every bar action still takes them)", () => {
  const three = run([{ type: "toggle", media: m(3, "gif") }], ticked);
  it.each<[string, BrowseAction[], number, string]>([
    ["All media: none hidden", [], 0, "Selected 3"],
    ["Photo: the video and the gif", [{ type: "mediaType", value: "photo" }], 2, "3 selected · 2 hidden by filter"],
    ["Video: the photo and the gif", [{ type: "mediaType", value: "video" }], 2, "3 selected · 2 hidden by filter"],
    ["GIF: the photo and the video", [{ type: "mediaType", value: "gif" }], 2, "3 selected · 2 hidden by filter"],
    ["Audio: all of them", [{ type: "mediaType", value: "audio" }], 3, "3 selected · 3 hidden by filter"],
  ])("%s", (_n, actions, hidden, text) => {
    const s = run(actions, three);
    expect(hiddenByFilter(s)).toBe(hidden);
    expect(selectionText(s.selected.size, hiddenByFilter(s))).toBe(text);
  });
});

describe("browseMapReducer: one view per model", () => {
  const a = (accountId: string, action: BrowseAction) => ({ accountId, action });
  it("a model's folder, select mode and ticks survive another model's changes", () => {
    let map: BrowseMap = {};
    map = browseMapReducer(map, a("A", { type: "folder", id: 7 }));
    map = browseMapReducer(map, a("A", { type: "toggleSelectMode" }));
    map = browseMapReducer(map, a("A", { type: "toggle", media: m(1) }));
    map = browseMapReducer(map, a("B", { type: "folder", id: 9 }));
    expect(browseFor(map, "A")).toMatchObject({ folderId: 7, selectMode: true });
    expect(ids(browseFor(map, "A"))).toEqual([1]);
    expect(browseFor(map, "B")).toMatchObject({ folderId: 9, selectMode: false });
    expect(browseFor(map, "B").selected.size).toBe(0);
  });
  it("an unknown model reads the initial view; a no-op keeps the map", () => {
    const map: BrowseMap = {};
    expect(browseFor(map, "X")).toBe(initialBrowseState);
    expect(browseMapReducer(map, a("X", { type: "clearSelection" }))).toBe(map);
  });
});

describe("tag chips: toggle, AND, a new view", () => {
  it("toggles in pick order, lower-cased; a second tap drops it", () => {
    const s = run([{ type: "toggleTag", tag: "Feet" }, { type: "toggleTag", tag: "lace" }]);
    expect(s.tags).toEqual(["feet", "lace"]);
    expect(run([{ type: "toggleTag", tag: "feet " }], s).tags).toEqual(["lace"]);
  });
  it("picking or dropping a chip clears the ticks (select mode stays)", () => {
    const s = vaultBrowseReducer(ticked, { type: "toggleTag", tag: "feet" });
    expect(s.selected.size).toBe(0);
    expect(s.selectMode).toBe(true);
  });
  it("chips stay across a folder / type change; clearTags drops them; a blank tag or clearing none is a no-op", () => {
    const s = run([{ type: "toggleTag", tag: "feet" }, { type: "folder", id: 7 }, { type: "mediaType", value: "video" }]);
    expect(s).toMatchObject({ tags: ["feet"], folderId: 7, type: "video" });
    expect(vaultBrowseReducer(s, { type: "clearTags" }).tags).toEqual([]);
    expect(vaultBrowseReducer(initialBrowseState, { type: "clearTags" })).toBe(initialBrowseState);
    expect(vaultBrowseReducer(s, { type: "toggleTag", tag: "  " })).toBe(s);
  });
  it("kept per model", () => {
    let map: BrowseMap = browseMapReducer({}, { accountId: "A", action: { type: "toggleTag", tag: "feet" } });
    map = browseMapReducer(map, { accountId: "B", action: { type: "toggleTag", tag: "lace" } });
    expect(browseFor(map, "A").tags).toEqual(["feet"]);
    expect(browseFor(map, "B").tags).toEqual(["lace"]);
  });
});


describe("the section (OnlyFans media / AI media)", () => {
  it("starts on OnlyFans media", () => {
    expect(initialBrowseState.section).toBe("of");
  });

  it("switching goes back to All media and clears the ticks; type, search and chips stay", () => {
    const from = { ...ticked, folderId: 42, type: "photo" as const, query: "bed", tags: ["feet"] };
    const s = vaultBrowseReducer(from, { type: "section", value: "ai" });
    expect(s).toMatchObject({ section: "ai", folderId: null, standardFolderId: null, type: "photo", query: "bed", tags: ["feet"] });
    expect(s.selected.size).toBe(0);
    expect(s.selectMode).toBe(true);
  });

  it("leaves a standard category; re-picking the open section is a no-op", () => {
    const cat = vaultBrowseReducer(initialBrowseState, { type: "standardFolder", id: 7, kind: "video" });
    expect(vaultBrowseReducer(cat, { type: "section", value: "ai" })).toMatchObject({ section: "ai", standardFolderId: null });
    expect(vaultBrowseReducer(ticked, { type: "section", value: "of" })).toBe(ticked);
  });

  it("a folder picked under AI media stays under AI media; kept per model", () => {
    const s = run([{ type: "section", value: "ai" }, { type: "folder", id: 9 }]);
    expect(s).toMatchObject({ section: "ai", folderId: 9 });
    const map = browseMapReducer({}, { accountId: "A", action: { type: "section", value: "ai" } });
    expect(browseFor(map, "A").section).toBe("ai");
    expect(browseFor(map, "B").section).toBe("of");
  });
});


describe("standard categories keep the internal and OF folder scopes separate", () => {
  it("selects a photo category and clears previous selection and tags", () => {
    const s = vaultBrowseReducer({ ...initialBrowseState, folderId: 42, tags: ["feet"] },
      { type: "standardFolder", id: 42, kind: "photo" });
    expect(s).toMatchObject({ folderId: null, standardFolderId: 42, type: "photo", tags: [] });
    expect(s.selected.size).toBe(0);
    expect(vaultBrowseReducer(s, { type: "folder", id: null })).toMatchObject({ standardFolderId: null, folderId: null });
    expect(vaultBrowseReducer(s, { type: "folder", id: 42 })).toMatchObject({ standardFolderId: null, folderId: 42 });
  });
});
