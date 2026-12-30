import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useRecentChatsLocal } from "@/hooks/useRecentChatsLocal";
import { useRoster } from "@/hooks/useRoster";
import { useRosterCountsRead } from "@/hooks/useRosterCounts";
import { appliedQuery } from "@/lib/appliedSettings";
import { inlineKey } from "@/lib/inlineBoot";
import { inlinePaths } from "@/lib/inlineBoot.server";
import { fetchAccounts } from "@/lib/ownerAccounts";
import { relay } from "@/lib/relay";
import { useClockStatus } from "@/lib/shiftsClock";
import { readSplitInbox } from "@/lib/splitInbox";
import { CHATTER_ME_PATH, ME_PATH } from "@/lib/bootPaths";

vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));
vi.mock("@/contexts/UserContext", () => ({
  useOptionalUser: () => ({ user: { username: "owner" } }),
  useUser: () => ({ user: { username: "owner" }, loading: false }),
}));

afterEach(() => vi.restoreAllMocks());

describe("inlined boot paths are the paths the hooks issue", () => {
  it("Messages Pro: every relay GET the inbox boot inlines is one a hook asks for", async () => {
    const get = vi.spyOn(relay, "get").mockResolvedValue({ accounts: [], list: [], counts: {}, employees: [] } as never);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;

    await fetchAccounts();
    await appliedQuery("p", null).queryFn();
    renderHook(() => {
      useRecentChatsLocal();
      useRosterCountsRead();
      useClockStatus(true);
      useRoster({ includeChatterMirrors: true });
    }, { wrapper });
    await waitFor(() => expect(get).toHaveBeenCalledTimes(6));

    const issued = new Set(get.mock.calls.map((c) => inlineKey(c[0] as string)));
    const inlined = inlinePaths("/messages-pro", (n) => (n === "chatterly_scope" ? "all" : undefined))
      .filter((p) => ![ME_PATH, CHATTER_ME_PATH].includes(p) && !p.startsWith("/admin/screens/"));
    expect(inlined.length).toBe(6);
    expect(inlined.filter((p) => !issued.has(p))).toEqual([]);

    await readSplitInbox("193");
    const chatIssued = new Set(get.mock.calls.map((c) => inlineKey(c[0] as string)));
    const chatInlined = inlinePaths("/messages-pro/193/604", () => undefined)
      .filter((p) => ![ME_PATH, CHATTER_ME_PATH].includes(p) && !p.startsWith("/admin/screens/") && !p.startsWith("/api/of/") && !p.startsWith("/admin/chats/recent"));
    expect(chatInlined.filter((p) => !chatIssued.has(p))).toEqual([]);
  });
});
