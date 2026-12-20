import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { jsonRes, renderWithProviders } from "@/test-utils";
import SalesSettingsTab, { windowAfter } from "@/components/settings/SalesSettingsTab";

type Call = { method: string; url: string; body: unknown };

let fetchMock: ReturnType<typeof vi.fn>;
let getReply: () => Response;

function calls(): Call[] {
  return fetchMock.mock.calls.map(([url, init]) => ({
    method: (init?.method ?? "GET") as string,
    url: String(url),
    body: init?.body ? JSON.parse(String(init.body)) : undefined,
  }));
}
const puts = () => calls().filter((c) => c.method === "PUT");

const DEFAULTS = {
  exclude_welcome: false,
  exclude_of_fee: true,
  multi_employee_shift: false,
  attribution: { messages: "sender", posts_tips: "shift", subscriptions_chatter_opt_in: false, converters_window_seconds: 3600 },
};

beforeEach(() => {
  getReply = () => jsonRes({ tab: "sales", config: {} });
  fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url === "/admin/settings/sales" && method === "GET") return getReply();
    if (url === "/admin/settings/sales" && method === "PUT") {
      return jsonRes({ tab: "sales", config: JSON.parse(String(init?.body)) });
    }
    return jsonRes({ detail: "unmocked" }, 404);
  });
  vi.stubGlobal("fetch", fetchMock);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const save = () => screen.getByRole("button", { name: /save/i });
const group = (name: string) => screen.getByRole("radiogroup", { name });
const radioNames = (name: string, onlyChecked = false) =>
  within(group(name)).getAllByRole("radio")
    .filter((r) => !onlyChecked || (r as HTMLInputElement).checked)
    .map((r) => r.closest("label")?.textContent);
const checkedIn = (name: string) => radioNames(name, true);
const switches = () => screen.getAllByRole("switch").map((s) => [s.getAttribute("aria-label"), s.getAttribute("aria-checked")]);

async function mountLoaded() {
  renderWithProviders(<SalesSettingsTab />);
  await waitFor(() => expect(save()).toBeEnabled());
}

describe("SalesSettingsTab", () => {
  it("shows the three toggles, the radio matrix 3 / 2 / opt-in, no not-applied note and no Learn more", () => {
    renderWithProviders(<SalesSettingsTab />);
    expect(screen.getByRole("heading", { name: "Sales Settings" })).toBeInTheDocument();
    expect(switches().map(([label]) => label)).toEqual([
      "Exclude welcome messages", "Exclude the 20% OnlyFans fee", "Multiple employees per shift",
    ]);
    expect(screen.getByText("Earnings types and attribution rules")).toBeInTheDocument();
    expect(radioNames("Messages")).toEqual(["Message sender", "Shift schedule", "Last message sender"]);
    expect(radioNames("Posts and Tips")).toEqual(["Shift schedule", "Last message sender"]);
    expect(screen.getAllByRole("radio")).toHaveLength(5);
    expect(screen.getByText("Subscriptions, Streams & Referrals")).toBeInTheDocument();
    expect(screen.getAllByRole("checkbox").map((c) => c.closest("label")?.textContent)).toEqual(["Opt in to chatters"]);
    expect(screen.queryByText(/not applied yet|is applied yet/i)).toBeNull();
    expect(screen.queryByText(/saved for your organization/i)).toBeNull();
    expect(screen.queryByText(/learn more/i)).toBeNull();
  });

  it("every toggle, rule group and option has a ? tip explaining it", async () => {
    await mountLoaded();
    const tips = screen.getAllByRole("img").map((el) => el.getAttribute("aria-label")).filter((l) => l?.startsWith("About "));
    expect(tips).toEqual([
      "About Exclude welcome messages", "About Exclude the 20% OnlyFans fee", "About Multiple employees per shift",
      "About Messages", "About Message sender", "About Shift schedule", "About Last message sender",
      "About Posts and Tips", "About Shift schedule", "About Last message sender",
      "About Subscriptions, Streams & Referrals", "About Last message sender",
    ]);
    fireEvent.focus(screen.getByRole("img", { name: "About Message sender" }));
    expect(await screen.findByRole("tooltip")).toHaveTextContent(/sent the paid message \(PPV\).*Default/);
  });

  it("says under the radios that Shift schedule credits sales only while Time tracking is on", () => {
    renderWithProviders(<SalesSettingsTab />);
    const line = screen.getByText((_, el) => el?.tagName === "P" && el.textContent === "Shift schedule credits sales only while Time tracking is on.");
    const optIn = screen.getByRole("checkbox", { name: "Opt in to chatters" });
    expect(optIn.compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(save().closest('[data-settings="panel-header"]')).not.toBeNull();
  });

  it("with an empty stored blob, only the OnlyFans fee toggle is on, Messages is Message sender, Posts and Tips is Shift schedule, and Save sends the defaults", async () => {
    await mountLoaded();
    expect(switches().map(([, on]) => on)).toEqual(["false", "true", "false"]);
    expect(checkedIn("Messages")).toEqual(["Message sender"]);
    expect(checkedIn("Posts and Tips")).toEqual(["Shift schedule"]);
    expect(screen.getByRole("checkbox", { name: "Opt in to chatters" })).not.toBeChecked();
    fireEvent.click(save());

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0]).toEqual({ method: "PUT", url: "/admin/settings/sales", body: DEFAULTS });
  });

  it.each([
    ["Exclude welcome messages", "exclude_welcome", true],
    ["Exclude the 20% OnlyFans fee", "exclude_of_fee", false],
    ["Multiple employees per shift", "multi_employee_shift", true],
  ])("the %s toggle flips and Save carries only its key as %s", async (label, key, flipped) => {
    await mountLoaded();
    const toggle = screen.getByRole("switch", { name: label });
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-checked", String(flipped));
    fireEvent.click(save());

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({ ...DEFAULTS, [key]: flipped });
  });

  it("clicking Messages Shift schedule then Save sends one PUT carrying every key with attribution.messages shift", async () => {
    await mountLoaded();
    fireEvent.click(within(group("Messages")).getByRole("radio", { name: "Shift schedule" }));
    expect(checkedIn("Messages")).toEqual(["Shift schedule"]);
    fireEvent.click(save());

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0]).toEqual({
      method: "PUT",
      url: "/admin/settings/sales",
      body: { ...DEFAULTS, attribution: { ...DEFAULTS.attribution, messages: "shift" } },
    });
  });

  it("Posts and Tips Last message sender and the chatter opt-in are carried by Save", async () => {
    await mountLoaded();
    fireEvent.click(within(group("Posts and Tips")).getByRole("radio", { name: "Last message sender" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Opt in to chatters" }));
    fireEvent.click(save());

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({
      ...DEFAULTS,
      attribution: { ...DEFAULTS.attribution, posts_tips: "converters", subscriptions_chatter_opt_in: true },
    });
  });

  it("pre-fills a stored blob and keeps a stored unknown key when it saves", async () => {
    const stored = {
      exclude_welcome: false,
      exclude_of_fee: true,
      multi_employee_shift: false,
      attribution: {
        messages: "converters", posts_tips: "converters", subscriptions_chatter_opt_in: true,
        converters_window_seconds: 12600,
      },
      legacy_key: 7,
    };
    getReply = () => jsonRes({ tab: "sales", config: stored });
    await mountLoaded();
    expect(switches().map(([, on]) => on)).toEqual(["false", "true", "false"]);
    expect(checkedIn("Messages")).toEqual(["Last message sender"]);
    expect(checkedIn("Posts and Tips")).toEqual(["Last message sender"]);
    fireEvent.click(screen.getByRole("checkbox", { name: "Opt in to chatters" }));
    fireEvent.click(save());

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({
      ...stored,
      attribution: { ...stored.attribution, subscriptions_chatter_opt_in: false },
    });
  });

  it("a stored partial attribution shows the missing rules at their defaults and Save sends every key", async () => {
    getReply = () => jsonRes({ tab: "sales", config: { attribution: { messages: "sender" } } });
    await mountLoaded();
    expect(checkedIn("Messages")).toEqual(["Message sender"]);
    expect(checkedIn("Posts and Tips")).toEqual(["Shift schedule"]);
    fireEvent.click(save());

    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({
      exclude_welcome: false,
      exclude_of_fee: true,
      multi_employee_shift: false,
      attribution: { messages: "sender", posts_tips: "shift", subscriptions_chatter_opt_in: false,
        converters_window_seconds: 3600 },
    });
  });

  it("shows Last message sender' window as 1 hour 0 minutes by default with Infloww's wording", async () => {
    await mountLoaded();
    expect(screen.getByRole("spinbutton", { name: "Last message sender window hours" })).toHaveValue(1);
    expect(screen.getByRole("spinbutton", { name: "Last message sender window minutes" })).toHaveValue(0);
    expect(screen.getByText(/Sale is attributed to the last Chatter who messaged the fan within/)).toBeInTheDocument();
    expect(screen.getByText("No Chatter within 1 hour and 0 minutes: the sale stays unassigned.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Time tracking" })).toHaveAttribute("href", "/settings/time-tracking");
  });

  it("puts Set effective date first, above the switches, and the history last", async () => {
    await mountLoaded();
    const date = screen.getByLabelText("Effective date");
    const firstSwitch = screen.getAllByRole("switch")[0];
    expect(date.compareDocumentPosition(firstSwitch) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("3 hours 30 minutes saves converters_window_seconds 12600; a stored window pre-fills both inputs", async () => {
    await mountLoaded();
    fireEvent.change(screen.getByRole("spinbutton", { name: "Last message sender window hours" }), { target: { value: "3" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Last message sender window minutes" }), { target: { value: "30" } });
    fireEvent.click(save());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toEqual({ ...DEFAULTS, attribution: { ...DEFAULTS.attribution, converters_window_seconds: 12600 } });

    cleanup();
    getReply = () => jsonRes({ tab: "sales", config: { attribution: { converters_window_seconds: 999 * 3600 + 59 * 60 } } });
    await mountLoaded();
    expect(screen.getByRole("spinbutton", { name: "Last message sender window hours" })).toHaveValue(999);
    expect(screen.getByRole("spinbutton", { name: "Last message sender window minutes" })).toHaveValue(59);
  });

  it("never saves a zero window: clearing the hours snaps to 1 hour, clearing the minutes to 1 minute; bounds clamp", () => {
    expect(windowAfter(3600, "hours", "")).toBe(3600);
    expect(windowAfter(3600, "hours", "0")).toBe(3600);
    expect(windowAfter(60, "minutes", "")).toBe(60);
    expect(windowAfter(3600 + 60, "hours", "0")).toBe(60);
    expect(windowAfter(3600, "hours", "5000")).toBe(999 * 3600);
    expect(windowAfter(3600, "minutes", "75")).toBe(3600 + 59 * 60);
    expect(windowAfter(3600, "minutes", "-3")).toBe(3600);
  });

  it("a backdated save is sent with its effective time and names its reach; a time later than now is refused", async () => {
    getReply = () => jsonRes({ tab: "sales", config: {}, history: [
      { effective_from: "2026-05-07T00:00:00Z", saved_at: "2026-05-08T00:00:00Z", in_effect: true },
      { effective_from: null, saved_at: "2026-04-01T00:00:00Z", in_effect: false },
    ] });
    const served = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>;
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => (
      url.startsWith("/admin/settings/sales?") ? jsonRes({ tab: "sales", config: {} }) : served(url, init)));
    await mountLoaded();
    const history = within(screen.getByRole("list", { name: "Settings history" })).getAllByRole("listitem");
    expect(history.map((li) => li.textContent)).toEqual([
      expect.stringMatching(/^Effective as of .*In effect$/), expect.stringMatching(/^Effective as of the start · saved /),
    ]);
    const field = screen.getByLabelText("Effective date");

    fireEvent.change(field, { target: { value: "2999-01-01T00:00" } });
    expect(screen.getByRole("alert")).toHaveTextContent(
      "The effective time start later than the current time, please reset it.");
    expect(screen.queryByRole("note")).toBeNull();

    fireEvent.change(field, { target: { value: "2026-05-05T00:00" } });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("note")).toHaveTextContent(/will be recomputed/);
    expect(screen.getByRole("note")).not.toHaveTextContent("until now");
    fireEvent.click(save());
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].url).toBe(
      `/admin/settings/sales?effective_from=${encodeURIComponent(new Date("2026-05-05T00:00").toISOString())}`);
  });

  it("a failed GET keeps Save disabled and sends no PUT (Load gate)", async () => {
    getReply = () => jsonRes({ detail: "boom" }, 500);
    renderWithProviders(<SalesSettingsTab />);
    await waitFor(() => expect(screen.getByText(/never loaded/)).toBeInTheDocument());
    expect(save()).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: "Message sender" }));
    fireEvent.click(save());
    await new Promise((r) => setTimeout(r, 20));
    expect(puts()).toEqual([]);
  });
});
