import { describe, expect, it } from "vitest";

import { bestFirst, meanChroma, personLike, setVerdict, SKIN_MIN, skinShare, subscribeVerdicts, verdictOf, verdictSnapshot, type Verdict } from "./leakPerson";

const fill = (n: number, rgba: [number, number, number, number]) => new Uint8ClampedArray(Array.from({ length: n }, () => rgba).flat());
const mix = (...parts: Uint8ClampedArray[]) => new Uint8ClampedArray(parts.flatMap((p) => [...p]));

const SKIN: [number, number, number, number] = [224, 172, 140, 255];

describe("skinShare", () => {
  it.each<[string, Uint8ClampedArray, number]>([
    ["skin", fill(16, SKIN), 1],
    ["gray", fill(16, [128, 128, 128, 255]), 0],
    ["blue", fill(16, [40, 70, 200, 255]), 0],
    ["purple on black", mix(fill(8, [230, 60, 230, 255]), fill(8, [0, 0, 0, 255])), 0],
    ["beige, r-g under 16", fill(16, [230, 220, 190, 255]), 0],
    ["dark brown, r under 96", fill(16, [90, 60, 40, 255]), 0],
    ["transparent skin", fill(16, [224, 172, 140, 0]), 0],
    ["quarter skin", mix(fill(4, SKIN), fill(12, [128, 128, 128, 255])), 0.25],
    ["empty", new Uint8ClampedArray(0), 0],
  ])("%s -> %s", (_label, px, want) => {
    expect(skinShare(px)).toBeCloseTo(want);
  });
});

describe("meanChroma", () => {
  it.each<[string, Uint8ClampedArray, number]>([
    ["gray", fill(4, [128, 128, 128, 255]), 0],
    ["blue", fill(4, [40, 70, 200, 255]), 160],
    ["half red half gray", mix(fill(2, [200, 0, 0, 255]), fill(2, [9, 9, 9, 255])), 100],
  ])("%s -> %s", (_label, px, want) => {
    expect(meanChroma(px)).toBe(want);
  });
});

describe("personLike", () => {
  it.each<[string, number, number, boolean]>([
    ["no skin, colourful (drawing, game screen)", 0, 25, false],
    ["just under the cutoff", SKIN_MIN - 0.0005, 40, false],
    ["at the cutoff", SKIN_MIN, 40, true],
    ["clothed selfie", 0.05, 30, true],
    ["grayscale photo keeps (skin can't be judged)", 0, 1, true],
  ])("%s", (_label, share, chroma, want) => {
    expect(personLike(share, chroma)).toBe(want);
  });
});

describe("bestFirst", () => {
  const t = (key: string) => ({ key, pill: key.startsWith("L") ? "live" : "cached" });
  const of = (m: Record<string, Verdict>) => (k: string): Verdict => m[k] ?? "unknown";
  it.each<[string, string[], Record<string, Verdict>, string[]]>([
    ["nothing known keeps order", ["a", "b", "c", "d"], {}, ["a", "b", "c", "d"]],
    ["other goes behind person and unknown", ["a", "b", "c", "d"], { a: "other", c: "person" }, ["c", "b", "d", "a"]],
    ["several others keep their order", ["a", "b", "c", "d"], { a: "other", b: "other" }, ["c", "d", "a", "b"]],
    ["Live first among unknown", ["a", "La", "b", "Lb"], {}, ["La", "Lb", "a", "b"]],
    ["person Live, person other pill, unknown Live, unknown, other", ["Lo", "u", "Lu", "p", "Lp"],
      { Lo: "other", p: "person", Lp: "person" }, ["Lp", "p", "Lu", "u", "Lo"]],
    ["a Live other stays behind a non-Live unknown", ["Lo", "u"], { Lo: "other" }, ["u", "Lo"]],
  ])("%s", (_label, keys, m, want) => {
    expect(bestFirst(keys.map(t), of(m)).map((x) => x.key)).toEqual(want);
  });
});

describe("verdict cache", () => {
  it("notifies on change only and reads back", () => {
    let n = 0;
    const off = subscribeVerdicts(() => { n++; });
    setVerdict("k1", "other");
    setVerdict("k1", "other");
    setVerdict("k2", "person");
    off();
    setVerdict("k3", "person");
    expect(n).toBe(2);
    const of = verdictOf(verdictSnapshot());
    expect([of("k1"), of("k2"), of("nope")]).toEqual(["other", "person", "unknown"]);
  });
});
