import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";

import { clearChatDrafts, readChatDraft, readChatRich, subscribeChatDraft, useChatDraft, useChatDraftText, writeChatDraft, writeChatRich } from "./chatDrafts";
import { runIdentityResets } from "./identityReset";

const A = "100000001";

afterEach(() => {
  clearChatDrafts();
  vi.restoreAllMocks();
});

describe("chatDrafts", () => {
  it("keeps a chat's text across a remount, per Fan, and drops it once blank", () => {
    const first = renderHook(() => useChatDraft(A, 200000001));
    act(() => first.result.current[1]("half a reply"));
    first.unmount();

    expect(renderHook(() => useChatDraft(A, 200000002)).result.current[0]).toBe("");
    const again = renderHook(() => useChatDraft(A, 200000001));
    expect(again.result.current[0]).toBe("half a reply");

    act(() => again.result.current[1]("   "));
    expect(readChatDraft(A, 200000001)).toBe("");
  });

  it("stores nothing without a chat (a mass composer)", () => {
    const h = renderHook(() => useChatDraft(A, null));
    act(() => h.result.current[1]("mass text"));
    expect(readChatDraft(A, null)).toBe("");
  });

  it("tells a Fan List row live when its chat's draft changes", () => {
    const row = renderHook(() => useChatDraftText(A, 200000001));
    const composer = renderHook(() => useChatDraft(A, 200000001));
    expect(row.result.current).toBe("");
    act(() => composer.result.current[1]("typing…"));
    expect(row.result.current).toBe("typing…");
    act(() => composer.result.current[1](""));
    expect(row.result.current).toBe("");
  });

  it("clears the draft when the send that empties it also unmounts the composer (it moves on to the next chat)", () => {
    writeChatDraft(A, 200000001, "sent reply");
    function Composer({ onSent }: { onSent: () => void }) {
      const [text, setText] = useChatDraft(A, 200000001);
      return <button onClick={() => { setText(""); onSent(); }}>{text}</button>;
    }
    function Queue() {
      const [on, setOn] = useState(true);
      return on ? <Composer onSent={() => setOn(false)} /> : null;
    }
    render(<Queue />);
    fireEvent.click(screen.getByText("sent reply"));
    expect(screen.queryByText("sent reply")).toBeNull();
    expect(readChatDraft(A, 200000001)).toBe("");
  });

  it("a keystroke wakes only that chat's listeners and never touches storage or window events", () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const dispatch = vi.spyOn(window, "dispatchEvent");
    const chatA = vi.fn();
    const chatB = vi.fn();
    const offs = [subscribeChatDraft(A, 200000001, chatA), subscribeChatDraft(A, 200000002, chatB)];
    const composer = renderHook(() => useChatDraft(A, 200000001));
    for (const text of ["h", "he", "hey"]) act(() => composer.result.current[1](text));
    expect(chatA).toHaveBeenCalledTimes(3);
    expect(chatB).not.toHaveBeenCalled();
    expect(setItem).not.toHaveBeenCalled();
    expect(dispatch).not.toHaveBeenCalled();
    offs.forEach((off) => off());
  });

  it("clears drafts and rich drafts on identity reset", () => {
    writeChatDraft(A, 200000001, "private draft");
    writeChatRich(A, 200000001, { html: "<b>private draft</b>", plain: "private draft" });
    runIdentityResets();
    expect(readChatDraft(A, 200000001)).toBe("");
    expect(readChatRich(A, 200000001)).toBeNull();
  });
});
