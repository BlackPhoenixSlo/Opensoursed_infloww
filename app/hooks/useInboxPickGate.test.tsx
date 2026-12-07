import { renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { useInboxGroup } from "@/components/chat/useInboxGroup";
import { inboxGroupStorageKey } from "@/lib/inboxGroupPicks";
import { allowsDisplayedInbox } from "./useInboxPickGate";

vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));
vi.mock("@/hooks/useAccounts", () => ({ usePlatformAccounts: () => [{ id: "10" }] }));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "employee" }));
vi.mock("@/hooks/useSplitInbox", () => ({
  useSplitInboxes: (ids: string[]) => ({
    splits: new Map(ids.map((id) => [id, { status: "success", config: { group_count: 2, enabled: true, assignments: { "2": 2 } } }])),
  }),
}));

it("uses the displayed combined inbox instead of the toaster's platform-only scope", () => {
  const storageKey = inboxGroupStorageKey("employee");
  localStorage.setItem(storageKey, JSON.stringify({ "10": 1 }));
  const inbox = renderHook(() => useInboxGroup(["10", "20"]));
  try {
    expect(inbox.result.current.inGroup).toBeNull();
    expect(allowsDisplayedInbox("10", "2")).toBe(true);
    inbox.unmount();
    const picked = renderHook(() => useInboxGroup(["10"]));
    expect(allowsDisplayedInbox("10", "2")).toBe(false);
    picked.unmount();
    expect(allowsDisplayedInbox("10", "2")).toBe(true);
  } finally {
    inbox.unmount();
    localStorage.removeItem(storageKey);
  }
});
