import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { fetchS4SProfiles, s4sMediaUrl, type S4SProfile } from "@/lib/s4s";

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

const profile = (account_id: string, posts: S4SProfile["posts"]): S4SProfile => ({
  account_id, profile_id: Number(account_id), opted_in: true, discovery_visible: true, daily_limit: 1,
  display_name: `Creator ${account_id}`, username: `c${account_id}`, avatar_url: null, posts,
});
const post = (id: number | null) => ({ id, caption: `p${id}`, is_primary: true, media: [{ id: 9, media_type: "photo" as const, vault_media_id: 5 }] });

let asks: [string, string | null][] = [];

function stub(cellAnswer: (cell: string | null) => Response) {
  asks = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const url = String(input);
    const cell = new Headers(init?.headers).get("X-Cell-Id");
    asks.push([url, cell]);
    if (url.startsWith("/auth/actor")) return json({ ok: true });
    if (url.startsWith("/auth/cells")) {
      return json({ actor: "u", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
        accounts: [{ platform: "onlyfans", account_id: "1", cell: "s02" }, { platform: "onlyfans", account_id: "2", cell: "s03" }] });
    }
    return cellAnswer(cell);
  }));
}

beforeEach(() => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
});

afterEach(() => {
  document.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  vi.unstubAllGlobals();
});

it("reads each Creator's S4S profile from its own Cell, owning Cell wins", async () => {
  stub((cell) => {
    if (cell === "s02") return json({ live_posting: true, profiles: [profile("1", [post(11)]), profile("2", [post(null)])] });
    if (cell === "s03") return json({ live_posting: true, profiles: [profile("2", [post(22)])] });
    return json({ live_posting: true, profiles: [profile("1", [post(null)]), profile("2", [post(null)])] });
  });
  const got = await fetchS4SProfiles();
  expect(got.profiles.map((p) => [p.account_id, p.posts.map((x) => x.id)])).toEqual([["1", [11]], ["2", [22]]]);
  expect(got.missing).toEqual([]);
  expect(asks.filter(([u]) => u.startsWith("/admin/s4s/profiles")).map(([, c]) => c).sort()).toEqual(["s02", "s03"]);
});

it("marks a down Cell missing instead of dropping it silently", async () => {
  stub((cell) => cell === "s03"
    ? new Response("bad gateway", { status: 502 })
    : json({ live_posting: false, profiles: [profile("1", [post(11)])] }));
  const got = await fetchS4SProfiles();
  expect(got.profiles.map((p) => p.account_id)).toEqual(["1"]);
  expect(got.missing).toEqual(["s03"]);
});

it("media URL names its Creator so the front door can route it", () => {
  expect(s4sMediaUrl("1", 9)).toBe("/admin/s4s/media/9?account_id=1");
  expect(s4sMediaUrl(null, 9)).toBe("/admin/s4s/media/9");
});
