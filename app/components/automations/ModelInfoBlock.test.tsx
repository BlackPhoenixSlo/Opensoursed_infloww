import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } };
});

import { ModelInfoBlock } from "@/components/automations/ModelInfoBlock";
import { confirmModalMod } from "@/components/shell/shellChunks";
import { IfConfirmHost } from "@/components/ui/ifConfirm";
import { relay } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const ACC = "8000186";
const TEMPLATE = "Name: \nAge: \nFrom: \nPersonality: \nLikes: \nWon't do (hard limits): ";
const DRAFTED = "Name: Kay\nAge: 19\nFrom: Austin, TX\nLooks: blonde, freckles\nPersonality: \nLikes: \nWon't do (hard limits): ";
const BUTTON = "Make persona from the Creator's images";
const relayGet = relay.get as unknown as Mock;
const relayPut = relay.put as unknown as Mock;
const relayPost = relay.post as unknown as Mock;

const resp = (over: Record<string, unknown> = {}) => ({
  text: DRAFTED, age: 19, city: "Austin, TX", name: "Kay", images_used: 3, images_described: 0,
  need_describe: false, notes: [], ...over,
});

beforeAll(async () => { await confirmModalMod.preload(); });
beforeEach(() => {
  relayGet.mockReset();
  relayGet.mockResolvedValue({ account_id: ACC, config: { persona: "Wren.", model_notes: null }, model_notes_template: TEMPLATE });
  relayPut.mockReset();
  relayPost.mockReset();
});
afterEach(() => cleanup());

const box = async () => (await screen.findByRole("textbox", { name: "Model info" })) as HTMLTextAreaElement;

describe("ModelInfoBlock › Make persona from the Creator's images", () => {
  it("has no button without the prop (Get to know fans, Auto-reply)", async () => {
    renderWithProviders(<ModelInfoBlock accountId={ACC} />, makeTestQueryClient());
    expect((await box()).value).toBe(TEMPLATE);
    expect(screen.queryByRole("button", { name: BUTTON })).toBeNull();
  });

  it("with the prop: one click POSTs the unsaved text and fills the box without saving", async () => {
    relayPost.mockResolvedValue(resp());
    renderWithProviders(<ModelInfoBlock accountId={ACC} draftFromImages />, makeTestQueryClient());
    await box();
    const btn = screen.getByRole("button", { name: BUTTON });
    fireEvent.click(btn);
    fireEvent.click(btn);
    await waitFor(async () => expect((await box()).value).toBe(DRAFTED));
    expect(relayPost).toHaveBeenCalledTimes(1);
    expect(relayPost.mock.calls[0]).toEqual(["/admin/full-ai/persona/draft", { account_id: ACC, current_text: TEMPLATE },
      { accountId: ACC }]);
    expect(relayPut).not.toHaveBeenCalled();
  });

  it("Escape on the replace question puts focus back on the Make persona button", async () => {
    relayGet.mockResolvedValue({ account_id: ACC, config: { persona: "Wren.", model_notes: DRAFTED }, model_notes_template: TEMPLATE });
    renderWithProviders(<><IfConfirmHost /><ModelInfoBlock accountId={ACC} draftFromImages /></>, makeTestQueryClient());
    await box();
    const btn = screen.getByRole("button", { name: BUTTON });
    btn.focus();
    fireEvent.click(btn);
    const ask = await screen.findByRole("dialog");
    fireEvent.keyDown(ask, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(btn));
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("a failed draft keeps the text and shows why", async () => {
    relayPost.mockRejectedValue(new Error("The AI provider failed. Try again."));
    renderWithProviders(<ModelInfoBlock accountId={ACC} draftFromImages />, makeTestQueryClient());
    await box();
    fireEvent.click(screen.getByRole("button", { name: BUTTON }));
    expect(await screen.findByText("The AI provider failed. Try again.")).toBeTruthy();
    expect((await box()).value).toBe(TEMPLATE);
  });

  it("need_describe keeps the text and says what to run", async () => {
    relayPost.mockResolvedValue(resp({ text: "", need_describe: true, images_used: 0 }));
    renderWithProviders(<ModelInfoBlock accountId={ACC} draftFromImages />, makeTestQueryClient());
    await box();
    fireEvent.click(screen.getByRole("button", { name: BUTTON }));
    expect(await screen.findByText("No described images yet. Run Prepare content or the vault describe first.")).toBeTruthy();
    expect((await box()).value).toBe(TEMPLATE);
  });

  it("need_describe offers the vault describe; a good draft does not", async () => {
    const cfg = { account_id: ACC, config: { persona: "Wren.", model_notes: null }, model_notes_template: TEMPLATE };
    relayGet.mockImplementation(async (path: string) =>
      path.startsWith("/admin/vault-ai/describe-all/plan?") ? { total: 40, undescribed: 40, restage: 40 }
        : path.startsWith("/admin/vault-ai/describe-all/status?") ? { running: false, progress: null } : cfg);
    relayPost.mockResolvedValue(resp());
    renderWithProviders(<ModelInfoBlock accountId={ACC} draftFromImages />, makeTestQueryClient());
    await box();
    fireEvent.click(screen.getByRole("button", { name: BUTTON }));
    await vi.waitFor(async () => expect((await box()).value).toBe(DRAFTED));
    expect(screen.queryByRole("button", { name: "Describe vault" })).toBeNull();
    relayPost.mockResolvedValue(resp({ text: "", need_describe: true, images_used: 0 }));
    cleanup();
    renderWithProviders(<ModelInfoBlock accountId={ACC} draftFromImages />, makeTestQueryClient());
    await box();
    fireEvent.click(screen.getByRole("button", { name: BUTTON }));
    expect(await screen.findByRole("button", { name: "Describe vault" })).toBeTruthy();
  });
});

describe("ModelInfoBlock › Default fan name", () => {
  it("shows the voice default as placeholder and saves the trimmed name with the rest of the config", async () => {
    relayGet.mockResolvedValue({ account_id: ACC, config: { persona: "Wren.", model_notes: null, default_fan_name: null },
      model_notes_template: TEMPLATE, fan_address_default: "boy" });
    relayPut.mockResolvedValue({});
    renderWithProviders(<ModelInfoBlock accountId={ACC} />, makeTestQueryClient());
    const input = (await screen.findByTestId("default-fan-name")) as HTMLInputElement;
    expect(input.placeholder).toBe("boy");
    fireEvent.change(input, { target: { value: "  handsome " } });
    fireEvent.click(screen.getByRole("button", { name: "Save default fan name" }));
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    expect(relayPut.mock.calls[0][1]).toMatchObject({ account_id: ACC,
      config: { persona: "Wren.", model_notes: null, default_fan_name: "handsome" } });
  });

  it("an emptied field saves null so the voice default comes back", async () => {
    relayGet.mockResolvedValue({ account_id: ACC, config: { persona: "Wren.", default_fan_name: "love" },
      model_notes_template: TEMPLATE, fan_address_default: "babe" });
    relayPut.mockResolvedValue({});
    renderWithProviders(<ModelInfoBlock accountId={ACC} />, makeTestQueryClient());
    const input = (await screen.findByTestId("default-fan-name")) as HTMLInputElement;
    expect(input.value).toBe("love");
    fireEvent.change(input, { target: { value: " " } });
    fireEvent.click(screen.getByRole("button", { name: "Save default fan name" }));
    await waitFor(() => expect(relayPut).toHaveBeenCalledTimes(1));
    expect(relayPut.mock.calls[0][1].config.default_fan_name).toBeNull();
  });
});
