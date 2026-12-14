import { describe, expect, it } from "vitest";

import {
  buildTuning, defaultDraft, draftOf, firstTuningError, isDefault, sameTuning, SECOND_DISCOUNT_WHEN, tuningErrors, tuningMetaOf,
  tuningReducer,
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
  pace_on: true, read_wpm: 200,
  think_s: { simple: [0.2, 1], standard: [1, 3], complex: [3, 10], sensitive: [10, 30] },
  gifs_on: true, gif_pct: null, emojis_on: true, emoji_pct: null,
  rate_pic: true, rate_after_exchanges: 2, rate_discount_pct: 60, rate_ask_line: "send a pic",
  rate_discount_caption: "{pct}% off", rate_unclear_line: "clearer pls", bot_opener_pct: 50, gif_ladder: [0.7, 0.8, 0.9], gif_only_pct: 5, bot_opener_lines: ["im a bot", "rate it"], bot_rated_lines: ["rated already", "face too"], welcome_line: "hey bb",
  early_close: true, early_close_lead: 2, early_tease_turns: 1,
  haggle_tease_pct: 50, haggle_nudge_on: true, haggle_max_nudges: 2, rate_nopic_asks: 2, rate_nopic_wait_min: 120, bot_max_fan_messages: 30, old_fan_warmup: 2, rate_nopic_caption: "{pct}% off anyway", rate_reask_line: "send it",
  sell_on: true, sell_min: 2, sell_max: 7, sell_pct: 100, personal_caption_on: true, personal_ask_on: true, rate_discount_headline: "{pct}% OFF", rich_rate_on: true, react_first_on: true, second_discount_when: "any",
};
const META = tuningMetaOf({ default: DEFAULTS, limits: {
  max_turns: [1, 60], reply_temperature: [0, 1.5], reply_max_chars: [100, 1000], history_tail: [1, 40],
  read_wpm: [60, 1000], rate_after_exchanges: [1, 10], rate_discount_pct: [10, 90], bot_opener_pct: [0, 100], gif_only_pct: [0, 100], early_close_lead: [1, 9], early_tease_turns: [0, 3], haggle_tease_pct: [0, 100], haggle_max_nudges: [1, 5], rate_nopic_asks: [0, 5], rate_nopic_wait_min: [15, 1440], bot_max_fan_messages: [0, 100], old_fan_warmup: [0, 5],
  sell_min: [1, 10], sell_max: [1, 10], sell_pct: [0, 100], variants_max: 3, text_max: 20,
  think_max: 60, ladder_max: 5,
  kinds: ["simple", "standard", "complex", "sensitive"] } })!;
const D0 = defaultDraft(META);
const run = (...as: TuningAction[]) => as.reduce(tuningReducer, D0);
const keys = (d: TuningDraft) => d.questions.map((q) => `${q.key}${q.on ? "" : "-"}`).join(",");

describe("draftOf: stored tuning → form, anything off → default", () => {
  it.each<[string, unknown, Partial<TuningDraft> & { order?: string }]>([
    ["nothing stored", undefined, { max_turns: "30", history_tail: "20", order: "name,location,job" }],
    ["stored numbers", { max_turns: 9, reply_temperature: 0.4 }, { max_turns: "9", reply_temperature: "0.4" }],
    ["bad number → default", { reply_max_chars: "big" }, { reply_max_chars: "600" }],
    ["stored history_tail", { history_tail: 7 }, { history_tail: "7" }],
    ["order kept, unknown + dupes dropped, missing appended on",
      { questions: [{ key: "job", on: false }, { key: "zzz" }, { key: "job" }] }, { order: "job-,name,location" }],
    ["empty variant list → default", { style_variants: [] }, { style_variants: ["s1", "s2"] }],
    ["pace defaults", undefined,
      { pace_on: true, read_wpm: "200", think_s: { simple: ["0.2", "1"], standard: ["1", "3"], complex: ["3", "10"], sensitive: ["10", "30"] } }],
    ["pace stored", { pace_on: false, read_wpm: 150, think_s: { simple: [0, 0.5] } },
      { pace_on: false, read_wpm: "150", think_s: { simple: ["0", "0.5"], standard: ["1", "3"], complex: ["3", "10"], sensitive: ["10", "30"] } }],
    ["gif/emoji defaults", undefined, { gifs_on: true, gif_pct: "", emojis_on: true, emoji_pct: "" }],
    ["gif/emoji stored", { gifs_on: false, gif_pct: 30, emoji_pct: 0 },
      { gifs_on: false, gif_pct: "30", emojis_on: true, emoji_pct: "0" }],
    ["bad gif/emoji → default", { gifs_on: "no", gif_pct: 101, emoji_pct: 2.5 },
      { gifs_on: true, gif_pct: "", emoji_pct: "" }],
    ["rate defaults", undefined,
      { rate_pic: true, rate_after_exchanges: "2", rate_discount_pct: "60", rate_ask_line: "send a pic" }],
    ["rate stored", { rate_pic: false, rate_discount_pct: 40, rate_ask_line: "pic?" },
      { rate_pic: false, rate_discount_pct: "40", rate_ask_line: "pic?", rate_discount_caption: "{pct}% off" }],
    ["clearer-pic line stored", { rate_unclear_line: "brighter pls" }, { rate_unclear_line: "brighter pls" }],
    ["blank clearer-pic line → default", { rate_unclear_line: " " }, { rate_unclear_line: "clearer pls" }],
    ["welcome message default", undefined, { welcome_line: "hey bb" }],
    ["welcome message stored", { welcome_line: "yo whats up" }, { welcome_line: "yo whats up" }],
    ["blank welcome message → default", { welcome_line: " " }, { welcome_line: "hey bb" }],
    ["gif cadence defaults", undefined, { gif_ladder: "0.7, 0.8, 0.9", gif_only_pct: "5" }],
    ["gif cadence stored", { gif_ladder: [0.4], gif_only_pct: 0 }, { gif_ladder: "0.4", gif_only_pct: "0" }],
    ["old gif_first_by ignored", { gif_first_by: 4 }, { gif_ladder: "0.7, 0.8, 0.9" }],
    ["bad ladder → default", { gif_ladder: [2] }, { gif_ladder: "0.7, 0.8, 0.9" }],
    ["bot opener defaults", undefined, { bot_opener_pct: "50", bot_opener_lines: ["im a bot", "rate it"] }],
    ["bot opener stored", { bot_opener_pct: 0, bot_opener_lines: ["yo"] }, { bot_opener_pct: "0", bot_opener_lines: ["yo"] }],
    ["rated-fan lines default", undefined, { bot_rated_lines: ["rated already", "face too"] }],
    ["rated-fan lines empty = off, kept", { bot_rated_lines: [] }, { bot_rated_lines: [] }],
    ["rated-fan lines bad → default", { bot_rated_lines: [1] }, { bot_rated_lines: ["rated already", "face too"] }],
    ["blank rate line → default", { rate_ask_line: "  ", rate_pic: "yes" },
      { rate_ask_line: "send a pic", rate_pic: true }],
    ["early close defaults", undefined, { early_close: true, early_close_lead: "2", early_tease_turns: "1" }],
    ["early close stored", { early_close: false, early_close_lead: 4, early_tease_turns: 0 },
      { early_close: false, early_close_lead: "4", early_tease_turns: "0" }],
    ["bad early close → default", { early_close: "no", early_close_lead: "x" }, { early_close: true, early_close_lead: "2" }],
    ["haggle defaults", undefined, { haggle_tease_pct: "50", haggle_nudge_on: true, haggle_max_nudges: "2" }],
    ["haggle stored", { haggle_tease_pct: 0, haggle_nudge_on: false, haggle_max_nudges: 5 },
      { haggle_tease_pct: "0", haggle_nudge_on: false, haggle_max_nudges: "5" }],
    ["bad haggle → default", { haggle_tease_pct: "x", haggle_nudge_on: "no" }, { haggle_tease_pct: "50", haggle_nudge_on: true }],
    ["bad pace → default", { pace_on: "no", think_s: { simple: [1], zzz: [1, 2] } },
      { pace_on: true, think_s: { simple: ["0.2", "1"], standard: ["1", "3"], complex: ["3", "10"], sensitive: ["10", "30"] } }],
  ])("%s", (_n, stored, want) => {
    const d = draftOf(stored, META);
    const { order, ...rest } = want;
    expect(d).toMatchObject(rest);
    if (order) expect(keys(d)).toBe(order);
  });
  it("wording with the wrong line count falls back to the default", () => {
    const d = draftOf({ questions: [{ key: "location", wording: ["one"] }] }, META);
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
    ["rated-fan lines can all go", [{ type: "line_remove", list: "bot_rated_lines", i: 0 },
      { type: "line_remove", list: "bot_rated_lines", i: 0 }, { type: "line_remove", list: "bot_rated_lines", i: 0 }],
    (d) => d.bot_rated_lines, []],
    ["reset questions", [{ type: "q_move", key: "job", dir: -1 }, { type: "q_on", key: "name", on: false },
      { type: "reset", field: "questions", defaults: D0 }], keys, "name,location,job"],
    ["pace off", [{ type: "pace_on", on: false }], (d) => d.pace_on, false],
    ["gifs off", [{ type: "switch", k: "gifs_on", on: false }], (d) => d.gifs_on, false],
    ["emoji pct", [{ type: "pct", k: "emoji_pct", v: "40" }], (d) => d.emoji_pct, "40"],
    ["reset gif pct", [{ type: "pct", k: "gif_pct", v: "9" }, { type: "reset", field: "gif_pct", defaults: D0 }],
      (d) => d.gif_pct, ""],
    ["rate off", [{ type: "rate_pic", on: false }], (d) => d.rate_pic, false],
    ["ask line edit", [{ type: "text", k: "rate_ask_line", v: "show me" }], (d) => d.rate_ask_line, "show me"],
    ["reset ask line", [{ type: "text", k: "rate_ask_line", v: "x" }, { type: "reset", field: "rate_ask_line", defaults: D0 }],
      (d) => d.rate_ask_line, "send a pic"],
    ["early close off", [{ type: "switch", k: "early_close", on: false }], (d) => d.early_close, false],
    ["reset early close", [{ type: "switch", k: "early_close", on: false }, { type: "reset", field: "early_close", defaults: D0 }],
      (d) => d.early_close, true],
    ["reset tease turns", [{ type: "num", k: "early_tease_turns", v: "3" }, { type: "reset", field: "early_tease_turns", defaults: D0 }],
      (d) => d.early_tease_turns, "1"],
    ["nudges off", [{ type: "switch", k: "haggle_nudge_on", on: false }], (d) => d.haggle_nudge_on, false],
    ["reset max nudges", [{ type: "num", k: "haggle_max_nudges", v: "4" }, { type: "reset", field: "haggle_max_nudges", defaults: D0 }],
      (d) => d.haggle_max_nudges, "2"],
    ["think low", [{ type: "think", kind: "complex", i: 0, v: "4" }], (d) => d.think_s.complex, ["4", "10"]],
    ["think high", [{ type: "think", kind: "complex", i: 1, v: "12" }], (d) => d.think_s.complex, ["3", "12"]],
    ["think unknown kind: no-op", [{ type: "think", kind: "zzz", i: 0, v: "4" }], (d) => Object.keys(d.think_s).length, 4],
    ["reset think", [{ type: "think", kind: "simple", i: 1, v: "9" }, { type: "reset", field: "think_s", defaults: D0 }],
      (d) => d.think_s.simple, ["0.2", "1"]],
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
    ["read speed under", [{ type: "num", k: "read_wpm", v: "10" }], "Read speed: 60 to 1000."],
    ["think low above high", [{ type: "think", kind: "simple", i: 0, v: "2" }], "Think time: 0 to 60 seconds, low first."],
    ["think over max", [{ type: "think", kind: "sensitive", i: 1, v: "61" }], "Think time: 0 to 60 seconds, low first."],
    ["think blank", [{ type: "think", kind: "standard", i: 0, v: "" }], "Think time: 0 to 60 seconds, low first."],
    ["think equal ok", [{ type: "think", kind: "standard", i: 0, v: "3" }], null],
    ["blank wording", [{ type: "q_wording", key: "job", i: 0, v: " " }], "Questions: each line 1 to 20 characters."],
    ["gif pct empty ok", [{ type: "pct", k: "gif_pct", v: " " }], null],
    ["gif pct 0 and 100 ok", [{ type: "pct", k: "gif_pct", v: "0" }, { type: "pct", k: "emoji_pct", v: "100" }], null],
    ["gif pct over", [{ type: "pct", k: "gif_pct", v: "101" }], "GIF %: empty or a whole number 0 to 100."],
    ["emoji pct not whole", [{ type: "pct", k: "emoji_pct", v: "2.5" }], "Emoji %: empty or a whole number 0 to 100."],
    ["ladder over 1", [{ type: "ladder", v: "0.7, 1.2" }], "GIF ladder: 1 to 5 numbers from 0 to 1, comma separated."],
    ["ladder empty", [{ type: "ladder", v: " " }], "GIF ladder: 1 to 5 numbers from 0 to 1, comma separated."],
    ["ladder too long", [{ type: "ladder", v: ".1 .2 .3 .4 .5 .6" }], "GIF ladder: 1 to 5 numbers from 0 to 1, comma separated."],
    ["ladder spaces ok", [{ type: "ladder", v: ".4 .9" }], null],
    ["GIF-only over", [{ type: "num", k: "gif_only_pct", v: "101" }], "GIF-only %: 0 to 100."],
    ["ask after 0", [{ type: "num", k: "rate_after_exchanges", v: "0" }], "Ask after: 1 to 10."],
    ["discount 95", [{ type: "num", k: "rate_discount_pct", v: "95" }], "Discount: 10 to 90."],
    ["blank ask line", [{ type: "text", k: "rate_ask_line", v: " " }], "Ask line: 1 to 20 characters."],
    ["long caption", [{ type: "text", k: "rate_discount_caption", v: "x".repeat(21) }], "Discount caption: 1 to 20 characters."],
    ["window 0", [{ type: "num", k: "early_close_lead", v: "0" }], "Window opens: 1 to 9."],
    ["window 10", [{ type: "num", k: "early_close_lead", v: "10" }], "Window opens: 1 to 9."],
    ["tease turns 4", [{ type: "num", k: "early_tease_turns", v: "4" }], "Tease turns: 0 to 3."],
    ["tease turns not whole", [{ type: "num", k: "early_tease_turns", v: "1.5" }], "Tease turns: 0 to 3."],
    ["tease turns 0 ok", [{ type: "num", k: "early_tease_turns", v: "0" }], null],
    ["tease-first over", [{ type: "num", k: "haggle_tease_pct", v: "101" }], "Tease first %: 0 to 100."],
    ["tease-first not whole", [{ type: "num", k: "haggle_tease_pct", v: "2.5" }], "Tease first %: 0 to 100."],
    ["max nudges 0", [{ type: "num", k: "haggle_max_nudges", v: "0" }], "Max nudges: 1 to 5."],
    ["max nudges 6", [{ type: "num", k: "haggle_max_nudges", v: "6" }], "Max nudges: 1 to 5."],
    ["nopic asks 6", [{ type: "num", k: "rate_nopic_asks", v: "6" }], "Asks before discount anyway: 0 to 5."],
    ["nopic asks 0 ok", [{ type: "num", k: "rate_nopic_asks", v: "0" }], null],
    ["silent wait 10", [{ type: "num", k: "rate_nopic_wait_min", v: "10" }], "Silent wait: 15 to 1440."],
    ["tease-first 0 and 100 ok", [{ type: "num", k: "haggle_tease_pct", v: "0" }], null],
    ["no rated-fan lines ok", [{ type: "line_remove", list: "bot_rated_lines", i: 0 },
      { type: "line_remove", list: "bot_rated_lines", i: 0 }], null],
    ["blank rated-fan line", [{ type: "line_add", list: "bot_rated_lines" }],
      "Rated-fan bot lines: 0 to 3 lines, each 1 to 20 characters."],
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
    ["rated-fan lines off", [{ type: "line_remove", list: "bot_rated_lines", i: 0 },
      { type: "line_remove", list: "bot_rated_lines", i: 0 }], { bot_rated_lines: [] }],
    ["pace off", [{ type: "pace_on", on: false }], { pace_on: false }],
    ["rate off", [{ type: "rate_pic", on: false }], { rate_pic: false }],
    ["rate numbers", [{ type: "num", k: "rate_discount_pct", v: "50" }, { type: "num", k: "rate_after_exchanges", v: "3" }],
      { rate_discount_pct: 50, rate_after_exchanges: 3 }],
    ["ask line trimmed", [{ type: "text", k: "rate_ask_line", v: " pic pls " }], { rate_ask_line: "pic pls" }],
    ["ask line same as default → nothing", [{ type: "text", k: "rate_ask_line", v: "send a pic " }], {}],
    ["clearer-pic line", [{ type: "text", k: "rate_unclear_line", v: "brighter pls" }], { rate_unclear_line: "brighter pls" }],
    ["read speed", [{ type: "num", k: "read_wpm", v: "250" }], { read_wpm: 250 }],
    ["think: every kind, as numbers", [{ type: "think", kind: "simple", i: 1, v: "2" }],
      { think_s: { simple: [0.2, 2], standard: [1, 3], complex: [3, 10], sensitive: [10, 30] } }],
    ["think typed differently → nothing", [{ type: "think", kind: "simple", i: 1, v: "1.0" }], {}],
    ["gifs off, emojis 30%", [{ type: "switch", k: "gifs_on", on: false }, { type: "pct", k: "emoji_pct", v: "30" }],
      { gifs_on: false, emoji_pct: 30 }],
    ["gif cadence", [{ type: "ladder", v: "0.4" }, { type: "num", k: "gif_only_pct", v: "0" }],
      { gif_ladder: [0.4], gif_only_pct: 0 }],
    ["ladder typed differently → nothing", [{ type: "ladder", v: ".7 .8 .90" }], {}],
    ["ladder reset", [{ type: "ladder", v: "0.5" }, { type: "reset", field: "gif_ladder", defaults: draftOf(undefined, META) }], {}],
    ["early close off", [{ type: "switch", k: "early_close", on: false }], { early_close: false }],
    ["window lead", [{ type: "num", k: "early_close_lead", v: "3" }], { early_close_lead: 3 }],
    ["tease turns", [{ type: "num", k: "early_tease_turns", v: "0" }], { early_tease_turns: 0 }],
    ["early close changed then reset → nothing", [{ type: "switch", k: "early_close", on: false },
      { type: "num", k: "early_close_lead", v: "5" }, { type: "num", k: "early_tease_turns", v: "2" },
      { type: "reset", field: "early_close", defaults: D0 }, { type: "reset", field: "early_close_lead", defaults: D0 },
      { type: "reset", field: "early_tease_turns", defaults: D0 }], {}],
    ["tease first only", [{ type: "num", k: "haggle_tease_pct", v: "100" }], { haggle_tease_pct: 100 }],
    ["nudges off only", [{ type: "switch", k: "haggle_nudge_on", on: false }], { haggle_nudge_on: false }],
    ["max nudges only", [{ type: "num", k: "haggle_max_nudges", v: "3" }], { haggle_max_nudges: 3 }],
    ["nopic off", [{ type: "num", k: "rate_nopic_asks", v: "0" }], { rate_nopic_asks: 0 }],
    ["nopic lines", [{ type: "text", k: "rate_reask_line", v: "pic?" }, { type: "text", k: "rate_nopic_caption", v: "fine {pct}%" },
      { type: "num", k: "rate_nopic_wait_min", v: "60" }], { rate_reask_line: "pic?", rate_nopic_caption: "fine {pct}%", rate_nopic_wait_min: 60 }],
    ["haggle changed then reset → nothing", [{ type: "num", k: "haggle_tease_pct", v: "10" },
      { type: "switch", k: "haggle_nudge_on", on: false }, { type: "num", k: "haggle_max_nudges", v: "5" },
      { type: "reset", field: "haggle_tease_pct", defaults: D0 }, { type: "reset", field: "haggle_nudge_on", defaults: D0 },
      { type: "reset", field: "haggle_max_nudges", defaults: D0 }], {}],
    ["haggle typed like the default → nothing", [{ type: "num", k: "haggle_tease_pct", v: "50.0" },
      { type: "num", k: "haggle_max_nudges", v: "2" }], {}],
    ["pct cleared back to empty → nothing", [{ type: "pct", k: "gif_pct", v: "5" }, { type: "pct", k: "gif_pct", v: "" }], {}],
  ])("%s", (_n, actions, want) => {
    expect(buildTuning(run(...actions), META)).toEqual(want);
  });
  it("round trips through draftOf", () => {
    const d = run({ type: "q_on", key: "location", on: false }, { type: "num", k: "history_tail", v: "8" },
      { type: "pace_on", on: false }, { type: "think", kind: "complex", i: 1, v: "20" },
      { type: "switch", k: "emojis_on", on: false }, { type: "pct", k: "gif_pct", v: "25" });
    const back = draftOf(buildTuning(d, META), META);
    expect(sameTuning(back, d, META)).toBe(true);
    expect(isDefault(back, D0, "questions")).toBe(false);
  });
});

describe("2nd discount opens when", () => {
  it.each<[string, unknown, string]>([
    ["default", undefined, "any"],
    ["stored ask", { second_discount_when: "ask" }, "ask"],
    ["stored never", { second_discount_when: "never" }, "never"],
    ["bad → default", { second_discount_when: "sometimes" }, "any"],
    ["not a string → default", { second_discount_when: 1 }, "any"],
  ])("draftOf %s", (_n, stored, want) => {
    expect(draftOf(stored, META).second_discount_when).toBe(want);
  });
  it("follows the server default", () => {
    const meta = { ...META, defaults: { ...META.defaults, second_discount_when: "ask" as const } };
    expect(draftOf(undefined, meta).second_discount_when).toBe("ask");
    expect(draftOf({ second_discount_when: "sometimes" }, meta).second_discount_when).toBe("ask");
    expect(buildTuning(draftOf(undefined, meta), meta)).not.toHaveProperty("second_discount_when");
  });
  it.each<["ask" | "never"]>([["ask"], ["never"]])("%s: only that key stored, Reset drops it", (v) => {
    const d = run({ type: "second_discount_when", v });
    expect(buildTuning(d, META)).toEqual({ second_discount_when: v });
    expect(isDefault(d, D0, "second_discount_when")).toBe(false);
    expect(firstTuningError(d, META)).toBeNull();
    const back = tuningReducer(d, { type: "reset", field: "second_discount_when", defaults: D0 });
    expect(back.second_discount_when).toBe("any");
    expect(buildTuning(back, META)).toEqual({});
    expect(sameTuning(draftOf(buildTuning(d, META), META), d, META)).toBe(true);
  });
  it("options: any is the first and default", () => {
    expect(SECOND_DISCOUNT_WHEN.map((o) => o.value)).toEqual(["any", "ask", "never"]);
    expect(SECOND_DISCOUNT_WHEN[0].label).toBe("Any message");
  });
});

describe("closing sell knobs", () => {
  const SELL_KEYS = ["sell_on", "sell_min", "sell_max", "sell_pct", "personal_caption_on", "personal_ask_on"] as const;
  it.each<[string, unknown, Partial<TuningDraft>]>([
    ["defaults", undefined, { sell_on: true, sell_min: "2", sell_max: "7", sell_pct: "100", personal_caption_on: true }],
    ["stored", { sell_on: false, sell_min: 3, sell_max: 4, sell_pct: 50, personal_caption_on: false },
      { sell_on: false, sell_min: "3", sell_max: "4", sell_pct: "50", personal_caption_on: false }],
    ["bad → default", { sell_on: "no", sell_min: "x", personal_caption_on: 1, personal_ask_on: "off" },
      { sell_on: true, sell_min: "2", personal_caption_on: true, personal_ask_on: true }],
    ["ask stored off", { personal_ask_on: false }, { personal_ask_on: false }],
  ])("draftOf %s", (_n, stored, want) => {
    expect(draftOf(stored, META)).toMatchObject(want);
  });
  it("defaults untouched → none of the six keys", () => {
    const out = buildTuning(D0, META);
    for (const k of SELL_KEYS) expect(out).not.toHaveProperty(k);
  });
  it.each<[string, Extract<TuningAction, { type: "switch" | "num" | "text" }>, Partial<TuningJson>]>([
    ["sell off", { type: "switch", k: "sell_on", on: false }, { sell_on: false }],
    ["min", { type: "num", k: "sell_min", v: "3" }, { sell_min: 3 }],
    ["max", { type: "num", k: "sell_max", v: "5" }, { sell_max: 5 }],
    ["split", { type: "num", k: "sell_pct", v: "50" }, { sell_pct: 50 }],
    ["caption off", { type: "switch", k: "personal_caption_on", on: false }, { personal_caption_on: false }],
    ["personal ask off", { type: "switch", k: "personal_ask_on", on: false }, { personal_ask_on: false }],
    ["rich rating off", { type: "switch", k: "rich_rate_on", on: false }, { rich_rate_on: false }],
    ["react first off", { type: "switch", k: "react_first_on", on: false }, { react_first_on: false }],
    ["headline", { type: "text", k: "rate_discount_headline", v: "{pct}% off!" }, { rate_discount_headline: "{pct}% off!" }],
  ])("%s: only that key stored, Reset drops it", (_n, a, want) => {
    const field = a.k;
    const d = run(a);
    expect(buildTuning(d, META)).toEqual(want);
    expect(isDefault(d, D0, field)).toBe(false);
    const back = tuningReducer(d, { type: "reset", field, defaults: D0 });
    expect(isDefault(back, D0, field)).toBe(true);
    expect(buildTuning(back, META)).toEqual({});
  });
  it.each<[string, TuningAction[], string | null, string | null]>([
    ["min = max ok", [{ type: "num", k: "sell_min", v: "7" }], null, null],
    ["min > max", [{ type: "num", k: "sell_min", v: "5" }, { type: "num", k: "sell_max", v: "4" }],
      "sell_min", "Bubbles min: not above Bubbles max."],
    ["max over cap", [{ type: "num", k: "sell_max", v: "11" }], "sell_max", "Bubbles max: 1 to 10."],
    ["min 0", [{ type: "num", k: "sell_min", v: "0" }], "sell_min", "Bubbles min: 1 to 10."],
    ["split over", [{ type: "num", k: "sell_pct", v: "101" }], "sell_pct", "Sell bubbles %: 0 to 100."],
  ])("%s", (_n, actions, field, want) => {
    const d = run(...actions);
    expect(firstTuningError(d, META)).toBe(want);
    expect(Object.keys(tuningErrors(d, META))).toEqual(field ? [field] : []);
  });
  it("round trips through draftOf", () => {
    const d = run({ type: "switch", k: "sell_on", on: false }, { type: "num", k: "sell_max", v: "3" },
      { type: "switch", k: "personal_caption_on", on: false });
    expect(sameTuning(draftOf(buildTuning(d, META), META), d, META)).toBe(true);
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
  it("skips a numeric key absent from older backend metadata without throwing", () => {
    const { bot_max_fan_messages: _d, ...oldDefaults } = DEFAULTS;
    const { bot_max_fan_messages: _l, ...oldLimits } = META.limits;
    const oldMeta = tuningMetaOf({ default: oldDefaults, limits: oldLimits })!;
    const d = draftOf(undefined, oldMeta);
    expect(tuningErrors(d, oldMeta)).toEqual({});
    expect(buildTuning(d, oldMeta)).toEqual({});
  });
});
