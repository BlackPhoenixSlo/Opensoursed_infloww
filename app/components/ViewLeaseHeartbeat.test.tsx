import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { LeaseBody } from "@/lib/viewLeaseState";

const posts: LeaseBody[] = [];
let opening: Promise<void> | undefined;

vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));
vi.mock("@/lib/events", () => ({
  eventBus: { onStateChange: (fn: (up: boolean) => void) => { fn(true); return () => {}; } },
}));
vi.mock("@/lib/cellFlag", () => ({ cellMode: () => true }));
vi.mock("@/lib/cellMap", () => ({
  loadCellMap: async () => ({ actor: "owner", accounts: [{ account_id: "A", cell: "a" }] }),
}));
vi.mock("@/lib/relay", () => ({
  relay: { post: async (_path: string, body: LeaseBody) => {
    posts.push(body);
    await opening;
    return { leased: [], ttl_s: 60, warm: "none" };
  } },
}));

import { ViewLeaseHeartbeat } from "./ViewLeaseHeartbeat";

const MIN = 60_000;
let vis: DocumentVisibilityState = "visible";

async function flip(state: DocumentVisibilityState, afterMs = 0) {
  await act(async () => { vi.advanceTimersByTime(afterMs); });
  vis = state;
  await act(async () => { window.dispatchEvent(new Event("visibilitychange")); });
}

const opens = () => posts.filter((b) => b.opened);
const restored = () => window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));

describe("ViewLeaseHeartbeat: a resume re-sends opened", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    posts.length = 0;
    opening = undefined;
    vis = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(() => vis);
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  async function mounted() {
    const view = render(<ViewLeaseHeartbeat />);
    await act(async () => {});
    return view;
  }

  it.each<[string, number, number]>([
    ["hidden 6 min, shown: a second open", 6 * MIN, 2],
    ["hidden 1 min, shown: no second open", MIN, 1],
  ])("%s", async (_name, awayMs, want) => {
    await mounted();
    await flip("hidden");
    await flip("visible", awayMs);
    expect(opens()).toHaveLength(want);
  });

  it("pageshow persisted (bfcache) opens again; a plain pageshow does not", async () => {
    await mounted();
    await act(async () => { window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: false })); });
    expect(opens()).toHaveLength(1);
    await act(async () => { window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })); });
    expect(opens()).toHaveLength(2);
  });

  it.each([false, true])("warm survives a pending ack and pairs visibility and pageshow (pageshow first: %s)", async (first) => {
    let release!: () => void;
    opening = new Promise((resolve) => { release = resolve; });
    await mounted();
    await flip("hidden");
    await act(async () => { window.dispatchEvent(new PageTransitionEvent("pagehide", { persisted: true })); });
    vi.setSystemTime(Date.now() + 6 * MIN);
    if (first) await act(async () => { restored(); });
    await flip("visible");
    if (!first) {
      await act(async () => { vi.advanceTimersByTime(2_000); restored(); });
    }
    await act(async () => { release(); });
    expect(opens()).toHaveLength(2);
  });

  it("a Creator held while the open is out is leased once, after the Cell answers it", async () => {
    let release!: () => void;
    opening = new Promise((resolve) => { release = resolve; });
    await mounted();
    const { holdLease } = await import("@/lib/viewLease");
    const off = await act(async () => holdLease("strip", ["A"]));
    await act(async () => { release(); });
    expect(posts.filter((b) => b.account_ids.includes("A"))).toHaveLength(1);
    expect(opens()).toHaveLength(1);
    off();
  });

  it("a remount in the same document (sign-out, sign-in) opens on a newer generation than any before it", async () => {
    const first = await mounted();
    await act(async () => { window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true })); });
    first.unmount();
    await mounted();
    await flip("hidden");
    await flip("visible", 6 * MIN);
    expect(opens()).toHaveLength(4);
  });

  it("NIZ count guard: pauses renew setInterval while tab is hidden and resumes when shown", async () => {
    const clearSpy = vi.spyOn(globalThis, "clearInterval");
    const setSpy = vi.spyOn(globalThis, "setInterval");
    await mounted();
    const setsBeforeHide = setSpy.mock.calls.length;
    const clearsBeforeHide = clearSpy.mock.calls.length;
    await flip("hidden");
    expect(clearSpy.mock.calls.length).toBeGreaterThan(clearsBeforeHide);
    const postsAtHide = posts.length;
    await act(async () => { vi.advanceTimersByTime(60_000); });
    expect(posts.length).toBe(postsAtHide);
    await flip("visible");
    expect(setSpy.mock.calls.length).toBeGreaterThan(setsBeforeHide);
  });
});
