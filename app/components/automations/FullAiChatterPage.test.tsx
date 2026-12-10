/**
 * Full AI Chat: the settings column (Make draft live / Roll back / JSON on top, thirteen controls), the row above the Test chat (the persona block, Content), "Who Full AI answers when Live" (Fans + Top spend limit over PUT /admin/full-ai/config/audience), the Test chat (two windows, one composer; POST /admin/full-ai/test/turn per side), the Mode control (Off / Live over GET / PUT /admin/full-ai/mode; Live behind a confirm),
 * and today's Decision rows (GET /admin/full-ai/today): counts in Route order, then the newest rows.
 */
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { QueryClient } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      get: vi.fn(), put: vi.fn(), post: vi.fn(), patch: vi.fn(),
      delete: vi.fn(), uploadFile: vi.fn(),
    },
  };
});
const accounts = vi.hoisted(() => ({
  list: [{ id: "acc-a", nickname: "Creator A", has_session: true }],
  platform: null as { id: string; nickname: string; has_session: boolean }[] | null,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useActiveAccounts: () => accounts.list,
  usePlatformAccounts: () => accounts.platform ?? accounts.list,
  useAccounts: () => ({ isLoading: false }),
}));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
/** The session's granted pages (`useGrantedPages`; null is every page) and whether its Applied settings read is pending. */
const role = vi.hoisted(() => ({ pages: null as Set<string> | null, pending: false }));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => role.pages }));
vi.mock("@/lib/appliedSettings", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/appliedSettings")>()),
  useAppliedSettings: () => ({ isPending: role.pending }),
}));

import FullAiChatterPage, { testChatNote } from "@/components/automations/FullAiChatterPage";
import { liveConfirm } from "@/components/automations/FullAiModeControl";
import { prepareNote } from "@/components/automations/FullAiSellSettings";
import { modeLine } from "@/components/automations/FullAiSettings";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { STALE_TEXT } from "@/components/automations/fullAiTestChat";
import { fullAiConfigKey } from "@/hooks/useFullAiConfig";
import { relay, RelayError } from "@/lib/relay";
import { makeTestQueryClient, renderWithProviders } from "@/test-utils";

const relayGet = relay.get as unknown as Mock;
const relayPost = relay.post as unknown as Mock;
const relayPut = relay.put as unknown as Mock;

const rule = (is_enabled: boolean) => ({
  id: 9, account_id: "acc-a", name: "Full AI Chat", kind: "full_ai_chat", is_enabled,
  every_seconds: 86400, trigger: { every_seconds: 86400 }, payload: {},
  quiet_hours: null, created_at: null, last_run: null, next_due_at: null, has_pending_job: false,
});

const TODAY = {
  since: "2026-11-13T00:00:00Z",
  counts: { no_send: 1, chat: 7, ai_dare: 2, sext: 6, make_right: 3, sell_now: 5, tease: 4 },
  jev_failed: 8,
  rows: [
    { id: 2, created_at: "2026-11-13T10:05:00Z", fan_id: "77", fan_name: "Garrett", route: "tease", heat: 3,
      row: "tease_price", jev_ms: 412, jev_failed: false },
    { id: 1, created_at: "2026-11-13T10:00:00Z", fan_id: "78", fan_name: null, route: "chat", heat: 1,
      row: "jev_failed", jev_ms: null, jev_failed: true },
    { id: 0, created_at: "2026-11-13T09:55:00Z", fan_id: "-1", fan_name: null, route: "sext", heat: 2,
      row: "sexual_now", jev_ms: 300, jev_failed: false, test: true },
  ],
};

const TEMPLATE = "Name: \nAge: \nFrom: \nPersonality: \nLikes: \nWon't do (hard limits): ";
const CONFIG = { version: 1, reply_speed: "0-2m", text_style: "girl", gifs: false, writers: ["euryale-v2.3"] };
const REFERENCE = [
  { key: "version", default: 1, allowed: "1", about: "Config format version.", page: null },
  { key: "reply_speed", default: "0-2m", allowed: "0-2m | 0-15-60", about: "How long she waits before replying.", page: "Reply speed" },
  { key: "gifs", default: false, allowed: "true | false", about: "Sticker GIFs in her replies.", page: "GIFs" },
  { key: "sext_on", default: true, allowed: "true | false", about: "Sexting. Off: she stays in normal chat.", page: null },
];
const LIMITS = { max_writers: 6, reply_speeds: ["0-2m", "0-15-60"], default_reply_speed: "0-2m",
  info_questions: ["pick", "list"], caption_writers: ["chat", "caption"] };
const WRITER_PROVIDERS = { "euryale-v2.3": "nanogpt", "hermes-4-405b": "openrouter", "glm-5.3-flash": "zai" };
const PROVIDER_LABELS = { nanogpt: "NanoGPT", openrouter: "OpenRouter", zai: "Z.ai (GLM)", deepinfra: "DeepInfra" };
const OWNER_KEYS = { nanogpt: { set: true }, openrouter: { set: false }, zai: { set: false }, deepinfra: { set: false } };
const configBody = (over: Record<string, unknown> = {}) =>
  ({ checkpoint: CONFIG, previous: null, draft: CONFIG, rev: 3, errors: [], reference: REFERENCE, limits: LIMITS,
    writer_providers: WRITER_PROVIDERS, provider_labels: PROVIDER_LABELS, owner_keys: OWNER_KEYS, ...over });
const MODE_OFF = { mode: "off", off_switch: false, blockers: [] as string[] };
let modeRead: Record<string, unknown> = MODE_OFF;
const PREPARE_IDLE = { run_id: null, steps: [], started_at: null, finished_at: null };
const baseGet = (p: string): unknown => {
  if (p.startsWith("/admin/full-ai/config")) return configBody();
  if (p.startsWith("/admin/account-config")) {
    return { account_id: "acc-a", config: { persona: "", model_notes: null }, model_notes_template: TEMPLATE };
  }
  if (p.startsWith("/admin/full-ai/prepare-content/status")) return PREPARE_IDLE;
  if (p.startsWith("/admin/full-ai/mode")) return modeRead;
  if (p.startsWith("/admin/my-llm-keys")) {
    return { providers: { nanogpt: { set: false, hint: "••••n4n0" }, openrouter: { set: true, hint: "" },
      zai: { set: true, hint: "" }, deepinfra: { set: true, hint: "" } } };
  }
  return {};
};

let client: QueryClient;
beforeEach(() => {
  client = makeTestQueryClient();
  accounts.list = [{ id: "acc-a", nickname: "Creator A", has_session: true }];
  accounts.platform = null;
  relayGet.mockReset();
  relayPost.mockReset();
  relayPost.mockResolvedValue({ action: "created" });
  relayPut.mockReset();
  modeRead = MODE_OFF;
  role.pages = null;
  role.pending = false;
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const mount = (rules: unknown[], today: unknown = TODAY) => {
  relayGet.mockImplementation((path: string) => {
    const p = String(path);
    if (p.startsWith("/admin/automation-rules")) return Promise.resolve({ rules: rules.slice() });
    if (p.startsWith("/admin/full-ai/today")) return Promise.resolve(today);
    return Promise.resolve(baseGet(p));
  });
  renderWithProviders(<FullAiChatterPage />, client);
};
const settings = () => within(screen.getByRole("list", { name: "Settings" }));
const modeGroup = () => screen.getByRole("group", { name: "Mode" });
const audience = () => within(screen.getByRole("region", { name: "Who Full AI answers when Live" }));
const modeButton = (name: "Off" | "Live") => within(modeGroup()).getByRole("button", { name }) as HTMLButtonElement;
const modeNow = () => screen.getByTestId("full-ai-mode-now").textContent;
const modePuts = () => relayPut.mock.calls.filter((c) => String(c[0]) === "/admin/full-ai/mode");

describe("Full AI Chat page", () => {
  it("reads Off and goes Live only after the confirm (Cancel writes nothing)", async () => {
    mount([]);
    await waitFor(() => expect(modeButton("Live").disabled).toBe(false));
    expect(modeNow()).toBe("Off");
    expect(modeButton("Off").disabled).toBe(true);
    await act(async () => { fireEvent.click(modeButton("Live")); });
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Go Live on Creator A?")).toBeTruthy();
    expect(within(dialog).getByText("Replies will be sent to Creator A's fans on OnlyFans.")).toBeTruthy();
    await act(async () => { fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" })); });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(modePuts()).toEqual([]);
    relayPut.mockResolvedValue({ mode: "live", off_switch: false, blockers: [] });
    await act(async () => { fireEvent.click(modeButton("Live")); });
    await act(async () => { fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Go Live" })); });
    await waitFor(() => expect(modePuts().length).toBe(1));
    expect(modePuts()[0][1]).toEqual({ account_id: "acc-a", mode: "live" });
    await waitFor(() => expect(modeNow()).toBe("Live"));
    expect(modeButton("Live").getAttribute("aria-pressed")).toBe("true");
    expect(relayPost).not.toHaveBeenCalled();
  });

  it("names the picked creator and its platform before going Live", async () => {
    accounts.list = [{ id: "acc-a", nickname: "Creator A", has_session: true },
      { id: "fv-1", nickname: "Nova", platform: "fanvue", has_session: true }] as typeof accounts.list;
    window.history.replaceState(null, "", "/full-ai-chatter?creator=fv-1");
    mount([]);
    await waitFor(() => expect(modeButton("Live").disabled).toBe(false));
    expect(screen.getByText("Live: replies to the fans on its Fans list on Fanvue. Off: sends nothing.")).toBeTruthy();
    await act(async () => { fireEvent.click(modeButton("Live")); });
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Go Live on Nova?")).toBeTruthy();
    expect(within(dialog).getByText("Replies will be sent to Nova's fans on Fanvue.")).toBeTruthy();
    window.history.replaceState(null, "", "/");
  });

  it("reads a legacy rule as Shadow (records only); Off writes off with no confirm", async () => {
    modeRead = { ...MODE_OFF, mode: "shadow" };
    relayPut.mockResolvedValue(MODE_OFF);
    mount([rule(true)]);
    await waitFor(() => expect(modeNow()).toBe("Shadow (records only)"));
    expect(within(modeGroup()).getAllByRole("button").map((b) => b.textContent)).toEqual(["Off", "Live"]);
    await act(async () => { fireEvent.click(modeButton("Off")); });
    await waitFor(() => expect(modePuts().length).toBe(1));
    expect(modePuts()[0][1]).toEqual({ account_id: "acc-a", mode: "off" });
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(modeNow()).toBe("Off"));
  });

  it("keeps Live disabled while the server names a blocker, and shows the global off switch", async () => {
    modeRead = { mode: "off", off_switch: true, blockers: ["No TypeSafe key (the Router)"] };
    mount([]);
    await waitFor(() => expect(modeNow()).toBe("Off"));
    expect(modeButton("Live").disabled).toBe(true);
    expect(within(screen.getByRole("list", { name: "Live blockers" })).getByText(/^No TypeSafe key/)).toBeTruthy();
    expect(screen.getByText(/FULL_AI_CHAT_OFF is on: nothing is sent on any Creator/)).toBeTruthy();
  });

  it("shows the server's refusal when Live is refused", async () => {
    relayPut.mockRejectedValue(new Error("Can't go Live: No TypeSafe key (the Router)"));
    mount([]);
    await waitFor(() => expect(modeButton("Live").disabled).toBe(false));
    await act(async () => { fireEvent.click(modeButton("Live")); });
    await act(async () => { fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Go Live" })); });
    expect(await screen.findByText(/Can't go Live: No TypeSafe key \(the Router\)/)).toBeTruthy();
    expect(modeNow()).toBe("Off");
  });

  it("re-reads the Mode after a refusal, and keeps Off pressable when the Mode read fails", async () => {
    const modeGets = () => relayGet.mock.calls.filter((c) => String(c[0]).startsWith("/admin/full-ai/mode")).length;
    relayPut.mockRejectedValue(new Error("Can't go Live: No TypeSafe key (the Router)"));
    mount([]);
    await waitFor(() => expect(modeButton("Live").disabled).toBe(false));
    const before = modeGets();
    await act(async () => { fireEvent.click(modeButton("Live")); });
    await act(async () => { fireEvent.click(within(await screen.findByRole("dialog")).getByRole("button", { name: "Go Live" })); });
    await waitFor(() => expect(modeGets()).toBeGreaterThan(before));
    cleanup();
    client = makeTestQueryClient();
    relayGet.mockImplementation((path: string) => {
      const p = String(path);
      if (p.startsWith("/admin/full-ai/mode")) return Promise.reject(new Error("boom"));
      if (p.startsWith("/admin/automation-rules")) return Promise.resolve({ rules: [] });
      if (p.startsWith("/admin/full-ai/today")) return Promise.resolve(TODAY);
      return Promise.resolve(baseGet(p));
    });
    relayPut.mockReset();
    relayPut.mockResolvedValue(MODE_OFF);
    renderWithProviders(<FullAiChatterPage />, client);
    expect(await screen.findByText(/Couldn't read the Mode/)).toBeTruthy();
    expect(modeButton("Live").disabled).toBe(true);
    expect(modeButton("Off").disabled).toBe(false);
    await act(async () => { fireEvent.click(modeButton("Off")); });
    await waitFor(() => expect(modePuts()).toEqual([["/admin/full-ai/mode", { account_id: "acc-a", mode: "off" }, { accountId: "acc-a" }]]));
  });

  it("counts today's rows in Route order, Jev failures last, and reads the Creator's today", async () => {
    mount([rule(true)]);
    const strip = await screen.findByRole("list", { name: "Decisions per route" });
    await waitFor(() => expect(within(strip).getAllByRole("listitem")[0].textContent).toBe("Chat7"));
    expect(within(strip).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "Chat7", "Sext6", "Sell now5", "Tease4", "Make right3", "AI dare2", "No send1", "Jev failed8",
    ]);
    expect(relayGet.mock.calls.some((c) => String(c[0]) === "/admin/full-ai/today?account_id=acc-a")).toBe(true);
    expect(screen.getByText(/^Since .* \(includes Test chat\)$/)).toBeTruthy();
  });

  it("shows the newest rows: Fan, Route, Heat, row and Jev latency or Jev failed; a Test chat Turn reads 'Test chat'", async () => {
    mount([rule(true)]);
    const rows = await screen.findAllByTestId("full-ai-row");
    expect(rows.length).toBe(3);
    const first = within(rows[0]).getAllByRole("cell").map((td) => td.textContent);
    expect(first.slice(1)).toEqual(["Garrett", "Tease", "3", "tease_price", "412 ms"]);
    const second = within(rows[1]).getAllByRole("cell").map((td) => td.textContent);
    expect(second.slice(1)).toEqual(["Fan 78", "Chat", "1", "jev_failed", "Jev failed"]);
    const third = within(rows[2]).getAllByRole("cell").map((td) => td.textContent);
    expect(third.slice(1)).toEqual(["Test chat", "Sext", "2", "sexual_now", "300 ms"]);
  });

  it("lists the selected platform's Creators only, not every platform's", async () => {
    accounts.list = [{ id: "acc-a", nickname: "Creator A", has_session: true }, { id: "pv-1", nickname: "Privacy B", has_session: true }];
    accounts.platform = [{ id: "pv-1", nickname: "Privacy B", has_session: true }];
    mount([rule(true)]);
    await waitFor(() => expect(relayGet.mock.calls.some((c) => String(c[0]) === "/admin/full-ai/today?account_id=pv-1")).toBe(true));
    expect(relayGet.mock.calls.some((c) => String(c[0]).includes("acc-a"))).toBe(false);
  });

  it("shows the house no-Creator state and reads nothing with no live Creator", async () => {
    accounts.list = [];
    mount([]);
    expect(await screen.findByText("No creator with a live session")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Mode" })).toBeNull();
    expect(relayGet).not.toHaveBeenCalled();
  });

  it("the header's AI rules opens the diagram in a popup over the page; Escape closes an open card first, then the popup; X closes it", async () => {
    mount([]);
    const base = relayGet.getMockImplementation()!;
    const RULES = { mode: "test", versions: {}, edges: [], nodes: [
      { id: "router_jev", title: "Router Jev", group: "jev", summary: "One Jev call.", flags: [], blocks: [] },
    ] };
    relayGet.mockImplementation((path: string) =>
      String(path).startsWith("/admin/full-ai/rules") ? Promise.resolve(RULES) : base(path));
    const popup = () => screen.queryByRole("dialog", { name: "AI rules" });
    expect(popup()).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "AI rules" }));
    const dialog = await screen.findByRole("dialog", { name: "AI rules" });
    expect(within(dialog).getByLabelText("AI rules diagram")).toBeTruthy();
    fireEvent.click(await within(dialog).findByRole("button", { name: "Router Jev" }));
    expect(relayGet).toHaveBeenCalledWith("/admin/full-ai/rules?mode=test", expect.anything());
    const card = await screen.findByRole("dialog", { name: "Router Jev" });
    fireEvent.keyDown(card, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Router Jev" })).toBeNull();
    expect(popup()).not.toBeNull();
    fireEvent.keyDown(within(dialog).getByLabelText("AI rules diagram"), { key: "Escape" });
    await waitFor(() => expect(popup()).toBeNull());
    expect(screen.getByRole("group", { name: "Mode" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "AI rules" }));
    fireEvent.click(within(await screen.findByRole("dialog", { name: "AI rules" })).getByRole("button", { name: "Close" }));
    expect(popup()).toBeNull();
  });

  it.each<[string, Set<string> | null, boolean, boolean]>([
    ["owner (every page)", null, false, true],
    ["role granted /ai-rules", new Set(["/full-ai-chatter", "/ai-rules"]), false, true],
    ["role denied /ai-rules", new Set(["/full-ai-chatter"]), false, false],
    ["Applied settings read pending", null, true, false],
  ])("AI rules button: %s", async (_n, pages, pending, shown) => {
    role.pages = pages;
    role.pending = pending;
    mount([]);
    await screen.findByRole("group", { name: "Mode" });
    expect(screen.queryByRole("button", { name: "AI rules" }) !== null).toBe(shown);
  });
});

type Body = { account_id: string; pair: string; side: "checkpoint" | "draft"; n: number; text: string; overtakes?: boolean };
const answer = (over: Record<string, unknown> = {}) => ({
  row_id: 11, route: "chat", heat: 2, route_row: "otherwise", dropped: [], parts: [{ text: "hey babe" }],
  writer: "euryale-v2.3", attempts: [{ writer: "euryale-v2.3", outcome: "ok", ms: 800 }], wait_s: 0,
  status: "sent", fan_info: {}, ...over,
});
const sessionRow = (over: Record<string, unknown> = {}) =>
  Object.fromEntries(Object.entries(answer(over)).filter(([k]) => k !== "dropped"));
const PHONE = "(max-width: 639px)";
const turnCalls = () => relayPost.mock.calls.filter((c) => String(c[0]) === "/admin/full-ai/test/turn");

const mountChat = (
  bySide: Record<string, (b: Body) => unknown>,
  session: unknown = { rows: [] },
) => {
  relayPost.mockImplementation((path: string, body: Body) => {
    if (String(path) === "/admin/full-ai/test/turn") {
      try { return Promise.resolve(bySide[body.side](body)); } catch (e) { return Promise.reject(e); }
    }
    if (String(path) === "/admin/full-ai/test/unsend") return Promise.resolve({ stood_down: true, replan: false });
    return Promise.resolve({ action: "created" });
  });
  relayGet.mockImplementation((path: string) => {
    const p = String(path);
    if (p.startsWith("/admin/automation-rules")) return Promise.resolve({ rules: [] });
    if (p.startsWith("/admin/full-ai/today")) return Promise.resolve(TODAY);
    if (p.startsWith("/admin/full-ai/test/session")) return Promise.resolve(session);
    return Promise.resolve(baseGet(p));
  });
  renderWithProviders(<FullAiChatterPage />, client);
};
const win = (name: "Live settings" | "Draft") => within(screen.getByRole("region", { name }));
const composer = () => screen.getByRole("textbox", { name: "Fan message" }) as HTMLTextAreaElement;
const sendBtn = () => screen.getByRole("button", { name: "Send" }) as HTMLButtonElement;
const say = async (text: string) => {
  fireEvent.change(composer(), { target: { value: text } });
  await act(async () => { fireEvent.click(sendBtn()); });
};
const skipWait = () => fireEvent.click(screen.getByRole("switch", { name: "Skip wait" }));

describe("Full AI Chat page › Test chat", () => {
  it("is titled Full AI Chat", async () => {
    mountChat({});
    expect(await screen.findByRole("heading", { name: "Full AI Chat" })).toBeTruthy();
  });

  it("one composer sends his line to both windows as two requests, checkpoint and draft, Turn 1 then 2", async () => {
    mountChat({ checkpoint: () => answer(), draft: () => answer({ parts: [{ text: "hi there" }] }) });
    await screen.findByRole("region", { name: "Live settings" });
    skipWait();
    await say("hey");
    await waitFor(() => expect(turnCalls().length).toBe(2));
    const bodies = turnCalls().map((c) => c[1] as Body).sort((a, b) => a.side.localeCompare(b.side));
    expect(bodies.map(({ account_id, side, n, text }) => ({ account_id, side, n, text }))).toEqual([
      { account_id: "acc-a", side: "checkpoint", n: 1, text: "hey" },
      { account_id: "acc-a", side: "draft", n: 1, text: "hey" },
    ]);
    expect(bodies[0].pair).toBe(bodies[1].pair);
    expect(await win("Live settings").findByText("hey babe")).toBeTruthy();
    expect(await win("Draft").findByText("hi there")).toBeTruthy();
    expect(win("Live settings").getByText("hey")).toBeTruthy();
    await waitFor(() => expect(sendBtn().disabled).toBe(true));
    await say("you?");
    await waitFor(() => expect(turnCalls().length).toBe(4));
    expect(turnCalls().slice(2).map((c) => (c[1] as Body).n)).toEqual([2, 2]);
  });

  it("keeps Send open while a side is in flight; his next line waits there, then overtakes the reply that lands", async () => {
    let finish: (v: unknown) => void = () => {};
    mountChat({ checkpoint: () => answer(), draft: () => new Promise((r) => { finish = r; }) });
    await screen.findByRole("region", { name: "Draft" });
    skipWait();
    await say("hey");
    expect(await win("Live settings").findByText("hey babe")).toBeTruthy();
    expect(win("Draft").getByRole("status", { name: "typing" })).toBeTruthy();
    await say("more");
    expect(win("Draft").getByText("more")).toBeTruthy();
    expect(turnCalls().length).toBe(3);
    await act(async () => { finish(answer({ parts: [{ text: "late one" }] })); });
    await waitFor(() => expect(turnCalls().length).toBe(4));
    expect(win("Draft").queryByText("late one")).toBeNull();
    expect(turnCalls().map((c) => [(c[1] as Body).n, (c[1] as Body).side, Boolean((c[1] as Body).overtakes)]))
      .toEqual([[1, "checkpoint", false], [1, "draft", false], [2, "checkpoint", false], [2, "draft", true]]);
  });

  it("holds a reply back for its wait_s without skip-wait (typing dots, Send open for his next line)", async () => {
    mountChat({ checkpoint: () => answer({ wait_s: 90 }), draft: () => answer({ wait_s: 90 }) });
    await screen.findByRole("region", { name: "Live settings" });
    await say("hey");
    await waitFor(() => expect(turnCalls().length).toBe(2));
    await waitFor(() => expect(win("Live settings").getByRole("status", { name: "typing" })).toBeTruthy());
    expect(win("Live settings").queryByText("hey babe")).toBeNull();
    fireEvent.change(composer(), { target: { value: "more" } });
    expect(sendBtn().disabled).toBe(false);
    skipWait();
    expect(await win("Live settings").findByText("hey babe")).toBeTruthy();
  });

  it("unsend of his only line while her reply is hidden: the reply never shows, the line reads Unsent", async () => {
    mountChat({ checkpoint: () => answer({ wait_s: 90 }), draft: () => answer({ wait_s: 90, row_id: 21 }) });
    await screen.findByRole("region", { name: "Live settings" });
    await say("hey");
    await waitFor(() => expect(win("Live settings").getAllByRole("button", { name: "Unsend his line" })).toHaveLength(1));
    await act(async () => { fireEvent.click(win("Live settings").getByRole("button", { name: "Unsend his line" })); });
    const calls = relayPost.mock.calls.filter((c) => String(c[0]) === "/admin/full-ai/test/unsend").map((c) => c[1]);
    expect(calls).toEqual([
      { account_id: expect.any(String), pair: expect.any(String), side: "checkpoint", n: 1, hidden: true },
      { account_id: expect.any(String), pair: expect.any(String), side: "draft", n: 1, hidden: true },
    ]);
    expect(await win("Draft").findByTestId("unsent")).toBeTruthy();
    expect(win("Live settings").getByText("no reply: he unsent his line")).toBeTruthy();
    skipWait();
    expect(win("Live settings").queryByText("hey babe")).toBeNull();
    expect(turnCalls()).toHaveLength(2);
  });

  it("reveals a reply when its wait is over, without skip-wait", async () => {
    mountChat({ checkpoint: () => answer({ wait_s: 0.05 }), draft: () => answer({ wait_s: 0.05 }) });
    await screen.findByRole("region", { name: "Live settings" });
    await say("hey");
    expect(await win("Live settings").findByText("hey babe")).toBeTruthy();
    expect(await win("Draft").findByText("hey babe")).toBeTruthy();
    await waitFor(() => expect(win("Draft").queryByRole("status", { name: "typing" })).toBeNull());
  });

  it("prints the reply line: Route, Heat, matched row, the Writer and how many fell before it", async () => {
    mountChat({
      checkpoint: () => answer(),
      draft: () => answer({ route: "sext", heat: 3, route_row: "sexual_now", writer: "hermes-4-405b",
        attempts: [{ writer: "euryale-v2.3", outcome: "http_503", ms: 120 },
          { writer: "hermes-4-405b", outcome: "ok", ms: 2100 }] }),
    });
    await screen.findByRole("region", { name: "Live settings" });
    skipWait();
    await say("hey");
    expect((await win("Live settings").findByTestId("reply-line")).textContent)
      .toBe("Route chat · Heat 2 · Row otherwise · Writer euryale-v2.3 · 0 fell before");
    expect((await win("Draft").findByTestId("reply-line")).textContent)
      .toBe("Route sext · Heat 3 · Row sexual_now · Writer hermes-4-405b · 1 fell before (euryale-v2.3 http_503)");
  });

  it("an all-failed Turn reads 'no reply: all writers failed' with each outcome; no_send reads promo / under 18", async () => {
    mountChat({
      checkpoint: () => answer({ status: "failed", parts: [], writer: null, attempts: [
        { writer: "euryale-v2.3", outcome: "http_503", ms: 100 }, { writer: "hermes-4-405b", outcome: "timeout", ms: 25000 },
        { writer: "glm-5.3-flash", outcome: "no_key", ms: 0 }, { writer: "deepseek-v4-flash", outcome: "empty", ms: 900 },
      ] }),
      draft: (b) => answer({ status: "no_send", route: "no_send", route_row: b.n === 1 ? "promo" : "says_under_18",
        parts: [], writer: null, attempts: [] }),
    });
    await screen.findByRole("region", { name: "Live settings" });
    skipWait();
    await say("check my page");
    expect(await win("Live settings").findByText("no reply: all writers failed")).toBeTruthy();
    expect(win("Live settings").getByText(
      "euryale-v2.3 http_503 · hermes-4-405b timeout · glm-5.3-flash no_key · deepseek-v4-flash empty")).toBeTruthy();
    expect(await win("Draft").findByText("no reply (promo)")).toBeTruthy();
    await waitFor(() => expect(sendBtn().disabled).toBe(true));
    await say("im 16");
    expect(await win("Draft").findByText("no reply (under 18)")).toBeTruthy();
  });

  it("the window header shows the facts the test Fan gave", async () => {
    mountChat({
      checkpoint: () => answer({ fan_info: { real_name: "Mike", his_age: "31", home_city: "Austin", fetishes: "" } }),
      draft: () => answer(),
    });
    await screen.findByRole("region", { name: "Live settings" });
    expect(win("Live settings").getByTestId("facts").textContent).toBe("No facts yet");
    skipWait();
    await say("im mike, 31, from austin");
    await waitFor(() => expect(win("Live settings").getByTestId("facts").textContent)
      .toBe("name Mike · age 31 · city Austin"));
    expect(win("Draft").getByTestId("facts").textContent).toBe("No facts yet");
  });

  it("renders a GIF part through the Giphy render", async () => {
    mountChat({ checkpoint: () => answer({ parts: [{ text: "lol" }, { gif: "abc123", tag: "cat_wink" }] }),
      draft: () => answer() });
    await screen.findByRole("region", { name: "Live settings" });
    skipWait();
    await say("hey");
    const img = await win("Live settings").findByRole("img", { name: "GIF cat_wink" });
    expect(img.getAttribute("src")).toContain("abc123");
  });

  it("a failed request keeps its Turn number on Retry; a 409 reloads that session", async () => {
    let draftCalls = 0;
    mountChat({
      checkpoint: () => answer(),
      draft: () => {
        draftCalls += 1;
        if (draftCalls === 1) throw new RelayError(503, {}, "relay 503");
        throw new RelayError(409, { row_id: 12 });
      },
    }, { rows: [
      { side: "checkpoint", n: 1, text: "hey", created_at: "2026-11-14T03:00:00Z", ...sessionRow({ parts: [{ text: "the other side" }] }) },
      { side: "draft", n: 1, text: "hey", created_at: "2026-11-14T03:00:01Z", ...sessionRow({ parts: [{ text: "from the reload" }], wait_s: null }) },
    ] });
    await screen.findByRole("region", { name: "Draft" });
    skipWait();
    await say("hey");
    await act(async () => { fireEvent.click(await win("Draft").findByRole("button", { name: "Retry" })); });
    expect(await win("Draft").findByText("from the reload")).toBeTruthy();
    const draftBodies = turnCalls().map((c) => c[1] as Body).filter((b) => b.side === "draft");
    expect(draftBodies.map((b) => b.n)).toEqual([1, 1]);
    const reload = relayGet.mock.calls.map((c) => String(c[0])).find((p) => p.startsWith("/admin/full-ai/test/session"));
    expect(reload).toBe(`/admin/full-ai/test/session?account_id=acc-a&pair=${encodeURIComponent(draftBodies[0].pair)}`);
  });

  it("New chat starts a fresh pair with empty windows", async () => {
    mountChat({ checkpoint: () => answer(), draft: () => answer() });
    await screen.findByRole("region", { name: "Live settings" });
    skipWait();
    await say("hey");
    expect(await win("Live settings").findByText("hey babe")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "New chat" }));
    expect(win("Live settings").queryByText("hey babe")).toBeNull();
    await say("again");
    await waitFor(() => expect(turnCalls().length).toBe(4));
    const pairs = turnCalls().map((c) => (c[1] as Body).pair);
    expect(pairs[2]).not.toBe(pairs[0]);
    expect(turnCalls().slice(2).map((c) => (c[1] as Body).n)).toEqual([1, 1]);
  });

  describe("on a phone held upright", () => {
    const real = window.matchMedia;
    beforeEach(() => {
      window.matchMedia = vi.fn((q: string) => ({
        matches: q === PHONE, media: q, addEventListener: () => {}, removeEventListener: () => {},
      })) as unknown as typeof window.matchMedia;
    });
    afterEach(() => { window.matchMedia = real; });

    it("shows the windows as Live settings / Draft tabs, one at a time", async () => {
      mountChat({ checkpoint: () => answer(), draft: () => answer({ parts: [{ text: "draft says hi" }] }) });
      const tabs = within(await screen.findByRole("tablist", { name: "Test chat windows" }));
      expect(tabs.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Live settings", "Draft"]);
      expect(screen.getByRole("region", { name: "Live settings" })).toBeTruthy();
      expect(screen.queryByRole("region", { name: "Draft" })).toBeNull();
      skipWait();
      await say("hey");
      fireEvent.click(tabs.getByRole("tab", { name: "Draft" }));
      expect(await win("Draft").findByText("draft says hi")).toBeTruthy();
      expect(screen.queryByRole("region", { name: "Live settings" })).toBeNull();
    });

    it("desktop shows both windows and no tabs", async () => {
      window.matchMedia = real;
      mountChat({});
      expect(await screen.findByRole("region", { name: "Live settings" })).toBeTruthy();
      expect(screen.getByRole("region", { name: "Draft" })).toBeTruthy();
      expect(screen.queryByRole("tablist")).toBeNull();
    });
  });
});

const putCalls = () => relayPut.mock.calls.filter((c) => String(c[0]) === "/admin/full-ai/config/draft");
const firstPut = () => waitFor(() => { expect(putCalls().length).toBeGreaterThan(0); return putCalls()[0][1]; });
const postsTo = (path: string) => relayPost.mock.calls.filter((c) => String(c[0]) === path);
const AUDIENCE = "/admin/full-ai/config/audience";
const blockers = () => screen.queryByRole("list", { name: "Live blockers" });
const audiencePuts = () => relayPut.mock.calls.filter((c) => String(c[0]) === AUDIENCE);
const audienceAnswer = (patch: Record<string, unknown>, rev: number) =>
  configBody({ checkpoint: { ...CONFIG, ...patch }, draft: { ...CONFIG, ...patch }, rev });
const btn = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;

const mountSettings = (
  config: unknown = configBody(),
  { put, post, get }: {
    put?: (b: Record<string, unknown>, path: string) => unknown; post?: (path: string, b: Record<string, unknown>) => unknown;
    get?: (path: string) => unknown;
  } = {},
) => {
  relayGet.mockImplementation((path: string) => {
    const p = String(path);
    const extra = get?.(p);
    if (extra !== undefined) return Promise.resolve(extra);
    if (p.startsWith("/admin/automation-rules")) return Promise.resolve({ rules: [] });
    if (p.startsWith("/admin/full-ai/today")) return Promise.resolve(TODAY);
    if (p.startsWith("/admin/full-ai/config")) return typeof config === "function" ? config() : Promise.resolve(config);
    return Promise.resolve(baseGet(p));
  });
  let audienceRev = 3;
  relayPut.mockImplementation((path: string, b: Record<string, unknown>) => {
    try {
      if (put) return Promise.resolve(put(b, String(path)));
      if (String(path) === AUDIENCE) { const { account_id: _a, ...patch } = b; return Promise.resolve(audienceAnswer(patch, ++audienceRev)); }
      return Promise.resolve(configBody({ draft: b.draft, rev: Number(b.rev) + 1 }));
    } catch (e) { return Promise.reject(e); }
  });
  relayPost.mockImplementation((path: string, b: Record<string, unknown>) => {
    try { return Promise.resolve(post ? post(String(path), b) : answer()); } catch (e) { return Promise.reject(e); }
  });
  renderWithProviders(<FullAiChatterPage />, client);
};
const loadedConfig = async () => waitFor(() => expect(settings().getByRole("switch", { name: "GIFs" }).hasAttribute("disabled")).toBe(false));

describe("Full AI Chat page › Settings", () => {
  beforeEach(() => { relayPut.mockReset(); });

  it("holds thirteen controls: LLM keys, reply speed, Human style, Typos, Writer, GIFs, Sexting, Lead-in questions, Questions, Read his photos, Strip emojis, Sell, PPV caption; Save sits on top, above Mode; Model info, Fans with Top spend limit, and Content (Content folders, Prepare content) sit above the Test chat; the config is read for this Creator", async () => {
    mountSettings();
    await loadedConfig();
    const items = [...screen.getByRole("list", { name: "Settings" }).children] as HTMLElement[];
    expect(items.length).toBe(13);
    expect(settings().queryByRole("group", { name: "Mode" })).toBeNull();
    expect(modeGroup()).toBeTruthy();
    expect(within(items[0]).getByText("LLM keys")).toBeTruthy();
    const speed = within(items[1]).getByRole("radiogroup", { name: "Reply speed" });
    expect(within(speed).getAllByRole("radio").map((r) => [r.textContent, r.getAttribute("aria-checked")]))
      .toEqual([["0-2 min", "true"], ["0-15-60 min", "false"]]);
    expect(within(items[2]).getByRole("switch", { name: "Human style" }).getAttribute("aria-checked")).toBe("true");
    expect(within(items[3]).getByRole("switch", { name: "Typos" }).getAttribute("aria-checked")).toBe("true");
    expect((within(items[4]).getByRole("checkbox", { name: "euryale-v2.3" }) as HTMLInputElement).checked).toBe(true);
    expect(within(items[5]).getByRole("switch", { name: "GIFs" }).getAttribute("aria-checked")).toBe("false");
    expect(within(items[6]).getByRole("switch", { name: "Sexting" }).getAttribute("aria-checked")).toBe("true");
    expect(within(items[7]).getByRole("switch", { name: "Lead-in questions" }).getAttribute("aria-checked")).toBe("true");
    const questions = within(items[8]).getByRole("radiogroup", { name: "Questions" });
    expect(within(questions).getAllByRole("radio").map((r) => [r.textContent, r.getAttribute("aria-checked")]))
      .toEqual([["Pick one", "true"], ["Whole list", "false"]]);
    expect(within(items[9]).getByRole("switch", { name: "Read his photos" }).getAttribute("aria-checked")).toBe("true");
    expect(within(items[10]).getByRole("switch", { name: "Strip emojis" }).getAttribute("aria-checked")).toBe("false");
    expect(within(items[11]).getByRole("switch", { name: "Sell" }).getAttribute("aria-checked")).toBe("false");
    const caption = within(items[12]).getByRole("radiogroup", { name: "PPV caption" });
    expect(within(caption).getAllByRole("radio").map((r) => [r.textContent, r.getAttribute("aria-checked")]))
      .toEqual([["Last bubble", "true"], ["Own call", "false"]]);
    // Owner 2026-11-15: Model info and the Content block sit above the Test chat, Save on top of Settings.
    const h2 = (name: string) => screen.getByRole("heading", { level: 2, name });
    const before = (a: Element, b: Element) => (a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0;
    const content = within(h2("Content").closest("section") as HTMLElement);
    expect(content.getByText("Content folders")).toBeTruthy();
    expect(content.getByText("All")).toBeTruthy();
    expect(content.getByRole("button", { name: "Prepare content" })).toBeTruthy();
    expect(before(h2("Model info"), h2("Content"))).toBe(true);
    expect(before(h2("Model info"), h2("Who Full AI answers when Live"))).toBe(true);
    expect(before(h2("Who Full AI answers when Live"), h2("Content"))).toBe(true);
    expect(h2("Who Full AI answers when Live").closest("section")!.contains(screen.getByRole("region", { name: "Who Full AI answers when Live" }))).toBe(true);
    expect(before(h2("Content"), h2("Test chat"))).toBe(true);
    expect(before(btn("Make draft live"), modeGroup())).toBe(true);
    expect(before(btn("Make draft live"), screen.getByRole("list", { name: "Settings" }))).toBe(true);
    expect((audience().getByRole("spinbutton", { name: "Top spend limit" }) as HTMLInputElement).value).toBe("");
    expect(audience().getByText("Every Fan")).toBeTruthy();
    expect(settings().queryByText("Fans")).toBeNull();
    expect(relayGet.mock.calls.some((c) => String(c[0]) === "/admin/full-ai/config?account_id=acc-a")).toBe(true);
  });

  it("LLM keys shows whether each Writer provider (draft + checkpoint) is set, never a value, and links to the keys form", async () => {
    mountSettings(configBody({ checkpoint: { ...CONFIG, writers: ["euryale-v2.3", "glm-5.3-flash"] },
      draft: { ...CONFIG, writers: ["euryale-v2.3", "hermes-4-405b"] } }));
    const keys = within(settings().getAllByRole("listitem")[0]);
    expect(await keys.findByText("NanoGPT set")).toBeTruthy();
    expect(keys.getByText("OpenRouter not set").className).toContain("text-err");
    expect(keys.getByText("Z.ai (GLM) not set").className).toContain("text-err");
    expect(keys.getByText("NanoGPT set").className).not.toContain("text-err");
    expect(keys.queryByText(/DeepSeek/)).toBeNull();
    expect(screen.queryByText(/n4n0/)).toBeNull();
    expect(keys.getByRole("link", { name: "Open keys form" }).getAttribute("href")).toBe("/settings/ai-keys");
  });

  it("LLM keys: a failed owner keys read says so (rwl2 L5)", async () => {
    mountSettings(configBody({ owner_keys: null }));
    const keys = within(settings().getAllByRole("listitem")[0]);
    expect(await keys.findByText("Couldn't read the keys.")).toBeTruthy();
  });

  it("Read his photos on (default) adds DeepInfra to LLM keys; no DeepInfra key warns", async () => {
    mountSettings();
    const keys = within(settings().getAllByRole("listitem")[0]);
    expect((await keys.findByText("DeepInfra not set")).className).toContain("text-err");
    expect(keys.getByText(/Read his photos is on but there is no DeepInfra key/)).toBeTruthy();
  });

  it("Read his photos off on both sides: no DeepInfra in LLM keys, no warning", async () => {
    const off = { ...CONFIG, describe_fan_photos: false };
    mountSettings(configBody({ checkpoint: off, draft: off }));
    const keysOff = within(settings().getAllByRole("listitem")[0]);
    expect(await keysOff.findByText("NanoGPT set")).toBeTruthy();
    expect(keysOff.queryByText(/DeepInfra/)).toBeNull();
    expect(keysOff.queryByText(/Read his photos is on/)).toBeNull();
  });

  it("a control stores the draft at once; Send waits ('Saving draft…') until it is stored", async () => {
    let store: (v: unknown) => void = () => {};
    mountSettings(configBody(), { put: () => new Promise((r) => { store = r; }) });
    await loadedConfig();
    fireEvent.change(composer(), { target: { value: "hey" } });
    expect(sendBtn().disabled).toBe(false);
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "GIFs" })); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, gifs: true }, rev: 3 });
    expect(putCalls()).toHaveLength(1);
    expect(sendBtn().disabled).toBe(true);
    expect(screen.getAllByText("Saving draft…").length).toBe(2);
    await act(async () => { store(configBody({ draft: { ...CONFIG, gifs: true }, rev: 4 })); });
    await waitFor(() => expect(sendBtn().disabled).toBe(false));
    expect(screen.queryByText("Saving draft…")).toBeNull();
    expect(settings().getByRole("switch", { name: "GIFs" }).getAttribute("aria-checked")).toBe("true");
    await act(async () => { fireEvent.click(within(settings().getByRole("radiogroup", { name: "Reply speed" })).getByRole("radio", { name: "0-15-60 min" })); });
    await waitFor(() => expect(putCalls().length).toBe(2));
    expect(putCalls()[1][1]).toEqual({ account_id: "acc-a", draft: { ...CONFIG, gifs: true, reply_speed: "0-15-60" }, rev: 4 });
  });

  it("Typos off stores the five layers with typos off; Human style reads mixed and the Test chat line says Typos off", async () => {
    mountSettings();
    await loadedConfig();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "Typos" })); });
    const style = { texting: true, nonnative: true, spacing: true, typos: false, painful: true };
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, text_style: undefined, style }, rev: 3 });
    await waitFor(() => expect(settings().getByRole("switch", { name: "Typos" }).getAttribute("aria-checked")).toBe("false"));
    expect(settings().getByRole("switch", { name: "Human style" }).getAttribute("aria-checked")).toBe("true");
    expect(settings().getByText("Mixed: typos off. Tap for all off.")).toBeTruthy();
    expect(win("Draft").getByText("Reply 0-2 min · Human style mixed · Typos off · GIFs off · Caption chat")).toBeTruthy();
  });

  it("Typos %: empty = auto, a percent stores typo_pct on blur, 101 snaps back; hidden while Typos is off", async () => {
    mountSettings();
    await loadedConfig();
    const box = () => settings().getByRole("spinbutton", { name: "Typos %" }) as HTMLInputElement;
    expect([box().value, box().placeholder]).toEqual(["", "auto"]);
    await act(async () => { fireEvent.change(box(), { target: { value: "101" } }); fireEvent.blur(box()); });
    expect(putCalls().length).toBe(0);
    expect(box().value).toBe("");
    await act(async () => { fireEvent.change(box(), { target: { value: "30" } }); fireEvent.blur(box()); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, typo_pct: 30 }, rev: 3 });
    await waitFor(() => expect(box().value).toBe("30"));
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "Typos" })); });
    await waitFor(() => expect(settings().queryByRole("spinbutton", { name: "Typos %" })).toBeNull());
  });

  it("GIFs %: shown only while GIFs is on, empty = auto, a percent stores gif_pct on blur, 101 snaps back", async () => {
    mountSettings(configBody({ draft: { ...CONFIG, gifs: true } }));
    await loadedConfig();
    const box = () => settings().getByRole("spinbutton", { name: "GIFs %" }) as HTMLInputElement;
    expect([box().value, box().placeholder]).toEqual(["", "auto"]);
    await act(async () => { fireEvent.change(box(), { target: { value: "101" } }); fireEvent.blur(box()); });
    expect(putCalls().length).toBe(0);
    expect(box().value).toBe("");
    await act(async () => { fireEvent.change(box(), { target: { value: "25" } }); fireEvent.blur(box()); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, gifs: true, gif_pct: 25 }, rev: 3 });
    await waitFor(() => expect(box().value).toBe("25"));
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "GIFs" })); });
    await waitFor(() => expect(settings().queryByRole("spinbutton", { name: "GIFs %" })).toBeNull());
  });

  it.each<[string, string, Record<string, unknown>]>([
    ["Sexting", "sext_on", { sext_on: false }],
    ["Lead-in questions", "lead_in", { lead_in: false }],
    ["Read his photos", "describe_fan_photos", { describe_fan_photos: false }],
    ["Strip emojis", "strip_emojis", { strip_emojis: true }],
  ])("%s: a click stores %s", async (name, _key, patch) => {
    mountSettings();
    await loadedConfig();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name })); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, ...patch }, rev: 3 });
  });

  it.each<[string, string, Record<string, unknown>]>([
    ["Questions", "Whole list", { info_questions: "list" }],
    ["PPV caption", "Own call", { caption_writer: "caption" }],
  ])("%s: picking %s stores it", async (group, radio, patch) => {
    mountSettings();
    await loadedConfig();
    await act(async () => { fireEvent.click(within(settings().getByRole("radiogroup", { name: group })).getByRole("radio", { name: radio })); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, ...patch }, rev: 3 });
  });

  it("Top spend limit: shows dollars, stores cents on blur through the audience write (never the draft), 0 = no limit, empty / bad snaps back", async () => {
    const stored = { ...CONFIG, top_spend_cents: 100000 };
    mountSettings(configBody({ checkpoint: stored, draft: stored }));
    await loadedConfig();
    const box = () => audience().getByRole("spinbutton", { name: "Top spend limit" }) as HTMLInputElement;
    expect(box().value).toBe("1000");
    await act(async () => { fireEvent.change(box(), { target: { value: "" } }); fireEvent.blur(box()); });
    expect(audiencePuts().length).toBe(0);
    expect(box().value).toBe("1000");
    await act(async () => { fireEvent.change(box(), { target: { value: "1000" } }); fireEvent.blur(box()); });
    expect(audiencePuts().length).toBe(0);
    await act(async () => { fireEvent.change(box(), { target: { value: "250.5" } }); fireEvent.blur(box()); });
    expect(audiencePuts()[0][1]).toEqual({ account_id: "acc-a", top_spend_cents: 25050 });
    await waitFor(() => expect(box().value).toBe("250.5"));
    expect(audience().getByRole("status").textContent).toBe("Saved");
    fireEvent.change(box(), { target: { value: "3" } });
    expect(audience().getByRole("status").textContent).toBe("");
    await act(async () => { fireEvent.change(box(), { target: { value: "0" } }); fireEvent.blur(box()); });
    expect(audiencePuts()[1][1]).toEqual({ account_id: "acc-a", top_spend_cents: 0 });
    expect(putCalls().length).toBe(0);
    expect(btn("Make draft live").disabled).toBe(true);   // the bot config's draft is untouched
  });

  it("Top spend limit: a refused write shows beside the box and snaps back", async () => {
    mountSettings(configBody(), { put: () => { throw new RelayError(422, { detail: "top_spend_cents: too big" }, "top_spend_cents: too big"); } });
    await loadedConfig();
    const box = () => audience().getByRole("spinbutton", { name: "Top spend limit" }) as HTMLInputElement;
    await act(async () => { fireEvent.change(box(), { target: { value: "5" } }); fireEvent.blur(box()); });
    expect(await audience().findByText("top_spend_cents: too big")).toBeTruthy();
    expect(audience().getByRole("status").textContent).toBe("");
    expect(box().value).toBe("");
  });

  it("Fans: per OF fan list Include / Exclude / Neither; Save sends the whole fans object", async () => {
    const lists = { list: [{ id: 11, name: "VIP", usersCount: 4, type: "custom" }, { id: 12, name: "Cheap", usersCount: 9, type: "custom" },
      { id: "fans", name: "Fans", type: "build-in" }, { id: 13, name: "Old", usersCount: 2, type: "custom" }], hasMore: false };
    const stored = { ...CONFIG, fans: { include: [13], exclude: [] } };
    mountSettings(configBody({ checkpoint: stored, draft: stored }), {
      get: (p) => (p.startsWith("/api/of/v2/lists") ? lists : undefined),
    });
    await loadedConfig();
    expect(audience().getByText("1 included")).toBeTruthy();
    await act(async () => { fireEvent.click(btn("Choose fans")); });
    const dialog = within(await screen.findByRole("dialog", { name: "Fans" }));
    const seg = (name: string) => within(dialog.getByRole("radiogroup", { name }));
    expect(await dialog.findByRole("radiogroup", { name: "VIP" })).toBeTruthy();
    expect(dialog.queryByRole("radiogroup", { name: "Fans" })).toBeNull();
    expect(seg("Old").getByRole("radio", { name: "Include" }).getAttribute("aria-checked")).toBe("true");
    expect(seg("VIP").getByRole("radio", { name: "Neither" }).getAttribute("aria-checked")).toBe("true");
    fireEvent.click(seg("VIP").getByRole("radio", { name: "Include" }));
    fireEvent.click(seg("Cheap").getByRole("radio", { name: "Exclude" }));
    fireEvent.click(seg("Old").getByRole("radio", { name: "Neither" }));
    await act(async () => { fireEvent.click(dialog.getByRole("button", { name: "Save" })); });
    expect(audiencePuts().map((c) => c[1])).toEqual([{ account_id: "acc-a", fans: { include: [11], exclude: [12] } }]);
    expect(putCalls().length).toBe(0);
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(audience().getByText("1 included · 1 excluded")).toBeTruthy());
    expect(btn("Make draft live").disabled).toBe(true);   // nothing for the bot config's Make draft live to copy
    expect(relayGet.mock.calls.some((c) => String(c[0]).startsWith("/api/of/v2/lists") && c[1]?.accountId === "acc-a")).toBe(true);
  });

  it("Fans: Cancel stores nothing", async () => {
    mountSettings(configBody(), { get: (p) => (p.startsWith("/api/of/v2/lists") ? { list: [{ id: 11, name: "VIP" }] } : undefined) });
    await loadedConfig();
    await act(async () => { fireEvent.click(btn("Choose fans")); });
    const dialog = within(await screen.findByRole("dialog", { name: "Fans" }));
    fireEvent.click(within(await dialog.findByRole("radiogroup", { name: "VIP" })).getByRole("radio", { name: "Exclude" }));
    await act(async () => { fireEvent.click(dialog.getByRole("button", { name: "Cancel" })); });
    expect(audiencePuts().length).toBe(0);
    expect(audience().getByText("Every Fan")).toBeTruthy();
  });

  it("Fans while Live: no list is stored at once (every Fan), no popup, the Mode stays Live", async () => {
    modeRead = { ...MODE_OFF, mode: "live" };
    const stored = { ...CONFIG, fans: { include: [11], exclude: [] } };
    mountSettings(configBody({ checkpoint: stored, draft: stored }), {
      get: (p) => (p.startsWith("/api/of/v2/lists") ? { list: [{ id: 11, name: "VIP" }] } : undefined),
      put: (b) => audienceAnswer({ fans: b.fans }, 4),
    });
    await loadedConfig();
    await act(async () => { fireEvent.click(btn("Choose fans")); });
    const dialog = within(await screen.findByRole("dialog", { name: "Fans" }));
    fireEvent.click(within(await dialog.findByRole("radiogroup", { name: "VIP" })).getByRole("radio", { name: "Neither" }));
    await act(async () => { fireEvent.click(dialog.getByRole("button", { name: "Save" })); });
    const none = { include: [], exclude: [] };
    expect(relayPut.mock.calls.map((c) => [String(c[0]), (c[1] as Record<string, unknown>).fans])).toEqual([[AUDIENCE, none]]);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    await waitFor(() => expect(audience().getByText("Every Fan")).toBeTruthy());
    expect(blockers()).toBeNull();
  });

  it("GIFs %: no box while GIFs is off", async () => {
    mountSettings();
    await loadedConfig();
    expect(settings().queryByRole("spinbutton", { name: "GIFs %" })).toBeNull();
  });

  it("Writers: tick adds at the end, untick drops, Make Writer moves first; the last one and a full chain are locked", async () => {
    mountSettings(configBody({ draft: { ...CONFIG, writers: ["euryale-v2.3", "hermes-4-405b"] },
      writer_models: ["deepseek-v4-flash", "euryale-v2.3", "hermes-4-405b"] }));
    await loadedConfig();
    const box = (m: string) => settings().getByRole("checkbox", { name: m }) as HTMLInputElement;
    expect(["euryale-v2.3", "hermes-4-405b", "deepseek-v4-flash"].map((m) => box(m).checked)).toEqual([true, true, false]);
    expect(settings().getByText("#2")).toBeTruthy();
    await act(async () => { fireEvent.click(box("deepseek-v4-flash")); });
    expect(await firstPut()).toEqual({ account_id: "acc-a",
      draft: { ...CONFIG, writers: ["euryale-v2.3", "hermes-4-405b", "deepseek-v4-flash"] }, rev: 3 });
    await waitFor(() => expect(box("deepseek-v4-flash").checked).toBe(true));
    expect(win("Draft").getByText("Writers euryale-v2.3 → hermes-4-405b → deepseek-v4-flash")).toBeTruthy();
    expect(win("Live settings").getByText("Writers euryale-v2.3")).toBeTruthy();
    await act(async () => { fireEvent.click(box("euryale-v2.3")); });
    expect(putCalls()[1][1]).toEqual({ account_id: "acc-a",
      draft: { ...CONFIG, writers: ["hermes-4-405b", "deepseek-v4-flash"] }, rev: 4 });
    await waitFor(() => expect(box("euryale-v2.3").checked).toBe(false));
    await act(async () => { fireEvent.click(settings().getByRole("button", { name: "Make Writer" })); });
    expect(putCalls()[2][1]).toEqual({ account_id: "acc-a",
      draft: { ...CONFIG, writers: ["deepseek-v4-flash", "hermes-4-405b"] }, rev: 5 });
  });

  it("Writers: the only Writer cannot be unticked", async () => {
    mountSettings(configBody({ writer_models: ["euryale-v2.3", "hermes-4-405b"] }));
    await loadedConfig();
    expect((settings().getByRole("checkbox", { name: "euryale-v2.3" }) as HTMLInputElement).disabled).toBe(true);
    expect((settings().getByRole("checkbox", { name: "hermes-4-405b" }) as HTMLInputElement).disabled).toBe(false);
  });

  it("a refused draft shows its field errors and keeps Send waiting", async () => {
    mountSettings(configBody(), { put: () => { throw new RelayError(422, { errors: ["Human style: must be on or off"] }); } });
    await loadedConfig();
    fireEvent.change(composer(), { target: { value: "hey" } });
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "Human style" })); });
    expect(await screen.findByText("Human style: must be on or off")).toBeTruthy();
    expect(sendBtn().disabled).toBe(true);
    expect(screen.getByText("Draft not saved: fix it or Reload")).toBeTruthy();
  });

  it("Make draft live makes the draft the checkpoint, then Roll back swaps back; each disabled with nothing to do; the status line follows", async () => {
    const draft = { ...CONFIG, gifs: true };
    mountSettings(configBody({ draft }), {
      post: (path, b) => path === "/admin/full-ai/config/save"
        ? configBody({ checkpoint: draft, previous: CONFIG, draft, rev: Number(b.rev) + 1 })
        : configBody({ checkpoint: CONFIG, previous: draft, draft, rev: Number(b.rev) + 1 }),
    });
    await loadedConfig();
    expect(btn("Roll back").disabled).toBe(true);
    await waitFor(() => expect(btn("Make draft live").disabled).toBe(false));
    expect(screen.getByText(
      "Draft differs from the Live settings in 1: gifs. The Live settings stay until you tap Make draft live.")).toBeTruthy();
    await act(async () => { fireEvent.click(btn("Make draft live")); });
    expect(postsTo("/admin/full-ai/config/save").map((c) => c[1])).toEqual([{ account_id: "acc-a", rev: 3 }]);
    await waitFor(() => expect(btn("Roll back").disabled).toBe(false));
    expect(btn("Make draft live").disabled).toBe(true);
    expect(screen.getByText("Draft matches the saved Live settings.")).toBeTruthy();
    await act(async () => { fireEvent.click(btn("Roll back")); });
    expect(postsTo("/admin/full-ai/config/rollback").map((c) => c[1])).toEqual([{ account_id: "acc-a", rev: 4 }]);
    await waitFor(() => expect(btn("Make draft live").disabled).toBe(false)); // the draft differs from the restored checkpoint again
    await act(async () => { fireEvent.click(btn("Roll back")); });
    expect(postsTo("/admin/full-ai/config/rollback").map((c) => c[1])).toEqual([{ account_id: "acc-a", rev: 4 }, { account_id: "acc-a", rev: 5 }]);
  });

  it("a draft stored meanwhile elsewhere shows a reload message instead of overwriting; Reload reads it again", async () => {
    mountSettings(configBody({ draft: { ...CONFIG, gifs: true } }), {
      post: () => { throw new RelayError(409, { detail: "Someone saved this config meanwhile. Reload.", rev: 9 }); },
    });
    await loadedConfig();
    await waitFor(() => expect(btn("Make draft live").disabled).toBe(false));
    await act(async () => { fireEvent.click(btn("Make draft live")); });
    expect(await screen.findByText("Someone saved this config meanwhile. Reload.")).toBeTruthy();
    expect(btn("Make draft live").disabled).toBe(true);
    expect(settings().getByRole("switch", { name: "GIFs" }).hasAttribute("disabled")).toBe(true);
    const reads = () => relayGet.mock.calls.filter((c) => String(c[0]).startsWith("/admin/full-ai/config")).length;
    const before = reads();
    await act(async () => { fireEvent.click(btn("Reload")); });
    await waitFor(() => expect(reads()).toBe(before + 1));
    await waitFor(() => expect(screen.queryByText("Someone saved this config meanwhile. Reload.")).toBeNull());
  });

  it("a Make draft live refused with a 409 without rev shows the server's words beside it, not the reload line", async () => {
    const refused = "Not allowed now.";
    mountSettings(configBody({ draft: { ...CONFIG, gifs: true } }), {
      post: () => { throw new RelayError(409, { detail: refused }, refused); },
    });
    await loadedConfig();
    await waitFor(() => expect(btn("Make draft live").disabled).toBe(false));
    await act(async () => { fireEvent.click(btn("Make draft live")); });
    expect(await screen.findByText(refused)).toBeTruthy();
    expect(screen.queryByText(STALE_TEXT)).toBeNull();
    expect(settings().getByRole("switch", { name: "GIFs" }).hasAttribute("disabled")).toBe(false);
  });

  it("JSON shows the Live settings (checkpoint) next to the Draft; saving the Live side PUTs the checkpoint and adopts the answer", async () => {
    const old = { ...CONFIG, gifs: true };
    mountSettings(configBody(), { put: (b) => configBody({ checkpoint: b.checkpoint, previous: CONFIG, rev: 4 }) });
    await loadedConfig();
    fireEvent.click(btn("JSON (Live + Draft)"));
    const ck = await screen.findByRole("textbox", { name: "Live settings · what fans get JSON" }) as HTMLTextAreaElement;
    expect(JSON.parse(ck.value)).toEqual(CONFIG);
    fireEvent.change(ck, { target: { value: "{bad" } });
    expect((within(screen.getByRole("dialog")).getByRole("button", { name: "Save Live settings" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(ck, { target: { value: JSON.stringify(old) } });
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save Live settings" })); });
    const ckPuts = relayPut.mock.calls.filter((c) => String(c[0]) === "/admin/full-ai/config/checkpoint");
    expect(ckPuts.map((c) => c[1])).toEqual([{ account_id: "acc-a", checkpoint: old, rev: 3 }]);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(win("Live settings").getByText("Reply 0-2 min · Human style on · GIFs on · Caption chat")).toBeTruthy();
    await waitFor(() => expect(btn("Roll back").disabled).toBe(false));
  });

  it("JSON shows the All settings table: one row per reference key, Live and Draft columns, Changed on a draft value off the Live one", async () => {
    mountSettings(configBody({ draft: { ...CONFIG, gifs: true } }));
    await loadedConfig();
    fireEvent.click(btn("JSON (Live + Draft)"));
    const table = await within(screen.getByRole("dialog")).findByRole("table", { name: "All settings" });
    expect(within(screen.getByRole("dialog")).getByText("All settings", { selector: "h3" })).toBeTruthy();
    expect(within(table).getAllByRole("columnheader").map((c) => c.textContent))
      .toEqual(["Setting", "Default", "Live", "Draft", "Allowed", "What it does", "Where"]);
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows.map((r) => within(r).getAllByRole("cell")[0].textContent)).toEqual(REFERENCE.map((r) => r.key));
    const row = (key: string) => rows[REFERENCE.findIndex((r) => r.key === key)];
    expect(within(row("gifs")).getAllByRole("cell").map((c) => c.textContent))
      .toEqual(["gifs", "false", "false", "trueChanged", "true | false", "Sticker GIFs in her replies.", "GIFs"]);
    expect(within(row("reply_speed")).queryByText("Changed")).toBeNull();
    expect(within(row("sext_on")).getAllByRole("cell").map((c) => c.textContent)[6]).toBe("JSON");
    expect(within(table).getAllByText("Changed").length).toBe(1);
  });

  it("JSON opens the full draft in the raw JSON editor; a field error is shown, a good one stores and closes", async () => {
    let calls = 0;
    mountSettings(configBody(), {
      put: (b) => {
        calls += 1;
        if (calls === 1) throw new RelayError(422, { errors: ["writer_timeout_s: must be a number of seconds from 5 to 60"] });
        return configBody({ draft: b.draft, rev: 4 });
      },
    });
    await loadedConfig();
    fireEvent.click(btn("JSON (Live + Draft)"));
    const box = await screen.findByRole("textbox", { name: "Draft · Test chat only JSON" }) as HTMLTextAreaElement;
    expect(JSON.parse(box.value)).toEqual(CONFIG);
    fireEvent.change(box, { target: { value: JSON.stringify({ ...CONFIG, writer_timeout_s: 1 }) } });
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save draft" })); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, writer_timeout_s: 1 }, rev: 3 });
    expect(await within(screen.getByRole("dialog")).findByText(/writer_timeout_s: must be a number of seconds from 5 to 60/)).toBeTruthy();
    fireEvent.change(box, { target: { value: JSON.stringify({ ...CONFIG, writer_timeout_s: 30 }) } });
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save draft" })); });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(putCalls()[1][1]).toEqual({ account_id: "acc-a", draft: { ...CONFIG, writer_timeout_s: 30 }, rev: 3 });
  });

  it("Reload is the way back from a refused edit: it drops the edit and Send works again; also after a failed read", async () => {
    let reads = 0;
    const read = () => (++reads === 1 ? Promise.reject(new Error("relay down")) : Promise.resolve(configBody()));
    mountSettings(read, { put: () => { throw new RelayError(422, { errors: ["writer_timeout_s: must be a number of seconds from 5 to 60"] }); } });
    expect(await screen.findByText("Couldn't read the Full AI config: relay down")).toBeTruthy();
    await act(async () => { fireEvent.click(btn("Reload")); });
    await loadedConfig();
    expect(screen.queryByRole("button", { name: "Reload" })).toBeNull();
    fireEvent.click(btn("JSON (Live + Draft)"));
    const box = await screen.findByRole("textbox", { name: "Draft · Test chat only JSON" });
    fireEvent.change(box, { target: { value: JSON.stringify({ ...CONFIG, writer_timeout_s: 1 }) } });
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save draft" })); });
    await within(screen.getByRole("dialog")).findByText(/writer_timeout_s: must be a number/);
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Cancel" }));
    fireEvent.change(composer(), { target: { value: "hey" } });
    expect(sendBtn().disabled).toBe(true);
    await act(async () => { fireEvent.click(btn("Reload")); });
    await waitFor(() => expect(sendBtn().disabled).toBe(false));
    expect(screen.queryByText("Draft not saved: fix it or Reload")).toBeNull();
    fireEvent.click(btn("JSON (Live + Draft)"));
    expect(JSON.parse((await screen.findByRole("textbox", { name: "Draft · Test chat only JSON" }) as HTMLTextAreaElement).value)).toEqual(CONFIG);
  });

  it("the persona block (Model info) sits here with 'not part of the Live settings / Draft' next to its Save", async () => {
    mountSettings();
    expect(await screen.findByRole("textbox", { name: "Model info" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Make persona from the Creator's images" })).toBeTruthy();
    const save = btn("Save model info");
    expect(within(save.parentElement as HTMLElement)
      .getByText("Saves for every live chat on this Creator now (not part of the Live settings / Draft)")).toBeTruthy();
  });
});

describe("Full AI Chat page › applied draft", () => {
  beforeEach(() => { relayPut.mockReset(); });
  const slower = { ...CONFIG, reply_speed: "0-15-60" };
  const mountApplied = (opts: Parameters<typeof mountSettings>[1] = {}) => {
    let body = configBody();
    mountSettings(() => Promise.resolve(body), opts);
    return async () => {
      body = configBody({ draft: slower, rev: 4 });
      await act(async () => { await client.invalidateQueries({ queryKey: fullAiConfigKey("acc-a") }); });
    };
  };
  const speed = () => within(settings().getByRole("radiogroup", { name: "Reply speed" }));
  const bar = () => screen.queryByRole("group", { name: "Draft changed elsewhere" });

  it("with no unsaved edit, the settings column and the Draft window header adopt it; the next draft write uses its rev", async () => {
    const apply = mountApplied();
    await loadedConfig();
    expect(win("Draft").getByText("Reply 0-2 min · Human style on · GIFs off · Caption chat")).toBeTruthy();
    await apply();
    await waitFor(() => expect(speed().getByRole("radio", { name: "0-15-60 min" }).getAttribute("aria-checked")).toBe("true"));
    expect(win("Draft").getByText("Reply 0-15-60 min · Human style on · GIFs off · Caption chat")).toBeTruthy();
    expect(win("Live settings").getByText("Reply 0-2 min · Human style on · GIFs off · Caption chat")).toBeTruthy();
    expect(bar()).toBeNull();
    fireEvent.change(composer(), { target: { value: "hey" } });
    expect(sendBtn().disabled).toBe(false);
    expect(btn("Make draft live").disabled).toBe(false);
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "GIFs" })); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...slower, gifs: true }, rev: 4 });
  });

  it("with an unsaved edit, raises Keep mine / Take theirs and keeps the page's draft; Send and Save off", async () => {
    const apply = mountApplied({ put: () => { throw new RelayError(422, { errors: ["gifs: bad"] }); } });
    await loadedConfig();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "GIFs" })); });
    await screen.findByText("gifs: bad");
    await apply();
    await waitFor(() => expect(bar()).toBeTruthy());
    expect(settings().getByRole("switch", { name: "GIFs" }).getAttribute("aria-checked")).toBe("true");
    expect(speed().getByRole("radio", { name: "0-2 min" }).getAttribute("aria-checked")).toBe("true");
    fireEvent.change(composer(), { target: { value: "hey" } });
    expect([sendBtn().disabled, btn("Make draft live").disabled]).toEqual([true, true]);
    expect([settings().getByRole("switch", { name: "Sell" }).hasAttribute("disabled"), btn("Choose").disabled]).toEqual([true, true]);
    expect(screen.getByText("Keep mine or Take theirs first")).toBeTruthy();
    await act(async () => { fireEvent.click(btn("Take theirs")); });
    expect(bar()).toBeNull();
    expect(speed().getByRole("radio", { name: "0-15-60 min" }).getAttribute("aria-checked")).toBe("true");
    expect(settings().getByRole("switch", { name: "GIFs" }).getAttribute("aria-checked")).toBe("false");
    expect(sendBtn().disabled).toBe(false);
    expect(putCalls().length).toBe(1);
  });

  it("Keep mine re-stores the page's draft on the applied rev", async () => {
    let calls = 0;
    const apply = mountApplied({
      put: (b) => {
        if (++calls === 1) throw new RelayError(422, { errors: ["gifs: bad"] });
        return configBody({ draft: b.draft, rev: Number(b.rev) + 1 });
      },
    });
    await loadedConfig();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "GIFs" })); });
    await screen.findByText("gifs: bad");
    await apply();
    await waitFor(() => expect(bar()).toBeTruthy());
    await act(async () => { fireEvent.click(btn("Keep mine")); });
    expect(putCalls()[1][1]).toEqual({ account_id: "acc-a", draft: { ...CONFIG, gifs: true }, rev: 4 });
    await waitFor(() => expect(bar()).toBeNull());
    fireEvent.change(composer(), { target: { value: "hey" } });
    await waitFor(() => expect(sendBtn().disabled).toBe(false));
    expect(settings().getByRole("switch", { name: "GIFs" }).getAttribute("aria-checked")).toBe("true");
  });

  it("JSON open while an Apply lands: both Save buttons go off and the alert says to copy the text first (rwl-c R2-3)", async () => {
    const apply = mountApplied();
    await loadedConfig();
    fireEvent.click(btn("JSON (Live + Draft)"));
    const box = await screen.findByRole("textbox", { name: "Draft · Test chat only JSON" }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: JSON.stringify({ ...CONFIG, gifs: true }) } });
    await apply();
    await waitFor(() => expect(speed().getByRole("radio", { name: "0-15-60 min" }).getAttribute("aria-checked")).toBe("true"));
    const dialog = within(screen.getByRole("dialog"));
    expect(dialog.getByRole("alert").textContent).toMatch(/changed elsewhere since you opened this.*Copy your text before Cancel/);
    for (const name of ["Save draft", "Save Live settings"]) {
      const b = dialog.getByRole("button", { name }) as HTMLButtonElement;
      expect(b.disabled).toBe(true);
      await act(async () => { fireEvent.click(b); });
    }
    expect(relayPut).not.toHaveBeenCalled();
    expect(box.value).toBe(JSON.stringify({ ...CONFIG, gifs: true }));
    expect(screen.queryByText("Someone saved this config meanwhile. Reload.")).toBeNull();
  });

  it("JSON open while an Apply lands: untouched boxes still close on Escape; reopened they show the newer draft", async () => {
    const apply = mountApplied();
    await loadedConfig();
    fireEvent.click(btn("JSON (Live + Draft)"));
    await screen.findByRole("textbox", { name: "Draft · Test chat only JSON" });
    await apply();
    await waitFor(() => expect(speed().getByRole("radio", { name: "0-15-60 min" }).getAttribute("aria-checked")).toBe("true"));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.click(btn("JSON (Live + Draft)"));
    const box = await screen.findByRole("textbox", { name: "Draft · Test chat only JSON" }) as HTMLTextAreaElement;
    expect(JSON.parse(box.value)).toEqual(slower);
    expect(within(screen.getByRole("dialog")).queryByText(/changed elsewhere since you opened this/)).toBeNull();
  });

  it("JSON open: a config stored elsewhere the page has not read yet still answers 409 on the opened rev (rwl-c R2-3)", async () => {
    mountApplied({
      put: (b) => {
        if (b.rev !== 4) throw new RelayError(409, { detail: "Someone saved this config meanwhile. Reload.", rev: 4 });
        return configBody({ checkpoint: b.checkpoint, previous: CONFIG, draft: slower, rev: 5 });
      },
    });
    await loadedConfig();
    fireEvent.click(btn("JSON (Live + Draft)"));
    const ck = await screen.findByRole("textbox", { name: "Live settings · what fans get JSON" });
    fireEvent.change(ck, { target: { value: JSON.stringify({ ...CONFIG, gifs: true }) } });
    await act(async () => { fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Save Live settings" })); });
    const ckPuts = relayPut.mock.calls.filter((c) => String(c[0]) === "/admin/full-ai/config/checkpoint");
    expect(ckPuts.map((c) => c[1].rev)).toEqual([3]);
    expect(await within(screen.getByRole("dialog")).findByText("Someone saved this config meanwhile. Reload.")).toBeTruthy();
  });

  it("an Apply read while the page's own draft PUT is out is adopted once that PUT lands (rwl-c F5)", async () => {
    let body = configBody();
    let land: (v: unknown) => void = () => {};
    mountSettings(() => Promise.resolve(body), { put: () => new Promise((r) => { land = r; }) });
    await loadedConfig();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "GIFs" })); });
    body = configBody({ draft: slower, rev: 5 });
    const reads = () => relayGet.mock.calls.filter((c) => String(c[0]).startsWith("/admin/full-ai/config")).length;
    const before = reads();
    await act(async () => { await client.invalidateQueries({ queryKey: fullAiConfigKey("acc-a") }); });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect([reads(), speed().getByRole("radio", { name: "0-2 min" }).getAttribute("aria-checked")]).toEqual([before + 1, "true"]);
    await act(async () => { land(configBody({ draft: { ...CONFIG, gifs: true }, rev: 4 })); });
    await waitFor(() => expect(speed().getByRole("radio", { name: "0-15-60 min" }).getAttribute("aria-checked")).toBe("true"));
    expect(bar()).toBeNull();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "Sell" })); });
    expect(putCalls()[1][1]).toMatchObject({ rev: 5 });
  });

  it("an equal rev on refetch changes nothing", async () => {
    mountSettings();
    await loadedConfig();
    const reads = () => relayGet.mock.calls.filter((c) => String(c[0]).startsWith("/admin/full-ai/config")).length;
    const before = reads();
    await act(async () => { await client.invalidateQueries({ queryKey: fullAiConfigKey("acc-a") }); });
    expect(reads()).toBe(before + 1);
    expect(bar()).toBeNull();
    expect(speed().getByRole("radio", { name: "0-2 min" }).getAttribute("aria-checked")).toBe("true");
  });
});

describe("Full AI Chat page › Selling settings", () => {
  beforeEach(() => { relayPut.mockReset(); });
  const FOLDERS = { include: [], exclude: ["of:9"] };
  const mountSell = (opts: Parameters<typeof mountSettings>[1] = {}, prepare: () => unknown = () => PREPARE_IDLE) =>
    mountSettings(configBody({ draft: { ...CONFIG, folders: FOLDERS } }), { ...opts, get: (p) => {
      if (p.startsWith("/admin/vault-ai/internal-folders")) return { list: [{ id: 4, name: "AI-lingerie", items: 12 }] };
      if (p.startsWith("/admin/vault-ai/of-folders")) return { list: [{ id: 7, name: "Beach", mediaCount: 30, builtin: false }] };
      if (p.startsWith("/admin/full-ai/prepare-content/status")) return prepare();
      return undefined;
    } });

  it("Sell stores sell_on in the draft at once", async () => {
    mountSell();
    await loadedConfig();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "Sell" })); });
    expect(await firstPut()).toEqual({ account_id: "acc-a", draft: { ...CONFIG, folders: FOLDERS, sell_on: true }, rev: 3 });
  });

  it("the Sell settings group shows only with Sell on: eight switches, all on by default; a click stores its off value", async () => {
    mountSettings();
    await loadedConfig();
    const group = () => screen.queryByRole("list", { name: "Sell settings" });
    expect(group()).toBeNull();
    expect(settings().queryByRole("switch", { name: "Unasked offers" })).toBeNull();
    expect(settings().queryByText("Test chat + live.")).toBeNull();
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "Sell" })); });
    await waitFor(() => expect(group()).not.toBeNull());
    const sws = within(group()!).getAllByRole("switch") as HTMLButtonElement[];
    expect(sws.map((s) => [s.getAttribute("aria-label"), s.getAttribute("aria-checked"), s.disabled])).toEqual(
      ["Unasked offers", "Chat tease", "Implied asks", "Nearest piece", "Fill the set", "Match his count", "Spacing", "He likes"]
        .map((n) => [n, "true", false]));
    expect(settings().getByText("Test chat + live.")).toBeTruthy();
    const items = [...screen.getByRole("list", { name: "Settings" }).children] as HTMLElement[];
    expect(items.length).toBe(13);
    expect(within(items[11]).getByRole("list", { name: "Sell settings" })).toBeTruthy();
    const sw = (name: string) => within(group()!).getByRole("switch", { name }) as HTMLButtonElement;
    await act(async () => { fireEvent.click(sw("Unasked offers")); });
    expect(putCalls()[1][1]).toEqual({ account_id: "acc-a", draft: { ...CONFIG, sell_on: true, draft_questions: false }, rev: 4 });
    await waitFor(() => expect(sw("Unasked offers").getAttribute("aria-checked")).toBe("false"));
    await act(async () => { fireEvent.click(sw("Nearest piece")); });
    expect(putCalls()[2][1]).toEqual({ account_id: "acc-a",
      draft: { ...CONFIG, sell_on: true, draft_questions: false, sell_nearest: "off" }, rev: 5 });
    await waitFor(() => expect(sw("Nearest piece").getAttribute("aria-checked")).toBe("false"));
    await act(async () => { fireEvent.click(sw("Nearest piece")); });
    expect(putCalls()[3][1]).toEqual({ account_id: "acc-a",
      draft: { ...CONFIG, sell_on: true, draft_questions: false, sell_nearest: "note" }, rev: 6 });
    await waitFor(() => expect(sw("Nearest piece").getAttribute("aria-checked")).toBe("true"));
    await act(async () => { fireEvent.click(sw("Match his count")); });
    expect(putCalls()[4][1]).toEqual({ account_id: "acc-a",
      draft: { ...CONFIG, sell_on: true, draft_questions: false, sell_nearest: "note", sell_count: false }, rev: 7 });
    await act(async () => { fireEvent.click(settings().getByRole("switch", { name: "Sell" })); });
    await waitFor(() => expect(group()).toBeNull());
  });

  it("Content folders: All by default; nothing ticked refuses Save; a picked folder stores include with the stored exclude", async () => {
    mountSell();
    await loadedConfig();
    await act(async () => { fireEvent.click(btn("Choose")); });
    const dialog = within(await screen.findByRole("dialog", { name: "Content folders" }));
    expect(await dialog.findByRole("checkbox", { name: /AI-lingerie/ })).toBeTruthy();
    expect(dialog.getByRole("checkbox", { name: /Beach/ })).toBeTruthy();
    const all = dialog.getByRole("checkbox", { name: /All/ }) as HTMLInputElement;
    expect(all.checked).toBe(true);
    fireEvent.click(all);
    expect((dialog.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    expect(dialog.getByText("pick at least one folder, or All")).toBeTruthy();
    fireEvent.click(dialog.getByRole("checkbox", { name: /AI-lingerie/ }));
    await act(async () => { fireEvent.click(dialog.getByRole("button", { name: "Save" })); });
    expect(await firstPut()).toEqual({
      account_id: "acc-a", draft: { ...CONFIG, folders: { include: ["vf:4"], exclude: ["of:9"] } }, rev: 3,
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(screen.getByText("1 picked")).toBeTruthy());
  });

  it("Prepare content starts only on the click and lists each step with its state and counts", async () => {
    const skipped = (name: string, detail: string) => ({ name, state: "skipped", detail, counts: {} });
    mountSell({ post: (path) => (path === "/admin/full-ai/prepare-content" ? {
      run_id: "r1", started_at: "2026-11-14T03:00:00Z", finished_at: "2026-11-14T03:00:01Z",
      steps: [skipped("harvest", "already harvested"), skipped("describe", "every item described and flagged"),
        { name: "folders", state: "done", detail: "", counts: { folders: 3, items: 40 } },
        { name: "feet", state: "done", detail: "", counts: { filed: 2, to_check: 15 } }],
    } : answer()) });
    await loadedConfig();
    await waitFor(() => expect(relayGet.mock.calls.some((c) => String(c[0]).startsWith("/admin/full-ai/prepare-content/status"))).toBe(true));
    expect(postsTo("/admin/full-ai/prepare-content").length).toBe(0);
    await act(async () => { fireEvent.click(btn("Prepare content")); });
    expect(postsTo("/admin/full-ai/prepare-content")[0][1]).toEqual({ account_id: "acc-a" });
    expect((await screen.findByTestId("prepare-harvest")).textContent).toBe("Harvest skippedalready harvested");
    expect(screen.getByTestId("prepare-describe").textContent).toBe("Describe skippedevery item described and flagged");
    expect(screen.getByTestId("prepare-folders").textContent).toBe("Folders done · folders 3 · items 40");
    expect(screen.getByTestId("prepare-feet").textContent).toBe("Feet pack done · filed 2 · to_check 15");
  });

  it("Prepare content polls the status every 2 s while it runs, then stops", async () => {
    let reads = 0;
    const run = (finished: boolean) => ({ run_id: "r1", started_at: "x", finished_at: finished ? "y" : null,
      steps: [{ name: "harvest", state: finished ? "done" : "running", detail: "", counts: { seen: 100, pages: 1 } }] });
    mountSell({}, () => run(++reads > 1));
    await loadedConfig();
    expect((await screen.findByTestId("prepare-harvest")).textContent).toBe("Harvest running · seen 100 · pages 1");
    expect(btn("Preparing…").disabled).toBe(true);
    await waitFor(() => expect(screen.getByTestId("prepare-harvest").textContent).toBe("Harvest done · seen 100 · pages 1"),
      { timeout: 5_000 });
    expect(postsTo("/admin/full-ai/prepare-content").length).toBe(0);
  });
});

describe("Full AI Chat page › PPV bubble", () => {
  const ITEMS = [{ id: 21, kind: "video", seconds: 42 }, { id: 22, kind: "video", seconds: 30 }, { id: 23, kind: "photo", seconds: null }];
  const offer = (price_cents: number) => ({ kind: "offer", ref: 21, price_cents, list_cents: price_cents, media: [21, 22], previews: [23],
    ...(price_cents ? { items: ITEMS } : {}), refusal: null });
  const ppvAnswer = (row_id: number, price_cents: number) => answer({
    row_id, route: "sell_now", offer: offer(price_cents),
    parts: [{ text: "u want this?", ppv: { ref: 21, price_cents, media: [21, 22], previews: [23] } }],
  });
  const settleCalls = () => postsTo("/admin/full-ai/test/settle");
  const mountPpv = async (settle: (b: Record<string, unknown>) => unknown = (b) => ({ row_id: b.row_id, outcome: b.outcome })) => {
    mountChat({ checkpoint: () => ppvAnswer(31, 1500), draft: () => ppvAnswer(32, 0) });
    const inner = relayPost.getMockImplementation()!;
    relayPost.mockImplementation((path: string, b: Body & Record<string, unknown>) => {
      if (String(path) !== "/admin/full-ai/test/settle") return inner(path, b);
      try { return Promise.resolve(settle(b)); } catch (e) { return Promise.reject(e); }
    });
    await screen.findByRole("region", { name: "Live settings" });
    skipWait();
    await say("send me pics");
    await win("Live settings").findByTestId("ppv");
  };

  it("shows the Pick's mirror thumbnails and the price; Buy / Decline only on the priced unsettled bubble", async () => {
    await mountPpv();
    const cp = within(win("Live settings").getByTestId("ppv"));
    expect([...win("Live settings").getByTestId("ppv").querySelectorAll("img")].map((i) => i.getAttribute("src"))).toEqual([21, 22, 23].map(
      (id) => `/admin/vault-ai/thumb?account_id=acc-a&media_id=${id}`));
    expect(cp.getByText("$15")).toBeTruthy();
    expect(cp.getByTestId("ppv-media").textContent).toBe("2 videos · 1:12");
    expect(win("Live settings").getByRole("button", { name: "Buy" })).toBeTruthy();
    expect(win("Live settings").getByRole("button", { name: "Decline" })).toBeTruthy();
    const draft = await win("Draft").findByTestId("ppv");
    expect(within(draft).getByText("Free")).toBeTruthy();
    expect(within(draft).queryByTestId("ppv-media")).toBeNull();
    expect(win("Draft").queryByRole("button", { name: "Buy" })).toBeNull();
    expect(win("Draft").queryByRole("button", { name: "Decline" })).toBeNull();
  });

  it("Buy settles that row (checkpoint side, with account_id) and the bubble reads '$15 · paid'", async () => {
    await mountPpv();
    await act(async () => { fireEvent.click(win("Live settings").getByRole("button", { name: "Buy" })); });
    expect(settleCalls().length).toBe(1);
    const body = settleCalls()[0][1] as Record<string, unknown>;
    expect(body).toEqual({ account_id: "acc-a", pair: (turnCalls()[0][1] as Body).pair, side: "checkpoint", row_id: 31, outcome: "bought" });
    await waitFor(() => expect(win("Live settings").getByTestId("ppv").textContent).toContain("$15 · paid"));
    expect(win("Live settings").queryByRole("button", { name: "Buy" })).toBeNull();
  });

  it("Decline reads '$15 · not paid'; a 409 lands the stored outcome; a failed settle restores the buttons", async () => {
    await mountPpv(() => { throw new RelayError(409, { detail: "already_settled", outcome: "declined" }); });
    await act(async () => { fireEvent.click(win("Live settings").getByRole("button", { name: "Buy" })); });
    await waitFor(() => expect(win("Live settings").getByTestId("ppv").textContent).toContain("$15 · not paid"));
    cleanup();
    await mountPpv(() => { throw new RelayError(503, {}, "relay 503"); });
    await act(async () => { fireEvent.click(win("Live settings").getByRole("button", { name: "Decline" })); });
    expect(await win("Live settings").findByText("relay 503")).toBeTruthy();
    expect((win("Live settings").getByRole("button", { name: "Buy" }) as HTMLButtonElement).disabled).toBe(false);
  });
});

describe("Full AI copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["Go Live confirm", liveConfirm, "onlyfans", "Replies will be sent to fans on OnlyFans."],
    ["Go Live confirm", liveConfirm, "privacy", "Replies will be sent to fans on privacy.com.br."],
    ["Mode line", modeLine, "onlyfans", "Live: replies to the fans on its Fans list on OnlyFans. Off: sends nothing."],
    ["Mode line", modeLine, "privacy", "Live: replies to the fans on its Fans list on privacy.com.br. Off: sends nothing."],
    ["Test chat note", testChatNote, "onlyfans",
      "Type as a fan. Left answers with the Live settings (what fans get), right with your Draft. Nothing is sent on OnlyFans."],
    ["Test chat note", testChatNote, "privacy",
      "Type as a fan. Left answers with the Live settings (what fans get), right with your Draft. Nothing is sent on privacy.com.br."],
    ["Prepare content", prepareNote, "onlyfans",
      "Harvest, describe, AI folders, feet pack; skips what is done. Nothing goes to OnlyFans."],
    ["Prepare content", prepareNote, "privacy",
      "Harvest, describe, AI folders, feet pack; skips what is done. Nothing goes to privacy.com.br."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
