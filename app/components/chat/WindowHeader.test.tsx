import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { useEffect } from "react";

vi.mock("next/navigation", () => ({ usePathname: () => "/messages-pro" }));
vi.mock("@/hooks/useRailSettings", () => ({ useRailSettings: () => ({ settings: null, commit: vi.fn() }) }));
vi.mock("@/hooks/useBlurMode", () => ({ useSfw: () => [false, vi.fn()] }));
vi.mock("./useCreatorTabs", () => ({ useTwoRows: () => ({ pref: "auto", setTwoRows: vi.fn() }) }));
vi.mock("./HeaderTranslate", () => ({ HeaderTranslate: () => null }));
vi.mock("./MsgNotifSwitch", () => ({ MsgNotifSwitch: () => null }));
vi.mock("./MessagesProExtras", () => ({ AllModelsTab: () => null }));
vi.mock("./CreatorTabs", () => ({
  CreatorTabs: ({ onRows }: { onRows: (n: number) => void }) => {
    useEffect(() => onRows(2), [onRows]);
    return null;
  },
}));

import { WindowHeader } from "./WindowHeader";

afterEach(cleanup);

describe("WindowHeader data-strip-rows", () => {
  it("follows the creator strip while tabs are on and drops to 1 when tabs go off", () => {
    const { rerender } = render(<WindowHeader actions={null} accountId={null} />);
    const region = () => screen.getByRole("region", { name: "Window header" });
    expect(region().getAttribute("data-strip-rows")).toBe("2");
    rerender(<WindowHeader actions={null} tabs={false} accountId={null} />);
    expect(region().getAttribute("data-strip-rows")).toBe("1");
  });

  it("renders the optional left slot only when tabs=false while keeping the 44px single-row bar", () => {
    const { rerender } = render(
      <WindowHeader actions={null} left={<span data-testid="left-slot">Pinned</span>} accountId={null} />,
    );
    const region = screen.getByRole("region", { name: "Window header" });
    expect(screen.queryByTestId("mp-header-left")).toBeNull();
    expect(screen.queryByTestId("left-slot")).toBeNull();
    expect(region.className).toContain("h-auto");

    rerender(<WindowHeader actions={null} tabs={false} left={<span data-testid="left-slot">Pinned</span>} accountId={null} />);
    expect(screen.getByTestId("mp-header-left")).toContainElement(screen.getByTestId("left-slot"));
    expect(screen.getByTestId("mp-header-left")).toHaveClass("items-end");
    expect(region.getAttribute("data-strip-rows")).toBe("1");
    expect(region.className).toContain("h-11");
    expect(region.className).not.toContain("h-auto");

    rerender(
      <WindowHeader actions={null} tabs={false} leftAlign="center" left={<span data-testid="left-slot">Model</span>} accountId={null} />,
    );
    expect(screen.getByTestId("mp-header-left")).toHaveClass("self-center", "items-center");
    expect(region.getAttribute("data-strip-rows")).toBe("1");
    expect(region.className).toContain("h-11");
  });
});

describe("WindowHeader toggles", () => {
  it("drops BoxNotif and PopNotif once they live in Settings; the flag set to 0 brings them back", () => {
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS", "");
    const { unmount } = render(<WindowHeader actions={null} accountId={null} />);
    expect(screen.queryByRole("switch", { name: "Box notifications" })).toBeNull();
    expect(screen.queryByRole("group", { name: "Notifications switches" })).toBeNull();
    unmount();
    vi.stubEnv("NEXT_PUBLIC_CHAT_TOGGLES_IN_SETTINGS", "0");
    render(<WindowHeader actions={null} accountId={null} />);
    expect(screen.getByRole("switch", { name: "Box notifications" })).toBeTruthy();
    vi.unstubAllEnvs();
  });
});
