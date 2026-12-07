import { renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { expect, it, vi } from "vitest";

import { useInboxGroup } from "@/components/chat/useInboxGroup";
import { inboxGroupStorageKey } from "@/lib/inboxGroupPicks";
import { ModelGroupIdsContext } from "@/lib/modelGroups";
import { allowsDisplayedInbox, useInboxNotificationPick } from "./useInboxPickGate";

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

it.each<[string, string[] | null, boolean]>([
  ["no model group: every Creator pings", null, true],
  ["a model group: a Creator outside it is quiet", ["10"], false],
  ["a group none of whose Creators is listed filters nothing", ["99"], true],
])("message pings follow the model group: %s", (_name, group, outsiderPings) => {
  const wrapper = ({ children }: { children: ReactNode }) =>
    <ModelGroupIdsContext value={group && new Set(group)}>{children}</ModelGroupIdsContext>;
  const { result } = renderHook(() => useInboxNotificationPick(), { wrapper });
  expect(result.current.allows("10", "3")).toBe(true);
  expect(result.current.allows("20", "3")).toBe(outsiderPings);
});
