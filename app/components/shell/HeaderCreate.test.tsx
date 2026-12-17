import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { HeaderCreate } from "./HeaderCreate";

await import("./HeaderCreatePopUp");

vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/contexts/UserContext")>(),
  useOptionalUser: () => ({ user: { user_id: "hc-owner" } }),
  useUser: () => ({ user: { user_id: "hc-owner" } }),
}));
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/contexts/ChatterContext")>(),
  useChatter: () => ({ chatter: null }),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(async () => ({})), post: vi.fn(async () => ({})) } };
});

afterEach(cleanup);

describe("HeaderCreate", () => {
  it("the + tile opens the Create message pop-up with mass and automated cards", async () => {
    const client = makeTestQueryClient();
    client.setQueryData(ownerAccountsQuery("hc-owner").queryKey, {
      accounts: [{ id: "acct1", nickname: "A", color: "#fff", is_active: true, has_session: true }],
      active_account_id: null,
    });
    renderWithProviders(<HeaderCreate />, client);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Create message" }));
    expect(await screen.findByRole("region", { name: "Mass messages" }, { timeout: 10_000 })).toBeVisible();
    expect(screen.getByRole("button", { name: /Message online fans/ })).toBeVisible();
    expect(screen.getByRole("region", { name: "Automated messages" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("region", { name: "Mass messages" })).toBeNull();
  });
});
