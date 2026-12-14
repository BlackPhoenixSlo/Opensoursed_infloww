import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { renderWithProviders } from "@/test-utils";

let enabled = true;
const body = (hours: number) => ({
  enabled,
  hours,
  bucket_minutes: hours === 1 ? 5 : 60,
  totals: { req_per_min: 12.4, err5_per_min: 0.05, err4: 3, p50_ms: 40, p95_ms: 1250, out_per_min: 3.5,
            out_403: 0, out_429: 2, out_fail: 0 },
  series: [
    { at: "2026-12-14T09:00:00Z", minutes: 5, req_per_min: 10, err5_per_min: 0, p95_ms: 90, out_per_min: 3,
      out_403: 0, out_429: 0, out_fail: 0 },
    { at: "2026-12-14T09:05:00Z", minutes: 5, req_per_min: 14.8, err5_per_min: 0.2, p95_ms: null, out_per_min: 4,
      out_403: 0, out_429: 2, out_fail: 0 },
  ],
  routes: [{ group: "/api/of/v2/chats", n: 600, req_per_min: 10, err4: 0, err5: 3, p50_ms: 40, p95_ms: 1250 }],
  outbound: [{ group: "of /api2/v2/chats", n: 210, per_min: 3.5, n403: 0, n429: 2, fail: 0 }],
});

const get = vi.fn((path: string) => Promise.resolve(body(Number(new URL(path, "http://x").searchParams.get("hours")))));
vi.mock("@/lib/relay", () => ({ relay: { get: (p: string) => get(p) } }));

import ThroughputSection, { ms, rate } from "@/components/settings/ThroughputSection";

beforeEach(() => {
  get.mockClear();
  enabled = true;
});

describe("ThroughputSection", () => {
  it("formats rates and latencies", () => {
    expect([rate(0), rate(0.333), rate(2.5), rate(12.4)]).toEqual(["0", "0.33", "2.5", "12"]);
    expect([ms(null), ms(85), ms(1250)]).toEqual(["—", "85 ms", "1.3 s"]);
  });

  it("shows totals, newest slot first, route groups and OF calls; flags 5xx and 429", async () => {
    renderWithProviders(<ThroughputSection />);
    const totals = await screen.findByTestId("throughput-totals");
    expect(get).toHaveBeenCalledWith("/admin/system/throughput?hours=1");
    expect(within(totals).getByText("12")).toBeInTheDocument();
    expect(within(totals).getByText("1.3 s")).toBeInTheDocument();
    expect(within(totals).getAllByText("2")[0]).toHaveClass("text-[var(--if-danger)]");
    const rows = within(screen.getByRole("table", { name: "Throughput over time" })).getAllByRole("row");
    expect(within(rows[1]).getByText("15")).toBeInTheDocument();
    expect(within(rows[1]).getByText("0.2")).toHaveClass("text-[var(--if-danger)]");
    expect(within(screen.getByRole("table", { name: "Route groups" })).getByText("/api/of/v2/chats")).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "OnlyFans calls" })).getByText("of /api2/v2/chats")).toBeInTheDocument();
  });

  it("switches to the 24 h window", async () => {
    renderWithProviders(<ThroughputSection />);
    await screen.findByTestId("throughput-totals");
    fireEvent.click(screen.getByRole("button", { name: "Last 24 h" }));
    await waitFor(() => expect(get).toHaveBeenCalledWith("/admin/system/throughput?hours=24"));
    expect(screen.getByRole("button", { name: "Last 24 h" })).toHaveAttribute("aria-pressed", "true");
  });

  it("says counting is off inside that Relay's block and still shows its saved minutes", async () => {
    enabled = false;
    renderWithProviders(<ThroughputSection />);
    const block = await screen.findByTestId("throughput");
    expect(within(block).getByRole("status")).toHaveTextContent("Counting is off");
    expect(within(block).getByTestId("throughput-totals")).toBeInTheDocument();
  });
});
