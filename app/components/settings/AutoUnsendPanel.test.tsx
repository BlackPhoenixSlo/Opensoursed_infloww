import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const mocks = vi.hoisted(() => ({
  rulesQ: { data: undefined as unknown, isPending: false, isError: false, isSuccess: true, error: null as Error | null },
  createMutate: vi.fn(),
  updateMutate: vi.fn(),
}));

vi.mock("@/hooks/useAutomations", () => ({
  useAutomationRules: () => mocks.rulesQ,
  useCreateRule: () => ({ mutate: mocks.createMutate, isPending: false, error: null }),
  useUpdateRule: () => ({ mutate: mocks.updateMutate, isPending: false, error: null }),
}));

import { AutoUnsendPanel } from "@/components/settings/AutoUnsendPanel";

afterEach(() => {
  cleanup();
  mocks.createMutate.mockReset();
  mocks.updateMutate.mockReset();
});

describe("AutoUnsendPanel", () => {
  it("hides toggle and Save when rulesQ fails so a load error cannot overwrite or create rules", () => {
    mocks.rulesQ = { data: undefined, isPending: false, isError: true, isSuccess: false, error: new Error("Cell down") };
    render(<AutoUnsendPanel accountId="acc-1" label="Model A" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Could not load auto-unsend settings: Cell down");
    expect(screen.queryByRole("switch")).toBeNull();
    expect(screen.queryByRole("button", { name: /Save|Update/ })).toBeNull();
    expect(mocks.createMutate).not.toHaveBeenCalled();
    expect(mocks.updateMutate).not.toHaveBeenCalled();
  });

  it("disables toggle and Save while rulesQ is pending", () => {
    mocks.rulesQ = { data: undefined, isPending: true, isError: false, isSuccess: false, error: null };
    render(<AutoUnsendPanel accountId="acc-1" label="Model A" />);
    const sw = screen.getByRole("switch", { name: "Model A" });
    const btn = screen.getByRole("button", { name: "Save" });
    expect(sw).toBeDisabled();
    expect(btn).toBeDisabled();
    fireEvent.click(sw);
    fireEvent.click(btn);
    expect(mocks.createMutate).not.toHaveBeenCalled();
    expect(mocks.updateMutate).not.toHaveBeenCalled();
  });

  it("saves once rulesQ succeeds", () => {
    mocks.rulesQ = { data: [], isPending: false, isError: false, isSuccess: true, error: null };
    render(<AutoUnsendPanel accountId="acc-1" label="Model A" />);
    fireEvent.click(screen.getByRole("switch", { name: "Model A" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(mocks.createMutate).toHaveBeenCalledTimes(1);
  });
});
