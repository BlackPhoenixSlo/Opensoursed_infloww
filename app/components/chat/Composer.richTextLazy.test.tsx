import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

import { lazyModule } from "@/lib/lazyModule";

type EditorMod = typeof import("@/components/ui/OfRichTextEditor");

const gate = vi.hoisted(() => ({
  resolve: null as ((m: EditorMod) => void) | null,
  mod: null as ReturnType<typeof lazyModule<EditorMod>> | null,
}));

vi.mock("@/contexts/UserContext", async (orig) => ({
  ...(await orig<typeof import("@/contexts/UserContext")>()),
  useOptionalUser: () => ({ user: { user_id: "owner-A" }, loading: false }),
}));

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

vi.mock("./chatChunks", async (orig) => {
  const actual = await orig<typeof import("./chatChunks")>();
  const deferred = lazyModule<EditorMod>(
    () => new Promise<EditorMod>((res) => { gate.resolve = res; }),
  );
  gate.mod = deferred;
  return { ...actual, richTextEditorMod: deferred };
});

import { resetComposerHarness, routeRelay } from "./composerTestHarness";
import { renderWithProviders } from "@/test-utils";
import { chatDraftKey, writeChatRich } from "@/lib/chatDrafts";

const HTML = '<p><span class="m-editor-fc__blue-1"><strong>Hey</strong></span> babe</p>';

const seeded = () => {
  const c = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  c.setQueryData(["accounts", "owner-A"], { accounts: [{ id: "acc", platform: "onlyfans" }], active_account_id: null });
  return c;
};

const onSend = vi.fn(async (_a: { text: string }): Promise<undefined> => undefined);

beforeEach(() => {
  resetComposerHarness();
  window.sessionStorage.clear();
  routeRelay("/admin/saved-replies", () => ({ list: [] }));
});

afterEach(() => {
  cleanup();
  onSend.mockClear();
});

describe("Composer lazy OfRichTextEditor", () => {
  it("keeps saved formatted draft out of plain textarea before chunk loads, and focuses rich editor on first Aa click", async () => {
    const { Composer } = await import("./Composer");
    window.sessionStorage.setItem(chatDraftKey("acc", 42), "Hey babe");
    writeChatRich("acc", 42, { html: HTML, plain: "Hey babe" });

    const savedView = renderWithProviders(
      <Composer accountId="acc" fanId={42} onSend={onSend} placeholder="Message fan…" />,
      seeded(),
    );
    expect(savedView.container.querySelector("textarea")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveAttribute("aria-busy", "true");
    savedView.unmount();

    window.sessionStorage.clear();
    const plainView = renderWithProviders(
      <Composer accountId="acc" fanId={99} onSend={onSend} placeholder="Message fan…" />,
      seeded(),
    );
    const aaBtn = screen.getByRole("button", { name: "Aa" });
    fireEvent.click(aaBtn);
    await new Promise((r) => setTimeout(r, 10));
    const ta = plainView.container.querySelector("textarea");
    expect(ta).not.toBeNull();
    expect(document.activeElement).toBe(ta);
    fireEvent.change(ta!, { target: { value: "typed while loading" } });
    expect(ta!.value).toBe("typed while loading");

    const realMod = await import("@/components/ui/OfRichTextEditor");
    await act(async () => {
      gate.resolve?.(realMod);
      await Promise.resolve();
    });

    await waitFor(() => {
      const ed = screen.getByRole("textbox", { name: "Message" });
      expect(ed.getAttribute("contenteditable")).toBe("true");
      expect(ed.textContent).toContain("typed while loading");
      expect(document.activeElement).toBe(ed);
    });
  });
});
