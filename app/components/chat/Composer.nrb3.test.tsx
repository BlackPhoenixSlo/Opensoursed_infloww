import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import React, { Profiler, memo, type ComponentType, type ProfilerOnRenderCallback } from "react";

const counts = vi.hoisted(() => ({
  renders: new Map<string, number>(),
  commits: new Map<string, number>(),
  reset() {
    this.renders.clear();
    this.commits.clear();
  },
  get(id: string) {
    return this.renders.get(id) ?? 0;
  },
  bump(id: string) {
    this.renders.set(id, (this.renders.get(id) ?? 0) + 1);
  },
  commit(id: string) {
    this.commits.set(id, (this.commits.get(id) ?? 0) + 1);
  },
}));

const onProfile: ProfilerOnRenderCallback = (id) => counts.commit(id);

function profileComp<P extends object>(id: string, Comp: ComponentType<P>): ComponentType<P> {
  const anyComp = Comp as unknown as {
    $$typeof?: symbol;
    type?: ComponentType<P>;
    compare?: ((a: P, b: P) => boolean) | null;
  };
  if (anyComp.$$typeof === Symbol.for("react.memo") && typeof anyComp.type === "function") {
    const Inner = anyComp.type as (props: P) => React.ReactNode;
    const Counted = (props: P) => {
      counts.bump(id);
      return Inner(props);
    };
    const Profiled = (props: P) => (
      <Profiler id={id} onRender={onProfile}>
        <Counted {...props} />
      </Profiler>
    );
    return memo(Profiled, anyComp.compare ?? undefined) as unknown as ComponentType<P>;
  }
  const Fn = Comp as (props: P) => React.ReactNode;
  const Counted = (props: P) => {
    counts.bump(id);
    return Fn(props);
  };
  return function Profiled(props: P) {
    return (
      <Profiler id={id} onRender={onProfile}>
        <Counted {...props} />
      </Profiler>
    );
  };
}

vi.mock("@/lib/relay", async (orig) =>
  (await import("./composerTestHarness")).mockRelayModule(await orig()));
vi.mock("./VaultPicker", async () =>
  (await import("./composerTestHarness")).vaultPickerStubModule);

vi.mock("./Composer", async (orig) => {
  const actual = await orig<typeof import("./Composer")>();
  return { ...actual, Composer: profileComp("Composer", actual.Composer) };
});
vi.mock("./ComposerInput", async (orig) => {
  const actual = await orig<typeof import("./ComposerInput")>();
  return { ...actual, ComposerInput: profileComp("ComposerInput", actual.ComposerInput) };
});
vi.mock("./ComposerToolbar", async (orig) => {
  const actual = await orig<typeof import("./ComposerToolbar")>();
  return {
    ...actual,
    ComposerButtonRow: profileComp("ComposerButtonRow", actual.ComposerButtonRow),
    ComposerToolbar: profileComp("ComposerToolbar", actual.ComposerToolbar),
  };
});
vi.mock("./ComposerPpvSection", async (orig) => {
  const actual = await orig<typeof import("./ComposerPpvSection")>();
  return { ...actual, ComposerPpvSection: profileComp("ComposerPpvSection", actual.ComposerPpvSection) };
});
vi.mock("./OutboundTranslation", async (orig) => {
  const actual = await orig<typeof import("./OutboundTranslation")>();
  return { ...actual, OutboundTranslationStrip: profileComp("OutboundTranslationStrip", actual.OutboundTranslationStrip) };
});
vi.mock("./TimedMessagePopover", async (orig) => {
  const actual = await orig<typeof import("./TimedMessagePopover")>();
  return { ...actual, TimedReminderNotice: profileComp("TimedReminderNotice", actual.TimedReminderNotice) };
});
vi.mock("./TagCreatorsPicker", async (orig) => {
  const actual = await orig<typeof import("./TagCreatorsPicker")>();
  return { ...actual, TaggedCreatorChips: profileComp("TaggedCreatorChips", actual.TaggedCreatorChips) };
});

import { fanLanguageKey } from "@/lib/fanLanguage";
import { templatePickerMod, vaultPickerMod } from "./chatChunks";
import { ppvSectionMod } from "./chatSurfaceChunks";
import { scriptsPopoverMod } from "./scriptsPopoverChunk";
import { HARNESS_FAN, relayPost, renderComposer, resetComposerHarness, routeRelay, translationReadyClient } from "./composerTestHarness";

const textbox = () => screen.getByPlaceholderText('Press "/" + keyword to quickly search scripts') as HTMLTextAreaElement;

beforeAll(async () => {
  await Promise.all([
    vaultPickerMod.preload(),
    templatePickerMod.preload(),
    scriptsPopoverMod.preload(),
    ppvSectionMod.preload(),
  ]);
});

beforeEach(() => {
  resetComposerHarness();
  counts.reset();
  vi.stubGlobal("CSS", { supports: (p: string, v: string) => p === "field-sizing" && v === "content" });
  routeRelay("/admin/saved-replies/sequences", () => ({ list: [] }));
  routeRelay("/admin/saved-replies/stats", () => ({ stats: [] }));
  routeRelay("/admin/saved-replies", () => ({
    list: [{ id: 1, account_id: "acct-1", title: "Hi", text: "Hello there", price: 0, locked_text: false, media: [], script_id: null, script_step: null }],
  }));
  relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(
    path === "/admin/translate"
      ? { results: (body as { texts: string[] }).texts.map((t) => ({ text: `[es] ${t}`, lang: "en" })) }
      : {},
  ));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("NRB3 guard: Composer keystroke and picker render isolation", () => {
  it("steady-state keystrokes with OutboundTranslation open render Composer 0 times", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", HARNESS_FAN), "es");
    const user = userEvent.setup();
    await renderComposer({}, translationReadyClient());
    await screen.findByRole("region", { name: "Translate my message" });
    await user.type(textbox(), "h");
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    counts.reset();
    await user.type(textbox(), "ello");
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    expect(textbox().value).toBe("hello");
    expect(counts.get("ComposerInput")).toBe(4);
    expect(counts.get("Composer")).toBe(0);
    expect(counts.get("ComposerButtonRow")).toBe(0);
    expect(counts.get("ComposerToolbar")).toBe(0);
    expect(counts.get("OutboundTranslationStrip")).toBe(0);
  });

  it("slash-command typing after '/' renders Composer and sibling rows 0 times", async () => {
    const user = userEvent.setup();
    await renderComposer({});
    await user.type(textbox(), "/");
    await screen.findByRole("dialog", { name: "Scripts" });
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    counts.reset();
    await user.type(textbox(), "hel");
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    expect(textbox().value).toBe("/hel");
    expect(counts.get("ComposerInput")).toBe(3);
    expect(counts.get("Composer")).toBe(0);
    expect(counts.get("ComposerButtonRow")).toBe(0);
    expect(counts.get("OutboundTranslationStrip")).toBe(0);
    expect(counts.get("TimedReminderNotice")).toBe(0);
    expect(counts.get("TaggedCreatorChips")).toBe(0);
  });

  it("opening and closing VaultPicker renders Composer and sibling notices 0 times", async () => {
    const user = userEvent.setup();
    await renderComposer({});
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    counts.reset();
    await user.click(screen.getByRole("button", { name: "Vault" }));
    await screen.findByRole("dialog", { name: "Vault picker stub" });
    expect(counts.get("Composer")).toBe(0);
    expect(counts.get("OutboundTranslationStrip")).toBe(0);
    expect(counts.get("TimedReminderNotice")).toBe(0);
    expect(counts.get("TaggedCreatorChips")).toBe(0);

    await user.click(screen.getByRole("button", { name: "Confirm fixture media" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Vault picker stub" })).toBeNull());
  });

  it("typing while PPV is open does not re-render ComposerPpvSection or sibling notices", async () => {
    const user = userEvent.setup();
    await renderComposer({});
    await user.click(screen.getByRole("button", { name: "PPV" }));
    await screen.findByLabelText(/price/i);
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    counts.reset();
    await user.type(textbox(), "hi");
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });

    expect(counts.get("ComposerInput")).toBe(2);
    expect(counts.get("ComposerPpvSection")).toBe(0);
    expect(counts.get("OutboundTranslationStrip")).toBe(0);
    expect(counts.get("TimedReminderNotice")).toBe(0);
    expect(counts.get("TaggedCreatorChips")).toBe(0);
  });

  it("warns on a sensitive word that only the cached translation holds, after leaving and reopening the chat", async () => {
    localStorage.setItem(fanLanguageKey("acct-1", HARNESS_FAN), "es");
    routeRelay("/admin/sensitive-words", () => ({ words: ["prohibido"] }));
    relayPost.mockImplementation((path: string, body?: unknown) => Promise.resolve(
      path === "/admin/translate"
        ? { results: (body as { texts: string[] }).texts.map(() => ({ text: "esto es prohibido", lang: "en" })) }
        : {},
    ));
    const user = userEvent.setup();
    const qc = translationReadyClient();
    const first = await renderComposer({}, qc);
    await screen.findByRole("region", { name: "Translate my message" });
    await user.type(textbox(), "hello");
    await screen.findByText("esto es prohibido", {}, { timeout: 4000 });
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("prohibido"));
    first.unmount();

    await renderComposer({}, qc);
    await screen.findByText("esto es prohibido");
    expect(textbox().value).toBe("hello");
    await act(async () => { await new Promise((r) => setTimeout(r, 400)); });
    expect(screen.queryByRole("alert")?.textContent ?? "NO WARNING").toContain("prohibido");
  });
});
