import { describe, expect, it } from "vitest";

import { crumbs, rowSnippet, searchUrl, seedQuery, serpRows, siteName, videoMeta, videoRows } from "./leakSerp";
import { isVideoLeak } from "./leakTable";
import type { Leak } from "./leakView";

const leak = (id: string, over: Partial<Leak> = {}): Leak => ({
  leak_id: id, url: `https://site.example/${id}`, leak_site: "site.example", kind: "page", sources: [], title: id, pill: "live",
  came_back: false, found_on_first_scan: false, first_seen_at: "2026-11-28T10:00:00Z", last_up_at: null, last_probe_at: null,
  origin_status: null, preview: null, ...over,
});
const NOW = new Date("2026-11-30T12:00:00Z");

describe("leakSerp", () => {
  it.each<[{ username?: string | null } | null, string, string]>([
    [{ username: "aillertse.otos" }, "Star", "aillertse.otos nude"],
    [{ username: " @tianaaxrose " }, "Tiana", "tianaaxrose nude"],
    [{ username: "" }, "Tiana Rose", "Tiana Rose nude"],
    [{ username: null }, "Tiana", "Tiana nude"],
    [null, "Mia", "Mia nude"],
    [null, "  ", ""],
  ])("seedQuery %j %s -> %s", (identity, name, want) => {
    expect(seedQuery(identity, name)).toBe(want);
  });

  it.each<[string, Parameters<typeof searchUrl>[1], string]>([
    ["mia vale nude", "all", "https://www.google.com/search?safe=off&q=mia%20vale%20nude"],
    [" mia ", "images", "https://www.google.com/search?safe=off&tbm=isch&q=mia"],
    ["a&b", "videos", "https://www.google.com/search?safe=off&tbm=vid&q=a%26b"],
  ])("searchUrl %s %s", (q, tab, want) => {
    expect(searchUrl(q, tab)).toBe(want);
  });

  it.each<[string, string]>([
    ["https://fapello.example/mia-vale/12/", "https://fapello.example › mia-vale › 12"],
    ["https://tube.example/videos/a/b/c/d", "https://tube.example › videos › a › b"],
    ["https://x.example/", "https://x.example"],
    ["https://x.example/caf%C3%A9", "https://x.example › café"],
    ["https://x.example/%E0%A4%A", "https://x.example › %E0%A4%A"],
    ["not a url", "not a url"],
  ])("crumbs %s", (url, want) => {
    expect(crumbs(url)).toBe(want);
  });

  it.each<[string, string]>([["www.erome.example", "Erome"], ["fapello.example", "Fapello"], ["", ""]])("siteName %s", (s, want) => {
    expect(siteName(s)).toBe(want);
  });

  it.each<[Parameters<typeof isVideoLeak>[0], boolean]>([
    [{ preview: { vertical: "videos", seen_at: "" }, page_kind: null }, true],
    [{ preview: null, page_kind: "video" }, true],
    [{ preview: { vertical: "images", seen_at: "" }, page_kind: "image" }, false],
    [{ preview: null }, false],
  ])("isVideoLeak %j -> %s", (l, want) => {
    expect(isVideoLeak(l)).toBe(want);
  });

  it("serpRows omits only media shown in the carousel", () => {
    const rows = [leak("a"), leak("b", { kind: "media" }), leak("c", { kind: "mega" }), leak("d", { kind: "media" })];
    expect(serpRows(rows, new Set(["b"])).map((l) => l.leak_id)).toEqual(["a", "c", "d"]);
  });

  it("videoRows keeps Google Videos and video pages", () => {
    const rows = [leak("a", { page_kind: "video" }), leak("b"), leak("c", { preview: { vertical: "videos", seen_at: "" } })];
    expect(videoRows(rows).map((l) => l.leak_id)).toEqual(["a", "c"]);
  });

  it.each<[Partial<Leak>, string]>([
    [{}, "Page · First seen 28 Nov"],
    [{ page_kind: "video" }, "Video · First seen 28 Nov"],
    [{ found_on_first_scan: true, kind: "mega" }, "Folder · Found on first scan · 28 Nov"],
  ])("rowSnippet %j", (over, want) => {
    expect(rowSnippet(leak("a", over), NOW, "UTC")).toBe(want);
  });

  it("videoMeta", () => {
    expect(videoMeta(leak("a", { leak_site: "www.erome.example" }), NOW, "UTC")).toBe("Erome · 28 Nov");
  });
});
