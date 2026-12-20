import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";

vi.mock("next/navigation", async (importOriginal) => ({
  ...(await importOriginal<typeof import("next/navigation")>()),
  usePathname: () => "/share/7.s3cret",
}));

import ShareReport from "@/components/growth/ShareReport";
import { renderWithProviders } from "@/test-utils";

const answer = (status: number, body: unknown = {}) =>
  vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(body), { status }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

describe("ShareReport", () => {
  it("reads the key's data once and draws the Overview KPI grid and links, with earnings when included", async () => {
    const f = answer(200, {
      name: "For Bob", kind: "trial", include_earnings: true, updated_at: "2026-10-19T10:00:00Z",
      expires_at: "2026-10-26T10:00:00Z", ready: true,
      links: [{ name: "Reddit trial", created_at: null, claims: 2, clicks: 40, earnings_cents: 800, fans_who_spent: 1, fans_counted: 2 }],
    });
    renderWithProviders(<ShareReport />);
    expect(await screen.findByRole("heading", { name: "For Bob" })).toBeTruthy();
    expect(f).toHaveBeenCalledWith("/share/7.s3cret/data", expect.objectContaining({ credentials: "omit" }));

    expect(screen.getByRole("heading", { name: "Overview" })).toBeTruthy();
    const overview = screen.getByRole("list", { name: "Overview metrics" });
    expect(within(overview).getByRole("group", { name: "Total claims" }).textContent).toContain("2");
    expect(within(overview).getByRole("group", { name: "Clicks" }).textContent).toContain("40");
    expect(within(overview).getByRole("group", { name: "Total earnings" }).textContent).toContain("$8");
    expect(within(overview).getByRole("group", { name: "Fans who spent" }).textContent).toContain("1");
    expect(within(overview).getByRole("group", { name: "Spend/Claim" }).textContent).toContain("50.00%");

    const row = screen.getByText("Reddit trial").closest("tr")!;
    expect([...row.querySelectorAll("td")].map((td) => td.textContent)).toEqual(
      ["Reddit trial", "—", "2", "40", "$8", "1", "50.00%"]);
  });

  it("tracking links: — for a pre-ledger link, partial Overview KPIs, and the ledger start under the table", async () => {
    const coverage = { since: "2026-09-10T00:00:00Z", incomplete: true };
    answer(200, {
      name: "For Ann", kind: "campaign", include_earnings: true, updated_at: "2026-10-19T10:00:00Z",
      expires_at: "2026-10-26T10:00:00Z", ready: true,
      links: [
        { name: "Old", created_at: null, clicks: 5, subscribers: 2, earnings_cents: null, fans_who_spent: null, fans_counted: 2, pre_ledger: true, coverage },
        { name: "New", created_at: null, clicks: 9, subscribers: 3, earnings_cents: 700, fans_who_spent: 1, fans_counted: 3, pre_ledger: false, coverage },
      ],
    });
    renderWithProviders(<ShareReport />);
    expect(await screen.findByRole("heading", { name: "For Ann" })).toBeTruthy();

    const overview = screen.getByRole("list", { name: "Overview metrics" });
    expect(within(overview).getByRole("group", { name: "Total clicks" }).textContent).toContain("14");
    expect(within(overview).getByRole("group", { name: "Total subscribers" }).textContent).toContain("5");
    expect(within(overview).getByRole("group", { name: "Total earnings" }).textContent).toContain("$7 *");
    expect(within(overview).getByRole("group", { name: "Fans who spent" }).textContent).toContain("1 *");
    expect(within(overview).getByRole("group", { name: "Spending CVR" }).textContent).toContain("33.33% *");

    const cells = (name: string) => [...screen.getByText(name).closest("tr")!.querySelectorAll("td")];
    expect(cells("Old")[4].textContent).toBe("—");
    expect(cells("Old")[4].getAttribute("title")).toMatch(/before our earnings history/);
    expect(cells("New")[4].textContent).toBe("$7");
    expect(screen.getByText(/Earnings since \S*2026\S* \(incomplete\)\./)).toBeTruthy();
  });

  it("F1: public report Overview shows no earnings, money, or Spend KPI when include_earnings is false", async () => {
    answer(200, {
      name: "No Earnings Trial", kind: "trial", include_earnings: false, updated_at: "2026-10-19T10:00:00Z",
      expires_at: "2026-10-26T10:00:00Z", ready: true,
      links: [
        { name: "Link A", created_at: null, claims: 12, clicks: 100 },
        { name: "Link B", created_at: null, claims: 8, clicks: 50 },
      ],
    });
    renderWithProviders(<ShareReport />);
    expect(await screen.findByRole("heading", { name: "No Earnings Trial" })).toBeTruthy();

    const overview = screen.getByRole("list", { name: "Overview metrics" });
    expect(within(overview).getByRole("group", { name: "Total claims" }).textContent).toContain("20");
    expect(within(overview).getByRole("group", { name: "Clicks" }).textContent).toContain("150");
    expect(within(overview).queryByRole("group", { name: /earnings/i })).toBeNull();
    expect(within(overview).queryByRole("group", { name: /spent/i })).toBeNull();
    expect(within(overview).queryByRole("group", { name: /spend/i })).toBeNull();
    expect(document.body.textContent).not.toMatch(/\$|Total earnings|Fans who spent|Spend\/Claim|Spending CVR/);
  });

  it("says when the link expired, and when it is unknown", async () => {
    answer(410);
    renderWithProviders(<ShareReport />);
    await waitFor(() => expect(screen.getByRole("heading", { name: "This share link has expired" })).toBeTruthy());
    cleanup();
    answer(404);
    renderWithProviders(<ShareReport />);
    await waitFor(() => expect(screen.getByRole("heading", { name: "Share link not found" })).toBeTruthy());
  });
});
