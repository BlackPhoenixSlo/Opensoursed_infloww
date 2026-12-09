import { QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";

import { ModelGroupProvider, useModelGroups } from "@/contexts/ModelGroupContext";
import { pickEveryModel, useInboxGroup } from "@/components/chat/useInboxGroup";
import { resetCellFlagForTests } from "@/lib/cellFlag";
import { inboxGroupStorageKey } from "@/lib/inboxGroupPicks";
import { modelGroupStorageKey } from "@/lib/modelGroups";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { makeTestQueryClient } from "@/test-utils";
import { allowsDisplayedInbox, useInboxCreators, useInboxNotificationPick } from "./useInboxPickGate";

vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: { kind: "all" } }) }));
vi.mock("@/contexts/UserContext", () => ({ useUser: () => ({ user: { user_id: "owner" } }) }));
vi.mock("@/contexts/ChatterContext", () => ({ useChatter: () => ({ chatter: null }) }));
const settled = [{ id: "10", is_active: true, has_session: true }];
const pending = { id: "20", is_active: true, has_session: false, rosterPending: true };
const rosterKey = ownerAccountsQuery("owner").queryKey;
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => true }));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "employee" }));
vi.mock("@/hooks/useSplitInbox", () => ({
  useSplitInboxes: (ids: string[]) => ({
    splits: new Map(ids.map((id) => [id, { status: "success", config: { group_count: 2, enabled: true, assignments: { "2": 2 } } }])),
  }),
}));

afterEach(() => {
  cleanup();
  localStorage.removeItem(modelGroupStorageKey("employee"));
});

function saveGroup(accountIds: string[]) {
  localStorage.setItem(modelGroupStorageKey("employee"), JSON.stringify({
    groups: [{ id: "night", name: "Night", accountIds }], active: "night",
  }));
}

function inboxFixture(accounts = settled) {
  const client = makeTestQueryClient();
  const updateRoster = (rows: typeof settled) => client.setQueryData(rosterKey, { accounts: rows, active_account_id: null });
  updateRoster(accounts);
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}><ModelGroupProvider>{children}</ModelGroupProvider></QueryClientProvider>
  );
  return { wrapper, updateRoster };
}

it("a pending group member supplies the split roster and both ping gates", async () => {
  const meta = document.createElement("meta");
  meta.name = "oi-cells";
  document.head.append(meta);
  resetCellFlagForTests();
  onTestFinished(() => {
    meta.remove();
    resetCellFlagForTests();
  });
  saveGroup(["20"]);
  const { wrapper, updateRoster } = inboxFixture([...settled, pending]);
  const { result } = renderHook(() => {
    const ids = useInboxCreators();
    useInboxGroup(ids);
    return { ids, active: useModelGroups()?.active?.name, popup: useInboxNotificationPick().allows };
  }, { wrapper });
  expect(result.current.active).toBe("Night");
  expect(result.current.ids).toEqual(["20"]);
  for (const allows of [result.current.popup, allowsDisplayedInbox]) {
    expect(allows("20", "3")).toBe(true);
    expect(allows("10", "3")).toBe(false);
  }

  await act(async () => { updateRoster(settled); });
  expect(result.current.active).toBe("Night");
  await waitFor(() => expect(result.current.ids).toEqual([]));
  expect(result.current.popup("10", "3")).toBe(false);
  expect(allowsDisplayedInbox("10", "3")).toBe(false);
});

it("the combined inbox gates each Creator by its own pick", () => {
  const storageKey = inboxGroupStorageKey("employee");
  localStorage.setItem(storageKey, JSON.stringify({ "10": 1 }));
  const inbox = renderHook(() => useInboxGroup(["10", "20"]));
  try {
    expect(inbox.result.current.custom).toBe(true);
    expect(allowsDisplayedInbox("10", "2")).toBe(false);
    expect(allowsDisplayedInbox("10", "4")).toBe(true);
    expect(allowsDisplayedInbox("20", "2")).toBe(true);
    inbox.unmount();
    expect(allowsDisplayedInbox("10", "2")).toBe(true);
  } finally {
    inbox.unmount();
    localStorage.removeItem(storageKey);
  }
});

it("moves a legacy all-key onto its Creators, then writes per Creator", async () => {
  const storageKey = inboxGroupStorageKey("employee");
  localStorage.setItem(storageKey, JSON.stringify({ "10,20": 2 }));
  const { result } = renderHook(() => useInboxGroup(["10", "20"]));
  try {
    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({ "10": 2, "20": 2 }));
    expect(result.current.group).toBe(2);
    act(() => result.current.setModelGroup("10", 1));
    expect(result.current.custom).toBe(true);
    act(() => result.current.setGroup(2));
    expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({ "10": 2, "20": 2 });
    expect(result.current.group).toBe(2);
    act(() => result.current.setModelGroup("20", null));
    expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({ "10": 2 });
    act(() => result.current.setGroup(null));
    expect(localStorage.getItem(storageKey)).toBeNull();
  } finally {
    localStorage.removeItem(storageKey);
  }
});

it("clears a stale pick for that Creator only", async () => {
  const storageKey = inboxGroupStorageKey("employee");
  localStorage.setItem(storageKey, JSON.stringify({ "10": 3, "20": 1 }));
  renderHook(() => useInboxGroup(["10", "20"]));
  try {
    await waitFor(() => expect(JSON.parse(localStorage.getItem(storageKey)!)).toEqual({ "20": 1 }));
  } finally {
    localStorage.removeItem(storageKey);
  }
});

describe("pickEveryModel", () => {
  const m = (accountId: string, groupCount: number | null, locked = false) => ({ accountId, groupCount, pick: null, locked });
  it.each<[string, number | null, Record<string, number | null>]>([
    ["Inbox 2 on every Creator that has one; others back to All; locked untouched", 2, { a: 2, b: null, d: 2 }],
    ["All clears every unlocked Creator", null, { a: null, b: null, d: null }],
  ])("%s", (_name, group, want) => {
    expect(pickEveryModel([m("a", 3), m("b", 1), m("c", 3, true), m("d", null)], group)).toEqual(want);
  });
});

it.each<[string, string[] | null, boolean, boolean]>([
  ["no model group: every Creator pings", null, true, true],
  ["a model group: a Creator outside it is quiet", ["10"], true, false],
  ["an empty model group admits nobody", [], false, false],
])("both notification paths follow the model group: %s", (_name, group, memberPings, outsiderPings) => {
  if (group) saveGroup(group);
  const { wrapper } = inboxFixture();
  const { result } = renderHook(() => {
    useInboxGroup(["10"]);
    return useInboxNotificationPick();
  }, { wrapper });
  for (const allows of [result.current.allows, allowsDisplayedInbox]) {
    expect(allows("10", "3")).toBe(memberPings);
    expect(allows("20", "3")).toBe(outsiderPings);
    expect(allows("10", null)).toBe(memberPings);
    expect(allows("20", null)).toBe(outsiderPings);
  }
});
