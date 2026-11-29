import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { createElement, type ReactNode } from "react";
import { QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { delete: vi.fn(), get: vi.fn() } }));

import { useCancelScheduled, useScheduledMessages } from "@/hooks/useScheduledMessages";
import { relay } from "@/lib/relay";
import { makeTestQueryClient } from "@/test-utils";

afterEach(() => { cleanup(); vi.mocked(relay.delete).mockReset(); vi.mocked(relay.get).mockReset(); });

function wrapperFor() {
  const client = makeTestQueryClient();
  return function Wrapper({ children }: { children: ReactNode }) {
    return createElement(QueryClientProvider, { client }, children);
  };
}

function cancel(vars: Parameters<ReturnType<typeof useCancelScheduled>["mutateAsync"]>[0]) {
  const { result } = renderHook(() => useCancelScheduled(), { wrapper: wrapperFor() });
  return act(() => result.current.mutateAsync(vars));
}

describe("useCancelScheduled", () => {
  it.each([
    ["with the row's type", { id: "77", accountId: "acc-a", type: "chat" }, "/api/of/v2/messages/queue/77?type=chat"],
    ["without a type", { id: "77", accountId: "acc-a" }, "/api/of/v2/messages/queue/77"],
  ])("sends the DELETE %s", async (_name, vars, url) => {
    vi.mocked(relay.delete).mockResolvedValue({ success: true });
    await cancel(vars);
    expect(vi.mocked(relay.delete).mock.calls).toEqual([[url, { accountId: "acc-a" }]]);
  });
});

describe("useScheduledMessages", () => {
  it("keeps the /schedules item's type on the row", async () => {
    vi.mocked(relay.get).mockResolvedValue({
      list: [{ type: "chat", publishDateTime: "2099-01-01T10:00:00Z", entity: { id: 77, text: "hi" } }],
    });
    const { result } = renderHook(() => useScheduledMessages(["acc-a"]), { wrapper: wrapperFor() });
    await waitFor(() => expect(result.current.rows).toHaveLength(1));
    expect(result.current.rows[0]).toMatchObject({ id: "77", type: "chat", __accountId: "acc-a" });
  });
});
