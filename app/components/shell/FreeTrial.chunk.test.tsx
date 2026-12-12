import { act, render, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ loads: 0, createdAt: "" }));
const CHUNK_GONE = "Failed to fetch dynamically imported module";
const DAY = 24 * 60 * 60 * 1000;

vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { username: "owner", created_at: h.createdAt } }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: null }) }));

describe("expired-trial nag after a deploy", () => {
  const rejections: unknown[] = [];
  const onRej = (e: unknown) => rejections.push(e);
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    h.loads = 0;
    rejections.length = 0;
    process.on("unhandledRejection", onRej);
  });
  afterEach(() => {
    process.off("unhandledRejection", onRej);
    vi.doUnmock("./FreeTrialExpiredDialog");
    vi.useRealTimers();
  });

  async function mount() {
    const { FreeTrialExpiredModal } = await import("./FreeTrial");
    return render(<FreeTrialExpiredModal />);
  }

  it("on the trial's last day its nag loads at idle after the first paint, before the trial runs out", async () => {
    h.createdAt = new Date(Date.now() - 6.5 * DAY).toISOString();
    vi.doMock("./FreeTrialExpiredDialog", () => { h.loads++; return { default: () => null }; });
    const { NO_CLICK_IDLE_MS } = await import("@/lib/noClickModule");
    await mount();
    expect(h.loads).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(NO_CLICK_IDLE_MS); });
    expect(h.loads).toBe(1);
  });

  it("with days to go nothing loads", async () => {
    h.createdAt = new Date(Date.now() - 2 * DAY).toISOString();
    vi.doMock("./FreeTrialExpiredDialog", () => { h.loads++; return { default: () => null }; });
    const { NO_CLICK_IDLE_MS } = await import("@/lib/noClickModule");
    await mount();
    await act(async () => { await vi.advanceTimersByTimeAsync(NO_CLICK_IDLE_MS * 2); });
    expect(h.loads).toBe(0);
  });

  it("an expired trial with its chunk gone records one chunk.miss row and raises the reload banner; no reload", async () => {
    h.createdAt = new Date(Date.now() - 30 * DAY).toISOString();
    vi.doMock("./FreeTrialExpiredDialog", () => { h.loads++; throw new Error(CHUNK_GONE); });
    await mount();
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    const { perfSnapshot } = await import("@/lib/perfLog");
    const { useDeployNotice } = await import("@/lib/deployNotice");
    expect(h.loads).toBeGreaterThan(0);
    expect(perfSnapshot().filter((e) => e.kind === "chunk.miss").map((e) => e.meta?.module)).toEqual(["trial_expired"]);
    expect(renderHook(useDeployNotice).result.current.phase).toBe("done");
    expect(rejections).toEqual([]);
  });
});
