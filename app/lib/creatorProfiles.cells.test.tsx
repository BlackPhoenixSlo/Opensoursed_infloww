import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { useCreatorProfiles } from "@/lib/creatorProfiles";

afterEach(() => {
  document.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
  forgetCellMap();
  vi.unstubAllGlobals();
});

it("reads the Creator details blob from the Control Cell in cell mode", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  const asks: [string, string | null][] = [];
  const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
    const url = String(input);
    asks.push([url, new Headers(init?.headers).get("X-Cell-Id")]);
    if (url.startsWith("/auth/actor")) return json({ ok: true });
    if (url.startsWith("/auth/cells")) {
      return json({ actor: "u", grant_gen: 1, placement_gen: 1, cells: ["s01", "s02"], control: "s01",
        accounts: [{ platform: "onlyfans", account_id: "1", cell: "s02" }] });
    }
    return json({ tab: "account", config: { creators: { profiles: { 1: { name: "Ann", tag: "VIP" } } } } });
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const { result } = renderHook(() => useCreatorProfiles(), { wrapper });
  await waitFor(() => expect(result.current.wired).toBe(true));
  expect(result.current.profiles["1"]).toEqual({ name: "Ann", tag: "VIP" });
  expect(asks.filter(([u]) => u.startsWith("/admin/settings/account"))).toEqual([["/admin/settings/account", "s01"]]);
});
