import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import {
  INITIAL_LEFT_CREATORS_STATE,
  archiveKey,
  canDownload,
  creatorTotals,
  leftCreatorCsvPath,
  leftCreatorsReducer,
  type LeftCreatorArchive,
} from "@/components/analytics/leftCreatorsState";

const saveBlobMock = vi.fn().mockResolvedValue(undefined);
vi.mock("@/lib/saveFile", () => ({
  saveBlob: (...args: unknown[]) => saveBlobMock(...args),
}));

let mockUser: { user_id: string; username: string } | null = { user_id: "u1", username: "owner" };
let mockChatter: { chatter_id: string; username: string } | null = null;
let mockSalesArchiveEnabled = true;

vi.mock("@/contexts/UserContext", () => ({
  useOptionalUser: () => ({ user: mockUser }),
}));

vi.mock("@/contexts/ChatterContext", () => ({
  useOptionalChatter: () => ({ chatter: mockChatter }),
}));

vi.mock("@/lib/appliedSettings", () => ({
  useLeftCreatorSalesEnabled: () => mockSalesArchiveEnabled,
}));

import LeftCreators from "@/components/analytics/LeftCreators";

const ARCHIVE_ONE: LeftCreatorArchive = {
  account_id: "acct_1",
  name: "Ella Rose",
  platform: "onlyfans",
  currency: "USD",
  left_at: "2026-12-15T10:00:00",
  built_at: "2026-12-15T10:00:01",
  tx_count: 14,
  gross_cents: 45000,
  net_cents: 36000,
  totals: {
    sales: 14,
    revenue_cents: 45000,
    gross_cents: 45000,
    net_cents: 36000,
    fee_cents: 9000,
    net_missing_count: 0,
    fee_missing_count: 0,
    of_net_cents: 35500,
    of_gross_cents: 44375,
    of_sales: 14,
  },
  months: [
    {
      month: "2026-11",
      mtd: false,
      sales: 10,
      revenue_cents: 30000,
      gross_cents: 30000,
      net_cents: 24000,
      fee_cents: 6000,
      net_missing_count: 0,
      fee_missing_count: 0,
      of_net_cents: 23500,
      of_gross_cents: 29375,
      of_sales: 10,
    },
    {
      month: "2026-12",
      mtd: true,
      sales: 4,
      revenue_cents: 15000,
      gross_cents: 15000,
      net_cents: 12000,
      fee_cents: 3000,
      net_missing_count: 0,
      fee_missing_count: 0,
      of_net_cents: 12000,
      of_gross_cents: 15000,
      of_sales: 4,
    },
  ],
  chatters: [
    {
      month: "2026-11",
      mtd: false,
      employee_id: 7,
      employee_name: "Alice",
      sales: 8,
      gross_cents: 25000,
      net_cents: 20000,
    },
    {
      month: "2026-12",
      mtd: true,
      employee_id: null,
      employee_name: "Unassigned",
      sales: 4,
      gross_cents: 15000,
      net_cents: 12000,
    },
  ],
};

describe("leftCreatorsReducer", () => {
  it("toggles expanded state per archive key", () => {
    const k = archiveKey(ARCHIVE_ONE);
    const s1 = leftCreatorsReducer(INITIAL_LEFT_CREATORS_STATE, { type: "toggleExpand", key: k });
    expect(s1.expanded[k]).toBe(true);
    const s2 = leftCreatorsReducer(s1, { type: "toggleExpand", key: k });
    expect(s2.expanded[k]).toBe(false);
  });

  it("tracks downloading and clears prior error on downloadStart", () => {
    const k = archiveKey(ARCHIVE_ONE);
    const failed = leftCreatorsReducer(INITIAL_LEFT_CREATORS_STATE, {
      type: "downloadFailed",
      key: k,
      message: "boom",
    });
    expect(failed.downloadError[k]).toBe("boom");
    expect(canDownload(failed, k)).toBe(true);

    const started = leftCreatorsReducer(failed, { type: "downloadStart", key: k });
    expect(started.downloading[k]).toBe(true);
    expect(started.downloadError[k]).toBeUndefined();
    expect(canDownload(started, k)).toBe(false);

    const done = leftCreatorsReducer(started, { type: "downloadDone", key: k });
    expect(done.downloading[k]).toBe(false);
    expect(canDownload(done, k)).toBe(true);
  });

  it("builds encoded CSV path and resolves totals", () => {
    expect(leftCreatorCsvPath("acct 1/a", "2026-12-15T10:00:00")).toBe(
      "/admin/left-creators/acct%201%2Fa/sales.csv?left_at=2026-12-15T10%3A00%3A00",
    );
    expect(creatorTotals(ARCHIVE_ONE)).toEqual({
      sales: 14,
      revenueCents: 45000,
      grossCents: 45000,
      netCents: 36000,
      netMissingCount: 0,
      ofNetCents: 35500,
      currency: "USD",
      byCurrency: [],
    });
  });
});

describe("<LeftCreators />", () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockUser = { user_id: "u1", username: "owner" };
    mockChatter = null;
    mockSalesArchiveEnabled = true;
    saveBlobMock.mockClear();
    fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it("renders per-month rows with MTD label, totals, expandable chatters, and CSV download", async () => {
    fetchMock.mockImplementation((url: string) => {
      if (url === "/admin/left-creators/sales") {
        return Promise.resolve(jsonRes({ creators: [ARCHIVE_ONE] }));
      }
      if (url.startsWith("/admin/left-creators/acct_1/sales.csv")) {
        return Promise.resolve(
          new Response("id,amount_cents\n1,500\n", {
            status: 200,
            headers: {
              "content-type": "text/csv",
              "content-disposition": 'attachment; filename="left-creator-acct_1-20261215T100000-sales.csv"',
            },
          }),
        );
      }
      if (url === "/admin/backup/sales/disconnected") return Promise.resolve(jsonRes({ creators: [] }));
      return Promise.resolve(jsonRes({}, 404));
    });

    renderWithProviders(<LeftCreators />);

    const section = await screen.findByRole("region", { name: "Left Creators" });
    expect(within(section).getByText("Ella Rose")).toBeTruthy();
    expect(within(section).getByText("Left 2026-12-15")).toBeTruthy();
    expect(within(section).getByText("2026-11")).toBeTruthy();
    expect(within(section).getByText("2026-12")).toBeTruthy();
    expect(within(section).getByText("MTD")).toBeTruthy();
    expect(within(section).getByText("$450.00")).toBeTruthy();
    expect(within(section).getByText("$360.00")).toBeTruthy();
    expect(within(section).getByText("$355")).toBeTruthy();

    expect(within(section).queryByText("Alice")).toBeNull();
    fireEvent.click(within(section).getByRole("button", { name: /chatter breakdown/i }));
    expect(within(section).getByText("Alice")).toBeTruthy();
    expect(within(section).getByText("Unassigned")).toBeTruthy();

    fireEvent.click(within(section).getByRole("button", { name: /download csv/i }));
    await waitFor(() => {
      expect(saveBlobMock).toHaveBeenCalledTimes(1);
    });
    expect(saveBlobMock.mock.calls[0][0]).toBe("left-creator-acct_1-20261215T100000-sales.csv");
    const csvCall = fetchMock.mock.calls.find(([u]) => String(u).includes("/sales.csv"));
    expect(csvCall?.[0]).toBe("/admin/left-creators/acct_1/sales.csv?left_at=2026-12-15T10%3A00%3A00");

    const requestedUrls = fetchMock.mock.calls.map(([u]) => String(u));
    expect(requestedUrls.every((u) => u.startsWith("/admin/left-creators/") || u === "/admin/backup/sales/disconnected")).toBe(true);
  });

  it("lists disconnected Creators with their live sales CSV", async () => {
    const dead: LeftCreatorArchive = { ...ARCHIVE_ONE, account_id: "acct_dead", name: "Sienna", left_at: null, state: "disconnected" };
    fetchMock.mockImplementation((url: string) => {
      if (url === "/admin/left-creators/sales") return Promise.resolve(jsonRes({ creators: [] }));
      if (url === "/admin/backup/sales/disconnected") return Promise.resolve(jsonRes({ creators: [dead] }));
      if (url.startsWith("/admin/backup/sales/sales.csv")) {
        return Promise.resolve(new Response("account_id\nacct_dead\n", { status: 200, headers: { "content-type": "text/csv" } }));
      }
      return Promise.resolve(jsonRes({}, 404));
    });
    renderWithProviders(<LeftCreators />);
    const section = await screen.findByRole("region", { name: "Left Creators" });
    expect(within(section).getByText("Sienna")).toBeTruthy();
    expect(within(section).getByText("Disconnected")).toBeTruthy();
    fireEvent.click(within(section).getByRole("button", { name: /download csv/i }));
    await waitFor(() => expect(saveBlobMock).toHaveBeenCalledTimes(1));
    const csvCall = fetchMock.mock.calls.find(([u]) => String(u).includes("sales.csv"));
    expect(csvCall?.[0]).toBe("/admin/backup/sales/sales.csv?account_id=acct_dead");
  });

  it("shows an empty state when nobody left or disconnected", async () => {
    fetchMock.mockImplementation(() => Promise.resolve(jsonRes({ creators: [] })));
    renderWithProviders(<LeftCreators />);
    expect(await screen.findByText("No left or disconnected Creators.")).toBeTruthy();
  });

  it("renders nothing on 403", async () => {
    fetchMock.mockResolvedValue(jsonRes({ detail: "owner required" }, 403));
    const { container } = renderWithProviders(<LeftCreators />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await waitFor(() => expect(container.firstChild).toBeNull());
  });

  it("hides section and skips fetch for chatters", async () => {
    mockUser = null;
    mockChatter = { chatter_id: "c1", username: "carol" };
    const { container } = renderWithProviders(<LeftCreators />);
    expect(container.firstChild).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("hides section and skips fetch when left-creator sales is disabled", () => {
    mockSalesArchiveEnabled = false;
    const { container } = renderWithProviders(<LeftCreators />);
    expect(container.firstChild).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("caps retries on 500 and surfaces an error alert with Retry", async () => {
    fetchMock.mockImplementation((url: string) => Promise.resolve(
      url === "/admin/left-creators/sales" ? jsonRes({ detail: "boom" }, 500) : jsonRes({ creators: [] })));
    const leftCalls = () => fetchMock.mock.calls.filter(([u]) => u === "/admin/left-creators/sales").length;
    const qc = new QueryClient({ defaultOptions: { queries: { retryDelay: 0 } } });
    render(
      <QueryClientProvider client={qc}>
        <LeftCreators />
      </QueryClientProvider>,
    );
    await waitFor(() => expect(leftCalls()).toBe(3));
    expect(await screen.findByRole("alert")).toHaveTextContent(/could not load left creator sales/i);
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
    await new Promise((r) => setTimeout(r, 30));
    expect(leftCalls()).toBe(3);
  });

  it("renders native EUR currency and marks missing net amounts instead of showing $0", async () => {
    const eurArchive: LeftCreatorArchive = {
      ...ARCHIVE_ONE,
      account_id: "acct_eur",
      name: "Euro Model",
      platform: "fanvue",
      currency: "EUR",
      totals: {
        sales: 2,
        revenue_cents: 1200,
        gross_cents: 1200,
        net_cents: 0,
        net_missing_count: 2,
        of_net_cents: 0,
      },
      months: [
        {
          month: "2026-12",
          mtd: true,
          currency: "EUR",
          sales: 2,
          revenue_cents: 1200,
          gross_cents: 1200,
          net_cents: 500,
          net_missing_count: 1,
          of_net_cents: 0,
        },
      ],
      chatters: [
        {
          month: "2026-12",
          mtd: true,
          currency: "EUR",
          employee_id: 7,
          employee_name: "Alice",
          sales: 1,
          gross_cents: 600,
          net_cents: 0,
          net_missing_count: 1,
        },
      ],
    };
    fetchMock.mockImplementation((url: string) =>
      Promise.resolve(jsonRes({ creators: url === "/admin/left-creators/sales" ? [eurArchive] : [] })));
    renderWithProviders(<LeftCreators />);
    const section = await screen.findByRole("region", { name: "Left Creators" });
    expect(within(section).getAllByText("€12.00").length).toBeGreaterThan(0);
    expect(within(section).getByText("€5.00 (1 missing)")).toBeTruthy();
    fireEvent.click(within(section).getByRole("button", { name: /chatter breakdown/i }));
    expect(within(section).getByText("€6.00")).toBeTruthy();
    expect(within(section).getAllByText("—").length).toBeGreaterThanOrEqual(2);
  });
});
