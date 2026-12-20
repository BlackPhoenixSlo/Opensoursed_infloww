import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { HeaderCreate } from "./HeaderCreate";
import { TRIGGER_TEXT, type WiredTrigger } from "@/components/growth/AutomatedMessagesTab";
import { SM, SM_TRIGGERS } from "@/components/growth/smartMessagesControls";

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
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(async () => ({ config: { enabled: false, text: "" } })),
      post: vi.fn(async () => ({})),
    },
  };
});

let mockGranted: Set<string> | null = null;
vi.mock("./useGrantedPages", async (importOriginal) => ({
  ...await importOriginal<typeof import("./useGrantedPages")>(),
  useGrantedPages: () => mockGranted,
}));

afterEach(() => { cleanup(); mockGranted = null; });

describe("HeaderCreate", () => {
  it.each([
    ["all pages granted", null, true],
    ["Smart Messages granted", new Set(["/inbox", "/growth/smart-messages"]), true],
    ["chatter without Smart Messages", new Set(["/inbox"]), false],
  ])("+ tile: %s", (_, granted, shown) => {
    mockGranted = granted;
    renderWithProviders(<HeaderCreate />, makeTestQueryClient());
    expect(!!screen.queryByRole("button", { name: "Create message" })).toBe(shown);
  });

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
    expect(screen.getByRole("region", { name: "Quick entries" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Message online fans/ })).toBeNull();
    expect(screen.getByRole("region", { name: "Automated messages" })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("region", { name: "Mass messages" })).toBeNull();
  });

  it("+ → Purchases → Next opens the New message popup on that trigger and Creator", async () => {
    const client = makeTestQueryClient();
    client.setQueryData(ownerAccountsQuery("hc-owner").queryKey, {
      accounts: [{ id: "acct1", nickname: "A", color: "#fff", is_active: true, has_session: true }],
      active_account_id: null,
    });
    renderWithProviders(<HeaderCreate />, client);
    fireEvent.click(screen.getByRole("button", { name: "Create message" }));
    fireEvent.click(await screen.findByRole("button", { name: /Purchases/ }, { timeout: 10_000 }));
    fireEvent.click(screen.getByRole("button", { name: SM.popUpNext.label }));
    const d = await screen.findByRole("dialog", { name: "New message" });
    expect(within(d).getByRole("combobox", { name: "Trigger" }).textContent).toBe(TRIGGER_TEXT[SM_TRIGGERS[2].label as WiredTrigger]);
    expect(within(d).getByRole("combobox", { name: "Creator" }).textContent).toContain("A");
  });
});

