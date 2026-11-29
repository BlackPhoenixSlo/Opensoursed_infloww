import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import CreateMessage from "./CreateMessagePopUp";

vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const value = { user: { user_id: "popup-owner" } };
  return {
    ...await importOriginal<typeof import("@/contexts/UserContext")>(),
    useOptionalUser: () => value,
    useUser: () => value,
  };
});
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(async () => ({})), post: vi.fn(async () => ({})) } };
});

const OF = { id: "acct1", nickname: "A", color: "#fff" };
const GRANTED = {
  id: "900539700124344320", nickname: "Nova", color: "#fff", platform: "fansly",
  live_check: ["schedule_mass_message", "send_mass_message"],
};
const UNGRANTED = { id: "900539700124344321", nickname: "Ivy", color: "#fff", platform: "fansly" };

function renderPopUp(accountId: string) {
  const client = makeTestQueryClient();
  client.setQueryData(ownerAccountsQuery("popup-owner").queryKey, {
    accounts: [OF, GRANTED, UNGRANTED].map((a) => ({ is_active: true, has_session: true, ...a })),
    active_account_id: null,
  });
  return renderWithProviders(<CreateMessage open accountId={accountId} onClose={vi.fn()} />, client);
}

const massCards = () => {
  const section = screen.queryByRole("region", { name: "Mass messages" });
  return section ? within(section).getAllByRole("button").map((b) => b.querySelector("span > span")?.textContent) : [];
};

afterEach(cleanup);

describe("CreateMessage pop-up mass cards", () => {
  it("an OnlyFans Creator gets Priority, OF mass message and Message online fans", () => {
    renderPopUp(OF.id);
    expect(massCards()).toEqual(["Priority mass message", "OF mass message", "Message online fans"]);
  });

  it("a granted Fansly Creator gets the OF mass message card only, and Next lights once it is picked", () => {
    renderPopUp(GRANTED.id);
    expect(massCards()).toEqual(["OF mass message"]);
    const next = screen.getByRole("button", { name: "Next" });
    expect(next).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /OF mass message/ }));
    expect(next).toBeEnabled();
  });

  it("a known ungranted Fansly Creator gets none of the three broadcast cards", () => {
    renderPopUp(UNGRANTED.id);
    expect(massCards()).toEqual([]);
    expect(screen.queryByRole("button", { name: /mass message|Message online fans/i })).toBeNull();
  });
});
