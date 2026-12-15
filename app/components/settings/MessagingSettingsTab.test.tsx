import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import MessagingSettingsTab, { mergeAutoMuteStatus } from "@/components/settings/MessagingSettingsTab";

type Call = { method: string; url: string; body: unknown };

const URL = "/admin/settings/messaging";
const APPLIED = "/admin/settings/applied";
const MUTE_STATUS = "/admin/auto-mute/status";
const STORED = { ai_translation: false, prompt: "p".repeat(2001) };
const SWITCH = "Enable AI translation in Messages Pro for employees in your organization";
const MUTE = "Auto-mute fans who never buy";
const MIN = "Manual PPVs with no purchase or tip before auto-mute";
const MUTE_DEFAULTS = { auto_mute_never_buyers: true, auto_mute_min_ppvs: 50 };

let fetchMock: ReturnType<typeof vi.fn>;
let getReply: () => Response | Promise<Response>;
let putReply: (body: unknown) => Response | Promise<Response>;
let statusReply: () => Response | Promise<Response>;
let ppvLevels: boolean;

function calls(): Call[] {
  return fetchMock.mock.calls.map(([url, init]) => ({
    method: (init?.method ?? "GET") as string,
    url: String(url),
    body: init?.body ? JSON.parse(String(init.body)) : undefined,
  })).filter((c) => !c.url.startsWith(APPLIED) && !c.url.startsWith(MUTE_STATUS));
}
const puts = () => calls().filter((c) => c.method === "PUT");
const settle = () => new Promise((r) => setTimeout(r, 20));

beforeEach(() => {
  ppvLevels = true;
  getReply = () => jsonRes({ tab: "messaging", config: STORED });
  putReply = (body) => jsonRes({ tab: "messaging", config: body });
  statusReply = () => jsonRes({ enabled_on_host: true, muted: 0, unmuted: 0, by_hand: 0, failed: 0, last_run_at: null, recent: [] });
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === URL && method === "GET") return getReply();
    if (url === URL && method === "PUT") return putReply(JSON.parse(String(init?.body)));
    if (url.startsWith(APPLIED)) return jsonRes({ messaging: ppvLevels ? { ai_translation: true, ppv_levels: true } : { ai_translation: true } });
    if (url.startsWith(MUTE_STATUS)) return statusReply();
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const toggle = () => screen.getByRole("switch", { name: SWITCH });
const muteToggle = () => screen.getByRole("switch", { name: MUTE });
const minInput = () => screen.getByRole("spinbutton", { name: MIN }) as HTMLInputElement;
const card = (title: string) => screen.getByText(title, { selector: "span" }).parentElement!.parentElement as HTMLElement;

async function mountLoaded() {
  renderWithProviders(<MessagingSettingsTab />);
  await waitFor(() => expect(toggle()).toBeEnabled());
  if (ppvLevels) await screen.findByRole("switch", { name: MUTE });
}

describe("MessagingSettingsTab", () => {
  it("shows the Panel and one bordered AI translation card with a one-line help and the stored switch state; no prompt editor", async () => {
    getReply = () => jsonRes({ tab: "messaging", config: { ...STORED, ai_translation: true } });
    await mountLoaded();
    expect(screen.getByRole("heading", { name: "Messaging settings" })).toBeInTheDocument();
    expect(screen.queryByText(/not applied yet/)).toBeNull();
    const box = card("AI translation");
    expect(box.className).toContain("border");
    const switchCard = within(box);
    expect(switchCard.getByText(/^Lets employees translate chats in/)).toHaveTextContent(
      "Lets employees translate chats in Messages Pro. Auto-translate also needs the Creator's Translation on in Manage creators.",
    );
    expect(switchCard.getByRole("link", { name: "Messages Pro" })).toHaveAttribute("href", "/messages-pro");
    expect(switchCard.getByRole("link", { name: "Manage creators" })).toHaveAttribute("href", "/creators");
    expect(screen.queryByRole("textbox", { name: "AI Translator prompt" })).toBeNull();
    expect(screen.queryByText("AI Translator prompt")).toBeNull();
    expect(toggle()).toHaveAttribute("aria-checked", "true");
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("an empty stored blob shows the switch on (default), as the Relay's gate reads it", async () => {
    getReply = () => jsonRes({ tab: "messaging", config: {} });
    await mountLoaded();
    expect(toggle()).toHaveAttribute("aria-checked", "true");
  });

  it("the switch is disabled before the blob loads", async () => {
    let answer!: (r: Response) => void;
    getReply = () => new Promise<Response>((r) => (answer = r));
    renderWithProviders(<MessagingSettingsTab />);
    await waitFor(() => expect(calls()).toHaveLength(1));
    expect(toggle()).toBeDisabled();
    fireEvent.click(toggle());
    await settle();
    expect(puts()).toEqual([]);
    answer(jsonRes({ tab: "messaging", config: STORED }));
    await waitFor(() => expect(toggle()).toBeEnabled());
  });

  it("flipping the switch PUTs the blob at once without the retired prompt, and shows it on", async () => {
    await mountLoaded();
    fireEvent.click(toggle());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()).toEqual([{ method: "PUT", url: URL, body: { ai_translation: true, ...MUTE_DEFAULTS } }]);
    await waitFor(() => expect(toggle()).toBeEnabled());
    expect(toggle()).toHaveAttribute("aria-checked", "true");
  });

  it("the switch is disabled while its save runs, so a second flip sends nothing", async () => {
    let answer!: (r: Response) => void;
    putReply = () => new Promise<Response>((r) => (answer = r));
    await mountLoaded();
    fireEvent.click(toggle());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(toggle()).toBeDisabled();
    fireEvent.click(toggle());
    await settle();
    expect(puts()).toHaveLength(1);
    answer(jsonRes({ tab: "messaging", config: { ai_translation: true } }));
    await waitFor(() => expect(toggle()).toBeEnabled());
    expect(toggle()).toHaveAttribute("aria-checked", "true");
  });

  it("a 500 on the switch PUT flips it back and shows the error, after exactly one PUT", async () => {
    putReply = () => jsonRes({ detail: "boom" }, 500);
    await mountLoaded();
    fireEvent.click(toggle());
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("boom"));
    expect(toggle()).toHaveAttribute("aria-checked", "false");
    expect(toggle()).toBeEnabled();
    expect(puts()).toHaveLength(1);
  });

  it("a failed load keeps the switch disabled, says so beside Retry, and sends no PUT (Load gate)", async () => {
    getReply = () => jsonRes({ detail: "boom" }, 500);
    renderWithProviders(<MessagingSettingsTab />);
    await waitFor(() => expect(calls()).toHaveLength(1));
    await settle();
    expect(toggle()).toBeDisabled();
    expect(screen.getByText("These settings never loaded — saving would replace them with defaults.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
    fireEvent.click(toggle());
    await settle();
    expect(puts()).toEqual([]);
  });

  it("no request reaches /admin/translate: every fetch call goes to the messaging blob", async () => {
    await mountLoaded();
    fireEvent.click(toggle());
    await waitFor(() => expect(puts()).toHaveLength(1));
    await settle();
    expect(calls().map((c) => `${c.method} ${c.url}`)).toEqual([`GET ${URL}`, `PUT ${URL}`]);
  });

  it("without the host's ppv_levels the auto-mute card is not shown (AE only)", async () => {
    ppvLevels = false;
    await mountLoaded();
    await settle();
    expect(screen.queryByRole("switch", { name: MUTE })).toBeNull();
    expect(screen.queryByText(MUTE)).toBeNull();
  });

  it("a blank blob shows auto-mute on with 50 manual PPVs, editable", async () => {
    getReply = () => jsonRes({ tab: "messaging", config: {} });
    await mountLoaded();
    const box = within(card(MUTE));
    expect(box.getByText(/Mutes the chat on OnlyFans/)).toBeInTheDocument();
    expect(muteToggle()).toHaveAttribute("aria-checked", "true");
    expect(minInput()).toHaveValue(50);
    expect(minInput()).toBeEnabled();
  });

  it("the number is disabled while auto-mute is off; flipping it on PUTs both keys without the prompt", async () => {
    getReply = () => jsonRes({ tab: "messaging", config: { ...STORED, auto_mute_never_buyers: false, auto_mute_min_ppvs: 80 } });
    await mountLoaded();
    expect(muteToggle()).toHaveAttribute("aria-checked", "false");
    expect(minInput()).toBeDisabled();
    expect(minInput()).toHaveValue(80);
    fireEvent.click(muteToggle());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({ ai_translation: false, auto_mute_never_buyers: true, auto_mute_min_ppvs: 80 });
    await waitFor(() => expect(minInput()).toBeEnabled());
  });

  it("a new number saves on blur with both keys; Enter saves too; an unchanged blur sends nothing", async () => {
    await mountLoaded();
    fireEvent.blur(minInput(), { target: { value: "50" } });
    await settle();
    expect(puts()).toEqual([]);
    fireEvent.change(minInput(), { target: { value: "120" } });
    fireEvent.blur(minInput());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({ ai_translation: false, auto_mute_never_buyers: true, auto_mute_min_ppvs: 120 });
    await waitFor(() => expect(minInput()).toBeEnabled());
    expect(minInput()).toHaveValue(120);
    minInput().focus();
    fireEvent.change(minInput(), { target: { value: "200" } });
    fireEvent.keyDown(minInput(), { key: "Enter" });
    await waitFor(() => expect(puts()).toHaveLength(2));
    expect(puts()[1].body).toMatchObject({ auto_mute_min_ppvs: 200 });
  });

  it("an out-of-range number shows the server error in the auto-mute card and reverts to the stored value", async () => {
    putReply = () => jsonRes({ detail: "messaging.auto_mute_min_ppvs: must be a whole number from 10 to 1000" }, 400);
    await mountLoaded();
    fireEvent.change(minInput(), { target: { value: "5" } });
    fireEvent.blur(minInput());
    await waitFor(() =>
      expect(within(card(MUTE)).getByRole("alert")).toHaveTextContent("must be a whole number from 10 to 1000"),
    );
    expect(within(card("AI translation")).queryByRole("alert")).toBeNull();
    expect(puts()).toHaveLength(1);
    expect(puts()[0].body).toMatchObject({ auto_mute_min_ppvs: 5 });
    expect(minInput()).toHaveValue(50);
    expect(minInput()).toBeEnabled();
  });

  it("clearing the number restores the saved threshold on blur without sending a PUT", async () => {
    await mountLoaded();
    fireEvent.change(minInput(), { target: { value: "" } });
    fireEvent.blur(minInput());
    await settle();
    expect(puts()).toEqual([]);
    expect(minInput()).toHaveValue(50);
  });

  it("shows auto-mute status counts, last run, and recent muted fans inside the auto-mute card", async () => {
    statusReply = () => jsonRes({
      enabled_on_host: true,
      active_creators: 2,
      total_creators: 2,
      muted: 12,
      unmuted: 2,
      by_hand: 1,
      failed: 0,
      last_run_at: "2026-12-15T12:00:00Z",
      recent: [
        { account_id: "acct-1", account_name: "Ashley", fan_id: 533340073, fan_name: "Lil Choco", sent: 52, state: "muted", changed_at: "2026-12-15T12:00:00Z" },
      ],
    });
    await mountLoaded();
    const box = await screen.findByTestId("auto-mute-status");
    expect(box).toHaveTextContent("Active (all OF creators, every 6h)");
    expect(box).toHaveTextContent("Muted: 12");
    expect(box).toHaveTextContent("Unmuted: 2");
    expect(box).toHaveTextContent("Left to chatter: 1");
    expect(within(box).getByRole("link", { name: "Lil Choco" })).toHaveAttribute("href", "/messages-pro/acct-1/533340073");
    expect(box).toHaveTextContent("Ashley");
    expect(box).toHaveTextContent("52 PPVs");
  });

  it("shows Disabled on host, partial creator coverage, and status error notice honestly", async () => {
    statusReply = () => jsonRes({
      enabled_on_host: false, active_creators: 0, total_creators: 2,
      muted: 0, unmuted: 0, by_hand: 0, failed: 0, last_run_at: null, recent: [],
    });
    await mountLoaded();
    expect(await screen.findByTestId("auto-mute-status")).toHaveTextContent("Disabled on host");
    cleanup();

    statusReply = () => jsonRes({
      enabled_on_host: true, active_creators: 1, total_creators: 2,
      muted: 0, unmuted: 0, by_hand: 0, failed: 0, last_run_at: null, recent: [],
    });
    await mountLoaded();
    expect(await screen.findByTestId("auto-mute-status")).toHaveTextContent("Active (1/2 OF creators, every 6h)");
    cleanup();

    statusReply = () => jsonRes({
      enabled_on_host: true, active_creators: 0, total_creators: 2,
      muted: 0, unmuted: 0, by_hand: 0, failed: 0, last_run_at: null, recent: [],
    });
    await mountLoaded();
    expect(await screen.findByTestId("auto-mute-status")).toHaveTextContent("Inactive (0 eligible OF creators)");
    cleanup();

    statusReply = () => jsonRes({ detail: "boom" }, 500);
    await mountLoaded();
    expect(await screen.findByText("Auto-mute status unavailable.")).toBeInTheDocument();
  });

  it("mergeAutoMuteStatus orders sub-ms ISO timestamps and large string fan IDs accurately", () => {
    const merged = mergeAutoMuteStatus([
      {
        enabled_on_host: true, active_creators: 1, total_creators: 2,
        muted: 1, unmuted: 0, by_hand: 0, failed: 0, last_run_at: "2026-12-15T12:00:00.123001Z",
        recent: [{ account_id: "a1", account_name: "A1", fan_id: "900719925474099312", fan_name: "F1", sent: 50, state: "muted", changed_at: "2026-12-15T12:00:00.123001Z" }],
      },
      {
        enabled_on_host: false, active_creators: 0, total_creators: 1,
        muted: 2, unmuted: 1, by_hand: 0, failed: 1, last_run_at: "2026-12-15T12:00:00.123999Z",
        recent: [{ account_id: "a2", account_name: "A2", fan_id: "900719925474099313", fan_name: "F2", sent: 51, state: "unmuted_bought", changed_at: "2026-12-15T12:00:00.123999Z" }],
      },
    ]);
    expect(merged.enabled_on_host).toBe(true);
    expect(merged.all_enabled_on_host).toBe(false);
    expect(merged.last_run_at).toBe("2026-12-15T12:00:00.123999Z");
    expect(merged.recent.map((r) => r.fan_id)).toEqual(["900719925474099313", "900719925474099312"]);
    expect(merged.active_creators).toBe(1);
    expect(merged.total_creators).toBe(3);
  });
});
