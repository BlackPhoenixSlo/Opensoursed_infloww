import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";
import { PostComposer } from "@/components/compose/PostComposer";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { RelayError } from "@/lib/relay";

const postSpy = vi.fn(async (..._a: unknown[]) => ({}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, post: (...a: unknown[]) => postSpy(...a), get: vi.fn(async () => []) } };
});
vi.mock("@/contexts/ScopeContext", () => {
  const all = { scope: { kind: "all" } };
  return { useScope: () => all };
});
const roster = vi.hoisted(() => {
  const base = () => ["acct1", "acct2", "acct3"].map((id) => ({ id, nickname: id.toUpperCase(), color: "#fff", platform: "onlyfans" }));
  return { base, list: base(), excluded: ["acct3"] };
});
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => roster.list, usePlatformAccounts: () => roster.list, useUngroupedPlatformAccounts: () => roster.list,
  ownerAccountsQuery: (u?: string) => ({ queryKey: ["accounts", u ?? "anon"], queryFn: async () => ({ accounts: roster.list }) }),
}));
vi.mock("@/hooks/useAccountRow", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/hooks/useAccountRow")>();
  const useAccountRow = (id: string | null) => (id ? roster.list.find((a) => a.id === id) ?? null : null);
  return { ...actual, useAccountRow, useAccountCan: (id: string | null, cap: never) => actual.rowCan(useAccountRow(id) as never, cap) };
});
vi.mock("@/hooks/useAllModelsInclude", () => {
  return { useAllModelsInclude: () => ({ isIncluded: (id: string) => !roster.excluded.includes(id), toggle: () => {} }) };
});
vi.mock("@/components/ui/ifConfirm", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/components/ui/ifConfirm")>();
  return { ...mod, ifConfirm: vi.fn(mod.ifConfirm) };
});
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));
vi.mock("@/components/chat/TagCreatorsPicker", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/chat/TagCreatorsPicker")>()),
  TagCreatorsPicker: ({ onChange }: { onChange: (v: { id: number; name: string; username: string; avatar: null }[]) => void }) => (
    <button type="button" onClick={() => onChange([{ id: 9, name: "Co", username: "co", avatar: null }])}>Tag a creator</button>
  ),
}));

afterEach(() => {
  cleanup();
  window.sessionStorage.clear();
  postSpy.mockReset();
  postSpy.mockImplementation(async () => ({}));
  vi.restoreAllMocks();
  roster.list = roster.base();
  roster.excluded = ["acct3"];
});

const TEXT = "What's on your feed today?";
const posted = () => postSpy.mock.calls.map((c) => [(c[2] as { accountId: string }).accountId, c[1]]);

const REASON = "Add text or media";

describe("PostComposer — why Post is disabled, visible without hover", () => {
  it("an empty draft shows the reason; typing clears it", async () => {
    renderWithProviders(<PostComposer open onClose={() => {}} />);
    const btn = screen.getByRole("button", { name: /^Post$/ });
    await waitFor(() => expect(btn).toHaveProperty("disabled", true));
    expect(btn.getAttribute("title")).toBe(REASON);
    const line = screen.getByText(REASON);
    expect(line.className).toContain("text-fg-dim");
    expect(line.className).not.toContain("text-err");

    fireEvent.change(screen.getByPlaceholderText("What's on your feed today?"), { target: { value: "hello" } });
    await waitFor(() => expect(screen.queryByText(REASON)).toBeNull());
    expect(btn).toHaveProperty("disabled", false);
    expect(btn.getAttribute("title")).toBeNull();
    expect(postSpy).not.toHaveBeenCalled();
  });
});

describe("PostComposer — all-models fan-out", () => {
  function allModelsDraft() {
    const onClose = vi.fn();
    const onSuccess = vi.fn();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderWithProviders(<PostComposer open onClose={onClose} onSuccess={onSuccess} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: " hello all " } });
    fireEvent.change(screen.getByPlaceholderText("0 (free)"), { target: { value: "10" } });
    fireEvent.click(screen.getByLabelText(/Post from ALL models/));
    return { onClose, onSuccess, confirmSpy, btn: screen.getByRole("button", { name: /^Post$/ }) };
  }

  it("posts one free text-only body per included model; the excluded one is skipped", async () => {
    const { onClose, onSuccess, confirmSpy, btn } = allModelsDraft();
    expect(screen.queryByPlaceholderText("0 (free)")).toBeNull();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(confirmSpy).toHaveBeenCalledWith("Post from 2 models?");
    const free = { text: "hello all", media_files: [], price: 0, posted_at: null };
    expect(posted()).toEqual([["acct1", free], ["acct2", free]]);
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["includes another Creator", [], []],
    ["swaps one Creator for another", ["acct2"], []],
    ["leaves the list as it was", ["acct3"], ["acct1", "acct2"]],
  ])("another window %s while the confirm is up", async (_name, excluded, want) => {
    let ok!: (v: boolean) => void;
    vi.mocked(ifConfirm).mockImplementationOnce(() => new Promise((r) => { ok = r; }));
    const onClose = vi.fn();
    const view = renderWithProviders(<PostComposer open onClose={onClose} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "hello" } });
    fireEvent.click(screen.getByLabelText(/Post from ALL models/));
    fireEvent.click(screen.getByRole("button", { name: /^Post$/ }));
    await waitFor(() => expect(ifConfirm).toHaveBeenLastCalledWith("Post from 2 models?"));
    roster.excluded = excluded;
    view.rerender(<PostComposer open onClose={onClose} />);
    await act(async () => { ok(true); await new Promise((r) => setTimeout(r, 20)); });
    expect(posted().map((p) => p[0])).toEqual(want);
  });

  it("a partial failure's retry re-posts only the failed model", async () => {
    postSpy.mockImplementation(async (...a: unknown[]) => {
      if ((a[2] as { accountId: string }).accountId === "acct2") throw new Error("HTTP 500");
      return {};
    });
    const { onClose, onSuccess, confirmSpy, btn } = allModelsDraft();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByText("1/2 succeeded")).toBeTruthy());
    expect(posted().map((p) => p[0])).toEqual(["acct1", "acct2"]);
    const firstOp = (postSpy.mock.calls[1][2] as { opId?: string }).opId;
    expect(firstOp).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
    expect(onSuccess).toHaveBeenCalledTimes(1);
    expect(screen.getByPlaceholderText(TEXT).matches(":disabled")).toBe(true);
    expect(screen.getByLabelText(/Post from ALL models/)).toHaveProperty("disabled", true);

    postSpy.mockClear();
    postSpy.mockImplementation(async () => ({}));
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(confirmSpy).toHaveBeenLastCalledWith("Post from 1 model?");
    expect(posted()).toEqual([["acct2", { text: "hello all", media_files: [], price: 0, posted_at: null }]]);
    expect((postSpy.mock.calls[0][2] as { opId?: string }).opId).toBe(firstOp);
    expect(onSuccess).toHaveBeenCalledTimes(2);
  });

  it("BUG: a retry that fails again: the footer counts all rounds (was: the last round's 0/1)", async () => {
    postSpy.mockImplementation(async (...a: unknown[]) => {
      if ((a[2] as { accountId: string }).accountId === "acct2") throw new Error("HTTP 500");
      return {};
    });
    const { onClose, btn } = allModelsDraft();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByText("1/2 succeeded")).toBeTruthy());
    fireEvent.click(btn);
    await waitFor(() => expect(postSpy).toHaveBeenCalledTimes(3));
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    expect(screen.getByText("1/2 succeeded")).toBeTruthy();
    expect(screen.queryByText("0/1 succeeded")).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("BUG: in flight the content is locked and Start over is off (was: editable mid-round)", async () => {
    let release = () => {};
    const gate = new Promise<void>((r) => { release = r; });
    let round = 1;
    postSpy.mockImplementation(async (...a: unknown[]) => {
      const aid = (a[2] as { accountId: string }).accountId;
      if (round === 1 && aid === "acct2") throw new Error("HTTP 500");
      await gate;
      return {};
    });
    const { onClose, btn } = allModelsDraft();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByText("Posting to 0 / 2…")).toBeTruthy());
    expect(screen.getByPlaceholderText(TEXT).matches(":disabled")).toBe(true);
    expect(screen.getByLabelText(/Post from ALL models/)).toHaveProperty("disabled", true);
    release();
    await waitFor(() => expect(screen.getByText("1/2 succeeded")).toBeTruthy());

    round = 2;
    let release2 = () => {};
    const gate2 = new Promise<void>((r) => { release2 = r; });
    postSpy.mockImplementation(async () => { await gate2; return {}; });
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByText("Posting to 0 / 1…")).toBeTruthy());
    const startOver = screen.getByRole("button", { name: "Start over" });
    expect(startOver).toHaveProperty("disabled", true);
    fireEvent.click(startOver);
    expect(screen.getByText(/^Fan-out results/)).toBeTruthy();
    release2();
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it("Start over drops the results and unlocks the form; the next Post goes to every model", async () => {
    postSpy.mockImplementation(async (...a: unknown[]) => {
      if ((a[2] as { accountId: string }).accountId === "acct2") throw new Error("HTTP 500");
      return {};
    });
    const { confirmSpy, btn } = allModelsDraft();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByRole("button", { name: "Start over" })).toBeTruthy());
    fireEvent.click(screen.getByRole("button", { name: "Start over" }));
    expect(screen.queryByText(/^Fan-out results/)).toBeNull();
    const ta = screen.getByPlaceholderText(TEXT);
    expect(ta.matches(":disabled")).toBe(false);
    fireEvent.change(ta, { target: { value: "edited" } });
    fireEvent.click(btn);
    expect(confirmSpy).toHaveBeenLastCalledWith("Post from 2 models?");
  });
});

describe("PostComposer — once touched, Escape stays off until it closes (a reverted edit too); × and Cancel always close", () => {
  const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  it.each([["×", "Close"], ["Cancel", "Cancel"]])("typed then cleared: Escape still does nothing (declared), %s closes", (_n, button) => {
    const onClose = vi.fn();
    renderWithProviders(<PostComposer open onClose={onClose} />);
    for (const value of ["hello", ""]) fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value } });
    escape();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: button }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("PostComposer — Escape never drops a typed draft", () => {
  const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  it("clean: Escape closes", () => {
    const onClose = vi.fn();
    renderWithProviders(<PostComposer open onClose={onClose} />);
    escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  it("dirty: Escape does nothing", () => {
    const onClose = vi.fn();
    renderWithProviders(<PostComposer open onClose={onClose} />);
    fireEvent.change(screen.getByPlaceholderText("What's on your feed today?"), { target: { value: "hello" } });
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
  it("only a tagged creator: Escape does nothing", () => {
    const onClose = vi.fn();
    renderWithProviders(<PostComposer open onClose={onClose} />);
    fireEvent.click(screen.getByRole("button", { name: "Tag a creator" }));
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("PostComposer — a Creator that can't post holds Post with the reason", () => {
  const FV = "Not yet checked on Fanvue";
  const on = (platforms: Record<string, string>) => {
    roster.list = roster.base().map((a) => ({ ...a, platform: platforms[a.id] ?? a.platform }));
  };

  it.each([
    ["fanvue", FV],
    ["fansly", null],
    ["onlyfans", null],
  ])("single %s Creator → %j", async (platform, want) => {
    on({ acct1: platform, acct2: platform, acct3: platform });
    renderWithProviders(<PostComposer open onClose={() => {}} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "hello" } });
    const btn = screen.getByRole("button", { name: /^Post$/ });
    await waitFor(() => expect(btn.getAttribute("title")).toBe(want));
    expect(btn).toHaveProperty("disabled", want !== null);
    fireEvent.click(btn);
    if (want) expect(postSpy).not.toHaveBeenCalled();
  });

  it("all models, every included Creator on Fanvue: Post greys with the reason and sends nothing", async () => {
    on({ acct1: "fanvue", acct2: "fanvue" });
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderWithProviders(<PostComposer open onClose={() => {}} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "hello" } });
    fireEvent.click(screen.getByLabelText(/Post from ALL models/));
    const btn = screen.getByRole("button", { name: /^Post$/ });
    await waitFor(() => expect(btn.getAttribute("title")).toBe(FV));
    expect(btn).toHaveProperty("disabled", true);
    fireEvent.click(btn);
    expect(confirmSpy).not.toHaveBeenCalled();
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("all models, one Fanvue Creator among them: it's skipped, the rest post", async () => {
    on({ acct1: "fanvue", acct2: "fansly" });
    const onClose = vi.fn();
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderWithProviders(<PostComposer open onClose={onClose} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "hello" } });
    fireEvent.click(screen.getByLabelText(/Post from ALL models/));
    const btn = screen.getByRole("button", { name: /^Post$/ });
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(confirmSpy).toHaveBeenCalledWith("Post from 1 model?");
    expect(posted().map((p) => p[0])).toEqual(["acct2"]);
  });

  it("reuses the persisted opId across remount and renders structured uncertain guidance instead of raw JSON", async () => {
    const uncertainErr = new RelayError(
      502,
      { detail: { upstream_status: 500, upstream_body: "internal", op_state: "uncertain", op_id: "x" } },
      '{"upstream_status":500,"op_state":"uncertain"}',
    );
    postSpy.mockRejectedValueOnce(uncertainErr);
    renderWithProviders(<PostComposer open onClose={() => {}} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "same draft" } });
    fireEvent.click(screen.getByRole("button", { name: /^Post$/ }));
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("May have posted — check Unconfirmed Sends before posting again"));
    const firstOp = (postSpy.mock.calls[0][2] as { opId?: string }).opId;
    expect(firstOp).toBeTruthy();

    cleanup();
    postSpy.mockResolvedValueOnce({ id: 99 });
    const onClose = vi.fn();
    renderWithProviders(<PostComposer open onClose={onClose} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "same draft" } });
    fireEvent.click(screen.getByRole("button", { name: /^Post$/ }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect((postSpy.mock.calls[1][2] as { opId?: string }).opId).toBe(firstOp);
  });

  it("retains creator opIds across reload after partial all-models fan-out so A is not double-posted", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    postSpy.mockResolvedValueOnce({ id: 1 }).mockRejectedValueOnce(new Error("acct2 down"));
    renderWithProviders(<PostComposer open onClose={() => {}} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "broadcast" } });
    fireEvent.click(screen.getByLabelText(/Post from ALL models/));
    fireEvent.click(screen.getByRole("button", { name: /^Post$/ }));
    await waitFor(() => expect(postSpy).toHaveBeenCalledTimes(2));
    const opA1 = (postSpy.mock.calls[0][2] as { opId?: string }).opId;
    const opB1 = (postSpy.mock.calls[1][2] as { opId?: string }).opId;

    cleanup();
    postSpy.mockResolvedValueOnce({ id: 1 }).mockResolvedValueOnce({ id: 2 });
    const onClose = vi.fn();
    renderWithProviders(<PostComposer open onClose={onClose} />);
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "broadcast" } });
    fireEvent.click(screen.getByLabelText(/Post from ALL models/));
    fireEvent.click(screen.getByRole("button", { name: /^Post$/ }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect((postSpy.mock.calls[2][2] as { opId?: string }).opId).toBe(opA1);
    expect((postSpy.mock.calls[3][2] as { opId?: string }).opId).toBe(opB1);
    confirmSpy.mockRestore();
  });
});

describe("PostComposer — opened for one Creator", () => {
  it("posts as the given Creator, not the first one, and refreshes that wall's latest posts", async () => {
    const onClose = vi.fn();
    const { queryClient } = renderWithProviders(<PostComposer open onClose={onClose} defaultAccountId="acct2" />);
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    expect(screen.getByLabelText("Post as")).toHaveProperty("value", "acct2");
    fireEvent.change(screen.getByPlaceholderText(TEXT), { target: { value: "hello" } });
    const btn = screen.getByRole("button", { name: /^Post$/ });
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(posted().map((p) => p[0])).toEqual(["acct2"]);
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["my-posts"] });
  });
});
