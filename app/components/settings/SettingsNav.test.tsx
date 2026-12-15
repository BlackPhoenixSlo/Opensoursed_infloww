import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const push = vi.fn();
vi.mock("next/navigation", () => ({
  usePathname: () => "/settings/account",
  useRouter: () => ({ push }),
}));

let session: { user: { username: string; is_admin?: boolean } | null; chatter: { username: string } | null };
let salesArchiveEnabled = true;
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: session.user }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: session.chatter }) }));
vi.mock("@/lib/appliedSettings", () => ({ useLeftCreatorSalesEnabled: () => salesArchiveEnabled }));

import SettingsNav from "@/components/settings/SettingsNav";

beforeEach(() => {
  session = { user: { username: "owner" }, chatter: null };
  salesArchiveEnabled = true;
  push.mockClear();
});

afterEach(() => cleanup());

describe("SettingsNav", () => {
  it("shows the Backup tab to the owner", () => {
    render(<SettingsNav />);
    const link = screen.getByRole("link", { name: "Backup" });
    expect(link).toHaveAttribute("href", "/settings/backup");
  });

  it("hides the Backup tab for a chatter-only session", () => {
    session = { user: null, chatter: { username: "chatter1" } };
    render(<SettingsNav />);
    expect(screen.queryByRole("link", { name: "Backup" })).toBeNull();
  });

  it("hides the Backup tab when left-creator sales is disabled", () => {
    salesArchiveEnabled = false;
    render(<SettingsNav />);
    expect(screen.queryByRole("link", { name: "Backup" })).toBeNull();
  });
});
