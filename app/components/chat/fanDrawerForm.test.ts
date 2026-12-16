import { describe, expect, it } from "vitest";

import {
  botPatch, effectiveFields, fanDrawerFormReducer, INITIAL_FORM, nickPatch, notesPatch, ofNickToPush, tagsPatch,
  type Action, type FanDrawerForm,
} from "./fanDrawerForm";

const run = (actions: Action[], from: FanDrawerForm = INITIAL_FORM) => actions.reduce(fanDrawerFormReducer, from);
const adopt = (nick: string, notes = "", tags = ""): Action => ({ type: "adopt", nick, notes, tags });
const edit = (field: "nick" | "notes" | "tags", value: string): Action => ({ type: "edit", field, value });

describe("fanDrawerFormReducer", () => {
  it.each<[string, Action[], Pick<FanDrawerForm, "nick" | "notes" | "tags">]>([
    ["clean adopt takes fresh", [adopt("Ann", "n1", "a, b"), adopt("Bea", "n2", "c")], { nick: "Bea", notes: "n2", tags: "c" }],
    ["dirty adopt keeps typing", [adopt("Ann", "n1", "a"), edit("nick", "Typed"), edit("notes", "mine"), adopt("Bea", "n2", "b")],
      { nick: "Typed", notes: "mine", tags: "b" }],
    ["adopt after blur-save", [adopt("Ann"), edit("nick", "Typed"), adopt("Typed"), adopt("Cy")], { nick: "Cy", notes: "", tags: "" }],
    ["empty OF value once resolved wins over chat-list value", [adopt("Old", "old note"), adopt("", "")], { nick: "", notes: "", tags: "" }],
    ["dirty field kept through several adopts", [adopt("Ann"), edit("nick", "T"), adopt("Bea"), adopt("Cy")], { nick: "T", notes: "", tags: "" }],
  ])("%s", (_name, actions, want) => {
    const s = run(actions);
    expect({ nick: s.nick, notes: s.notes, tags: s.tags }).toEqual(want);
  });

  it("applied always takes the fresh values, dirty or not", () => {
    const s = run([adopt("Ann", "n1", "a"), edit("nick", "Typed"), adopt("Bea", "n2", "b")]);
    expect(s.applied).toEqual({ nick: "Bea", notes: "n2", tags: "b", bot: "" });
  });

  it("an adopt that changes nothing keeps the same state object", () => {
    const s = run([adopt("Ann", "n", "t")]);
    expect(fanDrawerFormReducer(s, adopt("Ann", "n", "t"))).toBe(s);
  });

  it.each<["nick" | "notes", string, string?, string?]>([
    ["nick", "Saved locally, but OnlyFans rejected the nickname change — it may revert on the next sync."],
    ["notes", "Saved locally, but OnlyFans rejected the note change — it may revert on the next sync."],
    ["nick", "Saved locally, but Fanvue rejected the nickname change — it may revert on the next sync.", "Fanvue"],
    ["notes", "This fan's Fanvue note already holds our team-notes block twice. Fix it on Fanvue, then save again.", "Fanvue", "note_block_twice"],
    ["nick", "Saved locally, but Fanvue rejected the nickname change — it may revert on the next sync.", "Fanvue", "note_block_twice"],
    ["notes", "Saved locally, but Fanvue rejected the note change — it may revert on the next sync.", "Fanvue", "other"],
  ])("ofWriteFailed %s sets its error; clearError clears it", (field, text, site, code) => {
    const failed = run([{ type: "ofWriteFailed", field, site, code }]);
    expect(failed.ofWriteError).toBe(text);
    expect(fanDrawerFormReducer(failed, { type: "clearError" }).ofWriteError).toBeNull();
  });
});

describe("default fan note template", () => {
  const T = "Age:\nJob:";
  const adoptT = (notes: string, template: string | undefined = T): Action => ({ type: "adopt", nick: "", notes, tags: "", template });
  it.each<[string, Action[], string, string]>([
    ["empty note shows the template", [adoptT("")], T, T],
    ["a fan note beats the template", [adoptT("hers")], "hers", "hers"],
    ["template not loaded yet, then loaded", [adoptT("", undefined), adoptT("")], T, T],
    ["template saved while the card is open replaces the untouched template", [adoptT(""), adoptT("", "Age:")], "Age:", "Age:"],
    ["typing before the template lands is kept", [adoptT("", undefined), edit("notes", "mine"), adoptT("")], "mine", T],
    ["an edited template is kept through a new template", [adoptT(""), edit("notes", `${T} 30`), adoptT("", "Age:")], `${T} 30`, "Age:"],
    ["empty template shows nothing", [adoptT("", "")], "", ""],
  ])("%s", (_name, actions, notes, shown) => {
    const s = run(actions);
    expect([s.notes, s.applied.notes]).toEqual([notes, shown]);
  });

  it.each<[string, unknown, unknown]>([
    ["blur on the untouched template → no patch", notesPatch(T, "", T), null],
    ["edited template → patch once with the text", notesPatch(`${T} 30`, "", T), { notes: `${T} 30` }],
    ["template cleared on an empty fan note → no patch", notesPatch("", "", T), null],
    ["shown defaults to saved", notesPatch("n", "n"), null],
  ])("%s", (_name, got, want) => {
    expect(got).toEqual(want);
  });
});

describe("effectiveFields", () => {
  type Of = Parameters<typeof effectiveFields>[0];
  const resolved = (displayName: string | null, notice: string | null): Of => ({ displayName, notice });
  const pending: Of = undefined;
  const chatUser = { displayName: "ChatName", notice: "chat note" };
  const mirror = { custom_nickname: "Mirror", notes: "mirror note" };

  it.each<[string, Of, typeof chatUser | object, typeof mirror | undefined, string, string]>([
    ["resolved OF value wins", resolved("OfName", "of note"), chatUser, mirror, "OfName", "of note"],
    ["resolved-empty OF beats chat-list value", resolved("", ""), chatUser, undefined, "", ""],
    ["resolved-null OF beats chat-list value", resolved(null, null), chatUser, undefined, "", ""],
    ["resolved-empty OF still falls back to local mirror", resolved("", ""), chatUser, mirror, "Mirror", "mirror note"],
    ["unresolved uses chat-list value", pending, chatUser, mirror, "ChatName", "chat note"],
    ["unresolved, no chat value: local mirror", pending, {}, mirror, "Mirror", "mirror note"],
    ["nothing anywhere: empty", pending, {}, undefined, "", ""],
  ])("%s", (_name, of, withUser, fan, nick, notes) => {
    expect(effectiveFields(of, withUser, fan)).toEqual({ effectiveNickname: nick, effectiveNotes: notes });
  });
});

describe("blur patches", () => {
  it.each<[string, unknown, unknown]>([
    ["nick unchanged → no patch", nickPatch("Ann", "Ann"), null],
    ["nick compares trimmed → no patch", nickPatch("  Ann ", "Ann "), null],
    ["nick changed → trimmed", nickPatch(" Bea ", "Ann"), { custom_nickname: "Bea" }],
    ["nick cleared → null", nickPatch("  ", "Ann"), { custom_nickname: null }],
    ["notes unchanged → no patch", notesPatch("n", "n"), null],
    ["notes compare untrimmed → patch", notesPatch("n ", "n"), { notes: "n " }],
    ["notes cleared → null", notesPatch("", "n"), { notes: null }],
    ["tags reorder → no patch", tagsPatch("b, a", ["a", "b"]), null],
    ["tags spaces/empties dropped → no patch", tagsPatch(" a ,, b ,", ["a", "b"]), null],
    ["tags changed → list", tagsPatch("a, c", ["a", "b"]), { tags: ["a", "c"] }],
    ["tags duplicate is not the same list", tagsPatch("a, a", ["a"]), { tags: ["a", "a"] }],
  ])("%s", (_name, got, want) => {
    expect(got).toEqual(want);
  });
});

describe("bot nickname", () => {
  const adoptBot = (bot: string, nick = ""): Action => ({ type: "adopt", nick, notes: "", tags: "", bot });
  const editBot = (value: string): Action => ({ type: "edit", field: "bot", value });

  it.each<[string, Action[], string]>([
    ["clean adopt takes fresh", [adoptBot("T-man"), adoptBot("Bear")], "Bear"],
    ["dirty adopt keeps typing", [adoptBot("T-man"), editBot("Be"), adoptBot("Kai")], "Be"],
    ["adopt without bot reads empty", [adoptBot("T-man"), adopt("Ann")], ""],
  ])("reducer: %s", (_name, actions, want) => {
    expect(run(actions).bot).toBe(want);
  });

  it.each<[string, string, ReturnType<typeof botPatch>]>([
    ["", "", null],
    ["T-man", "T-man", null],
    ["  T-man ", "T-man", null],
    ["Mike 🔥", "", { nickname_for_bot: "Mike 🔥" }],
    ["", "T-man", { nickname_for_bot: null }],
    ["   ", "T-man", { nickname_for_bot: null }],
  ])("botPatch(%j, saved %j)", (bot, saved, want) => {
    expect(botPatch(bot, saved, "", "onlyfans", false)).toEqual(want);
  });

  it.each<[string, Parameters<typeof botPatch>[3], boolean, ReturnType<typeof botPatch>]>([
    ["", "onlyfans", true, { nickname_for_bot: "T-man", custom_nickname_if_empty: "T-man" }],
    ["", "onlyfans", false, { nickname_for_bot: "T-man" }],
    ["", "fansly", true, { nickname_for_bot: "T-man" }],
    ["", null, true, { nickname_for_bot: "T-man" }],
    ["Old Nick", "onlyfans", true, { nickname_for_bot: "T-man" }],
  ])("copies only into a confirmed empty OnlyFans nickname (%j, %s, %s)", (nick, platform, loaded, want) => {
    expect(botPatch("T-man", "", nick, platform, loaded)).toEqual(want);
  });

  it.each<[string, { custom_nickname_if_empty?: string }, string | null | undefined, string | null]>([
    ["server applied the copy", { custom_nickname_if_empty: "T-man" }, "T-man", "T-man"],
    ["nickname saved elsewhere first", { custom_nickname_if_empty: "T-man" }, "Old Nick", null],
    ["response without nickname", { custom_nickname_if_empty: "T-man" }, null, null],
    ["no copy requested", {}, "T-man", null],
  ])("ofNickToPush: %s", (_name, patch, saved, want) => {
    expect(ofNickToPush(patch, saved)).toBe(want);
  });
});
