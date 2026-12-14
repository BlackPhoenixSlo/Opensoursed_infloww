import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";

const KEY = "a1b2c3d4e5.secretsecretsecretsecret";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), prefetch: vi.fn() }),
  usePathname: () => `/hire/${KEY}`,
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/lib/relay", async (importOriginal) => {
  const mod = await importOriginal<typeof import("@/lib/relay")>();
  return { ...mod, relay: { ...mod.relay, get: vi.fn(), post: vi.fn() } };
});

import HireTest, { hireKey } from "@/components/training/HireTest";
import { relay, RelayError } from "@/lib/relay";
import type { Session } from "@/lib/training";
import { renderWithProviders } from "@/test-utils";

const get = relay.get as unknown as Mock;
const post = relay.post as unknown as Mock;
const API = `/hire/${encodeURIComponent(KEY)}/api`;
const info = (p: Record<string, unknown> = {}) => ({ label: "December chatters", minutes: 15, open: true, reason: null, applicant: null, ...p });
const test = (p: Partial<Session> = {}): Session => ({
  id: 50, trainee: "Jess", scenario: "open", fan_type: "big_spender", difficulty: {}, status: "active", writer: "llm",
  fan_name: "Rob", fan_pending: false, next_visible_at: null, score: null, hiring: true, meter_hidden: true, done: false,
  shift: { id: "h1", ends_at: new Date(Date.now() + 600000).toISOString() },
  messages: [{ id: 1, side: "fan", text: "hey there", media: [], price_cents: 0, ppv_status: null, block: null, created_at: "2026-12-06T10:00:00Z" }],
  ...p,
});
const catalog = {
  me: { role: "trainee", name: "Jess", key: "applicant:h1" }, persona: { name: "Mia", bio: "" },
  fan_types: [{ id: "big_spender", label: "Big spender", blurb: "" }], scenarios: [{ id: "open", label: "Open chat", blurb: "" }],
  sliders: [], presets: [], scripts: [], vault: [{ id: "v1", kind: "photo", label: "Set 1", note: "", thumb: "/training/v1.svg" }],
  demo: { on: false },
};

let current: Session;
beforeEach(() => {
  current = test();
  get.mockImplementation((path: string) => {
    if (path === `${API}/info`) return Promise.resolve(info());
    if (path === `${API}/catalog`) return Promise.resolve(catalog);
    if (path === `${API}/session`) return Promise.resolve(current);
    return Promise.reject(new Error(`unexpected ${path}`));
  });
  post.mockImplementation((path: string) => {
    if (path === `${API}/start`) return Promise.resolve({ session: current });
    if (path === `${API}/session/end`) { current = test({ status: "scored", done: true }); return Promise.resolve(current); }
    return Promise.resolve({});
  });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("the hiring link page", () => {
  it("reads the key from the address", () => {
    expect(hireKey(`/hire/${KEY}`)).toBe(KEY);
    expect(hireKey(null)).toBe("");
  });

  it("asks for a name, starts the test and runs the chat on the link's own paths only", async () => {
    renderWithProviders(<HireTest />);
    expect(await screen.findByRole("heading", { name: "Hiring test: December chatters" })).toBeInTheDocument();
    const start = screen.getByRole("button", { name: "Start the 15-minute test" });
    expect(start).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: "Your name" }), { target: { value: "Jess" } });
    fireEvent.change(screen.getByRole("textbox", { name: "How to reach you" }), { target: { value: "@jess" } });
    fireEvent.click(start);
    await waitFor(() => expect(post).toHaveBeenCalledWith(`${API}/start`, { name: "Jess", contact: "@jess" }));
    expect(await screen.findByRole("timer", { name: /Hiring test: \d\d:\d\d left/ })).toBeInTheDocument();
    expect(await screen.findByText("hey there")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Get a hint" })).toBeNull();
    const paths = [...get.mock.calls, ...post.mock.calls].map((c) => String(c[0]));
    expect(paths.filter((p) => !p.startsWith("/hire/") && p !== "/admin/settings/applied")).toEqual([]);
  });

  it("finishing shows that the test is in, never the score", async () => {
    get.mockImplementation((path: string) => {
      if (path === `${API}/info`) return Promise.resolve(info({ applicant: { name: "Jess", session_id: 50 } }));
      if (path === `${API}/catalog`) return Promise.resolve(catalog);
      return Promise.resolve(current);
    });
    renderWithProviders(<HireTest />);
    fireEvent.click(await screen.findByRole("button", { name: "Finish Test" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith(`${API}/session/end`));
    expect(await screen.findByRole("heading", { name: "Thanks, your test is in" })).toBeInTheDocument();
    expect(screen.queryByText(/score/i)).toBeNull();
  });

  it("a send refused while the test is scoring (409) shows scoring, please wait", async () => {
    get.mockImplementation((path: string) => {
      if (path === `${API}/info`) return Promise.resolve(info({ applicant: { name: "Jess", session_id: 50 } }));
      if (path === `${API}/catalog`) return Promise.resolve(catalog);
      return Promise.resolve(current);
    });
    post.mockImplementation((path: string) => {
      if (path === `${API}/session/messages`) {
        current = test({ status: "scoring" });
        return Promise.reject(new RelayError(409, { detail: "this practice chat is finished" }, "this practice chat is finished"));
      }
      return Promise.resolve({});
    });
    renderWithProviders(<HireTest />);
    fireEvent.change(await screen.findByRole("textbox", { name: "Message" }), { target: { value: "hi" } });
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Message" }), { key: "Enter" });
    expect(await screen.findByText("Scoring, please wait…")).toBeInTheDocument();
    expect(screen.queryByRole("textbox", { name: "Message" })).toBeNull();
  });

  it("a closed link says why; a wrong link says it doesn't work", async () => {
    get.mockImplementation(() => Promise.resolve(info({ open: false, reason: "This hiring link has expired." })));
    renderWithProviders(<HireTest />);
    expect(await screen.findByRole("heading", { name: "This test is closed" })).toBeInTheDocument();
    expect(screen.getByText(/This hiring link has expired/)).toBeInTheDocument();
    cleanup();
    get.mockImplementation(() => Promise.reject(new RelayError(404, { detail: "Not found" }, "Not found")));
    renderWithProviders(<HireTest />);
    expect(await screen.findByRole("heading", { name: "This link doesn’t work" })).toBeInTheDocument();
  });
});
