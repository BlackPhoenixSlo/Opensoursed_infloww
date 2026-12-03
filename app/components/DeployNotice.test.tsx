import { expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { DeployNotice } from "@/components/DeployNotice";
import { UpdatingBanner } from "@/components/UpdatingBanner";
import { dispatchDeployNotice } from "@/lib/deployNotice";
import { relayAnswered, relayUnreachable, resetRelayUpdating } from "@/lib/relayUpdating";

const feed = vi.hoisted(() => ({ notice: (_event: unknown) => {} }));
vi.mock("@/lib/events", () => ({
  eventBus: {
    on: (_type: string, handler: typeof feed.notice) => { feed.notice = handler; return () => {}; },
  },
}));

it.each([["relay-only", "old"], ["app", "new"]])(
  "%s deploy clears the banner after relay recovery and offers reload only for a new build",
  async (_label, build) => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(build === "old" ? "2026-12-02T10:00:00Z" : "2026-12-02T10:01:00Z"));
    vi.stubEnv("NEXT_PUBLIC_BUILD_ID", "old");
    const fetchBuild = vi.fn(async (url: string) => {
      if (url === "/livez") return Response.json({}, { status: 503 });
      return Response.json({ id: build });
    });
    vi.stubGlobal("fetch", fetchBuild);
    const until = Date.now() + 5_000;
    try {
      render(<><DeployNotice /><UpdatingBanner /></>);
      const now = Date.now() / 1000;
      act(() => feed.notice({ deploy_notice: { deadline_ts: now + 5, set_at: now, linger_s: 30 } }));
      expect(screen.getByRole("dialog")).toBeVisible();
      fireEvent.click(screen.getByRole("button", { name: "OK" }));
      expect(screen.getByRole("status")).toHaveTextContent(/is updating in/);
      expect(fetchBuild).not.toHaveBeenCalled();
      if (build === "old") {
        await act(async () => { relayUnreachable(); await vi.advanceTimersByTimeAsync(0); });
      }
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000); });
      if (build === "old") {
        expect(document.querySelector("[data-updating-banner]")).toBeVisible();
        act(() => relayAnswered());
      }
      expect(document.querySelector("[data-updating-banner]")).toBeNull();
      expect(fetchBuild).toHaveBeenCalledWith("/api/build-id", expect.anything());
      expect(Boolean(screen.queryByRole("button", { name: "Reload" }))).toBe(build === "new");
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
      if (build === "new") fireEvent.click(screen.getByRole("button", { name: "Close" }));
    } finally {
      cleanup();
      dispatchDeployNotice({ type: "expire", until });
      resetRelayUpdating();
      vi.useRealTimers();
      vi.unstubAllEnvs();
      vi.unstubAllGlobals();
    }
  },
);
