import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";

const saveBlobMock = vi.fn().mockResolvedValue(undefined);
vi.mock("@/lib/saveFile", () => ({
  saveBlob: (...args: unknown[]) => saveBlobMock(...args),
}));

vi.mock("@/components/stats/StatsReport", () => ({
  default: ({ view }: { view: string }) => <div data-testid="stats-report" data-view={view} />,
}));

vi.mock("@/contexts/UserContext", () => ({
  useOptionalUser: () => ({ user: { user_id: "u1", username: "owner" } }),
}));

vi.mock("@/contexts/ChatterContext", () => ({
  useOptionalChatter: () => ({ chatter: null }),
}));

import Page from "@/app/analytics/creator-reports/page";

const RESPONSE = {
  creators: [
    {
      account_id: "acc-42",
      name: "Luna Star",
      platform: "onlyfans",
      left_at: "2026-12-10T08:30:00",
      built_at: "2026-12-10T08:30:01",
      tx_count: 6,
      currency: "usd",
      gross_cents: 18000,
      net_cents: 14400,
      totals: {
        sales: 6,
        revenue_cents: 18000,
        gross_cents: 18000,
        net_cents: 14400,
        of_net_cents: 14000,
      },
      months: [
        {
          month: "2026-11",
          mtd: false,
          currency: "usd",
          sales: 4,
          revenue_cents: 12000,
          gross_cents: 12000,
          net_cents: 9600,
          of_net_cents: 9500,
        },
        {
          month: "2026-12",
          mtd: true,
          currency: "usd",
          sales: 2,
          revenue_cents: 6000,
          gross_cents: 6000,
          net_cents: 4800,
          of_net_cents: 4500,
        },
      ],
      chatters: [
        {
          month: "2026-12",
          mtd: true,
          currency: "usd",
          employee_id: 9,
          employee_name: "Maya",
          sales: 2,
          gross_cents: 6000,
          net_cents: 4800,
        },
      ],
    },
  ],
};

describe("Analytics Creator reports page", () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  let salesArchiveEnabled = true;

  beforeEach(() => {
    salesArchiveEnabled = true;
    saveBlobMock.mockClear();
    fetchMock = vi.fn((url: string) => {
      if (url === "/admin/settings/applied") {
        return Promise.resolve(jsonRes(salesArchiveEnabled ? { sales_archive: true } : {}));
      }
      if (url === "/admin/left-creators/sales") return Promise.resolve(jsonRes(RESPONSE));
      if (url.startsWith("/admin/left-creators/acc-42/sales.csv")) {
        return Promise.resolve(
          new Response("id,amount_cents\n1,6000\n", {
            status: 200,
            headers: {
              "content-type": "text/csv",
              "content-disposition": 'attachment; filename="left-creator-acc-42-20261210T083000-sales.csv"',
            },
          }),
        );
      }
      return Promise.resolve(jsonRes({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("renders live StatsReport followed by Left Creators section with months, MTD, totals, chatters, and CSV download", async () => {
    renderWithProviders(<Page />);

    expect(screen.getByTestId("stats-report").getAttribute("data-view")).toBe("creator");

    const section = await screen.findByRole("region", { name: "Left Creators" });
    expect(within(section).getByText("Luna Star")).toBeTruthy();
    expect(within(section).getByText("2026-11")).toBeTruthy();
    expect(within(section).getByText("2026-12")).toBeTruthy();
    expect(within(section).getByText("MTD")).toBeTruthy();
    expect(within(section).getByText("$180.00")).toBeTruthy();
    expect(within(section).getByText("$144.00")).toBeTruthy();
    expect(within(section).getByText("$140")).toBeTruthy();

    fireEvent.click(within(section).getByRole("button", { name: /chatter breakdown/i }));
    expect(within(section).getByText("Maya")).toBeTruthy();

    fireEvent.click(within(section).getByRole("button", { name: /download csv/i }));
    await waitFor(() => {
      expect(saveBlobMock).toHaveBeenCalledTimes(1);
    });
    const csvCall = fetchMock.mock.calls.find(([u]) => String(u).includes("/sales.csv"));
    expect(csvCall?.[0]).toBe("/admin/left-creators/acc-42/sales.csv?left_at=2026-12-10T08%3A30%3A00");
  });

  it("hides Left Creators section and skips sales fetch when sales_archive is disabled", async () => {
    salesArchiveEnabled = false;
    renderWithProviders(<Page />);

    expect(screen.getByTestId("stats-report").getAttribute("data-view")).toBe("creator");
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith("/admin/settings/applied", expect.anything()),
    );
    expect(screen.queryByRole("region", { name: "Left Creators" })).toBeNull();
    expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith("/admin/left-creators/"))).toBe(false);
  });
});
