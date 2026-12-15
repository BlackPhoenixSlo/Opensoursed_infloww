import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

let search = new URLSearchParams();
const push = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push, replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => "/training",
  useSearchParams: () => search,
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn(), delete: vi.fn() } };
});

import TrainingPage from "@/components/training/TrainingPage";
import { relay, RelayError } from "@/lib/relay";
import type { Catalog, Msg, Session, SessionRow } from "@/lib/training";
import { renderWithProviders } from "@/test-utils";
import { DEBOUNCE_MS } from "./trainingChatState";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;

const catalog = (role = "trainer"): Catalog => ({
  me: { role, name: "Tess" },
  persona: { name: "Mia", bio: "Practice creator" },
  fan_types: [{ id: "whale", label: "Whale", blurb: "Big spender" }, { id: "cheap", label: "Cheapskate", blurb: "" }],
  scenarios: [{ id: "cold", label: "Cold open", blurb: "First chat" }],
  situations: [
    { id: "big_spender", group: "Start here", label: "A fan ready to spend", line: "He wants more.",
      options: [{ scenario: "cold", fan_type: "whale", label: "A fan ready to spend", real: false }] },
    { id: "haggler", group: "Tricky", label: "He wants it cheaper", line: "Every price is too much.",
      options: [{ scenario: "rf_h1", fan_type: "rf_fan_h1", label: "Says your prices are too high", real: true },
        { scenario: "rf_h2", fan_type: "rf_fan_h2", label: "Begs for free", real: true }] },
  ],
  sliders: [
    { id: "price_sensitivity", label: "Price sensitivity", min: 1, max: 5, default: 3 },
    { id: "pushiness", label: "Pushiness", min: 1, max: 5, default: 2 },
    { id: "suspicion", label: "Suspicion", min: 1, max: 5, default: 1 },
  ],
  scripts: [{ id: "warmup", blocks: [{ n: 1, wait: 0, say: [{ text: "hey you" }],
    card: { caption: "just for you", price_cents: 2000, media: ["v1"], content_note: "" } }] }],
  vault: [{ id: "v1", kind: "photo", label: "Set 1", note: "", thumb: "/training/v1.svg" },
    { id: "v2", kind: "photo", label: "Set 2", note: "", thumb: "/training/v2.svg" }],
});
const rows: SessionRow[] = [{ id: 7, trainee: "Tom", scenario: "cold", fan_type: "whale", status: "scored", score_total: 71, created_at: "2026-11-20T10:00:00Z" }];
const msg = (p: Partial<Msg>): Msg => ({
  id: 1, side: "fan", text: "", media: [], price_cents: 0, ppv_status: null, block: null, created_at: "2026-11-20T10:00:00Z", ...p,
});
const session = (p: Partial<Session> = {}): Session => ({
  id: 7, trainee: "Tom", scenario: "cold", fan_type: "whale", difficulty: {}, status: "active", writer: "template",
  fan_name: "Jake", fan_pending: false, next_visible_at: null, score: null,
  messages: [msg({ id: 1, text: "hey gorgeous" }), msg({ id: 2, side: "trainee", text: "pics?", media: ["v1"], price_cents: 1500, ppv_status: "ignored" })],
  ...p,
});

const team = {
  me: "owner:o1",
  people: [
    { key: "owner:o1", name: "Tess", role: "owner", supervisor_key: null },
    { key: "chatter:c1", name: "Tom", role: "trainee", supervisor_key: null },
  ],
};
const report = [
  { key: "chatter:c1", name: "Tom", role: "trainee", supervisor: null, supervisor_key: null, chats: 6, scored: 5,
    average_last_five: 72, best: 88, ready_for_live: false, top_mistake: "Too early", last_active: "2026-11-20T10:00:00Z" },
];
let assignments: Record<string, unknown>[] = [];
const chatterPage = {
  key: "chatter:c1", name: "Tom", chats: 6, scored: 5, average_last_five: 72, best: 88,
  skills: { rapport: { label: "Builds rapport", opportunities: 10, met: 7 } },
  repeat_mistakes: [{ mistake: "Too early", times: 3, chats: 2, last_session: 7 }],
  ready_checks: { five_scored_chats: true, average_70_last_five: true, two_real_fans_passed: false, no_selling_mistakes_last_three: false },
  ready_for_live: false, last_active: "2026-11-20T10:00:00Z",
  recent: [{ id: 7, scenario: "cold", scenario_label: "Cold open", score: 71, at: "2026-11-20T10:00:00Z" }],
};
let notes: { id: number; message_id: number | null; text: string; author: string; mine: boolean; created_at: string }[] = [];

let current: Session;
beforeEach(() => {
  search = new URLSearchParams();
  current = session();
  notes = [];
  assignments = [];
  get.mockImplementation((path: string) => {
    if (path.endsWith("/catalog")) return Promise.resolve(catalog());
    if (path.includes("/sessions?") || path.endsWith("/sessions")) return Promise.resolve({ sessions: rows });
    if (path.endsWith("/team")) return Promise.resolve(team);
    if (path.endsWith("/team/report")) return Promise.resolve({ rows: report });
    if (path.includes("/assignments")) return Promise.resolve({ assignments });
    if (path.includes("/chatters/")) return Promise.resolve(chatterPage);
    if (path.endsWith("/notes")) return Promise.resolve({ notes });
    return Promise.resolve(current);
  });
  post.mockImplementation((path: string, body?: { text?: string }) => {
    if (path.endsWith("/messages")) return Promise.resolve({ message: msg({ id: 99, side: "trainee", text: body?.text ?? "" }) });
    if (path.endsWith("/sessions")) return Promise.resolve(session({ id: 8, messages: [] }));
    return Promise.resolve({});
  });
});
afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.clearAllMocks();
});

describe("Training home", () => {
  it("starts a session with the catalog defaults and opens it", async () => {
    renderWithProviders(<TrainingPage />);
    const fanType = await screen.findByRole("radiogroup", { name: "Fan Type" });
    fireEvent.click(within(fanType).getByRole("radio", { name: /Cheapskate/ }));
    fireEvent.click(screen.getByRole("radio", { name: "Pushiness 4" }));
    expect(screen.getByRole("radio", { name: "Pushiness 4" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("button", { name: "Start Chat" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/training?session=8"));
    expect(post).toHaveBeenCalledWith("/admin/training/sessions", {
      scenario: "cold", fan_type: "cheap", difficulty: { price_sensitivity: 3, pushiness: 4, suspicion: 1 },
    });
  });

  it.each([["trainer", true], ["trainee", false]])("as %s the trainee name shows: %s", async (role, shows) => {
    if (role === "trainer") search = new URLSearchParams("tab=team");
    get.mockImplementation((path: string) =>
      Promise.resolve(path.endsWith("/catalog") ? catalog(role) : { sessions: rows }));
    renderWithProviders(<TrainingPage />);
    const link = await screen.findByRole("link", { name: /Cold open/ });
    expect(link).toHaveAttribute("href", "/training?session=7");
    expect(link.textContent?.includes(`${rows[0].trainee} · `)).toBe(shows);
    expect(within(link).getByLabelText("Score 71")).toHaveTextContent("71");
  });
});

describe("Training demo (catalog.demo on)", () => {
  const demoCatalog = (): Catalog => ({ ...catalog(), demo: { on: true, msg_cap: 8 } });
  const serve = () => get.mockImplementation((path: string) => {
    if (path.endsWith("/catalog")) return Promise.resolve(demoCatalog());
    if (path.endsWith("/sessions")) return Promise.resolve({ sessions: rows });
    return Promise.resolve(current);
  });
  beforeEach(() => { serve(); });

  it("home says Demo only and that the fans are not the AI fans", async () => {
    renderWithProviders(<TrainingPage />);
    const note = await screen.findByRole("note", { name: "Demo only" });
    expect(note).toHaveTextContent("scripted demo replies, not the AI fans");
    expect(note).toHaveTextContent("stops after 8 messages");
  });

  it("the chat counts down the messages left, then locks the Composer", async () => {
    search = new URLSearchParams("session=7");
    renderWithProviders(<TrainingPage />);
    const strip = await screen.findByRole("note", { name: "Demo only" });
    await waitFor(() => expect(strip).toHaveTextContent("7 of 8 messages left"));
    expect(screen.getByLabelText("Scripted demo fan, not an AI fan")).toHaveTextContent("Demo fan");
    expect(screen.queryByText(/template writer/)).toBeNull();
    cleanup();
    current = session({ messages: Array.from({ length: 8 }, (_, i) => msg({ id: i + 1, side: "trainee", text: `hi ${i}` })) });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByText("Demo limit reached")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
    expect(screen.getByRole("note", { name: "Demo only" })).toHaveTextContent("0 of 8 messages left");
  });

  it("the report shows the score and locks the rest", async () => {
    search = new URLSearchParams("session=7");
    current = session({
      status: "scored",
      score: {
        total: 64,
        categories: {
          grammar: { score: 80, note: "" }, natural: { score: 70, note: "" }, authenticity: { score: 60, note: "" },
          sales: { score: 40, note: "pushed early" }, outcome: { score: 50, note: "" },
        },
        revenue_cents: 1500, fan_budget_cents: 6000,
        feedback: [{ message_id: 2, category: "sales", severity: "major", text: "Pushed too early" }],
        method: { language: "rules", sales: "fan_state" },
      },
    });
    renderWithProviders(<TrainingPage />);
    const report = await screen.findByRole("complementary", { name: "Score" });
    expect(within(report).getByLabelText("Total score")).toHaveTextContent("64");
    expect(within(report).getByRole("region", { name: "Full report locked" })).toBeInTheDocument();
    expect(within(report).queryByText(/budget \(/)).toBeNull();
    expect(within(report).queryByText("Pushed too early")).toBeNull();
  });
});

describe("Training chat", () => {
  beforeEach(() => { search = new URLSearchParams("session=7"); });

  it("renders the transcript and the trainee's PPV outcome", async () => {
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByText("hey gorgeous")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Practice chats" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Message" })).toHaveAttribute("placeholder", 'Press "/" + keyword to quickly search scripts');
    fireEvent.click(screen.getByRole("tab", { name: /Sales/ }));
    const ppvs = screen.getByRole("list", { name: "Your PPVs" });
    expect(within(ppvs).getByText("$15")).toBeInTheDocument();
    expect(within(ppvs).getByText("ignored")).toBeInTheDocument();
    expect(screen.getByText(/template writer/)).toBeInTheDocument();
  });

  it("Skip wait fires the pending fan turn first, then skip-wait", async () => {
    renderWithProviders(<TrainingPage />);
    const box = await screen.findByRole("textbox", { name: "Message" });
    fireEvent.change(box, { target: { value: "yo" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    const skip = screen.getByRole("button", { name: "Skip Wait" });
    await waitFor(() => expect(skip).toBeEnabled());
    fireEvent.click(skip);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/skip-wait"));
    const paths = post.mock.calls.map((c) => c[0]);
    expect(paths.indexOf("/admin/training/sessions/7/fan-turn")).toBeLessThan(paths.indexOf("/admin/training/sessions/7/skip-wait"));
  });

  it("shows the fan typing while his reply is pending", async () => {
    current = session({ fan_pending: true });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("status", { name: "Jake is typing…" })).toBeInTheDocument();
  });

  it("sends a script card as a pre-filled PPV", async () => {
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Scripts" }));
    fireEvent.click(await screen.findByRole("button", { name: /PPV \$20/ }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("textbox", { name: "Price in dollars" })).toHaveValue("20");
    fireEvent.click(within(dialog).getByRole("button", { name: "Send PPV $20" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/messages", {
      media: ["v1"], price_cents: 2000, text: "just for you", block: { script: "warmup", n: 1 },
    }));
  });

  it("'/' + keyword opens the matching scripts, as in Messages Pro", async () => {
    renderWithProviders(<TrainingPage />);
    const box = await screen.findByRole("textbox", { name: "Message" });
    fireEvent.change(box, { target: { value: "/warm" } });
    const pane = await screen.findByRole("complementary", { name: "Scripts" });
    expect(within(pane).getByRole("region", { name: "Script warmup" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();
    fireEvent.change(box, { target: { value: "/zzz" } });
    expect(await within(pane).findByText(/No scripts match/)).toBeInTheDocument();
  });

  it("End and Score shows the report; a finding jumps to its message", async () => {
    const scored = session({
      status: "scored",
      score: {
        total: 64,
        categories: {
          grammar: { score: 80, note: "clean" }, natural: { score: 70, note: "" }, authenticity: { score: 60, note: "" },
          sales: { score: 40, note: "pushed early" }, outcome: { score: 50, note: "" },
        },
        revenue_cents: 1500, fan_budget_cents: 6000,
        feedback: [{ message_id: 2, category: "sales", severity: "major", text: "Pushed too early" }],
        method: { language: "rules", sales: "fan_state" },
      },
    });
    post.mockImplementation((path: string) => Promise.resolve(path.endsWith("/end") ? scored : {}));
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "End and Score" }));
    const report = await screen.findByRole("complementary", { name: "Score" });
    expect(within(report).getByLabelText("Total score")).toHaveTextContent("64");
    expect(within(report).getByText(/budget/)).toHaveTextContent("$15 of the fan's $60 budget (25%)");
    expect(within(report).getByText(/Language: rule check · Sales: fan's hidden state/)).toBeInTheDocument();
    const finding = within(report).getByRole("button", { name: /Pushed too early/ });
    expect(finding).toHaveTextContent("pics?");
    fireEvent.click(finding);
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  });

  it("on a phone a scored chat shows the chat or the report, not both stacked", async () => {
    current = session({
      status: "scored",
      score: {
        total: 64,
        categories: {
          grammar: { score: 80, note: "" }, natural: { score: 70, note: "" }, authenticity: { score: 60, note: "" },
          sales: { score: 40, note: "pushed early" }, outcome: { score: 50, note: "" },
        },
        revenue_cents: 1500, fan_budget_cents: 6000,
        feedback: [{ message_id: 2, category: "sales", severity: "major", text: "Pushed too early" }],
        method: { language: "rules", sales: "fan_state" },
      },
    });
    renderWithProviders(<TrainingPage />);
    const report = await screen.findByRole("complementary", { name: "Score" });
    const transcript = screen.getByRole("region", { name: "Transcript" });
    const views = screen.getByRole("tablist", { name: "Show on phone" });
    expect(views).toHaveClass("lg:hidden");
    expect(within(views).getByRole("tab", { name: "Report" })).toHaveAttribute("aria-selected", "true");
    expect(transcript).toHaveClass("hidden", "lg:flex");
    expect(report).not.toHaveClass("hidden");
    fireEvent.click(within(views).getByRole("tab", { name: "Chat" }));
    expect(transcript).not.toHaveClass("hidden");
    expect(screen.getByRole("complementary", { name: "Score" })).toHaveClass("hidden", "lg:flex");
    fireEvent.click(within(views).getByRole("tab", { name: "Report" }));
    fireEvent.click(within(screen.getByRole("complementary", { name: "Score" })).getByRole("button", { name: /Pushed too early/ }));
    expect(transcript).not.toHaveClass("hidden");
  });

  it("two quick sends both settle: End and Score comes back", async () => {
    const land: (() => void)[] = [];
    const base = post.getMockImplementation()!;
    post.mockImplementation((path: string, body?: { text?: string }) => (path.endsWith("/messages")
      ? new Promise((r) => { const id = 90 + land.length; land.push(() => r({ message: msg({ id, side: "trainee", text: body?.text ?? "" }) })); })
      : base(path, body)));
    renderWithProviders(<TrainingPage />);
    const box = await screen.findByRole("textbox", { name: "Message" });
    for (const t of ["one", "two"]) {
      fireEvent.change(box, { target: { value: t } });
      fireEvent.keyDown(box, { key: "Enter" });
    }
    await waitFor(() => expect(land).toHaveLength(2));
    const end = screen.getByRole("button", { name: "End and Score" });
    expect(end).toBeDisabled();
    await act(async () => { land[0](); land[1](); });
    await waitFor(() => expect(end).toBeEnabled());
  });

  it("on a phone an active chat opens Insights, Scripts and '/' as a panel and closes back to the chat", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({
      matches: q === "(max-width: 1023px)", media: q, addEventListener: () => {}, removeEventListener: () => {},
    }));
    try {
      renderWithProviders(<TrainingPage />);
      await screen.findByText("hey gorgeous");
      const transcript = screen.getByRole("region", { name: "Transcript" });
      const shows = (name: string) => {
        expect(screen.getByRole("complementary", { name })).not.toHaveClass("hidden");
        expect(transcript).toHaveClass("hidden");
      };
      const close = () => {
        fireEvent.click(screen.getByRole("button", { name: "Close Fan insights" }));
        expect(transcript).not.toHaveClass("hidden");
      };
      fireEvent.click(screen.getByRole("button", { name: "Fan insights" }));
      shows("Fan insights");
      close();
      fireEvent.click(screen.getByRole("button", { name: "Scripts" }));
      shows("Scripts");
      close();
      fireEvent.change(screen.getByRole("textbox", { name: "Message" }), { target: { value: "/warm" } });
      shows("Scripts");
      const search = screen.getByRole("searchbox", { name: "Search scripts" });
      expect(search).toHaveValue("warm");
      fireEvent.change(search, { target: { value: "warm up" } });
      expect(screen.getByRole("searchbox", { name: "Search scripts" })).toHaveValue("warm up");
      close();
      expect(screen.getByRole("textbox", { name: "Message" })).toHaveValue("");
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("a failed fan turn shows an inline error with Retry; Skip Wait never swallows it", async () => {
    let fail = true;
    const base = post.getMockImplementation()!;
    post.mockImplementation((path: string, body?: unknown) => (path.endsWith("/fan-turn")
      ? (fail ? Promise.reject(new Error("The fan didn’t answer.")) : Promise.resolve({}))
      : base(path, body)));
    renderWithProviders(<TrainingPage />);
    fireEvent.change(await screen.findByRole("textbox", { name: "Message" }), { target: { value: "yo" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    const skip = screen.getByRole("button", { name: "Skip Wait" });
    await waitFor(() => expect(skip).toBeEnabled());
    fireEvent.click(skip);
    expect(await screen.findByText("The fan didn’t answer.")).toBeInTheDocument();
    expect(post).not.toHaveBeenCalledWith("/admin/training/sessions/7/skip-wait");
    expect(skip).toBeEnabled();
    fail = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry the fan's reply" }));
    await waitFor(() => expect(screen.queryByText("The fan didn’t answer.")).toBeNull());
    expect(post.mock.calls.filter((c) => String(c[0]).endsWith("/fan-turn"))).toHaveLength(2);
  });

  it("the PPV picker takes free or $3 to $200 and keeps its draft when a send is refused", async () => {
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Scripts" }));
    fireEvent.click(await screen.findByRole("button", { name: /PPV \$20/ }));
    const dialog = await screen.findByRole("dialog");
    const price = within(dialog).getByRole("textbox", { name: "Price in dollars" });
    fireEvent.change(price, { target: { value: "1" } });
    expect(within(dialog).getByRole("alert")).toHaveTextContent("$3 to $200");
    expect(within(dialog).getByRole("button", { name: /^Send/ })).toBeDisabled();
    const base = post.getMockImplementation()!;
    post.mockImplementation((path: string, body?: unknown) => (path.endsWith("/messages")
      ? Promise.reject(new RelayError(422, { detail: "media must be practice vault items" }, "media must be practice vault items"))
      : base(path, body)));
    fireEvent.change(price, { target: { value: "25" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Send PPV $25" }));
    expect(await within(dialog).findByText("media must be practice vault items")).toBeInTheDocument();
    expect(price).toHaveValue("25");
    expect(within(dialog).getByRole("textbox", { name: "Caption" })).toHaveValue("just for you");
  });

  it("debounces sends: fan-turn fires 6 s after the last send, typing restarts it", async () => {
    renderWithProviders(<TrainingPage />);
    const box = await screen.findByRole("textbox", { name: "Message" });
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    fireEvent.change(box, { target: { value: "hi there" } });
    fireEvent.keyDown(box, { key: "Enter" });
    await act(async () => {});
    expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/messages", { text: "hi there" });
    expect(box).toHaveValue("");
    await act(async () => { vi.advanceTimersByTime(DEBOUNCE_MS - 1000); });
    fireEvent.change(box, { target: { value: "a" } });
    await act(async () => { vi.advanceTimersByTime(DEBOUNCE_MS - 1000); });
    expect(post).not.toHaveBeenCalledWith("/admin/training/sessions/7/fan-turn");
    await act(async () => { vi.advanceTimersByTime(1000); });
    expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/fan-turn");
  });
});

describe("Trainer view (owner 12-05)", () => {
  it("a trainer gets Results filters and the Team panel; picking a supervisor saves it", async () => {
    search = new URLSearchParams("tab=team");
    const put = vi.spyOn(relay, "put").mockResolvedValue({});
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("heading", { name: "Results" })).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Filter practice chats" })).toBeInTheDocument();
    fireEvent.change(await screen.findByRole("combobox", { name: "Supervisor for Tom" }), { target: { value: "owner:o1" } });
    await waitFor(() => expect(put).toHaveBeenCalledWith("/admin/training/team/supervisor", { trainee_key: "chatter:c1", supervisor_key: "owner:o1" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Status" }), { target: { value: "scored" } });
    await waitFor(() => expect(get).toHaveBeenCalledWith("/admin/training/sessions?status=scored"));
  });

  it("a trainee gets neither", async () => {
    get.mockImplementation((path: string) =>
      Promise.resolve(path.endsWith("/catalog") ? catalog("trainee") : { sessions: rows }));
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("heading", { name: "Your practice chats" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Filter practice chats" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Team" })).toBeNull();
    expect(get).not.toHaveBeenCalledWith("/admin/training/team");
  });

  it("watching a trainee's chat: no composer or End, a Watching strip, and private notes", async () => {
    search = new URLSearchParams("session=7");
    current = session({ mine: false });
    notes = [{ id: 1, message_id: 2, text: "Too early for a PPV", author: "Tess", mine: true, created_at: "2026-11-20T10:01:00Z" }];
    renderWithProviders(<TrainingPage />);
    expect((await screen.findAllByText(/Watching/)).length).toBeGreaterThanOrEqual(2);
    expect(screen.queryByRole("button", { name: "End and Score" })).toBeNull();
    expect(screen.queryByRole("textbox", { name: /message/i })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /Notes/ }));
    expect(await screen.findByText("Too early for a PPV")).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /Scripts/ })).toBeNull();
  });
});

describe("Hint button and fan mood (owner 12-05)", () => {
  it("the trainee gets a hint above the composer, and can dismiss it", async () => {
    search = new URLSearchParams("session=7");
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? catalog("trainee") : path.endsWith("/sessions") ? { sessions: rows } : current));
    post.mockImplementation((path: string) => Promise.resolve(path.endsWith("/hint")
      ? { hint: "He's not warm yet. Ask him something about himself.", route: "chat", hints_used: 1 } : {}));
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: /Get a hint/ }));
    expect(await screen.findByText(/Ask him something about himself/)).toBeInTheDocument();
    expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/hint");
    fireEvent.click(screen.getByRole("button", { name: "Dismiss hint" }));
    expect(screen.queryByText(/Ask him something about himself/)).toBeNull();
    expect(screen.queryByRole("tab", { name: /Mood/ })).toBeNull();
  });

  it("a trainer watching sees the fan's mood per reply", async () => {
    search = new URLSearchParams("session=7");
    current = session({ mine: false, messages: [
      msg({ id: 1, text: "hey gorgeous", mood: { earned_buy: true, moves: ["chat", "upsell_hint"],
        point: { turn: 1, mood: "turned on", ready: 70, staying: 60, desire: 66, trust: 80, chance: 48 },
        moved: [{ key: "now_matched_his_energy", change: 0.3, bars: ["ready"] }] } }),
    ] });
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("tab", { name: /Mood/ }));
    expect(await screen.findByText("Earned the buy")).toBeInTheDocument();
    expect(screen.getByText("chats, hints he wants more")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Chance he buys the next set: 48%" })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Ready to buy 70 of 100" })).toBeInTheDocument();
    expect(screen.getByText("you matched his energy")).toBeInTheDocument();
    expect(screen.queryByText(/Patience|Rapport|Heat/)).toBeNull();
  });
});

describe("Demo keeps the full-version extras locked (owner 12-05)", () => {
  const demoCat = (role = "trainer"): Catalog => ({ ...catalog(role), demo: { on: true, msg_cap: 8 } });
  it("a trainer in the demo gets no Results filters, Team panel, or team request", async () => {
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? demoCat() : { sessions: rows }));
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("heading", { name: "All practice chats" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Filter practice chats" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Team" })).toBeNull();
    expect(get).not.toHaveBeenCalledWith("/admin/training/team");
  });

  it("in the demo there is no Hint button, and a watching trainer gets no Notes or Mood tab", async () => {
    search = new URLSearchParams("session=7");
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? demoCat("trainee") : path.endsWith("/sessions") ? { sessions: rows } : current));
    const v = renderWithProviders(<TrainingPage />);
    await screen.findByRole("button", { name: "End and Score" });
    expect(screen.queryByRole("button", { name: /Get a hint/ })).toBeNull();
    v.unmount();
    current = session({ mine: false });
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? demoCat() : path.endsWith("/sessions") ? { sessions: rows } : current));
    renderWithProviders(<TrainingPage />);
    await screen.findAllByText(/Watching/);
    expect(screen.queryByRole("tab", { name: /Notes/ })).toBeNull();
    expect(screen.queryByRole("tab", { name: /Mood/ })).toBeNull();
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  });
});

describe("Live mood meter (owner 12-05, phase 3)", () => {
  const meter = { mood: "warming up", ready: 62, staying: 70, desire: 41, trust: 80, turn: 2,
    chance: 38, moved: [{ key: "now_matched_his_energy", change: 0.31, bars: ["ready"] }], line: [{ turn: 2, mood: "warming up", chance: 38 }] };
  it("the trainee sees his mood and four bars, no numbers and no reasons", async () => {
    search = new URLSearchParams("session=7");
    current = session({ meter: { ...meter, chance: undefined, moved: undefined, line: undefined } });
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? catalog("trainee") : path.endsWith("/sessions") ? { sessions: rows } : current));
    renderWithProviders(<TrainingPage />);
    const strip = await screen.findByRole("region", { name: "His mood" });
    expect(within(strip).getByRole("status")).toHaveTextContent("Warming up");
    for (const b of ["Ready to buy", "Staying", "Desire", "Trust"]) expect(within(strip).getByRole("img", { name: new RegExp(`^${b}: (low|okay|high)$`) })).toBeInTheDocument();
    expect(strip.textContent).not.toMatch(/\d/);
    expect(within(strip).queryByText(/matched his energy/)).toBeNull();
  });

  it("a trainer sees the numbers and his chance of buying the next set", async () => {
    search = new URLSearchParams("session=7");
    current = session({ mine: false, meter });
    renderWithProviders(<TrainingPage />);
    const strip = await screen.findByRole("region", { name: "His mood" });
    expect(within(strip).getByRole("img", { name: "Ready to buy: 62 of 100" })).toBeInTheDocument();
    expect(within(strip).getByText("38%")).toBeInTheDocument();
  });

  it("reason words read the right way for each direction and bar", async () => {
    const { reasonWords, moodOf } = await import("./meterWords");
    expect(reasonWords("trust:fan_push", -0.5)).toBe("he pushed back (price, freebie or doubt)");
    expect(reasonWords("unbought_here", -0.2)).toBe("sets he left unbought");
    expect(reasonWords("ready:price", 0.4)).toBeNull();
    expect(moodOf("suspicious").word).toBe("unsure");
  });

  it("the demo shows no meter", async () => {
    search = new URLSearchParams("session=7");
    current = session({ meter });
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? { ...catalog("trainee"), demo: { on: true, msg_cap: 8 } } : path.endsWith("/sessions") ? { sessions: rows } : current));
    renderWithProviders(<TrainingPage />);
    await screen.findByRole("button", { name: "End and Score" });
    expect(screen.queryByRole("region", { name: "His mood" })).toBeNull();
  });
});

describe("Teaching report and real fans (owner 12-05, phase 3)", () => {
  const coach = {
    mood_line: [
      { turn: 1, mood: "cooling off", ready: 40, staying: 50, desire: 30, trust: 80, chance: 30 },
      { turn: 2, mood: "warming up", ready: 60, staying: 68, desire: 40, trust: 82, chance: 44 },
      { turn: 3, mood: "annoyed", ready: 20, staying: 55, desire: 38, trust: 3, chance: 22 },
    ],
    turning_points: [{ kind: "drop" as const, turn: 3, change: -30, message_ids: [2], her: ["pics?"], his_before: ["long day"],
      his_after: ["hmm"], mood_before: "warming up", mood_after: "annoyed",
      reasons: [{ key: "now_ignored_him", change: -0.4 }, { key: "unbought_here", change: -0.2 }],
      better: "aw no what happened?\nwanna tell me about it\n[send a set]" }],
    real: { type: "big_spender", bought_sets: 2, spent_cents: 6000, ended: "purchase", what_made_him_buy: "teasing first",
      what_stopped_him: "", how_it_ended: "bought two sets", lesson: "warm him up first", you_cents: 0 },
    money: { you_cents: 0, budget_cents: 7500 },
  };
  const scored = (): Session => session({ status: "scored", score: { total: 61, categories: {
    grammar: { score: 90, note: "" }, natural: { score: 70, note: "" }, authenticity: { score: 80, note: "" },
    sales: { score: 40, note: "" }, outcome: { score: 20, note: "" } }, revenue_cents: 0, fan_budget_cents: 7500,
    feedback: [], method: { language: "rules", sales: "fan_state" }, coach } });

  it("a scored chat shows how his mood moved, the turning point with a better reply, and the real chat", async () => {
    search = new URLSearchParams("session=7");
    current = scored();
    renderWithProviders(<TrainingPage />);
    const sec = await screen.findByRole("region", { name: "Coaching" });
    expect(within(sec).getByRole("img", { name: /His mood over 3 replies/ })).toBeInTheDocument();
    expect(within(sec).getByText(/He cooled/)).toBeInTheDocument();
    expect(within(sec).getByText(/you just ignored him/)).toBeInTheDocument();
    expect(within(sec).getByText("aw no what happened?")).toBeInTheDocument();
    expect(within(sec).getByText("→ then send him a set")).toBeInTheDocument();
    expect(within(sec).getByText(/teasing first/)).toBeInTheDocument();
    fireEvent.click(within(sec).getByRole("button", { name: /You said/ }));
  });

  it("real-fan scenarios show no Edit button", async () => {
    const cat = catalog();
    cat.scenarios = [...cat.scenarios, { id: "custom_rf_big_spender_1_s", label: "Night owl", blurb: "Real fan", custom: true, real: true,
      scenario: { id: "custom_rf_big_spender_1_s", label: "Night owl", blurb: "", goal: "", opening_line: "", twist: "open" } }];
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? cat : path.endsWith("/team") ? team : { sessions: rows }));
    renderWithProviders(<TrainingPage />);
    await screen.findByRole("radio", { name: /Night owl/ });
    expect(screen.queryByRole("button", { name: "Edit Night owl" })).toBeNull();
  });
});

describe("Drills, chatter page and team table (owner 12-05 phase 3)", () => {
  it("the team table shows each trainee, filters by supervisor, and gives a drill with the meter off", async () => {
    search = new URLSearchParams("tab=team");
    renderWithProviders(<TrainingPage />);
    const table = await screen.findByRole("table", { name: "Team results" });
    expect(within(table).getByRole("link", { name: "Tom" })).toHaveAttribute("href", "/training?chatter=chatter%3Ac1");
    expect(within(table).getByText("Too early")).toBeInTheDocument();
    expect(within(table).getByText("Not yet")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Filter by supervisor" }), { target: { value: "owner:o1" } });
    expect(await screen.findByText(/No trainees here/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "Filter by supervisor" }), { target: { value: "" } });
    fireEvent.click(await screen.findByRole("button", { name: "Give Practice" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: /Hide the mood meter \(they read/ }));
    fireEvent.change(screen.getByRole("textbox", { name: "Drill note" }), { target: { value: "trust first" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Give Practice" }).at(-1)!);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/assignments", {
      trainee_key: "chatter:c1", scenario: "cold", fan_type: "whale", meter_hidden: true, note: "trust first", recheck_of: null,
    }));
  });

  it("the team table exports as CSV", async () => {
    const { teamCsv } = await import("@/lib/training");
    const csv = teamCsv(report as never);
    expect(csv.split("\n")[0]).toBe("Name,Role,Supervisor,Chats,Scored,Average (last 5),Best,Ready for live,Top repeat mistake,Last active");
    expect(csv.split("\n")[1]).toBe("Tom,trainee,,6,5,72,88,no,Too early,2026-11-20T10:00:00Z");
    expect(teamCsv([{ ...report[0], name: 'A "B", C' } as never]).split("\n")[1].startsWith('"A ""B"", C"')).toBe(true);
    expect(teamCsv([{ ...report[0], name: '=HYPERLINK("http://x","click")' } as never]).split("\n")[1].startsWith('"\'=HYPERLINK(')).toBe(true);
  });

  it("a trainee starts an assigned drill from Your drills", async () => {
    assignments = [{ id: 4, trainee_key: "chatter:c1", scenario: "cold", scenario_label: "Cold open", fan_type: null, meter_hidden: true,
      note: "trust first", recheck_of: null, status: "assigned", session_id: null, score_total: null, created_at: "", done_at: null }];
    get.mockImplementation((path: string) => {
      if (path.endsWith("/catalog")) return Promise.resolve({ ...catalog("trainee"), me: { role: "trainee", name: "Tom", key: "chatter:c1" } });
      if (path.includes("/assignments")) return Promise.resolve({ assignments });
      return Promise.resolve({ sessions: rows });
    });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("heading", { name: "From your trainer" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Your progress/ })).toHaveAttribute("href", "/training?chatter=chatter%3Ac1");
    fireEvent.click(screen.getByRole("button", { name: /Cold open.*No mood meter/ }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions", { assignment: 4 }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/training?session=8"));
  });

  it("the start form can hide the meter for one chat", async () => {
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Hide the mood meter in this chat/ }));
    fireEvent.click(screen.getByRole("button", { name: "Start Chat" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions",
      expect.objectContaining({ scenario: "cold", fan_type: "whale", meter_hidden: true })));
  });

  it("the chatter page shows scores, the live-chat checks, repeat mistakes and skills", async () => {
    search = new URLSearchParams("chatter=chatter:c1");
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("heading", { name: "Tom" })).toBeInTheDocument();
    expect(screen.getByText("Not ready for live chats yet")).toBeInTheDocument();
    expect(screen.getByText("2 real-fan chats at 65 or more")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Mistakes they repeat" })).getByText("Too early")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Builds rapport: 7 of 10" })).toBeInTheDocument();
    expect(get).toHaveBeenCalledWith("/admin/training/chatters/chatter%3Ac1");
  });

  it("a chat with the meter hidden says so instead of showing it", async () => {
    search = new URLSearchParams("session=7");
    current = session({ meter_hidden: true });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByText(/Mood meter off for this drill/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "His mood" })).toBeNull();
  });
});

describe("Live Chat, bulk add and sequences (owner 12-05 phase 5)", () => {
  it("the trainer playing the fan writes his lines and decides her set; no AI turn", async () => {
    search = new URLSearchParams("session=7");
    current = session({ mine: false, plays_fan: true, live_fan: "Tess",
      messages: [msg({ id: 1, side: "trainee", text: "hey" }), msg({ id: 2, side: "trainee", text: "for you", media: ["v1"], price_cents: 1500, ppv_status: "locked" })] });
    const base = post.getMockImplementation()!;
    post.mockImplementation((path: string, body?: unknown) => (path.endsWith("/fan-line") ? Promise.resolve(current) : base(path, body)));
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByText(/Live Chat: you are/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole("textbox", { name: "Message as Jake" }), { target: { value: "long day babe" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/fan-line", { text: "long day babe" }));
    fireEvent.click(within(screen.getByRole("list", { name: "The Creator's locked sets" })).getByRole("button", { name: "He Buys" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/fan-line", { ppv: { message_id: 2, outcome: "unlocked" } }));
    expect(post).not.toHaveBeenCalledWith("/admin/training/sessions/7/fan-turn");
  });

  it("the trainee sees who plays the fan", async () => {
    search = new URLSearchParams("session=7");
    current = session({ mine: true, plays_fan: false, live_fan: "Tess" });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByText("Live with Tess")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Write as Jake" })).toBeNull();
  });

  it("a trainer starts a Live Chat from the team table", async () => {
    search = new URLSearchParams("tab=team");
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Play the Fan" }));
    fireEvent.click(await screen.findByRole("button", { name: "Start Live Chat" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions", { scenario: "cold", fan_type: "whale", live_for: "chatter:c1" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/training?session=8"));
  });

  it("parses the trainee CSV and checks each row as the CRM will", async () => {
    const { parseTrainees } = await import("@/lib/training");
    const rows = parseTrainees('name,username,password\nJess,Jess.T,welcome1\n"Lee, Jr",lee,short\nAmy,jess.t,secret12\n,x,y');
    expect(rows.map((r) => [r.line, r.username, r.error])).toEqual([
      [2, "jess.t", null],
      [3, "lee", "password must be at least 6 characters"],
      [4, "jess.t", "username twice in this file"],
      [5, "x", "missing name"],
    ]);
    expect(rows[1].name).toBe("Lee, Jr");
  });

  it("the Owner bulk-adds trainees through the CRM's own Add employee call", async () => {
    search = new URLSearchParams("tab=team");
    get.mockImplementation((path: string) => {
      if (path.endsWith("/catalog")) return Promise.resolve({ ...catalog("owner"), me: { role: "owner", name: "Tess", key: "owner:o1" } });
      if (path.includes("/sessions")) return Promise.resolve({ sessions: rows });
      if (path.endsWith("/team")) return Promise.resolve(team);
      if (path.endsWith("/team/report")) return Promise.resolve({ rows: report });
      return Promise.resolve({ assignments: [] });
    });
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Add Trainees" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Trainees CSV" }), { target: { value: "Jess,jess.t,welcome1\nBo,b,x" } });
    fireEvent.click(screen.getByRole("button", { name: "Check" }));
    expect(await screen.findByText("1 ready, 1 with a problem (left out).")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Add 1 Trainee" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/trainees",
      { username: "jess.t", password: "welcome1", display_name: "Jess" }));
    expect(await screen.findByText("1 of 1 added.")).toBeInTheDocument();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("a script block sends all its lines, then its set, in order", async () => {
    search = new URLSearchParams("session=7");
    current = session({ messages: [] });
    get.mockImplementation((path: string) => {
      if (path.endsWith("/catalog")) {
        const c = catalog();
        return Promise.resolve({ ...c, scripts: [{ id: "warmup", blocks: [{ n: 1, wait: 0, say: [{ text: "hey you" }, { text: "missed me?" }],
          card: { caption: "just for you", price_cents: 2000, media: ["v1", "v2"], content_note: "" } }] }] });
      }
      return Promise.resolve(current);
    });
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Scripts" }));
    expect(await screen.findByText(/bundle of 2/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Send block 1 in order" }));
    await waitFor(() => expect(post.mock.calls.filter((c) => String(c[0]).endsWith("/messages")).length).toBe(3));
    const sent = post.mock.calls.filter((c) => String(c[0]).endsWith("/messages")).map((c) => c[1]);
    expect(sent).toEqual([
      { text: "hey you", block: { script: "warmup", n: 1 } },
      { text: "missed me?", block: { script: "warmup", n: 1 } },
      { media: ["v1", "v2"], price_cents: 2000, text: "just for you", block: { script: "warmup", n: 1 } },
    ]);
  });
});

describe("Shifts, hiring test, real-chat coaching, beat the real chatter (owner 12-05 phase 4)", () => {
  it("starts a shift and opens its first chat", async () => {
    post.mockImplementation((path: string) => Promise.resolve(path.endsWith("/shifts") ? { shift: "ab12", ends_at: "", sessions: [31, 32, 33] } : {}));
    renderWithProviders(<TrainingPage />);
    fireEvent.change(await screen.findByRole("combobox", { name: "Fans in the shift" }), { target: { value: "2" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Shift length" }), { target: { value: "10" } });
    fireEvent.click(screen.getByRole("button", { name: "Start Shift" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/shifts", { fans: 2, minutes: 10 }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/training?session=31"));
  });

  it("the shift clock counts down and, at zero, scores the shift and opens its results", async () => {
    search = new URLSearchParams("session=7");
    current = session({ shift: { id: "ab12", ends_at: new Date(Date.now() + 2000).toISOString() } });
    post.mockImplementation((path: string) => Promise.resolve(path.endsWith("/shifts/ab12/end")
      ? { shift: "ab12", ends_at: "", trainee: "Tom", chats: [], average: 70, earned_cents: 0 } : {}));
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("timer", { name: /Shift: 00:0\d left/ })).toBeInTheDocument();
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/shifts/ab12/end"), { timeout: 5000 });
    await waitFor(() => expect(push).toHaveBeenCalledWith("/training?shift=ab12"));
  });

  it("the shift results list each chat with its score and the totals", async () => {
    search = new URLSearchParams("shift=ab12");
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/shifts/ab12")
      ? { shift: "ab12", ends_at: "", trainee: "Tom", average: 64, earned_cents: 4500,
          chats: [{ id: 31, fan_type: "big_spender", fan_name: "Rob", status: "scored", score: 80, earned_cents: 4500 },
                  { id: 32, fan_type: "time_waster", fan_name: "Al", status: "scored", score: 48, earned_cents: 0 }] }
      : catalog()));
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("heading", { name: "Shift results" })).toBeInTheDocument();
    expect(screen.getByText("64")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Shift chats" })).getAllByRole("listitem")).toHaveLength(2);
  });

  it("a hiring test chat has its clock and no hint button", async () => {
    search = new URLSearchParams("session=7");
    current = session({ hiring: true, meter_hidden: true, shift: { id: "h1", ends_at: new Date(Date.now() + 600000).toISOString() } });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("timer", { name: /Hiring test: \d\d:\d\d left/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Get a hint" })).toBeNull();
  });

  it("the Owner adds an applicant: a Trainee login through Add employee, then onto the hiring test", async () => {
    search = new URLSearchParams("tab=hiring");
    let applicants: Record<string, unknown>[] = [];
    get.mockImplementation((path: string) => {
      if (path.endsWith("/catalog")) return Promise.resolve({ ...catalog("owner"), me: { role: "owner", name: "Tess", key: "owner:o1" } });
      if (path.includes("/sessions")) return Promise.resolve({ sessions: rows });
      if (path.endsWith("/team")) return Promise.resolve(team);
      if (path.endsWith("/team/report")) return Promise.resolve({ rows: report });
      if (path.endsWith("/hiring")) return Promise.resolve({ applicants, minutes: 15 });
      return Promise.resolve({ assignments: [] });
    });
    post.mockImplementation((path: string) => {
      if (path === "/admin/training/trainees") {
        applicants = [{ id: "h1", trainee_key: "chatter:c9", name: "Jess", created_at: "", session_id: null, status: "not started", score: null, earned_cents: null }];
        return Promise.resolve({ ok: true, chatter_id: "c9", applicant: applicants[0] });
      }
      return Promise.resolve({});
    });
    renderWithProviders(<TrainingPage />);
    fireEvent.change(await screen.findByRole("textbox", { name: "Applicant name" }), { target: { value: "Jess" } });
    fireEvent.click(screen.getByRole("button", { name: "Add Applicant" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/trainees", expect.objectContaining({ display_name: "Jess", hiring: true })));
    const call = post.mock.calls.find((c) => c[0] === "/admin/training/trainees")!;
    expect(call[1].username).toMatch(/^hire-jess-[a-z0-9]{4}$/);
    expect(await screen.findByText(/Login for Jess/)).toBeInTheDocument();
    expect(await within(screen.getByRole("table", { name: "Applicants" })).findByText("not started")).toBeInTheDocument();
  });

  it("an applicant starts their test from Training", async () => {
    get.mockImplementation((path: string) => {
      if (path.endsWith("/catalog")) return Promise.resolve(catalog("trainee"));
      if (path.endsWith("/hiring")) return Promise.resolve({ minutes: 15, applicants: [{ id: "h1", trainee_key: "chatter:c9", name: "Jess",
        created_at: "", session_id: null, status: "not started", score: null, earned_cents: null }] });
      if (path.includes("/assignments")) return Promise.resolve({ assignments: [] });
      return Promise.resolve({ sessions: rows });
    });
    post.mockImplementation((path: string) => Promise.resolve(path.endsWith("/hiring/start") ? session({ id: 44, messages: [] }) : {}));
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Start Test" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/hiring/start"));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/training?session=44"));
  });

  it("a trainer coaches a real chat: Creator, fan, report", async () => {
    search = new URLSearchParams("review");
    get.mockImplementation((path: string) => {
      if (path.endsWith("/catalog")) return Promise.resolve(catalog());
      if (path.includes("/real-chats?account_id=1000001")) return Promise.resolve({ accounts: [{ id: "1000001", name: "Mia" }],
        fans: [{ fan_id: "777", name: "Rob", last_at: null, lines: 12 }] });
      return Promise.resolve({ accounts: [{ id: "1000001", name: "Mia" }] });
    });
    post.mockImplementation(() => Promise.resolve({ coach: { mood_line: [], turning_points: [], real: null,
      money: { you_cents: 2500, budget_cents: 0 }, sets_sent: 3, sets_bought: 1, turns_read: 5, lines_read: 12 } }));
    renderWithProviders(<TrainingPage />);
    await screen.findByRole("option", { name: "Mia" });
    fireEvent.change(screen.getByRole("combobox", { name: "Creator" }), { target: { value: "1000001" } });
    await screen.findByRole("option", { name: /Rob/ });
    fireEvent.change(screen.getByRole("combobox", { name: "Fan" }), { target: { value: "777" } });
    fireEvent.click(screen.getByRole("button", { name: "Build Report" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/real-review", { account_id: "1000001", fan_id: "777" }));
    expect(await screen.findByRole("region", { name: "Real chat report" })).toBeInTheDocument();
    expect(screen.getByText("Sets bought")).toBeInTheDocument();
  });

  it("a real-fan scenario shows the number to beat; the report shows the badge", async () => {
    get.mockImplementation((path: string) => {
      if (path.endsWith("/catalog")) {
        const c = catalog();
        return Promise.resolve({ ...c, scenarios: [{ id: "custom_rf_big_spender_1_s", label: "Gym guy who buys", blurb: "Real fan", custom: true, real: true, target_cents: 7600 }] });
      }
      return Promise.resolve({ sessions: rows, assignments: [], rows: report, ...team });
    });
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByText(/Beat the real chatter: \$76/)).toBeInTheDocument();
  });
});

describe("The public hiring link (owner 12-06)", () => {
  const link = { id: "a1b2c3d4e5", label: "December chatters", path: "/hire/a1b2c3d4e5.secretsecretsecretsecret", created_at: "2026-12-06T10:00:00Z",
    expires_at: "2026-12-13T10:00:00Z", max_starts: 20, starts: 3, status: "open" };
  const withLinks = (links: Record<string, unknown>[]) => (path: string) => {
    if (path.endsWith("/catalog")) return Promise.resolve({ ...catalog("owner"), me: { role: "owner", name: "Tess", key: "owner:o1" } });
    if (path.endsWith("/hiring/links")) return Promise.resolve({ links, max_starts: 100, days: 7 });
    if (path.endsWith("/hiring")) return Promise.resolve({ minutes: 15, applicants: [{ id: "h9", trainee_key: "applicant:h9", name: "Sam",
      created_at: "", session_id: 50, status: "done", score: 74, earned_cents: 4500, via: "a1b2c3d4e5", contact: "@sam" }] });
    if (path.includes("/sessions")) return Promise.resolve({ sessions: rows });
    if (path.endsWith("/team")) return Promise.resolve(team);
    if (path.endsWith("/team/report")) return Promise.resolve({ rows: report });
    return Promise.resolve({ assignments: [] });
  };

  it("a trainer makes a link for up to N applicants; applicants from it show with how to reach them", async () => {
    search = new URLSearchParams("tab=hiring");
    get.mockImplementation(withLinks([]));
    post.mockImplementation(() => Promise.resolve({ link }));
    renderWithProviders(<TrainingPage />);
    fireEvent.change(await screen.findByRole("textbox", { name: "Link name" }), { target: { value: "December chatters" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: "Most applicants" }), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: /Make Link/ }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/hiring/links", { label: "December chatters", max_starts: 5 }));
    expect(await within(screen.getByRole("table", { name: "Applicants" })).findByText(/via link · @sam/)).toBeInTheDocument();
  });

  it("an open link copies its full address and switches off", async () => {
    search = new URLSearchParams("tab=hiring");
    get.mockImplementation(withLinks([link]));
    const writeText = vi.fn(() => Promise.resolve());
    Object.assign(navigator, { clipboard: { writeText } });
    (relay.delete as unknown as Mock).mockResolvedValue({ revoked: link.id });
    renderWithProviders(<TrainingPage />);
    const list = await screen.findByRole("list", { name: "Hiring links" });
    expect(within(list).getByText(/Open · 3 of 20 used/)).toBeInTheDocument();
    fireEvent.click(within(list).getByRole("button", { name: /Copy link/ }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(`${window.location.origin}${link.path}`));
    expect(await within(list).findByText("Copied")).toBeInTheDocument();
    fireEvent.click(within(list).getByRole("button", { name: "Switch Off" }));
    await waitFor(() => expect(relay.delete).toHaveBeenCalledWith("/admin/training/hiring/links/a1b2c3d4e5"));
  });
});

describe("The guide (owner 12-06)", () => {
  it("the Training home has Show me how (the interactive tutorial) and still links to the written guide", async () => {
    renderWithProviders(<TrainingPage />);
    expect(await screen.findByRole("button", { name: "Show me how" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Written guide" })).toHaveAttribute("href", "/training?guide");
  });
});

describe("Practice screen (owner 12-06: what do people click?)", () => {
  it("Start practice gives the next fan you haven't had, easy situations first", async () => {
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? catalog("trainee")
      : { sessions: [{ ...rows[0], scenario: "cold", mine: true }] }));
    renderWithProviders(<TrainingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Start practice" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions", { scenario: "rf_h1", fan_type: "rf_fan_h1" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/training?session=8"));
  });

  it("one click on a situation starts it; Harder hides his mood; a chatter sees no scenario, fan type or difficulty", async () => {
    get.mockImplementation((path: string) => Promise.resolve(path.endsWith("/catalog") ? catalog("trainee") : { sessions: [] }));
    renderWithProviders(<TrainingPage />);
    const tricky = await screen.findByRole("list", { name: "Tricky" });
    expect(within(tricky).getByText("2 real fans")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: /Harder: hide his mood/ }));
    fireEvent.click(within(tricky).getByRole("button", { name: /He wants it cheaper/ }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions", { scenario: "rf_h1", fan_type: "rf_fan_h1", meter_hidden: true }));
    expect(screen.queryByRole("radiogroup", { name: "Fan Type" })).toBeNull();
    expect(screen.queryByText("Build your own practice chat")).toBeNull();
  });

  it("a trainer gets Practice, Team and Hiring tabs, and builds their own chat in a closed box", async () => {
    renderWithProviders(<TrainingPage />);
    const tabs = await screen.findByRole("navigation", { name: "Training" });
    expect(within(tabs).getByRole("link", { name: "Practice" })).toHaveAttribute("aria-current", "page");
    expect(within(tabs).getByRole("link", { name: "Team" })).toHaveAttribute("href", "/training?tab=team");
    expect(within(tabs).getByRole("link", { name: "Hiring" })).toHaveAttribute("href", "/training?tab=hiring");
    expect(screen.getByText("Build your own practice chat")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Results" })).toBeNull();
  });

  it("right-clicking a practice chat row never opens a live Messages Pro context menu", async () => {
    search = new URLSearchParams("session=7");
    current = session({ messages: [] });
    const listRows = [{ ...rows[0], id: 7, fan_name: "Dave" }];
    get.mockImplementation((path: string) => Promise.resolve(
      path.endsWith("/catalog") ? catalog() : path.includes("/sessions/7") ? current : { sessions: listRows },
    ));
    renderWithProviders(<TrainingPage />);
    const row = await screen.findByRole("button", { name: /Dave/ });
    fireEvent.contextMenu(row);
    expect(screen.queryByRole("button", { name: "Open in a new window" })).toBeNull();
  });

  it("SituationSelect distinguishes two situations with the same scenario and different fan types", async () => {
    const { SituationSelect } = await import("@/components/training/Drills");
    const onChange = vi.fn();
    const cat = {
      ...catalog(),
      situations: [
        { id: "haggler", label: "He wants it cheaper", line: "", group: "tricky" as const,
          options: [{ scenario: "objections", fan_type: "bargain_hunter", label: "Cheaper", real: false }] },
        { id: "bot", label: "Thinks you're a bot", line: "", group: "tricky" as const,
          options: [{ scenario: "objections", fan_type: "suspicious", label: "Bot", real: false }] },
      ],
    };
    renderWithProviders(<SituationSelect catalog={cat} value="objections" fanType="bargain_hunter" label="Pick" onChange={onChange} />);
    const sel = screen.getByRole("combobox", { name: "Pick" });
    fireEvent.change(sel, { target: { value: "objections\0suspicious" } });
    expect(onChange).toHaveBeenCalledWith("objections", "suspicious");
  });

  it("shows a retry button when scoring is stalled", async () => {
    search = new URLSearchParams("session=7");
    current = session({ status: "scoring", scoring_stalled: true });
    get.mockImplementation((path: string) => Promise.resolve(
      path.endsWith("/catalog") ? catalog() : path.includes("/sessions/7") ? current : { sessions: rows },
    ));
    post.mockResolvedValue(session({ status: "scored" }));
    renderWithProviders(<TrainingPage />);
    const retry = await screen.findByRole("button", { name: "Retry scoring" });
    fireEvent.click(retry);
    await waitFor(() => expect(post).toHaveBeenCalledWith("/admin/training/sessions/7/end"));
  });
});
