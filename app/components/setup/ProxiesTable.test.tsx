import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), delete: vi.fn(), post: vi.fn() } }));

import CreatorEgressTable from "@/components/setup/CreatorEgressTable";
import ProxiesTable, { pagerItems, speedMs } from "@/components/setup/ProxiesTable";
import { relay } from "@/lib/relay";
const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayDelete = relay.delete as unknown as Mock;

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  relayGet.mockReset();
  relayPost.mockReset();
  relayDelete.mockReset();
  relayGet.mockResolvedValue({ proxies: [], pool: { size: 0, account_ids: [] }, accounts: [] });
});
afterEach(() => { cleanup(); });

it("tests the proxy in the Creator's Cell and displays its original label", () => {
  const first = { label: "shared", scheme: "http", host: "first.invalid", port: 8080, cell: "s02",
    assigned_accounts: [{ id: "10" }] };
  const second = { ...first, host: "second.invalid", cell: "s03" };
  const onTest = vi.fn();
  render(<CreatorEgressTable
    proxies={[first, second]}
    accounts={[{ id: "10", cell: "s03", is_active: true, proxy_down: false }]}
    loading={false}
    unavailable={false}
    onTest={onTest}
    testResultFor={() => undefined}
    testingKey={null}
  />);
  expect(screen.getByText("shared", { exact: true })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Test" }));
  expect(onTest).toHaveBeenCalledWith(second);
});

it("reads a pool row from an older Cell without account_ids", () => {
  render(<CreatorEgressTable
    proxies={[]}
    pool={{ size: 2, bad: 0, account_ids: ["10"], proxies: [
      { slot: 1, cell: "s02", health: { state: "healthy", down: false }, ttfb_ms: null, creators: 1 },
    ] }}
    accounts={[{ id: "10", cell: "s02", is_active: true, proxy_down: false }]}
    loading={false}
    unavailable={false}
    onTest={vi.fn()}
    testResultFor={() => undefined}
    testingKey={null}
  />);
  expect(screen.getByText("Inflowwww pool")).toBeInTheDocument();
});

describe("ProxiesTable paste proxies", () => {
  it("posts the text and scheme, shows Added N and per-line errors, refreshes the table", async () => {
    const text = "u:secret@1.1.1.1:8000\n2.2.2.2:9000:u:secret\nnot a proxy";
    relayPost.mockResolvedValue({
      added: [
        { label: "1.1.1.1:8000", host: "1.1.1.1", port: 8000, scheme: "socks5", username: "u" },
        { label: "2.2.2.2:9000", host: "2.2.2.2", port: 9000, scheme: "socks5", username: "u" },
      ],
      errors: [{ line: 3, text_redacted: "not a proxy", reason: "unrecognised format" }],
    });
    const invalidate = vi.spyOn(client, "invalidateQueries");
    render(<ProxiesTable />, { wrapper });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/proxies", undefined));
    fireEvent.click(screen.getByRole("button", { name: "Add new proxy" }));
    expect(screen.getByRole("dialog", { name: "Add new proxy" })).toHaveClass("bg-[#1f1f1f]");
    expect(screen.getByLabelText("Paste proxies (one per line)")).toHaveClass("bg-bg", "border-border");

    fireEvent.change(screen.getByLabelText("Paste proxies (one per line)"), { target: { value: text } });
    fireEvent.change(screen.getByLabelText("Scheme"), { target: { value: "socks5" } });
    fireEvent.click(screen.getByRole("button", { name: "Add all" }));

    await waitFor(() => expect(screen.getByText(/Added 2/)).toBeInTheDocument());
    expect(relayPost).toHaveBeenCalledWith("/admin/proxies/bulk", { text, scheme: "socks5" }, { cellId: null });
    expect(screen.getByText(/1\.1\.1\.1:8000, 2\.2\.2\.2:9000/)).toBeInTheDocument();
    expect(screen.getByText(/Line 3: unrecognised format/)).toBeInTheDocument();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["proxies"] });
    for (const m of client.getMutationCache().getAll()) {
      expect(JSON.stringify(m.state.variables ?? null)).not.toContain("secret");
    }
  });
});

describe("ProxiesTable Add new proxy modal", () => {
  it("says a taken label under Proxy label, other problems only on Add proxy's tooltip; a reopen starts the paste box empty", async () => {
    relayGet.mockResolvedValue({ proxies: [{ label: "1.2.3.4:9090" }], pool: { size: 0, account_ids: [] }, accounts: [] });
    render(<ProxiesTable />, { wrapper });
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith("/admin/proxies", undefined));
    fireEvent.click(screen.getByRole("button", { name: "Add new proxy" }));
    const dialog = within(screen.getByRole("dialog", { name: "Add new proxy" }));
    const add = dialog.getByRole("button", { name: "Add proxy" });
    await waitFor(() => expect(add).toHaveAttribute("title", "Fill in Proxy label"));
    expect(dialog.queryByText("Fill in Proxy label")).toBeNull();

    fireEvent.click(dialog.getByRole("radio", { name: "http" }));
    fireEvent.change(dialog.getByLabelText("IP address"), { target: { value: "1.2.3.4" } });
    fireEvent.change(dialog.getByLabelText("Port"), { target: { value: "9090" } });
    expect(dialog.getByText('A proxy named "1.2.3.4:9090" already exists')).toBeInTheDocument();
    expect(add).toBeDisabled();

    fireEvent.change(dialog.getByLabelText("Paste proxies (one per line)"), { target: { value: "u:p@5.5.5.5:1" } });
    fireEvent.click(dialog.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Add new proxy" }));
    expect(screen.getByLabelText("Paste proxies (one per line)")).toHaveValue("");
    expect(screen.getByLabelText("IP address")).toHaveValue("");
    expect(screen.getByLabelText("Port")).toHaveValue("");
    expect(screen.getByRole("radio", { name: "http" })).not.toBeChecked();
  });
});

describe("ProxiesTable proxy health", () => {
  it("reads Unavailable with the reason while the relay holds a proxy bad, whatever its stored IP", async () => {
    relayGet.mockResolvedValue({
      proxies: [{
        label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.7",
        health: { state: "bad", errors: 3, bad_since: 1_800_000_000, next_recheck_at: 1_800_000_040 },
      }, {
        label: "hu-2", host: "q.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.8",
        health: { state: "healthy", errors: 0 },
      }],
      pool: { size: 0, account_ids: [] },
      accounts: [],
    });
    render(<ProxiesTable />, { wrapper });
    await screen.findByText("hu-1");
    expect(screen.getByText(/unreachable since .* \(3 refused\) — recheck at/)).toBeInTheDocument();
    expect(screen.getByText("Unavailable")).toBeInTheDocument();
    expect(screen.getByText("Available")).toBeInTheDocument();
    expect(screen.getByText("203.0.113.8")).toBeInTheDocument();
    expect(screen.queryByText("203.0.113.7")).not.toBeInTheDocument();
  });
});

describe("ProxiesTable refusal rate", () => {
  it("shows refusing N% over the window next to the health text, only when the provider refused a call", async () => {
    const refusals = (refused: number, calls: number, pct: number) => ({ window_s: 600, refused, calls, pct });
    relayGet.mockResolvedValue({
      proxies: [{
        label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.7",
        health: { state: "healthy", errors: 0, refusals: refusals(32, 100, 32.4), inflight: 2, inflight_peak: 6 },
      }, {
        label: "hu-2", host: "q.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.8",
        health: { state: "healthy", errors: 0, refusals: refusals(0, 40, 0) },
      }, {
        label: "hu-3", host: "r.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.9",
        health: { state: "bad", bad_reason: "down", errors: 3, bad_since: 1_800_000_000, refusals: refusals(9, 20, 45) },
      }, {
        label: "hu-4", host: "s.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.10",
        health: { state: "bad", bad_reason: "flapping", errors: 0, bad_since: 1_800_000_000,
                  next_recheck_at: 1_800_000_060, refusals: refusals(27, 100, 27.2) },
      }, {
        label: "hu-5", host: "t.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.11",
        health: { state: "bad", bad_reason: "flapping", errors: 0, bad_since: 1_800_000_000,
                  next_recheck_at: 1_800_000_060, refusals: { window_s: 600, refused: 0, calls: 3, pct: 0 } },
      }, {
        label: "hu-6", host: "u.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.12",
        health: { state: "healthy", errors: 0, refusals: { window_s: 45, refused: 9, calls: 30, pct: 30 } },
      }, {
        label: "hu-7", host: "v.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.13",
        health: { state: "healthy", errors: 0, refusals: { window_s: 600, pct: 12.6 } },
      }, {
        label: "hu-8", host: "w.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.14",
        health: { state: "healthy", errors: 0, refusals: { window_s: 600, pct: 0 } },
      }],
      pool: { size: 0, account_ids: [] },
      accounts: [],
    });
    render(<ProxiesTable />, { wrapper });
    await screen.findByText("hu-1");
    expect(screen.getByText("203.0.113.7 · refusing 32% (10 min)")).toBeInTheDocument();
    expect(screen.getByText("203.0.113.8")).toBeInTheDocument();
    expect(screen.getByText(/unreachable since .* \(3 refused\) · refusing 45% \(10 min\)/)).toBeInTheDocument();
    expect(screen.getByText(/^refusing 27% \(10 min\) since .* — recheck at .*$/)).toBeInTheDocument();
    expect(screen.queryByText(/0 refused/)).not.toBeInTheDocument();
    expect(screen.getAllByText(/unreachable/)).toHaveLength(1);
    expect(screen.getByText(/^was refusing — recheck at .*$/)).toBeInTheDocument();
    expect(screen.queryByText(/refusing 0%/)).not.toBeInTheDocument();
    expect(screen.getByText("203.0.113.12 · refusing 30% (45 s)")).toBeInTheDocument();
    expect(screen.getByText("203.0.113.13 · refusing 13% (10 min)")).toBeInTheDocument();
    expect(screen.getByText("203.0.113.14")).toBeInTheDocument();
    expect(screen.getAllByText(/refusing \d/)).toHaveLength(5);
  });
});

describe("speedMs", () => {
  const base = { label: "hu-1", host: "p.invalid", port: 8080, scheme: "http" };
  const probe = (ok: boolean, ago: number) => ({ state: "healthy" as const, errors: 0, probe: { ok, ttfb_ms: 250 }, probed_at: 10_000 - ago });
  it.each([
    ["the relay's own ttfb", { ttfb_ms: 412, health: probe(true, 60) }, 412],
    ["the relay says stale", { ttfb_ms: null, health: probe(true, 60) }, null],
    ["an old relay: a fresh probe", { health: probe(true, 60) }, 250],
    ["an old relay: a probe past 6 h", { health: probe(true, 7 * 3600) }, null],
    ["an old relay: a failed probe", { health: probe(false, 60) }, null],
  ])("%s", (_name, extra, want) => {
    expect(speedMs({ ...base, ...extra }, 10_000)).toBe(want);
  });
});

describe("ProxiesTable Test button", () => {
  it("shows the test's time in Speed", async () => {
    relayGet.mockResolvedValue({
      proxies: [{ label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", assigned_accounts: [], user_id: 7,
                  ttfb_ms: 900, health: { state: "healthy", errors: 0 } }],
      pool: { size: 0, account_ids: [] },
      accounts: [],
    });
    relayPost.mockResolvedValue({ ok: true, ip: "203.0.113.7", ttfb_ms: 210 });
    render(<ProxiesTable />, { wrapper });
    await screen.findByText("900 ms");
    fireEvent.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByText("210 ms")).toBeInTheDocument();
  });
});

describe("ProxiesTable delete of a proxy in use", () => {
  it("shows the Relay's 409 message naming the Creators that use it", async () => {
    relayGet.mockResolvedValue({
      proxies: [{ label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", assigned_accounts: [] }],
      pool: { size: 0, account_ids: [] },
      accounts: [],
    });
    relayDelete.mockRejectedValue(Object.assign(new Error("Proxy already in use by Jade. Unbind it first."), { status: 409 }));
    render(<ProxiesTable />, { wrapper });
    fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Proxy already in use by Jade. Unbind it first.");
    expect(relayDelete).toHaveBeenCalledWith("/admin/proxies/hu-1", { cellId: null });
    await waitFor(() => expect(relayGet.mock.calls.filter(([p]) => p === "/admin/proxies").length).toBeGreaterThan(1));
  });
});

describe("ProxiesTable delete modal", () => {
  it("is a modal-stack dialog: Escape closes it, deletes nothing, and focus returns to the row's Delete", async () => {
    relayGet.mockResolvedValue({
      proxies: [{ label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", assigned_accounts: [] }],
      pool: { size: 0, account_ids: [] },
      accounts: [],
    });
    const user = userEvent.setup();
    render(<ProxiesTable />, { wrapper });
    const trigger = await screen.findByRole("button", { name: "Delete" });
    await user.click(trigger);
    const dialog = screen.getByRole("dialog", { name: "Delete proxy" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.contains(document.activeElement)).toBe(true);
    for (let i = 0; i < 4; i++) {
      await user.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(document.activeElement).toBe(trigger);
    expect(relayDelete).not.toHaveBeenCalled();
  });
});

describe("pagerItems", () => {
  it.each<[string, number, number, Array<number | "prev5" | "next5">]>([
    ["1 page", 1, 1, [1]],
    ["≤7 pages: every page", 4, 7, [1, 2, 3, 4, 5, 6, 7]],
    ["first of 20", 1, 20, [1, 2, 3, 4, 5, "next5", 20]],
    ["3 of 20: no prev5 yet", 3, 20, [1, 2, 3, 4, 5, "next5", 20]],
    ["5 of 20: prev5 appears", 5, 20, [1, "prev5", 3, 4, 5, 6, 7, "next5", 20]],
    ["middle of 20", 10, 20, [1, "prev5", 8, 9, 10, 11, 12, "next5", 20]],
    ["18 of 20: no next5", 18, 20, [1, "prev5", 16, 17, 18, 19, 20]],
    ["last of 20", 20, 20, [1, "prev5", 16, 17, 18, 19, 20]],
  ])("%s", (_, page, pages, items) => {
    expect(pagerItems(page, pages)).toEqual(items);
  });
});

describe("ProxiesTable speed, quality, failover, shared, pool", () => {
  const slot = (n: number, extra: Record<string, unknown> = {}) => ({
    slot: n, health: { state: "healthy", down: false }, ttfb_ms: 120 + n, creators: n, account_ids: [], ...extra,
  });

  it("shows Speed and Quality with empty states, the last failover, a Shared tag on shared defaults, and the pool read-only", async () => {
    relayGet.mockResolvedValue({
      proxies: [{
        label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.7",
        user_id: null, quality: "slow", ttfb_ms: 412,
        health: { state: "healthy", errors: 0, probe: { ok: true, ttfb_ms: 999 },
                  last_failover: { at: 1_800_000_000, moved: [{ account_id: "10", to: "hu-2" }, { account_id: "11", to: "hu-2" }] } },
      }, {
        label: "hu-2", host: "q.invalid", port: 8080, scheme: "http", assigned_accounts: [], verified_ip: "203.0.113.8",
        user_id: 7, health: { state: "healthy", errors: 0, probe: { ok: true, ttfb_ms: 300 } },
      }, {
        label: "hu-3", host: "r.invalid", port: 8080, scheme: "http", assigned_accounts: [],
        quality: "ok", health: { state: "healthy", errors: 0 },
      }],
      pool: { size: 2, bad: 1, account_ids: ["10"], proxies: [
        slot(1, { account_ids: ["10"], host: "pool.invalid", username: "pooluser" }), slot(2, { health: { state: "bad", down: true }, ttfb_ms: null }),
      ] },
      accounts: [{ id: "10", nickname: "Jade", has_session: true }],
    });
    render(<ProxiesTable />, { wrapper });
    await screen.findByText("hu-1");
    const custom = screen.getAllByRole("table")[0];
    expect(within(custom).getByRole("columnheader", { name: "Speed" })).toBeInTheDocument();
    expect(within(custom).getByRole("columnheader", { name: "Quality" })).toBeInTheDocument();
    const [row1, row2, row3] = within(custom).getAllByRole("row").slice(1);
    expect(within(row1).getByText("412 ms")).toBeInTheDocument();
    expect(within(row1).getByText("slow")).toBeInTheDocument();
    expect(within(row1).getByText("Shared")).toBeInTheDocument();
    expect(within(row1).getByText(/^failed over 2 → hu-2 at .+$/)).toBeInTheDocument();
    expect(within(row2).getAllByText("—")).toHaveLength(2);
    expect(within(row2).queryByText("ok")).toBeNull();
    expect(within(row2).queryByText("Shared")).toBeNull();
    expect(within(row3).getByText("ok")).toBeInTheDocument();
    expect(within(row3).getByText("Shared")).toBeInTheDocument();
    expect(within(row2).queryByText(/failed over/)).toBeNull();

    const pool = screen.getByRole("table", { name: "Inflowwww pool" });
    expect(within(pool).queryByRole("button")).toBeNull();
    const [p1, p2] = within(pool).getAllByRole("row").slice(1);
    expect(within(p1).getByText("slot 1")).toBeInTheDocument();
    expect(within(p1).getByText("healthy")).toBeInTheDocument();
    expect(within(p1).getByText("121 ms")).toBeInTheDocument();
    expect(within(p1).getByText("1")).toBeInTheDocument();
    expect(within(p2).getByText("down")).toBeInTheDocument();
    expect(within(p2).getByText("—")).toBeInTheDocument();
    expect(screen.queryByText(/pool\.invalid|pooluser/)).toBeNull();

    const egress = screen.getByRole("table", { name: "Creator egress" });
    expect(within(egress).getByText("Inflowwww pool · slot 1")).toBeInTheDocument();
    expect(within(egress).queryByText("No custom proxy")).toBeNull();
    expect(within(egress).getByRole("button", { name: "Test" })).toBeDisabled();
  });

  it("names a hidden failover target without its label and hides the pool section when the pool is empty", async () => {
    relayGet.mockResolvedValue({
      proxies: [{
        label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", assigned_accounts: [],
        health: { state: "bad", errors: 3, last_failover: { at: 1_800_000_000, moved: [{ account_id: "10", to: null }] } },
      }],
      pool: { size: 0, bad: 0, account_ids: [], proxies: [] },
      accounts: [],
    });
    render(<ProxiesTable />, { wrapper });
    await screen.findByText("hu-1");
    expect(screen.getByText(/^failed over 1 → another proxy at .+$/)).toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Inflowwww pool" })).toBeNull();
    expect(screen.queryByText(/Inflowwww pool/)).toBeNull();
    expect(screen.getByRole("navigation", { name: "Pagination" })).toHaveClass("justify-end");
  });
});

describe("ProxiesTable Edit button", () => {
  it("opens the edit modal pre-filled and upserts via POST /admin/proxies", async () => {
    relayGet.mockResolvedValue({
      proxies: [{ label: "hu-1", host: "p.invalid", port: 8080, scheme: "http", username: "u", notes: "old", assigned_accounts: [] }],
      pool: { size: 0, account_ids: [] },
      accounts: [],
    });
    relayPost.mockResolvedValue({ ok: true, proxy: { label: "hu-1", host: "q.invalid", port: 9090, scheme: "socks5" } });
    render(<ProxiesTable />, { wrapper });
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const dialog = within(screen.getByRole("dialog", { name: "Edit proxy" }));
    expect(dialog.getByLabelText("Proxy label")).toHaveValue("hu-1");
    expect(dialog.getByLabelText("Proxy label")).toBeDisabled();
    fireEvent.change(dialog.getByLabelText("IP address"), { target: { value: "q.invalid" } });
    fireEvent.change(dialog.getByLabelText("Port"), { target: { value: "9090" } });
    fireEvent.click(dialog.getByRole("radio", { name: "socks" }));
    fireEvent.click(dialog.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/proxies",
      { label: "hu-1", scheme: "socks5", host: "q.invalid", port: 9090, username: "u", password: null, notes: "old" },
      { cellId: null },
    ));
    expect(await screen.findByRole("status")).toHaveTextContent("Proxy updated");
  });
});
