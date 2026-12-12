import { afterEach, describe, expect, it } from "vitest";

import { golden } from "@/app/creators/leaks/leakPageHarness";
import { dropStoredCaches } from "@/lib/storageSync";

import {
  bestFirst, createThumbQueue, MIXED_LABEL, PREVIEW_LABEL, SITE_LABEL, STRIP_MAX, tileLabel, tilesLabel, previewTiles, stepTile, stripTiles, visibleStripTiles, thumbSrc, thumbState, TILE_START, tileReducer, tileView,
  type ThumbState, type TileAction, type TileState,
} from "./leakPreview";
import type { Verdict } from "./leakPerson";
import type { Leak, LeakPill } from "./leakView";

const CREATOR_LEAKS: Leak[] = golden("creator_leaks").leaks;
const MEDIA = CREATOR_LEAKS.find((l) => l.preview)!;
const NOW = new Date("2026-11-28T10:00:00Z");
const TZ = "UTC";

const media = (id: string, seen: string | null, first = "2026-11-20T00:00:00Z", over: Partial<Leak> = {}): Leak => ({
  ...MEDIA, leak_id: id, first_seen_at: first, preview: seen ? { vertical: "images", seen_at: seen } : null, ...over,
});

describe("createThumbQueue", () => {
  it.each([
    ["FIFO after release", [0], [0, 1], [0, 1, 2]],
    ["cancel a queued request", [1, 0], [0, 2], [0, 2, 3]],
    ["release is idempotent", [0, 0], [0, 1], [0, 1, 2]],
  ] as const)("%s", (_, order, next, final) => {
    const queue = createThumbQueue(1);
    const started: number[] = [];
    const releases = [0, 1, 2, 3].map((id) => queue(() => started.push(id)));
    expect(started).toEqual([0]);
    for (const id of order) releases[id]();
    expect(started).toEqual(next);
    releases[started[1]]();
    expect(started).toEqual(final);
  });
});

describe("thumbState", () => {
  it.each<[boolean, boolean, ThumbState]>([
    [false, false, "placeholder"],
    [false, true, "placeholder"],
    [true, false, "blurred"],
    [true, true, "clear"],
  ])("previews %s, revealed %s -> %s", (previews, revealed, want) => {
    expect(thumbState(previews, revealed)).toBe(want);
  });
});

describe("previewTiles", () => {
  it("does not claim leak-site previews are visible on Google", () => {
    const [tile] = previewTiles([media("site", "2026-11-27T00:00:00Z", undefined, {
      pill: "not_checked", preview: { vertical: "site", seen_at: "2026-11-27T00:00:00Z" },
    })], "acc-a", NOW, TZ);
    expect(tile).toMatchObject({ pill: "not_checked", pillTip: undefined });
  });


  it("keeps only Leaks with a preview, newest seen_at first, then first_seen_at", () => {
    const leaks = [
      media("a", "2026-11-25T00:00:00Z"),
      media("b", null),
      media("c", "2026-11-27T00:00:00Z", "2026-11-01T00:00:00Z"),
      media("d", "2026-11-27T00:00:00Z", "2026-11-05T00:00:00Z"),
      { ...CREATOR_LEAKS.find((l) => l.kind === "page")!, preview: null },
    ];
    expect(previewTiles(leaks, "acc-a", NOW, TZ).map((t) => t.leakId)).toEqual(["d", "c", "a"]);
  });

  it("the golden media Leak reads its site, title, pill and the seen line", () => {
    const [t] = previewTiles(CREATOR_LEAKS, "acc-a", NOW, TZ);
    expect(t).toMatchObject({
      leakId: "lk_0005", accountId: "acc-a", site: "example-leaks.test", title: "miavale set 2", pill: "live",
      url: "https://pics.example-leaks.test/miavale/set-2", seen: "Seen in Google Images · 27 Nov", thumb: true, vertical: "images",
    });
  });

  it.each([
    ["not_checked", "live"],
    ["cached", "cached"],
    ["gone", "gone"],
    ["listed", "listed"],
    ["live", "live"],
  ] as const)("a tile with a preview and pill %s reads %s", (pill, want) => {
    const [t] = previewTiles([media("p", "2026-11-27T00:00:00Z", undefined, { pill })], "acc-a", NOW, TZ);
    expect(t.pill).toBe(want);
  });

  it("videos read Google Videos, and an empty title falls back to the url", () => {
    const [t] = previewTiles([media("v", "2026-11-27T00:00:00Z", undefined, { title: "", preview: { vertical: "videos", seen_at: "2026-11-27T00:00:00Z" } })], "acc-a", NOW, TZ);
    expect([t.seen, t.title, t.vertical]).toEqual(["Seen in Google Videos · 27 Nov", MEDIA.url, "videos"]);
  });

  it("a seen_at that does not parse drops the date, never prints raw text", () => {
    const [t] = previewTiles([media("bad", "not a date")], "acc-a", NOW, TZ);
    expect(t.seen).toBe("Seen in Google Images");
  });

  it("a Leak's own account_id wins over the drill-in's Creator", () => {
    const [t] = previewTiles([media("x", "2026-11-27T00:00:00Z", undefined, { account_id: "acc-c" })], "acc-a", NOW, TZ);
    expect([t.accountId, t.key]).toEqual(["acc-c", "acc-c:x"]);
  });
});

describe("stripTiles", () => {
  const names = { "acc-a": "Creator A", "acc-c": "Creator C" };
  it("caps at 24, newest seen_at first, each naming its Creator", () => {
    const rows = Array.from({ length: 30 }, (_, i) =>
      media(`m${i}`, new Date(Date.UTC(2026, 9, 1 + i)).toISOString(), undefined, { account_id: i % 2 ? "acc-c" : "acc-a" }));
    const unknown = () => "unknown" as const;
    const tiles = visibleStripTiles(stripTiles(rows, names, NOW, TZ, unknown), unknown, new Set());
    expect(tiles).toHaveLength(STRIP_MAX);
    expect(STRIP_MAX).toBe(24);
    expect(tiles.map((t) => t.leakId)).toEqual(Array.from({ length: 24 }, (_, i) => `m${29 - i}`));
    expect(tiles.map((t) => t.creator)).toEqual(tiles.map((t) => names[t.accountId as keyof typeof names]));
  });

  it("rotates Creators: each round takes every Creator's next newest, so one busy Creator never crowds the rest out", () => {
    const three = { ...names, "acc-d": "Creator D" };
    const day = (d: number) => new Date(Date.UTC(2026, 10, d)).toISOString();
    const rows = [
      ...Array.from({ length: 6 }, (_, i) => media(`a${i}`, day(20 + i), undefined, { account_id: "acc-a" })),
      media("c0", day(10), undefined, { account_id: "acc-c" }),
      media("c1", day(9), undefined, { account_id: "acc-c" }),
      media("d0", day(5), undefined, { account_id: "acc-d" }),
    ];
    expect(stripTiles(rows, three, NOW, TZ, () => "unknown").map((t) => t.leakId)).toEqual(["a5", "c0", "d0", "a4", "c1", "a3", "a2", "a1", "a0"]);
  });

  it("the rotation stops at STRIP_MAX mid-round", () => {
    const many = Object.fromEntries(Array.from({ length: 10 }, (_, i) => [`acc-${i}`, `Creator ${i}`]));
    const rows = Array.from({ length: 10 }, (_, c) => Array.from({ length: 5 }, (_, n) =>
      media(`c${c}n${n}`, new Date(Date.UTC(2026, 10, 25 - n, c)).toISOString(), undefined, { account_id: `acc-${c}` }))).flat();
    const tiles = visibleStripTiles(stripTiles(rows, many, NOW, TZ, () => "unknown"), () => "unknown", new Set());
    expect(tiles).toHaveLength(STRIP_MAX);
    const round = (n: number) => Array.from({ length: 10 }, (_, c) => `c${9 - c}n${n}`);
    expect(tiles.map((t) => t.leakId)).toEqual([...round(0), ...round(1), ...round(2).slice(0, 4)]);
  });

  it.each([15, 30])("every one of %s Creators gets a tile, past STRIP_MAX when needed", (n) => {
    const many = Object.fromEntries(Array.from({ length: n }, (_, i) => [`acc-${i}`, `Creator ${i}`]));
    const rows = Array.from({ length: n }, (_, c) => Array.from({ length: c === 0 ? 30 : 2 }, (_, k) =>
      media(`c${c}n${k}`, new Date(Date.UTC(2026, 10, 25, 0, c, k)).toISOString(), undefined, { account_id: `acc-${c}` }))).flat();
    const tiles = visibleStripTiles(stripTiles(rows, many, NOW, TZ, () => "unknown"), () => "unknown", new Set());
    expect(tiles).toHaveLength(Math.max(STRIP_MAX, n));
    expect(new Set(tiles.map((t) => t.creator))).toEqual(new Set(Object.values(many)));
  });

  it("drops rows with no preview, no account or a Creator not in view", () => {
    const rows = [
      media("ok", "2026-11-27T00:00:00Z", undefined, { account_id: "acc-a" }),
      media("np", null, undefined, { account_id: "acc-a" }),
      media("na", "2026-11-27T00:00:00Z"),
      media("hidden", "2026-11-27T00:00:00Z", undefined, { account_id: "acc-z" }),
    ];
    expect(stripTiles(rows, names, NOW, TZ, () => "unknown").map((t) => t.leakId)).toEqual(["ok"]);
  });

  it("a non-person photo is dropped past round one; a Creator with only non-person photos keeps one slot", () => {
    const three = { ...names, "acc-d": "Creator D" };
    const day = (d: number) => new Date(Date.UTC(2026, 10, d)).toISOString();
    const rows = [
      media("a1", day(20), undefined, { account_id: "acc-a" }),
      media("a0", day(19), undefined, { account_id: "acc-a" }),
      media("c1", day(18), undefined, { account_id: "acc-c" }),
      media("c0", day(17), undefined, { account_id: "acc-c" }),
      media("d1", day(16), undefined, { account_id: "acc-d" }),
      media("d0", day(15), undefined, { account_id: "acc-d" }),
    ];
    const other = new Set(["acc-a:a1", "acc-c:c1", "acc-d:d1", "acc-d:d0"]);
    const verdict = (k: string): Verdict => (other.has(k) ? "other" : "unknown");
    expect(visibleStripTiles(stripTiles(rows, three, NOW, TZ, verdict), verdict, new Set()).map((t) => t.leakId)).toEqual(["a0", "c0", "d1"]);
  });

  it("keeps qualifying photos in order as verdicts arrive and fills exhausted slots", () => {
    const rows = Array.from({ length: 25 }, (_, i) => media(`a${i}`, NOW.toISOString(), undefined, { account_id: "acc-a" }));
    const ordered = stripTiles(rows, names, NOW, TZ, () => "unknown");
    const first = visibleStripTiles(ordered, () => "unknown", new Set());
    const verdict = (k: string): Verdict => k === first[3].key ? "person" : "unknown";
    expect(visibleStripTiles(ordered, verdict, new Set([first[0].key]))).toEqual(ordered.slice(1));
  });

  it("backfills a failed first-round tile before the next round", () => {
    const rows = ["a1", "c1", "a2", "c2"].map((id) =>
      media(id, NOW.toISOString(), undefined, { account_id: `acc-${id[0]}` }));
    const unknown = () => "unknown" as const;
    const ordered = stripTiles(rows, names, NOW, TZ, unknown);
    expect(visibleStripTiles(ordered, unknown, new Set(["acc-c:c1"])).map((tile) => tile.leakId))
      .toEqual(["a1", "c2", "a2"]);
  });

  describe("Live first within each Creator", () => {
    const day = (d: number) => new Date(Date.UTC(2026, 10, d)).toISOString();
    const at = (id: string, d: number, account: string, pill: Leak["pill"]) => media(id, day(d), undefined, { account_id: account, pill });
    it.each<[string, Leak[], Record<string, Verdict>, string[]]>([
      ["an older Live beats a newer Cached", [at("a1", 20, "acc-a", "cached"), at("a0", 19, "acc-a", "live")], {}, ["a0", "a1"]],
      ["not checked counts as Live", [at("a1", 20, "acc-a", "gone"), at("a0", 19, "acc-a", "not_checked")], {}, ["a0", "a1"]],
      ["each Creator leads with its Live", [at("a1", 20, "acc-a", "cached"), at("a0", 19, "acc-a", "live"),
        at("c1", 18, "acc-c", "gone"), at("c0", 17, "acc-c", "live")], {}, ["a0", "c0", "a1", "c1"]],
      ["person Live, unknown Live, then cached", [at("u", 24, "acc-a", "cached"), at("uL", 23, "acc-a", "live"),
        at("p", 22, "acc-a", "cached"), at("pL", 21, "acc-a", "live")], { "acc-a:p": "person", "acc-a:pL": "person" }, ["pL", "uL", "p", "u"]],
      ["a Live non-person photo still drops past round one", [at("oL", 20, "acc-a", "live"), at("u", 19, "acc-a", "cached")],
        { "acc-a:oL": "other" }, ["u"]],
    ])("%s", (_, rows, m, want) => {
      const of = (key: string) => m[key] ?? "unknown";
      expect(visibleStripTiles(stripTiles(rows, names, NOW, TZ, of), of, new Set()).map((t) => t.leakId)).toEqual(want);
    });
  });
});

describe("bestFirst", () => {
  const t = (key: string) => ({ key, pill: (key.startsWith("L") ? "live" : "cached") as LeakPill });
  const of = (m: Record<string, Verdict>) => (k: string): Verdict => m[k] ?? "unknown";
  it.each<[string, string[], Record<string, Verdict>, string[]]>([
    ["nothing known keeps order", ["a", "b", "c", "d"], {}, ["a", "b", "c", "d"]],
    ["other goes behind person and unknown", ["a", "b", "c", "d"], { a: "other", c: "person" }, ["c", "b", "d", "a"]],
    ["several others keep their order", ["a", "b", "c", "d"], { a: "other", b: "other" }, ["c", "d", "a", "b"]],
    ["Live first among unknown", ["a", "La", "b", "Lb"], {}, ["La", "Lb", "a", "b"]],
    ["person Live, unknown Live, then cached and other", ["Lo", "u", "Lu", "p", "Lp"],
      { Lo: "other", p: "person", Lp: "person" }, ["Lp", "Lu", "p", "u", "Lo"]],
    ["a Live other stays behind a non-Live unknown", ["Lo", "u"], { Lo: "other" }, ["u", "Lo"]],
  ])("%s", (_label, keys, m, want) => {
    expect(bestFirst(keys.map(t), of(m)).map((x) => x.key)).toEqual(want);
  });
});

describe("stepTile", () => {
  const tiles = ["a", "b", "c"].map((key) => ({ key }));
  it.each<[string, string, 1 | -1, string | null]>([
    ["next", "a", 1, "b"],
    ["previous", "b", -1, "a"],
    ["wraps forward", "c", 1, "a"],
    ["wraps back", "a", -1, "c"],
    ["a tile gone from the strip restarts at the first", "z", 1, "a"],
  ])("%s", (_, key, dir, want) => {
    expect(stepTile(tiles, key, dir)?.key ?? null).toBe(want);
  });
  it("an empty strip has nothing to step to", () => expect(stepTile([], "a", 1)).toBeNull());
});

describe("thumbSrc", () => {
  it.each([
    [null, "/admin/leaks/watches/acc-a/leaks/lk_0005/thumb"],
    ["acc-b", "/admin/leaks/watches/acc-a/leaks/lk_0005/thumb?account_id=acc-b"],
  ])("scope %s -> %s", (scope, want) => {
    expect(thumbSrc({ accountId: "acc-a", leakId: "lk_0005" }, scope)).toBe(want);
  });

  afterEach(() => {
    window.localStorage.clear();
    dropStoredCaches();
  });

  it("a share token rides along", () => {
    window.localStorage.setItem("chatterly:share_token", "share-tok");
    dropStoredCaches();
    expect(thumbSrc({ accountId: "acc-a", leakId: "lk_0005" }, "acc-b"))
      .toBe("/admin/leaks/watches/acc-a/leaks/lk_0005/thumb?account_id=acc-b&t=share-tok");
  });
});

describe("tileReducer", () => {
  it.each<[string, TileState, TileAction, TileState]>([
    ["a first error waits to retry", TILE_START, { type: "error" }, { phase: "waiting" }],
    ["the wait ends in one retry", { phase: "waiting" }, { type: "retry" }, { phase: "retry" }],
    ["a retry before any error does nothing", TILE_START, { type: "retry" }, TILE_START],
    ["an error while waiting does nothing", { phase: "waiting" }, { type: "error" }, { phase: "waiting" }],
    ["the retry failing latches", { phase: "retry" }, { type: "error" }, { phase: "failed" }],
    ["a failed tile ignores retries", { phase: "failed" }, { type: "retry" }, { phase: "failed" }],
  ])("%s", (_label, state, action, want) => {
    expect(tileReducer(state, action)).toEqual(want);
  });
});

describe("tileView", () => {
  const IMG = { image: true, attempt: 0, hidden: false, checking: false } as const;
  const BLUR = { ...IMG, blurred: true, pressed: false, label: "Reveal" } as const;
  it.each<[string, TileState, boolean, boolean, ReturnType<typeof tileView>]>([
    ["no thumb (previews off or none yet)", TILE_START, false, true, { image: false, failed: false }],
    ["hidden blurs", TILE_START, true, false, BLUR],
    ["revealed reads Hide, pressed", TILE_START, true, true, { ...IMG, blurred: false, pressed: true, label: "Hide" }],
    ["waiting hides the broken image", { phase: "waiting" }, true, false, { ...BLUR, hidden: true }],
    ["the retry is a fresh image", { phase: "retry" }, true, false, { ...BLUR, attempt: 1 }],
    ["failed", { phase: "failed" }, true, true, { image: false, failed: true }],
  ])("%s", (_label, state, thumb, revealed, want) => {
    expect(tileView(state, thumb, revealed, "person")).toEqual(want);
  });

  it.each<[string, boolean, Verdict, ReturnType<typeof tileView>]>([
    ["unknown loads but stays invisible until classified", true, "unknown", { ...BLUR, checking: true }],
    ["person shows", true, "person", BLUR],
    ["other drops the image, keeps the tile", true, "other", { image: false, failed: false }],
    ["no thumb ignores the verdict", false, "unknown", { image: false, failed: false }],
  ])("%s", (_label, thumb, verdict, want) => {
    expect(tileView(TILE_START, thumb, false, verdict)).toEqual(want);
  });

  it("the label says the image may be unrelated", () => {
    expect(PREVIEW_LABEL).toBe("Google preview · image may be unrelated");
  });
});

describe("leak-site images sit beside Google previews", () => {
  const site = (id: string, seen: string, host = "thefap.test") =>
    media(id, null, "2026-11-20T00:00:00Z", { kind: "page", leak_site: host, preview: { vertical: "site", seen_at: seen } });

  it("Google previews first, then site images, each newest first; site tiles read Seen on <site>", () => {
    const tiles = previewTiles([site("s1", "2026-11-28T09:00:00Z"), media("g1", "2026-11-01T00:00:00Z"),
      site("s2", "2026-11-28T08:00:00Z", "fapello.test"), media("g2", "2026-11-02T00:00:00Z")], "acc", NOW, TZ);
    expect(tiles.map((t) => t.leakId)).toEqual(["g2", "g1", "s1", "s2"]);
    expect(tiles[2]).toMatchObject({ vertical: "site", thumb: true, kind: "Page", seen: "Seen on thefap.test · 28 Nov" });
    expect(tiles[0].seen.startsWith("Seen in Google Images")).toBe(true);
  });

  it.each<[string, (string | null)[], string]>([
    ["none", [], PREVIEW_LABEL],
    ["google only", ["images", "videos"], PREVIEW_LABEL],
    ["site only", ["site", "site"], SITE_LABEL],
    ["mixed", ["images", "site"], MIXED_LABEL],
  ])("tilesLabel %s", (_, verticals, want) => {
    expect(tilesLabel(verticals.map((v) => ({ vertical: v as "site" | null })))).toBe(want);
  });

  it("tileLabel per tile", () => {
    expect([tileLabel({ vertical: "site" }), tileLabel({ vertical: "images" }), tileLabel({ vertical: null })])
      .toEqual([SITE_LABEL, PREVIEW_LABEL, PREVIEW_LABEL]);
  });
});
