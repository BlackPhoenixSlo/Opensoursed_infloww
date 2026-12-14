import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NO_FLAGS } from "@/lib/featureFlags";
import { ONLYFANS_NAV_DATA, visibleSidebar } from "@/lib/navData";

const flags = vi.hoisted(() => ({ value: undefined as unknown }));
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags.value }));

import { TrainingGate } from "./TrainingGate";

afterEach(cleanup);

const menu = (training: boolean) =>
  JSON.stringify(visibleSidebar(ONLYFANS_NAV_DATA, { chatterOnly: false, grantedPages: null, flags: { ...NO_FLAGS, training } }));

describe("Training switched off for an Agency (owner 12-12)", () => {
  it("off: no tab in the menu, and the address shows the page is not available", () => {
    flags.value = { ...NO_FLAGS, training: false };
    render(<TrainingGate><p>practice</p></TrainingGate>);
    expect(screen.queryByText("practice")).toBeNull();
    expect(screen.getByText("Training is not available.")).toBeTruthy();
    expect(menu(false)).not.toContain("/training");
  });

  it("on: the tab and the page are there", () => {
    flags.value = { ...NO_FLAGS, training: true };
    render(<TrainingGate><p>practice</p></TrainingGate>);
    expect(screen.getByText("practice")).toBeTruthy();
    expect(menu(true)).toContain("/training");
  });

  it("while the flags load: neither", () => {
    flags.value = undefined;
    const { container } = render(<TrainingGate><p>practice</p></TrainingGate>);
    expect(container.textContent).toBe("");
  });
});
