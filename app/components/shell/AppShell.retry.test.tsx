import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.hoisted(() => window.history.replaceState(null, "", "/messages-pro"));
vi.mock("next/navigation", () => ({ usePathname: () => "/creators", useSearchParams: () => new URLSearchParams() }));
vi.mock("@/components/shifts/ClockHeartbeat", () => ({ ClockHeartbeat: () => <span data-testid="clock-heartbeat" /> }));
vi.mock("@/components/shell/BootSkeleton", () => ({ default: () => <span data-testid="boot-skeleton" /> }));
vi.mock("@/components/shell/FullAppShell", () => ({
  default: ({ children }: { children: React.ReactNode }) => <div data-testid="full-shell">{children}</div>,
}));

import AppShell, { fullAppShell } from "@/components/shell/AppShell";

describe("AppShell when the FullAppShell chunk fails", () => {
  it("shows Retry instead of the boot skeleton forever, keeps the heartbeat, and Retry loads the shell", async () => {
    const quiet = (e: unknown) => { if (!(e instanceof Error && e.message === "chunk")) throw e; };
    process.on("unhandledRejection", quiet);
    const preload = fullAppShell.preload.bind(fullAppShell);
    const spy = vi.spyOn(fullAppShell, "preload").mockRejectedValueOnce(new Error("chunk")).mockImplementation(preload);
    try {
      render(<AppShell>page</AppShell>);
      expect(screen.getByTestId("boot-skeleton")).toBeInTheDocument();
      const retry = await screen.findByRole("button", { name: "Retry" });
      expect(screen.getByTestId("clock-heartbeat")).toBeInTheDocument();
      fireEvent.click(retry);
      expect(await screen.findByTestId("full-shell")).toHaveTextContent("page");
      expect(spy).toHaveBeenCalledTimes(2);
    } finally {
      process.off("unhandledRejection", quiet);
    }
  });
});
