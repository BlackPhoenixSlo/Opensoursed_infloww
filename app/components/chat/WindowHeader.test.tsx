import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { useEffect } from "react";

vi.mock("next/navigation", () => ({ usePathname: () => "/messages-pro" }));
vi.mock("@/hooks/useRailSettings", () => ({ useRailSettings: () => ({ settings: null, commit: vi.fn() }) }));
vi.mock("@/hooks/useBlurMode", () => ({ useSfw: () => [false, vi.fn()] }));
vi.mock("./useCreatorTabs", () => ({ useTwoRows: () => ({ twoRows: true, setTwoRows: vi.fn() }) }));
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
});
