import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() } };
});
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/UserContext")>()),
  useUser: () => ({ user: { user_id: "owner-1" } }),
}));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: null }) }));
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/ChatterContext")>()),
  useChatter: () => ({ chatter: null }),
}));

import LinksListFrame, { useFrameFilters } from "@/components/growth/LinksListFrame";
import ShareLinksPanel from "@/components/growth/ShareLinksPanel";
import { LinkDetails } from "@/components/growth/TrackingLinkDetails";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const relayGet = relay.get as unknown as Mock;

function setScrollMetrics(el: HTMLElement, { scrollLeft, clientWidth, scrollWidth }: {
  scrollLeft: number; clientWidth: number; scrollWidth: number;
}) {
  Object.defineProperty(el, "scrollLeft", { configurable: true, value: scrollLeft });
  Object.defineProperty(el, "clientWidth", { configurable: true, value: clientWidth });
  Object.defineProperty(el, "scrollWidth", { configurable: true, value: scrollWidth });
}

function Harness() {
  const filters = useFrameFilters({});
  return (
    <LinksListFrame
      variant="TRACKING"
      accountId="a1"
      onAccountChange={() => {}}
      filters={filters}
      sources={[]}
      tags={[]}
      switches={null}
      onCreate={() => {}}
      onExport={() => {}}
      exportTitle="Export"
      update={null}
      loading={false}
      columns={[{ title: "Clicks", width: 120, cell: (r) => r.clicks }]}
      rows={[{ id: "1", name: "Alpha", created_at: null, clicks: 42 }]}
      rowKey={(r) => r.id}
      rowName={(r) => r.name}
      nameCell={(r) => <span>{r.name}</span>}
      actions={() => <button type="button">Details</button>}
    />
  );
}

beforeEach(() => {
  relayGet.mockReset();
  relayGet.mockImplementation((path: string) => {
    const p = String(path);
    if (p === "/admin/accounts") return Promise.resolve({ accounts: [{ id: "a1", nickname: "Creator A", has_session: true }], active_account_id: "a1" });
    if (p === "/admin/settings/applied") {
      return Promise.resolve({
        preferences: { tz: null, report_tz: "UTC", week_start: "monday" },
        messaging: { ai_translation: true },
        permissions: { enforced: false, pages: null, scope: "all", denied_actions: [] },
      });
    }
    if (p.startsWith("/admin/link-shares")) {
      return Promise.resolve({
        limit: 50,
        shares: [{
          id: 1, name: "Agency share", path: "/s/abc", of_ids: [10],
          include_earnings: true, created_at: "2026-03-01T00:00:00Z",
          expires_at: "2026-03-08T00:00:00Z", status: "active",
        }],
      });
    }
    if (/^\/admin\/of-tracking-links\/\d+\/fans/.test(p)) {
      return Promise.resolve({
        fans: [{
          fan_id: 99, name: "Jane", username: "jane", net_missing_count: 0, also_claimed_by: [],
          total_cents: 5000, total_net_cents: 4000, subs_cents: 5000, subs_net_cents: 4000,
          posts_cents: 0, posts_net_cents: 0, messages_cents: 0, messages_net_cents: 0,
          streams_cents: 0, streams_net_cents: 0, tips_cents: 0, tips_net_cents: 0,
          other_cents: 0, other_net_cents: 0,
        }],
        currency: "USD",
      });
    }
    if (/^\/admin\/of-tracking-links\/\d+\/lifetime/.test(p)) return Promise.resolve({ fans: {}, as_of: null });
    return Promise.resolve({});
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("LinksListFrame sticky scroll and bounded height", () => {
  it("applies bounded vertical scroll, sticky thead, and scroll-reactive left/right pin shadows", () => {
    let roCallback: ResizeObserverCallback | null = null;
    class FakeResizeObserver {
      constructor(cb: ResizeObserverCallback) { roCallback = cb; }
      observe() {}
      disconnect() {}
    }
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);

    renderWithProviders(<Harness />);
    const table = screen.getByRole("table", { name: "Links list" });
    const wrapper = table.parentElement as HTMLElement;
    const thead = table.querySelector("thead") as HTMLElement;

    expect(wrapper.className).toContain("max-h-[calc(100dvh-300px)]");
    expect(wrapper.className).toContain("overflow-auto");
    expect(thead.className).toContain("sticky");
    expect(thead.className).toContain("top-0");
    expect(thead.className).toContain("z-10");

    const nameTh = within(table).getByRole("columnheader", { name: "Tracking link" });
    const actionsTh = within(table).getByRole("columnheader", { name: "Actions" });
    const row = within(table).getByText("Alpha").closest("tr") as HTMLElement;
    const cells = within(row).getAllByRole("cell");
    const nameTd = cells[0];
    const actionsTd = cells[2];

    expect(nameTh.className).not.toContain("after:border-r");
    expect(nameTd.className).not.toContain("after:border-r");
    expect(actionsTh.className).not.toContain("after:border-l");
    expect(actionsTd.className).not.toContain("after:border-l");

    setScrollMetrics(wrapper, { scrollLeft: 0, clientWidth: 600, scrollWidth: 1200 });
    act(() => { roCallback?.([], {} as ResizeObserver); });
    expect(nameTh.className).not.toContain("after:border-r");
    expect(nameTd.className).not.toContain("after:border-r");
    expect(actionsTh.className).toContain("after:border-l");
    expect(actionsTd.className).toContain("after:border-l");

    setScrollMetrics(wrapper, { scrollLeft: 120, clientWidth: 600, scrollWidth: 1200 });
    fireEvent.scroll(wrapper);
    expect(nameTh.className).toContain("after:border-r");
    expect(nameTd.className).toContain("after:border-r");
    expect(actionsTh.className).toContain("after:border-l");
    expect(actionsTd.className).toContain("after:border-l");

    setScrollMetrics(wrapper, { scrollLeft: 600, clientWidth: 600, scrollWidth: 1200 });
    fireEvent.scroll(wrapper);
    expect(nameTh.className).toContain("after:border-r");
    expect(nameTd.className).toContain("after:border-r");
    expect(actionsTh.className).not.toContain("after:border-l");
    expect(actionsTd.className).not.toContain("after:border-l");
  });
});

describe("ShareLinksPanel sticky columns", () => {
  it("pins the Name and Actions columns on horizontal scroll", async () => {
    renderWithProviders(
      <ShareLinksPanel accountId="a1" onAccountChange={() => {}} kind="campaign" links={[{ ofId: 10, name: "Link 1" }]} />,
    );
    const table = await screen.findByRole("table", { name: "Share links" });
    await waitFor(() => expect(within(table).getByText("Agency share")).toBeTruthy());

    const nameTh = within(table).getByRole("columnheader", { name: "Name" });
    const actionsTh = within(table).getByRole("columnheader", { name: "Actions" });
    const row = within(table).getByText("Agency share").closest("tr") as HTMLElement;
    const cells = within(row).getAllByRole("cell");
    const nameTd = cells[0];
    const actionsTd = cells[6];

    expect(nameTh.className).toContain("md:sticky");
    expect(nameTh.className).toContain("md:left-0");
    expect(actionsTh.className).toContain("md:sticky");
    expect(actionsTh.className).toContain("md:right-0");
    expect(nameTd.className).toContain("md:sticky");
    expect(nameTd.className).toContain("md:left-0");
    expect(nameTd.className).toContain("bg-hb-bg");
    expect(actionsTd.className).toContain("md:sticky");
    expect(actionsTd.className).toContain("md:right-0");
    expect(actionsTd.className).toContain("bg-hb-bg");
  });
});

describe("TrackingLinkDetails sticky Fan column", () => {
  it("pins the Fan header, row cell, and Total row cell on horizontal scroll", async () => {
    renderWithProviders(
      <LinkDetails
        accountId="a1"
        link={{
          id: 1, code: 11, name: "Link one", url: "https://example.test/c11",
          url_verified: false, clicks: 10, subscribers: 1, created_at: null,
          end_date: null, is_deleted: false, source: "onlyfans",
        }}
        net
        onBack={() => {}}
      />,
    );
    const table = screen.getByRole("table", { name: "Link fans" });
    await waitFor(() => expect(within(table).getByText("Jane")).toBeTruthy());

    const fanTh = within(table).getByRole("columnheader", { name: "Fan" });
    const fanTd = within(table).getByText("Jane").closest("td") as HTMLElement;
    const totalTd = within(table).getByText("Total:").closest("td") as HTMLElement;

    expect(fanTh.className).toContain("md:sticky");
    expect(fanTh.className).toContain("md:left-0");
    expect(fanTd.className).toContain("md:sticky");
    expect(fanTd.className).toContain("md:left-0");
    expect(fanTd.className).toContain("bg-hb-bg");
    expect(totalTd.className).toContain("md:sticky");
    expect(totalTd.className).toContain("md:left-0");
    expect(totalTd.className).toContain("bg-hb-bg");
  });
});
