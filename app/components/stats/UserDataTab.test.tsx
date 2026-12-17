import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn() } };
});


import UserDataTab from "@/components/stats/UserDataTab";
import { relay } from "@/lib/relay";

afterEach(() => cleanup());

describe("UserDataTab labels", () => {
  it("titles the Fan data panel Inflowwww extra", () => {
    (relay.get as unknown as Mock).mockResolvedValue({ accounts: [], rows: [] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><UserDataTab accountId="7" /></QueryClientProvider>);
    const heading = screen.getByRole("heading", { name: "User data" });
    expect(heading.closest("[title]")?.getAttribute("title")).toBe("Inflowwww extra");
  });

  it("prints each fan's spend in its Creator's currency, — for a Creator banking more than one", async () => {
    const row = (fan_id: number, total_spend: number, currency: string | null) => ({
      account_id: "7", fan_name: `Fan ${fan_id}`, fan_id, chat_id: fan_id, nickname: "", short_bio: "", bullet_points: "",
      q1: "", q2: "", q3: "", tease1: "", tease2: "", tease3: "", total_spend, message_count: 0, last_updated: "", note_on_of: "", currency,
    });
    (relay.get as unknown as Mock).mockResolvedValue({ rows: [row(1, 12.5, "USD"), row(2, 20.11, "EUR"), row(3, 9, null)], count: 3, columns: [] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><UserDataTab accountId="7" /></QueryClientProvider>);
    await screen.findByText("Fan 3");
    const cells = screen.getAllByRole("row").slice(1).map((r) => r.querySelector("td.font-medium")?.textContent);
    expect(cells).toEqual(["$13", "€20.11", "—"]);
  });

  it("paginates with limit=50 and loads next page on demand", async () => {
    const row = (fan_id: number) => ({
      account_id: "7", fan_name: `Fan ${fan_id}`, fan_id, chat_id: fan_id, nickname: "", short_bio: "", bullet_points: "",
      q1: "", q2: "", q3: "", tease1: "", tease2: "", tease3: "", total_spend: 10, message_count: 1, last_updated: "", note_on_of: "", currency: "USD",
    });
    const get = relay.get as unknown as Mock;
    get.mockReset()
      .mockResolvedValueOnce({ rows: [row(1)], count: 1, has_more: true, columns: [] })
      .mockResolvedValueOnce({ rows: [row(2)], count: 1, has_more: false, columns: [] });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><UserDataTab accountId="7" /></QueryClientProvider>);
    await screen.findByText("Fan 1");
    expect(screen.getByText("1+ fans")).toBeTruthy();
    expect(get.mock.calls[0][0]).toContain("limit=50");
    expect(get.mock.calls[0][0]).toContain("offset=0");
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("Fan 2");
    expect(screen.getByText("2 fans")).toBeTruthy();
    expect(get.mock.calls[1][0]).toContain("offset=1");
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("queries the server with q so search finds fans past the first page", async () => {
    const row = (fan_id: number, fan_name: string) => ({
      account_id: "7", fan_name, fan_id, chat_id: fan_id, nickname: "", short_bio: "", bullet_points: "",
      q1: "", q2: "", q3: "", tease1: "", tease2: "", tease3: "", total_spend: 10, message_count: 1, last_updated: "", note_on_of: "", currency: "USD",
    });
    const get = relay.get as unknown as Mock;
    get.mockReset().mockImplementation((url: string) =>
      Promise.resolve(
        url.includes("q=Zelda")
          ? { rows: [row(99, "Zelda")], count: 1, has_more: false, columns: [] }
          : { rows: [row(1, "Alice")], count: 1, has_more: true, columns: [] },
      ),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><UserDataTab accountId="7" /></QueryClientProvider>);
    await screen.findByText("Alice");
    fireEvent.change(screen.getByPlaceholderText("Search name / nickname / bio…"), { target: { value: "Zelda" } });
    await screen.findByText("Zelda");
    expect(get.mock.calls.some((c) => String(c[0]).includes("q=Zelda"))).toBe(true);
  });
  it("shows every row the server matched, even on fields the table does not print", async () => {
    const row = (fan_id: number, fan_name: string) => ({
      account_id: "7", fan_name, fan_id, chat_id: fan_id, nickname: "", short_bio: "", bullet_points: "",
      q1: "", q2: "", q3: "", tease1: "", tease2: "", tease3: "", total_spend: 10, message_count: 1, last_updated: "", note_on_of: "", currency: "USD",
    });
    const get = relay.get as unknown as Mock;
    get.mockReset().mockImplementation((url: string) =>
      Promise.resolve(
        url.includes("q=bobby_of")
          ? { rows: [row(42, "Bob")], count: 1, has_more: false, columns: [] }
          : { rows: [row(1, "Alice")], count: 1, has_more: false, columns: [] },
      ),
    );
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><UserDataTab accountId="7" /></QueryClientProvider>);
    await screen.findByText("Alice");
    fireEvent.change(screen.getByPlaceholderText("Search name / nickname / bio…"), { target: { value: "bobby_of" } });
    await screen.findByText("Bob");
    expect(screen.getByText("1 fans")).toBeTruthy();
  });
});
