import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { CopyButton } from "./CopyButton";

const setClipboard = (value: unknown) =>
  Object.defineProperty(navigator, "clipboard", { configurable: true, value });

const LINK = "https://inflowwww.com/t/abc?x=1";

function stubShell(share?: (opts: { url?: string }) => Promise<unknown>, native = true) {
  window.Capacitor = { isNativePlatform: () => native, getPlatform: () => "ios", Plugins: share ? { Share: { share } } : {} };
}

async function clickCopy() {
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy" })); });
}

describe("CopyButton", () => {
  afterEach(() => { vi.useRealTimers(); setClipboard(undefined); delete window.Capacitor; });

  it("copies, says so, then reads its label again after holdMs", async () => {
    vi.useFakeTimers();
    const writeText = vi.fn().mockResolvedValue(undefined);
    setClipboard({ writeText });
    render(<CopyButton text="KEY" label="Copy setup key" doneLabel="Copied" holdMs={1000} />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy setup key" })); });
    expect(writeText).toHaveBeenCalledWith("KEY");
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
    act(() => { vi.advanceTimersByTime(1000); });
    expect(screen.getByRole("button", { name: "Copy setup key" })).toBeInTheDocument();
  });

  it("never says Copied on an insecure origin (no clipboard) or a blocked write", async () => {
    setClipboard(undefined);
    const { unmount } = render(<CopyButton text="KEY" label="Copy" doneLabel="Copied" />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy" })); });
    expect(screen.queryByRole("button", { name: "Copied" })).toBeNull();
    unmount();
    setClipboard({ writeText: vi.fn().mockRejectedValue(new Error("blocked")) });
    render(<CopyButton text="KEY" label="Copy" doneLabel="Copied" />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy" })); });
    expect(screen.queryByRole("button", { name: "Copied" })).toBeNull();
  });

  it("bare: a plain button in a form copies without submitting it", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    setClipboard({ writeText });
    const onSubmit = vi.fn((e: React.FormEvent) => e.preventDefault());
    render(<form onSubmit={onSubmit}><CopyButton bare text="KEY" label="Copy" doneLabel="Copied" className="x" /></form>);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy" })); });
    expect(writeText).toHaveBeenCalledWith("KEY");
    expect(onSubmit).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Copied" })).toHaveClass("x");
  });

  describe("in the Native shell", () => {
    it("a link opens the share sheet with its url, leaves the clipboard alone, then says Shared", async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      setClipboard({ writeText });
      const share = vi.fn().mockResolvedValue({});
      stubShell(share);
      render(<CopyButton text={LINK} label="Copy" doneLabel="Copied" />);
      await clickCopy();
      expect(share).toHaveBeenCalledExactlyOnceWith({ url: LINK });
      expect(writeText).not.toHaveBeenCalled();
      expect(screen.getByRole("button", { name: "Shared" })).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Copied" })).toBeNull();
    });

    it("text that is not an http(s) link still copies, with no share sheet", async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      setClipboard({ writeText });
      const share = vi.fn().mockResolvedValue({});
      stubShell(share);
      for (const text of ["0x52908400098527886E0F7030069857D2E4169EE7", "mailto:a@b.com", "https://a.co/x\nhttps://b.co/y"]) {
        const { unmount } = render(<CopyButton text={text} label="Copy" doneLabel="Copied" />);
        await clickCopy();
        unmount();
      }
      expect(share).not.toHaveBeenCalled();
      expect(writeText.mock.calls.map((c) => c[0])).toEqual([
        "0x52908400098527886E0F7030069857D2E4169EE7", "mailto:a@b.com", "https://a.co/x\nhttps://b.co/y",
      ]);
    });

    it("a cancelled or failed share falls back to the clipboard and says Copied", async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      setClipboard({ writeText });
      stubShell(vi.fn().mockRejectedValue(new Error("Share canceled")));
      render(<CopyButton text={LINK} label="Copy" doneLabel="Copied" />);
      await clickCopy();
      expect(writeText).toHaveBeenCalledExactlyOnceWith(LINK);
      expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
    });

    it("a shell without the Share plugin copies the link", async () => {
      const writeText = vi.fn().mockResolvedValue(undefined);
      setClipboard({ writeText });
      stubShell();
      render(<CopyButton text={LINK} label="Copy" doneLabel="Copied" />);
      await clickCopy();
      expect(writeText).toHaveBeenCalledExactlyOnceWith(LINK);
      expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
    });
  });

  it("a browser copies a link inside the click (Safari's gesture window) and never shares it", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    setClipboard({ writeText });
    const share = vi.fn().mockResolvedValue({});
    stubShell(share, false);
    render(<CopyButton text={LINK} label="Copy" doneLabel="Copied" />);
    fireEvent.click(screen.getByRole("button", { name: "Copy" }));
    expect(writeText).toHaveBeenCalledExactlyOnceWith(LINK);
    await act(async () => {});
    expect(share).not.toHaveBeenCalled();
  });
});
