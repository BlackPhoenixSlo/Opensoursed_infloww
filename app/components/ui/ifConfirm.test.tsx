import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { IfConfirmHost, ifAlert, ifConfirm, ifPrompt } from "./ifConfirm";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("ifConfirm with the host mounted", () => {
  it("draws the message with its line breaks, and OK (focused) resolves true", async () => {
    const native = vi.spyOn(window, "confirm");
    render(<IfConfirmHost />);
    let answer!: Promise<boolean>;
    act(() => { answer = ifConfirm("Delete it?\n\nNo undo.", { confirmLabel: "Delete", danger: true }); });
    const dialog = await screen.findByRole("dialog", { name: "Confirm" });
    expect(dialog.querySelector("p")).toHaveClass("whitespace-pre-line");
    expect(dialog.querySelector("p")?.textContent).toBe("Delete it?\n\nNo undo.");
    const ok = screen.getByRole("button", { name: "Delete" });
    expect(ok).toHaveFocus();
    expect(ok).toHaveClass("bg-err");
    fireEvent.click(ok);
    await expect(answer).resolves.toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(native).not.toHaveBeenCalled();
  });

  it("Escape, Cancel and a mask click resolve false", async () => {
    render(<IfConfirmHost />);
    let answer!: Promise<boolean>;
    act(() => { answer = ifConfirm("Sure?"); });
    await screen.findByRole("dialog");
    fireEvent.keyDown(document, { key: "Escape" });
    await expect(answer).resolves.toBe(false);

    act(() => { answer = ifConfirm("Sure?"); });
    await screen.findByRole("dialog");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await expect(answer).resolves.toBe(false);

    act(() => { answer = ifConfirm("Sure?"); });
    const box = await screen.findByRole("dialog");
    fireEvent.click(box.parentElement!);
    await expect(answer).resolves.toBe(false);
  });

  it("asks one at a time, in order; ifAlert has OK only", async () => {
    render(<IfConfirmHost />);
    let first!: Promise<boolean>;
    let second!: Promise<void>;
    act(() => {
      first = ifConfirm("First?");
      second = ifAlert("Second.");
    });
    expect(await screen.findByText("First?")).toBeInTheDocument();
    expect(screen.queryByText("Second.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "OK" }));
    await expect(first).resolves.toBe(true);
    expect(await screen.findByText("Second.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "OK" }));
    await expect(second).resolves.toBeUndefined();
  });
});

describe("ifPrompt with the host mounted", () => {
  it("never calls window.prompt: prefilled, typed text resolves on Enter or the button, Cancel resolves null", async () => {
    const native = vi.spyOn(window, "prompt");
    render(<IfConfirmHost />);
    let answer!: Promise<string | null>;
    act(() => { answer = ifPrompt("Save as script. Title:", { defaultValue: "Hi", confirmLabel: "Save" }); });
    const input = await screen.findByRole("textbox", { name: "Save as script. Title:" });
    expect(input).toHaveValue("Hi");
    expect(input).toHaveFocus();
    fireEvent.change(input, { target: { value: "Morning tease" } });
    fireEvent.submit(input.closest("form")!);
    await expect(answer).resolves.toBe("Morning tease");
    expect(screen.queryByRole("dialog")).toBeNull();

    act(() => { answer = ifPrompt("New OF folder name:", { confirmLabel: "Create" }); });
    const next = await screen.findByRole("textbox", { name: "New OF folder name:" });
    expect(next).toHaveValue("");
    fireEvent.change(next, { target: { value: "Beach" } });
    fireEvent.click(screen.getByRole("button", { name: "Create" }));
    await expect(answer).resolves.toBe("Beach");

    act(() => { answer = ifPrompt("Name?"); });
    await screen.findByRole("dialog");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await expect(answer).resolves.toBeNull();
    expect(native).not.toHaveBeenCalled();
  });

  it("Enter in the input submits the typed text", async () => {
    const user = userEvent.setup();
    render(<IfConfirmHost />);
    let answer!: Promise<string | null>;
    act(() => { answer = ifPrompt("Name?"); });
    const input = await screen.findByRole("textbox", { name: "Name?" });
    await user.type(input, "Beach{Enter}");
    await expect(answer).resolves.toBe("Beach");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("Escape resolves null; a mask click keeps the prompt and its text", async () => {
    render(<IfConfirmHost />);
    let answer!: Promise<string | null>;
    act(() => { answer = ifPrompt("Name?"); });
    await screen.findByRole("dialog");
    fireEvent.keyDown(document, { key: "Escape" });
    await expect(answer).resolves.toBeNull();

    act(() => { answer = ifPrompt("Name?"); });
    const box = await screen.findByRole("dialog");
    const input = screen.getByRole("textbox", { name: "Name?" });
    fireEvent.change(input, { target: { value: "Half typed" } });
    fireEvent.click(box.parentElement!);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(input).toHaveValue("Half typed");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await expect(answer).resolves.toBeNull();
  });
});

describe("ifConfirm with no host", () => {
  it("falls back to window.confirm / window.alert", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    const alert = vi.spyOn(window, "alert").mockImplementation(() => {});
    await expect(ifConfirm("Go?")).resolves.toBe(false);
    expect(confirm).toHaveBeenCalledWith("Go?");
    await ifAlert("Done.");
    expect(alert).toHaveBeenCalledWith("Done.");
  });

  it("falls back again once the host unmounts", async () => {
    const { unmount } = render(<IfConfirmHost />);
    unmount();
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    await expect(ifConfirm("Go?")).resolves.toBe(true);
    expect(confirm).toHaveBeenCalledOnce();
  });

  it("focusCancel with no host resolves false without calling window.confirm", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    await expect(ifConfirm("Resend?", { focusCancel: true })).resolves.toBe(false);
    expect(confirm).not.toHaveBeenCalled();
  });

  it("unmounting the host resolves pending asks as canceled", async () => {
    const { unmount } = render(<IfConfirmHost />);
    let answer!: Promise<boolean>;
    act(() => { answer = ifConfirm("Resend?", { focusCancel: true }); });
    await screen.findByRole("dialog");
    unmount();
    await expect(answer).resolves.toBe(false);
  });
});
