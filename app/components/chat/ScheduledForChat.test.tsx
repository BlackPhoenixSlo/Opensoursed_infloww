import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";

const net = vi.hoisted(() => ({
  schedules: {} as Record<string, unknown>,
  del: vi.fn(async (..._a: unknown[]): Promise<unknown> => ({ success: true })),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(async (path: string, ctx?: { accountId?: string }) => {
        if (!path.startsWith("/api/of/v2/schedules?")) throw new Error(`unexpected GET ${path}`);
        return net.schedules[ctx?.accountId ?? ""] ?? { list: [] };
      }),
      delete: (...a: unknown[]) => net.del(...a),
    },
  };
});
vi.mock("@/components/ui/ifConfirm", () => ({ ifConfirm: vi.fn(async () => true) }));

import { ScheduledForChat } from "@/components/chat/ScheduledForChat";
import { renderWithProviders } from "@/test-utils";

const WHEN = "2099-01-01T10:00:00Z";
const single = (id: number, fan: number, text: string) => ({ type: "chat", publishDateTime: WHEN, entity: { id, text, userIds: [fan] } });
const broadcast = (id: string, entity: Record<string, unknown> = { userIds: [] }) => ({
  type: "chat", publishDateTime: WHEN, entity: { id, text: `broadcast ${id}`, userLists: [], groups: [], ...entity },
});

afterEach(() => { cleanup(); vi.clearAllMocks(); net.schedules = {}; });

describe("ScheduledForChat", () => {
  it("an OnlyFans single-fan row shows and cancels with its string id and type", async () => {
    net.schedules = { "acc-a": { list: [single(77, 5, "for fan 5"), single(78, 6, "for fan 6"), broadcast("900546198725955584", {})] } };
    renderWithProviders(<ScheduledForChat accountId="acc-a" fanId={5} />);
    const chip = await screen.findByRole("button", { name: /Scheduled\s*1/ });
    fireEvent.click(chip);
    expect(screen.getByText("for fan 5")).toBeInTheDocument();
    expect(screen.queryByText("for fan 6")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await vi.waitFor(() => expect(net.del).toHaveBeenCalledTimes(1));
    expect(net.del.mock.calls).toEqual([["/api/of/v2/messages/queue/77?type=chat", { accountId: "acc-a" }]]);
  });

  it("a Fansly broadcast without userIds is not counted for the fan", async () => {
    net.schedules = {
      "900539700124344320": { list: [broadcast("900546198725955584"), broadcast("900546198725955585", {})] },
    };
    renderWithProviders(<ScheduledForChat accountId="900539700124344320" fanId="900539700124344321" />);
    expect(await screen.findByRole("button", { name: /Scheduled\s*0/ })).toBeDisabled();
  });
});
