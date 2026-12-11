import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";

import { UpdatingBanner } from "@/components/UpdatingBanner";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { relayAnswered, relayUnreachable, resetRelayUpdating } from "@/lib/relayUpdating";

const cells = vi.hoisted(() => ({ down: false }));
vi.mock("@/lib/deployNotice", async (importOriginal) => {
  const m = await importOriginal<typeof import("@/lib/deployNotice")>();
  return { ...m, useUpdatingBanner: () => m.useUpdatingBanner() || cells.down };
});

afterEach(() => {
  cleanup(); resetRelayUpdating(); vi.unstubAllGlobals();
  cells.down = false;
  document.querySelector('meta[name="oi-cells"]')?.remove();
  resetCellFlagForTests();
});

describe("UpdatingBanner", () => {
  it("hidden until the relay is confirmed down, gone once it answers", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    render(<UpdatingBanner />);
    expect(screen.queryByRole("status")).toBeNull();
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.getByRole("status").textContent).toContain("is updating — back shortly.");
    act(() => relayAnswered());
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("in Cells mode says sends queue and go out when the update ends", () => {
    const meta = document.createElement("meta");
    meta.name = "oi-cells";
    document.head.appendChild(meta);
    cells.down = true;
    render(<UpdatingBanner />);
    const text = screen.getByRole("status").textContent ?? "";
    expect(text).toContain("sends queue and go out when the update ends");
    expect(text).not.toMatch(/may fail/i);
  });
});
