import { afterEach, describe, expect, it, vi } from "vitest";

import { copyText } from "@/lib/clipboard";

const setClipboard = (writeText?: (t: string) => Promise<void>) =>
  Object.defineProperty(navigator, "clipboard", { value: writeText ? { writeText } : undefined, configurable: true });
const setExec = (impl: () => boolean) =>
  Object.defineProperty(document, "execCommand", { value: vi.fn(impl), configurable: true, writable: true });

afterEach(() => vi.restoreAllMocks());

describe("copyText", () => {
  type Row = [string, ((t: string) => Promise<void>) | undefined, () => boolean, boolean, number];
  const denied = (): Promise<void> => Promise.reject(new Error("denied"));
  const rows: Row[] = [
    ["writeText works", async () => {}, () => false, true, 0],
    ["writeText denied, execCommand copies", denied, () => true, true, 1],
    ["no clipboard api, execCommand copies", undefined, () => true, true, 1],
    ["both fail", denied, () => false, false, 1],
    ["execCommand throws", undefined, (): boolean => { throw new Error("x"); }, false, 1],
  ];
  it.each(rows)("%s", async (_n, writeText, exec, want, execCalls) => {
    setClipboard(writeText);
    setExec(exec);
    expect(await copyText("hi\nthere")).toBe(want);
    expect(document.execCommand).toHaveBeenCalledTimes(execCalls);
    expect(document.querySelector("textarea")).toBeNull();
  });

  it("copies from a focused textarea inside the open dialog and restores focus", async () => {
    setClipboard(() => Promise.reject(new Error("denied")));
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    const btn = document.createElement("button");
    dialog.appendChild(btn);
    document.body.appendChild(dialog);
    btn.focus();
    let seen: { parent: Element | null; value: string } | null = null;
    setExec(() => {
      const ta = document.activeElement as HTMLTextAreaElement;
      seen = { parent: ta.parentElement, value: ta.value };
      return true;
    });
    expect(await copyText("a\n\nb")).toBe(true);
    expect(seen).toEqual({ parent: dialog, value: "a\n\nb" });
    expect(document.activeElement).toBe(btn);
    dialog.remove();
  });
});
