import { act, render, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const h = vi.hoisted(() => ({ loads: 0, accounts: [] as { platform: string; has_session: boolean; session_dead_at: string | null }[], onPage: true }));
const CHUNK_GONE = "Failed to fetch dynamically imported module";

vi.mock("next/navigation", () => ({ usePathname: () => "/of-manager", useRouter: () => ({ replace: vi.fn() }), useSearchParams: () => new URLSearchParams() }));
vi.mock("@/hooks/useAccounts", () => ({ useAccounts: () => ({ data: { accounts: h.accounts } }) }));
vi.mock("@/lib/nav", async (orig) => ({ ...(await orig<typeof import("@/lib/nav")>()), isPlatformPage: () => h.onPage }));
vi.mock("@/lib/platform", async (orig) => ({
  ...(await orig<typeof import("@/lib/platform")>()),
  usePlatform: () => "onlyfans",
  hasSession: () => true,
  accountPlatform: (a: { platform: string }) => a.platform,
}));

const live = { platform: "onlyfans", has_session: true, session_dead_at: null };
const dead = { platform: "onlyfans", has_session: true, session_dead_at: "2026-12-11T00:00:00Z" };

describe("platform gate's Log in prompt after a deploy", () => {
  const rejections: unknown[] = [];
  const onRej = (e: unknown) => rejections.push(e);
  beforeEach(() => {
    vi.resetModules();
    vi.useFakeTimers();
    Object.assign(h, { loads: 0, onPage: true });
    rejections.length = 0;
    process.on("unhandledRejection", onRej);
  });
  afterEach(() => {
    process.off("unhandledRejection", onRej);
    vi.doUnmock("@/components/setup/creatorFlow");
    vi.useRealTimers();
  });

  it("on a platform page its prompt loads at idle after the first paint, while the session is still live", async () => {
    h.accounts = [live];
    vi.doMock("@/components/setup/creatorFlow", () => { h.loads++; return { FlowButton: () => null, FlowModal: () => null, T: {} }; });
    const { NO_CLICK_IDLE_MS } = await import("@/lib/noClickModule");
    const PlatformGate = (await import("./PlatformGate")).default;
    render(<PlatformGate />);
    expect(h.loads).toBe(0);
    await act(async () => { await vi.advanceTimersByTimeAsync(NO_CLICK_IDLE_MS); });
    expect(h.loads).toBe(1);
  });

  it("off platform pages nothing loads", async () => {
    h.accounts = [live];
    h.onPage = false;
    vi.doMock("@/components/setup/creatorFlow", () => { h.loads++; return { FlowButton: () => null, FlowModal: () => null, T: {} }; });
    const { NO_CLICK_IDLE_MS } = await import("@/lib/noClickModule");
    const PlatformGate = (await import("./PlatformGate")).default;
    render(<PlatformGate />);
    await act(async () => { await vi.advanceTimersByTimeAsync(NO_CLICK_IDLE_MS * 2); });
    expect(h.loads).toBe(0);
  });

  it("a session dying with its chunk gone records one chunk.miss row and raises the reload banner; no reload", async () => {
    h.accounts = [dead];
    vi.doMock("@/components/setup/creatorFlow", () => { h.loads++; throw new Error(CHUNK_GONE); });
    const PlatformGate = (await import("./PlatformGate")).default;
    const { perfSnapshot } = await import("@/lib/perfLog");
    const { useDeployNotice } = await import("@/lib/deployNotice");
    render(<PlatformGate />);
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(h.loads).toBeGreaterThan(0);
    expect(perfSnapshot().filter((e) => e.kind === "chunk.miss").map((e) => e.meta?.module)).toEqual(["creator_flow"]);
    expect(renderHook(useDeployNotice).result.current.phase).toBe("done");
    expect(rejections).toEqual([]);
  });
});
