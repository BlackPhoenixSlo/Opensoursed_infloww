import { describe, expect, it } from "vitest";

import type { PickedTemplate } from "@/components/chat/TemplatePicker";
import {
  buildMassBody, canSaveMassSettings, confirmPrompt, extractMassSettings, fieldAction, gifNote, gifOnlyForm,
  initMassForm, MASS_ALREADY_SENT, MASS_ONE_GIF_ALL_MODELS, MASS_SAVE_ONE_CREATOR, massMessageReducer, validateMass,
  type MassAction, type MassCtx, type MassForm, type MassPreset, type MassResolved,
} from "@/components/compose/massMessageReducer";
import type { TaggedCreatorChoice, VaultMedia } from "@/lib/relay";
import { TEXT_TOO_LONG } from "@/lib/ofRichText";
import { PLAIN_MODE } from "@/lib/ofRichMode";
import { PRICE_NOTE } from "@/lib/sendGuards";
import { RECENT_SENT_BLANK } from "@/components/compose/massSendGate";
import { SENSITIVE_BLOCK_MESSAGE } from "@/lib/sensitiveWords";
import { LISTS_FAILED, LISTS_LOADING } from "@/components/audience/fanLists";
import { SETTINGS_FAILED, SETTINGS_LOADING } from "@/components/compose/useMassComposerSettings";

const run = (s: MassForm, ...actions: MassAction[]) => actions.reduce(massMessageReducer, s);
const sorted = <T,>(set: ReadonlySet<T>) => [...set].sort();
const media = (id: number, extra: Partial<VaultMedia> = {}) => ({ id, type: "photo", ...extra }) as VaultMedia;
const tag = (id: number): TaggedCreatorChoice => ({ id, name: `c${id}`, username: "", avatar: null });
const gif = (id: string) => ({ id, thumbUrl: "", fullUrl: "" });
const ctx = (over: Partial<MassCtx> = {}): MassCtx => ({ broadcastCount: 2, sensitive: false, sendNow: true, schedule: true, lists: "ready", ...over });
const form = (over: Partial<MassForm> = {}): MassForm => ({ ...initMassForm("acc1"), text: "hi", ...over });
const tpl = (over: Partial<PickedTemplate> = {}): PickedTemplate => ({
  source: "local", text: "t", displayText: "t", mediaCount: 0, price: 0, lockedText: false,
  isWelcome: false, media: [], previews: [], taggedUsers: [], ...over,
});
const audience = (s: MassForm) => ({
  includes: sorted(s.includes), excludes: sorted(s.excludes), smartInclude: sorted(s.smartInclude),
  smartExclude: sorted(s.smartExclude), seededFor: s.seededFor,
});
const ok = (accountId: string) => ({ accountId, ok: true });
const bad = (accountId: string) => ({ accountId, ok: false, error: "500" });
const DEFAULT_AUDIENCE = {
  includes: ["fans", "following"], excludes: [], smartInclude: [], smartExclude: [], seededFor: null,
};

describe("initMassForm", () => {
  it("a fresh compose defaults to fans + following, Online fans off, no filters, the opener's account", () => {
    const f = initMassForm("acc1");
    expect(audience(f)).toEqual(DEFAULT_AUDIENCE);
    expect(f.onlineOnly).toBe(false);
    expect([f.minTotalSpent, f.minTipped, f.subscribedOverMonths, f.expiredOverDays]).toEqual(["", "", "", ""]);
    expect(f.accountId).toBe("acc1");
    expect(initMassForm().accountId).toBeNull();
  });
  it.each<[string, string | null, MassPreset | undefined, Partial<MassForm>]>([
    ["no preset", "acc1", undefined, { onlineOnly: false, allModels: false, accountId: "acc1" }],
    ["empty preset", "acc1", {}, { onlineOnly: false, allModels: false, accountId: "acc1" }],
    ["Online fans entry ticks Online fans", "acc1", { onlineOnly: true }, { onlineOnly: true, allModels: false, accountId: "acc1" }],
    ["Mass all creators entry fans out", "acc1", { allModels: true }, { onlineOnly: false, allModels: true, accountId: null }],
    ["both", null, { allModels: true, onlineOnly: true }, { onlineOnly: true, allModels: true, accountId: null }],
  ])("preset: %s", (_, id, preset, want) => {
    expect(initMassForm(id, "onlyfans", null, preset)).toMatchObject(want);
  });
  it("an all-models preset equals switching all models on after opening", () => {
    expect(initMassForm("acc1", "onlyfans", null, { allModels: true }))
      .toEqual(massMessageReducer(initMassForm("acc1"), { type: "setAllModels", on: true }));
  });
});

describe("massMessageReducer — the composer's Platform", () => {
  const RICH = "<p><strong>hi</strong> there</p>";
  const TOOLBAR = { toolbar: true, rich: true };
  it("a blank form is on OnlyFans unless the opener's Platform says otherwise", () => {
    expect(initMassForm().platform).toBe("onlyfans");
    expect(initMassForm("fs1", "fansly").platform).toBe("fansly");
  });

  it.each<[string, Partial<MassForm>, MassAction, Partial<MassForm>]>([
    ["same-Platform pick keeps the rich text", { platform: "onlyfans", text: RICH, mode: TOOLBAR },
      { type: "setAccount", id: "acc2", platform: "onlyfans" }, { platform: "onlyfans", text: RICH, mode: TOOLBAR }],
    ["a pick with no known Platform keeps it", { platform: "onlyfans", text: RICH, mode: TOOLBAR },
      { type: "setAccount", id: "ofX" }, { platform: "onlyfans", text: RICH, mode: TOOLBAR }],
    ["cross-Platform pick gives plain text", { platform: "onlyfans", text: RICH, mode: TOOLBAR },
      { type: "setAccount", id: "fs1", platform: "fansly" }, { platform: "fansly", text: "hi there", mode: PLAIN_MODE }],
    ["cross-Platform first pick (null → A) gives plain text", { accountId: null, platform: "onlyfans", text: RICH, mode: TOOLBAR },
      { type: "setAccount", id: "fs1", platform: "fansly" }, { accountId: "fs1", platform: "fansly", text: "hi there", mode: PLAIN_MODE }],
    ["cross-Platform pick leaves plain text as typed", { platform: "fansly", text: "a <b> c" },
      { type: "setAccount", id: "acc2", platform: "onlyfans" }, { platform: "onlyfans", text: "a <b> c", mode: PLAIN_MODE }],
  ])("%s", (_n, over, action, want) => {
    expect(massMessageReducer(form(over), action)).toMatchObject(want);
  });

  it.each<[string, Partial<MassForm>, MassAction, string[]]>([
    ["a non-OF launch drops the hidden All fans/Following excludes",
      { platform: "onlyfans", excludes: new Set(["fans", "following", "9"]) },
      { type: "launchPlatform", platform: "fansly" }, ["9"]],
    ["an OF launch keeps them", { platform: "fanvue", excludes: new Set(["fans", "9"]) },
      { type: "launchPlatform", platform: "onlyfans" }, ["9", "fans"]],
  ])("%s", (_n, over, action, want) => {
    expect(sorted(massMessageReducer(form(over), action).excludes)).toEqual(want);
  });

  it("a cross-Platform switch is also the account reset, in the same step", () => {
    const s = run(form({ text: RICH, attached: [media(1)], previewCount: 1, taggedCreators: [tag(1)] }),
      { type: "toggleInclude", id: "L" }, { type: "toggleSmartInclude", id: 1 });
    const next = massMessageReducer(s, { type: "setAccount", id: "fs1", platform: "fansly" });
    expect(audience(next)).toEqual(DEFAULT_AUDIENCE);
    expect(next).toMatchObject({ accountId: "fs1", platform: "fansly", text: "hi there", attached: [], previewCount: 0, taggedCreators: [] });
  });

  it("a locked form refuses the switch", () => {
    const s = form({ text: RICH, results: [ok("acc1")] });
    expect(massMessageReducer(s, { type: "setAccount", id: "fs1", platform: "fansly" })).toBe(s);
  });

  it("all-models keeps the Platform", () => {
    expect(run(form({ platform: "fansly" }), { type: "setAllModels", on: true }, { type: "setAllModels", on: false }).platform)
      .toBe("fansly");
  });
});

describe("massMessageReducer — audience", () => {
  it.each<[string, MassAction[], string[], string[]]>([
    ["include a list", [{ type: "toggleInclude", id: "L" }], ["L", "fans", "following"], []],
    ["exclude a list", [{ type: "toggleExclude", id: "L" }], ["fans", "following"], ["L"]],
    ["include then exclude moves it", [{ type: "toggleInclude", id: "L" }, { type: "toggleExclude", id: "L" }],
      ["fans", "following"], ["L"]],
    ["exclude then include moves it back", [{ type: "toggleExclude", id: "L" }, { type: "toggleInclude", id: "L" }],
      ["L", "fans", "following"], []],
    ["toggle twice is off", [{ type: "toggleExclude", id: "L" }, { type: "toggleExclude", id: "L" }],
      ["fans", "following"], []],
    ["system chip include → off", [{ type: "toggleInclude", id: "fans" }], ["following"], []],
  ])("%s (include/exclude never share an id)", (_n, actions, inc, exc) => {
    const s = run(form(), ...actions);
    expect(sorted(s.includes)).toEqual(inc);
    expect(sorted(s.excludes)).toEqual(exc);
    expect([...s.includes].filter((id) => s.excludes.has(id))).toEqual([]);
  });

  it.each<[string, MassAction[], number[], number[]]>([
    ["include a Smart List", [{ type: "toggleSmartInclude", id: 1 }], [1], []],
    ["exclude a Smart List", [{ type: "toggleSmartExclude", id: 1 }], [], [1]],
    ["include then exclude moves it", [{ type: "toggleSmartInclude", id: 1 }, { type: "toggleSmartExclude", id: 1 }], [], [1]],
    ["exclude then include moves it back", [{ type: "toggleSmartExclude", id: 1 }, { type: "toggleSmartInclude", id: 1 }], [1], []],
    ["toggle twice is off", [{ type: "toggleSmartInclude", id: 1 }, { type: "toggleSmartInclude", id: 1 }], [], []],
  ])("Smart Lists: %s (include/exclude never share an id)", (_n, actions, inc, exc) => {
    const s = run(form(), ...actions);
    expect([sorted(s.smartInclude), sorted(s.smartExclude)]).toEqual([inc, exc]);
  });

  const picked = (over: Partial<MassForm> = {}) => run(form(over),
    { type: "toggleInclude", id: "L" }, { type: "toggleExclude", id: "X" },
    { type: "toggleSmartInclude", id: 1 }, { type: "toggleSmartExclude", id: 2 },
    { type: "seedExclude", accountId: over.accountId ?? "acc1", listId: "M" });
  it.each<[string, () => MassForm, MassAction]>([
    ["account A → B", () => picked(), { type: "setAccount", id: "acc2" }],
    ["all-models on", () => picked(), { type: "setAllModels", on: true }],
    ["all-models off", () => ({ ...picked(), allModels: true, accountId: null }), { type: "setAllModels", on: false }],
  ])("%s resets the whole audience in that one step", (_n, before, action) => {
    const s = before();
    expect(audience(s)).not.toEqual(DEFAULT_AUDIENCE);
    expect(audience(massMessageReducer(s, action))).toEqual(DEFAULT_AUDIENCE);
  });

  it("CHANGED: the first pick (null → A) is no switch: the audience and media stay", () => {
    const s = run(form({ accountId: null, attached: [media(1)], previewCount: 1, taggedCreators: [tag(1)] }),
      { type: "toggleInclude", id: "L" }, { type: "toggleExclude", id: "X" }, { type: "toggleSmartInclude", id: 1 });
    const next = massMessageReducer(s, { type: "setAccount", id: "acc1" });
    expect(next.accountId).toBe("acc1");
    expect(audience(next)).toEqual(audience(s));
    expect(next).toMatchObject({ attached: [media(1)], previewCount: 1, taggedCreators: [tag(1)] });
  });

  it("all-models off → the picker's null → A seed: still the default audience, re-armed seed", () => {
    const s = run(picked(), { type: "setAllModels", on: true }, { type: "setAllModels", on: false },
      { type: "setAccount", id: "acc1" });
    expect(audience(s)).toEqual(DEFAULT_AUDIENCE);
    expect(run(s, { type: "seedExclude", accountId: "acc1", listId: "M" }).excludes).toEqual(new Set(["M"]));
  });

  it("re-asserting a scope is not a second reset (same reference back)", () => {
    const s = picked();
    expect(massMessageReducer(s, { type: "setAccount", id: "acc1" })).toBe(s);
    const on = run(s, { type: "setAllModels", on: true }, { type: "toggleInclude", id: "fans" });
    expect(massMessageReducer(on, { type: "setAllModels", on: true })).toBe(on);
    expect(massMessageReducer(on, { type: "setAccount", id: null })).toBe(on);
  });

  const scoped = { attached: [media(1)], previewCount: 1, taggedCreators: [tag(1)], price: "20", lockedText: true };
  it.each<[string, MassAction, Partial<MassForm>]>([
    ["account A → B drops A's media, previews and tags; keeps price and lock", { type: "setAccount", id: "acc2" },
      { accountId: "acc2", attached: [], previewCount: 0, taggedCreators: [], price: "20", lockedText: true }],
    ["all-models on drops those plus the account, price and lock", { type: "setAllModels", on: true },
      { allModels: true, accountId: null, attached: [], previewCount: 0, taggedCreators: [], price: "", lockedText: false }],
  ])("%s", (_n, action, want) => {
    expect(massMessageReducer(form(scoped), action)).toMatchObject(want);
  });

  it("MASSDMEXCLUDE seeds once per account; an untick sticks; an audience reset re-arms it", () => {
    let s = massMessageReducer(form(), { type: "seedExclude", accountId: "acc1", listId: "M" });
    expect([...s.excludes]).toEqual(["M"]);
    s = run(s, { type: "toggleExclude", id: "M" }, { type: "seedExclude", accountId: "acc1", listId: "M" });
    expect(s.excludes.size).toBe(0);
    s = run(s, { type: "setAllModels", on: true }, { type: "setAllModels", on: false },
      { type: "setAccount", id: "acc1" }, { type: "seedExclude", accountId: "acc1", listId: "M" });
    expect([...s.excludes]).toEqual(["M"]);
  });

  it.each<[string, Partial<MassForm>, string]>([
    ["all-models mode", { allModels: true, accountId: null }, "acc1"],
    ["a stale account", {}, "acc2"],
    ["an account already seeded", { seededFor: "acc1" }, "acc1"],
  ])("MASSDMEXCLUDE is not seeded in %s", (_n, over, aid) => {
    const s = form(over);
    expect(massMessageReducer(s, { type: "seedExclude", accountId: aid, listId: "M" })).toBe(s);
  });

  it("MASSDMEXCLUDE never lands on a list the operator included", () => {
    const s = run(form(), { type: "toggleInclude", id: "M" }, { type: "seedExclude", accountId: "acc1", listId: "M" });
    expect(s.includes.has("M")).toBe(true);
    expect(s.excludes.has("M")).toBe(false);
  });
});

describe("massMessageReducer — text, template, gifs, fan-out", () => {
  it("appendText appends to the text as it is now", () => {
    expect(run(form({ text: "a" }), { type: "appendText", v: "😀" }, { type: "appendText", v: "!" }).text).toBe("a😀!");
  });
  it("a non-GIF template keeps picked GIFs; a GIF template replaces them with its GIF", () => {
    const s = form({ pickedGifs: [gif("old")] });
    expect(massMessageReducer(s, { type: "pickTemplate", t: tpl(), rich: false }).pickedGifs).toEqual([gif("old")]);
    expect(massMessageReducer(s, { type: "pickTemplate", t: tpl({ gifId: "g" }), rich: false }).pickedGifs.map((g) => g.id)).toEqual(["g"]);
  });
  it("addGif dedupes by id and closes the picker; removeGif drops one", () => {
    const s = run(form({ gifPickerOpen: true }), { type: "addGif", gif: gif("g") }, fieldAction("gifPickerOpen", true),
      { type: "addGif", gif: gif("g") });
    expect([s.pickedGifs.length, s.gifPickerOpen]).toEqual([1, false]);
    expect(massMessageReducer(s, { type: "removeGif", id: "g" }).pickedGifs).toEqual([]);
  });
  it("progress is {done,total}; results clear it and merge by account (a retry's round)", () => {
    let s = run(form(), { type: "progress", done: 0, total: 2 });
    expect(s.progress).toEqual({ done: 0, total: 2 });
    s = run(s, { type: "results", v: [ok("a"), bad("b")] }, { type: "results", v: [ok("b")] });
    expect([s.progress, s.results]).toEqual([null, [ok("a"), ok("b")]]);
  });
  it.each<[string, MassAction]>([
    ["all-models on", { type: "setAllModels", on: true }],
    ["all-models off", { type: "setAllModels", on: false }],
  ])("BUG: %s clears the fan-out results (were: shown after leaving all-models)", (_n, a) => {
    const s = form({ allModels: a.type === "setAllModels" && !a.on, accountId: null, results: [bad("a")] });
    expect(massMessageReducer(s, a).results).toBeNull();
  });
  it("gifSendsFailed spends the form: the failures are kept and validateMass refuses it", () => {
    const s = run(form({ pickedGifs: [gif("g1"), gif("g2")] }), { type: "progress", done: 0, total: 1 },
      { type: "gifSendsFailed", failed: [{ id: "g2", error: "boom" }] });
    expect([s.gifFailures, s.progress]).toEqual([[{ id: "g2", error: "boom" }], null]);
    expect(validateMass(s, ctx())).toBe(MASS_ALREADY_SENT);
  });
  const partial = form({ allModels: true, accountId: null, results: [ok("a"), bad("b")] });
  it.each<[string, MassAction]>([
    ["text", fieldAction("text", "edited")],
    ["emoji", { type: "appendText", v: "!" }],
    ["schedule", fieldAction("schedule", "2030-01-01T10:00")],
    ["funnel", fieldAction("funnelId", 4)],
    ["online field", fieldAction("unreadLimit", "5")],
    ["system audience", { type: "toggleInclude", id: "fans" }],
    ["list include", { type: "toggleInclude", id: "L" }],
    ["GIF", { type: "addGif", gif: gif("g") }],
    ["template", { type: "pickTemplate", t: tpl({ text: "other" }), rich: false }],
    ["all-models off", { type: "setAllModels", on: false }],
  ])("BUG: a partial fan-out locks the content: %s is refused", (_n, a) => {
    expect(massMessageReducer(partial, a)).toBe(partial);
  });
  it.each<[string, MassAction[], Partial<MassForm>]>([
    ["the retry's lifecycle still runs", [{ type: "progress", done: 0, total: 1 }, { type: "results", v: [ok("b")] }],
      { results: [ok("a"), ok("b")], progress: null, text: "hi" }],
    ["Start over unlocks: results cleared, then an edit lands", [{ type: "discardResults" }, fieldAction("text", "edited")],
      { results: null, text: "edited" }],
  ])("%s", (_n, actions, want) => {
    expect(run(partial, ...actions)).toMatchObject(want);
  });
  const inFlight = form({ allModels: true, accountId: null, progress: { done: 0, total: 2 } });
  it.each<[string, MassAction]>([
    ["text", fieldAction("text", "edited")],
    ["list include", { type: "toggleInclude", id: "L" }],
    ["template", { type: "pickTemplate", t: tpl({ text: "other" }), rich: false }],
    ["all-models off", { type: "setAllModels", on: false }],
  ])("BUG: a round in flight locks the content: %s is refused", (_n, a) => {
    expect(massMessageReducer(inFlight, a)).toBe(inFlight);
  });
  it("BUG: Start over is refused while a retry is in flight (its successes would be forgotten)", () => {
    const retrying = { ...partial, progress: { done: 0, total: 1 } };
    expect(massMessageReducer(retrying, { type: "discardResults" })).toBe(retrying);
    expect(run(retrying, { type: "discardResults" }, { type: "results", v: [ok("b")] }).results)
      .toEqual([ok("a"), ok("b")]);
  });
  it("every model failed: nothing went out, so no lock", () => {
    const s = form({ allModels: true, accountId: null, results: [bad("a")] });
    expect(massMessageReducer(s, fieldAction("text", "edited")).text).toBe("edited");
  });
  it("a field write of the same value is a no-op", () => {
    const s = form();
    expect(massMessageReducer(s, fieldAction("text", "hi"))).toBe(s);
  });
});

describe("validateMass — the one check (button and mutation)", () => {
  const smart = "Pick at least one audience list or Smart List to include";
  const lists = "Pick at least one audience list to include";
  it.each<[string, Partial<MassForm>, Partial<MassCtx>, string | null]>([
    ["a ready form", {}, {}, null],
    ["lists still loading first", { text: "" }, { lists: "loading", sensitive: true }, LISTS_LOADING],
    ["lists failed first", { text: "" }, { lists: "failed", sensitive: true }, LISTS_FAILED],
    ["a spent form (broadcast landed, a GIF send failed) first", { gifFailures: [], text: "" }, { sensitive: true }, MASS_ALREADY_SENT],
    ["sensitive word first", { text: "" }, { sensitive: true }, SENSITIVE_BLOCK_MESSAGE],
    ["no account", { accountId: null }, { broadcastCount: 0 }, "Pick an account"],
    ["an account that may not send (a forced Fansly id)", {}, { broadcastCount: 0 }, "Pick an account"],
    ["all-models with no model included", { allModels: true, accountId: null }, { broadcastCount: 0 }, "No models picked for broadcast"],
    ["BUG: the last failed model excluded after a round (was: No active models)",
      { allModels: true, accountId: null, results: [ok("a"), bad("b")] }, { broadcastCount: 0 },
      "Nothing to retry: every failed model is excluded"],
    ["all-models needs no account", { allModels: true, accountId: null }, {}, null],
    ["nothing to send", { text: "  " }, {}, "Add text, media, or a GIF"],
    ["media alone is enough", { text: "", attached: [media(1)] }, {}, null],
    ["a fresh-upload claim counts", { text: "", attached: [media(0, { _claim: { p: 1 } })] }, {}, null],
    ["BUG: all-models ignores media and says so (media can't be added there)", { allModels: true, accountId: null, text: "", attached: [media(1)] }, {}, "Add text or a GIF"],
    ["a GIF alone is enough", { text: "", pickedGifs: [gif("g")] }, {}, null],
    ["one account: extra GIFs go as their own sends", { pickedGifs: [gif("g1"), gif("g2")] }, {}, null],
    ["all-models: one GIF rides the broadcast", { allModels: true, accountId: null, pickedGifs: [gif("g1")] }, {}, null],
    ["BUG: all-models refuses a 2nd GIF (was: sent the first only, the rest dropped silently)",
      { allModels: true, accountId: null, pickedGifs: [gif("g1"), gif("g2")] }, {}, MASS_ONE_GIF_ALL_MODELS],
    ["no audience", { includes: new Set() }, {}, smart],
    ["an include Smart List is an audience", { includes: new Set(), smartInclude: new Set([1]) }, {}, null],
    ["…an exclude one is not", { includes: new Set(), smartExclude: new Set([1]) }, {}, smart],
    ["…not in all-models", { allModels: true, accountId: null, includes: new Set(), smartInclude: new Set([1]) }, {}, lists],
    ["price under the minimum", { price: "1" }, {}, PRICE_NOTE],
    ["all-models forces free (a typed price is moot)", { allModels: true, accountId: null, price: "1" }, {}, null],
    ["invalid price", { price: "abc" }, {}, "Invalid price"],
    ["invalid schedule", { schedule: "not a date" }, {}, "Invalid schedule date"],
    ["BUG: recently sent on, blank: refused (was: sent with no exclude)", { recentSentOn: true, excludeRepliedHours: "" }, {}, RECENT_SENT_BLANK],
    ["6500 plain characters fit", { text: "x".repeat(6500) }, {}, null],
    ["6501 do not", { text: "x".repeat(6501) }, {}, TEXT_TOO_LONG],
    ["markup's tags are free: 6500 formatted characters fit", { text: `<p><strong>${"x".repeat(6500)}</strong></p>` }, {}, null],
  ])("%s", (_n, over, c, want) => {
    expect(validateMass(form(over), ctx(c))).toBe(want);
  });
});

describe("validateMass — what a Live-check grant covers", () => {
  const scheduleOnly = "Schedule it: this Creator's Live check covers scheduling only";
  const noSchedule = "This Creator's Live check doesn't cover scheduling";
  const later = "2099-01-01T10:00";
  it.each<[string, boolean, boolean, string, string | null]>([
    ["send-only, now", true, false, "", null],
    ["send-only, scheduled", true, false, later, noSchedule],
    ["schedule-only, now", false, true, "", scheduleOnly],
    ["schedule-only, scheduled", false, true, later, null],
    ["both, now", true, true, "", null],
    ["both, scheduled", true, true, later, null],
    ["neither, now", false, false, "", scheduleOnly],
    ["neither, scheduled", false, false, later, noSchedule],
  ])("%s", (_n, sendNow, schedule, when, want) => {
    expect(validateMass(form({ schedule: when }), ctx({ sendNow, schedule }))).toBe(want);
  });
  it.each<[string, string]>([["now", ""], ["scheduled", later]])("OnlyFans context unchanged: %s", (_n, when) => {
    expect(validateMass(form({ schedule: when }), ctx())).toBeNull();
  });
});

describe("canSaveMassSettings — Save Draft validation table", () => {
  it.each<[string, Partial<MassForm>, Partial<MassCtx>, string | null]>([
    ["a ready one-Creator draft (no text needed)", { text: "" }, {}, null],
    ["settings failed first", {}, { settings: "failed", lists: "loading" }, SETTINGS_FAILED],
    ["lists failed before settings loading", {}, { lists: "failed", settings: "loading" }, LISTS_FAILED],
    ["settings loading", {}, { settings: "loading" }, SETTINGS_LOADING],
    ["lists loading", {}, { lists: "loading" }, LISTS_LOADING],
    ["spent form (GIF failure)", { gifFailures: [] }, {}, MASS_ALREADY_SENT],
    ["locked fan-out", { allModels: true, accountId: null, results: [ok("a")] }, {}, MASS_ALREADY_SENT],
    ["all models", { allModels: true, accountId: null }, {}, MASS_SAVE_ONE_CREATOR],
    ["no account", { accountId: null }, {}, "Pick an account"],
  ])("%s", (_n, over, c, want) => {
    expect(canSaveMassSettings(form(over), ctx(c))).toBe(want);
  });
});

describe("extractMassSettings / applySavedSettings — round-trip, validation, and leaks", () => {
  it("round-trips every saved field including excludeViewedMedia, excludeUnread, excludeCreators", () => {
    const edited = run(
      initMassForm("acc1"),
      { type: "toggleInclude", id: "fans" },
      { type: "toggleInclude", id: "L1" },
      { type: "toggleExclude", id: "fans" },
      { type: "toggleExclude", id: "L2" },
      { type: "toggleSmartInclude", id: 7 },
      { type: "toggleSmartExclude", id: 8 },
      fieldAction("onlineOnly", true),
      fieldAction("unreadLimit", "25"),
      fieldAction("recentChatHours", "4"),
      fieldAction("recentChatLimit", "10"),
      fieldAction("recentSentOn", true),
      fieldAction("recentSentDays", "1"),
      fieldAction("excludeRepliedHours", "6"),
      fieldAction("excludeInboundHours", "2"),
      fieldAction("excludeViewedMedia", true),
      fieldAction("excludeUnread", true),
      fieldAction("excludeCreators", true),
      fieldAction("unsendAfterHours", "12"),
      fieldAction("minTotalSpent", "50"),
      fieldAction("minTipped", "10"),
      fieldAction("subscribedOverMonths", "3"),
      fieldAction("expiredOverDays", "30"),
      fieldAction("funnelId", 9),
    );
    const saved = extractMassSettings(edited);
    expect(saved).toMatchObject({
      includes: ["following", "L1"],
      excludes: ["fans", "L2"],
      smartInclude: [7],
      smartExclude: [8],
      excludeViewedMedia: true,
      excludeUnread: true,
      excludeCreators: true,
      funnelId: 9,
      unsendAfterHours: "12",
    });
    const restored = massMessageReducer(initMassForm("acc1"), {
      type: "applySavedSettings",
      accountId: "acc1",
      settings: saved,
      valid: { listIds: new Set(["fans", "following", "L1", "L2"]), smartListIds: new Set([7, 8]), funnelIds: new Set([9]) },
    });
    expect(extractMassSettings(restored)).toEqual(saved);
    expect(restored.seededFor).toBe("acc1");
  });

  it("drops stale/deleted custom list, Smart List, and funnel IDs while preserving fans/following in excludes", () => {
    const restored = massMessageReducer(initMassForm("acc1"), {
      type: "applySavedSettings",
      accountId: "acc1",
      settings: {
        includes: ["following", "live-1", "deleted-9"],
        excludes: ["fans", "live-2", "deleted-8", "live-1"],
        smartInclude: [7, 999],
        smartExclude: [8, 888, 7],
        funnelId: 404,
      },
      valid: {
        listIds: new Set(["fans", "following", "live-1", "live-2"]),
        smartListIds: new Set([7, 8]),
        funnelIds: new Set([10]),
      },
    });
    expect(sorted(restored.includes)).toEqual(["following", "live-1"]);
    expect(sorted(restored.excludes)).toEqual(["fans", "live-2"]);
    expect(sorted(restored.smartInclude)).toEqual([7]);
    expect(sorted(restored.smartExclude)).toEqual([8]);
    expect(restored.funnelId).toBeNull();
  });

  it("resets excludeViewedMedia/excludeUnread/excludeCreators and filters on account switch and All models toggle", () => {
    const edited = run(
      initMassForm("acc1"),
      fieldAction("excludeViewedMedia", true),
      fieldAction("excludeUnread", true),
      fieldAction("excludeCreators", true),
      fieldAction("funnelId", 5),
      fieldAction("unsendAfterHours", "24"),
    );
    const switched = massMessageReducer(edited, { type: "setAccount", id: "acc2" });
    expect(switched).toMatchObject({
      accountId: "acc2",
      excludeViewedMedia: false,
      excludeUnread: false,
      excludeCreators: false,
      funnelId: null,
      unsendAfterHours: "",
    });
    const viaAll = run(
      edited,
      { type: "setAllModels", on: true },
      { type: "setAllModels", on: false },
      { type: "setAccount", id: "acc2" },
    );
    expect(viaAll).toMatchObject({
      accountId: "acc2",
      excludeViewedMedia: false,
      excludeUnread: false,
      excludeCreators: false,
      funnelId: null,
      unsendAfterHours: "",
    });
  });
});

describe("gifNote — the GIF strip's note", () => {
  it.each<[string, Partial<MassForm>, string]>([
    ["one GIF", { pickedGifs: [gif("g1")] }, "1 GIF attached"],
    ["one account: the rest go as their own sends", { pickedGifs: [gif("g1"), gif("g2")] },
      "2 GIFs — first rides this broadcast; rest fan out as standalone sends"],
    ["all-models: one GIF", { allModels: true, pickedGifs: [gif("g1")] }, "1 GIF attached"],
    ["all-models: a 2nd GIF says what validateMass says", { allModels: true, pickedGifs: [gif("g1"), gif("g2")] },
      MASS_ONE_GIF_ALL_MODELS],
  ])("%s", (_n, over, want) => {
    expect(gifNote(form(over))).toBe(want);
  });
});

describe("confirmPrompt", () => {
  it.each<[string, Partial<MassForm>, number, string]>([
    ["the audience groups", {}, 2, "Broadcast from 2 audience groups?"],
    ["one group", { includes: new Set(["fans"]) }, 2, "Broadcast from 1 audience group?"],
    ["a Smart List replaces the groups", { smartInclude: new Set([1]) }, 2, "Broadcast from 1 Smart List only?"],
    ["…an exclude one does not", { smartExclude: new Set([1]) }, 2, "Broadcast from 2 audience groups?"],
    ["all-models counts models", { allModels: true, accountId: null, smartInclude: new Set([1]) }, 3, "Broadcast from 3 models?"],
    ["one model", { allModels: true, accountId: null }, 1, "Broadcast from 1 model?"],
    ["a schedule", { schedule: "2030-01-01T10:00" }, 2, "Schedule from 2 audience groups?"],
  ])("%s", (_n, over, n, want) => {
    expect(confirmPrompt(form(over), n)).toBe(want);
  });
});

describe("buildMassBody — the one body", () => {
  it("a free text broadcast", () => {
    expect(buildMassBody(form({ text: " hi " }))).toEqual({
      text: "hi", scheduled_date: null, user_lists: ["fans", "following"], user_ids: [], excluded_users: [],
      excluded_user_lists: [], price: 0, locked_text: false, media_files: [],
    });
  });
  it.each<[string, Partial<MassForm>, Record<string, unknown>, string[]]>([
    ["paid with previews and lock", { price: "10", previewCount: 1, lockedText: true, attached: [media(5), media(6)] },
      { price: 10, locked_text: true, previews: [5], media_files: [5, 6] }, []],
    ["free drops previews and lock", { price: "", previewCount: 1, lockedText: true, attached: [media(5), media(6)] },
      { price: 0, locked_text: false, media_files: [5, 6] }, ["previews"]],
    ["a fresh upload rides as its claim", { attached: [media(0, { _claim: { p: 1 } }), media(7)] },
      { media_files: [{ p: 1 }, 7] }, []],
    ["all-models forces free and text-only, no tags",
      { allModels: true, accountId: null, price: "10", lockedText: true, previewCount: 1, attached: [media(5)],
        taggedCreators: [tag(9)] },
      { price: 0, locked_text: false, media_files: [] }, ["previews", "tagged_users"]],
    ["tags, funnel and the FIRST GIF ride along", { funnelId: 4, taggedCreators: [tag(9)], pickedGifs: [gif("g1"), gif("g2")] },
      { tagged_users: [9], funnel_id: 4, giphy_id: "g1" }, []],
    ["the schedule as ISO", { schedule: "2030-01-01T10:00" },
      { scheduled_date: new Date(2030, 0, 1, 10, 0).toISOString() }, []],
  ])("%s", (_n, over, want, absent) => {
    const body = buildMassBody(form(over));
    expect(body).toMatchObject(want);
    for (const k of absent) expect(body).not.toHaveProperty(k);
  });
  it("auto-unsend rides on Publish without save_for_later", () => {
    const body = buildMassBody(form({ unsendAfterHours: "2" }));
    expect(body).toMatchObject({ scheduled_date: null, unsend_after_hours: 2 });
    expect(body).not.toHaveProperty("save_for_later");
  });
  it.each<[string, Partial<PickedTemplate>, Record<string, unknown>]>([
    ["a FREE template after a PAID draft sends free and unlocked", {}, { price: 0, locked_text: false }],
    ["a PAID template sends its price and lock", { price: 25, lockedText: true }, { price: 25, locked_text: true }],
  ])("%s", (_n, t, want) => {
    const s = massMessageReducer(form({ price: "25", lockedText: true }), { type: "pickTemplate", t: tpl(t), rich: false });
    expect(buildMassBody(s)).toMatchObject(want);
  });
  it("a template picked in all-models mode never sends its tags", () => {
    const s = run(form(), { type: "setAllModels", on: true }, { type: "pickTemplate", t: tpl({ taggedUsers: [9] }), rich: false });
    expect(buildMassBody(s)).not.toHaveProperty("tagged_users");
  });
  it("an include segment replaces the list chips (OF unions lists and ids)", () => {
    const body = buildMassBody(form(), { userIds: [1, 2], excludeUserIds: [3] });
    expect(body).toMatchObject({ user_lists: [], user_ids: [1, 2], excluded_users: [3], require_recipients: true });
  });
  it.each<[string, MassResolved, boolean]>([
    ["no segment", {}, false],
    ["segment, online ticked", { userIds: [1] }, true],
  ])("require_recipients: %s -> %s (exclusions emptying a segment must not widen to online)", (_n, r, want) => {
    expect(buildMassBody(form({ onlineOnly: true }), r).require_recipients === true).toBe(want);
  });
  const FILTER_KEYS = [
    "online_only", "min_total_spent", "min_tipped", "subscribed_over_days", "expired_over_days", "unread_limit",
    "recent_chat_hours", "recent_chat_limit", "exclude_replied_hours", "exclude_inbound_hours", "exclude_viewed_media",
    "exclude_unread", "exclude_creators", "unsend_after_hours",
  ];
  it.each<[string, Partial<MassForm>, Record<string, unknown>]>([
    ["unset filters are absent", {}, {}],
    ["zero / blank filters are absent", { minTotalSpent: "0", minTipped: "", subscribedOverMonths: "0", excludeRepliedHours: "0" }, {}],
    ["set filters ride a standard send", { minTotalSpent: "50", minTipped: "20" }, { min_total_spent: 62.5, min_tipped: 20 }],
    ["spend is shown net of OF's 20% fee, sent gross", { minTotalSpent: "1" }, { min_total_spent: 1.25 }],
    ["months go out as days", { subscribedOverMonths: "3" }, { subscribed_over_days: 90 }],
    ["online_only only when ticked", { onlineOnly: true }, { online_only: true }],
    ["online extras stay set-and-positive only",
      { onlineOnly: true, unreadLimit: "10.7", recentChatHours: "", excludeRepliedHours: "0", minTipped: "20", unsendAfterHours: "2" },
      { online_only: true, unread_limit: 10, min_tipped: 20, unsend_after_hours: 2 }],
    ["expired over", { expiredOverDays: "60" }, { expired_over_days: 60 }],
    ["kept extras ride their own keys",
      { unreadLimit: "50", recentChatHours: "3", recentChatLimit: "20.9", excludeInboundHours: "4" },
      { unread_limit: 50, recent_chat_hours: 3, recent_chat_limit: 20, exclude_inbound_hours: 4 }],
    ["recently sent on: total hours", { recentSentOn: true, excludeRepliedHours: "26" }, { exclude_replied_hours: 26 }],
    ["recently sent off: absent", { recentSentOn: false, excludeRepliedHours: "26" }, {}],
    ["viewed media on: exclude_viewed_media true", { excludeViewedMedia: true }, { exclude_viewed_media: true }],
    ["viewed media off: absent", { excludeViewedMedia: false }, {}],
    ["unread on: exclude_unread true", { excludeUnread: true }, { exclude_unread: true }],
    ["unread off: absent", { excludeUnread: false }, {}],
    ["creators on: exclude_creators true", { excludeCreators: true }, { exclude_creators: true }],
    ["creators off: absent", { excludeCreators: false }, {}],
    ["auto-unsend is dropped once a date is set", { unsendAfterHours: "2", schedule: "2026-12-20T10:00" }, {}],
  ])("filters: %s", (_n, over, want) => {
    const body = buildMassBody(form(over));
    const got = Object.fromEntries(FILTER_KEYS.filter((k) => k in body).map((k) => [k, body[k]]));
    expect(got).toEqual(want);
  });
  it.each(["fansly", "fanvue"] as const)("a %s sender never carries auto-unsend", (platform) => {
    expect(buildMassBody(form({ platform, unsendAfterHours: "2" }))).not.toHaveProperty("unsend_after_hours");
  });
  it.each(["fansly", "fanvue"] as const)("a %s sender never carries online_only or thresholds, whatever the form holds", (platform) => {
    const over = { platform, onlineOnly: true, minTotalSpent: "5", minTipped: "20", subscribedOverMonths: "1", expiredOverDays: "9" };
    const body = buildMassBody(form(over));
    for (const k of ["online_only", "min_total_spent", "min_tipped", "subscribed_over_days", "expired_over_days"]) {
      expect(body).not.toHaveProperty(k);
    }
  });
  it.each(["fansly", "fanvue"] as const)("a %s sender never carries the kept extras (no UI for them there)", (platform) => {
    const over = {
      platform, unreadLimit: "5", recentChatHours: "2", recentChatLimit: "3", excludeInboundHours: "4",
      recentSentOn: true, excludeRepliedHours: "26", excludeViewedMedia: true, excludeUnread: true,
      excludeCreators: true,
    };
    const body = buildMassBody(form(over));
    for (const k of ["unread_limit", "recent_chat_hours", "recent_chat_limit", "exclude_inbound_hours", "exclude_replied_hours", "exclude_viewed_media", "exclude_unread", "exclude_creators"]) {
      expect(body).not.toHaveProperty(k);
    }
  });
  it("all-models carries the same filters", () => {
    const all = form({ allModels: true, accountId: null, minTipped: "20", subscribedOverMonths: "1", onlineOnly: true });
    expect(buildMassBody(all)).toMatchObject({ min_tipped: 20, subscribed_over_days: 30, online_only: true });
  });
});

describe("recently sent: D day(s) + H hour(s) -> exclude_replied_hours", () => {
  it.each<[string, string, boolean, number | undefined]>([
    ["", "", true, undefined],
    ["0", "0", true, undefined],
    ["0", "", true, undefined],
    ["1", "2", true, 26],
    ["", "5", true, 5],
    ["2", "", true, 48],
    ["", "24", true, 24],
    ["1", "30", true, 54],
    ["1", "2", false, undefined],
  ])("%s d + %s h, on=%s -> %s", (recentSentDays, excludeRepliedHours, recentSentOn, want) => {
    expect(buildMassBody(form({ recentSentOn, recentSentDays, excludeRepliedHours })).exclude_replied_hours).toBe(want);
  });
  it("recentSentOn, excludeViewedMedia, excludeUnread, and excludeCreators default off", () => {
    const f = initMassForm("acc1");
    expect(f.recentSentOn).toBe(false);
    expect(f.excludeViewedMedia).toBe(false);
    expect(f.excludeUnread).toBe(false);
    expect(f.excludeCreators).toBe(false);
  });
});

describe("additive Include extras", () => {
  it.each<[string, Partial<MassForm>, Record<string, unknown>]>([
    ["a cap alone is left out", { recentChatLimit: "20" }, {}],
    ["a cap with 0 hours is left out", { recentChatHours: "0", recentChatLimit: "20" }, {}],
    ["a cap with hours rides", { recentChatHours: "3", recentChatLimit: "20" }, { recent_chat_hours: 3, recent_chat_limit: 20 }],
    ["a Smart List include drops them",
      { smartInclude: new Set([1]), unreadLimit: "5", recentChatHours: "3", recentChatLimit: "20", excludeInboundHours: "4" },
      { exclude_inbound_hours: 4 }],
  ])("%s", (_n, over, want) => {
    const body = buildMassBody(form(over));
    for (const k of ["unread_limit", "recent_chat_hours", "recent_chat_limit", "exclude_inbound_hours"]) {
      expect(body[k]).toBe(want[k]);
    }
  });
});

describe("gifOnlyForm — a trailing GIF's own send", () => {
  const full = form({
    text: "paid text", price: "20", lockedText: true, attached: [media(5)], previewCount: 1, funnelId: 4,
    taggedCreators: [tag(9)], pickedGifs: [gif("g1"), gif("g2")], schedule: "2030-01-01T10:00",
    includes: new Set(["fans"]), excludes: new Set(["X"]), unreadLimit: "5", onlineOnly: true,
  });
  it("carries only its GIF: no text, media, price, lock, previews, tags or funnel", () => {
    const body = buildMassBody(gifOnlyForm(full, gif("g2")), { userIds: [1], excludeUserIds: [2] });
    expect(body).toEqual({
      text: "", scheduled_date: new Date(2030, 0, 1, 10, 0).toISOString(), user_lists: [], user_ids: [1],
      excluded_users: [2], excluded_user_lists: ["X"], price: 0, locked_text: false, media_files: [],
      giphy_id: "g2", online_only: true, unread_limit: 5, require_recipients: true,
    });
  });
  it("…to the same audience as the main send", () => {
    const main = buildMassBody(full);
    const trailing = buildMassBody(gifOnlyForm(full, gif("g2")));
    for (const k of ["scheduled_date", "user_lists", "user_ids", "excluded_users", "excluded_user_lists", "online_only", "unread_limit"]) {
      expect(trailing[k]).toEqual(main[k]);
    }
  });
  it("is a valid form on its own", () => {
    expect(validateMass(gifOnlyForm(full, gif("g2")), ctx())).toBeNull();
  });
});

describe("OF rich text in the mass composer (item 2)", () => {
  const F = '<p><span class="m-editor-fc__blue-1"><strong>Hey</strong></span> babe</p>';
  it.each<[string, MassAction[], Partial<MassForm>]>([
    ["OF: a formatted script keeps its markup and opens the rich editor",
      [{ type: "pickTemplate", t: tpl({ text: "Hey babe", displayText: F }), rich: true }],
      { text: F, mode: { toolbar: false, rich: true } }],
    ["Fansly: its plain text, the textarea",
      [{ type: "pickTemplate", t: tpl({ text: "Hey babe", displayText: F }), rich: false }],
      { text: "Hey babe", mode: { toolbar: false, rich: false } }],
    ["Aa on: toolbar + editor; a plain script keeps them", [{ type: "aa" }, { type: "pickTemplate", t: tpl(), rich: true }],
      { text: "t", mode: { toolbar: true, rich: true } }],
    ["Aa off with formatting: toolbar hides, editor stays", [{ type: "aa" }, { type: "field", k: "text", v: F }, { type: "aa" }],
      { text: F, mode: { toolbar: false, rich: true } }],
    ["Aa off, plain: textarea back", [{ type: "aa" }, { type: "aa" }], { mode: { toolbar: false, rich: false } }],
  ])("%s", (_n, actions, want) => {
    const s = run(form(), ...actions);
    expect({ text: s.text, mode: s.mode }).toMatchObject(want);
  });
  it("the wire carries the markup", () => {
    const s = run(form(), { type: "pickTemplate", t: tpl({ text: "Hey babe", displayText: F }), rich: true });
    expect(buildMassBody(s).text).toBe(F);
  });
});

it("records a resolved launch without reseeding the same sender", () => {
  const seeded = massMessageReducer(initMassForm("saved"), {
    type: "seedExclude", accountId: "saved", listId: "exclude",
  });
  const unticked = massMessageReducer(seeded, { type: "toggleExclude", id: "exclude" });
  const resolved = massMessageReducer(unticked, { type: "launchPlatform", platform: "fansly" });
  expect(resolved).toMatchObject({ launch: "fansly", platform: "fansly", seededFor: "saved" });
  expect(massMessageReducer(resolved, {
    type: "seedExclude", accountId: "saved", listId: "exclude",
  }).excludes.size).toBe(0);
});

describe("one op id per broadcast", () => {
  const gif = { id: "g1", title: "g" } as MassForm["pickedGifs"][number];
  const minted = run(initMassForm("a"), { type: "field", k: "text", v: "hi" }, { type: "addGif", gif },
    { type: "opMinted", id: "op1" });
  it.each<[string, MassAction[], string | null]>([
    ["kept when the GIF picker opens", [{ type: "field", k: "gifPickerOpen", v: true }], "op1"],
    ["kept when the same GIF is picked again", [{ type: "addGif", gif }], "op1"],
    ["kept on a no-op field", [{ type: "field", k: "text", v: "hi" }], "op1"],
    ["kept when trimming leaves the same payload", [{ type: "field", k: "text", v: " hi " }], "op1"],
    ["new op after the text changes", [{ type: "field", k: "text", v: "hey" }], null],
    ["new op after a GIF is removed", [{ type: "removeGif", id: "g1" }], null],
    ["new op after the audience changes", [{ type: "toggleInclude", id: "fans" }], null],
  ])("%s", (_n, actions, want) => {
    expect(run(minted, ...actions).opId).toBe(want);
  });
  it("a locked form keeps its op", () => {
    const locked = run(minted, { type: "results", v: [{ accountId: "a", ok: true }] });
    expect(run(locked, { type: "field", k: "text", v: "changed" }).opId).toBe("op1");
    expect(run(locked, { type: "discardResults" }).opId).toBeNull();
  });
});
