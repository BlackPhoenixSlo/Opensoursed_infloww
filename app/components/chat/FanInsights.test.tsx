import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
const platform = vi.hoisted(() => ({ current: "onlyfans" as "onlyfans" | "fansly" | "fanvue" }));
vi.mock("@/hooks/useCan", async () => {
  const { can } = await import("@/lib/platform");
  return {
    useCan: (_: unknown, cap: Parameters<typeof can>[1]) => can(platform.current, cap),
    useCanOrFallback: (_: unknown, cap: Parameters<typeof can>[1]) => can(platform.current, cap),
    useAccountPlatform: () => platform.current,
  };
});
vi.mock("@/hooks/useAccountRow", async (orig) => {
  const { can } = await import("@/lib/platform");
  return { ...(await orig<object>()), useAccountCan: (_: unknown, cap: Parameters<typeof can>[1]) => can(platform.current, cap) };
});
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Profiler, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { settled } from "@/test-utils";
import { swipeRuntimeMod } from "@/hooks/useSwipe";

beforeAll(() => swipeRuntimeMod.preload());

const { relayGet, relayPut } = vi.hoisted(() => ({ relayGet: vi.fn(), relayPut: vi.fn() }));
vi.mock("@/lib/relay", async (orig) => ({
  SALARY_FREQUENCIES: (await orig<typeof import("@/lib/relay")>()).SALARY_FREQUENCIES,
  relay: { get: relayGet, post: vi.fn(), put: relayPut, patch: vi.fn(), del: vi.fn() },
  proxyImage: (u: string) => u,
  proxyScrubFrame: (u: string) => u,
}));

const { update, fan } = vi.hoisted(() => ({
  update: { mutate: vi.fn(), isPending: false },
  fan: {
    current: {} as {
      id: number; tags: string[]; custom_nickname: string | null; notes: string | null;
      language: string | null; language_source: string | null;
      home_city?: string | null; home_country?: string | null; local_timezone?: string | null;
      salary?: string | null; last_pay_date?: string | null;
      last_message_received_at?: string | null;
      nickname_for_bot?: string | null; script_name?: string | null;
    },
  },
}));
vi.mock("@/hooks/useFan", () => ({
  useFan: () => ({ data: fan.current, isLoading: false, update }),
}));
vi.mock("@/hooks/useAccounts", () => ({ useAccountLabel: () => "acct-a" }));
vi.mock("@/hooks/useMassExclude", () => ({
  useMassExclude: () => ({ isOn: false, isLoading: false, toggle: vi.fn() }),
}));
vi.mock("@/hooks/useLastPurchases", () => ({
  useFanActivity: () => ({ lastPurchase: new Map(), recentSpend: new Map() }),
}));
const { sales } = vi.hoisted(() => ({
  sales: {
    historyLoaded: true, seeded: false, unsold: false, items: null as unknown[] | null,
    summary: null as Record<string, unknown> | null, currency: "USD" as string | null,
  },
}));
const SALE = {
  transaction_id: 1, message_id: 501, price_cents: 1000, net_cents: null, fee_cents: null,
  vat_cents: null, purchased_at: "2026-01-02T03:04:05Z", sent_at: null,
  sent_by_employee_id: null, employee_name: null, employee_color: null,
};
const SALE_MEDIA = {
  id: 501, text: "", price: 10, isFree: false, isOpened: true, isFromQueue: false, mediaCount: 1,
  createdAt: "2026-01-02T03:04:05Z",
  media: [{ id: 9, type: "photo", files: { full: { url: "https://cdn.test/full.jpg" }, thumb: { url: "https://cdn.test/thumb.jpg" } } }],
};
const UNSOLD_MEDIA = {
  id: 601, text: "unsold pitch", price: 15, isFree: false, isOpened: false, isFromQueue: false, mediaCount: 1,
  createdAt: "2026-01-05T03:04:05Z",
  media: [{ id: 12, type: "photo", files: { full: { url: "https://cdn.test/u-full.jpg" }, thumb: { url: "https://cdn.test/u-thumb.jpg" } } }],
};
const { historyArgs, historyWire } = vi.hoisted(() => ({ historyArgs: vi.fn(), historyWire: { enabled: false } }));
vi.mock("@/hooks/useFanPpvHistory", async (orig) => {
  const actual = await orig<typeof import("@/hooks/useFanPpvHistory")>();
  return {
    useFanPpvHistory: (...args: Parameters<typeof actual.useFanPpvHistory>) => {
      historyArgs(...args);
      return historyWire.enabled ? actual.useFanPpvHistory(...args) : {
        data: sales.historyLoaded ? { items: sales.items ?? (sales.seeded ? [SALE] : []), summary: sales.summary ?? { max_cents: sales.seeded ? 1000 : 0, avg_cents: 0 }, currency: sales.currency } : undefined,
        isLoading: false,
      };
    },
  };
});
const { mediaWire } = vi.hoisted(() => ({ mediaWire: { enabled: false } }));
vi.mock("@/hooks/useFanChatMedia", async (orig) => {
  const actual = await orig<typeof import("@/hooks/useFanChatMedia")>();
  return {
    useFanChatMedia: (...args: Parameters<typeof actual.useFanChatMedia>) => mediaWire.enabled
      ? actual.useFanChatMedia(...args)
      : {
        data: {
          pages: args[2]?.purchased
            ? (sales.seeded ? [{ list: [SALE_MEDIA] }] : [])
            : (sales.unsold ? [{ list: [UNSOLD_MEDIA] }] : []),
        },
        isLoading: false, fetchNextPage: vi.fn(), hasNextPage: false,
      },
  };
});
const { insights } = vi.hoisted(() => ({ insights: { current: undefined as unknown } }));
vi.mock("@/hooks/useFanInsights", () => ({
  useFanInsights: () => ({ data: insights.current }),
}));
const { chatRowScans } = vi.hoisted(() => ({ chatRowScans: vi.fn() }));
vi.mock("@/hooks/useInboxRealtime", async (orig) => {
  const actual = await orig<typeof import("@/hooks/useInboxRealtime")>();
  return {
    ...actual,
    findFanChatRow: (...args: Parameters<typeof actual.findFanChatRow>) => {
      chatRowScans();
      return actual.findFanChatRow(...args);
    },
  };
});
vi.mock("./PersonaClaims",() => ({ PersonaClaims: () => "Persona claims" }));

import { FanDrawer } from "./FanDrawer";
import { INSIGHTS_BLOCKS } from "./insightsLayout";

const CHAT = {
  withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: null, displayName: "", notice: "" },
} as never;

let qc: QueryClient;

const viewport = { wide: false };
const realMatchMedia = window.matchMedia;
beforeAll(() => {
  window.matchMedia = ((query: string) => ({
    matches: query === "(min-width: 1024px)" && viewport.wide,
    media: query, onchange: null,
    addEventListener: () => {}, removeEventListener: () => {},
    addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia;
});
afterAll(() => { window.matchMedia = realMatchMedia; });

function renderInsights({
  layout = "slide-over", onClose = vi.fn(), sub, lists, location, lastSeen, onComposeWith,
}: {
  layout?: "slide-over" | "pinned" | "both"; onClose?: () => void;
  lastSeen?: string;
  onComposeWith?: (t: unknown) => void;
  sub?: Record<string, unknown>;
  lists?: { id: number; type: string; name: string; hasUser: boolean }[];
  location?: { home_city?: string; home_country?: string; local_timezone?: string };
} = {}) {
  qc.setQueryData(["of-user", "acct-a", 7, "full"], {
    id: 7, displayName: "Old Nick", notice: "old note",
    ...(sub ? { subscribedOnData: sub } : {}), ...(lists ? { listsStates: lists } : {}),
    ...(lastSeen ? { lastSeen } : {}),
  });
  if (location) fan.current = { ...fan.current, ...location };
  function Wrap({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={qc}>
        {children}
      </QueryClientProvider>
    );
  }
  return render(
    <>
      {layout !== "pinned" && (
        <FanDrawer open onClose={onClose} accountId="acct-a" fanId={7} chat={CHAT} onComposeWith={onComposeWith} />
      )}
      {layout !== "slide-over" && (
        <FanDrawer pinned open onClose={onClose} accountId="acct-a" fanId={7} chat={CHAT} onComposeWith={onComposeWith} />
      )}
    </>,
    { wrapper: Wrap },
  );
}

beforeEach(() => {
  viewport.wide = false;
  mediaWire.enabled = false;
  historyWire.enabled = false;
  sales.historyLoaded = true;
  sales.seeded = false;
  sales.unsold = false;
  sales.items = null;
  sales.summary = null;
  sales.currency = "USD";
  insights.current = undefined;
  historyArgs.mockClear();
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  fan.current = { id: 7, tags: ["vip"], custom_nickname: null, notes: null, language: null, language_source: null };
  update.mutate.mockReset();
  relayGet.mockReset();
  relayGet.mockImplementation((path: string) =>
    Promise.resolve(String(path).includes("/users/")
      ? { id: 7, displayName: "Old Nick", notice: "old note" }
      : {}),
  );
  relayPut.mockReset();
  relayPut.mockResolvedValue({});
});
afterEach(() => { cleanup(); qc.clear(); window.localStorage.clear(); platform.current = "onlyfans"; });

const nick = () => screen.getByPlaceholderText("Fan Seven") as HTMLInputElement;
const notes = () => screen.getByPlaceholderText(/loves bondage/) as HTMLTextAreaElement;
const tags = () => screen.getByPlaceholderText("whale, EU, kink:feet") as HTMLInputElement;

describe("Fan insights avatar", () => {
  it("loads OF's signed avatar through the relay's /img for the chat's account", () => {
    showEveryBlock();
    const chat = { withUser: { id: 7, name: "Fan Seven", username: "fan7", avatar: "https://cdn.example.invalid/av.jpg" } } as never;
    const { container } = render(
      <QueryClientProvider client={qc}>
        <FanDrawer open onClose={vi.fn()} accountId="acct-a" fanId={7} chat={chat} />
      </QueryClientProvider>,
    );
    const src = container.querySelector("img")!.getAttribute("src")!;
    expect(src.startsWith("/img?")).toBe(true);
    const q = new URLSearchParams(src.slice("/img?".length));
    expect(q.get("u")).toBe("https://cdn.example.invalid/av.jpg");
    expect(q.get("account_id")).toBe("acct-a");
  });
});

describe("Fan insights edits", () => {
  beforeEach(showEveryBlock);

  it("leaving the Nickname saves the custom nickname to our mirror and writes it to OnlyFans", async () => {
    const user = userEvent.setup();
    renderInsights();
    await waitFor(() => expect(nick().value).toBe("Old Nick"));

    await user.clear(nick());
    await user.type(nick(), "New Nick");
    await user.tab();

    expect(update.mutate).toHaveBeenCalledWith({ custom_nickname: "New Nick" });
    expect(relayPut).toHaveBeenCalledWith(
      "/api/of/v2/subscriptions/7/custom-name",
      { name: "New Nick" },
      { accountId: "acct-a" },
    );
  });

  it("leaving Fan notes saves the notes to our mirror and writes them to OnlyFans", async () => {
    const user = userEvent.setup();
    renderInsights();
    await waitFor(() => expect(notes().value).toBe("old note"));

    await user.clear(notes());
    await user.type(notes(), "new note");
    await user.tab();

    expect(update.mutate).toHaveBeenCalledWith({ notes: "new note" });
    expect(relayPut).toHaveBeenCalledWith(
      "/api/of/v2/subscriptions/7/note",
      { note: "new note" },
      { accountId: "acct-a" },
    );
  });

  it("leaving Tags saves the tags", async () => {
    const user = userEvent.setup();
    renderInsights();
    await waitFor(() => expect(tags().value).toBe("vip"));

    await user.clear(tags());
    await user.type(tags(), "vip, whale");
    await user.tab();

    expect(update.mutate).toHaveBeenCalledWith({ tags: ["vip", "whale"] });
  });

  it("leaving Birthday saves the picked day as MM-DD", () => {
    renderInsights();
    const birthday = screen.getByLabelText("Birthday") as HTMLInputElement;
    expect(birthday.type).toBe("date");

    fireEvent.focus(birthday);
    fireEvent.change(birthday, { target: { value: "1996-02-29" } });
    fireEvent.blur(birthday);
    expect(update.mutate).toHaveBeenCalledWith({ birthday: "02-29" });
  });

  it("leaving Salary and Last pay date saves them, empty clears; choosing a Salary frequency saves it", async () => {
    const user = userEvent.setup();
    fan.current = { ...fan.current, salary: "$3k", last_pay_date: "2026-10-01" };
    renderInsights();
    const salary = screen.getByRole("textbox", { name: "Salary" }) as HTMLInputElement;
    expect(salary.value).toBe("$3k");

    await user.clear(salary);
    await user.type(salary, "$4k / month");
    await user.tab();
    expect(update.mutate).toHaveBeenCalledWith({ salary: "$4k / month" });

    await user.selectOptions(screen.getByRole("combobox", { name: "Salary frequency" }), "Bi-weekly");
    expect(update.mutate).toHaveBeenCalledWith({ salary_frequency: "biweekly" });

    const payDate = screen.getByLabelText("Last pay date") as HTMLInputElement;
    expect(payDate.value).toBe("2026-10-01");
    await user.clear(payDate);
    await user.tab();
    expect(update.mutate).toHaveBeenCalledWith({ last_pay_date: null });
  });

  it("Local time shows the wall clock in the fan's resolved zone, the zone as its tooltip", () => {
    renderInsights({ location: { home_city: "Chicago", local_timezone: "America/Chicago" } });
    expect(screen.getByTitle("America/Chicago").textContent).toBe(
      new Date().toLocaleTimeString([], { timeZone: "America/Chicago", hour: "numeric", minute: "2-digit" }));
  });

  it("changing Language saves the language", async () => {
    const user = userEvent.setup();
    renderInsights();

    await user.selectOptions(screen.getByRole("combobox", { name: "Language" }), "Deutsch");

    expect(update.mutate).toHaveBeenCalledWith({ language: "de" });
  });

  it("shows 'Saved locally, but OnlyFans rejected…' under the content when an OnlyFans write fails", async () => {
    const user = userEvent.setup();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      relayPut.mockRejectedValue(new Error("rejected by OF"));
      renderInsights();
      await waitFor(() => expect(nick().value).toBe("Old Nick"));

      await user.clear(nick());
      await user.type(nick(), "New Nick");
      await user.tab();

      expect(await screen.findByText(/^Saved locally, but OnlyFans rejected/)).toBeTruthy();
    } finally {
      warn.mockRestore();
    }
  });

  it("on Fanvue names Fanvue, caps the nickname at 30 and says Fanvue rejected a refused nickname", async () => {
    platform.current = "fanvue";
    const user = userEvent.setup();
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    try {
      relayPut.mockRejectedValue(new Error("platform_lacks:note_length"));
      renderInsights();
      await waitFor(() => expect(nick().value).toBe("Old Nick"));
      expect(nick().maxLength).toBe(30);
      expect(screen.getByRole("img", { name: /^Synced with Fanvue/ })).toBeTruthy();

      await user.clear(nick());
      await user.type(nick(), "N".repeat(31));
      expect(nick().value).toHaveLength(30);
      await user.tab();

      expect(await screen.findByText(/^Saved locally, but Fanvue rejected the nickname change/)).toBeTruthy();
    } finally {
      warn.mockRestore();
    }
  });

  const bot = () => screen.getByTestId("fan-bot-nickname") as HTMLInputElement;
  const leaveBot = async (value: string, ofNick = "") => {
    const user = userEvent.setup();
    renderInsights();
    act(() => { qc.setQueryData(["of-user", "acct-a", 7, "full"], { id: 7, displayName: ofNick, notice: "" }); });
    await waitFor(() => expect(nick().value).toBe(ofNick));
    await user.type(bot(), value);
    await user.tab();
  };

  it("Nickname for bot shows the derived script name greyed when empty, and leaving it saves the name as typed", async () => {
    fan.current = { ...fan.current, script_name: "babe" };
    await leaveBot("Mike 🔥");
    expect(bot().placeholder).toBe("babe");
    expect(update.mutate).toHaveBeenCalledWith({ nickname_for_bot: "Mike 🔥", custom_nickname_if_empty: "Mike 🔥" }, expect.anything());
  });

  it.each([
    ["onlyfans", true],
    ["fansly", false],
  ] as const)("leaving an empty Nickname on %s", async (plat, writes) => {
    platform.current = plat;
    update.mutate.mockImplementation((_patch: unknown, opts?: { onSuccess?: (n: unknown) => void }) =>
      opts?.onSuccess?.({ ...fan.current, nickname_for_bot: "T-man", custom_nickname: writes ? "T-man" : null }));
    await leaveBot("T-man");
    expect(update.mutate).toHaveBeenCalledWith(
      writes ? { nickname_for_bot: "T-man", custom_nickname_if_empty: "T-man" } : { nickname_for_bot: "T-man" },
      expect.anything(),
    );
    const ofWrites = relayPut.mock.calls.filter(([p]) => String(p).includes("/custom-name"));
    expect(ofWrites).toEqual(writes ? [["/api/of/v2/subscriptions/7/custom-name", { name: "T-man" }, { accountId: "acct-a" }]] : []);
  });

  it("a Nickname saved elsewhere after the drawer loaded is not pushed over on OnlyFans", async () => {
    update.mutate.mockImplementation((_patch: unknown, opts?: { onSuccess?: (n: unknown) => void }) =>
      opts?.onSuccess?.({ ...fan.current, nickname_for_bot: "T-man", custom_nickname: "Old Nick" }));
    await leaveBot("T-man");
    expect(update.mutate).toHaveBeenCalledWith({ nickname_for_bot: "T-man", custom_nickname_if_empty: "T-man" }, expect.anything());
    expect(relayPut.mock.calls.filter(([p]) => String(p).includes("/custom-name"))).toEqual([]);
  });

  it("leaving Nickname for bot when OnlyFans already has a Nickname makes no OnlyFans call", async () => {
    update.mutate.mockImplementation((_patch: unknown, opts?: { onSuccess?: (n: unknown) => void }) =>
      opts?.onSuccess?.({ ...fan.current, nickname_for_bot: "T-man", custom_nickname: "T-man" }));
    await leaveBot("T-man", "Old Nick");
    expect(update.mutate).toHaveBeenCalledWith({ nickname_for_bot: "T-man" }, expect.anything());
    expect(relayPut).not.toHaveBeenCalled();
  });
});

describe("Fan insights closing", () => {
  it("the slide-over is a dialog named Fan insights that × and Esc each close below 1024px", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    sales.seeded = true;
    renderInsights({ layout: "slide-over", onClose });
    const dialog = screen.getByRole("dialog", { name: "Fan insights" });

    await user.click(within(dialog).getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);

    await user.click(within(dialog).getByRole("tab", { name: "Sales" }));
    await user.click(await within(dialog).findByRole("button", { name: "Click to preview" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Close preview" })).toBeNull();
    expect(onClose).toHaveBeenCalledTimes(1);

    await user.keyboard("{Escape}");
    expect(onClose).toHaveBeenCalledTimes(2);
  });

  it("a swipe right on the slide-over or its backdrop closes it; a swipe left, the pinned column and 1024px+ do not", async () => {
    const width = vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(160);
    const onClose = vi.fn();
    const swipe = (el: Element, x0: number, x1: number) => {
      fireEvent.touchStart(el, { touches: [{ clientX: x0, clientY: 300 }], changedTouches: [{ clientX: x0, clientY: 300 }] });
      fireEvent.touchMove(el, { touches: [{ clientX: x1, clientY: 300 }], changedTouches: [{ clientX: x1, clientY: 300 }] });
      fireEvent.touchEnd(el, { touches: [], changedTouches: [{ clientX: x1, clientY: 300 }] });
    };
    const { unmount } = renderInsights({ layout: "slide-over", onClose });
    const dialog = screen.getByRole("dialog", { name: "Fan insights" });
    swipe(dialog, 300, 150);
    await settled();
    expect(onClose).not.toHaveBeenCalled();
    swipe(dialog, 150, 300);
    await settled();
    expect(onClose).toHaveBeenCalledTimes(1);
    swipe(dialog.previousElementSibling!, 20, 200);
    await settled();
    expect(onClose).toHaveBeenCalledTimes(2);
    unmount();

    renderInsights({ layout: "pinned", onClose });
    swipe(screen.getByRole("complementary", { name: "Fan insights" }), 150, 300);
    await settled();
    expect(onClose).toHaveBeenCalledTimes(2);
    cleanup();

    viewport.wide = true;
    renderInsights({ layout: "slide-over", onClose });
    swipe(screen.getByRole("dialog", { name: "Fan insights" }), 150, 300);
    await settled();
    expect(onClose).toHaveBeenCalledTimes(2);
    width.mockRestore();
  });

  it("the pinned column is the Fan insights landmark, not a dialog, and ignores Esc", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    renderInsights({ layout: "pinned", onClose });

    expect(screen.getByRole("complementary", { name: "Fan insights" })).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();

    await user.keyboard("{Escape}");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("from 1024px Esc closes neither the hidden slide-over nor the pinned column, and closes only an open lightbox", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    viewport.wide = true;
    sales.seeded = true;
    renderInsights({ layout: "both", onClose });
    screen.getByRole("dialog", { name: "Fan insights" });

    await user.keyboard("{Escape}");
    expect(onClose).not.toHaveBeenCalled();

    const pinned = screen.getByRole("complementary", { name: "Fan insights" });
    await user.click(within(pinned).getByRole("tab", { name: "Sales" }));
    await user.click(within(pinned).getByRole("button", { name: "Click to preview" }));
    expect(screen.getByRole("button", { name: "Close preview" })).toBeTruthy();

    await user.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Close preview" })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("Fan insights head, tabs and Extras overflow", () => {
  it("the tab bar reads Insights, Sales, Notes with Insights selected, and the head follows the tab", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    renderInsights({ onClose });
    const pane = screen.getByRole("dialog", { name: "Fan insights" });

    const tabs = within(pane).getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Insights", "Sales", "Notes"]);
    expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual(["true", "false", "false"]);
    expect(within(pane).getByRole("heading", { name: "Fan insights" })).toBeTruthy();

    await user.click(within(pane).getByRole("tab", { name: "Sales" }));
    expect(within(pane).getByRole("tab", { name: "Sales" }).getAttribute("aria-selected")).toBe("true");
    expect(within(pane).getByRole("heading", { name: "PPV timeline" })).toBeTruthy();
    expect(within(pane).queryByRole("heading", { name: "Fan insights" })).toBeNull();

    await user.click(within(pane).getByRole("tab", { name: "Notes" }));
    expect(within(pane).getByRole("heading", { name: "Creator notes" })).toBeTruthy();

    await user.click(within(pane).getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("text typed into Fan notes is still there after switching to Sales and back", async () => {
    const user = userEvent.setup();
    renderInsights();
    await waitFor(() => expect(notes().value).toBe("old note"));

    await user.clear(notes());
    await user.type(notes(), "draft note");
    await user.click(screen.getByRole("tab", { name: "Sales" }));

    expect(update.mutate).toHaveBeenCalledWith({ notes: "draft note" });
    expect(screen.queryByPlaceholderText(/loves bondage/)).toBeNull();

    await user.click(screen.getByRole("tab", { name: "Insights" }));
    expect(notes().value).toBe("draft note");
  });

  it("the Fan block shows the Fan's name, @username and Creator · id as the Fan identity extra, and the extra Fan stats are gone", () => {
    showEveryBlock();
    renderInsights({ lastSeen: new Date().toISOString(), sub: { status: "active", postsSumm: 42 } });
    const pane = screen.getByRole("dialog", { name: "Fan insights" });
    const block = within(pane).getByRole("region", { name: "Fan" });

    expect(within(block).getByText("Old Nick")).toBeTruthy();
    expect(within(block).getByText("@fan7")).toBeTruthy();
    expect(within(block).getByText("acct-a · id 7")).toBeTruthy();
    expect(within(block).getByTitle("Inflowwww extra — Fan identity")).toBeTruthy();
    for (const gone of ["Last message in", "Last seen", "Subscribed at", "Renewed at", "Expires", "Expired", "Posts"]) {
      expect(within(pane).queryByText(gone)).toBeNull();
    }
    expect(screen.queryByRole("button", { name: "Inflowwww extras" })).toBeNull();
  });

  it("the Mass exclude block holds the one MASSdmEXCLUDE switch, for every mass send", () => {
    showEveryBlock();
    renderInsights();
    const block = screen.getByRole("region", { name: "Mass exclude" });
    expect(within(block).getAllByRole("switch")).toHaveLength(1);
    expect(within(block).getByRole("switch", { name: /MASSdmEXCLUDE/ })).toBeTruthy();
    expect(within(block).getByText("Never include in any mass send.")).toBeTruthy();
    expect(within(block).queryByText(/MASSppvEXCLUDE/)).toBeNull();
  });

  it("Send to chat on an unsold PPV in the Unsold PPVs block hands it to the Composer through the compose callback", async () => {
    const user = userEvent.setup();
    const onComposeWith = vi.fn();
    sales.unsold = true;
    showEveryBlock();
    renderInsights({ onComposeWith });

    const block = screen.getByRole("region", { name: "Unsold PPVs sent" });
    expect(within(block).getByText("unsold pitch")).toBeTruthy();
    await user.click(within(block).getByRole("button", { name: "Send to chat" }));

    expect(onComposeWith).toHaveBeenCalledTimes(1);
    expect(onComposeWith).toHaveBeenCalledWith(expect.objectContaining({
      source: "of", text: "unsold pitch", price: 15, mediaCount: 1,
      media: [expect.objectContaining({ id: 12, type: "photo" })],
    }));
  });

  it("the Unsold PPVs block shows with none, saying so", () => {
    showEveryBlock();
    renderInsights();
    const block = screen.getByRole("region", { name: "Unsold PPVs sent" });
    expect(within(block).getByText("No unsold PPVs sent.")).toBeTruthy();
    expect(within(block).getByTitle("Inflowwww extra — Unsold PPVs")).toBeTruthy();
  });
});

const LAYOUT_KEY = "chatterly:fan-insights-blocks:v3";
const showEveryBlock = () =>
  window.localStorage.setItem(LAYOUT_KEY, JSON.stringify({ order: [], hidden: [], seen: INSIGHTS_BLOCKS }));

function rowsOf(block: HTMLElement): [string, string][] {
  const terms = within(block).getAllByRole("term");
  const values = within(block).getAllByRole("definition");
  return terms.map((t, i) => [t.textContent ?? "", values[i]?.textContent ?? ""]);
}

describe("Fan insights blocks", () => {
  it("a block's chevron collapses its rows and flips aria-expanded, then expands it again; the grip moves the block", async () => {
    const user = userEvent.setup();
    renderInsights();
    const block = screen.getByRole("region", { name: "Subscription" });
    expect(within(block).getAllByRole("term")).toHaveLength(4);

    const collapse = within(block).getByRole("button", { name: "Collapse Subscription" });
    expect(collapse.getAttribute("aria-expanded")).toBe("true");
    await user.click(collapse);

    const expand = within(block).getByRole("button", { name: "Expand Subscription" });
    expect(expand.getAttribute("aria-expanded")).toBe("false");
    expect(within(block).queryAllByRole("term")).toHaveLength(0);
    expect(within(block).queryByText("Auto-renewal")).toBeNull();
    expect(rowsOf(screen.getByRole("region", { name: "Spending behavior" }))).toHaveLength(5);

    await user.click(expand);
    expect(within(block).getByRole("button", { name: "Collapse Subscription" }).getAttribute("aria-expanded")).toBe("true");
    expect(within(block).getAllByRole("term")).toHaveLength(4);

    expect(within(block).getByRole("button", { name: "Move Subscription" })).toBeTruthy();
    expect(within(block).queryByTitle("not wired")).toBeNull();
  });

  it("Insights blocks read in Infloww's order with Organization metrics hidden; shown, a sparse Fan's metrics read —; Subscription's rows in order", () => {
    renderInsights();
    let pane = screen.getByRole("dialog", { name: "Fan insights" });

    expect(within(pane).getAllByRole("heading", { level: 3 }).map((h) => h.textContent))
      .toEqual(BLOCK_ORDER);
    expect(within(pane).queryByRole("region", { name: "Organization metrics" })).toBeNull();
    expect(rowsOf(within(pane).getByRole("region", { name: "Subscription" })).map(([k]) => k))
      .toEqual(["Status", "Cost", "Duration", "Auto-renewal"]);
    expect(within(pane).queryByText("Sub status")).toBeNull();
    expect(within(pane).queryByText("Sub price")).toBeNull();
    cleanup();

    showEveryBlock();
    renderInsights();
    pane = screen.getByRole("dialog", { name: "Fan insights" });
    expect(rowsOf(within(pane).getByRole("region", { name: "Organization metrics" })))
      .toEqual([["Spending power", "—"], ["Chargeback risk", "—"]]);
  });

  it("with insights loaded, Spending power and Chargeback risk show their labels, and the risk's share is its tooltip", () => {
    insights.current = {
      spending_power: { label: "Top 5%", spend_30d_cents: 5000, population: 25 },
      chargeback_risk: { label: "Medium", pct: 50, paid_cents: 10000, reversed_cents: 5000, currency: "USD" },
      ppv_recent: { count: 0, bought: 0, buy_rate_pct: null, highest_cents: null, lowest_cents: null, currency: "USD" },
    };
    showEveryBlock();
    renderInsights();
    const block = screen.getByRole("region", { name: "Organization metrics" });
    expect(rowsOf(block)).toEqual([["Spending power", "Top 5%"], ["Chargeback risk", "Medium"]]);
    expect(within(block).getByTitle(/^50% of his payments/)).toBeTruthy();
  });

  it("Auto-renewal reads On, Off and — for an active, a set-to-expire and an unknown status; Duration shows the seeded duration", () => {
    const cases: [Record<string, unknown> | undefined, string[]][] = [
      [{ status: "active", price: 9.99, duration: "3 months" },
        ["Active", "$9.99/month", "3 months", "On"]],
      [{ status: "Set to Expire", price: 4.5, duration: "1 month" },
        ["Won't renew", "$4.50/month", "1 month", "Off"]],
      [undefined, ["—", "—", "—", "—"]],
    ];
    for (const [sub, values] of cases) {
      renderInsights({ sub });
      const block = screen.getByRole("region", { name: "Subscription" });
      expect(rowsOf(block)).toEqual([
        ["Status", values[0]], ["Cost", values[1]], ["Duration", values[2]], ["Auto-renewal", values[3]],
      ]);
      cleanup();
      qc.clear();
    }
  });
});

describe("Fan insights Spending behavior", () => {
  it("Spending behavior leads the blocks, with Total spend, Last spend, PPV, Tip and Highest spend, and Total spend shows the seeded value", () => {
    renderInsights({ sub: { totalSumm: 123.45, messagesSumm: 40, tipsSumm: 12 } });
    const pane = screen.getByRole("dialog", { name: "Fan insights" });

    expect(within(pane).getAllByRole("heading", { level: 3 }).map((h) => h.textContent)[0]).toBe("Spending behavior");
    const rows = rowsOf(within(pane).getByRole("region", { name: "Spending behavior" }));
    expect(rows.map(([k]) => k)).toEqual(["Total spend", "Last spend", "PPV", "Tip", "Highest spend"]);
    expect(rows[0]).toEqual(["Total spend", "$123.45"]);
    expect(rows[2][1]).toMatch(/^\$40 Total/);
    expect(rows[3][1]).toMatch(/^\$12 Total/);
    expect(within(pane).getByText("Last spend", { selector: "dt" }).parentElement).toHaveClass("border-l", "border-border");
    for (const gone of ["Lifetime spend", "Tips", "Messages", "Last purchase"]) {
      expect(within(pane).queryByText(gone)).toBeNull();
    }
  });

  it("while deferred, Total spend shows the chat list's held spend on the first frame, with no OnlyFans call", () => {
    sales.historyLoaded = false;
    qc.setQueryData(["fan-spend", "acct-a", "5,7"], {
      spend: { 7: { spend_cents: 800, last_purchase_at: null, subscription_status: null, expired_at: null } },
      currency: "USD",
    });
    render(
      <QueryClientProvider client={qc}>
        <FanDrawer open defer onClose={vi.fn()} accountId="acct-a" fanId={7} chat={CHAT} />
      </QueryClientProvider>,
    );
    expect(rowsOf(screen.getByRole("region", { name: "Spending behavior" }))[0]).toEqual(["Total spend", "$8"]);
    expect(relayGet.mock.calls.filter(([p]) => String(p).includes("/users/"))).toHaveLength(0);
  });

  it("unrelated cache writes neither rescan the chat list nor re-render the drawer; this fan's list row does", () => {
    let commits = 0;
    render(
      <QueryClientProvider client={qc}>
        <Profiler id="drawer" onRender={() => { commits++; }}>
          <FanDrawer open defer onClose={vi.fn()} accountId="acct-a" fanId={7} chat={CHAT} />
        </Profiler>
      </QueryClientProvider>,
    );
    chatRowScans.mockClear();
    commits = 0;
    act(() => {
      qc.setQueryData(["messages", "acct-a", 7], [{ id: 1 }]);
      qc.setQueryData(["vault-media", "acct-a"], { list: [] });
      qc.setQueryData(["notif"], { count: 3 });
      qc.setQueryData(["fan-spend", "acct-b", "7"], { spend: { 7: { spend_cents: 999 } }, currency: "USD" });
    });
    expect(chatRowScans).not.toHaveBeenCalled();
    expect(commits).toBe(0);

    act(() => {
      qc.setQueryData(["chats", "model", "acct-a"], {
        pages: [{ rows: [{ withUser: { id: 7, username: "fresh7" }, __accountId: "acct-a" }], hasMore: false }],
        pageParams: [null],
      });
    });
    expect(chatRowScans).toHaveBeenCalled();
  });

  it("the Spending behavior header shows only its title, and the region keeps its plain name", () => {
    renderInsights();
    const block = screen.getByRole("region", { name: "Spending behavior" });
    const head = within(block).getByRole("heading", { level: 3 }).parentElement!;
    expect(within(head).queryByText("Old Nick")).toBeNull();
  });

  it("on a sparse Fan, Last spend reads — and Tip's Avg reads -", () => {
    renderInsights();
    const block = screen.getByRole("region", { name: "Spending behavior" });

    const rows = rowsOf(block);
    expect(rows[1]).toEqual(["Last spend", "—"]);
    const tip = within(block).getAllByRole("definition")[3];
    expect(within(tip).getByText(/Avg$/).textContent).toBe("- Avg");
  });

  it("with no purchase-history items, Highest spend reads — and PPV Avg -, never $0", () => {
    renderInsights();
    const block = screen.getByRole("region", { name: "Spending behavior" });

    const rows = rowsOf(block);
    expect(rows.map(([k]) => k)).toEqual(["Total spend", "Last spend", "PPV", "Tip", "Highest spend"]);
    expect(rows[4]).toEqual(["Highest spend", "—"]);
    const ppv = within(block).getAllByRole("definition")[2];
    expect(within(ppv).getByText(/Avg$/).textContent).toBe("- Avg");
  });

  it("PPV Avg, Tip Avg, Highest spend and Last spend read the whole-ledger summary, with the spend's type", () => {
    sales.items = [purchase(1, 1250, "2026-03-04T12:00:00Z"), purchase(2, 500, "2026-03-01T12:00:00Z")];
    sales.summary = {
      count: 2, max_cents: 1250, avg_cents: 875, tips_cents: 51200, tips_count: 3,
      highest: { kind: "tip", cents: 51200, at: "2026-03-04T12:00:00Z" },
      last: { kind: "ppv_message", cents: 1250, at: "2026-03-04T12:00:00Z" },
    };
    renderInsights();
    const block = screen.getByRole("region", { name: "Spending behavior" });
    const rows = rowsOf(block);

    expect(rows[1][1]).toMatch(/^Mar 4PPV \| \$12\.50$/);
    expect(rows[4]).toEqual(["Highest spend", "$512Tip | Mar 4, 2026"]);
    const defs = within(block).getAllByRole("definition");
    expect(within(defs[2]).getByText(/Avg$/).textContent).toBe("$8.75 Avg");
    expect(within(defs[3]).getByText(/Avg$/).textContent).toBe("$170.67 Avg");
  });

  it("an opened PPV without a ledger sale cannot override Last or Highest spend", () => {
    sales.seeded = true;
    sales.items = [];
    const tip = { kind: "tip", cents: 500, at: "2025-12-01T00:00:00Z" };
    sales.summary = { last: tip, highest: tip };
    renderInsights();
    const rows = rowsOf(screen.getByRole("region", { name: "Spending behavior" }));

    expect(rows[1][1]).toMatch(/Tip \| \$5$/);
    expect(rows[4]).toEqual(["Highest spend", "$5Tip | Dec 1, 2025"]);
  });
});

function purchase(id: number, cents: number, at: string | null) {
  return { ...SALE, transaction_id: id, message_id: null, price_cents: cents, purchased_at: at };
}

async function openChart() {
  await userEvent.click(screen.getByRole("tab", { name: "Sales" }));
  await userEvent.click(screen.getByRole("button", { name: "See chart" }));
}

function salesStats(block: HTMLElement): string[][] {
  return [[within(block).getByText(/^Buy rate:/).textContent ?? ""], ...rowsOf(block)];
}

function pillsOf(chart: HTMLElement): string[] {
  return within(chart).queryAllByText(/^(Bought|Locked), /).map((s) => s.parentElement!.textContent!.replace(/, .*\d{4}, /, " "));
}

describe("Fan drawer media paging", () => {
  function mockGallery(list: unknown[], hasMore: boolean, failNext = false) {
    mediaWire.enabled = true;
    const fetches = vi.fn(async (path: string) => {
      const next = new URL(path, "http://local.test").searchParams.has("last_id");
      if (next && failNext) throw new Error("429");
      return next ? { list: [], hasMore: false } : { list, hasMore, nextLastId: "older" };
    });
    relayGet.mockImplementation((path: string) => path.includes("/media?") ? fetches(path) : Promise.resolve({}));
    return fetches;
  }

  it.each([
    ["two unsold with a cursor", [UNSOLD_MEDIA, { ...UNSOLD_MEDIA, id: 602 }], true],
    ["one unsold without a cursor", [UNSOLD_MEDIA], false],
  ] as const)("opening with %s fetches only the first page and charts each as Locked", async (_name, list, hasMore) => {
    const fetches = mockGallery([...list], hasMore);
    renderInsights();
    await openChart();
    const chart = screen.getByRole("group", { name: "PPV timeline" });
    await waitFor(() => expect(pillsOf(chart)).toEqual(list.map(() => "Locked $15.00")));
    expect(fetches).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Older" })).toBeNull();
  });

  it("plots ledger sales older than the loaded chat media beside the locked ones, the ledger one on an if tile", async () => {
    mediaWire.enabled = true;
    relayGet.mockImplementation(async (path: string) => {
      if (!path.includes("/media?")) return {};
      const q = new URL(path, "http://local.test").searchParams;
      if (q.has("purchased") || q.has("last_id")) return { list: [], hasMore: false };
      return { list: [UNSOLD_MEDIA, { ...UNSOLD_MEDIA, id: 602 }], hasMore: true, nextLastId: "older" };
    });
    sales.items = [{ ...SALE, message_id: 99, price_cents: 6900, purchased_at: "2025-11-01T00:00:00Z" }];
    renderInsights();
    await openChart();
    const chart = screen.getByRole("group", { name: "PPV timeline" });
    await waitFor(() => expect(pillsOf(chart)).toEqual(["Bought $69.00", "Locked $15.00", "Locked $15.00"]));
    expect(within(chart).getByRole("button", { name: "Preview the $69.00 PPV" }).textContent).toBe("if");
    expect(within(chart).queryByText("No PPVs loaded yet.")).toBeNull();
  });

  it("opening the chart, dragging it to its oldest edge and closing it fetches nothing and leaves the Sales list as it was", async () => {
    mediaWire.enabled = true;
    const fetches = vi.fn(async (path: string) => new URL(path, "http://local.test").searchParams.has("last_id")
      ? { list: [{ ...UNSOLD_MEDIA, id: 603, price: 189.98, createdAt: "2026-01-09T00:00:00Z" }], hasMore: false }
      : { list: [UNSOLD_MEDIA, { ...UNSOLD_MEDIA, id: 602 }], hasMore: true, nextLastId: "older" });
    relayGet.mockImplementation((path: string) => path.includes("/media?") ? fetches(path) : Promise.resolve({}));
    renderInsights();
    await userEvent.click(screen.getByRole("tab", { name: "Sales" }));
    const section = screen.getByRole("region", { name: "Sales" });
    await within(section).findByRole("button", { name: "Load more from server" });
    await settled();
    const before = section.textContent;
    expect(before).toContain("$15.00");

    await userEvent.click(screen.getByRole("button", { name: "See chart" }));
    const modal = screen.getByRole("dialog", { name: "Spending habits" });
    expect(section.textContent).toBe(before);
    const scroller = within(modal).getByTestId("ppv-chart-scroll");
    fireEvent.pointerDown(scroller, { pointerType: "mouse", button: 0, clientX: 0 });
    fireEvent.pointerMove(scroller, { pointerType: "mouse", clientX: 40 });
    fireEvent.pointerUp(scroller, { pointerType: "mouse", clientX: 40 });
    await settled();
    expect(section.textContent).toBe(before);
    await userEvent.click(within(modal).getByRole("button", { name: "Close" }));
    await settled();

    expect(screen.queryByRole("dialog", { name: "Spending habits" })).toBeNull();
    expect(fetches).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("region", { name: "Sales" }).textContent).toBe(before);
    expect(before).not.toContain("$189.98");
  });

  it("shows Retry with partial points and fallback stats when the Sales list's next cursor fails", async () => {
    const fetches = mockGallery([UNSOLD_MEDIA], true, true);
    sales.currency = null;
    insights.current = { ppv_recent: { count: 4, bought: 1, buy_rate_pct: 25, highest_cents: 30, lowest_cents: 5, currency: "CLP" } };
    renderInsights();
    await userEvent.click(screen.getByRole("tab", { name: "Sales" }));
    await userEvent.click(await screen.findByRole("button", { name: "Load more from server" }));
    await waitFor(() => expect(fetches).toHaveBeenCalledTimes(2));
    await userEvent.click(screen.getByRole("button", { name: "See chart" }));
    const chart = screen.getByRole("group", { name: "PPV timeline" });
    await within(chart).findByText(/Couldn't load PPVs/);
    expect(pillsOf(chart)).toEqual(["Locked —"]);
    expect(salesStats(screen.getByRole("region", { name: "Sales" }))).toEqual([
      ["Buy rate: 1/4 (25%)"], ["Highest price", "CLP\u00a030"], ["Lowest price", "CLP\u00a05"],
    ]);
    await userEvent.click(within(chart).getByRole("button", { name: "Retry" }));
    await within(chart).findByText(/Couldn't load PPVs/);
    expect(fetches).toHaveBeenCalledTimes(3);
  });

  it("stops after the first free-only page on open and keeps server paging reachable on Sales", async () => {
    mediaWire.enabled = true;
    const fetches = vi.fn(async (path: string) => {
      const cursor = Number(new URL(path, "http://local.test").searchParams.get("last_id"));
      return { list: [{ ...UNSOLD_MEDIA, id: cursor, price: 0 }], hasMore: cursor < 5, nextLastId: String(cursor + 1) };
    });
    relayGet.mockImplementation((path: string) => path.includes("/media?") ? fetches(path) : Promise.resolve({}));
    renderInsights();
    await openChart();
    await screen.findByText("No PPVs loaded yet.");
    expect(fetches).toHaveBeenCalledTimes(1);
    expect(fetches.mock.calls[0][0]).toContain("limit=50");
    await userEvent.click(within(screen.getByRole("dialog", { name: "Spending habits" })).getByRole("button", { name: "Close" }));
    await userEvent.click(screen.getByRole("button", { name: "Load more from server" }));
    expect(fetches).toHaveBeenCalledTimes(2);
  });

  it("defers the purchased-media OF read until the Sales tab is opened", async () => {
    sales.seeded = true;
    const fetches = mockGallery([UNSOLD_MEDIA], false);
    renderInsights({ layout: "pinned" });
    await waitFor(() => expect(fetches).toHaveBeenCalledTimes(1));
    expect(fetches.mock.calls.map(([p]) => String(p))).not.toContainEqual(expect.stringContaining("purchased=1"));
    await userEvent.click(screen.getByRole("tab", { name: "Sales" }));
    await waitFor(() => expect(fetches.mock.calls.map(([p]) => String(p))).toContainEqual(expect.stringContaining("purchased=1")));
  });

  it.each(["pointerEnter", "focus"] as const)("warms the purchased-media OF read on Sales tab %s before click", async (event) => {
    sales.seeded = true;
    const fetches = mockGallery([UNSOLD_MEDIA], false);
    renderInsights({ layout: "pinned" });
    await waitFor(() => expect(fetches).toHaveBeenCalledTimes(1));
    expect(fetches.mock.calls.map(([p]) => String(p))).not.toContainEqual(expect.stringContaining("purchased=1"));
    const salesTab = screen.getByRole("tab", { name: "Sales" });
    if (event === "pointerEnter") fireEvent.pointerEnter(salesTab);
    else fireEvent.focus(salesTab);
    await waitFor(() => expect(fetches.mock.calls.map(([p]) => String(p))).toContainEqual(expect.stringContaining("purchased=1")));
    expect(salesTab).toHaveAttribute("aria-selected", "false");
  });
});

describe("Fan insights PPV timeline", () => {
  it.each([true, false])("charts a locked PPV in the locked colour (history loaded=%s)", async (historyLoaded) => {
    sales.unsold = true;
    sales.historyLoaded = historyLoaded;
    insights.current = { ppv_recent: { count: 1, bought: 0, buy_rate_pct: 0, highest_cents: 1500, lowest_cents: 1500, currency: "USD" } };
    renderInsights();
    await openChart();
    const chart = screen.getByRole("group", { name: "PPV timeline" });
    expect(pillsOf(chart)).toEqual(["Locked $15.00"]);
    const pill = within(chart).getByText(/^Locked, /).parentElement!;
    expect(pill.className).toContain("--inf-ppv-locked");
    expect(within(chart).getByText("Max:").textContent).toBe("Max: $15");
  });

  it("the Sales chart plots every PPV, bought and locked, under their Max and Min, a hover tip naming its media and text; with none sent the empty text shows", async () => {
    sales.seeded = true;
    sales.unsold = true;
    renderInsights();
    await openChart();
    const chart = screen.getByRole("group", { name: "PPV timeline" });

    expect(pillsOf(chart)).toEqual(["Bought $10.00", "Locked $15.00"]);
    expect(within(chart).getByText(/^Bought, /).parentElement!.className).toContain("--inf-ppv-bought");
    expect(within(chart).getByText("Max:").textContent).toBe("Max: $15");
    expect(within(chart).getByText("Min:").textContent).toBe("Min: $10");
    expect(within(chart).getByText("Jan 2, 2026")).toBeTruthy();
    expect(within(chart).getByText("Jan 5, 2026")).toBeTruthy();
    expect(within(chart).getByRole("button", { name: "Preview the $10.00 PPV" })).toBeTruthy();
    expect(screen.queryByRole("tooltip")).toBeNull();
    await userEvent.hover(within(chart).getByRole("button", { name: "Preview the $15.00 PPV" }));
    expect(screen.getByRole("tooltip").textContent).toBe("Photo1unsold pitch");
    await userEvent.unhover(within(chart).getByRole("button", { name: "Preview the $15.00 PPV" }));
    expect(screen.queryByRole("tooltip")).toBeNull();
    cleanup();
    qc.clear();

    sales.historyLoaded = true;
    sales.seeded = false;
    sales.unsold = false;
    renderInsights();
    expect(within(screen.getByRole("region", { name: "Spending behavior" })).queryByRole("group", { name: "PPV timeline" })).toBeNull();
    await openChart();
    const emptyChart = screen.getByRole("group", { name: "PPV timeline" });
    expect(within(emptyChart).getByText("No PPVs sent yet.")).toBeTruthy();
    expect(within(emptyChart).queryByTestId("ppv-chart-scroll")).toBeNull();
  });
});

describe("Fan insights Spending habits modal", () => {
  it("Esc closes the Media preview opened from the chart first, then Spending habits, and Fan insights stays", async () => {
    sales.seeded = true;
    renderInsights();
    await openChart();
    const modal = screen.getByRole("dialog", { name: "Spending habits" });
    await userEvent.click(within(modal).getByRole("button", { name: "Preview the $10.00 PPV" }));
    const media = await screen.findByRole("dialog", { name: "Media" });
    expect(modal.contains(media)).toBe(false);

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Media" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Spending habits" })).toBeTruthy();

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Spending habits" })).toBeNull();
    expect(screen.getByRole("dialog", { name: "Fan insights" })).toBeTruthy();
  });

  it("closes when the fan or account changes or the drawer closes, and stays closed on return", async () => {
    sales.seeded = true;
    const { rerender } = renderInsights();
    const drawer = (props: { open?: boolean; accountId?: string; fanId?: number }) => (
      <FanDrawer open={props.open ?? true} onClose={vi.fn()} accountId={props.accountId ?? "acct-a"} fanId={props.fanId ?? 7} chat={CHAT} />
    );
    const habits = () => screen.queryByRole("dialog", { name: "Spending habits" });

    await openChart();
    expect(habits()).toBeTruthy();
    rerender(drawer({ fanId: 8 }));
    expect(habits()).toBeNull();
    rerender(drawer({}));
    expect(habits()).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "See chart" }));
    rerender(drawer({ accountId: "acct-b" }));
    expect(habits()).toBeNull();
    rerender(drawer({}));
    expect(habits()).toBeNull();

    await userEvent.click(screen.getByRole("button", { name: "See chart" }));
    rerender(drawer({ open: false }));
    expect(habits()).toBeNull();
    rerender(drawer({}));
    expect(habits()).toBeNull();
  });
});

describe("Fan insights Sales tab", () => {
  it("Buy rate, Highest and Lowest price come from the server's manual PPV counts, and one PPV list shows each with its sender", async () => {
    const user = userEvent.setup();
    insights.current = {
      spending_power: { label: "Bottom", spend_30d_cents: 0, population: 25 },
      chargeback_risk: { label: null, pct: null, paid_cents: 0, reversed_cents: 0, currency: "USD" },
      ppv_recent: { count: 82, bought: 0, unbought_streak: 82, buy_rate_pct: 0, highest_cents: 1500, lowest_cents: 1000, currency: "USD" },
    };
    sales.items = [{ ...SALE, net_cents: 800, employee_name: "Fixture Chatter" }];
    sales.seeded = true;
    sales.unsold = true;
    showEveryBlock();
    renderInsights();
    expect(rowsOf(screen.getByRole("region", { name: "Fan extras" }))).toContainEqual(["Unbought streak", "82"]);
    await user.click(screen.getByRole("tab", { name: "Sales" }));
    const block = screen.getByRole("region", { name: "Sales" });

    expect(salesStats(block)).toEqual([["Buy rate: 0/82 (0%)"], ["Highest price", "$15"], ["Lowest price", "$10"]]);
    expect(within(block).getByTitle("0 of 82 manual PPVs bought")).toBeTruthy();
    expect(within(block).queryByRole("table")).toBeNull();
    expect(within(block).queryByText("Fixture Chatter")).toBeNull();
    expect(within(block).queryAllByText("Locked").filter((e) => e.className !== "sr-only")).toEqual([]);
    for (const more of within(block).getAllByRole("button", { name: "Read more" })) await user.click(more);
    expect(within(block).getByText("· Fixture Chatter")).toBeTruthy();
    expect(within(block).queryByText(/loading media/i)).toBeNull();
  });

  it("with nothing sent, Buy rate, Highest and Lowest price read —", async () => {
    const user = userEvent.setup();
    renderInsights();
    await user.click(screen.getByRole("tab", { name: "Sales" }));
    expect(salesStats(screen.getByRole("region", { name: "Sales" })))
      .toEqual([["Buy rate: —"], ["Highest price", "—"], ["Lowest price", "—"]]);
  });

  it.each([["USD", "$34", "$5"], ["EUR", "€34.00", "€5.00"]])("without the chat gallery (%s), Buy rate, Highest and Lowest price come from manual PPV insights in the Creator's currency", async (currency, hi, lo) => {
    platform.current = "fansly";
    sales.currency = null;
    const user = userEvent.setup();
    insights.current = {
      spending_power: { label: "Bottom", spend_30d_cents: 0, population: 25 },
      chargeback_risk: { label: null, pct: null, paid_cents: 0, reversed_cents: 0, currency },
      ppv_recent: { count: 30, bought: 10, unbought_streak: 4, buy_rate_pct: 33, highest_cents: 3400, lowest_cents: 500, currency },
    };
    renderInsights();
    await user.click(screen.getByRole("tab", { name: "Sales" }));
    const block = screen.getByRole("region", { name: "Sales" });

    expect(salesStats(block)).toEqual([["Buy rate: 10/30 (33%)"], ["Highest price", hi], ["Lowest price", lo]]);
    expect(within(block).getByTitle("10 of 30 manual PPVs bought")).toBeTruthy();
  });

  it("↻ invalidates chat media, purchase history, last purchases, the OF profile, our fan row and the manual buy rate", async () => {
    const user = userEvent.setup();
    sales.seeded = true;
    renderInsights();
    await user.click(screen.getByRole("tab", { name: "Sales" }));
    const invalidate = vi.spyOn(qc, "invalidateQueries");

    await user.click(within(screen.getByRole("region", { name: "Sales" })).getByRole("button", { name: "Refresh gallery" }));

    expect(invalidate.mock.calls.map(([f]) => f)).toEqual([
      { queryKey: ["fan-chat-media", "acct-a", 7], exact: false },
      { queryKey: ["fan-ppv-history", "acct-a", 7], exact: false },
      { queryKey: ["last-purchases", "acct-a"] },
      { queryKey: ["of-user", "acct-a", 7] },
      { queryKey: ["fan", "acct-a", 7] },
      { queryKey: ["fan-insights", "acct-a", 7] },
    ]);
  });

  it("keeps ledger rows during failed pagination and retries the same limit", async () => {
    historyWire.enabled = true;
    platform.current = "fansly";
    const items = Array.from({ length: 50 }, (_, i) =>
      purchase(i + 1, 100 * (i + 1), `2026-02-01T${String(i % 24).padStart(2, "0")}:00:00Z`));
    const history = { items, summary: { max_cents: 5000, avg_cents: 2550 }, currency: "USD" };
    const loadMore = vi.fn()
      .mockRejectedValueOnce(new Error("ledger unavailable"))
      .mockResolvedValueOnce({ ...history, items: [...items, purchase(51, 5100, "2026-02-02T00:00:00Z")] });
    relayGet.mockImplementation((path: string) => {
      if (path.endsWith("/ppv-history?limit=50")) return Promise.resolve(history);
      if (path.endsWith("/ppv-history?limit=100")) return loadMore(path);
      return Promise.resolve({});
    });

    renderInsights();
    await userEvent.click(screen.getByRole("tab", { name: "Sales" }));
    const block = within(screen.getByRole("region", { name: "Sales" }));
    await userEvent.click(await block.findByRole("button", { name: "Load more from server" }));
    await waitFor(() => expect(qc.getQueryState(["fan-ppv-history", "acct-a", 7, 100])?.status).toBe("error"));
    expect(block.getByRole("button", { name: "Show 47 more" })).toBeVisible();

    await userEvent.click(block.getByRole("button", { name: "Retry" }));
    expect(await block.findByRole("button", { name: "Show 48 more" })).toBeVisible();
    expect(loadMore.mock.calls).toEqual([
      ["/admin/fans/acct-a/7/ppv-history?limit=100"],
      ["/admin/fans/acct-a/7/ppv-history?limit=100"],
    ]);
  });

  it("the purchase history starts at the 50-PPV window and Load more asks for 50 more", async () => {
    const user = userEvent.setup();
    sales.items = Array.from({ length: 50 }, (_, i) =>
      purchase(i + 1, 100 * (i + 1), `2026-02-01T${String(i % 24).padStart(2, "0")}:00:00Z`));
    renderInsights();
    await user.click(screen.getByRole("tab", { name: "Sales" }));
    expect(historyArgs).toHaveBeenLastCalledWith("acct-a", 7, 50);
    const block = screen.getByRole("region", { name: "Sales" });

    await user.click(within(block).getByRole("button", { name: "Show 47 more" }));
    await user.click(within(block).getByRole("button", { name: "Load more from server" }));

    expect(historyArgs).toHaveBeenLastCalledWith("acct-a", 7, 100);
  });
});

describe("Fan insights Profile, Lists and Notes", () => {
  it("Insights blocks run Spending behavior to Notes, Profile's rows run Nickname to Last pay date, and a sparse Fan's Birthday is empty and Location, Local time and Source read Unknown", () => {
    renderInsights();
    const pane = screen.getByRole("dialog", { name: "Fan insights" });

    const profile = within(pane).getByRole("region", { name: "Profile" });
    const rows = rowsOf(profile);
    expect(rows.map(([k]) => k)).toEqual(["Nickname", "Birthday", "", "Local time", "Source", "Salary", "Last pay date"]);
    expect(rows[2]).toEqual(["", "Unknown"]);
    expect(rows[3]).toEqual(["Local time", "Unknown"]);
    expect(rows[4]).toEqual(["Source", "Unknown"]);
    const birthday = within(profile).getByLabelText("Birthday") as HTMLInputElement;
    expect(birthday.value).toBe("");
    expect(birthday.parentElement!.textContent).toBe("Select date");
    expect(within(profile).getByRole("textbox", { name: "Nickname" })).toBe(nick());
    expect(within(profile).getByRole("img", { name: /^Synced with OnlyFans/ })).toBeTruthy();
    expect(within(within(pane).getByRole("region", { name: "Notes" })).getByRole("textbox", { name: "Fan notes" }))
      .toBe(notes());
    expect(within(pane).queryByText("Custom nickname")).toBeNull();
  });

  const locationCases: [string, { home_city?: string; home_country?: string } | undefined, string][] = [
    ["city, country when both are seeded", { home_city: "Testville", home_country: "Fakeland" }, "Testville, Fakeland"],
    ["the one known part alone", { home_country: "Fakeland" }, "Fakeland"],
    ["Unknown when neither is known", undefined, "Unknown"],
  ];
  it.each(locationCases)("Location shows %s", (_label, location, shown) => {
    renderInsights({ location });
    const profile = screen.getByRole("region", { name: "Profile" });
    expect(within(profile).getByRole("group", { name: "Location" }).textContent).toBe(shown);
  });

  it("Lists shows one chip for each OF list the Fan is on", () => {
    renderInsights({
      lists: [
        { id: 1, type: "fans", name: "Fans", hasUser: true },
        { id: 2, type: "following", name: "Following", hasUser: false },
        { id: 3, type: "bookmarks", name: "Bookmarks", hasUser: true },
      ],
    });
    const lists = screen.getByRole("region", { name: "Lists" });
    expect(within(lists).getAllByRole("listitem").map((c) => c.textContent)).toEqual(["Fans", "Bookmarks"]);
  });

  it("Lists reads — when the Fan is on no list", () => {
    renderInsights();
    const empty = screen.getByRole("region", { name: "Lists" });
    expect(within(empty).queryAllByRole("listitem")).toHaveLength(0);
    expect(within(empty).getByText("—")).toBeTruthy();
  });
});

describe("Fan insights Notes tab", () => {
  const extraOf = (el: HTMLElement, name: string) => el.closest(`[title="Inflowwww extra — ${name}"]`);
  const cancelChip = () => screen.queryByTitle("Cancel the AI offer and take over");

  it("the Notes tab heads Creator notes and holds the creator's Model info, not a — card", async () => {
    relayGet.mockImplementation((path: string) => Promise.resolve(String(path).startsWith("/admin/account-config")
      ? { config: { model_notes: "Name: Mia" }, model_notes_template: "Name:" } : {}));
    const user = userEvent.setup();
    renderInsights();
    await user.click(screen.getByRole("tab", { name: "Notes" }));
    const pane = screen.getByRole("dialog", { name: "Fan insights" });

    expect(within(pane).getByRole("heading", { level: 2 }).textContent).toBe("Creator notes");
    const creator = await within(pane).findByRole("region", { name: "Creator notes" });
    expect((within(creator).getByRole("textbox", { name: "Creator notes" }) as HTMLTextAreaElement).value).toBe("Name: Mia");
    expect(within(pane).queryByText("—")).toBeNull();
  });

  it("AI profile and Creator facts start hidden; the head's + shows each on the Notes tab after Creator notes, titled Inflowwww extra; no AI seller chip", async () => {
    const user = userEvent.setup();
    renderInsights();
    expect(cancelChip()).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Notes" }));
    await settled();
    expect(screen.queryByText("AI profile")).toBeNull();
    expect(screen.queryByText("Persona claims")).toBeNull();
    await user.click(screen.getByRole("tab", { name: "Insights" }));
    for (const name of ["AI profile", "Creator facts"]) {
      await user.click(screen.getByRole("button", { name: "Add block" }));
      await user.click(screen.getByRole("menuitemcheckbox", { name }));
      expect(screen.getByRole("tab", { name: "Notes" }).getAttribute("aria-selected")).toBe("true");
    }
    const creator = await screen.findByRole("region", { name: "Creator notes" });
    const profile = await screen.findByText("AI profile");
    const claims = await screen.findByText("Persona claims");
    for (const [el, name] of [[profile, "Generated profile note"], [claims, "Persona claims"]] as const) {
      expect(extraOf(el, name)).not.toBeNull();
      expect(creator.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(profile.compareDocumentPosition(claims) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});

const BLOCK_ORDER = ["Spending behavior", "Subscription", "Profile", "Lists", "Notes"];
const EVERY_BLOCK = [...BLOCK_ORDER, "Organization metrics", "Fan", "Mass exclude", "Unsold PPVs sent", "Fan extras"];
const MENU_ORDER = [...EVERY_BLOCK, "AI profile", "Creator facts"];

const headings = (pane: HTMLElement) =>
  within(pane).getAllByRole("heading", { level: 3 }).map((h) => h.textContent);

async function toggleBlock(user: ReturnType<typeof userEvent.setup>, pane: HTMLElement, name: string) {
  await user.click(within(pane).getByRole("button", { name: "Add block" }));
  await user.click(within(within(pane).getByRole("menu", { name: "Add block" })).getByRole("menuitemcheckbox", { name }));
}

describe("Fan insights block layout", () => {
  it("cards have no remove ×; the head's + lists every block checked as shown, with only Infloww's cards on", async () => {
    const user = userEvent.setup();
    renderInsights();
    const pane = screen.getByRole("dialog", { name: "Fan insights" });
    expect(within(pane).queryByRole("button", { name: /^Remove / })).toBeNull();

    await user.click(within(pane).getByRole("button", { name: "Add block" }));
    const rows = within(within(pane).getByRole("menu", { name: "Add block" })).getAllByRole("menuitemcheckbox");
    expect(rows.map((m) => m.textContent)).toEqual(MENU_ORDER);
    expect(rows.filter((m) => m.getAttribute("aria-checked") === "true").map((m) => m.textContent)).toEqual(BLOCK_ORDER);
  });

  it("the head's + hides a shown block and shows it back at its old place, on the Insights tab", async () => {
    const user = userEvent.setup();
    renderInsights();
    const pane = screen.getByRole("dialog", { name: "Fan insights" });

    await toggleBlock(user, pane, "Subscription");
    expect(headings(pane)).toEqual(BLOCK_ORDER.filter((h) => h !== "Subscription"));
    await user.click(within(pane).getByRole("tab", { name: "Sales" }));
    await toggleBlock(user, pane, "Subscription");
    expect(within(pane).queryByRole("menu")).toBeNull();
    expect(within(pane).getByRole("tab", { name: "Insights" }).getAttribute("aria-selected")).toBe("true");
    expect(headings(pane)).toEqual(BLOCK_ORDER);

    await toggleBlock(user, pane, "Organization metrics");
    expect(headings(pane)).toEqual([...BLOCK_ORDER, "Organization metrics"]);
  });

  it("the grip moves a block with ↑/↓ and by drag and drop", async () => {
    const user = userEvent.setup();
    renderInsights();
    const pane = screen.getByRole("dialog", { name: "Fan insights" });

    within(pane).getByRole("button", { name: "Move Spending behavior" }).focus();
    await user.keyboard("{ArrowDown}");
    expect(headings(pane).slice(0, 2)).toEqual(["Subscription", "Spending behavior"]);

    const grip = within(pane).getByRole("button", { name: "Move Notes" });
    const first = within(pane).getByRole("region", { name: "Subscription" });
    fireEvent.dragStart(grip, { dataTransfer: { setData: () => {}, setDragImage: () => {} } });
    fireEvent.dragOver(first, { dataTransfer: {} });
    fireEvent.drop(first, { dataTransfer: {} });
    expect(headings(pane)).toEqual(["Notes", "Subscription", "Spending behavior", "Profile", "Lists"]);
  });

  it("the layout is saved: a later Fan insights opens with it, and its twin follows at once", async () => {
    const user = userEvent.setup();
    renderInsights({ layout: "both" });
    const [slideOver, pinned] = [
      screen.getByRole("dialog", { name: "Fan insights" }),
      screen.getByRole("complementary", { name: "Fan insights" }),
    ];
    await toggleBlock(user, slideOver, "Lists");
    expect(headings(pinned)).not.toContain("Lists");
    cleanup();

    renderInsights();
    expect(headings(screen.getByRole("dialog", { name: "Fan insights" }))).toEqual(BLOCK_ORDER.filter((h) => h !== "Lists"));
  });

  it("a layout saved before a block existed gives that block its default, after the saved ones", () => {
    window.localStorage.setItem(LAYOUT_KEY, JSON.stringify({
      order: ["notes", "spending", "org", "subscription", "profile", "lists", "gone-block"], hidden: ["profile"],
      seen: ["notes", "spending", "org", "subscription", "profile", "lists"],
    }));
    renderInsights();
    expect(headings(screen.getByRole("dialog", { name: "Fan insights" }))).toEqual([
      "Notes", "Spending behavior", "Organization metrics", "Subscription", "Lists",
    ]);
  });

  it("a layout saved under an older key is reset once: the Infloww defaults apply", () => {
    window.localStorage.setItem("chatterly:fan-insights-blocks:v2", JSON.stringify({
      order: ["fan", "spending", "org", "subscription", "profile", "lists", "notes", "massExclude", "unsoldPpvs"], hidden: [],
    }));
    renderInsights();
    expect(headings(screen.getByRole("dialog", { name: "Fan insights" }))).toEqual(BLOCK_ORDER);
  });
});

describe("Fan insights on a Fansly Creator", () => {
  it("shows no Unsold PPVs block, and a grip move keeps its slot for OnlyFans", async () => {
    platform.current = "fansly";
    sales.unsold = true;
    showEveryBlock();
    const user = userEvent.setup();
    renderInsights();
    let pane = screen.getByRole("dialog", { name: "Fan insights" });
    expect(headings(pane)).toEqual(EVERY_BLOCK.filter((h) => h !== "Unsold PPVs sent"));

    within(pane).getByRole("button", { name: "Move Mass exclude" }).focus();
    await user.keyboard("{ArrowDown}");
    expect(headings(pane).slice(-3)).toEqual(["Fan", "Fan extras", "Mass exclude"]);

    cleanup();
    platform.current = "onlyfans";
    renderInsights();
    pane = screen.getByRole("dialog", { name: "Fan insights" });
    expect(headings(pane).slice(-4)).toEqual(["Fan", "Fan extras", "Unsold PPVs sent", "Mass exclude"]);
  });

  it("the head's + does not offer a removed Unsold PPVs block back", async () => {
    platform.current = "fansly";
    const user = userEvent.setup();
    renderInsights();
    const pane = screen.getByRole("dialog", { name: "Fan insights" });
    await user.click(within(pane).getByRole("button", { name: "Add block" }));
    const menu = within(pane).getByRole("menu", { name: "Add block" });
    expect(within(menu).getAllByRole("menuitemcheckbox").map((m) => m.textContent))
      .toEqual(MENU_ORDER.filter((h) => h !== "Unsold PPVs sent"));
  });

  it("the Sales tab lists ledger sales without the gallery refresh", async () => {
    platform.current = "fansly";
    sales.seeded = true;
    const user = userEvent.setup();
    renderInsights();
    await user.click(screen.getByRole("tab", { name: "Sales" }));
    const block = screen.getByRole("region", { name: "Sales" });
    expect(within(block).getByText(/Jan\. 2, 2026/)).toBeTruthy();
    expect(within(block).queryByRole("button", { name: "Refresh gallery" })).toBeNull();
  });
});
