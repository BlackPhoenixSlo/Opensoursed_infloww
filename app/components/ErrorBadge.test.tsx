import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/lib/relay")>(), relay: { get: vi.fn(), delete: vi.fn() },
}));
vi.mock("@/hooks/useDeferredMount", () => ({ useDeferredMount: () => true }));

import { renderWithProviders } from "@/test-utils";
import { relay } from "@/lib/relay";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { forgetCellMap } from "@/lib/cellMap";
import { ErrorBadge } from "@/components/ErrorBadge";

const relayGet = relay.get as unknown as Mock;
afterEach(() => {
  cleanup();
  relayGet.mockReset();
});

describe("ErrorBadge triage badge", () => {
  it("stays as a dim badge with no errors, never the Operational pill, and opens the recent errors on click", async () => {
    relayGet.mockResolvedValue({ count: 0, since_hours: 24, list: [] });
    renderWithProviders(<ErrorBadge />);
    const badge = screen.getByRole("button", { name: "Recent errors" });
    await waitFor(() => expect(badge).toHaveAttribute("title", "0 errors in last 24h"));
    expect(badge).toHaveClass("text-fg-dim");
    expect(badge).not.toHaveTextContent(/\d|Operational/);
    fireEvent.click(badge);
    expect(await screen.findByText("Recent errors")).toBeInTheDocument();
  });

  it("turns red with the error count once any error landed", async () => {
    relayGet.mockResolvedValue({ count: 3, since_hours: 24, list: [] });
    renderWithProviders(<ErrorBadge />);
    const badge = screen.getByRole("button", { name: "Recent errors" });
    await waitFor(() => expect(badge).toHaveTextContent("3"));
    expect(badge).toHaveAttribute("title", "3 errors in last 24h");
    expect(badge).toHaveClass("text-err");
  });
  it.each([null, 0, 3])("shows availability of the error count when one Cell returns %s", async (count) => {
    const marker = document.createElement("meta");
    marker.name = "oi-cells";
    document.head.append(marker);
    resetCellFlagForTests();
    relayGet.mockImplementation(async (path: string, ctx?: { cellId?: string }) => {
      if (path === "/auth/cells") {
        return { actor: "owner", grant_gen: 1, placement_gen: 1, accounts: [], cells: ["s01", "s02"], control: "s01" };
      }
      if (count === null || ctx?.cellId === "s02") throw new Error("Cell unavailable");
      return { count, since_hours: 24, list: [] };
    });
    try {
      renderWithProviders(<ErrorBadge />);
      const badge = screen.getByRole("button", { name: "Recent errors" });
      await waitFor(() => {
        if (count === null) expect(badge).toHaveAttribute("title", "Recent errors unavailable");
        else expect(badge).toHaveTextContent(`${count}+`);
      });
      fireEvent.click(badge);
      expect(screen.queryByText("No errors. 🎉")).toBeNull();
      if (count === null) expect(await screen.findByText("Recent errors unavailable.")).toBeVisible();
      else expect(badge).toHaveAttribute("title", expect.stringContaining("s02"));
    } finally {
      cleanup();
      forgetCellMap();
      marker.remove();
      resetCellFlagForTests();
    }
  });

  it("skips fetching recent errors on narrow viewports where the badge is hidden", async () => {
    const prev = window.matchMedia;
    window.matchMedia = vi.fn(() => ({
      matches: true,
      media: "(max-width: 1023px)",
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })) as unknown as typeof window.matchMedia;
    try {
      renderWithProviders(<ErrorBadge />);
      await new Promise((r) => setTimeout(r, 0));
      expect(relayGet).not.toHaveBeenCalled();
    } finally {
      window.matchMedia = prev;
    }
  });

});
