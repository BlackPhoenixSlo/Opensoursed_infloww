import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";

const net = vi.hoisted(() => ({
  plan: { total: 3099, undescribed: 3099, restage: 3099, prompt_version: "v2" } as Record<string, unknown>,
  running: false,
  post: vi.fn(async (..._a: unknown[]): Promise<unknown> => ({ status: "running" })),
  confirm: vi.fn(async (..._a: unknown[]) => true),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(async (path: string) => {
        if (path.startsWith("/admin/vault-ai/describe-all/plan?")) return net.plan;
        if (path.startsWith("/admin/vault-ai/describe-all/status?")) {
          return { running: net.running, progress: net.running ? { total: 3099, done: 12 } : null };
        }
        throw new Error(`unexpected GET ${path}`);
      }),
      post: (...a: unknown[]) => net.post(...a),
    },
  };
});
vi.mock("@/components/ui/ifConfirm", () => ({
  ifConfirm: (...a: unknown[]) => net.confirm(...a),
  ifAlert: vi.fn(async () => {}),
}));

import { describeAsk, DescribeVaultButton, NoneDescribedWarning } from "@/components/vault/DescribeVaultButton";
import { renderWithProviders } from "@/test-utils";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  net.plan = { total: 3099, undescribed: 3099, restage: 3099, prompt_version: "v2" };
  net.running = false;
  net.confirm.mockImplementation(async () => true);
});

describe("DescribeVaultButton", () => {
  it("asks with the count and cost, then starts the existing describe-all sweep", async () => {
    renderWithProviders(<DescribeVaultButton accountId="acc-a" />);
    const btn = await screen.findByRole("button", { name: "Describe vault" });
    await vi.waitFor(() => expect(btn).toBeEnabled());
    fireEvent.click(btn);
    await vi.waitFor(() => expect(net.post).toHaveBeenCalledTimes(1));
    expect(net.confirm.mock.calls[0][0]).toBe(describeAsk(3099));
    expect(describeAsk(3099)).toContain("Describe 3,099 vault items");
    expect(describeAsk(3099)).toContain("~$1.61");
    const [path, body] = net.post.mock.calls[0] as [string, Record<string, unknown>];
    expect(path).toBe("/admin/vault-ai/describe-all");
    expect(body).toMatchObject({ account_id: "acc-a", force: false, restage: false, prompt_version: "v2", limit: "all" });
  });

  it("cancelling the confirm starts nothing", async () => {
    net.confirm.mockImplementation(async () => false);
    renderWithProviders(<DescribeVaultButton accountId="acc-a" />);
    const btn = await screen.findByRole("button", { name: "Describe vault" });
    await vi.waitFor(() => expect(btn).toBeEnabled());
    fireEvent.click(btn);
    await vi.waitFor(() => expect(net.confirm).toHaveBeenCalledTimes(1));
    expect(net.post).not.toHaveBeenCalled();
  });

  it("shows progress while the sweep runs", async () => {
    net.running = true;
    renderWithProviders(<DescribeVaultButton accountId="acc-a" />);
    expect(await screen.findByText("Describing the vault 12/3099")).toBeInTheDocument();
  });

  it("an all-described vault has nothing to start", async () => {
    net.plan = { ...net.plan, undescribed: 0 };
    renderWithProviders(<DescribeVaultButton accountId="acc-a" />);
    expect(await screen.findByRole("button", { name: "Vault described" })).toBeDisabled();
  });
});

describe("NoneDescribedWarning", () => {
  it.each([
    ["none described", { total: 3099, undescribed: 3099 }, true],
    ["some described", { total: 3099, undescribed: 3000 }, false],
    ["empty vault", { total: 0, undescribed: 0 }, false],
  ])("%s", async (_name, counts, shown) => {
    net.plan = { ...net.plan, ...counts };
    renderWithProviders(<NoneDescribedWarning accountId="acc-a" text="nothing to sell" />);
    if (shown) expect(await screen.findByText("nothing to sell")).toBeInTheDocument();
    else {
      await new Promise((r) => setTimeout(r, 50));
      expect(screen.queryByTestId("none-described")).toBeNull();
    }
  });
});
