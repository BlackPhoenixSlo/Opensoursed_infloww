import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClientProvider, focusManager } from "@tanstack/react-query";
import { createAppQueryClient } from "@/components/providers";
import type { CellMap } from "@/lib/cellInbox";
import type { OFChatItem } from "@/lib/relayTypes";
import { AiRepliesList } from "./AiRepliesList";

const get = vi.hoisted(() => vi.fn());
const cellFlagState = vi.hoisted(() => ({ on: false, map: null as CellMap | null }));
vi.mock("@/lib/relay", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/relay")>();
  return { ...actual, relay: { ...actual.relay, get } };
});
vi.mock("@/lib/cellFlag", () => ({ cellMode: () => cellFlagState.on }));
vi.mock("@/lib/cellMap", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/cellMap")>();
  return { ...actual, useCellMap: () => cellFlagState.map };
});

const row = (account: string, id: number, name: string, time?: string): OFChatItem => ({
  __accountId: account,
  __lastAiReplyAt: time,
  withUser: { id, name },
  lastMessage: { id: id + 100, createdAt: "2026-12-08T17:30:00Z" },
});

describe("AI replies inbox", () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-12-08T18:00:00Z"));
    cellFlagState.on = false;
    cellFlagState.map = null;
  });
  afterEach(() => {
    vi.useRealTimers();
    get.mockReset();
  });

  it("drops replies older than 24 hours and refetches on window focus even under production query defaults", async () => {
    get.mockResolvedValue({ list: [
      row("101", 40, "Fresh", "2026-12-08T10:00:00Z"), row("101", 41, "Stale", "2026-12-07T17:59:00Z"),
    ], hasMore: false });
    const qc = createAppQueryClient();
    const sortedRowsRef = { current: [] as OFChatItem[] };
    render(<QueryClientProvider client={qc}><AiRepliesList
      accountIds={["101"]} names={new Map()} selected={null} onSelect={vi.fn()} narrow={(rows) => rows} search=""
      sortedRowsRef={sortedRowsRef}
    /></QueryClientProvider>);
    await screen.findByRole("button", { name: /Fresh 101 AI replied/ });
    expect(screen.queryByText("Stale")).not.toBeInTheDocument();
    expect(sortedRowsRef.current.map((r) => r.withUser.id)).toEqual([40]);
    const calls = get.mock.calls.length;
    focusManager.setFocused(false);
    focusManager.setFocused(true);
    await waitFor(() => expect(get.mock.calls.length).toBeGreaterThan(calls));
    focusManager.setFocused(undefined);
    qc.clear();
  });

  it("orders unique threads by recorded bot reply, not the last chat message, and opens the right account and fan", async () => {
    const earlier = row("101", 20, "Earlier", "2026-12-08T16:00:00Z");
    const latest = row("102", 20, "Latest", "2026-12-08T17:00:00Z");
    const older = row("101", 30, "Older", "2026-12-08T15:00:00Z");
    get.mockImplementation((path: string) => Promise.resolve(path.includes("offset=0") ? {
      list: [earlier, latest, row("101", 21, "Human only"), row("999", 22, "Outside", "2026-12-08T18:00:00Z")], hasMore: true,
    } : { list: [earlier, older], hasMore: false }));
    const select = vi.fn();
    const qc = createAppQueryClient();
    render(<QueryClientProvider client={qc}><AiRepliesList
      accountIds={["101", "102"]}
      names={new Map([["101", "Creator A"], ["102", "Creator B"]])}
      selected={null} onSelect={select} narrow={(rows) => rows} search=""
    /></QueryClientProvider>);
    const inbox = screen.getByLabelText("AI replies inbox");
    const buttons = () => within(inbox).getAllByRole("button", { name: /AI replied/ });
    await screen.findByRole("button", { name: /Latest Creator B AI replied/ });
    expect(buttons().map((b) => b.textContent)).toEqual([
      expect.stringContaining("Latest"), expect.stringContaining("Earlier"),
    ]);
    expect(screen.queryByText("Human only")).not.toBeInTheDocument();
    expect(screen.queryByText("Outside")).not.toBeInTheDocument();
    expect(get.mock.calls[0][0]).toContain("ai_replies=true");
    const user = userEvent.setup();
    await user.click(buttons()[0]);
    expect(select).toHaveBeenCalledWith({ accountId: "102", fanId: 20, chat: latest });
    await user.click(screen.getByRole("button", { name: "Load more AI replies" }));
    await waitFor(() => expect(buttons()).toHaveLength(3));
    expect(buttons()[2]).toHaveTextContent("Older");
    qc.clear();
  });

  it("keeps healthy Cell replies and marks unavailable and unplaced creators when one Cell fails", async () => {
    cellFlagState.on = true;
    cellFlagState.map = {
      actor: "u1", grant_gen: 1, placement_gen: 1, cells: ["c1", "c2"],
      accounts: [
        { platform: "onlyfans", account_id: "101", cell: "c1" },
        { platform: "onlyfans", account_id: "102", cell: "c2" },
      ],
    };
    get.mockImplementation((_path: string, opts?: { cellId?: string }) => {
      if (opts?.cellId === "c2") return Promise.reject(new Error("cell down"));
      return Promise.resolve({ list: [row("101", 55, "Healthy Fan", "2026-12-08T17:00:00Z")], hasMore: false });
    });
    const qc = createAppQueryClient();
    render(<QueryClientProvider client={qc}><AiRepliesList
      accountIds={["101", "102", "103"]}
      names={new Map([["101", "Creator A"], ["102", "Creator B"], ["103", "Unplaced C"]])}
      selected={null} onSelect={vi.fn()} narrow={(rows) => rows} search=""
    /></QueryClientProvider>);
    await screen.findByRole("button", { name: /Healthy Fan Creator A AI replied/ });
    const partial = screen.getByText(/Not loaded right now:/);
    expect(partial).toHaveTextContent("Creator B");
    expect(partial).toHaveTextContent("Unplaced C");
    qc.clear();
  });

  it("renders fast Cell replies immediately while a sibling Cell is still pending and keeps Refresh enabled", async () => {
    cellFlagState.on = true;
    cellFlagState.map = {
      actor: "u1", grant_gen: 1, placement_gen: 1, cells: ["c1", "c2"],
      accounts: [
        { platform: "onlyfans", account_id: "101", cell: "c1" },
        { platform: "onlyfans", account_id: "102", cell: "c2" },
      ],
    };
    get.mockImplementation((_path: string, opts?: { cellId?: string }) => {
      if (opts?.cellId === "c2") return new Promise(() => {});
      return Promise.resolve({ list: [row("101", 60, "Fast Fan", "2026-12-08T17:10:00Z")], hasMore: false });
    });
    const qc = createAppQueryClient();
    render(<QueryClientProvider client={qc}><AiRepliesList
      accountIds={["101", "102"]}
      names={new Map([["101", "Creator A"], ["102", "Slow Creator"]])}
      selected={null} onSelect={vi.fn()} narrow={(rows) => rows} search=""
    /></QueryClientProvider>);
    await screen.findByRole("button", { name: /Fast Fan Creator A AI replied/ });
    expect(screen.getByText(/Not loaded right now:/)).toHaveTextContent("Slow Creator");
    expect(screen.getByRole("button", { name: "Refresh" })).not.toBeDisabled();
    qc.clear();
  });

  it("advances Load More offset only for Cells that succeeded with hasMore, keeping failed Cell at offset 0", async () => {
    cellFlagState.on = true;
    cellFlagState.map = {
      actor: "u1", grant_gen: 1, placement_gen: 1, cells: ["c1", "c2"],
      accounts: [
        { platform: "onlyfans", account_id: "101", cell: "c1" },
        { platform: "onlyfans", account_id: "102", cell: "c2" },
      ],
    };
    let c2Fail = true;
    const c2Paths: string[] = [];
    get.mockImplementation((path: string, opts?: { cellId?: string }) => {
      if (opts?.cellId === "c2") {
        c2Paths.push(path);
        if (c2Fail) return Promise.reject(new Error("down"));
        return Promise.resolve({ list: [row("102", 71, "Recovered Fan", "2026-12-08T17:20:00Z")], hasMore: false });
      }
      return Promise.resolve(path.includes("offset=0")
        ? { list: [row("101", 70, "Page1 Fan", "2026-12-08T17:15:00Z")], hasMore: true }
        : { list: [row("101", 72, "Page2 Fan", "2026-12-08T16:15:00Z")], hasMore: false });
    });
    const qc = createAppQueryClient();
    render(<QueryClientProvider client={qc}><AiRepliesList
      accountIds={["101", "102"]}
      names={new Map([["101", "Creator A"], ["102", "Creator B"]])}
      selected={null} onSelect={vi.fn()} narrow={(rows) => rows} search=""
    /></QueryClientProvider>);
    await screen.findByRole("button", { name: /Page1 Fan Creator A AI replied/ });
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Load more AI replies" }));
    await screen.findByRole("button", { name: /Page2 Fan Creator A AI replied/ });
    c2Fail = false;
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await screen.findByRole("button", { name: /Recovered Fan Creator B AI replied/ });
    expect(c2Paths.every((p) => p.includes("offset=0"))).toBe(true);
    qc.clear();
  });
});
