import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { routeOf } from "@/lib/cellRoute";
import { referralsPerCreator, useReferrals } from "./useReferrals";

const MAP = {
  actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
  accounts: [
    { platform: "onlyfans", account_id: "111", cell: "s02" }, { platform: "onlyfans", account_id: "112", cell: "s02" },
    { platform: "onlyfans", account_id: "221", cell: "s03" },
  ],
};

afterEach(() => {
  document.head.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  vi.unstubAllGlobals();
});

it("2+ Creators in cell mode: one referrals read per Creator on its Cell, failed or unmapped ones unavailable", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  const reads: { url: string; cell: string | null }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    if (url.includes("/auth/cells")) return json(200, MAP);
    if (!url.includes("/admin/stats/referrals")) return json(200, {});
    reads.push({ url, cell: new Headers(init?.headers).get("X-Cell-Id") });
    const account = new URL(url, "http://x").searchParams.get("account_id")!;
    if (account === "112") return json(409, { detail: { error: "not_owner" } });
    return json(200, { rows: [{ account_id: account, total_cents: account === "111" ? 500 : 700, by_day: [] }], unavailable: [] });
  }));
  const qs = new URLSearchParams({ from: "2026-11-01", to: "2026-11-03" });
  const r = await referralsPerCreator(qs, ["111", "112", "221", "999"]);
  expect(reads.map((x) => new URL(x.url, "http://x").searchParams.get("account_id")).sort()).toEqual(["111", "112", "221"]);
  for (const x of reads) {
    expect(x.url).not.toMatch(/account_id=[^&]*(,|%2C)/);
    expect(routeOf(x.url, new Headers(), "GET")).toBe("account");
  }
  expect(r.rows.map((x) => [x.account_id, x.total_cents]).sort()).toEqual([["111", 500], ["221", 700]]);
  expect(r.unavailable.sort()).toEqual(["112", "999"]);
});

it("2+ Creators in cell mode: a Creator's Cell answering 5xx names that Cell in failedCells; a 409 does not", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
    if (url.includes("/auth/cells")) return json(200, MAP);
    if (!url.includes("/admin/stats/referrals")) return json(200, {});
    const account = new URL(url, "http://x").searchParams.get("account_id")!;
    if (account === "112") return json(409, { detail: { error: "not_owner" } });
    if (account === "221") return json(500, { detail: "boom" });
    return json(200, { rows: [{ account_id: account, total_cents: 500, by_day: [] }], unavailable: [] });
  }));
  const r = await referralsPerCreator(new URLSearchParams({ from: "2026-11-01", to: "2026-11-03" }), ["111", "112", "221"]);
  expect(r.rows.map((x) => x.account_id)).toEqual(["111"]);
  expect(r.unavailable.sort()).toEqual(["112", "221"]);
  expect(r.failedCells).toEqual(["s03"]);
});

it("useReferrals with a comma id never sends the comma list to the front door in cell mode", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  const urls: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    if (url.includes("/auth/cells")) return json(MAP);
    if (!url.includes("/admin/stats/referrals")) return json({});
    urls.push(url);
    const account = new URL(url, "http://x").searchParams.get("account_id")!;
    return json({ rows: [{ account_id: account, total_cents: 100, by_day: [] }], unavailable: [] });
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
  const { result } = renderHook(() => useReferrals("2026-11-01", "2026-11-03", "111,221"), { wrapper });
  await waitFor(() => expect(result.current.data).toBeDefined());
  expect(urls.map((u) => routeOf(u, new Headers(), "GET"))).toEqual(["account", "account"]);
  expect(urls.every((u) => !/account_id=[^&]*(,|%2C)/.test(u))).toBe(true);
  expect(result.current.data!.rows).toHaveLength(2);
});

it("merges refreshing ids across Cells without duplicates", async () => {
  const { mergeReferrals } = await import("@/lib/cellStats");
  expect(mergeReferrals([
    { rows: [], unavailable: [], refreshing: ["111", "221"] },
    { rows: [], unavailable: [], refreshing: ["221", "333"] },
  ]).refreshing).toEqual(["111", "221", "333"]);
  expect(mergeReferrals([{ rows: [], unavailable: [] }]).refreshing).toBeUndefined();
});
