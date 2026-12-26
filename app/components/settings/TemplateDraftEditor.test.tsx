import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  };
});
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));

import type { VaultMedia } from "@/lib/relay";
import { MediaThumb } from "@/components/settings/NudgeSlotPools";
import { EMPTY_REPLY, TemplateDraftEditor } from "@/components/settings/TemplateDraftEditor";
import { useSavedReplyEditor } from "@/components/settings/TemplatesTab";
import { RelayError, relay, type SavedReply } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const put = relay.put as unknown as Mock;

const REPLY: SavedReply = {
  id: 7, account_id: "acc-a", title: "Hi", text: "old", price: 5, locked_text: true,
  media: [{ id: 11, type: "photo", files: null }, { id: 12, type: "video", files: null }],
  tagged_users: [99], previews: [12], gif_id: "g1", gif_url: "https://gif/1.gif",
  script_id: "flow", script_step: 2, tags: ["warm"], notes: "  note  ",
} as SavedReply;

function Host({ edit }: { edit?: SavedReply }) {
  const ed = useSavedReplyEditor("acc-a");
  return (
    <>
      <button type="button" onClick={() => (edit ? ed.startEditReply(edit) : ed.startNewReply())}>open</button>
      {ed.draft && (
        <TemplateDraftEditor
          draft={ed.draft} setDraft={ed.setDraft} accountId="acc-a"
          saving={ed.saving} saveErr={ed.saveErr} onSave={ed.save}
        />
      )}
    </>
  );
}

beforeEach(() => {
  window.matchMedia = vi.fn().mockReturnValue({ matches: true }) as unknown as typeof window.matchMedia;
  get.mockImplementation((path: string) =>
    Promise.resolve(path.startsWith("/admin/sensitive-words") ? { words: [] } : { list: [] }));
  post.mockResolvedValue({});
  put.mockResolvedValue({});
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function typeText(v: string) {
  const el = screen.getByPlaceholderText("Enter your message...");
  if (el instanceof HTMLTextAreaElement) {
    fireEvent.change(el, { target: { value: v } });
    return;
  }
  el.textContent = v;
  fireEvent.input(el);
}

describe("TemplateDraftEditor", () => {
  it("renders an existing reply and saves the edited text with today's wire body", async () => {
    renderWithProviders(<Host edit={REPLY} />);
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    expect(screen.getByPlaceholderText("Enter name")).toHaveValue("Hi");
    expect(screen.getByPlaceholderText("Enter your message...")).toHaveTextContent("old");
    expect(screen.getAllByRole("checkbox", { name: "Paid" })).toHaveLength(2);

    typeText("  new text  ");
    fireEvent.click(screen.getByRole("button", { name: "OK" }));

    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put).toHaveBeenCalledWith("/admin/saved-replies/7", {
      title: "Hi",
      text: "new text",
      price: 5,
      locked_text: true,
      media: [{ id: 12, type: "video", files: null }, { id: 11, type: "photo", files: null }],
      tagged_users: [99],
      previews: [12],
      gif_id: "g1",
      gif_url: "https://gif/1.gif",
      script_id: "flow",
      script_step: 2,
      tags: ["warm"],
      notes: "note",
    }, { cellAccountId: "acc-a" });
    expect(post).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByPlaceholderText("Enter name")).toBeNull());
  });

  it("a new reply: OK disabled until name and text, then POSTs the defaults", async () => {
    renderWithProviders(<Host />);
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    expect(screen.getByRole("button", { name: "OK" })).toBeDisabled();

    fireEvent.change(screen.getByPlaceholderText("Enter name"), { target: { value: "Greeting" } });
    typeText("hello");
    fireEvent.click(screen.getByRole("button", { name: "OK" }));

    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post).toHaveBeenCalledWith("/admin/saved-replies?account_id=acc-a", {
      title: "Greeting", text: "hello", price: 0, locked_text: false, media: [], tagged_users: [], previews: [],
      gif_id: null, gif_url: null, script_id: null, script_step: null, tags: [], notes: "",
    });
  });

  it("a failed save shows OF's message from the relay error", async () => {
    post.mockRejectedValue(new RelayError(400, {
      detail: { upstream_body: JSON.stringify({ error: { message: "Text is too long" } }) },
    }, "bad"));
    vi.spyOn(console, "warn").mockImplementation(() => {});
    renderWithProviders(<Host />);
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    fireEvent.change(screen.getByPlaceholderText("Enter name"), { target: { value: "Greeting" } });
    typeText("hello");
    fireEvent.click(screen.getByRole("button", { name: "OK" }));
    expect(await screen.findByText(/Save failed: Text is too long/)).toBeTruthy();
  });

  it("prefers mirror _thumb when files.thumb/squarePreview were stripped in both TemplateDraftEditor and NudgeSlotPools MediaThumb", () => {
    const mirrored = {
      id: 42,
      type: "photo",
      _thumb: "/admin/vault-ai/thumb?account_id=acc-a&media_id=42",
      files: {},
    } as unknown as VaultMedia;
    renderWithProviders(
      <>
        <TemplateDraftEditor
          draft={{ ...EMPTY_REPLY, attached: [mirrored] }}
          setDraft={vi.fn()}
          accountId="acc-a"
          saving={false}
          saveErr={null}
          onSave={vi.fn()}
        />
        <MediaThumb id={42} media={mirrored} accountId="acc-a" />
      </>,
    );
    const imgs = Array.from(document.querySelectorAll("img")).map((el) => el.getAttribute("src"));
    expect(imgs.filter((s) => s === "/admin/vault-ai/thumb?account_id=acc-a&media_id=42")).toHaveLength(2);
  });

  it("falls back to mirrorThumbSrc for reopened saved photos with null files, but not for audio", () => {
    renderWithProviders(
      <Host edit={{ ...REPLY, media: [{ id: 42, type: "photo", files: null }, { id: 43, type: "audio", files: null }] }} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "open" }));
    const imgs = Array.from(document.querySelectorAll("img")).map((el) => el.getAttribute("src"));
    expect(imgs).toContain("/admin/vault-ai/thumb?account_id=acc-a&media_id=42");
    expect(imgs.some((s) => s?.includes("media_id=43"))).toBe(false);
  });
});
