import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";

const mutate = vi.fn();
const ROW = { id: 77, __accountId: "acc-a", scheduledDate: "2099-01-01T10:00:00Z", text: "fake queued", userIds: [5] };
const state = vi.hoisted(() => ({ rows: [] as unknown[] }));
vi.mock("@/hooks/useScheduledMessages", () => ({
  useScheduledMessages: () => ({ isLoading: false, error: undefined, queries: [], rows: state.rows }),
  useCancelScheduled: () => ({ isPending: false, variables: undefined, mutate }),
}));
vi.mock("@/components/ui/ifConfirm", () => ({ ifConfirm: vi.fn(async () => true) }));

import { ScheduledForChat } from "@/components/chat/ScheduledForChat";
import { renderWithProviders } from "@/test-utils";

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("ScheduledForChat Cancel carries the row's type", () => {
  it.each([
    ["passes the row's type", { type: "chat" }, { id: 77, accountId: "acc-a", type: "chat" }],
    ["omits it when the row has none", {}, { id: 77, accountId: "acc-a", type: undefined }],
  ])("%s", async (_name, extra, sent) => {
    state.rows = [{ ...ROW, ...extra }];
    renderWithProviders(<ScheduledForChat accountId="acc-a" fanId={5} />);
    fireEvent.click(screen.getByRole("button", { name: /Scheduled/ }));
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await vi.waitFor(() => expect(mutate).toHaveBeenCalledTimes(1));
    expect(mutate.mock.calls[0][0]).toStrictEqual(sent);
  });
});
