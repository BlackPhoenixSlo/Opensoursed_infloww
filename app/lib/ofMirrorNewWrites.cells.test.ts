import { beforeEach, describe, expect, it, vi } from "vitest";

const { relayGet, controlCell } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  controlCell: vi.fn(),
}));

vi.mock("@/lib/relay", () => ({
  relay: { get: (...a: unknown[]) => relayGet(...a) },
}));

vi.mock("@/lib/cellMap", () => ({
  controlCell: () => controlCell(),
}));

import { OFM_WRITES_KEY, OFM_WRITES_PATH, relaySwitchQuery } from "./ofMirrorNewWrites";

describe("relaySwitchQuery in Cells mode", () => {
  beforeEach(() => {
    relayGet.mockReset();
    controlCell.mockReset();
  });

  it("routes unscoped probe (Go live) to Control in Cells mode", async () => {
    controlCell.mockResolvedValue("s01");
    relayGet.mockResolvedValue({ enabled: true });

    const q = relaySwitchQuery("of-live-window", "/api/of/live-window", "enabled");
    expect(await q.queryFn()).toBe(true);
    expect(controlCell).toHaveBeenCalledTimes(1);
    expect(relayGet).toHaveBeenCalledWith("/api/of/live-window", { cellId: "s01" });
  });

  it("keeps undefined ctx when Cells mode is off", async () => {
    controlCell.mockResolvedValue(null);
    relayGet.mockResolvedValue({ enabled: true });

    const q = relaySwitchQuery("of-live-window", "/api/of/live-window", "enabled");
    expect(await q.queryFn()).toBe(true);
    expect(controlCell).toHaveBeenCalledTimes(1);
    expect(relayGet).toHaveBeenCalledWith("/api/of/live-window", undefined);
  });

  it("routes per-Creator probe by accountId without calling controlCell", async () => {
    relayGet.mockResolvedValue({ on: true });

    const q = relaySwitchQuery(OFM_WRITES_KEY, OFM_WRITES_PATH, "on", "42");
    expect(await q.queryFn()).toBe(true);
    expect(controlCell).not.toHaveBeenCalled();
    expect(relayGet).toHaveBeenCalledWith(OFM_WRITES_PATH, { accountId: "42" });
  });
});
