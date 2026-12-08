import { describe, expect, it } from "vitest";

import { picRatingRows, probsLine } from "./picRating";

const FIELDS = {
  length_band: "6-7in", girth: "unclear", circumcised: "uncut", state: "soft", balls: "not_visible",
  pubes: "natural", stands_out: ["veins", "big_head"], photo_quality: "ok",
};

describe("picRatingRows", () => {
  it.each<[string, Parameters<typeof picRatingRows>[0], [string, string][]]>([
    ["nothing", null, []],
    ["no bucket", { bucket: null, desc: "x" }, []],
    ["legacy record", { bucket: "nice", desc: "a soft one" }, [["Score", "nice"], ["Description", "a soft one"]]],
    ["full record", { bucket: "nice", desc: "d", score: 8.5, fields: FIELDS }, [
      ["Score", "8.5/10 · nice"], ["Est. length", "6-7 in (est.)"], ["Girth", "unclear"], ["Cut / uncut", "uncut"],
      ["Hard / soft", "soft"], ["Balls", "not visible"], ["Pubes", "natural"], ["Stands out", "veins, big head"],
      ["Photo", "ok"], ["Description", "d"],
    ]],
    ["drawer string stands_out, missing keys", { bucket: "big", desc: null, score: 9, fields: { stands_out: "none", length_band: "unclear" } }, [
      ["Score", "9/10 · big"], ["Est. length", "unclear"], ["Girth", "unclear"], ["Cut / uncut", "unclear"],
      ["Hard / soft", "unclear"], ["Balls", "unclear"], ["Pubes", "unclear"], ["Stands out", "none"], ["Photo", "unclear"],
    ]],
    ["empty stands_out list", { bucket: "cute", desc: null, score: 8, fields: { stands_out: [] } }, [
      ["Score", "8/10 · cute"], ["Est. length", "unclear"], ["Girth", "unclear"], ["Cut / uncut", "unclear"],
      ["Hard / soft", "unclear"], ["Balls", "unclear"], ["Pubes", "unclear"], ["Stands out", "unclear"], ["Photo", "unclear"],
    ]],
  ])("%s", (_n, r, want) => {
    expect(picRatingRows(r)).toEqual(want);
  });
});

describe("probsLine", () => {
  it.each<[string, Record<string, number> | null, string | null]>([
    ["none", null, null],
    ["empty", {}, null],
    ["top three, high first", { cute: 0.32, nice: 0.4, big: 0.1, unclear: 0.14 }, "nice 0.40, cute 0.32, unclear 0.14"],
  ])("%s", (_n, probs, want) => {
    expect(probsLine(probs)).toBe(want);
  });
});
