import { describe, expect, it } from "vitest";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { useQuery } from "@tanstack/react-query";

import { renderWithProviders } from "@/test-utils";
import StatsRefreshButton from "@/components/stats/StatsRefreshButton";

function gate() {
  let open = () => {};
  const p = new Promise<number>((r) => { open = () => r(1); });
  return { p, open };
}

function Poller({ fn }: { fn: () => Promise<number> }) {
  useQuery({ queryKey: ["stats", "bg"], queryFn: fn });
  return null;
}

const icon = () => screen.getByRole("button", { name: "Refresh" }).querySelector("svg")!;

describe("StatsRefreshButton", () => {
  it("stays still while a background stats query fetches", async () => {
    const g = gate();
    const { queryClient } = renderWithProviders(<><Poller fn={() => g.p} /><StatsRefreshButton /></>);
    await waitFor(() => expect(queryClient.isFetching({ queryKey: ["stats"] })).toBe(1));
    expect(icon()).not.toHaveClass("animate-spin");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeEnabled();
    await act(async () => g.open());
  });

  it("spins from click until the refetch lands", async () => {
    let g = gate();
    const { queryClient } = renderWithProviders(<><Poller fn={() => g.p} /><StatsRefreshButton /></>);
    await act(async () => g.open());
    await waitFor(() => expect(queryClient.isFetching()).toBe(0));
    g = gate();
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(icon()).toHaveClass("animate-spin");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeDisabled();
    await act(async () => g.open());
    await waitFor(() => expect(icon()).not.toHaveClass("animate-spin"));
  });
});
