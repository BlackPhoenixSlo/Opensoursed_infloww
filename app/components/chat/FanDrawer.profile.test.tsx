import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const { relayGet, relayPut, update, fan, insights, ppvCurrency } = vi.hoisted(() => ({
  relayGet: vi.fn(),
  relayPut: vi.fn(),
  update: { mutate: vi.fn(), isPending: false },
  fan: { current: {} as Record<string, unknown> },
  insights: { current: undefined as unknown },
  ppvCurrency: { current: "USD" as string | null },
}));
vi.mock("@/lib/relay", async (orig) => ({
  SALARY_FREQUENCIES: (await orig<typeof import("@/lib/relay")>()).SALARY_FREQUENCIES,
  relay: { get: relayGet, post: vi.fn(), put: relayPut, patch: vi.fn(), del: vi.fn() },
  proxyImage: (u: string) => u,
  proxyScrubFrame: (u: string) => u,
}));
vi.mock("@/hooks/useAccounts", () => ({
  useAccountLabel: (id?: string | null) => id ?? "",
  useAccounts: () => ({ isSuccess: true, isPending: false, isLoading: false, isError: false, data: { accounts: [], active_account_id: null } }),
}));
vi.mock("@/hooks/useFan", () => ({ useFan: () => ({ data: fan.current, isLoading: false, update }) }));
vi.mock("@/hooks/useMassExclude", () => ({
  useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }),
}));
vi.mock("@/hooks/useFanInsights", () => ({ useFanInsights: () => ({ data: insights.current }) }));
vi.mock("@/hooks/useFanPpvHistory", () => ({
  useFanPpvHistory: () => ({ data: { items: [], summary: { max_cents: 0, avg_cents: 0 }, currency: ppvCurrency.current }, isLoading: false }),
}));
vi.mock("@/hooks/useFanChatMedia", () => ({
  useFanChatMedia: () => ({ data: { pages: [] }, isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false }),
}));
vi.mock("./PersonaClaims", () => ({ PersonaClaims: () => null }));

import { FanDrawer } from "./FanDrawer";

const CHAT = {
  withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: null, displayName: "", notice: "" },
} as never;

let qc: QueryClient;
function Wrap({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={qc}>{children}</QueryClientProvider>;
}
const renderDrawer = () => {
  qc.setQueryData(["of-user", "of-1", 7, "full"], { id: 7, displayName: "baby", notice: "" });
  return render(<FanDrawer open onClose={vi.fn()} accountId="of-1" fanId={7} chat={CHAT} />, { wrapper: Wrap });
};
const rowsOf = (block: HTMLElement) => {
  const values = within(block).getAllByRole("definition");
  return within(block).getAllByRole("term").map((t, i) => [t.textContent ?? "", values[i]?.textContent ?? ""]);
};
const pane = () => screen.getByRole("dialog", { name: "Fan insights" });
async function showFanExtras(user: ReturnType<typeof userEvent.setup>) {
  await user.click(within(pane()).getByRole("button", { name: "Add block" }));
  await user.click(within(pane()).getByRole("menuitemcheckbox", { name: "Fan extras" }));
  return within(pane()).getByRole("region", { name: "Fan extras" });
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }));
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  relayGet.mockReset();
  relayGet.mockImplementation(() => Promise.resolve({ id: 7, displayName: "baby", notice: "" }));
  relayPut.mockReset();
  relayPut.mockResolvedValue({});
  update.mutate.mockReset();
  ppvCurrency.current = "USD";
  fan.current = { id: 7, tags: ["vip"], custom_nickname: null, notes: null, language: null, language_source: null };
  insights.current = { ppv_recent: { count: 6, bought: 5, unbought_streak: 3, buy_rate_pct: 83, highest_cents: 5500, lowest_cents: 700, currency: "USD" } };
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); });

describe("FanDrawer Profile card", () => {
  it("reads Infloww's rows in order with Unknown empties, a rule before Salary, and Salary's sign, amount and Monthly on one row", async () => {
    renderDrawer();
    const profile = within(pane()).getByRole("region", { name: "Profile" });
    await waitFor(() => expect((within(profile).getByRole("textbox", { name: "Nickname" }) as HTMLInputElement).value).toBe("baby"));

    expect(rowsOf(profile).map(([k, v]) => (k === "Nickname" || k === "Salary" ? k : [k, v]))).toEqual([
      "Nickname", ["Birthday", "Select date"], ["", "Unknown"], ["Local time", "Unknown"], ["Source", "Unknown"], "Salary", ["Last pay date", "Select date"],
    ]);
    expect(within(profile).getByRole("group", { name: "Location" }).textContent).toBe("Unknown");
    for (const name of ["Birthday", "Last pay date"]) {
      const field = within(profile).getByLabelText(name) as HTMLInputElement;
      expect([field.type, field.value, field.className]).toEqual(["date", "", expect.stringContaining("if-date-icon")]);
      expect(field.parentElement!.textContent).toBe("Select date");
      expect(field.closest("dd")!.querySelectorAll("svg")).toHaveLength(0);
    }

    const salaryRow = within(profile).getByText("Salary").closest("div")!;
    expect(within(salaryRow).getByText("$")).toBeTruthy();
    expect(within(salaryRow).getByRole("textbox", { name: "Salary" })).toBeTruthy();
    const freq = within(salaryRow).getByRole("combobox", { name: "Salary frequency" }) as HTMLSelectElement;
    expect(freq.selectedOptions[0].textContent).toBe("Monthly");
    expect(salaryRow.querySelectorAll("svg")).toHaveLength(0);
    const rule = within(profile).getByRole("separator");
    expect(rule.compareDocumentPosition(within(profile).getByText("Source")) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
    expect(rule.compareDocumentPosition(salaryRow) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    for (const gone of ["Split inbox", "Nickname for bot", "Tags", "Language", "Salary frequency"]) {
      expect(within(profile).queryByText(gone)).toBeNull();
    }
  });

  it("Nickname, Birthday, Salary, frequency and Last pay date still save from Profile, the Nickname to OnlyFans too", async () => {
    const user = userEvent.setup();
    fan.current = { ...fan.current, salary: "3000", last_pay_date: "2026-10-01" };
    renderDrawer();
    const profile = within(pane()).getByRole("region", { name: "Profile" });
    const nick = within(profile).getByRole("textbox", { name: "Nickname" }) as HTMLInputElement;
    await waitFor(() => expect(nick.value).toBe("baby"));

    await user.clear(nick);
    await user.type(nick, "babe");
    await user.tab();
    expect(update.mutate).toHaveBeenCalledWith({ custom_nickname: "babe" });
    expect(relayPut).toHaveBeenCalledWith("/api/of/v2/subscriptions/7/custom-name", { name: "babe" }, { accountId: "of-1" });

    const birthday = within(profile).getByLabelText("Birthday");
    fireEvent.focus(birthday);
    fireEvent.change(birthday, { target: { value: "1996-02-29" } });
    fireEvent.blur(birthday);
    expect(update.mutate).toHaveBeenCalledWith({ birthday: "02-29" });

    const salary = within(profile).getByRole("textbox", { name: "Salary" });
    await user.clear(salary);
    await user.type(salary, "4000");
    await user.tab();
    expect(update.mutate).toHaveBeenCalledWith({ salary: "4000" });

    await user.selectOptions(within(profile).getByRole("combobox", { name: "Salary frequency" }), "Weekly");
    expect(update.mutate).toHaveBeenCalledWith({ salary_frequency: "weekly" });

    await user.clear(within(profile).getByLabelText("Last pay date"));
    await user.tab();
    expect(update.mutate).toHaveBeenCalledWith({ last_pay_date: null });
  });
});

describe("FanDrawer Profile Salary", () => {
  it("shows the Creator's currency sign, or none before the currency is known", () => {
    ppvCurrency.current = "EUR";
    renderDrawer();
    const salaryRow = within(within(pane()).getByRole("region", { name: "Profile" })).getByText("Salary").closest("div")!;
    expect(within(salaryRow).getByText("€")).toBeTruthy();
    expect(within(salaryRow).queryByText("$")).toBeNull();
    cleanup();

    ppvCurrency.current = null;
    renderDrawer();
    const bare = within(within(pane()).getByRole("region", { name: "Profile" })).getByText("Salary").closest("div")!;
    expect(within(bare).queryByText("$")).toBeNull();
    expect(bare.querySelector("dd span span")).toBeNull();
  });

  it("tabbing through or Escape on the shown Monthly writes nothing; picking Monthly when nothing is stored saves it", async () => {
    const user = userEvent.setup();
    renderDrawer();
    const freq = within(pane()).getByRole("combobox", { name: "Salary frequency" }) as HTMLSelectElement;
    await user.click(freq);
    await user.keyboard("{Escape}");
    await user.tab();
    freq.focus();
    await user.tab();
    expect(update.mutate).not.toHaveBeenCalledWith(expect.objectContaining({ salary_frequency: expect.anything() }));

    await user.selectOptions(freq, "monthly");
    expect(update.mutate.mock.calls.filter(([p]) => "salary_frequency" in p)).toEqual([[{ salary_frequency: "monthly" }]]);
  });

  it("a stored Birthday shows back as a date and saves unchanged on blur; a new day saves as MM-DD", () => {
    fan.current = { ...fan.current, birthday: "02-29" };
    renderDrawer();
    const birthday = within(within(pane()).getByRole("region", { name: "Profile" })).getByLabelText("Birthday") as HTMLInputElement;
    expect([birthday.type, birthday.value]).toEqual(["date", "2000-02-29"]);
    expect(birthday.parentElement!.textContent).toBe("");
    fireEvent.focus(birthday);
    fireEvent.blur(birthday);
    expect(update.mutate).not.toHaveBeenCalled();

    fireEvent.change(birthday, { target: { value: "2000-12-05" } });
    fireEvent.blur(birthday);
    expect(update.mutate).toHaveBeenCalledWith({ birthday: "12-05" });
    fireEvent.change(birthday, { target: { value: "" } });
    fireEvent.blur(birthday);
    expect(update.mutate).toHaveBeenLastCalledWith({ birthday: null });
  });

  it("a half-typed Birthday (native badInput) never clears the saved day", () => {
    fan.current = { ...fan.current, birthday: "02-29" };
    renderDrawer();
    const birthday = within(within(pane()).getByRole("region", { name: "Profile" })).getByLabelText("Birthday") as HTMLInputElement;
    Object.defineProperty(birthday, "validity", { value: { badInput: true } });
    fireEvent.change(birthday, { target: { value: "" } });
    fireEvent.blur(birthday);
    expect(update.mutate).not.toHaveBeenCalled();
  });

  it("picking Weekly when nothing is stored saves only weekly", async () => {
    const user = userEvent.setup();
    renderDrawer();
    const freq = within(pane()).getByRole("combobox", { name: "Salary frequency" });
    await user.selectOptions(freq, "Weekly");
    await user.tab();
    expect(update.mutate.mock.calls.filter(([p]) => "salary_frequency" in p)).toEqual([[{ salary_frequency: "weekly" }]]);
  });
});

describe("FanDrawer Fan extras", () => {
  it("starts hidden; + shows it with Nickname for bot, Tags, Language and Unbought streak, and Spending behavior has no Unbought streak", async () => {
    const user = userEvent.setup();
    renderDrawer();
    expect(within(pane()).queryByRole("region", { name: "Fan extras" })).toBeNull();
    const spending = within(pane()).getByRole("region", { name: "Spending behavior" });
    expect(within(spending).queryByText(/Unbought streak/)).toBeNull();

    const extras = await showFanExtras(user);
    expect(rowsOf(extras).map(([k]) => k)).toEqual(["Nickname for bot", "Tags", "Language", "Unbought streak"]);
    expect(rowsOf(extras)[3]).toEqual(["Unbought streak", "3"]);
  });

  it("shows Split inbox first when the Creator is split", async () => {
    const user = userEvent.setup();
    relayGet.mockImplementation((path: string) => Promise.resolve(String(path).startsWith("/admin/split-inbox")
      ? { account_id: "of-1", config: { group_count: 2, assignments: { 7: 2 } } }
      : { id: 7, displayName: "baby", notice: "" }));
    renderDrawer();
    const extras = await showFanExtras(user);
    await waitFor(() => expect(rowsOf(extras)[0]).toEqual(["Split inbox", "Inbox 2"]));
  });

  it("Tags, Language and Nickname for bot still save from Fan extras", async () => {
    const user = userEvent.setup();
    renderDrawer();
    const extras = await showFanExtras(user);

    const tags = within(extras).getByRole("textbox", { name: "Tags" });
    await user.clear(tags);
    await user.type(tags, "vip, whale");
    await user.tab();
    expect(update.mutate).toHaveBeenCalledWith({ tags: ["vip", "whale"] });

    await user.selectOptions(within(extras).getByRole("combobox", { name: "Language" }), "Deutsch");
    expect(update.mutate).toHaveBeenCalledWith({ language: "de" });

    await user.type(within(extras).getByRole("textbox", { name: "Nickname for bot" }), "Mike");
    await user.tab();
    expect(update.mutate).toHaveBeenCalledWith(expect.objectContaining({ nickname_for_bot: "Mike" }), expect.anything());
  });
});
