import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn() },
}));

import MirrorFreshnessBanner from "./MirrorFreshnessBanner";
import { relay, RelayError } from "@/lib/relay";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { OF_MIRROR_BUILD } from "@/lib/of-mirror-build";
const relayGet = relay.get as unknown as Mock;

const MIRROR = "OF Manager mirror is behind OnlyFans";
let live: unknown;

beforeEach(() => {
  window.localStorage.clear();
  relayGet.mockReset();
  relayGet.mockImplementation(() => Promise.resolve(live));
});
afterEach(cleanup);

const report = (live_rev: string | null) => ({ live_rev, live_fetched_at: null });

describe("MirrorFreshnessBanner", () => {
  it("flags the mirror when OF's live build is newer than the captured one, naming both", async () => {
    live = report("202612010900-abcdef0123");
    renderWithProviders(<MirrorFreshnessBanner />);
    await screen.findByText(MIRROR);
    expect(relayGet).toHaveBeenCalledWith("/admin/rev/live", {});
    expect(screen.getByText(OF_MIRROR_BUILD)).toBeTruthy();
    expect(screen.getByText("202612010900-abcdef0123")).toBeTruthy();
  });

  it("stays quiet on the captured build, an older one (a stale session seed), or an unknown live rev", async () => {
    for (const rev of [OF_MIRROR_BUILD, "202601010000-0000000000", "rev-2", null]) {
      live = report(rev);
      const { unmount, queryClient } = renderWithProviders(<MirrorFreshnessBanner />);
      await vi.waitFor(() => expect(queryClient.getQueryState(["live-rev"])?.status).toBe("success"));
      expect(screen.queryByText(MIRROR)).toBeNull();
      unmount();
    }
  });

  it("is dismissed per live build: a newer build brings it back", async () => {
    live = report("202612010900-abcdef0123");
    const { unmount } = renderWithProviders(<MirrorFreshnessBanner />);
    const mirror = (await screen.findByText(MIRROR)).closest("[role=alert]")!;
    fireEvent.click(mirror.querySelector("button")!);
    expect(screen.queryByText(MIRROR)).toBeNull();
    unmount();

    live = report("202612020900-fedcba9876");
    renderWithProviders(<MirrorFreshnessBanner />);
    await screen.findByText(MIRROR);
  });

  it.each<[string, RelayError, boolean]>([
    ["a Cell answering 500 fails the read: no banner judged on the other Cells", new RelayError(500, { detail: "boom" }), false],
    ["a down Cell (bare 503): the banner still shows from the healthy Cells", new RelayError(503, "unavailable"), true],
  ])("cell mode: %s", async (_, error, shows) => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.append(meta);
    resetCellFlagForTests();
    relayGet.mockImplementation((path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") {
        return Promise.resolve({
          actor: "user:u1", grant_gen: 1, placement_gen: 1, cells: ["s02", "s03"], control: "s01",
          accounts: [{ platform: "onlyfans", account_id: "10", cell: "s02" }, { platform: "onlyfans", account_id: "20", cell: "s03" }],
        });
      }
      if (ctx?.cellId === "s03") return Promise.reject(error);
      return Promise.resolve(report("202612010900-abcdef0123"));
    });
    try {
      const { queryClient } = renderWithProviders(<MirrorFreshnessBanner />);
      await vi.waitFor(() => expect(queryClient.getQueryState(["live-rev"])?.status).toBe(shows ? "success" : "error"));
      if (shows) await screen.findByText(MIRROR);
      else expect(screen.queryByText(MIRROR)).toBeNull();
    } finally {
      meta.remove();
      resetCellFlagForTests();
      forgetCellMap();
    }
  });
});
