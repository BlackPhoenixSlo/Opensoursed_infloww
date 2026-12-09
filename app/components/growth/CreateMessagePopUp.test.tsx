import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import CreateMessage from "./CreateMessagePopUp";

const signedIn = vi.hoisted(() => ({ value: { user: { user_id: "popup-owner" } } as { user: { user_id: string } } | null }));
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/contexts/UserContext")>(),
  useOptionalUser: () => signedIn.value,
  useUser: () => signedIn.value,
}));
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
const FANVUE = { id: "fv-1", nickname: "Vee", color: "#fff", platform: "fanvue" };
const FANVUE_GRANTED = { id: "fv-2", nickname: "Gee", color: "#fff", platform: "fanvue", live_check: ["send_mass_message"] };

function renderPopUp(accountId: string) {
  const client = makeTestQueryClient();
  client.setQueryData(ownerAccountsQuery("popup-owner").queryKey, {
    accounts: [OF, GRANTED, UNGRANTED, FANVUE, FANVUE_GRANTED].map((a) => ({ is_active: true, has_session: true, ...a })),
    active_account_id: null,
  });
  return renderWithProviders(<CreateMessage open accountId={accountId} onClose={vi.fn()} />, client);
}

const massCards = () => {
  const section = screen.queryByRole("region", { name: "Mass messages" });
  return section ? within(section).getAllByRole("button").map((b) => b.querySelector("span > span")?.textContent) : [];
};

afterEach(() => {
  cleanup();
  signedIn.value = { user: { user_id: "popup-owner" } };
});

function renderAsChatter(accountId: string, platform: string) {
  signedIn.value = null;
  const client = makeTestQueryClient();
  client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: accountId, platform } as ChatterFlatAccountDTO]);
  return renderWithProviders(<CreateMessage open accountId={accountId} onClose={vi.fn()} />, client);
}

function expectGrey(reason: string) {
  expect(massCards()).toEqual(["OF mass message"]);
  const card = screen.getByRole("button", { name: /OF mass message/ });
  expect(card).toBeDisabled();
  expect(card).toHaveAttribute("title", reason);
  expect(card).toHaveTextContent(reason);
  fireEvent.click(card);
  expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
}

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

  it("a known ungranted Fansly Creator sees OF mass message greyed with the reason, Next stays off", () => {
    renderPopUp(UNGRANTED.id);
    expectGrey("Not yet checked on Fansly");
  });

  it("an ungranted Fanvue Creator sees it greyed with the Fanvue reason", () => {
    renderPopUp(FANVUE.id);
    expectGrey("Not yet checked on Fanvue");
  });

  it("a chatter's Fanvue Creator stays grey: chatter rows carry no Live-check grant", () => {
    renderAsChatter(FANVUE_GRANTED.id, "fanvue");
    expectGrey("Not yet checked on Fanvue");
  });

  it("a Creator whose roster row has not arrived gets no mass card and no Priority", () => {
    renderWithProviders(<CreateMessage open accountId={FANVUE.id} onClose={vi.fn()} />, makeTestQueryClient());
    expect(massCards()).toEqual([]);
    expect(screen.queryByRole("button", { name: /Priority mass message/ })).toBeNull();
  });

  it("with no Creator picked the cards follow the Platform mode, roster or not", () => {
    renderWithProviders(<CreateMessage open accountId={null} onClose={vi.fn()} />, makeTestQueryClient());
    expect(massCards()).toEqual(["Priority mass message", "OF mass message", "Message online fans"]);
  });

  it("an owner's Fanvue Creator with a Live-check grant gets the live card", () => {
    renderPopUp(FANVUE_GRANTED.id);
    expect(massCards()).toEqual(["OF mass message"]);
    const card = screen.getByRole("button", { name: /OF mass message/ });
    expect(card).toBeEnabled();
    expect(card).not.toHaveAttribute("title");
    fireEvent.click(card);
    expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();
  });
});
