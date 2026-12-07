import { describe, expect, it } from "vitest";

import {
  buildTuning, defaultDraft, draftOf, firstTuningError, isDefault, sameTuning, tuningErrors, tuningMetaOf, tuningReducer,
  type TuningAction, type TuningDraft, type TuningJson,
} from "./welcomeTuning";

const DEFAULTS: TuningJson = {
  max_turns: 30, reply_temperature: 0.85, reply_max_chars: 600, history_tail: 20,
  questions: [
    { key: "name", on: true, wording: ["ask name"] },
    { key: "location", on: true, wording: ["where", "{city} country?", "{country} city?"] },
    { key: "job", on: true, wording: ["ask job"] },
  ],
  style_variants: ["s1", "s2"], breather_variants: ["b1"],
};
const META = tuningMetaOf({ default: DEFAULTS, limits: {
  max_turns: [1, 60], reply_temperature: [0, 1.5], reply_max_chars: [100, 1000], history_tail: [1, 40],
  variants_max: 3, text_max: 20 } })!;
const D0 = defaultDraft(META);
const run = (...as: TuningAction[]) => as.reduce(tuningReducer, D0);
const keys = (d: TuningDraft) => d.questions.map((q) => `${q.key}${q.on ? "" : "-"}`).join(",");

describe("draftOf: stored tuning → form, anything off → default", () => {
  it.each<[string, unknown, unknown, Partial<TuningDraft> & { order?: string }]>([
    ["nothing stored", undefined, undefined, { max_turns: "30", history_tail: "20", order: "name,location,job" }],
    ["stored numbers", { max_turns: 9, reply_temperature: 0.4 }, undefined, { max_turns: "9", reply_temperature: "0.4" }],
    ["bad number → default", { reply_max_chars: "big" }, undefined, { reply_max_chars: "600" }],
    ["legacy history_tail", {}, 33, { history_tail: "33" }],
    ["tuning history_tail wins", { history_tail: 7 }, 33, { history_tail: "7" }],
    ["order kept, unknown + dupes dropped, missing appended on",
      { questions: [{ key: "job", on: false }, { key: "zzz" }, { key: "job" }] }, undefined, { order: "job-,name,location" }],
    ["empty variant list → default", { style_variants: [] }, undefined, { style_variants: ["s1", "s2"] }],
  ])("%s", (_n, stored, legacy, want) => {
    const d = draftOf(stored, legacy, META);
    const { order, ...rest } = want;
    expect(d).toMatchObject(rest);
    if (order) expect(keys(d)).toBe(order);
  });
  it("wording with the wrong line count falls back to the default", () => {
    const d = draftOf({ questions: [{ key: "location", wording: ["one"] }] }, undefined, META);
    expect(d.questions[0].wording).toEqual(DEFAULTS.questions[1].wording);
  });
});

describe("tuningReducer", () => {
  it.each<[string, TuningAction[], (d: TuningDraft) => unknown, unknown]>([
    ["num edit", [{ type: "num", k: "max_turns", v: "12" }], (d) => d.max_turns, "12"],
    ["toggle off", [{ type: "q_on", key: "job", on: false }], keys, "name,location,job-"],
    ["move up", [{ type: "q_move", key: "job", dir: -1 }], keys, "name,job,location"],
    ["move first up: no-op", [{ type: "q_move", key: "name", dir: -1 }], keys, "name,location,job"],
    ["move last down: no-op", [{ type: "q_move", key: "job", dir: 1 }], keys, "name,location,job"],
    ["wording line", [{ type: "q_wording", key: "location", i: 2, v: "x" }], (d) => d.questions[1].wording[2], "x"],
    ["reset wording", [{ type: "q_wording", key: "job", i: 0, v: "x" }, { type: "q_reset_wording", key: "job", defaults: D0 }],
      (d) => d.questions[2].wording, ["ask job"]],
    ["add line", [{ type: "line_add", list: "breather_variants" }], (d) => d.breather_variants, ["b1", ""]],
    ["edit line", [{ type: "line", list: "style_variants", i: 1, v: "z" }], (d) => d.style_variants, ["s1", "z"]],
    ["remove line", [{ type: "line_remove", list: "style_variants", i: 0 }], (d) => d.style_variants, ["s2"]],
    ["never removes the last line", [{ type: "line_remove", list: "breather_variants", i: 0 }], (d) => d.breather_variants, ["b1"]],
    ["reset questions", [{ type: "q_move", key: "job", dir: -1 }, { type: "q_on", key: "name", on: false },
      { type: "reset", field: "questions", defaults: D0 }], keys, "name,location,job"],
    ["reset number", [{ type: "num", k: "history_tail", v: "5" }, { type: "reset", field: "history_tail", defaults: D0 }],
      (d) => d.history_tail, "20"],
  ])("%s", (_n, actions, pick, want) => {
    expect(pick(run(...actions))).toEqual(want);
  });
  it("reset copies, so a later edit never touches the defaults", () => {
    const d = run({ type: "reset", field: "style_variants", defaults: D0 }, { type: "line", list: "style_variants", i: 0, v: "q" });
    expect(D0.style_variants).toEqual(["s1", "s2"]);
    expect(d.style_variants).toEqual(["q", "s2"]);
  });
});

describe("tuningErrors", () => {
  it.each<[string, TuningAction[], string | null]>([
    ["defaults are valid", [], null],
    ["max replies over", [{ type: "num", k: "max_turns", v: "61" }], "Max replies: 1 to 60."],
    ["max replies not whole", [{ type: "num", k: "max_turns", v: "2.5" }], "Max replies: 1 to 60."],
    ["temperature decimal ok", [{ type: "num", k: "reply_temperature", v: "1.25" }], null],
    ["temperature blank", [{ type: "num", k: "reply_temperature", v: "" }], "Temperature: 0 to 1.5."],
    ["history over 40", [{ type: "num", k: "history_tail", v: "41" }], "History: 1 to 40."],
    ["blank style line", [{ type: "line_add", list: "style_variants" }],
      "Style lines: 1 to 3 lines, each 1 to 20 characters."],
    ["too many breathers", [{ type: "line", list: "breather_variants", i: 0, v: "x" }, { type: "line_add", list: "breather_variants" },
      { type: "line", list: "breather_variants", i: 1, v: "y" }, { type: "line_add", list: "breather_variants" },
      { type: "line", list: "breather_variants", i: 2, v: "z" }, { type: "line_add", list: "breather_variants" },
      { type: "line", list: "breather_variants", i: 3, v: "w" }], "Breather lines: 1 to 3 lines, each 1 to 20 characters."],
    ["all questions off", [{ type: "q_on", key: "name", on: false }, { type: "q_on", key: "location", on: false },
      { type: "q_on", key: "job", on: false }], "Questions: turn at least one on."],
    ["blank wording", [{ type: "q_wording", key: "job", i: 0, v: " " }], "Questions: each line 1 to 20 characters."],
  ])("%s", (_n, actions, want) => {
    expect(firstTuningError(run(...actions), META)).toBe(want);
  });
  it("names each bad field", () => {
    expect(Object.keys(tuningErrors(run({ type: "num", k: "max_turns", v: "0" }, { type: "num", k: "history_tail", v: "99" }), META)))
      .toEqual(["max_turns", "history_tail"]);
  });
});

describe("buildTuning: only the changes", () => {
  it.each<[string, TuningAction[], Partial<TuningJson>]>([
    ["defaults → nothing", [], {}],
    ["a number", [{ type: "num", k: "reply_temperature", v: "0.5" }], { reply_temperature: 0.5 }],
    ["same number typed differently", [{ type: "num", k: "max_turns", v: "30.0" }], {}],
    ["order: every question, wording only where edited",
      [{ type: "q_move", key: "job", dir: -1 }, { type: "q_wording", key: "name", i: 0, v: "who?" }],
      { questions: [{ key: "name", on: true, wording: ["who?"] }, { key: "job", on: true }, { key: "location", on: true }] }],
    ["a list", [{ type: "line_remove", list: "style_variants", i: 1 }], { style_variants: ["s1"] }],
  ])("%s", (_n, actions, want) => {
    expect(buildTuning(run(...actions), META)).toEqual(want);
  });
  it("round trips through draftOf", () => {
    const d = run({ type: "q_on", key: "location", on: false }, { type: "num", k: "history_tail", v: "8" });
    const back = draftOf(buildTuning(d, META), undefined, META);
    expect(sameTuning(back, d, META)).toBe(true);
    expect(isDefault(back, D0, "questions")).toBe(false);
  });
});

describe("tuningMetaOf", () => {
  it.each<[string, unknown]>([
    ["no knob", undefined],
    ["old backend: scalar default, no limits", { default: 40 }],
    ["no limits", { default: DEFAULTS }],
  ])("%s → null, so the page hides the settings", (_n, knob) => {
    expect(tuningMetaOf(knob as never)).toBeNull();
  });
});
