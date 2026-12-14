import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }));

import AccessTokensCard from "@/components/settings/AccessTokensCard";
import { relay } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const del = relay.delete as unknown as Mock;

const TOKEN = "ifw_" + "Q".repeat(43);
const FUTURE = "2099-01-01T00:00:00Z";
const row = (id: number, name: string, extra: Record<string, unknown> = {}) => ({
  id, name, hint: `ifw_…${String(id).padStart(4, "0")}`, created_at: "2026-11-14T00:00:00Z", expires_at: FUTURE,
  last_used_at: null, revoked_at: null, access: "full", ...extra,
});

afterEach(() => { cleanup(); get.mockReset(); post.mockReset(); del.mockReset(); vi.restoreAllMocks(); });

describe("AccessTokensCard", () => {
  it("lists tokens by hint; only active ones can be revoked", async () => {
    get.mockResolvedValue({ tokens: [
      row(1, "claude", { last_used_at: "2026-11-14T01:00:00Z" }),
      row(2, "old", { revoked_at: "2026-11-13T00:00:00Z" }),
      row(3, "lapsed", { expires_at: "2020-01-01T00:00:00Z" }),
    ] });
    renderWithProviders(<AccessTokensCard />);
    expect(await screen.findByText("ifw_…0001")).toBeInTheDocument();
    expect(screen.getByText("Revoked")).toBeInTheDocument();
    expect(screen.getByText("Expired")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Revoke" })).toHaveLength(1);
    expect(get).toHaveBeenCalledWith("/admin/owner-tokens");
  });

  it("creates with a trimmed name and 90 days, shows the token once, forgets it on Done", async () => {
    get.mockResolvedValue({ tokens: [] });
    post.mockResolvedValue({ ...row(9, "claude desktop"), token: TOKEN });
    renderWithProviders(<AccessTokensCard />);
    fireEvent.click(screen.getByRole("button", { name: "New token" }));
    const create = screen.getByRole("button", { name: "Create" }) as HTMLButtonElement;
    expect(create.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "  claude desktop " } });
    expect(create.disabled).toBe(false);
    fireEvent.click(create);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/owner-tokens", { name: "claude desktop", days: 90, access: "full" }));
    const shown = await screen.findByLabelText("Access token") as HTMLInputElement;
    expect(shown.value).toBe(TOKEN);
    expect(screen.getByRole("button", { name: "Copy" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("textbox", { name: "Access token" })).toBeNull();
    await waitFor(() => expect(screen.queryByDisplayValue(TOKEN)).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "New token" }));
    expect(screen.queryByDisplayValue(TOKEN)).toBeNull();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("");
  });

  it("makes a read-only token and lists its access", async () => {
    get.mockResolvedValue({ tokens: [row(5, "clara", { access: "read" }), row(6, "desktop", { access: "full" })] });
    post.mockResolvedValue({ ...row(7, "clara 2", { access: "read" }), token: TOKEN });
    renderWithProviders(<AccessTokensCard />);
    expect(await screen.findByText("Read only")).toBeInTheDocument();
    expect(screen.getByText("Full")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "New token" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "clara 2" } });
    fireEvent.click(document.getElementById("access-token-access") as HTMLElement);
    fireEvent.click(await screen.findByRole("option", { name: /^Read only/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/owner-tokens", { name: "clara 2", days: 90, access: "read" }));
  });

  it("allows full token creation when an older relay omits access", async () => {
    get.mockResolvedValue({ tokens: [] });
    post.mockResolvedValue({ ...row(10, "legacy full", { access: undefined }), token: TOKEN });
    renderWithProviders(<AccessTokensCard />);
    fireEvent.click(screen.getByRole("button", { name: "New token" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "legacy full" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    expect((await screen.findByLabelText("Access token") as HTMLInputElement).value).toBe(TOKEN);
    expect(del).not.toHaveBeenCalled();
  });

  it("refuses to reveal the secret and awaits auto-revoke if the server returns the wrong access", async () => {
    get.mockResolvedValue({ tokens: [] });
    post.mockResolvedValue({ ...row(8, "clara", { access: undefined }), token: TOKEN });
    let finishDelete!: (v: unknown) => void;
    del.mockImplementation(() => new Promise((res) => { finishDelete = res; }));
    renderWithProviders(<AccessTokensCard />);
    fireEvent.click(screen.getByRole("button", { name: "New token" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "clara" } });
    fireEvent.click(document.getElementById("access-token-access") as HTMLElement);
    fireEvent.click(await screen.findByRole("option", { name: /^Read only: totals, bot decisions and fan chats/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    expect(await screen.findByRole("status")).toHaveTextContent(/revoking/i);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByDisplayValue(TOKEN)).toBeNull();
    finishDelete(row(8, "clara", { revoked_at: "2026-11-14T02:00:00Z" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/token was revoked/i);
    expect(del).toHaveBeenCalledWith("/admin/owner-tokens/8");
  });

  it("keeps secret hidden and offers Retry revoke if cleanup fails", async () => {
    get.mockResolvedValue({ tokens: [] });
    post.mockResolvedValue({ ...row(11, "clara fail", { access: undefined }), token: TOKEN });
    del.mockRejectedValueOnce(new Error("network")).mockResolvedValueOnce(row(11, "clara fail", { revoked_at: "2026-11-14T02:00:00Z" }));
    renderWithProviders(<AccessTokensCard />);
    fireEvent.click(screen.getByRole("button", { name: "New token" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "clara fail" } });
    fireEvent.click(document.getElementById("access-token-access") as HTMLElement);
    fireEvent.click(await screen.findByRole("option", { name: /^Read only: totals, bot decisions and fan chats/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/automatic revoke failed for "clara fail"/i);
    expect(screen.queryByDisplayValue(TOKEN)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry revoke" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/token was revoked/i);
    expect(del).toHaveBeenCalledTimes(2);
  });

  it("revokes only after the confirm", async () => {
    get.mockResolvedValue({ tokens: [row(4, "claude")] });
    del.mockResolvedValue(row(4, "claude", { revoked_at: "2026-11-14T02:00:00Z" }));
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    renderWithProviders(<AccessTokensCard />);
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(del).toHaveBeenCalledWith("/admin/owner-tokens/4"));
  });
});
