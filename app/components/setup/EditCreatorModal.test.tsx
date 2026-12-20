import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({
  relay: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), put: vi.fn(), delete: vi.fn() },
  RelayError: class extends Error { status = 400; },
}));
vi.mock("@/lib/creatorProfiles", () => ({
  GENDERS: ["Female", "Male", "Trans Man", "Trans Woman"],
  useCreatorProfiles: () => ({
    profiles: {}, drafts: [], tags: [], wired: true,
    linkAccount: vi.fn(), updateDraft: vi.fn(), removeDraft: vi.fn(), removeProfile: vi.fn(),
  }),
  avatarDataUrl: vi.fn(),
}));
vi.mock("@/hooks/useAccountAvatar", () => ({
  useAccountAvatar: () => ({ data: undefined }),
  pickAvatarUrl: () => undefined,
}));

import { EditAccountModal } from "@/components/setup/EditCreatorModal";
import { relay } from "@/lib/relay";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;

let client: QueryClient;
function wrapper({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  relayGet.mockReset();
  relayPost.mockReset();
  relayGet.mockImplementation(async (path: string) => {
    if (path === "/admin/proxies") {
      return {
        proxies: [{ label: "p1", scheme: "http", host: "1.2.3.4", port: 8080, assigned_account_ids: ["of-1"] }],
        pool: { size: 0, account_ids: [] },
        accounts: [],
      };
    }
    if (path.startsWith("/admin/employees")) return { employees: [] };
    return {};
  });
  relayPost.mockResolvedValue({ ok: true });
});
afterEach(() => { cleanup(); });

describe("EditAccountModal proxy remove & unlink removal", () => {
  it("omits disabled Unlink when connected and unbinds the proxy after confirm", async () => {
    render(
      <EditAccountModal
        account={{ id: "of-1", nickname: "Oscar", platform: "onlyfans", has_session: true, is_active: true, proxy_down: false }}
        conn="Connected"
        onClose={() => {}}
      />,
      { wrapper },
    );
    expect(screen.queryByRole("button", { name: "Unlink" })).toBeNull();
    const del = await screen.findByRole("button", { name: "Delete" });
    fireEvent.click(del);
    const confirm = screen.getByRole("dialog", { name: "Remove proxy" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(relayPost).toHaveBeenCalledWith(
      "/admin/proxies/p1/unbind", { account_id: "of-1" }, { cellAccountId: "of-1" },
    ));
    expect(relayPost).toHaveBeenCalledWith("/admin/reload-session?account_id=of-1");
  });
});
