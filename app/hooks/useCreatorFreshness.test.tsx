import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render } from "@testing-library/react";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";

vi.mock("@/hooks/useEmployeeKey", async (orig) => ({
  ...await orig<typeof import("@/hooks/useEmployeeKey")>(), usePrincipalId: () => "owner-A",
}));

import { dispatchCreatorFreshness, useFreshnessSelect } from "@/hooks/useCreatorFreshness";
import { of as freshnessOf, type Freshness } from "@/lib/creatorFreshness";
import { makeTestQueryClient } from "@/test-utils";

const IDS = Array.from({ length: 30 }, (_, i) => String(i));
const snap = (id: string, seq: number): Freshness => ({
  account_id: id, boot: 1, seq, now: 1_000 * seq, at: 1_000 * seq, cycle_s: 60, live: "up", live_since: 0, values: {},
});

function mountReaders(qc: QueryClient) {
  const renders = new Map<string, number>();
  const seen = new Map<string, unknown>();
  function Reader({ id }: { id: string }) {
    renders.set(id, (renders.get(id) ?? 0) + 1);
    seen.set(id, useFreshnessSelect((s) => (s ? freshnessOf(s, id) : null), { server: null }));
    return null;
  }
  const wrap = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
  const view = render(<>{IDS.map((id) => <Reader key={id} id={id} />)}</>, { wrapper: wrap });
  return { renders, seen, view };
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("useCreatorFreshness", () => {
  it("30 readers share one QueryCache listener, dropped when the last unmounts", () => {
    const qc = makeTestQueryClient();
    const subscribe = vi.spyOn(qc.getQueryCache(), "subscribe");
    const { view } = mountReaders(qc);
    expect(subscribe).toHaveBeenCalledTimes(1);
    expect(qc.getQueryCache().hasListeners()).toBe(true);
    view.unmount();
    expect(qc.getQueryCache().hasListeners()).toBe(false);
  });

  it("an update for one Creator re-renders only that Creator's reader", () => {
    const qc = makeTestQueryClient();
    act(() => dispatchCreatorFreshness(qc, "owner-A", { type: "seeded", rows: IDS.map((id) => ({ id, freshness: snap(id, 1) })), receivedAt: 1 }));
    const { renders, seen } = mountReaders(qc);
    const before = new Map(renders);
    act(() => dispatchCreatorFreshness(qc, "owner-A", { type: "refreshed", body: snap("1", 2), receivedAt: 2 }));
    expect(seen.get("1")).toMatchObject({ seq: 2 });
    expect(renders.get("1")! - before.get("1")!).toBe(1);
    const wasted = IDS.filter((id) => id !== "1").reduce((n, id) => n + renders.get(id)! - before.get(id)!, 0);
    expect(wasted).toBe(0);
  });

  it("NIZ count guard: defers freshness notifications while hidden and flushes once on return to visible", () => {
    let vis: DocumentVisibilityState = "hidden";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => vis);
    const qc = makeTestQueryClient();
    act(() => dispatchCreatorFreshness(qc, "owner-A", { type: "seeded", rows: IDS.map((id) => ({ id, freshness: snap(id, 1) })), receivedAt: 1 }));
    const { renders, seen, view } = mountReaders(qc);
    const before = new Map(renders);

    act(() => {
      dispatchCreatorFreshness(qc, "owner-A", { type: "refreshed", body: snap("1", 2), receivedAt: 2 });
      dispatchCreatorFreshness(qc, "owner-A", { type: "refreshed", body: snap("1", 3), receivedAt: 3 });
      dispatchCreatorFreshness(qc, "owner-A", { type: "refreshed", body: snap("2", 2), receivedAt: 4 });
    });
    const hiddenRenders = IDS.reduce((n, id) => n + renders.get(id)! - before.get(id)!, 0);
    expect(hiddenRenders).toBe(0);

    vis = "visible";
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(seen.get("1")).toMatchObject({ seq: 3 });
    expect(seen.get("2")).toMatchObject({ seq: 2 });
    expect(renders.get("1")! - before.get("1")!).toBe(1);
    expect(renders.get("2")! - before.get("2")!).toBe(1);
    const otherRenders = IDS.filter((id) => id !== "1" && id !== "2").reduce((n, id) => n + renders.get(id)! - before.get(id)!, 0);
    expect(otherRenders).toBe(0);
    view.unmount();
  });
});
