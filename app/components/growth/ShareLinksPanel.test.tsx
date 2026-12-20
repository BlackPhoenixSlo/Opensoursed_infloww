import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  };
});

vi.mock("@/contexts/ScopeContext", () => ({
  useScope: () => ({ accountId: null }),
}));

vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => [
    { id: "a1", nickname: "Aura Russo", color: "#e5484d", has_session: true },
  ],
}));

vi.mock("@/components/ui/AccountAvatarPicture", () => ({
  AccountAvatarPicture: ({ account }: { account: { nickname?: string; id: string } }) => (
    <span data-testid="creator-avatar">{(account.nickname || account.id).slice(0, 1)}</span>
  ),
}));

vi.mock("@/lib/nativeShell", () => ({
  shareOrCopy: vi.fn(),
}));

vi.mock("@/components/ui/ifConfirm", () => ({
  ifConfirm: vi.fn(),
}));

import ShareLinksPanel, { SHARE_SENSITIVE_TIP } from "@/components/growth/ShareLinksPanel";
import type { EditableKind, LinkShare } from "@/hooks/useGrowth";
import { relay } from "@/lib/relay";
import { shareOrCopy } from "@/lib/nativeShell";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { renderWithProviders } from "@/test-utils";

const relayGet = relay.get as unknown as Mock;
const relayDelete = relay.delete as unknown as Mock;
const shareOrCopyMock = shareOrCopy as unknown as Mock;
const ifConfirmMock = ifConfirm as unknown as Mock;

const SHARES: LinkShare[] = [
  {
    id: 1,
    name: "Reddit agency",
    kind: "trial",
    path: "/share/1.abc",
    of_ids: [101],
    include_earnings: false,
    created_at: "2026-10-01T12:00:00Z",
    expires_at: "2026-10-08T12:00:00Z",
    updated_at: "2026-10-02T12:00:00Z",
    status: "active",
  },
  {
    id: 2,
    name: "TikTok partner",
    kind: "trial",
    path: "/share/2.def",
    of_ids: [101, 102],
    include_earnings: true,
    created_at: "2026-10-03T12:00:00Z",
    expires_at: "2026-10-10T12:00:00Z",
    updated_at: null,
    status: "preparing",
  },
  {
    id: 3,
    name: "Old collab",
    kind: "trial",
    path: "/share/3.ghi",
    of_ids: [101, 102, 103],
    include_earnings: true,
    created_at: "2026-09-01T12:00:00Z",
    expires_at: "2026-09-08T12:00:00Z",
    updated_at: "2026-09-05T12:00:00Z",
    status: "expired",
  },
];

function mount(kind: EditableKind = "trial", shares: LinkShare[] = SHARES) {
  relayGet.mockImplementation((path: string) => {
    if (path.startsWith("/admin/link-shares")) return Promise.resolve({ shares, limit: 50 });
    return Promise.resolve({ links: [], available: true });
  });
  return renderWithProviders(
    <ShareLinksPanel
      accountId="a1"
      onAccountChange={vi.fn()}
      kind={kind}
      links={[{ ofId: 101, name: "Promo 1" }]}
    />,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  shareOrCopyMock.mockResolvedValue("copied");
  ifConfirmMock.mockResolvedValue(true);
  relayDelete.mockResolvedValue({ revoked: 1 });
});

afterEach(() => {
  cleanup();
});

describe("ShareLinksPanel", () => {
  it("renders the sensitive-data tip strip and filters rows via Search share link name", async () => {
    mount();
    expect(screen.getByRole("note").textContent).toContain(SHARE_SENSITIVE_TIP);
    expect(await screen.findByText("Reddit agency")).toBeTruthy();
    expect(screen.getByText("TikTok partner")).toBeTruthy();
    expect(screen.getByText("Old collab")).toBeTruthy();

    const search = screen.getByPlaceholderText("Search share link name");
    fireEvent.change(search, { target: { value: "tiktok" } });
    expect(screen.queryByText("Reddit agency")).toBeNull();
    expect(screen.getByText("TikTok partner")).toBeTruthy();
    expect(screen.queryByText("Old collab")).toBeNull();

    fireEvent.change(search, { target: { value: "no-match" } });
    expect(screen.getByText("No data")).toBeTruthy();
  });

  it("renders Creator avatar + N links pill, Status badges, Displayed metrics, Last updated / Expires on", async () => {
    mount("trial");
    await screen.findByText("Reddit agency");

    const table = screen.getByRole("table", { name: "Share links" });
    const headers = [...table.querySelectorAll("thead th")].map((th) => th.textContent);
    expect(headers).toEqual([
      "Name",
      "Creator",
      "Status",
      "Displayed metrics",
      "Last updated",
      "Expires on",
      "Actions",
    ]);

    const activeRow = screen.getByText("Reddit agency").closest("tr")!;
    expect(within(activeRow).getByTestId("creator-avatar")).toBeTruthy();
    expect(within(activeRow).getByText("Aura Russo")).toBeTruthy();
    expect(within(activeRow).getByText("1 link")).toBeTruthy();
    expect(within(activeRow).getByText("Active")).toBeTruthy();
    expect(within(activeRow).getByText("Claims & clicks")).toBeTruthy();

    const prepRow = screen.getByText("TikTok partner").closest("tr")!;
    expect(within(prepRow).getByText("2 links")).toBeTruthy();
    expect(within(prepRow).getByText("Preparing")).toBeTruthy();
    expect(within(prepRow).getByText("Claims & clicks + Earnings")).toBeTruthy();
    expect(within(prepRow).getAllByText("—").length).toBeGreaterThanOrEqual(1);

    const expRow = screen.getByText("Old collab").closest("tr")!;
    expect(within(expRow).getByText("3 links")).toBeTruthy();
    expect(within(expRow).getAllByText("Expired").length).toBeGreaterThanOrEqual(2);
  });

  it("uses campaign metric labels for tracking link shares", async () => {
    mount("campaign", [
      { ...SHARES[0], kind: "campaign", include_earnings: false },
      { ...SHARES[1], kind: "campaign", include_earnings: true },
    ]);
    await screen.findByText("Reddit agency");
    expect(screen.getByText("Clicks & subscribers")).toBeTruthy();
    expect(screen.getByText("Clicks & subscribers + Earnings")).toBeTruthy();
  });

  it("wires Preview, Copy, and Delete icon actions and hides Preview/Copy on expired shares", async () => {
    mount("trial");
    await screen.findByText("Reddit agency");

    const activeRow = screen.getByText("Reddit agency").closest("tr")!;
    const preview = within(activeRow).getByRole("link", { name: "Preview Reddit agency" });
    expect(preview.getAttribute("href")).toBe("/share/1.abc");
    expect(preview.getAttribute("target")).toBe("_blank");

    const copyBtn = within(activeRow).getByRole("button", { name: "Copy link for Reddit agency" });
    fireEvent.click(copyBtn);
    await waitFor(() => expect(shareOrCopyMock).toHaveBeenCalledWith(`${window.location.origin}/share/1.abc`));
    expect(await within(activeRow).findByRole("button", { name: "Link copied" })).toBeTruthy();

    ifConfirmMock.mockResolvedValueOnce(false);
    fireEvent.click(within(activeRow).getByRole("button", { name: "Delete Reddit agency" }));
    await waitFor(() => expect(ifConfirmMock).toHaveBeenCalledTimes(1));
    expect(relayDelete).not.toHaveBeenCalled();

    ifConfirmMock.mockResolvedValueOnce(true);
    fireEvent.click(within(activeRow).getByRole("button", { name: "Delete Reddit agency" }));
    await waitFor(() => expect(relayDelete).toHaveBeenCalledWith("/admin/link-shares/1?account_id=a1"));

    const expRow = screen.getByText("Old collab").closest("tr")!;
    expect(within(expRow).queryByRole("link", { name: "Preview Old collab" })).toBeNull();
    expect(within(expRow).queryByRole("button", { name: /Copy/i })).toBeNull();
    expect(within(expRow).getByRole("button", { name: "Delete Old collab" })).toBeTruthy();
  });

  it("a native share sheet says Shared, never Link copied", async () => {
    shareOrCopyMock.mockResolvedValueOnce("shared");
    mount("trial");
    await screen.findByText("Reddit agency");
    const activeRow = screen.getByText("Reddit agency").closest("tr")!;
    fireEvent.click(within(activeRow).getByRole("button", { name: "Copy link for Reddit agency" }));
    const btn = await within(activeRow).findByRole("button", { name: "Shared" });
    expect(btn.getAttribute("title")).not.toBe("Link copied");
    expect(within(activeRow).queryByRole("button", { name: "Link copied" })).toBeNull();
  });
});
