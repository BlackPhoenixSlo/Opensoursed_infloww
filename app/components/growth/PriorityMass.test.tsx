import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), put: vi.fn() } };
});
vi.mock("@/components/compose/AccountPicker", () => ({ AccountPicker: () => null }));
vi.mock("@/hooks/useAccounts", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/hooks/useAccounts")>()),
  useUngroupedPlatformAccounts: () => ROSTER,
}));
vi.mock("@/components/compose/MediaTray", () => ({ MediaTray: () => null }));
vi.mock("@/components/chat/VaultPicker", () => ({ VaultPicker: () => null }));
vi.mock("@/lib/sensitiveWords", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sensitiveWords")>()),
  useSensitiveHits: () => [],
}));

import { useAllModelsInclude } from "@/hooks/useAllModelsInclude";
import { relay, RelayError } from "@/lib/relay";
import { PriorityMassComposer } from "./PriorityMass";

const ACCOUNT = "111";
const ROSTER = vi.hoisted(() => ["c1", "c2"].map((id) => ({ id, nickname: id.toUpperCase(), color: "#fff", is_active: true, has_session: true })));
const VIP = { id: 501, name: "VIP", type: "custom", usersCount: 3 };
const MASSDM = { id: 502, name: "MASSDMEXCLUDE", type: "custom", usersCount: 2 };

let lists: Promise<unknown>;

beforeEach(() => {
  lists = Promise.resolve({ list: [VIP, MASSDM], hasMore: false });
  (relay.get as Mock).mockImplementation((path: string) => {
    if (path.startsWith("/api/of/v2/lists")) return lists;
    if (path.startsWith("/admin/mass-composer-settings")) {
      return Promise.resolve({ account_id: ACCOUNT, kind: "priority", settings: null, updated_at: null });
    }
    return Promise.reject(new Error(`unexpected GET ${path}`));
  });
  (relay.post as Mock).mockResolvedValue({ id: 1 });
  (relay.put as Mock).mockResolvedValue({ account_id: ACCOUNT, kind: "priority", settings: {}, updated_at: "2026-12-19T12:00:00" });
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function mount() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={qc}>
      <PriorityMassComposer onClose={() => {}} initialAccountId={ACCOUNT} />
    </QueryClientProvider>,
  );
  fireEvent.change(screen.getByLabelText("Message"), { target: { value: "hey {name}" } });
}

const box = (name: string, side: 0 | 1) =>
  screen.getAllByRole("checkbox", { name: new RegExp(`^${name}`) })[side] as HTMLInputElement;
const send = () => screen.getByRole("button", { name: "Publish" });

async function sentBody(): Promise<Record<string, unknown>> {
  await waitFor(() => expect(send()).toBeEnabled());
  fireEvent.click(send());
  await waitFor(() => expect(relay.post).toHaveBeenCalledTimes(1));
  return (relay.post as Mock).mock.calls[0][1];
}

describe("PriorityMassComposer MASSDMEXCLUDE seed", () => {
  it("pre-ticks the OF list named MASSDMEXCLUDE in Exclude and sends its id", async () => {
    mount();
    await waitFor(() => expect(box("MASSDMEXCLUDE", 1)).toBeChecked());
    expect(box("MASSDMEXCLUDE", 0)).not.toBeChecked();
    const body = await sentBody();
    expect(body.excluded_user_lists).toEqual(["502"]);
    expect(body.user_lists).toEqual(["fans", "following"]);
  });

  it("no such list: seeded, nothing excluded", async () => {
    lists = Promise.resolve({ list: [VIP], hasMore: false });
    mount();
    await waitFor(() => expect(box("VIP", 1)).toBeInTheDocument());
    expect(box("VIP", 1)).not.toBeChecked();
    const body = await sentBody();
    expect(body.excluded_user_lists).toEqual([]);
  });

  it("Send is disabled while the lists fetch", async () => {
    let land!: (v: unknown) => void;
    lists = new Promise((r) => { land = r; });
    mount();
    expect(send()).toBeDisabled();
    expect(send()).toHaveAttribute("title", "Loading the Creator's lists…");
    fireEvent.click(send());
    expect(relay.post).not.toHaveBeenCalled();
    land({ list: [VIP, MASSDM], hasMore: false });
    await waitFor(() => expect(send()).toBeEnabled());
    expect(box("MASSDMEXCLUDE", 1)).toBeChecked();
  });

  it("lists read fails: Send stays disabled and says so", async () => {
    lists = Promise.reject(new Error("OF 502"));
    mount();
    await waitFor(() => expect(send()).toHaveAttribute("title", "Couldn't load the Creator's lists — reopen to retry"));
    expect(send()).toBeDisabled();
    fireEvent.click(send());
    expect(relay.post).not.toHaveBeenCalled();
  });

  it("an untick sticks: the body goes without it", async () => {
    mount();
    await waitFor(() => expect(box("MASSDMEXCLUDE", 1)).toBeChecked());
    fireEvent.click(box("MASSDMEXCLUDE", 1));
    expect(box("MASSDMEXCLUDE", 1)).not.toBeChecked();
    const body = await sentBody();
    expect(body.excluded_user_lists).toEqual([]);
  });
});

describe("PriorityMassComposer — Publish errors", () => {
  it("a refused Publish shows its reason in the header beside Publish", async () => {
    mount();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "" } });
    await waitFor(() => expect(send()).toBeEnabled());
    fireEvent.click(send());
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent("Add a text or media.");
    expect(alert.closest("header")).toContainElement(send());
    expect(relay.post).not.toHaveBeenCalled();
  });
});

describe("PriorityMassComposer — once touched, Escape stays off until it closes (a reverted edit too); × closes, Back asks first", () => {
  const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  it("a custom exclusion ticked before the seeding lands stays an edit after it", async () => {
    let land!: (v: unknown) => void;
    lists = new Promise((r) => { land = r; });
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    qc.setQueryData(["fan-lists", ACCOUNT], [VIP, MASSDM], { updatedAt: 0 });
    const onClose = vi.fn();
    render(
      <QueryClientProvider client={qc}>
        <PriorityMassComposer onClose={onClose} initialAccountId={ACCOUNT} />
      </QueryClientProvider>,
    );
    fireEvent.click(box("VIP", 1));
    expect(box("MASSDMEXCLUDE", 1)).not.toBeChecked();
    land({ list: [VIP, MASSDM], hasMore: false });
    await waitFor(() => expect(box("MASSDMEXCLUDE", 1)).toBeChecked());
    expect(box("VIP", 1)).toBeChecked();
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
  it.each([["×", "Close", 0], ["Back", "Back", 1]] as const)(
    "typed then cleared: Escape still does nothing (declared), %s closes after %i confirm(s)", async (_n, button, asks) => {
      const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
      const onClose = vi.fn();
      const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
      render(
        <QueryClientProvider client={qc}>
          <PriorityMassComposer onClose={onClose} initialAccountId={ACCOUNT} />
        </QueryClientProvider>,
      );
      await waitFor(() => expect(box("MASSDMEXCLUDE", 1)).toBeChecked());
      fireEvent.change(screen.getByLabelText("Message"), { target: { value: "hey" } });
      fireEvent.change(screen.getByLabelText("Message"), { target: { value: "" } });
      escape();
      expect(onClose).not.toHaveBeenCalled();
      fireEvent.click(screen.getByRole("button", { name: button }));
      await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
      expect(ask).toHaveBeenCalledTimes(asks);
      ask.mockRestore();
    });
});

describe("PriorityMassComposer — Escape never drops a typed draft", () => {
  function open(onClose: () => void) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PriorityMassComposer onClose={onClose} initialAccountId={ACCOUNT} />
      </QueryClientProvider>,
    );
  }
  const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  it("clean: Escape closes", () => {
    const onClose = vi.fn();
    open(onClose);
    escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  it("dirty: Escape does nothing", () => {
    const onClose = vi.fn();
    open(onClose);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "hey" } });
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
  it("seeded (MASSDMEXCLUDE pre-ticked) and untouched: Escape still closes", async () => {
    const onClose = vi.fn();
    open(onClose);
    await waitFor(() => expect(box("MASSDMEXCLUDE", 1)).toBeChecked());
    escape();
    expect(onClose).toHaveBeenCalledTimes(1);
  });
  it.each([
    ["an Include list", () => fireEvent.click(box("VIP", 0))],
    ["the seeded exclude unticked", () => fireEvent.click(box("MASSDMEXCLUDE", 1))],
  ])("only %s changed: Escape does nothing", async (_n, act) => {
    const onClose = vi.fn();
    open(onClose);
    await waitFor(() => expect(box("MASSDMEXCLUDE", 1)).toBeChecked());
    act();
    escape();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("PriorityMassComposer — priority banner above Send to", () => {
  it("runs API unreachable: shows the fallback cap and pace", async () => {
    mount();
    const note = screen.getByRole("note");
    expect(note).toHaveTextContent("maximum of 34,560 fans");
    expect(note).toHaveTextContent("Up to 1,440 messages an hour");
    expect(note.compareDocumentPosition(screen.getByRole("button", { name: "Send to" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("reads max_recipients / hourly_rate from the runs API", async () => {
    (relay.get as Mock).mockImplementation((path: string) =>
      path.startsWith("/api/of/v2/lists") ? lists
        : path.startsWith("/admin/priority-mass/runs") ? Promise.resolve({ runs: [], max_recipients: 4000, hourly_rate: 250 })
          : Promise.reject(new Error(`unexpected GET ${path}`)));
    mount();
    await waitFor(() => expect(screen.getByRole("note")).toHaveTextContent("maximum of 4,000 fans"));
    expect(screen.getByRole("note")).toHaveTextContent("Up to 250 messages an hour");
  });
});

describe("PriorityMassComposer — Message card", () => {
  it("shares the Message card: Collection1, First message, price and PPV count; no Tag other Creator(s)", () => {
    mount();
    expect(screen.getByText("Collection1", { selector: "h4" })).toBeInTheDocument();
    expect(screen.getByText("First message")).toBeInTheDocument();
    expect(screen.getByPlaceholderText("Enter your message...")).toHaveValue("hey {name}");
    expect(screen.getByLabelText("Message price:")).toHaveAttribute("placeholder", "0.00");
    expect(screen.getByText("0 of 0 selected as PPV")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Tag creator" })).toBeNull();
    expect(screen.getByPlaceholderText("Enter your message...")).toHaveAttribute("maxlength", "2000");
  });
});

describe("PriorityMassComposer — all Creators fan-out", () => {
  const ROUTE = "/admin/priority-mass/runs";
  const sys = (fans: number, following: number) => [
    { id: "fans", name: "Fans", type: "build-in", usersCount: fans },
    { id: "following", name: "Following", type: "build-in", usersCount: following },
  ];
  let listsFor: Record<string, (path: string) => Promise<unknown>>;
  let runsFor: Record<string, unknown[]>;
  let postFails: Set<string>;
  let postError: (aid: string) => Error;
  let ask: Mock;
  let postsAtConfirm: number[];
  const posts = () => (relay.post as Mock).mock.calls.filter((c) => c[0] === ROUTE);
  const postedTo = () => posts().map((c) => (c[2] as { cellAccountId: string }).cellAccountId);

  beforeEach(() => {
    listsFor = {
      c1: () => Promise.resolve({ list: [...sys(1200, 100), { ...MASSDM, id: 601 }], hasMore: false }),
      c2: () => Promise.resolve({ list: [...sys(4900, 900), { ...MASSDM, id: 602 }], hasMore: false }),
    };
    runsFor = { c1: [], c2: [] };
    postFails = new Set();
    postError = () => new RelayError(422, null, "OF refused");
    postsAtConfirm = [];
    (relay.get as Mock).mockImplementation((path: string, opts?: { accountId?: string }) => {
      const runsOf = path.startsWith(`${ROUTE}?account_id=`) ? path.split("=")[1] : null;
      if (runsOf && runsFor[runsOf]) return Promise.resolve({ runs: runsFor[runsOf], max_recipients: 5000, hourly_rate: 300 });
      return path.startsWith("/api/of/v2/lists") && opts?.accountId && listsFor[opts.accountId] ? listsFor[opts.accountId](path)
        : Promise.reject(new Error(`unexpected GET ${path}`));
    });
    (relay.post as Mock).mockImplementation((_p: string, _b: unknown, o: { cellAccountId: string }) =>
      postFails.has(o.cellAccountId) ? Promise.reject(postError(o.cellAccountId)) : Promise.resolve({ id: 1 }));
    ask = vi.fn(() => { postsAtConfirm.push(posts().length); return true; });
    vi.spyOn(window, "confirm").mockImplementation(ask);
  });
  afterEach(() => vi.restoreAllMocks());

  function mountAll(onClose = vi.fn()) {
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={qc}>
        <PriorityMassComposer onClose={onClose} initialAccountId={ACCOUNT} preset={{ allModels: true }} />
      </QueryClientProvider>,
    );
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: " hey {name} " } });
    return onClose;
  }
  const body = (aid: string, exclude: string[]) => ({
    account_id: aid, text: "hey {name}", media_files: [], previews: [], price: 0, locked_text: false,
    user_lists: ["fans", "following"], excluded_user_lists: exclude,
  });

  it("opens with the switch on, text only: one confirm with the total, then one POST per Creator with its own exclude", async () => {
    const onClose = mountAll();
    expect(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ })).toBeChecked();
    expect(screen.queryByLabelText("Message price:")).toBeNull();
    const publish = send();
    fireEvent.click(publish);
    fireEvent.click(publish);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(ask).toHaveBeenCalledTimes(1);
    expect(ask).toHaveBeenCalledWith("Send a priority message from 2 Creators to about 6,300 fans?");
    expect(postsAtConfirm).toEqual([0]);
    expect(posts()).toEqual([
      [ROUTE, body("c1", ["601"]), { cellAccountId: "c1" }],
      [ROUTE, body("c2", ["602"]), { cellAccountId: "c2" }],
    ]);
  });

  it("cancel at the confirm: zero POSTs", async () => {
    ask.mockReturnValue(false);
    mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(ask).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(posts()).toEqual([]);
  });

  it("a Creator whose lists fail is a failed result with no POST; the retry POSTs only it", async () => {
    listsFor.c2 = () => Promise.reject(new Error("OF 502"));
    const onClose = mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(screen.getByText(/Fan-out results — 1\/2 succeeded/)).toBeInTheDocument());
    expect(ask).toHaveBeenCalledWith("Send a priority message from 1 Creator to about 1,300 fans?");
    expect(postedTo()).toEqual(["c1"]);
    expect(screen.getByText(/Couldn't load the Creator's lists/)).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    listsFor.c2 = () => Promise.resolve({ list: [...sys(4900, 900), { ...MASSDM, id: 602 }], hasMore: false });
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(ask).toHaveBeenLastCalledWith("Send a priority message from 1 Creator to about 5,000 fans?");
    expect(posts()).toEqual([
      [ROUTE, body("c1", ["601"]), { cellAccountId: "c1" }],
      [ROUTE, body("c2", ["602"]), { cellAccountId: "c2" }],
    ]);
  });

  it("retry after a mixed run POSTs only the failed Creator; content stays locked", async () => {
    postFails.add("c2");
    const onClose = mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(screen.getByText(/Fan-out results — 1\/2 succeeded/)).toBeInTheDocument());
    expect(postedTo()).toEqual(["c1", "c2"]);
    expect(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "changed" } });
    postFails.clear();
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(postedTo()).toEqual(["c1", "c2", "c2"]);
    expect(posts()[2][1]).toEqual(body("c2", ["602"]));
  });

  it("while the lists load: Publish says Starting…, close and the switch are refused; then one confirm", async () => {
    let land!: () => void;
    const c1 = listsFor.c1;
    listsFor.c1 = (path) => new Promise((r) => { land = () => r(c1(path)); });
    const onClose = mountAll();
    fireEvent.click(send());
    const starting = await screen.findByRole("button", { name: "Starting…" });
    expect(starting).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    expect(screen.getByRole("checkbox", { name: /Broadcast from ALL models/ })).toBeDisabled();
    expect(onClose).not.toHaveBeenCalled();
    expect(ask).not.toHaveBeenCalled();
    land();
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(ask).toHaveBeenCalledTimes(1);
    expect(postedTo()).toEqual(["c1", "c2"]);
  });

  it("no Creator's lists load: no confirm, every Creator failed, zero POSTs", async () => {
    listsFor.c1 = () => Promise.reject(new Error("OF 502"));
    listsFor.c2 = () => Promise.reject(new Error("OF 502"));
    mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(screen.getByText(/Fan-out results — 0\/2 succeeded/)).toBeInTheDocument());
    expect(ask).not.toHaveBeenCalled();
    expect(posts()).toEqual([]);
  });

  it("a later lists page failing fails that Creator, no POST without its whole lists", async () => {
    listsFor.c2 = (path) => path.includes("offset")
      ? Promise.reject(new Error("OF 502"))
      : Promise.resolve({ list: sys(4900, 900), hasMore: true });
    mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(screen.getByText(/Fan-out results — 1\/2 succeeded/)).toBeInTheDocument());
    expect(postedTo()).toEqual(["c1"]);
    expect(screen.getByText(/c2 — Couldn't load the Creator's lists/)).toBeInTheDocument();
  });

  it("a system list without a count fails that Creator before the confirm", async () => {
    listsFor.c2 = () => Promise.resolve({ list: [{ id: "fans", name: "Fans", usersCount: 4900 }, { ...MASSDM, id: 602 }], hasMore: false });
    mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(screen.getByText(/Fan-out results — 1\/2 succeeded/)).toBeInTheDocument());
    expect(ask).toHaveBeenCalledWith("Send a priority message from 1 Creator to about 1,300 fans?");
    expect(postedTo()).toEqual(["c1"]);
    expect(screen.getByText(/c2 — List counts unavailable/)).toBeInTheDocument();
  });

  it("a chip toggled while storage writes fail is what Publish sends to", async () => {
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("quota"); });
    const onClose = mountAll();
    fireEvent.click(screen.getByRole("button", { name: /C2/ }));
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(ask).toHaveBeenCalledWith("Send a priority message from 1 Creator to about 1,300 fans?");
    expect(postedTo()).toEqual(["c1"]);
    const pick = renderHook(() => useAllModelsInclude());
    act(() => pick.result.current.includeAll());
  });

  it("a retry checks the lost answers before the confirm: a Creator found sent is left out of the total and not POSTed", async () => {
    postFails.add("c1").add("c2");
    postError = (aid) => aid === "c1" ? new TypeError("Failed to fetch") : new RelayError(422, null, "OF refused");
    const onClose = mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(screen.getByText(/Fan-out results — 0\/2 succeeded/)).toBeInTheDocument());
    postFails.clear();
    runsFor.c1 = [{ id: 9, text: "hey {name}", created_at: new Date().toISOString() }];
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(ask).toHaveBeenLastCalledWith("Send a priority message from 1 Creator to about 5,000 fans?");
    expect(postedTo()).toEqual(["c1", "c2", "c2"]);
  });

  it.each([
    ["the run is there: marked sent, no second POST", true, ["c1", "c2"]],
    ["no run: POSTed again", false, ["c1", "c2", "c2"]],
  ])("a lost answer (network error) is checked against the runs before a retry: %s", async (_n, landed, want) => {
    postFails.add("c2");
    postError = () => new TypeError("Failed to fetch");
    const onClose = mountAll();
    fireEvent.click(send());
    await waitFor(() => expect(screen.getByText(/Fan-out results — 1\/2 succeeded/)).toBeInTheDocument());
    postFails.clear();
    runsFor.c2 = landed ? [{ id: 9, text: "hey {name}", created_at: new Date().toISOString() }] : [];
    fireEvent.click(send());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(relay.get).toHaveBeenCalledWith(`${ROUTE}?account_id=c2`);
    expect(postedTo()).toEqual(want);
  });
});

describe("PriorityMassComposer — Save per-model settings", () => {
  it("Save PUTs priority settings and keeps the modal open", async () => {
    mount();
    const saveBtn = screen.getByRole("button", { name: "Save Draft" });
    await waitFor(() => expect(saveBtn).toBeEnabled());
    fireEvent.click(box("VIP", 0));
    fireEvent.click(saveBtn);
    await waitFor(() => expect(relay.put).toHaveBeenCalledTimes(1));
    expect((relay.put as Mock).mock.calls[0][0]).toBe(`/admin/mass-composer-settings?account_id=${ACCOUNT}`);
    expect((relay.put as Mock).mock.calls[0][1]).toEqual({
      kind: "priority",
      settings: { includes: ["fans", "following", "501"], excludes: ["502"] },
    });
    expect(relay.post).not.toHaveBeenCalled();
  });

  it("loads saved priority settings on open instead of default MASSDMEXCLUDE and drops stale IDs", async () => {
    (relay.get as Mock).mockImplementation((path: string) => {
      if (path.startsWith("/api/of/v2/lists")) return lists;
      if (path.startsWith("/admin/mass-composer-settings")) {
        return Promise.resolve({
          account_id: ACCOUNT,
          kind: "priority",
          settings: { includes: ["501", "999-deleted"], excludes: ["fans", "888-deleted"] },
          updated_at: "2026-12-19T12:00:00",
        });
      }
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    mount();
    await waitFor(() => expect(box("VIP", 0)).toBeChecked());
    expect(box("MASSDMEXCLUDE", 1)).not.toBeChecked();
    expect(box("All fans", 1)).toBeChecked();
    const body = await sentBody();
    expect(body.user_lists).toEqual(["501"]);
    expect(body.excluded_user_lists).toEqual(["fans"]);
  });

  it("settings GET failure blocks Publish and Save Draft and shows an error instead of falling back", async () => {
    (relay.get as Mock).mockImplementation((path: string) => {
      if (path.startsWith("/api/of/v2/lists")) return lists;
      if (path.startsWith("/admin/mass-composer-settings")) return Promise.reject(new Error("500"));
      return Promise.reject(new Error(`unexpected GET ${path}`));
    });
    mount();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Couldn't load the Creator's saved settings"));
    expect(send()).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save Draft" })).toBeDisabled();
    expect(box("MASSDMEXCLUDE", 1)).not.toBeChecked();
  });

  it("does not show LISTS_LOADING on Publish while saving a seeded form", async () => {
    let resolveSave!: (v: unknown) => void;
    (relay.put as Mock).mockImplementationOnce(() => new Promise((r) => { resolveSave = r; }));
    mount();
    const saveBtn = screen.getByRole("button", { name: "Save Draft" });
    await waitFor(() => expect(saveBtn).toBeEnabled());
    fireEvent.click(saveBtn);
    await waitFor(() => expect(send()).toBeDisabled());
    expect(send().getAttribute("title")).toBeNull();
    resolveSave({ account_id: ACCOUNT, kind: "priority", settings: {}, updated_at: "2026-12-19T12:00:00" });
    await waitFor(() => expect(send()).toBeEnabled());
  });
});
