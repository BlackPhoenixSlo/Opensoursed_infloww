import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn() } }));
vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({ user: { user_id: "owner-1", username: "owner" }, loading: false }),
  useOptionalUser: () => ({ user: { user_id: "owner-1", username: "owner" }, loading: false }),
}));
vi.mock("@/contexts/ChatterContext", () => ({
  useChatter: () => ({ chatter: null }),
  useOptionalChatter: () => ({ chatter: null }),
}));

import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import ModelSelect, { usePickedModel } from "./ModelSelect";

afterEach(cleanup);

function Picker() {
  const { accounts, accountId, setAccountId } = usePickedModel();
  return <ModelSelect accounts={accounts} value={accountId} onChange={setAccountId} />;
}

describe("ModelSelect on the message dashboard", () => {
  it("lists no disconnected Creator and picks the first connected one", async () => {
    (relay.get as unknown as Mock).mockResolvedValue({
      accounts: [
        { id: "dead", nickname: "Gone Dark", has_session: true, is_active: true, session_dead_at: "2026-11-30T10:00:00Z", in_reports: false },
        { id: "live", nickname: "Still Here", in_reports: true, has_session: true, is_active: true },
      ],
      active_account_id: null,
    });
    renderWithProviders(<Picker />);
    const select = await screen.findByRole("combobox");
    await waitFor(() => expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Still Here"]));
    expect((select as HTMLSelectElement).value).toBe("live");
  });
});
