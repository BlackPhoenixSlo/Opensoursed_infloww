import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

const source = vi.hoisted(() => ({
  dismiss: vi.fn(),
  skip: vi.fn(),
  markSent: vi.fn(),
  inserted: vi.fn(),
  stepDraftSent: vi.fn(),
  retry: vi.fn(),
  error: null as string | null,
  calls: [] as Array<[string | null, unknown, string | null]>,
}));
vi.mock("@/lib/plugins.generated.register", () => ({
  PLUGINS: [{
    scriptSource: {
      owns: (id: string | null | undefined) => /^SRC\d+$/.test(id ?? ""),
      searchPrefix: "src",
      label: "source script",
      useSource: (accountId: string | null, fanId: unknown, at: string | null) => {
        source.calls.push([accountId, fanId, at]);
        return {
          scriptId: "SRC1",
          next: { scriptId: "SRC1", step: 1, label: "1", text: "source line one" },
          dismiss: source.dismiss,
          skip: source.skip,
          markSent: source.markSent,
          inserted: source.inserted,
          stepDraftSent: source.stepDraftSent,
          error: source.error,
          retry: source.retry,
        };
      },
      StepAction: ({ replyAt, onDraft }: { replyAt: string | null; onDraft: (t: string) => void }) => (
        <button type="button" data-testid="step-action" onClick={(e) => { e.stopPropagation(); onDraft(`drafted for ${replyAt}`); }}>Draft</button>
      ),
    },
  }],
}));
vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

import { resetComposerHarness, routeRelay } from "./composerTestHarness";
import type { SavedReply } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";

const row = (id: number, text: string, script_id: string | null, script_step: number | null): SavedReply => ({
  id, account_id: "acc", title: null, text, price: 0, locked_text: false, media: [], script_id, script_step,
});
const onSend = vi.fn(async (_a: { text: string }): Promise<undefined> => undefined);
beforeEach(() => {
  resetComposerHarness();
  window.sessionStorage.clear();
  window.localStorage.clear();
  source.calls.length = 0;
  source.error = null;
  routeRelay("/admin/saved-replies", () => ({ list: [
    row(1, "promo one", "Promo", 1), row(2, "source line one", "SRC1", 1), row(3, "other source line", "SRC2", 1),
  ] }));
});
afterEach(() => { cleanup(); onSend.mockClear(); source.dismiss.mockClear(); source.skip.mockClear(); source.markSent.mockClear(); source.inserted.mockClear(); source.stepDraftSent.mockClear(); source.retry.mockClear(); });

async function mount() {
  const { Composer } = await import("./Composer");
  renderWithProviders(<Composer accountId="acc" fanId={7} fanSpokeLastAt="2026-10-20T10:05:00Z" onSend={onSend}
    placeholder="Message fan…" />);
}
const bubble = () => screen.queryByTitle("Tap to load this step into the composer");
const ta = () => screen.getByPlaceholderText("Message fan…") as HTMLTextAreaElement;

describe("the Composer's script source slot", () => {
  it("offers the source's step, read for the fan's last message, with its action beside it", async () => {
    await mount();
    await waitFor(() => expect(bubble()?.textContent).toContain("source line one"));
    expect(source.calls.at(-1)).toEqual(["acc", 7, "2026-10-20T10:05:00Z"]);
    fireEvent.click(screen.getByTestId("step-action"));
    await waitFor(() => expect(ta().value).toBe("drafted for 2026-10-20T10:05:00Z"));
    expect(onSend).not.toHaveBeenCalled();
  });

  it("✕ goes to the source; a send of its step tells it", async () => {
    await mount();
    await waitFor(() => expect(bubble()).not.toBeNull());
    fireEvent.click(screen.getByTitle("End script — stop suggesting next steps"));
    expect(source.dismiss).toHaveBeenCalledTimes(1);
    fireEvent.click(bubble()!);
    await waitFor(() => expect(ta().value).toBe("source line one"));
    await act(async () => { fireEvent.keyDown(ta(), { key: "Enter" }); });
    await waitFor(() => expect(source.markSent).toHaveBeenCalledWith("SRC1", 1));
    expect(window.localStorage.getItem("chatterly:scriptCursor:acc:7")).toBeNull();
    expect(onSend).toHaveBeenCalledWith({ text: "source line one", script: { scriptId: "SRC1", scriptStep: 1 }, clickedAt: expect.any(Number) });
  });

  it("tapping the source's step tells it; a load error shows its reason and a Retry", async () => {
    await mount();
    await waitFor(() => expect(bubble()).not.toBeNull());
    expect(screen.queryByTestId("script-source-error")).toBeNull();
    fireEvent.click(bubble()!);
    expect(source.inserted).toHaveBeenCalledTimes(1);
    cleanup();
    source.error = "HTTP 502";
    await mount();
    expect((await screen.findByTestId("script-source-error")).textContent).toContain("Couldn't load the source script: HTTP 502");
    fireEvent.click(screen.getByTestId("script-source-retry"));
    expect(source.retry).toHaveBeenCalledTimes(1);
  });

  it("a send of the step action's draft tells the source once, edits allowed; a cleared draft does not", async () => {
    await mount();
    await waitFor(() => expect(bubble()).not.toBeNull());
    fireEvent.click(screen.getByTestId("step-action"));
    await waitFor(() => expect(ta().value).toBe("drafted for 2026-10-20T10:05:00Z"));
    fireEvent.change(ta(), { target: { value: "drafted, edited" } });
    await act(async () => { fireEvent.keyDown(ta(), { key: "Enter" }); });
    await waitFor(() => expect(source.stepDraftSent).toHaveBeenCalledTimes(1));
    expect(source.markSent).not.toHaveBeenCalled();
    expect(onSend).toHaveBeenCalledWith(expect.objectContaining({ text: "drafted, edited" }));

    fireEvent.click(screen.getByTestId("step-action"));
    await waitFor(() => expect(ta().value).toBe("drafted for 2026-10-20T10:05:00Z"));
    fireEvent.change(ta(), { target: { value: "" } });
    fireEvent.change(ta(), { target: { value: "my own words" } });
    await act(async () => { fireEvent.keyDown(ta(), { key: "Enter" }); });
    await waitFor(() => expect(onSend).toHaveBeenCalledTimes(2));
    await new Promise((r) => setTimeout(r, 0));
    expect(source.stepDraftSent).toHaveBeenCalledTimes(1);
  });

  it("Skip goes to the source with the shown step and is disabled after loading", async () => {
    await mount();
    await waitFor(() => expect(bubble()).not.toBeNull());
    fireEvent.click(screen.getByTestId("script-skip"));
    expect(source.skip).toHaveBeenCalledWith("SRC1", 1);
    expect(ta().value).toBe("");
    fireEvent.click(bubble()!);
    await waitFor(() => expect(ta().value).toBe("source line one"));
    expect((screen.getByTestId("script-skip") as HTMLButtonElement).disabled).toBe(true);
    await act(async () => { fireEvent.keyDown(ta(), { key: "Enter" }); });
    await waitFor(() => expect(onSend).toHaveBeenCalled());
    expect(source.markSent).toHaveBeenCalledWith("SRC1", 1);
  });

  it("the Scripts picker opens on the current source script under its label and hides the others", async () => {
    await mount();
    fireEvent.click(screen.getByTitle("Insert saved template"));
    await screen.findByText("SRC1 · source script");
    expect(screen.getByRole("tab", { name: "Sequence" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByText("other source line")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Tag" }));
    expect(screen.getByText("promo one")).toBeTruthy();
    expect(screen.queryByText("other source line")).toBeNull();
  });
});
