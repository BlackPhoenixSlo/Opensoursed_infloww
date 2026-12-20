import { describe, expect, it, vi } from "vitest";
import { act, render, screen } from "@testing-library/react";

vi.mock("./IfConfirmModal", () => { throw new Error("chunk 404"); });

import { IfConfirmHost, ifConfirm } from "./ifConfirm";

describe("IfConfirmHost with the modal chunk failing", () => {
  it("falls back to window.confirm without an unhandled rejection", async () => {
    const native = vi.spyOn(window, "confirm").mockReturnValue(true);
    const onUnhandled = vi.fn();
    process.on("unhandledRejection", onUnhandled);
    try {
      render(<IfConfirmHost />);
      let answer!: Promise<boolean>;
      act(() => { answer = ifConfirm("Sure?"); });
      await expect(answer).resolves.toBe(true);
      await new Promise((r) => setTimeout(r, 0));
      expect(native).toHaveBeenCalledWith("Sure?");
      expect(onUnhandled).not.toHaveBeenCalled();
    } finally {
      process.off("unhandledRejection", onUnhandled);
    }
  });

  it("focusCancel chunk-fail fallback uses bg-panel border-border instead of undefined bg-surface", async () => {
    render(<IfConfirmHost />);
    act(() => { void ifConfirm("Delete?", { focusCancel: true }); });
    const dialog = await screen.findByRole("dialog", { name: "Confirm" });
    expect(dialog).toHaveClass("bg-panel", "border", "border-border");
    expect(dialog).not.toHaveClass("bg-surface");
  });
});
