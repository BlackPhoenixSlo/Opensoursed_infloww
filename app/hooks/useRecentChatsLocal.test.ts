import { createElement, type ReactNode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { CellMap } from "@/lib/cellInbox";
import { relay, type OFChatItem } from "@/lib/relay";
import { makeTestQueryClient } from "@/test-utils";
import { shareSeedList, useRecentChatsLocal } from "./useRecentChatsLocal";

const cells = vi.hoisted(() => ({ on: false, map: null as CellMap | null }));
vi.mock("@/lib/cellFlag", () => ({ cellMode: () => cells.on }));
vi.mock("@/lib/cellMap", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/cellMap")>()),
  useCellMap: () => cells.map,
  askCells: async (m: CellMap, _ids: string[], _s: unknown, run: (j: { cell: string; accounts: string[]; signal: AbortSignal }) => Promise<{ value: unknown }>) =>
    Promise.all(m.cells.map(async (cell) => {
      const accounts = m.accounts.filter((a) => a.cell === cell).map((a) => a.account_id);
      return { cell, accounts, ok: true, partial: [], value: (await run({ cell, accounts, signal: new AbortController().signal })).value };
    })),
}));

const row = (fan: number, text = "hi") => ({
  withUser: { id: fan, name: `Fan ${fan}` },
  lastMessage: { id: fan, text, fromUser: { id: fan } },
  __accountId: "7",
}) as unknown as OFChatItem;
const resp = (list: OFChatItem[]) => ({ list, source: "local" });
const fresh = (l: OFChatItem[]) => JSON.parse(JSON.stringify(l)) as OFChatItem[];

describe("shareSeedList", () => {
  it("a row moved to the top keeps every other row's object", () => {
    const prev = resp([row(1), row(2), row(3), row(4)]);
    const next = resp(fresh([row(3, "new"), row(1), row(2), row(4)]));
    const out = shareSeedList(prev, next) as ReturnType<typeof resp>;
    expect(out.list.map((c) => c.withUser.id)).toEqual([3, 1, 2, 4]);
    expect(out.list[1]).toBe(prev.list[0]);
    expect(out.list[2]).toBe(prev.list[1]);
    expect(out.list[3]).toBe(prev.list[3]);
    expect(out.list[0]).not.toBe(prev.list[2]);
    expect(out.list[0].lastMessage?.text).toBe("new");
  });

  it("an equal answer returns the previous data itself", () => {
    const prev = resp([row(1), row(2)]);
    expect(shareSeedList(prev, resp(fresh(prev.list)))).toBe(prev);
  });
});

describe("useRecentChatsLocal owed", () => {
  const get = vi.spyOn(relay, "get");
  beforeEach(() => {
    cells.on = false;
    cells.map = null;
    get.mockReset();
  });
  function render(opts: Parameters<typeof useRecentChatsLocal>[0]) {
    const qc = makeTestQueryClient();
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: qc }, children);
    return { qc, hook: renderHook(() => useRecentChatsLocal(opts), { wrapper }) };
  }

  it("asks for owed rows under their own query key", async () => {
    get.mockResolvedValue({ list: [row(1)], source: "local-db" });
    const { qc, hook } = render({ owed: true, limit: 100, accountId: "7" });
    await waitFor(() => expect(hook.result.current.rows).toHaveLength(1));
    expect(get.mock.calls.map(([path]) => path)).toEqual(["/admin/chats/recent?limit=100&account_id=7&owed=true"]);
    expect(qc.getQueryCache().getAll().map((q) => q.queryKey)).toEqual([["chats-local-seed", 100, "7", true]]);
  });

  it("leaves owed off the plain seed", async () => {
    get.mockResolvedValue({ list: [], source: "local-db" });
    const { qc } = render({ accountId: "7" });
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    expect(get.mock.calls[0][0]).toBe("/admin/chats/recent?limit=25&account_id=7");
    expect(qc.getQueryCache().getAll().map((q) => q.queryKey)).toEqual([["chats-local-seed", 25, "7", false]]);
  });

  it("with no model picked asks every Cell for owed rows and merges them", async () => {
    cells.on = true;
    cells.map = {
      actor: "a", grant_gen: 1, placement_gen: 1, cells: ["c1", "c2"],
      accounts: [{ platform: "of", account_id: "7", cell: "c1" }, { platform: "of", account_id: "8", cell: "c2" }],
    };
    get.mockImplementation(async (_path, opts) => ({
      list: [{ ...row((opts as { cellId: string }).cellId === "c1" ? 1 : 2), __accountId: (opts as { cellId: string }).cellId === "c1" ? "7" : "8" }],
      source: "local-db",
    }));
    const { hook } = render({ owed: true, limit: 100 });
    await waitFor(() => expect(hook.result.current.rows).toHaveLength(2));
    expect(get.mock.calls.map(([path, opts]) => [path, (opts as { cellId: string }).cellId])).toEqual([
      ["/admin/chats/recent?limit=100&owed=true", "c1"],
      ["/admin/chats/recent?limit=100&owed=true", "c2"],
    ]);
  });
});
