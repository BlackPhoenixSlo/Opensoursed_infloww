import { Profiler } from "react";
import { act, cleanup, render } from "@testing-library/react";
import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const ACCOUNTS = [
  { id: "acc-1", nickname: "Ava", is_active: true },
  { id: "acc-2", nickname: "Luna", is_active: true },
];
vi.mock("@/hooks/useAccounts", () => ({
  usePlatformAccounts: () => ACCOUNTS,
  useAccounts: () => ({ isSuccess: true, isRefetchError: false, data: { accounts: ACCOUNTS } }),
}));
vi.mock("@/contexts/EmployeeContext", () => ({
  useEmployee: () => ({ current: { id: 1 }, hydrated: true, pickedId: 1, clear: vi.fn() }),
}));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "emp:1" }));
vi.mock("./OnlineDot", () => ({
  FanOnlineDot: () => <span data-testid="dot" />,
}));
vi.mock("./OpenInNewWindowMenu", () => ({
  OpenInNewWindowMenu: ({ children }: { children: React.ReactNode }) => <>{children}</>,
}));

import { FanTabs } from "./FanTabs";
import { dropStoredCaches } from "@/lib/storageSync";
import { makeTestQueryClient } from "@/test-utils";
import type { OFChatItem } from "@/lib/relay";

const makeChat = (accountId: string, fanId: number, unread = 0): OFChatItem => ({
  __accountId: accountId,
  withUser: { id: fanId, name: `Fan ${fanId}`, username: `fan${fanId}`, avatar: null },
  lastMessage: { id: fanId * 10, text: "hi", createdAt: "2026-12-13T09:00:00Z", fromUser: { id: fanId } },
  unreadMessagesCount: unread,
  hasUnread: unread > 0,
  isOnline: false,
} as OFChatItem);

let qc: QueryClient;

beforeEach(() => {
  window.localStorage.clear();
  dropStoredCaches();
  qc = makeTestQueryClient();
  qc.setDefaultOptions({ queries: { gcTime: Infinity, retry: false } });
});

afterEach(() => {
  cleanup();
  qc.clear();
  window.localStorage.clear();
  dropStoredCaches();
});

describe("FanTabs cache storm isolation (NRU)", () => {
  it("triggers 0 re-renders on unrelated of-user/chats/fan-spend updates when 0 tabs are open", async () => {
    let commits = 0;
    render(
      <QueryClientProvider client={qc}>
        <Profiler id="ft" onRender={() => { commits += 1; }}>
          <FanTabs activeKey={null} onActivate={vi.fn()} onClosed={vi.fn()} />
        </Profiler>
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); });
    const before = commits;

    for (let i = 0; i < 20; i++) {
      await act(async () => {
        qc.setQueryData(["of-user", "acc-1", 1000 + i], { id: 1000 + i, name: `Fan ${i}` });
        qc.setQueryData(["fan-spend", "acc-1", "batch"], { spend: { [1000 + i]: { subscription_status: "active" } } });
        qc.setQueryData(["chats", "model", "acc-1", null, null, null, 20], {
          pages: [{ rows: [makeChat("acc-1", 1000 + i, 1)], hasMore: false }],
          pageParams: [0],
        });
        await Promise.resolve();
      });
    }

    expect(commits).toBe(before);
  });

  it("ignores unrelated fan updates when tabs are open, and still updates when an open tab changes", async () => {
    window.localStorage.setItem("chatterly:fan-tabs:v1:emp:1", JSON.stringify([
      { accountId: "acc-1", fanId: "101", name: "Open Fan" },
    ]));
    const openRow = makeChat("acc-1", 101, 0);
    qc.setQueryData(["chats", "model", "acc-1", null, null, null, 20], {
      pages: [{ rows: [openRow], hasMore: false }],
      pageParams: [0],
    });

    let commits = 0;
    const { container } = render(
      <QueryClientProvider client={qc}>
        <Profiler id="ft" onRender={() => { commits += 1; }}>
          <FanTabs activeKey="acc-1:101" onActivate={vi.fn()} onClosed={vi.fn()} />
        </Profiler>
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); });
    const before = commits;

    for (let i = 0; i < 20; i++) {
      await act(async () => {
        qc.setQueryData(["of-user", "acc-1", 2000 + i], { id: 2000 + i, name: `Other ${i}` });
        qc.setQueryData(["chats", "model", "acc-1", null, null, null, 20], {
          pages: [{ rows: [openRow, makeChat("acc-1", 2000 + i, 2)], hasMore: false }],
          pageParams: [0],
        });
        qc.setQueryData(["chats", "model", "acc-2", null, null, null, 20], {
          pages: [{ rows: [makeChat("acc-2", 3000 + i, 3)], hasMore: false }],
          pageParams: [0],
        });
        await Promise.resolve();
      });
    }

    expect(commits).toBe(before);

    await act(async () => {
      qc.setQueryData(["chats", "model", "acc-1", null, null, null, 20], {
        pages: [{ rows: [makeChat("acc-1", 101, 4)], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });

    expect(container.textContent).toContain("4");
  });

  it("paints a newly added tab's unread badge on the very same render without a 1-frame gap", async () => {
    window.localStorage.setItem("chatterly:fan-tabs:v1:emp:1", JSON.stringify([
      { accountId: "acc-1", fanId: "101", name: "Existing Fan" },
    ]));
    qc.setQueryData(["chats", "model", "acc-1", null, null, null, 20], {
      pages: [{ rows: [makeChat("acc-1", 101, 0), makeChat("acc-1", 102, 7)], hasMore: false }],
      pageParams: [0],
    });

    const snapshots: string[] = [];
    let host: HTMLElement | null = null;
    const { container } = render(
      <QueryClientProvider client={qc}>
        <Profiler id="ft-add" onRender={() => { if (host) snapshots.push(host.textContent ?? ""); }}>
          <FanTabs activeKey="acc-1:101" onActivate={vi.fn()} onClosed={vi.fn()} />
        </Profiler>
      </QueryClientProvider>,
    );
    host = container;
    await act(async () => { await Promise.resolve(); });
    snapshots.length = 0;

    await act(async () => {
      window.localStorage.setItem("chatterly:fan-tabs:v1:emp:1", JSON.stringify([
        { accountId: "acc-1", fanId: "101", name: "Existing Fan" },
        { accountId: "acc-1", fanId: "102", name: "New Fan" },
      ]));
      window.dispatchEvent(new Event("chatterly-fan-tabs-change"));
    });

    const firstWithNewTab = snapshots.find((text) => text.includes("New Fan"));
    expect(firstWithNewTab).toBeDefined();
    expect(firstWithNewTab).toContain("7");
  });

  it("clears a tab's unread badge when its fan leaves a chats list query", async () => {
    window.localStorage.setItem("chatterly:fan-tabs:v1:emp:1", JSON.stringify([
      { accountId: "acc-1", fanId: "101", name: "Open Fan" },
    ]));
    qc.setQueryData(["chats", "model", "acc-1", null, null, null, 20], {
      pages: [{ rows: [makeChat("acc-1", 101, 5)], hasMore: false }],
      pageParams: [0],
    });

    const { container } = render(
      <QueryClientProvider client={qc}>
        <FanTabs activeKey="acc-1:101" onActivate={vi.fn()} onClosed={vi.fn()} />
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); });
    expect(container.textContent).toContain("5");

    await act(async () => {
      qc.setQueryData(["chats", "model", "acc-1", null, null, null, 20], {
        pages: [{ rows: [makeChat("acc-1", 999, 1)], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });

    expect(container.textContent).not.toContain("5");
  });

  it("shows and updates unread badges from Cell-mode model keys with scope suffixes", async () => {
    window.localStorage.setItem("chatterly:fan-tabs:v1:emp:1", JSON.stringify([
      { accountId: "acc-1", fanId: "101", name: "Cell Fan" },
    ]));
    const cellKey1 = ["chats", "model", "acc-1,@u:1:2", null, null, null, 20];
    const cellKey2 = ["chats", "model", "acc-2,@u:1:2", null, null, null, 20];
    qc.setQueryData(cellKey1, {
      pages: [{ rows: [makeChat("acc-1", 101, 3)], hasMore: false }],
      pageParams: [0],
    });

    const { container } = render(
      <QueryClientProvider client={qc}>
        <FanTabs activeKey="acc-1:101" onActivate={vi.fn()} onClosed={vi.fn()} />
      </QueryClientProvider>,
    );
    expect(container.textContent).toContain("3");

    await act(async () => {
      qc.setQueryData(cellKey2, {
        pages: [{ rows: [makeChat("acc-2", 999, 9)], hasMore: false }],
        pageParams: [0],
      });
      qc.setQueryData(cellKey1, {
        pages: [{ rows: [makeChat("acc-1", 101, 6)], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });
    expect(container.textContent).toContain("6");
    expect(container.textContent).not.toContain("9");
  });

  it("clears a stale badge when its chats query is removed and handles setState cache restoration", async () => {
    window.localStorage.setItem("chatterly:fan-tabs:v1:emp:1", JSON.stringify([
      { accountId: "acc-1", fanId: "101", name: "Open Fan" },
    ]));
    const key = ["chats", "model", "acc-1", null, null, null, 20];
    qc.setQueryData(key, {
      pages: [{ rows: [makeChat("acc-1", 101, 5)], hasMore: false }],
      pageParams: [0],
    });

    const { container } = render(
      <QueryClientProvider client={qc}>
        <FanTabs activeKey="acc-1:101" onActivate={vi.fn()} onClosed={vi.fn()} />
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); });
    expect(container.textContent).toContain("5");

    await act(async () => {
      qc.removeQueries({ queryKey: key, exact: true });
      await Promise.resolve();
    });
    expect(container.textContent).not.toContain("5");

    qc.setQueryData(key, { pages: [{ rows: [], hasMore: false }], pageParams: [0] });
    await act(async () => { await Promise.resolve(); });
    const query = qc.getQueryCache().find({ queryKey: key, exact: true });
    expect(query).toBeDefined();
    await act(async () => {
      query!.setState({
        data: { pages: [{ rows: [makeChat("acc-1", 101, 8)], hasMore: false }], pageParams: [0] },
        dataUpdatedAt: Date.now(),
        status: "success",
      });
      await Promise.resolve();
    });
    expect(container.textContent).toContain("8");
  });

  it("keeps the chats fast path intact after an invisible row change followed by an unrelated re-render", async () => {
    window.localStorage.setItem("chatterly:fan-tabs:v1:emp:1", JSON.stringify([
      { accountId: "acc-1", fanId: "101", name: "Open Fan" },
    ]));
    const key = ["chats", "model", "acc-1", null, null, null, 20];
    const row1 = makeChat("acc-1", 101, 2);
    qc.setQueryData(key, { pages: [{ rows: [row1], hasMore: false }], pageParams: [0] });

    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <FanTabs activeKey="acc-1:101" onActivate={vi.fn()} onClosed={vi.fn()} />
      </QueryClientProvider>,
    );
    await act(async () => { await Promise.resolve(); });

    const row2: OFChatItem = { ...row1, lastMessage: { ...row1.lastMessage!, id: 9999, text: "same unread" } };
    await act(async () => {
      qc.setQueryData(key, { pages: [{ rows: [row2], hasMore: false }], pageParams: [0] });
      await Promise.resolve();
    });

    rerender(
      <QueryClientProvider client={qc}>
        <FanTabs activeKey={null} onActivate={vi.fn()} onClosed={vi.fn()} />
      </QueryClientProvider>,
    );

    const findAllSpy = vi.spyOn(qc.getQueryCache(), "findAll");
    await act(async () => {
      qc.setQueryData(key, {
        pages: [{ rows: [row2, makeChat("acc-1", 555, 1)], hasMore: false }],
        pageParams: [0],
      });
      await Promise.resolve();
    });

    expect(findAllSpy).not.toHaveBeenCalled();
  });
});
