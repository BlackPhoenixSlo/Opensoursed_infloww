import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";

import { UpdatingBanner } from "@/components/UpdatingBanner";
import { relayAnswered, relayUnreachable, resetRelayUpdating } from "@/lib/relayUpdating";

afterEach(() => { cleanup(); resetRelayUpdating(); vi.unstubAllGlobals(); });

describe("UpdatingBanner", () => {
  it("hidden until the relay is confirmed down, gone once it answers", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new TypeError("Failed to fetch"))));
    render(<UpdatingBanner />);
    expect(screen.queryByRole("status")).toBeNull();
    await act(async () => { relayUnreachable(); await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.getByRole("status").textContent).toContain("is updating — please wait about 5 minutes.");
    act(() => relayAnswered());
    expect(screen.queryByRole("status")).toBeNull();
  });
});
