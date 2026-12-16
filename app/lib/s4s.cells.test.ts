import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap, loadCellMap } from "@/lib/cellMap";
import { routeOf } from "@/lib/cellRoute";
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

it("reads each Creator's S4S profile from its own Cell and overlays Control profile_id", async () => {
  stub((cell) => {
    if (cell === "s02") return json({ live_posting: true, profiles: [{ ...profile("1", [post(11)]), profile_id: 1 }, profile("2", [post(null)])] });
    if (cell === "s03") return json({ live_posting: true, profiles: [{ ...profile("2", [post(22)]), profile_id: 1 }] });
    return json({ live_posting: true, profiles: [{ ...profile("1", [post(null)]), profile_id: 101 }, { ...profile("2", [post(null)]), profile_id: 202 }] });
  });
  const got = await fetchS4SProfiles();
  expect(got.profiles.map((p) => [p.account_id, p.profile_id, p.posts.map((x) => x.id)])).toEqual([["1", 101, [11]], ["2", 202, [22]]]);
  expect(got.control_profile_ids).toEqual({ "1": 101, "2": 202 });
  expect(got.missing).toEqual([]);
  expect(asks.filter(([u]) => u.startsWith("/admin/s4s/profiles")).map(([, c]) => c ?? "ctl").sort()).toEqual(["ctl", "s02", "s03"]);
});

it("marks a down Cell missing while keeping Control profile_id available", async () => {
  stub((cell) => cell === "s03"
    ? new Response("bad gateway", { status: 502 })
    : cell === "s02"
      ? json({ live_posting: false, profiles: [{ ...profile("1", [post(11)]), profile_id: 1 }] })
      : json({ live_posting: false, profiles: [{ ...profile("1", [post(null)]), profile_id: 101 }, { ...profile("2", [post(null)]), profile_id: 202 }] }));
  const got = await fetchS4SProfiles();
  expect(got.profiles.map((p) => [p.account_id, p.profile_id])).toEqual([["1", 101]]);
  expect(got.control_profile_ids).toEqual({ "1": 101, "2": 202 });
  expect(got.missing).toEqual(["s03"]);
});

it("Control down clears profile_id instead of trusting local Cell ids and marks Control missing", async () => {
  stub((cell) => cell === null
    ? new Response("bad gateway", { status: 502 })
    : cell === "s02"
      ? json({ live_posting: true, profiles: [{ ...profile("1", [post(11)]), profile_id: 1 }] })
      : json({ live_posting: true, profiles: [{ ...profile("2", [post(22)]), profile_id: 1 }] }));
  const got = await fetchS4SProfiles();
  expect(got.profiles.map((p) => [p.account_id, p.profile_id])).toEqual([["1", null], ["2", null]]);
  expect(got.missing).toEqual(["s01"]);
});

it("Box media URL names its Creator only", () => {
  document.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  expect(s4sMediaUrl("1", 9)).toBe("/admin/s4s/media/9?account_id=1");
  expect(s4sMediaUrl(null, 9)).toBe("/admin/s4s/media/9");
});

it("Cell media URL: own Creator's id goes to its Cell, a Control mirror id goes to Control", async () => {
  stub(() => json({}));
  await loadCellMap();
  const own = s4sMediaUrl("1", 9)!;
  expect(own).toBe("/admin/s4s/media/9?account_id=1&cell=s02");
  expect(routeOf(own, new Headers())).toBe("account");
  expect(s4sMediaUrl(null, 9)).toBe("/admin/s4s/media/9");
  expect(routeOf(s4sMediaUrl(null, 9), new Headers())).toBe("control");
});

it("Cell media URL fails closed for a Creator the Cell map does not place", async () => {
  expect(s4sMediaUrl("1", 9)).toBeNull();
  stub(() => json({}));
  await loadCellMap();
  expect(s4sMediaUrl("999", 9)).toBeNull();
});
