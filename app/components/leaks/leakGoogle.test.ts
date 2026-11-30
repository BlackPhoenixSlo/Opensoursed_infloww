import { describe, expect, it } from "vitest";

import {
  driftStep, DRIFT_HOLD_MS, favicon, imageTiles, googleReducer, googleStart, isRevealed, leakLine, stripLine,
  type Drift, type GoogleAction, type GoogleState,
} from "./leakGoogle";
import type { Tile } from "./leakPreview";

const tile = (key: string, over: Partial<Tile> = {}): Tile => ({
  key, leakId: key, accountId: "acc-a", site: "fapdump.example", title: key, url: `https://fapdump.example/${key}`,
  kind: "Image set", pill: "live", pillTip: undefined, seen: "", thumb: true, vertical: "images", ...over,
});

const S = googleStart("mia vale", "hover");

it.each([["off", true], ["hover", false], ["constant", false]] as const)("blur setting %s starts Reveal all at %s", (blur, all) => {
  expect(googleStart("q", blur).all).toBe(all);
});

describe("googleReducer", () => {
  it.each<[string, GoogleState, GoogleAction, GoogleState]>([
    ["Reveal all reveals every tile", S, { type: "revealAll" }, { ...S, all: true }],
    ["Hide all clears single flips", { ...S, all: true, flips: { a: false } }, { type: "revealAll" }, { ...S, all: false, flips: {} }],
    ["blur on clears Reveal all and flips, keeps tab and query", { ...S, blur: "off", all: true, flips: { a: true }, tab: "videos" }, { type: "sync", blur: "hover", query: S.seed }, { ...S, tab: "videos" }],
    ["hover to constant resets revealed tiles", { ...S, all: true, flips: { a: true } }, { type: "sync", blur: "constant", query: S.seed }, { ...S, blur: "constant" }],
    ["blur off reveals all, clears flips", { ...S, flips: { a: false } }, { type: "sync", blur: "off", query: S.seed }, { ...S, blur: "off", all: true }],
    ["a tile flips on its own", S, { type: "flip", key: "a" }, { ...S, flips: { a: true } }],
    ["a tile hides under Reveal all", { ...S, all: true }, { type: "flip", key: "a" }, { ...S, all: true, flips: { a: false } }],
    ["a tile flips back", { ...S, flips: { a: true } }, { type: "flip", key: "a" }, { ...S, flips: { a: false } }],
    ["tab", S, { type: "tab", tab: "videos" }, { ...S, tab: "videos" }],
    ["query typed", S, { type: "query", query: "mia" }, { ...S, query: "mia", typed: true }],
    ["query cleared", S, { type: "query", query: "" }, { ...S, query: "", typed: true }],
    ["identity arriving reseeds an untouched box", S, { type: "sync", blur: "hover", query: "miavale nude" }, { ...S, seed: "miavale nude", query: "miavale nude" }],
    ["a typed query survives a reseed", { ...S, query: "x", typed: true }, { type: "sync", blur: "hover", query: "miavale nude" }, { ...S, seed: "miavale nude", query: "x", typed: true }],
    ["a new seed and blur apply together", { ...S, flips: { a: true } },
      { type: "sync", blur: "off", query: "new" }, { ...S, blur: "off", all: true, flips: {}, query: "new", seed: "new" }],
    ["a new seed alone preserves flips", { ...S, flips: { a: true } },
      { type: "sync", blur: "hover", query: "new" }, { ...S, flips: { a: true }, query: "new", seed: "new" }],
  ])("%s", (_label, state, action, want) => {
    expect(googleReducer(state, action)).toEqual(want);
  });

  it.each<[Pick<GoogleState, "all" | "flips">, boolean]>([
    [{ all: false, flips: {} }, false],
    [{ all: true, flips: {} }, true],
    [{ all: true, flips: { a: false } }, false],
    [{ all: false, flips: { a: true } }, true],
  ])("isRevealed %j -> %s", (s, want) => {
    expect(isRevealed(s, "a")).toBe(want);
  });
});

it("keeps image and site previews out of the video vertical", () => {
  const tiles = [tile("i"), tile("v", { vertical: "videos" }), tile("s", { vertical: "site" })];
  expect(imageTiles(tiles).map((t) => t.key)).toEqual(["i", "s"]);
});

describe("lines", () => {
  it.each<[string, Tile[], boolean, string]>([
    ["counts live", [tile("a"), tile("b", { pill: "cached" }), tile("c")], false, "3 image results are Leaks · 2 live"],
    ["one", [tile("a", { pill: "gone" })], false, "1 image result is a Leak · 0 live"],
    ["more to load", [tile("a")], true, "1+ image results are Leaks · 1 live"],
  ])("leakLine %s", (_l, tiles, more, want) => {
    expect(leakLine(tiles, more)).toBe(want);
  });

  it("stripLine counts Creators, never ranks", () => {
    expect(stripLine([tile("a"), tile("b", { accountId: "acc-c" }), tile("c")])).toBe("Latest 3 results across 2 Creators");
    expect(stripLine([tile("a")])).toBe("Latest 1 result across 1 Creator");
  });
});

describe("favicon", () => {
  it("first letter, stable colour", () => {
    expect(favicon("www.fapdump.example").letter).toBe("F");
    expect(favicon("t.me/...").letter).toBe("T");
    expect(favicon("fapdump.example").color).toBe(favicon("fapdump.example").color);
  });
});

describe("driftStep", () => {
  const D: Drift = { x: 10, dir: 1, holdUntil: 0 };
  it.each<[string, Drift, number, number, number, Drift]>([
    ["drifts 24 px/s", D, 100, 500, 1000, { x: 22, dir: 1, holdUntil: 0 }],
    ["holds", { ...D, holdUntil: 2000 }, 100, 500, 1000, { ...D, holdUntil: 2000 }],
    ["turns at the end and holds", { ...D, x: 99 }, 100, 500, 1000, { x: 100, dir: -1, holdUntil: 1000 + DRIFT_HOLD_MS }],
    ["turns at the start", { x: 1, dir: -1, holdUntil: 0 }, 100, 500, 1000, { x: 0, dir: 1, holdUntil: 1000 + DRIFT_HOLD_MS }],
    ["nothing to scroll", D, 0, 500, 1000, D],
  ])("%s", (_l, d, max, dt, now, want) => {
    expect(driftStep(d, max, dt, now)).toEqual(want);
  });
});
