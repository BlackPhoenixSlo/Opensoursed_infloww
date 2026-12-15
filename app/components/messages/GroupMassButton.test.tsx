import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const { relayPost, ifAlert, perCreatorCell, cellsState } = vi.hoisted(() => ({
  relayPost: vi.fn(),
  ifAlert: vi.fn(),
  perCreatorCell: vi.fn(),
  cellsState: { on: true },
}));

vi.mock("@/lib/cellFlag", () => ({
  cellMode: () => cellsState.on,
}));

vi.mock("@/lib/cellMap", () => ({
  perCreatorCell: (fn: (cellId: string | null) => Promise<unknown>) => perCreatorCell(fn),
}));

vi.mock("@/lib/relay", () => ({
  relay: { post: (...a: unknown[]) => relayPost(...a) },
}));

vi.mock("@/components/ui/ifConfirm", () => ({
  ifAlert: (...a: unknown[]) => ifAlert(...a),
}));

import GroupMassButton from "./GroupMassButton";

function renderButton(accountId?: string | null) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(
    <QueryClientProvider client={client}>
      <GroupMassButton accountId={accountId} />
    </QueryClientProvider>,
  );
  return { invalidate };
}

beforeEach(() => {
  relayPost.mockReset();
  ifAlert.mockReset().mockResolvedValue(undefined);
  perCreatorCell.mockReset();
  cellsState.on = true;
});

afterEach(() => cleanup());

describe("GroupMassButton", () => {
  it("in Cells mode with All creators, fans out across Creator Cells and sums results", async () => {
    relayPost
      .mockResolvedValueOnce({ runs_created: 2, rows_tagged: 15 })
      .mockResolvedValueOnce({ runs_created: 1, rows_tagged: 8 });
    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => [
      { cell: "s02", control: false, ok: true, value: await fn("s02") },
      { cell: "s03", control: false, ok: true, value: await fn("s03") },
    ]);

    const { invalidate } = renderButton(null);
    await userEvent.click(screen.getByRole("button", { name: "Group mass sends" }));

    await waitFor(() => expect(ifAlert).toHaveBeenCalledWith("Grouped 3 mass blasts (23 sends)."));
    expect(perCreatorCell).toHaveBeenCalledTimes(1);
    expect(relayPost.mock.calls).toEqual([
      ["/admin/messages/detect-mass", undefined, { cellId: "s02" }],
      ["/admin/messages/detect-mass", undefined, { cellId: "s03" }],
    ]);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["paid-messages"] });
  });

  it("appends unreachable Cell IDs on partial Cell failure", async () => {
    relayPost.mockResolvedValueOnce({ runs_created: 1, rows_tagged: 4 });
    perCreatorCell.mockImplementation(async (fn: (cellId: string | null) => Promise<unknown>) => [
      { cell: "s02", control: false, ok: true, value: await fn("s02") },
      { cell: "s03", control: false, ok: false, error: new Error("502") },
    ]);

    renderButton(null);
    await userEvent.click(screen.getByRole("button", { name: "Group mass sends" }));

    await waitFor(() => expect(ifAlert).toHaveBeenCalledWith(
      "Grouped 1 mass blast (4 sends) (skipped unreachable Cells: s03).",
    ));
  });

  it("with a single accountId, posts directly with ?account_id without perCreatorCell", async () => {
    relayPost.mockResolvedValueOnce({ runs_created: 0, rows_tagged: 0 });
    renderButton("1001");
    await userEvent.click(screen.getByRole("button", { name: "Group mass sends" }));

    await waitFor(() => expect(ifAlert).toHaveBeenCalledWith("No new mass blasts to group."));
    expect(perCreatorCell).not.toHaveBeenCalled();
    expect(relayPost).toHaveBeenCalledWith("/admin/messages/detect-mass?account_id=1001");
  });

  it("with Cells mode off and All creators, posts bare /admin/messages/detect-mass", async () => {
    cellsState.on = false;
    relayPost.mockResolvedValueOnce({ runs_created: 2, rows_tagged: 10 });
    renderButton(null);
    await userEvent.click(screen.getByRole("button", { name: "Group mass sends" }));

    await waitFor(() => expect(ifAlert).toHaveBeenCalledWith("Grouped 2 mass blasts (10 sends)."));
    expect(perCreatorCell).not.toHaveBeenCalled();
    expect(relayPost).toHaveBeenCalledWith("/admin/messages/detect-mass");
  });
});
