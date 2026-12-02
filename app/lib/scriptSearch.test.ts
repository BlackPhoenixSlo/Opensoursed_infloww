import { describe, expect, it } from "vitest";
import { filterByQuery, isStrong, lowerFieldsCache, needleOf, queryRank, rankByQuery } from "./scriptSearch";

interface S { title: string; text: string; id?: string }
const LIB: S[] = [
  { title: "Gym selfie lead-in", text: "Just finished leg day, want to see the post-workout pics?" },
  { title: "Bundle offer", text: "3 sets for the price of 2 this week only, want the bundle?" },
  { title: "Tip thank-you", text: "Thank you so much for the tip, you just made my whole day!" },
  { title: "Birthday message", text: "Happy birthday {name}! Got a special gift for you today" },
  { title: "Renewal reminder", text: "Your sub renews soon, the next set is my best yet" },
  { title: "Fn follow-up", text: "Did you open it?" },
  { title: "Add-on PPV", text: "One more for you" },
  { title: "Custom", text: "Tell me something to add next", id: "FM12" },
];
const names = lowerFieldsCache<S>((s) => [s.title, s.id]);
const rest = lowerFieldsCache<S>((s) => [s.text]);
const fields = (s: S) => ({ names: names(s), rest: rest(s) });
const titles = (q: string, lib = LIB) => rankByQuery(lib, q, fields, true).map((s) => s.title);

describe("rankByQuery", () => {
  it.each<[string, string, string[]]>([
    ["th: only the title word-start hit, text hits dropped", "th", ["Tip thank-you"]],
    ["fn: title prefix only", "fn", ["Fn follow-up"]],
    ["add: title prefix, text word start dropped", "add", ["Add-on PPV"]],
    ["fallback: no strong hit, title mid-word then text", "ust", ["Custom", "Gym selfie lead-in", "Tip thank-you"]],
    ["case-insensitive and trimmed", "  TH ", titles("th")],
    ["id prefix is a name hit", "fm1", ["Custom"]],
    ["no match", "zzz", []],
  ])("%s", (_n, q, want) => expect(titles(q)).toEqual(want));

  const NS: S[] = [
    { title: "vip", text: "vip ns special" },
    { title: "transactions", text: "x" },
    { title: "NS promo", text: "x" },
    { title: "sns", text: "x" },
    { title: "Custom", text: "x", id: "ns" },
    { title: "ns", text: "x" },
    { title: "Tip ns", text: "x" },
    { title: "Night", text: "x", id: "late-run" },
    { title: "Day", text: "gonna run late" },
  ];

  it.each<[string, string, string[]]>([
    ["ns: exact name/id, then prefix, word start; body and mid-word dropped", "ns", ["ns", "Custom", "NS promo", "Tip ns"]],
    ["sn: no strong hit falls back to mid-word", "sn", ["sns"]],
    ["pec: no strong hit falls back to body text", "pec", ["vip"]],
    ["vip: an exact name drops the body hit", "vip", ["vip"]],
    ["run: an id word start is a name hit, the text hit dropped", "run", ["Night"]],
  ])("%s", (_n, q, want) => expect(titles(q, NS)).toEqual(want));

  it.each(["cafe\u0301ns", "𐐀ns", "q\u0301ns"])("a word continues after %s", (title) => {
    expect(titles("ns", [{ title, text: "" }, { title: "fans", text: "" }])).toEqual([title, "fans"]);
  });

  it("finds canonically equivalent text", () => {
    expect(titles("cafe\u0301", [{ title: "Café", text: "" }])).toEqual(["Café"]);
  });

  it("empty query keeps every item in input order", () => {
    expect(rankByQuery(LIB, "   ", fields)).toBe(LIB);
  });

  it("equal ranks keep input order", () => {
    const tied = [{ title: "b x", text: "" }, { title: "a x", text: "" }];
    expect(rankByQuery(tied, "x", (s) => ({ names: [s.title] })).map((s) => s.title)).toEqual(["b x", "a x"]);
  });
});

describe("queryRank", () => {
  it.each<[string[], string, number | undefined, number]>([
    [["th"], "th", undefined, 0],
    [["thank you"], "th", undefined, 10001],
    [["tip thank"], "th", undefined, 10002],
    [["birthday"], "th", undefined, 20003],
    [["birthday thanks"], "th", undefined, 10002],
    [["", "the next"], "th", undefined, 10005],
    [["", "the next"], "th", 1, 20005],
    [["birthday", "th"], "th", 2, 4],
    [["x", "y"], "th", undefined, -1],
    [["über-thing"], "th", undefined, 10002],
    [["naïvethe"], "th", undefined, 20003],
  ])("%j %s keys=%s → %i", (f, q, keys, want) => expect(queryRank({ names: f.slice(0, keys), rest: keys === undefined ? [] : f.slice(keys) }, q)).toBe(want));

  it.each<[number, boolean]>([[0, true], [10002, true], [20003, false], [-1, false]])("isStrong(%i) %s", (r, want) =>
    expect(isStrong(r)).toBe(want));
});

describe("filterByQuery", () => {
  it.each<[string, string[]]>([
    ["th", ["Tip thank-you"]],
    ["ust", ["Gym selfie lead-in", "Tip thank-you", "Custom"]],
  ])("%s: same strong cut, input order kept", (q, want) => {
    expect(filterByQuery(LIB, q, fields, true).map((s) => s.title)).toEqual(want);
  });
});

it("needleOf trims and lowercases", () => expect(needleOf("  Fm ")).toBe("fm"));
