import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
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
});
