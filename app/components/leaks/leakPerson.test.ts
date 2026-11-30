import { describe, expect, it } from "vitest";

import { clearExhausted, exhaustedSnapshot, meanChroma, personLike, setExhausted, setVerdict, SKIN_MIN, skinShare, subscribeVerdicts, verdictOf, verdictSnapshot } from "./leakPerson";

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

it("publishes immutable exhaustion snapshots only when the affected keys change", () => {
  let changes = 0;
  const off = subscribeVerdicts(() => { changes++; });
  try {
    setExhausted("strip-thumb", true);
    const failed = exhaustedSnapshot();
    expect(failed.has("strip-thumb")).toBe(true);
    setExhausted("strip-thumb", true);
    expect(exhaustedSnapshot()).toBe(failed);
    setExhausted("other-thumb", true);
    clearExhausted(["strip-thumb", "unknown-thumb"]);
    expect(failed.has("strip-thumb")).toBe(true);
    expect(exhaustedSnapshot()).toEqual(new Set(["other-thumb"]));
    clearExhausted(["strip-thumb"]);
    setExhausted("other-thumb", false);
    expect(exhaustedSnapshot().size).toBe(0);
    expect(changes).toBe(4);
  } finally {
    off();
    clearExhausted(["strip-thumb", "other-thumb"]);
  }
});
