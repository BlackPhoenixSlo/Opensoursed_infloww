import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: { ...mod.relay, get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn(), uploadFile: vi.fn() },
  };
});
vi.mock("@/components/automations/automationPage", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/components/automations/automationPage")>()),
  useAutomationCreator: () => ({ accountId: ACC, picker: null, loading: false }),
}));
const who = vi.hoisted(() => ({ chatter: false }));
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/contexts/ChatterContext")>()),
  useOptionalChatter: () => (who.chatter ? { chatter: { id: 1 } } : null),
}));

import GetToKnowFansPage from "@/components/automations/GetToKnowFansPage";
import { MEDIA_PLACEHOLDER } from "@/lib/mediaUrl";
import { relay, RelayError } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const ACC = "8000186";
const TEMPLATE = "Name: \nAge: \nFrom: ";
const relayGet = relay.get as unknown as Mock;
const relayPut = relay.put as unknown as Mock;
const relayPatch = relay.patch as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const KIND = "welcome_chatter_for_info";
const RULE = { id: 7, account_id: ACC, name: "Get to know fans", kind: KIND, is_enabled: true, every_seconds: 300,
  trigger: null, payload: {}, quiet_hours: null, created_at: null, last_run: null, next_due_at: null,
  has_pending_job: false };
const STYLE_ON = { [KIND]: true, [`typos_${KIND}`]: true, [`nonnative_${KIND}`]: true, [`nonnative_spacing_${KIND}`]: true };

const TUNING_KNOB = { key: "tuning", type: "json", hint: "",
  default: { max_turns: 30, reply_temperature: 0.85, reply_max_chars: 600, history_tail: 20,
    questions: [{ key: "name", on: true, wording: ["ask name"] }, { key: "job", on: true, wording: ["ask job"] }],
    style_variants: ["s1"], breather_variants: ["b1"], pace_on: true, read_wpm: 200,
    think_s: { simple: [0.2, 1], standard: [1, 3], complex: [3, 10], sensitive: [10, 30] },
    rate_pic: true, rate_after_exchanges: 2, rate_discount_pct: 60, rate_ask_line: "send a pic",
    rate_discount_caption: "{pct}% off", rate_unclear_line: "clearer pls", bot_opener_pct: 50, gif_ladder: [0.7, 0.8, 0.9], gif_only_pct: 5, bot_opener_lines: ["im a bot", "rate it"], bot_rated_lines: ["rated already", "face too"], welcome_line: "hey bb",
    early_close: true, early_close_lead: 2, early_tease_turns: 1,
  haggle_tease_pct: 50, haggle_nudge_on: true, haggle_max_nudges: 2, rate_nopic_asks: 2, rate_nopic_wait_min: 120, bot_max_fan_messages: 30, rate_nopic_caption: "{pct}% off anyway", rate_reask_line: "send it",
    sell_on: true, sell_min: 2, sell_max: 7, sell_pct: 100, personal_caption_on: true, personal_ask_on: true, rate_discount_headline: "{pct}% OFF", rich_rate_on: true, react_first_on: true, second_discount_when: "any" },
  limits: { max_turns: [1, 60], reply_temperature: [0, 1.5], reply_max_chars: [100, 1000], history_tail: [1, 40],
    read_wpm: [60, 1000], rate_after_exchanges: [1, 10], rate_discount_pct: [10, 90], bot_opener_pct: [0, 100], gif_only_pct: [0, 100], early_close_lead: [1, 9], early_tease_turns: [0, 3], haggle_tease_pct: [0, 100], haggle_max_nudges: [1, 5], rate_nopic_asks: [0, 5], rate_nopic_wait_min: [15, 1440], bot_max_fan_messages: [0, 100], sell_min: [1, 10], sell_max: [1, 10], sell_pct: [0, 100], variants_max: 8, text_max: 300, think_max: 60, ladder_max: 5, kinds: ["simple", "standard", "complex", "sensitive"] } };
const RULES_GRAPH = { mode: "welcome", versions: {}, edges: [],
  nodes: [{ id: "goal", title: "Pick the goal", group: "reply", summary: "", blocks: [],
    flags: [{ key: "questions", label: "Questions", default: null }] }] };

const serve = (modelNotes: string | null, withRule = false, tuning = false) =>
  relayGet.mockImplementation(async (path: string) => {
    if (path.startsWith("/admin/account-config")) {
      return { account_id: ACC, config: { persona: "Ella.", model_notes: modelNotes }, model_notes_template: TEMPLATE };
    }
    if (path.startsWith("/admin/automation-rules")) return { rules: withRule ? [RULE] : [] };
    if (path.startsWith("/admin/automation-kinds")) {
      return { kinds: [{ kind: KIND, label: "Get to know fans", recurring: true, summary: "", cadence_default_s: 60,
        knobs: [{ key: "max_fan_messages", type: "int", min: 3, max: 100, default: 10 }, ...(tuning ? [TUNING_KNOB] : [])] }] };
    }
    if (path.startsWith("/admin/welcome-chatter/rules")) return RULES_GRAPH;
    if (path.startsWith("/admin/style-config")) return { account_id: ACC, config: STYLE_ON, defaults: STYLE_ON };
    return {};
  });

beforeEach(() => {
  who.chatter = false;
  relayGet.mockReset();
  relayPut.mockReset();
  relayPut.mockResolvedValue({ account_id: ACC, config: {} });
  relayPatch.mockReset();
  relayPatch.mockResolvedValue(RULE);
  relayPost.mockReset();
  relayPost.mockResolvedValue({ ...RULE, is_enabled: false });
});
afterEach(() => cleanup());

describe("Welcome chat", () => {
  it("shows the switch in the page header and prefills the template while there is no note", async () => {
    serve(null);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    const sw = await screen.findByRole("switch", { name: "Welcome chat" });
    expect(sw.closest("header")).toBe(screen.getByRole("banner"));
    await waitFor(() => expect(within(screen.getByRole("banner")).getByText("Off")).toBeTruthy());
    const box = (await screen.findByRole("textbox", { name: "Model info" })) as HTMLTextAreaElement;
    expect(box.value).toBe(TEMPLATE);

    fireEvent.change(box, { target: { value: "Name: Mia\nAge: \nFrom: " } });
    fireEvent.click(screen.getByRole("button", { name: "Save model info" }));
    await waitFor(() => expect(relayPut).toHaveBeenCalled());
    expect(relayPut.mock.calls[0]).toEqual(["/admin/account-config", {
      account_id: ACC, config: { persona: "Ella.", model_notes: "Name: Mia\nAge: \nFrom: " },
    }, { cellAccountId: "8000186" }]);
  });

  it("the rule form's Save is the one row after its card (the slop scenario's locator), never Model info's", async () => {
    serve("Name: Mia");
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    await screen.findByRole("spinbutton", { name: "Message cutoff" });
    await screen.findByRole("textbox", { name: "Model info" });
    const hits = document.evaluate("//section[h2[normalize-space()='When the chat ends']]/following-sibling::div[button][1]/button",
      document, null, XPathResult.ORDERED_NODE_SNAPSHOT_TYPE, null);
    expect(hits.snapshotLength).toBe(1);
    expect(hits.snapshotItem(0)!.textContent).toBe("Save");
  });

  it("shows the settings with no rule and the switch off; Save creates the rule OFF", async () => {
    serve("Name: Mia");
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    const cutoff = (await screen.findByRole("spinbutton", { name: "Message cutoff" })) as HTMLInputElement;
    expect(screen.getByRole("switch", { name: "Welcome chat" })).not.toBeChecked();
    expect(cutoff.value).toBe("10");
    expect(screen.queryByText(/Turn it on above/)).toBeNull();

    fireEvent.change(cutoff, { target: { value: "9" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPost).toHaveBeenCalledTimes(1));
    const [path, body] = relayPost.mock.calls[0];
    expect(path).toBe("/admin/automation-rules");
    expect(body).toMatchObject({ account_id: ACC, kind: KIND, is_enabled: false, every_seconds: 60,
      payload: { max_fan_messages: 9, closing_all_folders: true, closing_ppv_price_cents: 1000 } });
    expect(screen.getByRole("switch", { name: "All folders" })).toBeChecked();
    expect(relayPatch).not.toHaveBeenCalled();
  });

  it("Model info offers the draft from images to the owner, not to a chatter", async () => {
    serve(null);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    expect(await screen.findByRole("button", { name: "Make persona from the Creator's images" })).toBeInTheDocument();

    cleanup(); who.chatter = true; serve(null);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    await screen.findByRole("textbox", { name: "Model info" });
    expect(screen.queryByRole("button", { name: "Make persona from the Creator's images" })).toBeNull();
  });

  it("opens on the stored note, not the template", async () => {
    serve("Name: Mia");
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    const box = (await screen.findByRole("textbox", { name: "Model info" })) as HTMLTextAreaElement;
    expect(box.value).toBe("Name: Mia");
  });

  it("a failed rules refetch keeps the typed settings mounted", async () => {
    serve("Name: Mia", true);
    const client = makeTestQueryClient();
    renderWithProviders(<GetToKnowFansPage />, client);
    const cutoff = (await screen.findByRole("spinbutton", { name: "Message cutoff" })) as HTMLInputElement;
    fireEvent.change(cutoff, { target: { value: "12" } });
    const served = relayGet.getMockImplementation()!;
    relayGet.mockImplementation(async (path: string, ...rest: unknown[]) => {
      if (path.startsWith("/admin/automation-rules")) throw new Error("rules down");
      return served(path, ...rest);
    });
    await client.refetchQueries();
    await screen.findByText(/rules down/);
    expect((screen.getByRole("spinbutton", { name: "Message cutoff" }) as HTMLInputElement).value).toBe("12");
  });

  it("an unsaved edit with the Save row scrolled away floats a Save at the screen bottom; saving drops it", async () => {
    vi.stubGlobal("IntersectionObserver", class {
      constructor(private cb: IntersectionObserverCallback) {}
      observe() { this.cb([{ isIntersecting: false } as IntersectionObserverEntry], this as never); }
      disconnect() {}
    });
    serve("Name: Mia", true);
    relayPatch.mockResolvedValue(RULE);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    const cutoff = await screen.findByRole("spinbutton", { name: "Message cutoff" });
    expect(screen.queryByRole("region", { name: "Unsaved changes" })).toBeNull();

    fireEvent.change(cutoff, { target: { value: "12" } });
    const float = await screen.findByRole("region", { name: "Unsaved changes" });
    fireEvent.click(within(float).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Unsaved changes" })).toBeNull());
    vi.unstubAllGlobals();
  });

  it("an undescribed vault warns everyone; only the owner gets the paid Describe vault button", async () => {
    for (const chatter of [false, true]) {
      cleanup(); who.chatter = chatter; serve(null);
      const served = relayGet.getMockImplementation()!;
      relayGet.mockImplementation(async (path: string, ...rest: unknown[]) =>
        path.startsWith("/admin/vault-ai/describe-all/plan?") ? { total: 40, undescribed: 40, restage: 40, prompt_version: "v2" }
          : path.startsWith("/admin/vault-ai/describe-all/status?") ? { running: false, progress: null }
            : served(path, ...rest));
      renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
      expect(await screen.findByText(/close has nothing to sell/)).toBeInTheDocument();
      expect(screen.queryAllByRole("button", { name: "Describe vault" })).toHaveLength(chatter ? 0 : 1);
    }
  });

  it("a save from the floating pill that fails keeps the pill up with the error", async () => {
    vi.stubGlobal("IntersectionObserver", class {
      constructor(private cb: IntersectionObserverCallback) {}
      observe() { this.cb([{ isIntersecting: false } as IntersectionObserverEntry], this as never); }
      disconnect() {}
    });
    serve("Name: Mia", true);
    relayPatch.mockRejectedValue(new Error("rule save down"));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.change(await screen.findByRole("spinbutton", { name: "Message cutoff" }), { target: { value: "12" } });
    fireEvent.click(within(await screen.findByRole("region", { name: "Unsaved changes" })).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    const float = await screen.findByRole("region", { name: "Unsaved changes" });
    expect(await within(float).findByText("rule save down")).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("does not show Saved over a cutoff typed while the rule save was in flight", async () => {
    serve("Name: Mia", true);
    let land!: (v: unknown) => void;
    relayPatch.mockImplementation(() => new Promise((res) => { land = res; }));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());

    const cutoff = await screen.findByRole("spinbutton", { name: "Message cutoff" });
    const save = screen.getAllByRole("button", { name: "Save" })[0];
    fireEvent.click(save);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    fireEvent.change(cutoff, { target: { value: "12" } });
    land(RULE);
    await waitFor(() => expect(save).not.toBeDisabled());
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText("Saved")).toBeNull();

    relayPatch.mockResolvedValue(RULE);
    fireEvent.click(save);
    expect(await screen.findByText("Saved")).toBeInTheDocument();
    expect(relayPatch.mock.calls[1][1].payload.max_fan_messages).toBe(12);
  });

  it("Test chat: the AI opens, he answers with Enter, and the chat ends on the locked closing PPV", async () => {
    serve("Name: Mia", true);
    const TURN = "/admin/welcome-chatter/test/turn";
    const answers = [
      { done: false, parts: ["heyy u", "whats ur name?"], typing_s: [0, 0], fan_state: { turn_counter: 1 }, facts: {}, fan_msg_n: 0, cutoff: 3 },
      { done: true, reason: "gathered", closing_ppv: { text: "a lil gift", price_cents: 1500, media_ids: [11] },
        fan_state: {}, facts: { real_name: "Mike" }, fan_msg_n: 1, cutoff: 3 },
    ];
    relayPost.mockImplementation(async (path: string) => (path === TURN ? answers.shift() : { ...RULE, is_enabled: false }));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());

    fireEvent.change(await screen.findByRole("textbox", { name: "OF name" }), { target: { value: "Dave" } });
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(await screen.findByText("whats ur name?")).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "OF name" })).not.toBeDisabled();
    expect(screen.getByTestId("header-name")).toHaveTextContent("Dave");
    const [, first] = relayPost.mock.calls.find(([p]) => p === TURN)!;
    expect(first).toMatchObject({ account_id: ACC, messages: [], fan_state: {} });

    const box = screen.getByRole("textbox", { name: "Fan message" });
    fireEvent.change(box, { target: { value: "im mike" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByTestId("ppv")).toHaveTextContent("a lil gift");
    expect(screen.getByTestId("ppv").querySelector('[data-media-id="11"] img')).toHaveAttribute("src", MEDIA_PLACEHOLDER);
    expect(screen.getByText("Chat ended — your team takes over")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Fan message" })).toBeNull();
    const second = relayPost.mock.calls.filter(([p]) => p === TURN)[1][1];
    expect(second.messages).toEqual([
      { dir: "out", text: "heyy u" }, { dir: "out", text: "whats ur name?" }, { dir: "in", text: "im mike" }]);
    expect(second.fan_state).toEqual({ turn_counter: 1 });
    expect(screen.getByTestId("card-name")).toHaveTextContent("Mike");
    expect(screen.getByTestId("card-city")).toHaveTextContent("—");
    expect(first.fan_name).toBe("Dave");
  });

  it("Test chat: the card pencil focuses the OF name; the header pencil renames; the header shows the nickname", async () => {
    serve("Name: Mia", true);
    const TURN = "/admin/welcome-chatter/test/turn";
    relayPost.mockImplementation(async (path: string) => (path === TURN
      ? { done: false, parts: ["hey"], typing_s: [0], fan_state: {}, facts: {}, nickname: "✅Dave 25", fan_msg_n: 0, cutoff: 3 }
      : { ...RULE, is_enabled: false }));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());

    const field = await screen.findByRole("textbox", { name: "OF name" });
    fireEvent.click(screen.getByTestId("fan-card").querySelector("dd svg")!);
    expect(field).toHaveFocus();

    fireEvent.click(screen.getByRole("button", { name: "Edit OF name" }));
    const rename = screen.getByRole("textbox", { name: "Rename fan" });
    expect(rename).toHaveFocus();
    fireEvent.change(rename, { target: { value: "Dave" } });
    fireEvent.keyDown(rename, { key: "Enter" });
    expect(screen.getByTestId("header-name")).toHaveTextContent("Dave");
    expect(field).toHaveValue("Dave");

    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => expect(screen.getByTestId("header-name")).toHaveTextContent("✅Dave 25"));
    expect(screen.getByRole("button", { name: "Edit OF name" })).toBeInTheDocument();
  });

  it("Test chat: a failed turn shows the error and Retry", async () => {
    serve("Name: Mia", true);
    const cap = "Today's AI limit for this creator is reached.";
    relayPost.mockRejectedValueOnce(new RelayError(429, { detail: cap }, cap));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("AI limit");
    relayPost.mockResolvedValueOnce({ done: false, parts: ["hii"], typing_s: [0], fan_state: {}, facts: {}, fan_msg_n: 0, cutoff: 10 });
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("hii")).toBeInTheDocument();
  });

  it("Test chat: a dropped connection re-posts the same turn once and shows the reply", async () => {
    serve("Name: Mia", true);
    relayPost.mockRejectedValueOnce(new TypeError("Load failed"));
    relayPost.mockResolvedValueOnce({ done: false, parts: ["hii"], typing_s: [0], fan_state: {}, facts: {}, fan_msg_n: 0, cutoff: 10 });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(await screen.findByText("hii")).toBeInTheDocument();
    const turns = relayPost.mock.calls.filter(([path]) => path === "/admin/welcome-chatter/test/turn");
    expect(turns).toHaveLength(2);
    expect(turns[1][1]).toEqual(turns[0][1]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("settings: a question moved + turned off saves as tuning, and the graph loads from the account's Cell", async () => {
    serve("Name: Mia", true, true);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    const more = await screen.findByRole("button", { name: "Show more settings" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: "Move Job up" })).toBeNull();
    fireEvent.click(more);
    expect(more).toHaveAccessibleName("Show less");
    fireEvent.click(screen.getByRole("button", { name: "Move Job up" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Ask Name" }));
    fireEvent.change(screen.getByRole("spinbutton", { name: "Temperature" }), { target: { value: "0.5" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1].payload.tuning).toEqual({
      reply_temperature: 0.5, questions: [{ key: "job", on: true }, { key: "name", on: false }] });
    expect(relayGet).not.toHaveBeenCalledWith(`/admin/welcome-chatter/rules?account_id=${ACC}`, expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "How the chat works" }));
    expect(screen.getByRole("dialog", { name: "How the chat works" })).toBeInTheDocument();
    await waitFor(() => expect(relayGet).toHaveBeenCalledWith(`/admin/welcome-chatter/rules?account_id=${ACC}`,
      expect.objectContaining({ accountId: ACC })));
  });

  it("Human style switches sit inline under the main settings, before Show more settings", async () => {
    serve("Name: Mia", true, true);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    const nonNative = await screen.findByRole("switch", { name: "Non-native English" });
    expect(nonNative).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByRole("dialog")).toBeNull();
    const more = screen.getByRole("button", { name: "Show more settings" });
    expect(nonNative.compareDocumentPosition(more) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("settings: reply timing off + a think range save as tuning", async () => {
    serve("Name: Mia", true, true);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("switch", { name: "Human timing" }));
    fireEvent.click(screen.getByRole("button", { name: "Show more settings" }));
    fireEvent.change(screen.getByRole("spinbutton", { name: "Complex (needs thought) think to" }), { target: { value: "20" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Read speed" }), { target: { value: "300" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1].payload.tuning).toEqual({ pace_on: false, read_wpm: 300,
      think_s: { simple: [0.2, 1], standard: [1, 3], complex: [3, 20], sensitive: [10, 30] } });
  });

  it("settings: the Haggle block saves only the changed knobs; Reset drops one", async () => {
    serve("Name: Mia", true, true);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("button", { name: "Show more settings" }));
    fireEvent.change(screen.getByRole("spinbutton", { name: "Tease first %" }), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Nudges" }));
    fireEvent.change(screen.getByRole("spinbutton", { name: "Max nudges" }), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Reset Max nudges to default" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1].payload.tuning).toEqual({ haggle_tease_pct: 100, haggle_nudge_on: false });
  });

  it("settings: GIFs off + an emoji % save as tuning; the GIF % box greys out", async () => {
    serve("Name: Mia", true, true);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("switch", { name: "GIFs" }));
    fireEvent.click(screen.getByRole("button", { name: "Show more settings" }));
    expect(screen.getByRole("spinbutton", { name: "GIF %" })).toBeDisabled();
    fireEvent.change(screen.getByRole("spinbutton", { name: "Emoji %" }), { target: { value: "40" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1].payload.tuning).toEqual({ gifs_on: false, emoji_pct: 40 });
  });

  it("folders: two chips, one exclusive nudity, All folders + Advanced bundle/prices save on the rule; the results card shows per arm, offer and bundle", async () => {
    serve("Name: Mia", true);
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/vault-ai/internal-folders")) return { list: [{ id: 7, name: "Feet", items: 12 }] };
      if (path.startsWith("/admin/vault-ai/of-folders")) return { list: [{ id: 88, name: "Ass", mediaCount: 4 }] };
      if (path.startsWith("/admin/welcome-chatter/results")) {
        return { sent: 3, bought: 1, offers: [{ key: "feet", sent: 2, bought: 1, buy_rate: 0.5, usd_per_fan: 47.5 },
          { key: null, sent: 1, bought: 0, buy_rate: 0, usd_per_fan: 0 }],
        arms: [{ key: "bundle", sent: 2, bought: 1, buy_rate: 0.5, usd_per_fan: 47.5 },
          { key: "standard", sent: 1, bought: 0, buy_rate: 0, usd_per_fan: 0 }],
        price_arms: [{ key: 9500, sent: 2, bought: 1, buy_rate: 0.5, usd_per_fan: 47.5 }],
        bundles: [{ key: "25+7", sent: 2, bought: 1, buy_rate: 0.5, usd_per_fan: 47.5 },
          { key: null, sent: 1, bought: 0, buy_rate: 0, usd_per_fan: 0 }] };
      }
      return base(path);
    });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    expect(await screen.findByRole("switch", { name: "All folders" })).not.toBeChecked();
    expect(screen.queryByRole("textbox", { name: /label|Offer 1 caption/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /vault/i })).toBeNull();
    const folder = screen.getByRole("combobox", { name: "Add a folder" });
    await within(folder).findByRole("option", { name: "Feet (12)" });
    expect(within(folder).getByRole("option", { name: "Ass (4)" })).toBeTruthy();
    fireEvent.change(folder, { target: { value: "vf:7" } });
    fireEvent.change(folder, { target: { value: "of:88" } });
    const chips = screen.getByRole("list", { name: "Closing folders" });
    expect(within(chips).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Feetexclusive nudity×", "Assexclusive nudity×"]);
    expect(within(folder).queryByRole("option", { name: "Feet (12)" })).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: "Ass: exclusive nudity" }));
    fireEvent.click(screen.getByRole("switch", { name: "All folders" }));
    fireEvent.click(screen.getByText("Advanced"));
    expect(screen.getByRole("textbox", { name: "Closing PPV price arms" })).toHaveValue("95, 145");
    expect(screen.getByRole("spinbutton", { name: "Bundle photos" })).toHaveValue(25);
    fireEvent.change(screen.getByRole("spinbutton", { name: "Bundle videos" }), { target: { value: "5" } });
    fireEvent.change(screen.getByRole("textbox", { name: "Closing PPV price arms" }), { target: { value: "95, 150" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1].payload).toMatchObject({
      closing_offers: [{ label: "Feet", refs: ["vf:7"], explicit: false }, { label: "Ass", refs: ["of:88"], explicit: true }],
      closing_all_folders: true, closing_prices: [95, 150], bundle_photos: 25, bundle_videos: 5,
      closing_ppv_price_cents: 1000 });

    const byOffer = await screen.findByRole("table", { name: "Results by offer" });
    expect(within(byOffer).getAllByRole("row").map((r) => r.textContent)).toEqual([
      "OfferFans sent (n)BoughtBuy rate$ per fan", "feet2150%$47.50", "Standard100%$0.00"]);
    expect(within(screen.getByRole("table", { name: "Results by arm" })).getAllByRole("row").map((r) => r.textContent))
      .toEqual(["ArmFans sent (n)BoughtBuy rate$ per fan", "Tease bundle2150%$47.50", "Standard closing PPV100%$0.00"]);
    expect(within(screen.getByRole("table", { name: "Results by bundle price" })).getAllByRole("row")[1].textContent)
      .toBe("$952150%$47.50");
    expect(within(screen.getByRole("table", { name: "Results by bundle" })).getAllByRole("row").map((r) => r.textContent))
      .toEqual(["BundleFans sent (n)BoughtBuy rate$ per fan", "25 pics + 7 vids2150%$47.50", "No bundle100%$0.00"]);
  });

  it("settings: bot opener % + an edited line save as tuning; the results card splits by opener", async () => {
    serve("Name: Mia", true, true);
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/welcome-chatter/results")) {
        return { sent: 0, bought: 0, offers: [], price_arms: [], opener_arms: [
          { key: "bot_rate", fans: 4, pics: 3, bought: 1, cents: 2000, buy_rate: 0.25, usd_per_fan: 5 },
          { key: "normal", fans: 2, pics: 0, bought: 0, cents: 0, buy_rate: 0, usd_per_fan: 0 }] };
      }
      return base(path);
    });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.change(await screen.findByRole("spinbutton", { name: "Bot opener %" }), { target: { value: "30" } });
    fireEvent.click(screen.getByRole("button", { name: "Show more settings" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Bot opener line 2" }), { target: { value: "rate it pls" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1].payload.tuning).toEqual({ bot_opener_pct: 30, bot_opener_lines: ["im a bot", "rate it pls"] });
    const t = await screen.findByRole("table", { name: "Results by opener" });
    expect(within(t).getAllByRole("row").map((r) => r.textContent)).toEqual([
      "OpenerFans (n)Pics sentClosing boughtBuy rate$ per fan", "\"im a bot\" + rate43125%$5.00", "Normal reply2000%$0.00"]);
  });

  it("legacy: a saved hand-picked set shows as the last fallback and Remove saves it empty", async () => {
    serve("Name: Mia", true);
    const base = relayGet.getMockImplementation()!;
    const media = Array.from({ length: 24 }, (_, n) => n + 1);
    relayGet.mockImplementation(async (path: string) => path.startsWith("/admin/automation-rules")
      ? { rules: [{ ...RULE, payload: { closing_ppv_media_ids: media } }] } : base(path));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    expect(await screen.findByTestId("legacy-set")).toHaveTextContent("old hand-picked set (24) = last fallback · Remove");
    fireEvent.click(screen.getByRole("button", { name: "Remove old hand-picked set" }));
    expect(screen.queryByTestId("legacy-set")).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);
    await waitFor(() => expect(relayPatch).toHaveBeenCalledTimes(1));
    expect(relayPatch.mock.calls[0][1].payload).toMatchObject({ closing_ppv_media_ids: [], closing_all_folders: false });
  });

  it("saved offers sharing a folder each keep their own chip through removes", async () => {
    serve("Name: Mia", true);
    const base = relayGet.getMockImplementation()!;
    const closing_offers = [{ label: "a", refs: ["vf:7"] }, { label: "b", refs: ["vf:7"] }, { label: "c", refs: ["of:9"] }];
    relayGet.mockImplementation(async (path: string) => path.startsWith("/admin/automation-rules")
      ? { rules: [{ ...RULE, payload: { closing_offers } }] } : base(path));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    const labels = () => screen.getAllByTestId("offer-chip").map((li) => li.textContent);
    fireEvent.click(await screen.findByRole("button", { name: "Remove a" }));
    expect(labels()).toEqual(["bexclusive nudity×", "cexclusive nudity×"]);
    fireEvent.click(screen.getByRole("button", { name: "Remove b" }));
    expect(labels()).toEqual(["cexclusive nudity×"]);
  });

  it("Test chat shows each reply's timing split under it", async () => {
    serve("Name: Mia", true);
    relayPost.mockResolvedValue({ done: false, parts: ["hey", "whats ur name?"], fan_state: {}, facts: {}, fan_msg_n: 0,
      cutoff: 10, typing_s: [1.2, 2.4], turn: { pace: { on: true, kind: "simple", read_s: 0.3, think_s: 0.5, target_s: 0.8, spent_s: 2.1,
        hold_s: 0, typing_s: [1.2, 2.4] }, jev: { kind: "simple", pick: "name", fired: [] }, extract_ran: false,
        asked: "name" } });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(await screen.findByRole("status", { name: "typing" })).toBeInTheDocument();
    expect(screen.queryByText("hey")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Fan message" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Skip wait" }));
    expect(screen.getByText("whats ur name?")).toBeInTheDocument();
    expect(screen.queryByRole("status", { name: "typing" })).toBeNull();
    expect(await screen.findByTestId("pace")).toHaveTextContent(
      "simple · read 0.3s + think 0.5s = 0.8s · AI took 2.1s · wait 0s · typing 1.2s + 2.4s · facts skipped · asked name");
  });

  it.each<[string, Record<string, unknown> | undefined, string | null]>([
    ["question fired", { fired: ["price_reaction"], fallback: null }, "price: wants lower"],
    ["Jev out", { fired: [], fallback: "timeout" }, "Jev out · timeout"],
    ["no signal", undefined, null],
  ])("Test chat shows which question fired on the bot line: %s", async (_n, signal, want) => {
    serve("Name: Mia", true);
    relayPost.mockResolvedValue({ done: false, parts: ["hey"], fan_state: {}, facts: {}, fan_msg_n: 0, cutoff: 10,
      typing_s: [0], ...(signal ? { signal } : {}) });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(await screen.findByText("hey")).toBeInTheDocument();
    if (want) expect(screen.getByTestId("signal")).toHaveTextContent(want);
    else expect(screen.queryByTestId("signal")).toBeNull();
  });

  it("Test chat plays each bubble after its typing time", async () => {
    serve("Name: Mia", true);
    relayPost.mockResolvedValue({ done: false, parts: ["hey", "whats ur name?"], fan_state: {}, facts: {}, fan_msg_n: 0,
      cutoff: 10, typing_s: [0.05, 0.3], turn: { pace: { on: true, kind: "simple", read_s: 0, think_s: 0, target_s: 0, spent_s: 0,
        hold_s: 0, typing_s: [0.05, 0.3] }, jev: null, extract_ran: false, asked: null } });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    expect(await screen.findByText("hey")).toBeInTheDocument();
    expect(screen.queryByText("whats ur name?")).toBeNull();
    expect(screen.getByRole("status", { name: "typing" })).toBeInTheDocument();
    expect(await screen.findByText("whats ur name?")).toBeInTheDocument();
    expect(screen.queryByRole("status", { name: "typing" })).toBeNull();
  });

  it("settings: an out-of-range value blocks Save with the reason", async () => {
    serve("Name: Mia", true, true);
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    fireEvent.change(await screen.findByRole("spinbutton", { name: "Max replies" }), { target: { value: "99" } });
    expect(await screen.findByText(/Max replies: 1 to 60/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Save" })[0]).toBeDisabled();
  });

  it("Test chat sends the unsaved settings and says so", async () => {
    serve("Name: Mia", true, true);
    const TURN = "/admin/welcome-chatter/test/turn";
    relayPost.mockResolvedValue({ done: false, parts: ["hii"], typing_s: [0], fan_state: {}, facts: {}, fan_msg_n: 0, cutoff: 10 });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    expect(await screen.findByText(/Uses the saved settings;/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole("spinbutton", { name: "Max replies" }), { target: { value: "5" } });
    expect(await screen.findByText(/Uses your unsaved changes/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    const box = screen.getByRole("textbox", { name: "Fan message" });
    fireEvent.change(box, { target: { value: "hi" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(relayPost.mock.calls.some(([p]) => p === TURN)).toBe(true));
    expect(relayPost.mock.calls.find(([p]) => p === TURN)![1].tuning).toEqual({ max_turns: 5 });
  });

  it("Test chat opens with the Welcome message setting as our bubble; his reply sends it as history", async () => {
    serve("Name: Mia", true, true);
    const TURN = "/admin/welcome-chatter/test/turn";
    const turn = (parts: string[]) => ({ done: false, parts, typing_s: [0], fan_state: {}, facts: {}, fan_msg_n: 1, cutoff: 10 });
    relayPost.mockResolvedValueOnce(turn(["hey bb rendered"])).mockResolvedValue(turn(["hii"]));
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    expect(await screen.findByRole("textbox", { name: "Welcome message" })).toHaveValue("hey bb");
    expect(screen.queryByTestId("welcome-source")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => expect(screen.getByTestId("ai-bubble")).toHaveTextContent("hey bb rendered"));
    const turns = () => relayPost.mock.calls.filter(([p]) => p === TURN);
    expect(turns()[0][1]).toMatchObject({ messages: [], welcome: "hey bb" });
    const box = screen.getByRole("textbox", { name: "Fan message" });
    fireEvent.change(box, { target: { value: "hi" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await waitFor(() => expect(turns()).toHaveLength(2));
    expect(turns()[1][1].messages).toEqual([{ dir: "out", text: "hey bb rendered" }, { dir: "in", text: "hi" }]);
  });

  it("Test chat uses the Welcome message automation's first message when it has one", async () => {
    serve("Name: Mia", true, true);
    const welcome = { ...RULE, id: 8, kind: "send_welcome", payload: { message: ["hi from the automation", "two"] } };
    const base = relayGet.getMockImplementation()!;
    relayGet.mockImplementation(async (path: string) =>
      path.startsWith("/admin/automation-rules") ? { rules: [RULE, welcome] } : base(path));
    relayPost.mockResolvedValue({ done: false, parts: ["hi from the automation"], typing_s: [0], fan_state: {}, facts: {}, fan_msg_n: 0, cutoff: 10 });
    renderWithProviders(<GetToKnowFansPage />, makeTestQueryClient());
    expect(await screen.findByTestId("welcome-source")).toHaveTextContent("hi from the automation");
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => expect(relayPost.mock.calls.find(([p]) => p === "/admin/welcome-chatter/test/turn")?.[1].welcome)
      .toBe("hi from the automation"));
    expect(await screen.findByTestId("ai-bubble")).toHaveTextContent("hi from the automation");
  });
});
