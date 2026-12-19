import { afterEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";

import { makeTestQueryClient, renderWithProviders } from "@/test-utils";
import { ownerAccountsQuery } from "@/lib/ownerAccounts";
import { relay } from "@/lib/relay";
import { chatterAccountsQuery } from "@/lib/chatterAccounts";
import type { ChatterFlatAccountDTO } from "@/contexts/ChatterContext";
import { AutomatedMessageCards } from "./AutomatedMessagesTab";
import { nudgeDraftKey } from "@/hooks/useNudgeConfig";
import { readDraft } from "@/lib/pendingDraft";
import CreateMessage from "./CreateMessagePopUp";

const signedIn = vi.hoisted(() => ({ value: { user: { user_id: "popup-owner" } } as { user: { user_id: string } } | null }));
const mockGranted = vi.hoisted(() => ({ value: null as Set<string> | null }));
vi.mock("@/components/shell/useGrantedPages", () => ({
  useGrantedPages: () => mockGranted.value,
}));
vi.mock("@/contexts/UserContext", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/contexts/UserContext")>(),
  useOptionalUser: () => signedIn.value,
  useUser: () => signedIn.value,
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(async () => ({})), post: vi.fn(async () => ({})) } };
});

vi.mock("@/components/compose/LazyMassMessageComposer", async () => ({
  LazyMassMessageComposer: (await import("@/components/compose/MassMessageComposer")).MassMessageComposer,
}));
vi.mock("@/contexts/ChatterContext", async (importOriginal) => ({
  ...await importOriginal<typeof import("@/contexts/ChatterContext")>(),
  useChatter: () => ({ chatter: null }),
}));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
vi.mock("@/contexts/ScopeContext", () => {
  const all = { scope: { kind: "all" } };
  return { useScope: () => all };
});

const OF = { id: "acct1", nickname: "A", color: "#fff" };
const OF2 = { id: "acct2", nickname: "B", color: "#fff" };
const GRANTED = {
  id: "900539700124344320", nickname: "Nova", color: "#fff", platform: "fansly",
  live_check: ["schedule_mass_message", "send_mass_message"],
};
const UNGRANTED = { id: "900539700124344321", nickname: "Ivy", color: "#fff", platform: "fansly" };
const FANVUE = { id: "fv-1", nickname: "Vee", color: "#fff", platform: "fanvue" };
const FANVUE_GRANTED = { id: "fv-2", nickname: "Gee", color: "#fff", platform: "fanvue", live_check: ["send_mass_message"] };

function rosterClient() {
  const client = makeTestQueryClient();
  client.setQueryData(ownerAccountsQuery("popup-owner").queryKey, {
    accounts: [OF, OF2, GRANTED, UNGRANTED, FANVUE, FANVUE_GRANTED].map((a) => ({ is_active: true, has_session: true, ...a })),
    active_account_id: null,
  });
  return client;
}

function renderPopUp(accountId: string) {
  return renderWithProviders(<CreateMessage open accountId={accountId} onClose={vi.fn()} />, rosterClient());
}

function Host({ accountId, onClose }: { accountId: string; onClose: () => void }) {
  const [open, setOpen] = useState(true);
  return <CreateMessage open={open} accountId={accountId} onClose={() => { setOpen(false); onClose(); }} />;
}

const QUICK = ["Mass all creators", "Priority all creators", "Priority creator mass", "Online fans"];
const quickEntries = () => {
  const section = screen.queryByRole("region", { name: "Quick entries" });
  return section ? within(section).getAllByRole("button").map((b) => b.querySelector("span > span")?.textContent) : [];
};

const massCards = () => {
  const section = screen.queryByRole("region", { name: "Mass messages" });
  return section ? within(section).getAllByRole("button").map((b) => b.querySelector("span > span")?.textContent) : [];
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  signedIn.value = { user: { user_id: "popup-owner" } };
  mockGranted.value = null;
  window.localStorage.clear();
});

function renderAsChatter(accountId: string, platform: string) {
  signedIn.value = null;
  const client = makeTestQueryClient();
  client.setQueryData(chatterAccountsQuery.queryKey, [{ account_id: accountId, platform } as ChatterFlatAccountDTO]);
  return renderWithProviders(<CreateMessage open accountId={accountId} onClose={vi.fn()} />, client);
}

function expectGrey(reason: string) {
  expect(massCards()).toEqual(["OF mass message"]);
  expect(quickEntries()).toEqual([]);
  const card = screen.getByRole("button", { name: /OF mass message/ });
  expect(card).toBeDisabled();
  expect(card).toHaveAttribute("title", reason);
  expect(card).toHaveTextContent(reason);
  fireEvent.click(card);
  expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
}

describe("CreateMessage pop-up mass cards", () => {
  it("an OnlyFans Creator gets the quick entries on top, then Priority and OF mass message; no Message online fans", () => {
    renderPopUp(OF.id);
    expect(quickEntries()).toEqual(QUICK);
    expect(massCards()).toEqual(["Priority mass message", "OF mass message"]);
    expect(screen.queryByRole("button", { name: /Message online fans/ })).toBeNull();
  });

  it("a granted Fansly Creator gets the OF mass message card only, and Next lights once it is picked", () => {
    renderPopUp(GRANTED.id);
    expect(massCards()).toEqual(["OF mass message"]);
    expect(quickEntries()).toEqual([]);
    const next = screen.getByRole("button", { name: "Next" });
    expect(next).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: /OF mass message/ }));
    expect(next).toBeEnabled();
  });

  it("a known ungranted Fansly Creator sees OF mass message greyed with the reason, Next stays off", () => {
    renderPopUp(UNGRANTED.id);
    expectGrey("Not yet checked on Fansly");
  });

  it("an ungranted Fanvue Creator sees it greyed with the Fanvue reason", () => {
    renderPopUp(FANVUE.id);
    expectGrey("Not yet checked on Fanvue");
  });

  it("a chatter's Fanvue Creator stays grey: chatter rows carry no Live-check grant", () => {
    renderAsChatter(FANVUE_GRANTED.id, "fanvue");
    expectGrey("Not yet checked on Fanvue");
  });

  it("a Creator whose roster row has not arrived gets no mass card and no Priority", () => {
    renderWithProviders(<CreateMessage open accountId={FANVUE.id} onClose={vi.fn()} />, makeTestQueryClient());
    expect(massCards()).toEqual([]);
    expect(quickEntries()).toEqual([]);
    expect(screen.queryByRole("button", { name: /Priority mass message/ })).toBeNull();
  });

  it("with no Creator picked the cards follow the Platform mode, roster or not", () => {
    renderWithProviders(<CreateMessage open accountId={null} onClose={vi.fn()} />, makeTestQueryClient());
    expect(quickEntries()).toEqual(QUICK);
    expect(massCards()).toEqual(["Priority mass message", "OF mass message"]);
  });

  it("an owner's Fanvue Creator with a Live-check grant gets the live card", () => {
    renderPopUp(FANVUE_GRANTED.id);
    expect(massCards()).toEqual(["OF mass message"]);
    const card = screen.getByRole("button", { name: /OF mass message/ });
    expect(card).toBeEnabled();
    expect(card).not.toHaveAttribute("title");
    fireEvent.click(card);
    expect(screen.getByRole("button", { name: "Next" })).toBeEnabled();
  });

  it("hides Automated messages for non-OF Creators even when automatedMessageCards is passed", () => {
    renderWithProviders(
      <CreateMessage open accountId={GRANTED.id} automatedMessageCards={<AutomatedMessageCards accountId={GRANTED.id} />} onClose={vi.fn()} />,
      rosterClient(),
    );
    expect(massCards()).toEqual(["OF mass message"]);
    expect(screen.queryByRole("region", { name: "Automated messages" })).toBeNull();
  });

  it("Combined All Models with only Fanvue/Fansly Creators uses scopePresentation and hides OF-only cards", () => {
    renderWithProviders(
      <CreateMessage
        open
        accountId={null}
        accounts={[FANVUE]}
        scopePlatforms={["fanvue"]}
        automatedMessageCards={<AutomatedMessageCards accountId={FANVUE.id} />}
        onClose={vi.fn()}
      />,
      rosterClient(),
    );
    expectGrey("Not yet checked on Fanvue");
    expect(screen.queryByRole("region", { name: "Automated messages" })).toBeNull();
  });

  it("chatter granted only /messages-pro sees standard mass + standard quick entries only, no Priority or Automated", () => {
    mockGranted.value = new Set(["/messages-pro"]);
    renderWithProviders(
      <CreateMessage open accountId={OF.id} automatedMessageCards={<AutomatedMessageCards accountId={OF.id} />} onClose={vi.fn()} />,
      rosterClient(),
    );
    expect(quickEntries()).toEqual(["Mass all creators", "Online fans"]);
    expect(massCards()).toEqual(["OF mass message"]);
    expect(screen.queryByRole("region", { name: "Automated messages" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /OF mass message/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(typeOptions()).toEqual(["OF mass message"]);
  });
});

const view = () => screen.getByRole("dialog", { name: "New message" });
const typeBox = () => within(view()).getByRole("combobox", { name: "Message type" });
const typeOptions = () => {
  fireEvent.click(typeBox());
  const names = within(screen.getByRole("listbox", { name: "Message type" })).getAllByRole("option").map((o) => o.textContent);
  fireEvent.click(typeBox());
  return names;
};
const pickType = (name: string) => {
  fireEvent.click(typeBox());
  fireEvent.click(screen.getByRole("option", { name }));
};
const postAs = () => within(view()).getByRole("combobox", { name: "Post as" });

function openView(accountId: string, card: RegExp) {
  const onClose = vi.fn();
  renderWithProviders(<Host accountId={accountId} onClose={onClose} />, rosterClient());
  fireEvent.click(screen.getByRole("button", { name: card }));
  fireEvent.click(screen.getByRole("button", { name: "Next" }));
  return onClose;
}

const ALL_TYPES = [
  "Priority mass message",
  "OF mass message",
  "Nudge",
  "Subscriber welcome",
  "Purchases",
  "Expiring soon",
  "Expired",
  "Resubscribe",
  "Birthday greetings",
];

describe("CreateMessage New message view", () => {
  it("OF mass + Next opens New message: Back, the type dropdown (Priority, divider, rest of smart messages), Save, Publish; no footer", async () => {
    openView(OF.id, /OF mass message/);
    expect(screen.queryByRole("dialog", { name: "Create message" })).toBeNull();
    expect(within(view()).getByRole("button", { name: "Back" })).toBeEnabled();
    expect(typeBox()).toHaveTextContent("OF mass message");
    expect(typeOptions()).toEqual(ALL_TYPES);
    fireEvent.click(typeBox());
    const list = screen.getByRole("listbox", { name: "Message type" });
    const items = Array.from(list.children).map((el) => el.getAttribute("role") === "separator" ? "---" : el.textContent);
    expect(items).toEqual([ALL_TYPES[0], "---", ...ALL_TYPES.slice(1)]);
    fireEvent.click(typeBox());
    const save = within(view()).getByRole("button", { name: "Save Draft" });
    await waitFor(() => expect(save).toBeEnabled());
    expect(within(view()).getByRole("button", { name: "Publish" })).toBeInTheDocument();
    for (const gone of ["Cancel", "Broadcast", "Send"]) expect(within(view()).queryByRole("button", { name: gone })).toBeNull();
  });

  it("a granted Fansly Creator's dropdown offers OF mass message only with no separator", () => {
    openView(GRANTED.id, /OF mass message/);
    expect(typeOptions()).toEqual(["OF mass message"]);
    fireEvent.click(typeBox());
    expect(within(screen.getByRole("listbox", { name: "Message type" })).queryByRole("separator", { hidden: true })).toBeNull();
    fireEvent.click(typeBox());
  });

  it("switching to an automated smart message opens its editor with the same type dropdown and switches back", async () => {
    openView(OF.id, /OF mass message/);
    await waitFor(() => expect(postAs()).toHaveValue(OF.id));
    pickType("Nudge");
    await waitFor(() => expect(typeBox()).toHaveTextContent("Nudge"));
    expect(within(view()).getByRole("heading", { name: "Nudge online" })).toBeInTheDocument();
    expect(typeOptions()).toEqual(ALL_TYPES);
    pickType("Priority mass message");
    await waitFor(() => expect(typeBox()).toHaveTextContent("Priority mass message"));
    expect(postAs()).toHaveValue(OF.id);
  });

  it("changing #ae-trigger inside AutomatedEditor updates CreateMessage view.type so header dropdown can switch back", async () => {
    const get = vi.mocked(relay.get);
    const prev = get.getMockImplementation();
    onTestFinished(() => { get.mockImplementation(prev!); });
    const pfDefaults = { enabled: false, text: "", media_ids: [], price_cents: 0, starts_at: null, ends_at: null, unsend_minutes: 0, frequency: "every", delay_range: [1, 3] };
    get.mockImplementation(async (path: string) =>
      path.startsWith("/admin/purchase-followup-config")
        ? { account_id: OF.id, defaults: pfDefaults, config: pfDefaults }
        : path.startsWith("/admin/nudge-config")
          ? { account_id: OF.id, config: { enabled: true, slots: {} }, defaults: {} }
          : {});
    openView(OF.id, /OF mass message/);
    pickType("Nudge");
    await waitFor(() => expect(typeBox()).toHaveTextContent("Nudge"));
    const trigBox = within(view()).getByRole("combobox", { name: "Trigger" });
    fireEvent.click(trigBox);
    fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: "Fan purchases PPV" }));
    await waitFor(() => expect(typeBox()).toHaveTextContent("Purchases"));
    pickType("Nudge");
    await waitFor(() => expect(typeBox()).toHaveTextContent("Nudge"));
    expect(within(view()).getByRole("heading", { name: "Nudge online" })).toBeInTheDocument();
  });

  it("leaving a dirty Nudge editor via header type dropdown clears the Nudge draft after confirm", async () => {
    const get = vi.mocked(relay.get);
    const prev = get.getMockImplementation();
    onTestFinished(() => { get.mockImplementation(prev!); });
    get.mockImplementation(async (path: string) =>
      path.startsWith("/admin/nudge-config")
        ? { account_id: OF.id, config: { enabled: true, slots: {} }, defaults: {} }
        : {});
    const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
    openView(OF.id, /OF mass message/);
    pickType("Nudge");
    const toggle = await waitFor(() => within(view()).getByRole("switch", { name: "Attach image" }));
    fireEvent.click(toggle);
    pickType("OF mass message");
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(typeBox()).toHaveTextContent("OF mass message"));
    expect(readDraft(nudgeDraftKey(OF.id))).toBeNull();
  });

  it("switching Creator to a non-OF Creator inside the composer immediately drops OF-only header options", async () => {
    openView(OF.id, /OF mass message/);
    pickType("Nudge");
    await waitFor(() => expect(typeBox()).toHaveTextContent("Nudge"));
    const creatorBox = within(view()).getByRole("combobox", { name: "Creator" });
    fireEvent.click(creatorBox);
    fireEvent.click(within(screen.getByRole("listbox")).getByRole("option", { name: /Nova/ }));
    expect(typeOptions()).toEqual(["OF mass message"]);
    expect(typeBox()).toHaveTextContent("Nudge");
    pickType("OF mass message");
    await waitFor(() => expect(typeBox()).toHaveTextContent("OF mass message"));
    expect(typeOptions()).toEqual(["OF mass message"]);
  });

  it("switching type swaps the composer in place and keeps the picked Creator", async () => {
    openView(OF.id, /OF mass message/);
    await waitFor(() => expect(postAs()).toHaveValue(OF.id));
    expect(within(view()).queryByRole("note")).toBeNull();
    pickType("Priority mass message");
    expect(within(view()).getByRole("note")).toHaveTextContent(/priority inboxes/);
    expect(typeBox()).toHaveTextContent("Priority mass message");
    await waitFor(() => expect(within(view()).getByRole("button", { name: "Save Draft" })).toBeEnabled());
    expect(postAs()).toHaveValue(OF.id);
    pickType("OF mass message");
    expect(within(view()).queryByRole("note")).toBeNull();
    expect(postAs()).toHaveValue(OF.id);
  });

  it.each([
    ["OF mass", /OF mass message/, "Priority mass message"],
    ["Priority", /Priority mass message/, "OF mass message"],
  ] as const)("a touched %s draft asks first: No keeps it, Yes swaps with an empty draft", async (_n, card, to) => {
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    openView(OF.id, card);
    const online = () => within(view()).queryByRole("checkbox", { name: "Online fans" });
    if (online()) fireEvent.click(online()!);
    fireEvent.change(within(view()).getByPlaceholderText("Enter your message..."), { target: { value: "hey" } });
    fireEvent.change(within(view()).getByPlaceholderText("0.00"), { target: { value: "9" } });
    pickType(to);
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    expect(typeBox()).not.toHaveTextContent(to);
    expect(within(view()).getByPlaceholderText("Enter your message...")).toHaveValue("hey");
    ask.mockReturnValue(true);
    pickType(to);
    await waitFor(() => expect(typeBox()).toHaveTextContent(to));
    expect(within(view()).getByPlaceholderText("Enter your message...")).toHaveValue("");
    expect(within(view()).getByPlaceholderText("0.00")).toHaveValue("");
    if (to === "Priority mass message") {
      expect(online()).toBeNull();
      pickType("OF mass message");
      expect(online()).not.toBeChecked();
    }
  });

  it("an untouched draft switches without asking", () => {
    const ask = vi.spyOn(window, "confirm");
    openView(OF.id, /OF mass message/);
    pickType("Priority mass message");
    expect(typeBox()).toHaveTextContent("Priority mass message");
    expect(ask).not.toHaveBeenCalled();
  });

  it.each([/OF mass message/, /Priority mass message/])("Back from a popup-opened %s view reopens Create message", async (card) => {
    const onClose = openView(OF.id, card);
    fireEvent.click(within(view()).getByRole("button", { name: "Back" }));
    expect(await screen.findByRole("dialog", { name: "Create message" })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "New message" })).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("× closes the view and the opener, no popup", () => {
    const onClose = openView(OF.id, /OF mass message/);
    fireEvent.click(within(view()).getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("CreateMessage quick entries", () => {
  const queued = () => vi.mocked(relay.post).mock.calls.filter((c) => c[0] === "/api/of/v2/messages/queue");
  const onlineIdsFor = () => vi.mocked(relay.get).mock.calls
    .filter((c) => c[0] === "/api/of/v2/subscribers/online-ids")
    .map((c) => (c[1] as { accountId: string }).accountId);
  const quick = (name: string) => {
    renderWithProviders(<Host accountId={OF.id} onClose={vi.fn()} />, rosterClient());
    fireEvent.click(within(screen.getByRole("region", { name: "Quick entries" })).getByRole("button", { name: new RegExp(name) }));
  };
  async function publish(text: string) {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.change(within(view()).getByPlaceholderText("Enter your message..."), { target: { value: text } });
    const btn = within(view()).getByRole("button", { name: "Publish" });
    await waitFor(() => expect(btn).toBeEnabled());
    fireEvent.click(btn);
    await waitFor(() => expect(queued().length).toBeGreaterThan(0));
  }

  it("Mass all creators opens OF mass with all models on, no Next, and fans out to every OF Creator", async () => {
    vi.mocked(relay.post).mockClear();
    quick("Mass all creators");
    expect(screen.queryByRole("dialog", { name: "Create message" })).toBeNull();
    expect(typeBox()).toHaveTextContent("OF mass message");
    expect(within(view()).getByRole("checkbox", { name: /Broadcast from ALL models/ })).toBeChecked();
    await publish("hello all");
    await waitFor(() => expect(queued().map((c) => (c[2] as { accountId: string }).accountId).sort()).toEqual([OF.id, OF2.id]));
    expect(queued()[0][1]).not.toHaveProperty("online_only");
  });

  it("Online fans opens OF mass for the Creator with Online fans on, one online-ids request, online_only sent", async () => {
    vi.mocked(relay.post).mockClear();
    vi.mocked(relay.get).mockClear();
    quick("Online fans");
    expect(typeBox()).toHaveTextContent("OF mass message");
    expect(within(view()).getByRole("checkbox", { name: "Online fans" })).toBeChecked();
    expect(within(view()).getByRole("checkbox", { name: /Broadcast from ALL models/ })).not.toBeChecked();
    await waitFor(() => expect(onlineIdsFor()).toEqual([OF.id]));
    await publish("hi online");
    expect(queued()).toHaveLength(1);
    expect(queued()[0][1]).toMatchObject({ online_only: true });
    expect(queued()[0][2]).toMatchObject({ accountId: OF.id });
  });

  it("Priority creator mass opens the priority view for the Creator", async () => {
    quick("Priority creator mass");
    expect(typeBox()).toHaveTextContent("Priority mass message");
    await waitFor(() => expect(postAs()).toHaveValue(OF.id));
  });

  it("Priority all creators opens the priority view with all models on and fans out one run per OF Creator", async () => {
    vi.mocked(relay.post).mockClear();
    const get = vi.mocked(relay.get);
    const prev = get.getMockImplementation();
    onTestFinished(() => { get.mockImplementation(prev!); });
    get.mockImplementation(async (path: string) => path.startsWith("/api/of/v2/lists")
      ? { list: [{ id: "fans", name: "Fans", usersCount: 10 }, { id: "following", name: "Following", usersCount: 5 }], hasMore: false }
      : path.startsWith("/admin/priority-mass/runs") ? { runs: [], max_recipients: 5000, hourly_rate: 300 } : {});
    quick("Priority all creators");
    expect(screen.queryByRole("dialog", { name: "Create message" })).toBeNull();
    expect(typeBox()).toHaveTextContent("Priority mass message");
    expect(within(view()).getByRole("checkbox", { name: /Broadcast from ALL models/ })).toBeChecked();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    fireEvent.change(within(view()).getByPlaceholderText("Enter your message..."), { target: { value: "hi all" } });
    fireEvent.click(within(view()).getByRole("button", { name: "Publish" }));
    const runs = () => vi.mocked(relay.post).mock.calls.filter((c) => c[0] === "/admin/priority-mass/runs");
    await waitFor(() => expect(runs().map((c) => (c[2] as { cellAccountId: string }).cellAccountId)).toEqual([OF.id, OF2.id]));
    expect(runs()[0][1]).toMatchObject({ account_id: OF.id, text: "hi all", price: 0, media_files: [] });
  });
});
