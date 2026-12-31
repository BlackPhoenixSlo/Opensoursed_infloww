import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, renderHook, screen } from "@testing-library/react";

import { chatDraftKey, clearChatDrafts, hydrateChatDrafts, readChatDraft, readChatRich, subscribeChatDraft, useChatDraft, useChatDraftText, writeChatDraft, writeChatRich } from "./chatDrafts";
import { runIdentityResets } from "./identityReset";
import { setPerfIdentity } from "./perfIdentity";

const A = "100000001";

afterEach(() => {
  clearChatDrafts();
  setPerfIdentity("user", null);
  setPerfIdentity("chatter", null);
  sessionStorage.clear();
  vi.restoreAllMocks();
});

function hide() {
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
  document.dispatchEvent(new Event("visibilitychange"));
  delete (document as { visibilityState?: string }).visibilityState;
}

const stored = (fan: number) => {
  const raw = sessionStorage.getItem(chatDraftKey(A, fan));
  return raw ? JSON.parse(raw) as { who: string; text: string } : null;
};

function typed(chatter: string, texts: Record<number, string>) {
  setPerfIdentity("chatter", chatter);
  for (const [fan, text] of Object.entries(texts)) writeChatDraft(A, Number(fan), text);
  hide();
}

function reload(chatter: string | null) {
  const kept = Object.entries({ ...sessionStorage });
  clearChatDrafts();
  setPerfIdentity("user", null);
  setPerfIdentity("chatter", chatter);
  for (const [k, v] of kept) sessionStorage.setItem(k, v);
  hydrateChatDrafts();
}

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

  it("a keystroke never touches storage; hiding the tab or pagehide stores it for the person who typed it", () => {
    setPerfIdentity("chatter", "c1");
    writeChatDraft(A, 200000001, "half typed before the deploy");
    expect(sessionStorage.getItem(chatDraftKey(A, 200000001))).toBeNull();
    hide();
    expect(stored(200000001)).toMatchObject({ who: "c:c1", text: "half typed before the deploy" });
    writeChatDraft(A, 200000002, "second");
    window.dispatchEvent(new Event("pagehide"));
    expect(stored(200000002)).toMatchObject({ who: "c:c1", text: "second" });
  });

  it("NLW2: a hide writes only the drafts that changed since the last one, also after a reload", () => {
    typed("7", { 1: "one", 2: "two", 3: "three" });
    const set = vi.spyOn(Storage.prototype, "setItem");
    hide();
    window.dispatchEvent(new Event("pagehide"));
    expect(set).not.toHaveBeenCalled();
    writeChatDraft(A, 2, "two more");
    hide();
    expect(set.mock.calls.map(([k]) => k)).toEqual([chatDraftKey(A, 2)]);
    reload("7");
    set.mockClear();
    hide();
    expect(set).not.toHaveBeenCalled();
    expect([1, 2, 3].map((f) => stored(f)?.text)).toEqual(["one", "two more", "three"]);
    writeChatDraft(A, 1, "");
    writeChatDraft(A, 1, "one");
    hide();
    expect(stored(1)?.text).toBe("one");
  });

  it.each([
    ["leaving the page", () => window.dispatchEvent(new Event("pagehide"))],
    ["hiding the tab", hide],
  ])("a site-data wipe from another tab does not lose the draft: %s writes it back", (_, go) => {
    typed("7", { 1: "one" });
    sessionStorage.clear();
    go();
    expect(stored(1)?.text).toBe("one");
  });

  it("after a reload the same person gets the draft back, also when sign-in resolves after the composer mounted", () => {
    typed("c1", { 200000001: "kept through reload" });
    sessionStorage.setItem("chatterly:other", "not a draft");
    reload(null);
    const composer = renderHook(() => useChatDraft(A, 200000001));
    expect(composer.result.current[0]).toBe("");
    act(() => setPerfIdentity("chatter", "c1"));
    expect(composer.result.current[0]).toBe("kept through reload");
    expect(sessionStorage.getItem("chatterly:other")).toBe("not a draft");
  });

  it.each([
    ["2FA sign-in (no cache wipe) as someone else", "user", "u2"],
    ["password sign-in as someone else", "chatter", "c2"],
    ["session expired, then someone else signs in", "user", "u9"],
  ] as const)("%s: the draft is never shown and leaves storage", (_, kind, id) => {
    typed("c1", { 200000001: "c1's secret" });
    reload(null);
    act(() => setPerfIdentity(kind, id));
    expect(renderHook(() => useChatDraft(A, 200000001)).result.current[0]).toBe("");
    expect(sessionStorage.getItem(chatDraftKey(A, 200000001))).toBeNull();
    act(() => setPerfIdentity("chatter", "c1"));
    expect(readChatDraft(A, 200000001)).toBe("");
  });

  it("sign-out or a password sign-in (identity reset) wipes drafts so the next pagehide stores nothing", () => {
    typed("c1", { 200000001: "c1's draft" });
    writeChatDraft(A, 200000002, "unsaved yet");
    runIdentityResets();
    window.dispatchEvent(new Event("pagehide"));
    expect(sessionStorage.getItem(chatDraftKey(A, 200000001))).toBeNull();
    expect(sessionStorage.getItem(chatDraftKey(A, 200000002))).toBeNull();
  });

  it("a sent message leaves storage at once, so a crash with no pagehide cannot bring it back", () => {
    typed("c1", { 200000001: "sent reply" });
    const composer = renderHook(() => useChatDraft(A, 200000001));
    act(() => composer.result.current[1](""));
    expect(sessionStorage.getItem(chatDraftKey(A, 200000001))).toBeNull();
    reload("c1");
    expect(readChatDraft(A, 200000001)).toBe("");
  });

  it("one failed write keeps the others, and only the 50 newest drafts are stored", () => {
    setPerfIdentity("chatter", "c1");
    const now = vi.spyOn(Date, "now");
    for (let i = 1; i <= 52; i++) { now.mockReturnValue(1_000 + i); writeChatDraft(A, i, `d${i}`); }
    const setItem = Storage.prototype.setItem;
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, k: string, v: string) {
      if (k === chatDraftKey(A, 52)) throw new DOMException("full", "QuotaExceededError");
      setItem.call(this, k, v);
    });
    hide();
    expect(sessionStorage.getItem(chatDraftKey(A, 52))).toBeNull();
    expect(stored(51)?.text).toBe("d51");
    expect(stored(3)?.text).toBe("d3");
    expect(sessionStorage.getItem(chatDraftKey(A, 2))).toBeNull();
    expect(sessionStorage.getItem(chatDraftKey(A, 1))).toBeNull();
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

  it("switching (accountId, fanId) props on a mounted hook loads the new chat's draft without overwriting it", () => {
    writeChatDraft(A, 200000001, "draft one");
    writeChatDraft(A, 200000002, "draft two");
    const h = renderHook(({ fan }: { fan: number }) => useChatDraft(A, fan), { initialProps: { fan: 200000001 } });
    expect(h.result.current[0]).toBe("draft one");

    h.rerender({ fan: 200000002 });
    expect(h.result.current[0]).toBe("draft two");
    expect(readChatDraft(A, 200000002)).toBe("draft two");
    expect(readChatDraft(A, 200000001)).toBe("draft one");

    h.rerender({ fan: 200000003 });
    expect(h.result.current[0]).toBe("");
    expect(readChatDraft(A, 200000003)).toBe("");
  });

  it("a draft typed before sign-in resolves is stored for the person who then signs in", () => {
    writeChatDraft(A, 200000001, "typed while identity loads");
    hide();
    expect(stored(200000001)).toBeNull();
    act(() => setPerfIdentity("chatter", "c1"));
    hide();
    expect(stored(200000001)).toMatchObject({ who: "c:c1", text: "typed while identity loads" });
  });

  it("a rich-only edit counts as the newest draft for the 50-draft cut", () => {
    setPerfIdentity("chatter", "c1");
    const now = vi.spyOn(Date, "now");
    for (let i = 1; i <= 51; i++) { now.mockReturnValue(1_000 + i); writeChatDraft(A, i, `d${i}`); }
    now.mockReturnValue(5_000);
    writeChatRich(A, 1, { html: "<b>d1</b>", plain: "d1" });
    hide();
    expect(stored(1)?.text).toBe("d1");
    expect(sessionStorage.getItem(chatDraftKey(A, 2))).toBeNull();
  });
});
