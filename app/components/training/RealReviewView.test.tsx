import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi, type Mock } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/training",
  useSearchParams: () => new URLSearchParams("review"),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn() } };
});

import { RealReviewView } from "@/components/training/StandOut";
import { relay, RelayError } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const CLOSED = () => Promise.reject(new RelayError(403, { detail: "cell_scope_closed" }, "cell_scope_closed"));

afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("coach a real chat", () => {
  it("picks the Creator from /creators and reads fans only with an account_id", async () => {
    get.mockImplementation((path: string) => {
      if (path === "/admin/training/creators") return Promise.resolve({ accounts: [{ id: "a1", name: "Creator 0001" }] });
      if (path === "/admin/training/real-chats?account_id=a1") return Promise.resolve({ fans: [{ fan_id: "9", name: "Rob", last_at: null, lines: 4 }] });
      return Promise.reject(new Error(`unexpected ${path}`));
    });
    renderWithProviders(<RealReviewView />);
    const creator = await screen.findByRole("combobox", { name: "Creator" });
    await screen.findByRole("option", { name: "Creator 0001" });
    fireEvent.change(creator, { target: { value: "a1" } });
    expect(await screen.findByRole("option", { name: "Rob · 4 messages" })).toBeInTheDocument();
    expect(get.mock.calls.map((c) => String(c[0]))).not.toContain("/admin/training/real-chats");
  });

  it("a 403 (closed on a Creator Cell) shows a plain message", async () => {
    get.mockImplementation((path: string) => {
      if (path === "/admin/training/creators") return Promise.resolve({ accounts: [{ id: "a1", name: "Creator 0001" }] });
      return CLOSED();
    });
    renderWithProviders(<RealReviewView />);
    await screen.findByRole("option", { name: "Creator 0001" });
    fireEvent.change(screen.getByRole("combobox", { name: "Creator" }), { target: { value: "a1" } });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Coaching a real chat isn’t available here."));
    expect(screen.queryByText("cell_scope_closed")).toBeNull();
  });
});
