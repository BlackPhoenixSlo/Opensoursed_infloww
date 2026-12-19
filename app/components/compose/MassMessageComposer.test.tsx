import type { LiveCheckMethod } from "@/lib/platform";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

import { makeTestQueryClient, renderWithProviders as render } from "@/test-utils";
import { relay, RelayError } from "@/lib/relay";
import { MassMessageComposer } from "@/components/compose/MassMessageComposer";
import { MASS_ONE_GIF_ALL_MODELS } from "@/components/compose/massMessageReducer";
import { MASS_NO_SCHEDULE, THRESHOLDS_ONLINE_LATER } from "@/components/compose/massSendGate";
import { LISTS_FAILED, LISTS_LOADING } from "@/components/audience/fanLists";
import CreateMessage from "@/components/growth/CreateMessagePopUp";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { IfConfirmHost } from "@/components/ui/ifConfirm";
import { PRICE_NOTE } from "@/lib/sendGuards";
import { AllPlatformsContext, resetPlatformForTests, setPlatform } from "@/lib/platform";
import { ModelGroupProvider } from "@/contexts/ModelGroupContext";
import { MODEL_GROUP_EVENT, modelGroupStorageKey } from "@/lib/modelGroups";
import { writeStored } from "@/lib/storageSync";

type Fixture = {
  id: string; nickname: string; color: string; platform?: string; live_check?: LiveCheckMethod[]; has_session?: boolean;
};
const BASE: Fixture[] = [{ id: "acct1", nickname: "A", color: "#fff" }, { id: "acct2", nickname: "B", color: "#fff" }];
const fixtures = vi.hoisted(() => ({
  accounts: [] as Fixture[],
  scope: { scope: { kind: "all" } } as { scope: { kind: "all" } | { kind: "model"; accountId: string } },
}));
vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const value = { user: { user_id: "mass-owner" } };
  return {
    ...await importOriginal<typeof import("@/contexts/UserContext")>(),
    useOptionalUser: () => value,
    useUser: () => value,
  };
});
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/contexts/ChatterContext")>(),
  useChatter: () => ({ chatter: null }),
}));

const rosterKey = ownerAccountsQuery("mass-owner").queryKey;
const seedRoster = (client: ReturnType<typeof makeTestQueryClient>, accounts: Fixture[]) =>
  client.setQueryData(rosterKey, {
    accounts: accounts.map((a) => ({ is_active: true, has_session: true, ...a })),
    active_account_id: null,
  });

function renderWithRoster(ui: ReactElement, client = makeTestQueryClient()) {
  seedRoster(client, fixtures.accounts);
  return render(ui, client);
}

const postSpy = vi.fn(async (..._a: unknown[]) => ({}));
const putSpy = vi.fn(async (..._a: unknown[]) => ({}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return {
    ...mod,
    relay: {
      ...mod.relay,
      post: (...a: unknown[]) => postSpy(...a),
      put: (...a: unknown[]) => putSpy(...a),
      get: vi.fn(async () => []),
    },
  };
});
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: { id: 1 } }) }));
vi.mock("@/hooks/useEmployeeKey", () => ({ useEmployeeKey: () => "1", usePrincipalId: () => "mass-owner" }));
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => true }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => fixtures.scope }));
vi.mock("@/hooks/useAllModelsInclude", () => ({
  useAllModelsInclude: () => ({ isIncluded: () => true, toggle: vi.fn() }),
}));
const { useSmartListsSpy, smartListsMock } = vi.hoisted(() => ({
  useSmartListsSpy: vi.fn(),
  smartListsMock: {
    override: null as { data?: Array<{ id: number; name: string }>; isError?: boolean; isLoading?: boolean; isFetching?: boolean } | null,
  },
}));
vi.mock("@/hooks/useSmartLists", () => {
  const lists = { data: [{ id: 7, name: "Whales" }] };
  return {
    useSmartLists: (accountId: string | null) => {
      useSmartListsSpy(accountId);
      if (!accountId) return { data: undefined };
      return smartListsMock.override ?? lists;
    },
    resolveSmartLists: vi.fn(async (ids: ReadonlySet<number>) => (ids.size ? [101, 102] : [])),
  };
});
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));
vi.mock("@/components/chat/GifPicker", () => ({
  GifPickerButton: ({ onToggle }: { onToggle: () => void }) => <button type="button" onClick={onToggle}>GIF</button>,
  GifPickerStrip: ({ onPick }: { onPick: (g: { id: string; thumbUrl: string; fullUrl: string; title: string }) => void }) => (
    <>
      {["one", "two"].map((t) => (
        <button key={t} type="button" onClick={() => onPick({ id: `g-${t}`, thumbUrl: "", fullUrl: "", title: t })}>
          pick {t}
        </button>
      ))}
    </>
  ),
}));

beforeEach(() => {
  fixtures.accounts = BASE;
  fixtures.scope = { scope: { kind: "all" } };
  smartListsMock.override = null;
});
afterEach(() => {
  cleanup();
  postSpy.mockClear();
  putSpy.mockClear();
  smartListsMock.override = null;
  vi.restoreAllMocks();
  window.localStorage.clear();
  resetPlatformForTests();
});

const REASON = "Add text, media, or a GIF";
const broadcast = () => screen.getByRole("button", { name: /^Publish$/ });
const save = () => screen.getByRole("button", { name: /^Save Draft$/ });
const typeText = (v: string) => fireEvent.change(screen.getByPlaceholderText("Enter your message..."), { target: { value: v } });
const typePrice = (v: string) => fireEvent.change(screen.getByPlaceholderText("0.00"), { target: { value: v } });
const pickCustomDate = () => {
  fireEvent.click(screen.getByLabelText("Schedule"));
  fireEvent.click(screen.getByRole("option", { name: "Custom date" }));
  const d = within(screen.getByRole("dialog", { name: "Custom date" }));
  fireEvent.click(d.getByRole("button", { name: "Next month" }));
  fireEvent.click(d.getByRole("button", { name: /^\d{4}-\d{2}-15$/ }));
  fireEvent.click(d.getByRole("button", { name: "Next" }));
};

it.each([["pending roster", undefined], ["absent forced Creator", "absent"]] as const)(
  "keeps OnlyFans Schedule visible with a %s",
  (_label, forcedAccountId) => {
    const ui = <MassMessageComposer forcedAccountId={forcedAccountId} onClose={() => {}} />;
    if (forcedAccountId) renderWithRoster(ui);
    else render(ui);
    expect(screen.getByLabelText("Schedule")).toBeVisible();
  },
);

describe("MassMessageComposer — Scheduling card", () => {
  it("Custom date sends the picked local time as scheduled_date; auto-unsend only under Immediately", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    expect(screen.getByRole("heading", { name: "Scheduling" })).toBeInTheDocument();
    expect(screen.getByLabelText("Auto-unsend after")).toBeInTheDocument();
    typeText("hello");
    pickCustomDate();
    expect(screen.queryByLabelText("Auto-unsend after")).toBeNull();
    const btn = screen.getByRole("button", { name: /^Publish$/ });
    await waitFor(() => expect(btn).toBeEnabled());
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const body = postSpy.mock.calls[0][1] as { scheduled_date: string };
    const at = new Date(body.scheduled_date);
    expect(at.getDate()).toBe(15);
    expect(at.getTime()).toBeGreaterThan(Date.now());
  });
});

describe("MassMessageComposer — Send to card, no priority banner", () => {
  it("renders the shared Send to card and no priority cap banner", async () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    expect(screen.getByRole("button", { name: "Send to" })).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("group", { name: "Include" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Exclude" })).toBeInTheDocument();
    expect(screen.queryByText(/priority inboxes/)).toBeNull();
  });
});

describe("MassMessageComposer — why the button is disabled, visible without hover", () => {
  it("an empty draft shows the reason; typing clears it", async () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    const btn = broadcast();
    await waitFor(() => expect(btn.getAttribute("title")).toBe(REASON));
    expect(btn).toHaveProperty("disabled", true);
    expect(screen.getByRole("status").textContent).toBe(REASON);

    typeText("hello");
    await waitFor(() => expect(screen.queryByText(REASON)).toBeNull());
    expect(btn).toHaveProperty("disabled", false);
    expect(btn.getAttribute("title")).toBeNull();
    expect(screen.queryByRole("status")).toBeNull();
    expect(postSpy).not.toHaveBeenCalled();
  });
});

describe("MassMessageComposer — the button and the send read one check", () => {
  it.each([
    ["empty text", "", "", REASON],
    ["a price under $3", "hello", "2", PRICE_NOTE],
  ])("%s: Broadcast is off, says why, and a click POSTs nothing", async (_n, text, price, reason) => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    typeText(text);
    typePrice(price);
    const btn = broadcast();
    await waitFor(() => expect(btn.getAttribute("title")).toBe(reason));
    expect(btn).toHaveProperty("disabled", true);
    fireEvent.click(btn);
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("a valid draft POSTs its body once, then closes", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    typePrice("5");
    const btn = broadcast();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(postSpy).toHaveBeenCalledTimes(1);
    const [path, body, opts] = postSpy.mock.calls[0] as [string, Record<string, unknown>, { accountId: string }];
    expect(path).toBe("/api/of/v2/messages/queue");
    expect(opts.accountId).toBe("acct1");
    expect(body).toMatchObject({ text: "hello", price: 5, user_lists: ["fans", "following"], scheduled_date: null });
  });

  it("a cancelled confirm sends nothing", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    typeText("hello");
    const btn = broadcast();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();
  });
});

describe("MassMessageComposer — Save stores per-model settings", () => {
  it("saves settings without requiring text, keeps modal open, and never POSTs a broadcast", async () => {
    const onClose = vi.fn();
    putSpy.mockResolvedValueOnce({ account_id: "acct1", kind: "standard", settings: {}, updated_at: "2026-12-19T12:00:00" });
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    await waitFor(() => expect(save()).toBeEnabled());
    fireEvent.click(save());
    await waitFor(() => expect(putSpy).toHaveBeenCalledTimes(1));
    expect(putSpy.mock.calls[0][0]).toBe("/admin/mass-composer-settings?account_id=acct1");
    expect(putSpy.mock.calls[0][1]).toMatchObject({
      kind: "standard",
      settings: expect.objectContaining({ includes: ["fans", "following"], excludes: [] }),
    });
    expect(postSpy).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("loads saved settings for that Creator on open", async () => {
    vi.mocked(relay.get).mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/mass-composer-settings")) {
        return {
          account_id: "acct1",
          kind: "standard",
          settings: {
            includes: ["following", "999-deleted"],
            excludes: ["fans"],
            smartInclude: [7, 999],
            funnelId: 404,
            unsendAfterHours: "12",
            onlineOnly: true,
            excludeViewedMedia: true,
          },
          updated_at: "2026-12-19T12:00:00",
        };
      }
      return [];
    });
    try {
      renderWithRoster(<MassMessageComposer onClose={vi.fn()} />);
      await waitFor(() => expect(save()).toBeEnabled());
      const unsend = screen.getByLabelText("Auto-unsend after") as HTMLInputElement;
      expect(unsend.value).toBe("12");
      putSpy.mockResolvedValueOnce({ account_id: "acct1", kind: "standard", settings: {}, updated_at: "2026-12-19T12:00:00" });
      fireEvent.click(save());
      await waitFor(() => expect(putSpy).toHaveBeenCalledTimes(1));
      expect(putSpy.mock.calls[0][1]).toMatchObject({
        kind: "standard",
        settings: expect.objectContaining({
          includes: ["following"],
          excludes: ["fans"],
          smartInclude: [7],
          funnelId: null,
          excludeViewedMedia: true,
        }),
      });
    } finally {
      putSpy.mockClear();
      vi.mocked(relay.get).mockImplementation(async () => []);
    }
  });

  it("settings GET failure blocks Publish and Save Draft without falling back to defaults", async () => {
    vi.mocked(relay.get).mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/mass-composer-settings")) throw new Error("500");
      return [];
    });
    try {
      renderWithRoster(<MassMessageComposer onClose={vi.fn()} />);
      typeText("hello");
      await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Couldn't load the Creator's saved settings"));
      expect(broadcast()).toBeDisabled();
      expect(save()).toBeDisabled();
    } finally {
      vi.mocked(relay.get).mockImplementation(async () => []);
    }
  });

  it("smartListsQ failure when saved settings reference Smart Lists blocks Publish and Save Draft", async () => {
    smartListsMock.override = { data: undefined, isError: true, isLoading: false, isFetching: false };
    vi.mocked(relay.get).mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/mass-composer-settings")) {
        return {
          account_id: "acct1",
          kind: "standard",
          settings: { includes: ["fans"], smartExclude: [7] },
          updated_at: "2026-12-19T12:00:00",
        };
      }
      return [];
    });
    try {
      renderWithRoster(<MassMessageComposer onClose={vi.fn()} />);
      typeText("hello");
      await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Couldn't load the Creator's saved settings"));
      expect(broadcast()).toBeDisabled();
      expect(save()).toBeDisabled();
      expect(save().getAttribute("title")).toContain("Couldn't load the Creator's saved settings");
    } finally {
      smartListsMock.override = null;
      vi.mocked(relay.get).mockImplementation(async () => []);
    }
  });

  it("funnelsQ failure when saved settings reference a funnel blocks Publish and Save Draft", async () => {
    vi.mocked(relay.get).mockImplementation(async (path: string) => {
      if (path.startsWith("/admin/mass-composer-settings")) {
        return {
          account_id: "acct1",
          kind: "standard",
          settings: { includes: ["fans"], funnelId: 42 },
          updated_at: "2026-12-19T12:00:00",
        };
      }
      if (path.startsWith("/admin/funnels")) throw new Error("500");
      return [];
    });
    try {
      renderWithRoster(<MassMessageComposer onClose={vi.fn()} />);
      typeText("hello");
      await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Couldn't load the Creator's saved settings"));
      expect(broadcast()).toBeDisabled();
      expect(save()).toBeDisabled();
      expect(save().getAttribute("title")).toContain("Couldn't load the Creator's saved settings");
    } finally {
      vi.mocked(relay.get).mockImplementation(async () => []);
    }
  });

  it("waits for fresh settings refetch instead of applying stale cached settings", async () => {
    const client = makeTestQueryClient();
    client.setQueryData(
      ["mass-composer-settings", "acct1", "standard"],
      { account_id: "acct1", kind: "standard", settings: { unsendAfterHours: "6" }, updated_at: "2026-12-19T11:00:00" },
      { updatedAt: 0 },
    );
    let resolveFresh!: (v: unknown) => void;
    vi.mocked(relay.get).mockImplementation((path: string) => {
      if (path.startsWith("/admin/mass-composer-settings")) {
        return new Promise((r) => { resolveFresh = r; });
      }
      return Promise.resolve([]);
    });
    try {
      renderWithRoster(<MassMessageComposer onClose={vi.fn()} />, client);
      expect(save()).toBeDisabled();
      await act(async () => {
        resolveFresh({ account_id: "acct1", kind: "standard", settings: { unsendAfterHours: "18" }, updated_at: "2026-12-19T12:00:00" });
      });
      await waitFor(() => expect(save()).toBeEnabled());
      expect((screen.getByLabelText("Auto-unsend after") as HTMLInputElement).value).toBe("18");
    } finally {
      vi.mocked(relay.get).mockImplementation(async () => []);
    }
  });

  it("blocks close while Save Draft is in flight and clears save error when switching accounts", async () => {
    const onClose = vi.fn();
    let rejectSave!: (e: Error) => void;
    putSpy.mockImplementationOnce(() => new Promise((_r, rej) => { rejectSave = rej; }));
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    await waitFor(() => expect(save()).toBeEnabled());
    fireEvent.click(save());
    await waitFor(() => expect(screen.getByRole("button", { name: "Saving…" })).toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).not.toHaveBeenCalled();
    await act(async () => { rejectSave(new Error("Save failed")); });
    typeText("hello");
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Save failed"));
    fireEvent.change(screen.getByLabelText("Post as"), { target: { value: "acct2" } });
    await waitFor(() => expect(screen.queryByText("Save failed")).toBeNull());
    putSpy.mockClear();
  });
});

describe("CreateMessage", () => {
  it("a cold Fansly page offers no mass card until the roster arrives, then greys it and never POSTs", async () => {
    const client = makeTestQueryClient();
    const fansly = { id: "900539700124344320", nickname: "Nova", color: "#fff", platform: "fansly" };
    render(<CreateMessage open accountId={fansly.id} onClose={vi.fn()} />, client);
    expect(screen.queryByRole("button", { name: /OF mass message/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Priority mass message/ })).toBeNull();

    await act(async () => { seedRoster(client, [BASE[0], fansly]); });
    const card = await screen.findByRole("button", { name: /OF mass message/ });
    expect(card).toBeDisabled();
    expect(screen.queryByRole("button", { name: /Priority mass message/ })).toBeNull();
    fireEvent.click(card);
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("shows the cards and quick entries once a cold OnlyFans page's roster arrives and opens the page Creator as sender", async () => {
    fixtures.accounts = [BASE[1], BASE[0]];
    const onClose = vi.fn();
    const popup = render(<CreateMessage open accountId="acct1" onClose={onClose} />);
    expect(screen.queryByRole("button", { name: /Priority mass message/i })).toBeNull();
    await act(async () => { seedRoster(popup.queryClient, fixtures.accounts); });
    expect(await screen.findByRole("button", { name: /Priority mass message/i })).toBeVisible();
    expect(screen.getByRole("button", { name: /^Online fans/ })).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: /OF mass message/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    popup.rerender(<CreateMessage open={false} accountId="acct1" onClose={onClose} />);
    await waitFor(() => expect(screen.getByLabelText("Post as")).toHaveValue("acct1"));
  });
});

describe("MassMessageComposer — only massSenders send", () => {
  const NOVA: Fixture = { id: "fs1", nickname: "Nova", color: "#fff", platform: "fansly" };
  const options = () => within(screen.getByLabelText("Post as")).queryAllByRole("option").map((o) => o.textContent);
  const allModels = () => fireEvent.click(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ }));

  it("a Fansly Creator is no option and no All-models chip; the OnlyFans ones stay, in order", async () => {
    fixtures.accounts = [BASE[0], NOVA, BASE[1]];
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    expect(options()).toEqual(["A", "B"]);
    allModels();
    expect(screen.getByText("(2/2 included)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Nova/ })).toBeNull();
  });

  it("a forced Fansly id is no sender: Broadcast refuses and POSTs nothing", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fixtures.accounts = [BASE[0], NOVA];
    renderWithRoster(<MassMessageComposer forcedAccountId="fs1" onClose={() => {}} />);
    typeText("hello");
    const btn = broadcast();
    await waitFor(() => expect(btn.getAttribute("title")).toBe("Pick an account"));
    fireEvent.click(btn);
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("a forced OnlyFans Creator with no session still POSTs from her id", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    const client = makeTestQueryClient();
    renderWithRoster(<MassMessageComposer forcedAccountId="ofX" onClose={onClose} />, client);
    client.setQueryData(ownerAccountsQuery("mass-owner").queryKey, {
      accounts: [...fixtures.accounts, { id: "ofX", platform: "onlyfans", has_session: false }],
    });
    typeText("hello");
    const btn = broadcast();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(postSpy).toHaveBeenCalledTimes(1);
    expect((postSpy.mock.calls[0] as [string, unknown, { accountId: string }])[2].accountId).toBe("ofX");
  });

  it("in Fansly mode there is no sender at all", async () => {
    setPlatform("fansly");
    fixtures.accounts = [NOVA];
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    expect(options()).toEqual(["(no active sessions)"]);
    typeText("hello");
    await waitFor(() => expect(broadcast().getAttribute("title")).toBe("Pick an account"));
    expect(screen.queryByRole("checkbox", { name: /Broadcast from ALL models/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Aa" })).toBeNull();
  });

  it("in Combined Messages Pro with the switch on Fansly the OnlyFans Creators still send, with Aa", async () => {
    setPlatform("fansly");
    fixtures.accounts = [NOVA, BASE[0], BASE[1]];
    renderWithRoster(<AllPlatformsContext value><MassMessageComposer onClose={() => {}} /></AllPlatformsContext>);
    expect(options()).toEqual(["A", "B"]);
    allModels();
    expect(screen.getByText("(2/2 included)")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Aa" })).toBeInTheDocument();
  });

  const inWindow = (ui: ReactElement) => renderWithRoster(<AllPlatformsContext value>{ui}</AllPlatformsContext>);
  const posted = () => postSpy.mock.calls.map((c) => (c[2] as { accountId: string }).accountId);

  it("keeps the selected sender visible after another window changes the inbox group", async () => {
    const groups = BASE.map(({ id, nickname }) => ({ id, name: nickname, accountIds: [id] }));
    const selectGroup = (active: string) =>
      writeStored(modelGroupStorageKey("1"), JSON.stringify({ groups, active }), MODEL_GROUP_EVENT);
    selectGroup("acct1");
    const onClose = vi.fn();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    inWindow(<ModelGroupProvider><MassMessageComposer onClose={onClose} /></ModelGroupProvider>);
    typeText("hello");
    const picker = screen.getByLabelText("Post as");
    expect(picker).toHaveValue("acct1");

    await waitFor(() => expect(broadcast()).toBeEnabled());
    act(() => selectGroup("acct2"));
    const selected = (picker as HTMLSelectElement).value;
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(posted()).toEqual([selected]);
    expect(selected).toBe("acct1");
  });

  it("in the window an All-models send on a mixed list confirms and POSTs only the OnlyFans Creators", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    fixtures.accounts = [BASE[0], NOVA, BASE[1]];
    inWindow(<MassMessageComposer onClose={onClose} />);
    typeText("hello all");
    allModels();
    expect(screen.getByText("(2/2 included)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Nova/ })).toBeNull();
    expect(screen.getByRole("button", { name: "Aa" })).toBeInTheDocument();
    const btn = broadcast();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(confirmSpy).toHaveBeenLastCalledWith("Broadcast from 2 models?");
    expect(posted()).toEqual(["acct1", "acct2"]);
  });

  it("mixed roster with the sidebar on privacy.com.br: the window follows the switch, so no OnlyFans Creator posts", async () => {
    const PAULA: Fixture = { id: "10000001", nickname: "Paula", color: "#fff", platform: "privacy" };
    setPlatform("privacy");
    fixtures.accounts = [PAULA, BASE[0], NOVA, BASE[1]];
    inWindow(<MassMessageComposer onClose={vi.fn()} />);
    expect(options()).toEqual(["(no active sessions)"]);
    typeText("hello all");
    const btn = broadcast();
    expect(btn).toHaveProperty("disabled", true);
    fireEvent.click(btn);
    expect(posted()).toEqual([]);
  });

  it.each([["the default sender", false, ["acct1"]], ["All models", true, ["acct1", "acct2"]]] as const)(
    "live-checked Fansly and privacy.com.br Creators in the roster: %s POSTs only OnlyFans",
    async (_n, all, ids) => {
      const live: LiveCheckMethod[] = ["send_mass_message", "schedule_mass_message"];
      const PAULA: Fixture = { id: "10000001", nickname: "Paula", color: "#fff", platform: "privacy", live_check: live };
      vi.spyOn(window, "confirm").mockReturnValue(true);
      const onClose = vi.fn();
      fixtures.accounts = [PAULA, BASE[0], { ...NOVA, live_check: live }, BASE[1]];
      inWindow(<MassMessageComposer onClose={onClose} />);
      typeText("hello all");
      if (all) allModels();
      const btn = broadcast();
      await waitFor(() => expect(btn).toHaveProperty("disabled", false));
      fireEvent.click(btn);
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
      expect(posted()).toEqual(ids);
    },
  );

  it("a forced privacy.com.br Creator from the OnlyFans sidebar has no sender and POSTs nothing", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fixtures.accounts = [BASE[0], { id: "10000001", nickname: "Paula", color: "#fff", platform: "privacy" }];
    inWindow(<MassMessageComposer forcedAccountId="10000001" onClose={() => {}} />);
    expect(options()).toEqual(["(no active sessions)"]);
    typeText("hello");
    await waitFor(() => expect(broadcast().getAttribute("title")).toBe("Pick an account"));
    fireEvent.click(broadcast());
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("aborts confirmation when an eligible Creator changes Platform", async () => {
    const onClose = vi.fn();
    const view = () => (
      <AllPlatformsContext value>
        <MassMessageComposer onClose={onClose} />
        <IfConfirmHost />
      </AllPlatformsContext>
    );
    const { queryClient } = renderWithRoster(view());
    typeText("hello all");
    allModels();
    fireEvent.click(broadcast());
    expect(await screen.findByText("Broadcast from 2 models?")).toBeInTheDocument();

    await act(async () => { seedRoster(queryClient, [BASE[0], { ...BASE[1], platform: "fansly" }]); });
    await waitFor(() => expect(screen.getByText("(1/1 included)")).toBeInTheDocument());
    await act(async () => fireEvent.click(screen.getByRole("button", { name: "OK" })));

    expect(posted()).toEqual([]);
    expect(broadcast()).toBeEnabled();
  });

  it("rechecks eligible Creators before each POST in a broadcast", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let finish!: (value: object) => void;
    postSpy.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const { queryClient } = renderWithRoster(<MassMessageComposer onClose={vi.fn()} />);
    typeText("hello all");
    allModels();
    fireEvent.click(broadcast());
    await waitFor(() => expect(posted()).toEqual(["acct1"]));

    await act(async () => { seedRoster(queryClient, [BASE[0], { ...BASE[1], platform: "fansly" }]); });
    await waitFor(() => expect(screen.getByText("(1/1 included)")).toBeInTheDocument());
    await act(async () => finish({}));

    expect(posted()).toEqual(["acct1"]);
  });

  it("a confirmed broadcast still reaches every Creator when the composer unmounts mid-send", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let finish!: (value: object) => void;
    postSpy.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
    const { unmount } = renderWithRoster(<MassMessageComposer onClose={vi.fn()} />);
    typeText("hello all");
    allModels();
    fireEvent.click(broadcast());
    await waitFor(() => expect(posted()).toEqual(["acct1"]));

    unmount();
    await act(async () => finish({}));

    await waitFor(() => expect(posted()).toEqual(["acct1", "acct2"]));
  });

  it("in the window a scoped OnlyFans Creator opens an OnlyFans composer: picker and chips skip Nova", () => {
    fixtures.accounts = [NOVA, BASE[0], BASE[1]];
    inWindow(<MassMessageComposer forcedAccountId="acct2" onClose={() => {}} />);
    expect(options()).toEqual(["A", "B"]);
    expect((screen.getByLabelText("Post as") as HTMLSelectElement).value).toBe("acct2");
    allModels();
    expect(screen.getByText("(2/2 included)")).toBeInTheDocument();
  });

  it("in the window a scoped Fansly Creator opens a Fansly composer, which has no sender at all", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fixtures.accounts = [BASE[0], NOVA];
    inWindow(<MassMessageComposer forcedAccountId="fs1" onClose={() => {}} />);
    expect(options()).toEqual(["(no active sessions)"]);
    typeText("hello");
    await waitFor(() => expect(broadcast().getAttribute("title")).toBe("Pick an account"));
    expect(screen.queryByRole("checkbox", { name: /Broadcast from ALL models/ })).toBeNull();
    fireEvent.click(broadcast());
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("in the window the picker seeding a scoped Fansly Creator moves the composer to Fansly: no OnlyFans sender is left", () => {
    fixtures.accounts = [BASE[0], NOVA];
    fixtures.scope = { scope: { kind: "model", accountId: "fs1" } };
    inWindow(<MassMessageComposer onClose={() => {}} />);
    expect(options()).toEqual(["(no active sessions)"]);
  });

  it.each<[string, Fixture[], boolean]>([
    ["OnlyFans All-models keeps Aa", [BASE[0], BASE[1]], true],
    ["a leading Fansly row is skipped for the first OnlyFans sender", [NOVA, BASE[0]], true],
  ])("All-models rich text follows the first sender: %s", async (_label, accounts, aa) => {
    fixtures.accounts = accounts;
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    allModels();
    expect(!!screen.queryByRole("button", { name: "Aa" })).toBe(aa);
  });
});

describe("MassMessageComposer — Fanvue lacks scheduled mass", () => {
  const VUE: Fixture = { id: "fv1", nickname: "Vue", color: "#fff", platform: "fanvue", live_check: ["send_mass_message"] };
  const WHY = "Fanvue picks a scheduled mass's recipients again at send time, after our audience check";

  it("greys Schedule with the reason; Broadcast stays on", async () => {
    setPlatform("fanvue");
    fixtures.accounts = [VUE];
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    typeText("hello");
    await waitFor(() => expect(broadcast().getAttribute("title")).toBeNull());
    const field = screen.getByLabelText("Schedule");
    expect(field).toBeDisabled();
    expect(field.closest("[aria-disabled]")?.getAttribute("title")).toBe(WHY);
    expect(screen.getByText(WHY)).toBeInTheDocument();
  });
});

describe("MassMessageComposer — a granted Fansly Creator gets only the controls her grants cover", () => {
  const VIP = { id: "501", name: "VIP", type: "custom", usersCount: 3 };
  const MASSDM = { id: "502", name: "MASSDMEXCLUDE", type: "custom", usersCount: 2 };
  const nova = (...live_check: LiveCheckMethod[]): Fixture => ({ id: "fs1", nickname: "Nova", color: "#fff", platform: "fansly", live_check });
  const SKY: Fixture = { id: "fs2", nickname: "Sky", color: "#fff", platform: "fansly" };
  const options = () => within(screen.getByLabelText("Post as")).queryAllByRole("option").map((o) => o.textContent);
  const allModelsBox = () => screen.queryByRole("checkbox", { name: /Broadcast from ALL models/ });
  const onFansly = (...accounts: Fixture[]) => {
    setPlatform("fansly");
    fixtures.accounts = accounts;
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
  };

  it("a granted Fansly Creator is the only Fansly option, and All models is hidden", () => {
    onFansly(SKY, nova("send_mass_message"));
    expect(options()).toEqual(["Nova"]);
    expect(allModelsBox()).toBeNull();
  });

  it("losing the last grant keeps All models and Schedule hidden", async () => {
    setPlatform("fansly");
    fixtures.accounts = [nova("send_mass_message", "schedule_mass_message")];
    const { queryClient } = renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    expect(screen.getByLabelText("Schedule")).toBeInTheDocument();
    await act(async () => { seedRoster(queryClient, [nova()]); });
    await waitFor(() => expect(screen.queryByLabelText("Schedule")).toBeNull());
    expect(allModelsBox()).toBeNull();
    expect(broadcast()).toBeDisabled();
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("an ungranted Fansly roster has no Fansly option", () => {
    onFansly(SKY);
    expect(options()).toEqual(["(no active sessions)"]);
  });

  it.each<[string, LiveCheckMethod[], boolean, string | null]>([
    ["send only: no schedule field while scheduling is unproven, Broadcast on", ["send_mass_message"], false, null],
    ["schedule only: the schedule field, Broadcast says why", ["schedule_mass_message"], true,
      "Schedule it: this Creator's Live check covers scheduling only"],
    ["both: the schedule field, Broadcast on", ["send_mass_message", "schedule_mass_message"], true, null],
  ])("%s", async (_n, grants, open, reason) => {
    onFansly(nova(...grants));
    typeText("hello");
    await waitFor(() => expect(broadcast().getAttribute("title")).toBe(reason));
    if (!open) return expect(screen.queryByLabelText("Schedule")).toBeNull();
    expect(screen.getByLabelText("Schedule")).toBeEnabled();
  });

  it("a date set before the grant went stays clearable, never settable", async () => {
    setPlatform("fansly");
    fixtures.accounts = [nova("send_mass_message", "schedule_mass_message")];
    const { queryClient } = renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    pickCustomDate();
    await act(async () => { seedRoster(queryClient, [nova("send_mass_message")]); });
    await waitFor(() => expect(screen.getByLabelText("Schedule")).toBeDisabled());
    expect(screen.getByText("Not yet checked on Fansly")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(screen.queryByLabelText("Schedule")).toBeNull());
  });

  it("the standing exclude list is not seeded: the body carries no excluded_user_lists", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const get = vi.mocked(relay.get);
    get.mockImplementation(((path: string) =>
      Promise.resolve(path.startsWith("/api/of/v2/lists") ? { list: [VIP, MASSDM], hasMore: false } : [])) as never);
    try {
      const onClose = vi.fn();
      setPlatform("fansly");
      fixtures.accounts = [nova("send_mass_message")];
      renderWithRoster(<MassMessageComposer onClose={onClose} />);
      await waitFor(() => expect(screen.getAllByRole("checkbox", { name: /^MASSDMEXCLUDE/ })).toHaveLength(2));
      typeText("hello");
      await waitFor(() => expect(broadcast()).toBeEnabled());
      fireEvent.click(broadcast());
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
      const [path, body, opts] = postSpy.mock.calls[0] as [string, Record<string, unknown>, { accountId: string }];
      expect([path, opts.accountId]).toEqual(["/api/of/v2/messages/queue", "fs1"]);
      expect(body).toMatchObject({ text: "hello", excluded_user_lists: [], scheduled_date: null });
    } finally {
      get.mockImplementation((async () => []) as never);
    }
  });

  it("a Branch refusal reads plainly", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const reason = "platform_lacks:send_mass_message:price";
    postSpy.mockImplementationOnce(async () => { throw new RelayError(501, { detail: reason }, reason); });
    onFansly(nova("send_mass_message"));
    typeText("hello");
    typePrice("5");
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("Fansly doesn't support this"));
    expect(postSpy).toHaveBeenCalledTimes(1);
  });

  it("a schedule set for one Creator stays visible and clearable after switching to one without the schedule grant", async () => {
    onFansly(nova("send_mass_message", "schedule_mass_message"), { ...SKY, live_check: ["send_mass_message"] });
    typeText("hello");
    pickCustomDate();
    await waitFor(() => expect(screen.getByRole("button", { name: /^Publish$/ })).toBeEnabled());
    fireEvent.change(screen.getByLabelText("Post as"), { target: { value: "fs2" } });
    await waitFor(() => expect(screen.getByRole("button", { name: /^Publish$/ }).getAttribute("title")).toBe(MASS_NO_SCHEDULE));
    expect(screen.getByLabelText("Select date")).toHaveTextContent(/^\d{4}-\d{2}-15 \d{1,2}:\d{2} [AP]M$/);
    expect(screen.getByLabelText("Schedule")).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    await waitFor(() => expect(broadcast()).toBeEnabled());
    expect(screen.queryByLabelText("Schedule")).toBeNull();
  });

  it("a forced launch of a granted Fansly Creator with an expired session still sends from her", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    fixtures.accounts = [BASE[0], { ...nova("send_mass_message"), has_session: false }];
    renderWithRoster(<MassMessageComposer forcedAccountId="fs1" onClose={onClose} />);
    typeText("hello");
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect((postSpy.mock.calls[0] as [string, unknown, { accountId: string }])[2].accountId).toBe("fs1");
  });

  it("a forced launch of a granted Fansly Creator from the OnlyFans sidebar sends from her", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    fixtures.accounts = [BASE[0], nova("send_mass_message")];
    renderWithRoster(<MassMessageComposer forcedAccountId="fs1" onClose={onClose} />);
    expect(allModelsBox()).toBeNull();
    typeText("hello");
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect((postSpy.mock.calls[0] as [string, unknown, { accountId: string }])[2].accountId).toBe("fs1");
  });
});

describe("MassMessageComposer — all-models resets the Smart List picks", () => {
  it("a picked Smart List is cleared by all-models on → off", async () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    const chip = () => screen.getAllByRole("checkbox", { name: /^Whales/ })[0];
    await waitFor(() => expect(chip()).toBeTruthy());
    fireEvent.click(chip());
    expect(chip()).toBeChecked();

    const all = screen.getByRole("checkbox", { name: /Broadcast from ALL models/ });
    expect(useSmartListsSpy).toHaveBeenLastCalledWith("acct1");
    fireEvent.click(all);
    expect(screen.queryByRole("checkbox", { name: /^Whales/ })).toBeNull();
    expect(useSmartListsSpy).toHaveBeenLastCalledWith(null);
    fireEvent.click(all);
    await waitFor(() => expect(chip()).toBeTruthy());
    expect(screen.getAllByRole("checkbox", { name: /^Whales/ }).map((b) => (b as HTMLInputElement).checked))
      .toEqual([false, false]);
  });
});

describe("MassMessageComposer — a failed trailing GIF send never re-arms the broadcast", () => {
  it("the second GIF's POST fails: the failure is shown, Broadcast stays off, one primary POST", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    postSpy
      .mockImplementationOnce(async () => ({}))
      .mockImplementationOnce(async () => { throw new Error("OF said no"); });
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    typePrice("5");
    for (const t of ["one", "two"]) {
      fireEvent.click(screen.getByRole("button", { name: "GIF" }));
      fireEvent.click(screen.getByRole("button", { name: `pick ${t}` }));
    }
    const btn = broadcast();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("1 of 1 extra GIF send failed");
    expect(alert.textContent).toContain("GIF two — OF said no");
    expect(broadcast()).toHaveProperty("disabled", true);
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(screen.getAllByRole("button", { name: "Close" })).toHaveLength(1);
    expect(onClose).not.toHaveBeenCalled();

    fireEvent.click(broadcast());
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).toHaveBeenCalledTimes(2);
    const bodies = postSpy.mock.calls.map((c) => c[1] as Record<string, unknown>);
    expect(bodies.filter((b) => b.text === "hello")).toHaveLength(1);
    expect(bodies.map((b) => [b.text, b.price, b.giphy_id])).toEqual([["hello", 5, "g-one"], ["", 0, "g-two"]]);
  });
});

describe("MassMessageComposer — all-models partial failure", () => {
  it("BUG: the content locks and the retry sends the same body from the failed model only (was: from every model)", async () => {
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    postSpy.mockImplementation(async (...a: unknown[]) => {
      if ((a[2] as { accountId: string }).accountId === "acct2") throw new Error("HTTP 500");
      return {};
    });
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello all");
    fireEvent.click(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ }));
    const btn = broadcast();
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("1/2 succeeded"));
    expect(screen.getByText("Fan-out results — 1/2 succeeded")).toBeTruthy();
    expect(screen.getByPlaceholderText("Enter your message...").matches(":disabled")).toBe(true);
    expect(onClose).not.toHaveBeenCalled();

    postSpy.mockClear();
    postSpy.mockImplementation(async () => ({}));
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
    fireEvent.click(btn);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(confirmSpy).toHaveBeenLastCalledWith("Broadcast from 1 model?");
    expect(postSpy.mock.calls.map((c) => [(c[2] as { accountId: string }).accountId, (c[1] as { text: string }).text]))
      .toEqual([["acct2", "hello all"]]);
  });
});

describe("MassMessageComposer — all-models takes one GIF", () => {
  it("BUG: a 2nd GIF disables Broadcast with its reason (was: only the first sent, the rest dropped)", async () => {
    renderWithRoster(<MassMessageComposer onClose={vi.fn()} />);
    typeText("hello all");
    fireEvent.click(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ }));
    for (const t of ["one", "two"]) {
      fireEvent.click(screen.getByRole("button", { name: "GIF" }));
      fireEvent.click(screen.getByRole("button", { name: `pick ${t}` }));
    }
    const btn = broadcast();
    await waitFor(() => expect(btn.getAttribute("title")).toBe(MASS_ONE_GIF_ALL_MODELS));
    expect(btn).toHaveProperty("disabled", true);
    expect(screen.getByRole("status").textContent).toBe(MASS_ONE_GIF_ALL_MODELS);

    fireEvent.click(screen.getAllByRole("button", { name: "Remove GIF" })[1]);
    await waitFor(() => expect(btn).toHaveProperty("disabled", false));
  });
});

describe("MassMessageComposer — once touched, Escape stays off until it closes (a reverted edit too); × always closes", () => {
  const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  const VIP = { id: 501, name: "VIP", type: "custom", usersCount: 3 };
  const MASSDM = { id: 502, name: "MASSDMEXCLUDE", type: "custom", usersCount: 2 };
  const box = (name: string, side: 0 | 1) => screen.getAllByRole("checkbox", { name: new RegExp(`^${name}`) })[side];
  it("a custom exclusion ticked before the seeding lands stays an edit after it", async () => {
    let land!: (v: unknown) => void;
    const pending = new Promise((r) => { land = r; });
    const get = vi.mocked(relay.get);
    get.mockImplementation(((path: string) => (path.startsWith("/api/of/v2/lists") ? pending : Promise.resolve([]))) as never);
    try {
      const qc = makeTestQueryClient();
      qc.setQueryData(["fan-lists", "acct1"], [VIP, MASSDM], { updatedAt: 0 });
      const onClose = vi.fn();
      renderWithRoster(<MassMessageComposer forcedAccountId="acct1" onClose={onClose} />, qc);
      fireEvent.click(box("VIP", 1));
      expect(box("MASSDMEXCLUDE", 1)).not.toBeChecked();
      land({ list: [VIP, MASSDM], hasMore: false });
      await waitFor(() => expect(box("MASSDMEXCLUDE", 1)).toBeChecked());
      expect(box("VIP", 1)).toBeChecked();
      escape();
      expect(onClose).not.toHaveBeenCalled();
    } finally {
      get.mockImplementation((async () => []) as never);
    }
  });
  it("BUG: a later lists page failing shuts Publish and Save (was: partial lists, no MASSDMEXCLUDE, sent)", async () => {
    const get = vi.mocked(relay.get);
    get.mockImplementation(((path: string) => !path.startsWith("/api/of/v2/lists") ? Promise.resolve([])
      : path.includes("offset") ? Promise.reject(new Error("502")) : Promise.resolve({ list: [VIP], hasMore: true })) as never);
    try {
      renderWithRoster(<MassMessageComposer forcedAccountId="acct1" onClose={() => {}} />);
      typeText("hello");
      await waitFor(() => expect(broadcast().getAttribute("title")).toBe(LISTS_FAILED));
      expect(broadcast()).toBeDisabled();
      expect(screen.getByRole("button", { name: /^Save Draft$/ })).toBeDisabled();
      expect(postSpy).not.toHaveBeenCalled();
    } finally {
      get.mockImplementation((async () => []) as never);
    }
  });
  it("BUG: OF lists still loading keep Publish and Save shut (was: sent without the MASSDMEXCLUDE exclude)", async () => {
    let land!: (v: unknown) => void;
    const pending = new Promise((r) => { land = r; });
    const get = vi.mocked(relay.get);
    get.mockImplementation(((path: string) => (path.startsWith("/api/of/v2/lists") ? pending : Promise.resolve([]))) as never);
    try {
      renderWithRoster(<MassMessageComposer forcedAccountId="acct1" onClose={() => {}} />);
      typeText("hello");
      await act(async () => {});
      expect(broadcast()).toBeDisabled();
      expect(broadcast().getAttribute("title")).toBe(LISTS_LOADING);
      expect(save()).toBeDisabled();
      land({ list: [VIP, MASSDM], hasMore: false });
      await waitFor(() => expect(broadcast()).toBeEnabled());
      expect(box("MASSDMEXCLUDE", 1)).toBeChecked();
    } finally {
      get.mockImplementation((async () => []) as never);
    }
  });
  it("BUG: a click the moment lists land sends (was: refused with the stale 'Loading the Creator's lists…')", async () => {
    let land!: (v: unknown) => void;
    const pending = new Promise((r) => { land = r; });
    const get = vi.mocked(relay.get);
    get.mockImplementation(((path: string) => (path.startsWith("/api/of/v2/lists") ? pending : Promise.resolve([]))) as never);
    useSmartListsSpy.mockImplementation(() => {
      const until = performance.now() + 8;
      while (performance.now() < until);
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    const seen = new MutationObserver(() => {
      if (broadcast().hasAttribute("disabled")) return;
      seen.disconnect();
      fireEvent.click(broadcast());
    });
    try {
      renderWithRoster(<MassMessageComposer forcedAccountId="acct1" onClose={onClose} />);
      typeText("hello");
      await act(async () => {});
      expect(broadcast()).toBeDisabled();
      seen.observe(broadcast(), { attributes: true, attributeFilter: ["disabled"] });
      land({ list: [VIP, MASSDM], hasMore: false });
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
      expect(postSpy).toHaveBeenCalledTimes(1);
      expect(postSpy.mock.calls[0][1]).toMatchObject({ text: "hello", excluded_user_lists: [String(MASSDM.id)] });
    } finally {
      seen.disconnect();
      useSmartListsSpy.mockReset();
      get.mockImplementation((async () => []) as never);
    }
  });
  it("typed then cleared: Escape still does nothing (declared), × closes", () => {
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    typeText("");
    escape();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("MassMessageComposer — Escape never drops a typed draft", () => {
  const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  it("clean: Escape closes", () => {
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  it("dirty: Escape does nothing", () => {
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
  async function seeded(onClose: () => void) {
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    await waitFor(() => expect(screen.getAllByRole("checkbox", { name: /^Whales/ })[0]).toBeTruthy());
  }
  it("seeded and untouched: Escape still closes", async () => {
    const onClose = vi.fn();
    await seeded(onClose);
    escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  it.each([
    ["a Smart List", () => fireEvent.click(screen.getAllByRole("checkbox", { name: /^Whales/ })[0])],
    ["the audience (All fans off)", () => fireEvent.click(screen.getAllByRole("checkbox", { name: /^All fans/ })[0])],
  ])("only %s set: Escape does nothing", async (_n, act) => {
    const onClose = vi.fn();
    await seeded(onClose);
    act();
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
  it("Mass Online: only a targeting limit set: Escape does nothing", async () => {
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer preset={{ onlineOnly: true }} onClose={onClose} />);
    await waitFor(() => expect(screen.getAllByRole("checkbox", { name: /^Whales/ })[0]).toBeTruthy());
    fireEvent.change(screen.getByLabelText("Fans with unread messages (up to N)"), { target: { value: "50" } });
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("MassMessageComposer — Escape in a picker's search box leaves even a clean composer open", () => {
  it.each([["Emoji picker"], ["Insert saved template"], ["Tag other creators in this message"]])("%s", async (name) => {
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    fireEvent.click(screen.getByTitle(name));
    const input = await waitFor(() => {
      const el = [...document.querySelectorAll<HTMLInputElement>("input[type=text], input[type=search]")]
        .find((i) => !i.closest('[role="dialog"]'));
      if (!el) throw new Error(`no search box for ${name}`);
      return el;
    });
    input.focus();
    fireEvent.keyDown(input, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("MassMessageComposer — Include → Filter box", () => {
  const allModels = () => fireEvent.click(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ }));
  const onlineFans = () => fireEvent.click(screen.getByRole("checkbox", { name: "Online fans" }));
  const onlineIdsFor = () => vi.mocked(relay.get).mock.calls
    .filter((c) => c[0] === "/api/of/v2/subscribers/online-ids")
    .map((c) => (c[1] as { accountId: string }).accountId);
  const bodies = () => postSpy.mock.calls.map((c) => c[1] as Record<string, unknown>);
  beforeEach(() => vi.mocked(relay.get).mockClear());

  it("sits inside Include; Online fans starts off and fetches nobody's online list", async () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    const include = screen.getByRole("group", { name: "Include" });
    expect(within(include).getByRole("button", { name: "Filter" })).toBeInTheDocument();
    expect(within(include).getByRole("checkbox", { name: "Online fans" })).not.toBeChecked();
    await new Promise((r) => setTimeout(r, 20));
    expect(onlineIdsFor()).toEqual([]);
  });

  it.each([["one Creator", false, ["acct1"]], ["all models", true, ["acct1", "acct2"]]] as const)(
    "ticking Online fans fetches the online list once per targeted Creator: %s",
    async (_n, all, ids) => {
      renderWithRoster(<MassMessageComposer onClose={() => {}} />);
      if (all) allModels();
      onlineFans();
      await waitFor(() => expect([...onlineIdsFor()].sort()).toEqual(ids));
    },
  );

  it("filters ride a standard send; online_only only when ticked", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello");
    fireEvent.click(screen.getByRole("button", { name: "Increase Tipped over" }));
    fireEvent.click(screen.getByRole("button", { name: "Increase Subscribed over" }));
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(bodies()[0]).toMatchObject({ min_tipped: 1, subscribed_over_days: 30 });
    expect(bodies()[0]).not.toHaveProperty("online_only");
  });

  it("all-models fan-out sends the same filtered body to every Creator", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer onClose={onClose} />);
    typeText("hello all");
    allModels();
    fireEvent.click(screen.getByRole("button", { name: "Increase Total spend (excl. 20% fee)" }));
    onlineFans();
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(bodies()).toHaveLength(2);
    expect(bodies()[0]).toMatchObject({ min_total_spent: 1.25, online_only: true });
    expect(bodies()[1]).toEqual(bodies()[0]);
  });

  it("thresholds + Online fans + a schedule: the server's reason, no POST", async () => {
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    typeText("hello");
    fireEvent.click(screen.getByRole("button", { name: "Increase Tipped over" }));
    onlineFans();
    pickCustomDate();
    const btn = screen.getByRole("button", { name: /^Publish$/ });
    await waitFor(() => expect(btn.getAttribute("title")).toBe(THRESHOLDS_ONLINE_LATER));
    fireEvent.click(btn);
    await new Promise((r) => setTimeout(r, 20));
    expect(postSpy).not.toHaveBeenCalled();
  });

  it("Mass Online opens with Online fans ticked and the send carries online_only", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer preset={{ onlineOnly: true }} onClose={onClose} />);
    expect(screen.getByRole("checkbox", { name: "Online fans" })).toBeChecked();
    typeText("hello");
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(bodies()[0]).toMatchObject({ online_only: true });
  });

  it.each([
    ["fanvue", { id: "fv1", nickname: "Vue", color: "#fff", platform: "fanvue", live_check: ["send_mass_message"] }],
    ["fansly", { id: "fs1", nickname: "Nova", color: "#fff", platform: "fansly", live_check: ["send_mass_message"] }],
  ] as const)("a granted %s Creator gets no Filter box and never sends online_only", async (platform, who) => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    setPlatform(platform);
    fixtures.accounts = [{ ...who, live_check: [...who.live_check] }];
    const onClose = vi.fn();
    renderWithRoster(<MassMessageComposer preset={{ onlineOnly: true }} onClose={onClose} />);
    typeText("hello");
    await waitFor(() => expect(broadcast()).toBeEnabled());
    expect(screen.queryByRole("checkbox", { name: "Online fans" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Filter" })).toBeNull();
    expect(screen.queryByLabelText("Fans who messaged me in the last N hrs")).toBeNull();
    expect(screen.queryByLabelText("Fans with unread messages (up to N)")).toBeNull();
    fireEvent.click(broadcast());
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(bodies()[0]).not.toHaveProperty("online_only");
    expect(onlineIdsFor()).toEqual([]);
  });

  const NONE = "No fan clears these thresholds right now — nothing was sent.";
  const refuse = () => postSpy.mockImplementationOnce(async () => { throw new RelayError(422, { detail: NONE }, NONE); });

  it("a server 422 shows its text verbatim", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    refuse();
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    typeText("hello");
    fireEvent.click(screen.getByRole("button", { name: "Increase Tipped over" }));
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe(NONE));
  });

  it("all models: a 422 lands on that Creator's result row only", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    refuse();
    renderWithRoster(<MassMessageComposer onClose={() => {}} />);
    typeText("hello all");
    allModels();
    fireEvent.click(screen.getByRole("button", { name: "Increase Tipped over" }));
    await waitFor(() => expect(broadcast()).toBeEnabled());
    fireEvent.click(broadcast());
    await waitFor(() => expect(screen.getByText(`acct1 — ${NONE}`)).toBeInTheDocument());
    expect(screen.getAllByText(new RegExp(NONE))).toHaveLength(1);
    expect(postSpy).toHaveBeenCalledTimes(2);
  });
});
