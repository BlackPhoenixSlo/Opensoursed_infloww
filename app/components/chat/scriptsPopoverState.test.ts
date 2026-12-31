import { describe, expect, it } from "vitest";

import { ALL, UNCATEGORIZED } from "@/components/growth/scriptsPageState";
import type { FanSentScript, SavedReply, SavedReplySequenceMeta } from "@/lib/relay";
import {
  cardName, clampPreviewCoords, fanSentView, INITIAL, markSentSequences, NO_FAN_SENT, OVERLAY_INIT, OVERLAY_Z, overlayReducer,
  paneEntry, paneRows, paneView, runningSequence, scriptsPopoverReducer, sentBadge, sequencesOnly, slashRows, slashSheet, sourceVisible,
  type Action, type OverlayAction, type OverlayState, type PopoverEntries, type PopoverItem, type PopoverState, type SlashTab,
} from "./scriptsPopoverState";
import { fromLocal, type PickedTemplate } from "./pickedTemplate";

const run = (actions: Action[], from: PopoverState = INITIAL) => actions.reduce(scriptsPopoverReducer, from);

function reply(id: number, text: string, over: Partial<SavedReply> = {}): PopoverItem {
  const r: SavedReply = {
    id, account_id: "acc", title: null, text, price: 0, locked_text: false, media: [],
    script_id: null, script_step: null, ...over,
  };
  return { pick: fromLocal(r), reply: r };
}
const welcome: PopoverItem = {
  pick: {
    source: "of", text: "hi new fan", displayText: "hi new fan", mediaCount: 0, price: 0, lockedText: false,
    isWelcome: true, media: [], previews: [], taggedUsers: [],
  } satisfies PickedTemplate,
  reply: null,
};

const ITEMS: PopoverItem[] = [
  welcome,
  reply(1, "plain hello"),
  reply(2, "vip promo", { title: "Promo", tags: ["VIP"] }),
  reply(3, "second step", { title: "S2", script_id: "Seq", script_step: 2, tags: ["VIP", "Late"] }),
  reply(4, "first step", { title: "S1", script_id: "Seq", script_step: 1 }),
  reply(5, "other run", { script_id: "Other", script_step: 1 }),
  reply(6, "fm line", { script_id: "FM12", script_step: 1 }),
  reply(7, "fm next", { script_id: "FM13", script_step: 1 }),
];
const SEQS = ["Other", "Seq"];
const texts = (rows: readonly PopoverItem[]) => rows.map((i) => i.pick.text);
const SOURCE = { owns: (id: string | null | undefined) => /^FM\d+$/.test(id ?? ""), searchPrefix: "fm" };

describe("scriptsPopoverReducer", () => {
  it.each<[string, Action[], Partial<PopoverState>]>([
    ["starts on Tag, All scripts, Expanded on, All slash tab", [], {
      tab: "tag", sel: { tag: ALL, sequence: null }, q: "", expanded: true, slashTab: "all",
    }],
    ["opening the pill", [{ type: "open", runningSequence: null }], { surface: "pill" }],
    ["managing clears pill search", [{ type: "q", q: "promo" }, { type: "manage" }],
      { surface: "manage", q: "" }],
    ["slash replaces the pill and resets it like close", [
      { type: "open", runningSequence: null }, { type: "tab", tab: "sequence" }, { type: "q", q: "promo" }, { type: "slash", active: true },
    ], { surface: "closed", tab: "tag", q: "" }],
    ["ending slash resets its tab to All", [{ type: "slashTab", tab: "sequence" }, { type: "slash", active: false }],
      { slashTab: "all" }],
    ["open with a running Sequence lands on it", [{ type: "open", runningSequence: "Seq" }],
      { tab: "sequence", sel: { tag: ALL, sequence: "Seq" } }],
    ["open with none keeps tab and selection", [
      { type: "tab", tab: "tag" }, { type: "select", kind: "tag", id: "VIP" }, { type: "open", runningSequence: null },
    ], { tab: "tag", sel: { tag: "VIP", sequence: null } }],
    ["tab keeps both selections", [
      { type: "select", kind: "tag", id: "VIP" }, { type: "select", kind: "sequence", id: "Seq" }, { type: "tab", tab: "sequence" },
    ], { tab: "sequence", sel: { tag: "VIP", sequence: "Seq" } }],
    ["select keeps the other tab's selection", [
      { type: "select", kind: "sequence", id: "Seq" }, { type: "select", kind: "tag", id: "Late" },
    ], { sel: { tag: "Late", sequence: "Seq" } }],
    ["close resets tab, selection, q and the slash tab to All; Expanded survives", [
      { type: "tab", tab: "sequence" }, { type: "select", kind: "sequence", id: "Seq" }, { type: "expanded" },
      { type: "q", q: "promo" }, { type: "slashTab", tab: "sequence" }, { type: "close" },
    ], { tab: "tag", sel: { tag: ALL, sequence: null }, q: "", expanded: false, slashTab: "all" }],
    ["expanded toggles", [{ type: "expanded" }, { type: "expanded" }], { expanded: true }],
  ])("%s", (_name, actions, want) => {
    expect(run(actions)).toMatchObject(want);
  });

  const history: Action = { type: "running", name: "History", fromHistory: true };
  const cursor: Action = { type: "running", name: "Cursor" };

  it.each<[string, Action[], string]>([
    ["upgrades history available at open", [{ type: "open", runningSequence: "History", fromHistory: true }, cursor], "Cursor"],
    ["upgrades late history", [{ type: "open", runningSequence: null }, history, cursor], "Cursor"],
    ["ignores subsequent history", [{ type: "open", runningSequence: null }, history, { ...history, name: "Other" }], "History"],
    ["lands on a cursor once", [{ type: "open", runningSequence: null }, history, cursor, { ...cursor, name: "Other" }], "Cursor"],
    ["respects a tab click", [{ type: "open", runningSequence: null }, history, { type: "tab", tab: "tag" }, cursor], "History"],
    ["respects a selection", [{ type: "open", runningSequence: null }, history, { type: "select", kind: "sequence", id: "Manual" }, cursor], "Manual"],
    ["respects a search", [{ type: "open", runningSequence: null }, history, { type: "q", q: "manual" }, cursor], "History"],
  ])("%s", (_name, actions, want) => {
    expect(run(actions).sel.sequence).toBe(want);
  });

  it("a close with nothing to clear keeps the same state object", () => {
    expect(scriptsPopoverReducer(INITIAL, { type: "close" })).toBe(INITIAL);
  });
});

describe("runningSequence", () => {
  it.each<[string, string | null, string | null, string | null, string | null]>([
    ["pinned before active", "Seq", "Other", null, "Seq"],
    ["active when nothing is pinned", null, "Other", null, "Other"],
    ["active when the pinned one is not listed", "Gone", "Other", null, "Other"],
    ["none when neither is listed", "Gone", "Lost", null, null],
    ["none when both are null", null, null, null, null],
    ["the local cursor beats the fan's last sent Sequence", null, "Other", "Seq", "Other"],
    ["the fan's last sent Sequence when there is no cursor", null, null, "Seq", "Seq"],
    ["the fan's last sent Sequence when the cursor is not listed", "Gone", "Lost", "Other", "Other"],
    ["none when the last sent Sequence is gone", null, null, "Gone", null],
  ])("%s", (_name, pinned, active, lastSent, want) => {
    expect(runningSequence(ITEMS, pinned, active, lastSent).name).toBe(want);
  });
});

const sentRow = (over: Partial<FanSentScript>): FanSentScript => ({
  id: 1, script_id: "Seq", script_step: 1, title: null, last_sent_at: "2026-12-04T12:00:00Z", sends: 1,
  price_cents: 0, bought: null, bought_cents: null, match: "link", ...over,
});
const NOW = Date.parse("2026-12-06T12:00:00Z");

describe("fanSentView", () => {
  it("is the shared empty view for no rows", () => {
    expect(fanSentView(undefined)).toBe(NO_FAN_SENT);
    expect(fanSentView([])).toBe(NO_FAN_SENT);
  });
  it("indexes by script id, collects Sequences", () => {
    const v = fanSentView([sentRow({ id: 9, script_id: null }), sentRow({ id: 4, script_id: "Other" }), sentRow({ id: 3 })]);
    expect([...v.byId.keys()]).toEqual([9, 4, 3]);
    expect([...v.sequences]).toEqual(["Other", "Seq"]);
  });
});

describe("sentBadge", () => {
  it.each<[string, Partial<FanSentScript>, string, "ok" | "dim"]>([
    ["bought shows the price", { bought: true, price_cents: 1500 }, "Bought $15", "ok"],
    ["bought keeps cents", { bought: true, price_cents: 1999 }, "Bought $19.99", "ok"],
    ["bought shows the bought send's price, not a later free resend's", { bought: true, price_cents: 0, bought_cents: 1500 },
      "Bought $15", "ok"],
    ["not bought never says so", { bought: false, price_cents: 1500 }, "Sent 2 d ago", "dim"],
    ["free step", { bought: null }, "Sent 2 d ago", "dim"],
    ["hours", { last_sent_at: "2026-12-06T09:00:00Z" }, "Sent 3 h ago", "dim"],
    ["minutes", { last_sent_at: "2026-12-06T11:55:00Z" }, "Sent 5 min ago", "dim"],
    ["seconds", { last_sent_at: "2026-12-06T11:59:40Z" }, "Sent 20s ago", "dim"],
    ["a clock ahead reads 0s ago", { last_sent_at: "2026-12-06T12:05:00Z" }, "Sent 0s ago", "dim"],
  ])("%s", (_name, over, text, tone) => {
    expect(sentBadge(sentRow(over), NOW, "onlyfans")).toMatchObject({ text, tone });
  });
  it.each<[number, string]>([[1, "once"], [3, "3 times"]])("title counts %i sends", (sends, times) => {
    expect(sentBadge(sentRow({ sends }), NOW, "onlyfans").title).toMatch(new RegExp(`^Sent to this fan ${times}, last \\S`));
  });
});

describe("markSentSequences", () => {
  const entries: PopoverEntries = {
    tag: [{ id: "VIP", name: "VIP", count: 1 }],
    sequence: [{ id: "Seq", name: "Seq", count: 2 }, { id: "Other", name: "Other", count: 1 }],
  };
  it("prefixes only Sequences sent to this fan", () => {
    const got = markSentSequences(entries, new Set(["Seq", "VIP"]));
    expect(got.sequence.map((e) => e.name)).toEqual(["✓ Seq", "Other"]);
    expect(got.tag).toBe(entries.tag);
  });
  it("keeps the same object when nothing was sent", () => {
    expect(markSentSequences(entries, new Set())).toBe(entries);
  });
});

describe("paneEntry", () => {
  it.each<[string, PopoverState, string | null]>([
    ["a listed tag", run([{ type: "select", kind: "tag", id: "VIP" }]), "VIP"],
    ["a stale tag reads as All scripts", run([{ type: "select", kind: "tag", id: "Gone" }]), ALL],
    ["Uncategorized", run([{ type: "select", kind: "tag", id: UNCATEGORIZED }]), UNCATEGORIZED],
    ["a listed Sequence", run([{ type: "open", runningSequence: "Seq" }]), "Seq"],
    ["a stale Sequence reads as the first one", run([{ type: "open", runningSequence: "Gone" }]), "Other"],
    ["no Sequence picked reads as the first one", run([{ type: "tab", tab: "sequence" }]), "Other"],
  ])("%s", (_name, state, want) => {
    expect(paneEntry(ITEMS, SEQS, state)).toBe(want);
  });

  it("is null on the Sequence tab when no Sequence is listed", () => {
    expect(paneEntry(ITEMS, [], run([{ type: "tab", tab: "sequence" }]))).toBeNull();
  });

  it("a stale selection is read, not stored", () => {
    const s = run([{ type: "select", kind: "tag", id: "Gone" }]);
    paneView(ITEMS, new Map(), s);
    expect(s.sel.tag).toBe("Gone");
  });
});

describe("paneRows", () => {
  const visible = sourceVisible(ITEMS, "", null, SOURCE);
  it.each<[string, Action[], string[]]>([
    ["All scripts: the welcome template first, then every Script", [],
      ["hi new fan", "plain hello", "vip promo", "second step", "first step", "other run"]],
    ["a tag: its Scripts only", [{ type: "select", kind: "tag", id: "VIP" }], ["vip promo", "second step"]],
    ["Uncategorized: Scripts with no tag, never the welcome template", [{ type: "select", kind: "tag", id: UNCATEGORIZED }],
      ["plain hello", "first step", "other run"]],
    ["a stale tag shows All scripts", [{ type: "select", kind: "tag", id: "Gone" }],
      ["hi new fan", "plain hello", "vip promo", "second step", "first step", "other run"]],
    ["a Sequence: its Scripts by stored step", [{ type: "open", runningSequence: "Seq" }], ["first step", "second step"]],
    ["a stale Sequence shows the first one", [{ type: "tab", tab: "sequence" }, { type: "select", kind: "sequence", id: "Gone" }],
      ["other run"]],
    ["q matches the title", [{ type: "q", q: "promo" }], ["vip promo"]],
    ["q matches the text, trimmed and any case", [{ type: "q", q: "  PLAIN " }], ["plain hello"]],
    ["q matches the Sequence name", [{ type: "q", q: "seq" }], ["second step", "first step"]],
    ["q filters within the open entry only", [{ type: "select", kind: "tag", id: "VIP" }, { type: "q", q: "step" }],
      ["second step"]],
  ])("%s", (_name, actions, want) => {
    const s = run(actions);
    expect(texts(paneRows(visible, paneEntry(visible, SEQS, s), s))).toEqual(want);
  });
});

describe("paneRows step labels", () => {
  const RUN: PopoverItem[] = [
    reply(10, "four", { script_id: "Run", script_step: 4 }),
    reply(11, "two b", { script_id: "Run", script_step: 2 }),
    reply(12, "one", { script_id: "Run", script_step: 1 }),
    reply(13, "two a", { script_id: "Run", script_step: 2 }),
    reply(14, "twelve", { script_id: "Run", script_step: 12 }),
    reply(16, "unnumbered", { script_id: "Run", script_step: null }),
    reply(17, "zero", { script_id: "Run", script_step: 0 }),
    reply(15, "elsewhere", { script_id: "Else", script_step: 1 }),
  ];
  const labels = (q = "") =>
    paneRows(RUN, "Run", run([{ type: "open", runningSequence: "Run" }, { type: "q", q }]))
      .map((r) => [r.pick.text, r.label]);

  it("zero-pads the stored steps, numbers Options in id order and keeps gaps", () => {
    expect(labels()).toEqual([
      ["zero", "00"], ["one", "01"], ["two b", "02.1"], ["two a", "02.2"], ["four", "04"], ["twelve", "12"], ["unnumbered", "–"],
    ]);
  });

  it("a search keeps each card's stored label", () => {
    expect(labels("two a")).toEqual([["two a", "02.2"]]);
  });

  it("Tag-tab cards carry no step label", () => {
    expect(paneRows(RUN, ALL, INITIAL).map((r) => r.label)).toEqual(RUN.map(() => undefined));
  });
});

describe("paneView", () => {
  const visible = sourceVisible(ITEMS, "", null, SOURCE);
  const meta = (name: string, position: number): SavedReplySequenceMeta =>
    ({ name, position, created_by: null, description: null, created_at: null, updated_at: null });
  const SEQ_FIRST = new Map([["Seq", meta("Seq", 0)], ["Other", meta("Other", 1)]]);
  it.each<[string, readonly PopoverItem[], ReadonlyMap<string, SavedReplySequenceMeta>, Action[], string | null, string | null, string[], string[]]>([
    ["Tag tab: All scripts and every Script", visible, new Map(), [], null, ALL, ["Other", "Seq"],
      ["hi new fan", "plain hello", "vip promo", "second step", "first step", "other run"]],
    ["a stale tag reads and lists as All scripts", visible, new Map(), [{ type: "select", kind: "tag", id: "Gone" }], null, ALL,
      ["Other", "Seq"], ["hi new fan", "plain hello", "vip promo", "second step", "first step", "other run"]],
    ["Sequence tab with no pick opens the first Sequence in name order", visible, new Map(), [{ type: "tab", tab: "sequence" }],
      null, "Other", ["Other", "Seq"], ["other run"]],
    ["Sequence tab with no pick follows the Custom order", visible, SEQ_FIRST, [{ type: "tab", tab: "sequence" }],
      null, "Seq", ["Seq", "Other"], ["first step", "second step"]],
    ["a slash query lists slash rows, never the pane", visible, SEQ_FIRST,
      [{ type: "select", kind: "tag", id: "VIP" }, { type: "slashTab", tab: "sequence" }], "", "VIP", ["Seq", "Other"],
      ["first step", "second step", "other run"]],
    ["an empty pool on the Sequence tab: no entries, no entry, no rows", [], SEQ_FIRST, [{ type: "tab", tab: "sequence" }],
      null, null, [], []],
  ])("%s", (_name, pool, metas, actions, slash, entry, sequences, rows) => {
    const view = paneView(pool, metas, run(actions), slash);
    expect(view.entry).toBe(entry);
    expect(view.entries.sequence.map((e) => e.id)).toEqual(sequences);
    expect(texts(view.rows)).toEqual(rows);
  });
});

describe("slashRows", () => {
  const visible = sourceVisible(ITEMS, "", null, SOURCE);
  const shown = (q: string, tab: SlashTab, items: readonly PopoverItem[] = visible) =>
    slashRows(items, SEQS, q, tab).map((r) => [r.sequence, r.label ?? null, r.pick.text]);

  it.each<[string, string, SlashTab, Array<[string | null, string | null, string]>]>([
    ['Script: "/" alone lists every Script, the welcome template first', "", "script", [
      [null, null, "hi new fan"], [null, null, "plain hello"], [null, null, "vip promo"], [null, null, "second step"],
      [null, null, "first step"], [null, null, "other run"],
    ]],
    ["Script: a keyword matches title, text and Sequence name", "step", "script",
      [[null, null, "second step"], [null, null, "first step"]]],
    ["Script: the welcome template leads a match", "e", "script", [
      [null, null, "hi new fan"], [null, null, "plain hello"], [null, null, "other run"], [null, null, "second step"],
      [null, null, "first step"],
    ]],
    ['Sequence: "/" alone lists every Sequence in order with its steps', "", "sequence",
      [["Other", "01", "other run"], ["Seq", "01", "first step"], ["Seq", "02", "second step"]]],
    ["Sequence: a matching name lists its whole run, trimmed and any case", " SEQ ", "sequence",
      [["Seq", "01", "first step"], ["Seq", "02", "second step"]]],
    ["Sequence: a Sequence name matches", "other", "sequence", [["Other", "01", "other run"]]],
    ["Sequence: a step's text alone matches no Sequence", "second", "sequence", []],
    ["Sequence: no match lists nothing", "promo", "sequence", []],
    ['All: "/" alone lists every Sequence with its steps, then the Scripts outside them, welcome first', "", "all", [
      ["Other", "01", "other run"], ["Seq", "01", "first step"], ["Seq", "02", "second step"],
      [null, null, "hi new fan"], [null, null, "plain hello"], [null, null, "vip promo"],
    ]],
    ["All: a Sequence name hit lists its run; its steps are not repeated as Scripts", "seq", "all",
      [["Seq", "01", "first step"], ["Seq", "02", "second step"]]],
    ["All: a Sequence name hit drops the Scripts' text and mid-word hits", "o", "all", [["Other", "01", "other run"]]],
    ["All: text-only hits fall back across both; a step outside a listed Sequence stays a Script", "step", "all",
      [[null, null, "second step"], [null, null, "first step"]]],
  ])("%s", (_name, q, tab, want) => {
    expect(shown(q, tab)).toEqual(want);
  });

  it("All: a Script name hit drops a Sequence's mid-word hit", () => {
    expect(shown("the", "all", [...visible, reply(8, "x", { title: "Them" })])).toEqual([[null, null, "x"]]);
  });

  it("the welcome template comes first wherever the list holds it", () => {
    const late = [...visible.slice(1), visible[0]];
    expect(shown("", "script", late)[0]).toEqual([null, null, "hi new fan"]);
    expect(shown("", "all", late).find(([seq]) => seq === null)).toEqual([null, null, "hi new fan"]);
  });

  it("finds one Sequence among thousands", () => {
    const many = Array.from({ length: 3000 }, (_, i) => reply(100 + i, `line ${i}`, { script_id: `s${i}x`, script_step: 1 }));
    const rows = slashRows(many, many.map((i) => i.pick.scriptId!), "s2999x", "sequence");
    expect(rows.map((r) => [r.sequence, r.label, r.pick.text])).toEqual([["s2999x", "01", "line 2999"]]);
  });

  it("lists only what the source-script filter let through", () => {
    expect(shown("fm", "all", visible)).toEqual([]);
    expect(shown("fm", "script", sourceVisible(ITEMS, "fm", null, SOURCE)).map(([, , t]) => t)).toEqual(["fm line", "fm next"]);
  });
});

describe("search ranking", () => {
  const LIB = [
    reply(11, "see the pics", { title: "Gym" }),
    reply(12, "happy day", { title: "Birthday" }),
    reply(13, "so kind", { title: "Tip thank-you" }),
    reply(14, "x", { title: "Thanks" }),
  ];
  const ranked = ["Thanks", "Tip thank-you"];
  const titles = (rows: readonly PopoverItem[]) => rows.map((i) => i.pick.title);

  it.each<[string, string, string[]]>([
    ["name prefix, then name word start; mid-word and text dropped", "th", ranked],
    ["no name word start: name mid-word, then text", "ha", ["Tip thank-you", "Thanks", "Birthday"]],
  ])("paneRows: %s", (_n, q, want) => {
    expect(titles(paneRows(LIB, ALL, run([{ type: "q", q }])))).toEqual(want);
  });

  it("slashRows: same cut, the welcome template still first", () => {
    const rows = slashRows([...LIB, { ...welcome, pick: { ...welcome.pick, text: "hi there" } }], [], "TH", "script");
    expect(rows.map((r) => r.pick.title ?? r.pick.text)).toEqual(["hi there", ...ranked]);
  });
});

describe("slashSheet", () => {
  it.each<[string, number, { top: number; height: number }, { top: number; maxHeight: number }]>([
    ["ends at the Composer's top, at most 80% of the visible height", 735, { top: 0, height: 844 }, { top: 735, maxHeight: 675.2 }],
    ["a Composer high on screen caps the height at the space above it", 300, { top: 0, height: 844 }, { top: 300, maxHeight: 300 }],
    ["a Composer below the visible area: ends at the visible bottom", 900, { top: 200, height: 400 }, { top: 600, maxHeight: 320 }],
    ["a soft keyboard shifts the visible area: measured from its top", 500, { top: 200, height: 400 }, { top: 500, maxHeight: 300 }],
    ["a Composer above the visible area: the plain bottom sheet, never zero height", 100, { top: 200, height: 400 },
      { top: 600, maxHeight: 320 }],
    ["an unmeasured Composer (top 0): the plain bottom sheet", 0, { top: 0, height: 844 }, { top: 844, maxHeight: 675.2 }],
  ])("%s", (_name, composerTop, view, want) => {
    expect(slashSheet(composerTop, view)).toEqual(want);
  });
});

describe("cardName", () => {
  const long = "x".repeat(90);
  it.each<[string, Partial<SavedReply>, string, string]>([
    ["the title", { title: "Opener" }, "hey there", "Opener"],
    ["a blank title falls back to the text's first line", { title: "  " }, "  hey there \nsecond line", "hey there"],
    ["no title falls back to the text", {}, "hey there", "hey there"],
    ["a long lead is cut at 80 characters", {}, long, `${"x".repeat(79)}…`],
  ])("%s", (_name, over, text, want) => {
    expect(cardName(reply(1, text, over).pick)).toBe(want);
  });
});

describe("sourceVisible", () => {
  it.each<[string, string, string | null, string[]]>([
    ["source Scripts hidden by default", "", null, []],
    ["the pinned one is listed", "", "FM12", ["fm line"]],
    ["a search with the source prefix lists them all", "fm1", null, ["fm line", "fm next"]],
    ["the prefix is matched trimmed and in any case", " FM", null, ["fm line", "fm next"]],
    ["a search without the prefix keeps them hidden", "line", null, []],
  ])("%s", (_name, q, pinned, want) => {
    const shown = sourceVisible(ITEMS, q, pinned, SOURCE);
    expect(texts(shown.filter((i) => SOURCE.owns(i.pick.scriptId)))).toEqual(want);
    expect(shown.filter((i) => !SOURCE.owns(i.pick.scriptId))).toHaveLength(6);
  });

  it("with no source plugin every Script is listed", () => {
    expect(sourceVisible(ITEMS, "", null, null)).toBe(ITEMS);
  });
});

describe("sequencesOnly", () => {
  it.each<[string, PopoverState, boolean, string]>([
    ["flag on: Tag tab reads as Sequence", INITIAL, true, "sequence"],
    ["flag off: Tag tab stays", INITIAL, false, "tag"],
    ["flag on: Sequence stays", { ...INITIAL, tab: "sequence" }, true, "sequence"],
  ])("%s", (_, s, on, want) => expect(sequencesOnly(s, on).tab).toBe(want));
  it("keeps the same object when nothing changes", () => expect(sequencesOnly(INITIAL, false)).toBe(INITIAL));
});

describe("clampPreviewCoords", () => {
  const size = { width: 480, height: 220 };
  it.each<[string, { top: number; left: number; right: number; bottom: number }, { width: number; height: number }, { top: number; left: number; width: number } | null]>([
    ["right of the card when it fits", { top: 100, left: 100, right: 400, bottom: 160 }, { width: 1200, height: 800 }, { top: 100, left: 408, width: 480 }],
    ["left of the card when right overflows", { top: 100, left: 600, right: 1000, bottom: 160 }, { width: 1200, height: 800 }, { top: 100, left: 112, width: 480 }],
    ["narrow on the right when full width overflows both sides but right has >= 320 px", { top: 100, left: 277, right: 1127, bottom: 160 }, { width: 1536, height: 864 }, { top: 100, left: 1135, width: 393 }],
    ["narrow on the left when left has more room and >= 320 px", { top: 100, left: 387, right: 1237, bottom: 160 }, { width: 1366, height: 768 }, { top: 100, left: 8, width: 371 }],
    ["top stays clamped inside the viewport", { top: 750, left: 100, right: 400, bottom: 790 }, { width: 1200, height: 800 }, { top: 572, left: 408, width: 480 }],
    ["null when neither side has 320 px (200..700 in 800)", { top: 750, left: 200, right: 700, bottom: 790 }, { width: 800, height: 800 }, null],
    ["null on 1280 Tag card", { top: 100, left: 257, right: 1107, bottom: 160 }, { width: 1280, height: 720 }, null],
    ["null on 1366 Tag card", { top: 100, left: 257, right: 1107, bottom: 160 }, { width: 1366, height: 768 }, null],
    ["null on 1440 Tag card", { top: 100, left: 257, right: 1107, bottom: 160 }, { width: 1440, height: 900 }, null],
  ])("%s", (_, anchor, viewport, want) => expect(clampPreviewCoords(anchor, size, viewport)).toEqual(want));

  it.each<[string, { top: number; left: number; right: number; bottom: number }, { width: number; height: number }]>([
    ["800 tight", { top: 100, left: 200, right: 700, bottom: 160 }, { width: 800, height: 800 }],
    ["1280 Tag card", { top: 100, left: 257, right: 1107, bottom: 160 }, { width: 1280, height: 720 }],
    ["1366 Tag card", { top: 100, left: 257, right: 1107, bottom: 160 }, { width: 1366, height: 768 }],
    ["1440 Tag card", { top: 100, left: 257, right: 1107, bottom: 160 }, { width: 1440, height: 900 }],
    ["1440 Sequence card", { top: 100, left: 273, right: 1091, bottom: 160 }, { width: 1440, height: 900 }],
    ["1536 Tag card", { top: 100, left: 277, right: 1127, bottom: 160 }, { width: 1536, height: 864 }],
    ["1920 Tag card", { top: 100, left: 661, right: 1511, bottom: 160 }, { width: 1920, height: 1080 }],
    ["left narrow boundary 320", { top: 100, left: 336, right: 1000, bottom: 160 }, { width: 1100, height: 800 }],
    ["left narrow boundary 319", { top: 100, left: 335, right: 1000, bottom: 160 }, { width: 1100, height: 800 }],
    ["right narrow boundary 320", { top: 100, left: 100, right: 764, bottom: 160 }, { width: 1100, height: 800 }],
    ["right narrow boundary 319", { top: 100, left: 100, right: 765, bottom: 160 }, { width: 1100, height: 800 }],
  ])("never overlaps the anchor (%s)", (_, anchor, viewport) => {
    const got = clampPreviewCoords(anchor, size, viewport);
    if (got === null) return;
    const rightOfAnchor = got.left >= anchor.right + 8;
    const leftOfAnchor = got.left + got.width <= anchor.left - 8;
    expect(rightOfAnchor || leftOfAnchor).toBe(true);
    expect(got.left).toBeGreaterThanOrEqual(8);
    expect(got.left + got.width).toBeLessThanOrEqual(viewport.width - 8);
  });
});

describe("overlayReducer", () => {
  const row = { pick: fromLocal({
    id: 1, account_id: "acc", title: null, text: "hi", price: 0, locked_text: false, media: [], script_id: null, script_step: null,
  }), reply: null, sequence: null };
  const anchor = { top: 0, left: 0, right: 10, bottom: 10 };
  const media = [{ id: 7, type: "photo" }, { id: 8, type: "video" }];
  const runO = (actions: OverlayAction[]) => actions.reduce(overlayReducer, OVERLAY_INIT);
  it.each<[string, OverlayAction[], OverlayState]>([
    ["hover shows the preview", [{ type: "hover", row, anchor }], { hover: { row, anchor }, lightbox: null }],
    ["hideHover clears it", [{ type: "hover", row, anchor }, { type: "hideHover" }], OVERLAY_INIT],
    ["opening the lightbox drops the hover", [{ type: "hover", row, anchor }, { type: "openLightbox", media, index: 1 }],
      { hover: null, lightbox: { media, index: 1 } }],
    ["hover is ignored while the lightbox is open", [{ type: "openLightbox", media, index: 0 }, { type: "hover", row, anchor }],
      { hover: null, lightbox: { media, index: 0 } }],
    ["setLightboxIndex moves within the lightbox", [{ type: "openLightbox", media, index: 0 }, { type: "setLightboxIndex", index: 1 }],
      { hover: null, lightbox: { media, index: 1 } }],
    ["setLightboxIndex without a lightbox is a no-op", [{ type: "setLightboxIndex", index: 1 }], OVERLAY_INIT],
    ["closeLightbox clears it", [{ type: "openLightbox", media, index: 0 }, { type: "closeLightbox" }], OVERLAY_INIT],
  ])("%s", (_, actions, want) => expect(runO(actions)).toEqual(want));
  it.each<[string, OverlayAction]>([
    ["hideHover", { type: "hideHover" }],
    ["closeLightbox", { type: "closeLightbox" }],
    ["setLightboxIndex", { type: "setLightboxIndex", index: 2 }],
  ])("%s on an empty overlay keeps the same object", (_, a) => expect(overlayReducer(OVERLAY_INIT, a)).toBe(OVERLAY_INIT));
});

describe("OVERLAY_Z", () => {
  const z = (cls: string) => Number(/^z-\[(\d+)\]$/.exec(cls)?.[1]);
  it.each([["preview", OVERLAY_Z.preview], ["lightbox", OVERLAY_Z.lightbox]] as const)(
    "%s stacks above the picker panel that hosts the popover", (_, cls) => expect(z(cls)).toBeGreaterThan(z(OVERLAY_Z.panel)),
  );
  it("lightbox stacks above the hover preview", () => expect(z(OVERLAY_Z.lightbox)).toBeGreaterThan(z(OVERLAY_Z.preview)));
});
