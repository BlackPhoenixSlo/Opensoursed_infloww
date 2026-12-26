import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fanvueControl } from "@/lib/fanvueControls";
import {
  FIXTURE_AI_PROFILE_NOTE, FIXTURE_COPILOT_LINES, aiFixtureFetch, type AiOverrides,
} from "@/lib/fanvueAiFixtures";
import { MANAGER_AI_ROUTES, SCRIPT_SUGGEST_IN_BUILD, managerAiRoute } from "@/lib/fanvueAiRoutes";
import { FanvueReadsProvider, type FanvueReads, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn(), back: vi.fn() }));
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
  };
});

vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => withFlags({ fansly_manager: true, fanvue_manager: true }) }));

const A: AccountMeta = { id: "fv-a", nickname: "Creator A", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: [A] } }),
  useActiveAccounts: () => [A],
}));
const grants = vi.hoisted(() => ({ pages: null as Set<string> | null }));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => grants.pages }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));
vi.mock("./chatRead", async (orig) => ({ ...(await orig<typeof import("./chatRead")>()), markFanvueChat: () => Promise.resolve() }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { withFlags } from "@/test-support/flags";

const FAN1 = "700000000000001";
const COPILOT_URL = `/admin/copilot/fv-a/${FAN1}/suggest`;

let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    spied = Object.fromEntries(Object.entries(fixtureFanvueReads()).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  }
  return spied as unknown as FanvueReads;
};

let desktop = true;
let ai: ReturnType<typeof aiFixtureFetch>;
let fetchSpy: Mock;
let sends: { url: string; text: string }[] = [];
function stubAi(overrides: AiOverrides = {}) {
  ai = aiFixtureFetch(overrides);
  sends = [];
  fetchSpy = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (init?.method !== "POST" || !url.includes("/api/of/v2/chats/")) return ai.fetch(input, init);
    sends.push({ url, text: JSON.parse(String(init.body)).text });
    return new Response(JSON.stringify({ id: 1794799999999999, text: "x", fromUser: { id: 1 }, createdAt: "2026-11-15T11:00:00.000Z" }),
      { status: 200, headers: { "content-type": "application/json" } });
  });
  vi.stubGlobal("fetch", fetchSpy);
}
beforeEach(() => {
  spied = null;
  desktop = true;
  grants.pages = null;
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: desktop, media: q, addEventListener: () => {}, removeEventListener: () => {},
  }));
  stubAi();
});
afterEach(() => {
  expect(ai.outside).toEqual([]);
  cleanup();
  vi.unstubAllGlobals();
});

async function openChat() {
  window.history.replaceState(null, "", `/fanvue-manager/messages?chat=${FAN1}`);
  const page = await Page({ params: Promise.resolve({ section: "messages", path: [] }), searchParams: Promise.resolve({}) });
  renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
  await within(thread()).findByText("good morning! just saw your new post, you look amazing");
}

const thread = () => screen.getByRole("region", { name: "Chat" });
const box = () => within(thread()).getByRole("textbox", { name: "Message" }) as HTMLTextAreaElement;
const send = () => within(thread()).getByRole("button", { name: "Send" });
const panel = () => screen.getByRole("complementary", { name: "Fan AI" });
const readCalls = () => Object.fromEntries(Object.entries(spied!).map(([k, m]) => [k, m.mock.calls.length]));

async function pickCopilotLine(line: string) {
  await userEvent.click(within(thread()).getByRole("button", { name: "AI" }));
  const copilot = within(await screen.findByRole("region", { name: "AI Copilot" }));
  await userEvent.click(copilot.getByRole("button", { name: "Casual" }));
  await userEvent.click(await copilot.findByRole("button", { name: line }));
}

describe("our AI in the open chat", () => {
  it("a Copilot suggestion fills the draft on our relay's route; the draft stays editable and Send is live", async () => {
    await openChat();
    expect(box().value).toBe("");
    await pickCopilotLine(FIXTURE_COPILOT_LINES[1]);
    expect(box().value).toBe(FIXTURE_COPILOT_LINES[1]);
    expect(box()).not.toHaveAttribute("readonly");
    expect(ai.calls.filter((c) => c.key === "copilot")).toEqual([
      { key: "copilot", method: "POST", url: COPILOT_URL, body: { mode: "casual", avoid: [] } },
    ]);
    expect(send()).not.toHaveAttribute("aria-disabled");
    expect(fanvueControl("/messages?chat={chatUuid}#send")).toEqual({ status: "wired" });
  });

  it("the filled draft sends only on Send: Enter and typing add no request", async () => {
    await openChat();
    await pickCopilotLine(FIXTURE_COPILOT_LINES[0]);
    const before = { reads: readCalls(), fetches: fetchSpy.mock.calls.length };
    await userEvent.type(box(), " more{enter}");
    await userEvent.keyboard("{Control>}{Enter}{/Control}");
    expect(readCalls()).toEqual(before.reads);
    expect(fetchSpy.mock.calls.length).toBe(before.fetches);
    await userEvent.click(send());
    await waitFor(() => expect(sends).toHaveLength(1));
    expect(sends[0].url.endsWith(`/api/of/v2/chats/${FAN1}/messages`)).toBe(true);
    expect(sends[0].text).toBe(`${FIXTURE_COPILOT_LINES[0]} more`);
    expect(ai.calls.filter((c) => c.method !== "GET").map((c) => c.key)).toEqual(["copilot"]);
  });

  it("the fan's AI profile and insights render beside the thread from our relay's fan record and insights", async () => {
    await openChat();
    const aside = panel();
    expect(await within(aside).findByText(FIXTURE_AI_PROFILE_NOTE)).toBeInTheDocument();
    expect(within(aside).getByText("AI profile")).toBeInTheDocument();
    expect(await within(aside).findByText("Fixture high")).toBeInTheDocument();
    expect(within(aside).getByText("75%")).toBeInTheDocument();
    expect(ai.calls.filter((c) => c.key !== "appliedSettings").map((c) => `${c.method} ${c.url}`).sort()).toEqual([
      `GET /admin/fans/fv-a/${FAN1}`, `GET /admin/fans/fv-a/${FAN1}/insights`,
    ]);
    expect(within(aside).queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("AI route failures show their reason; the profile's Retry reads it again", async () => {
    stubAi({
      copilot: { status: 404, detail: "fan not found" },
      fanRecord: { status: 502, detail: "fixture relay refusal" },
      fanInsights: "pending",
    });
    await openChat();
    const aside = panel();
    const alert = await within(aside).findByRole("alert");
    expect(alert).toHaveTextContent("Couldn't load the AI profile: fixture relay refusal");
    expect(within(aside).getByRole("status", { name: "Loading fan insights" })).toBeInTheDocument();
    const retry = within(alert).getByRole("button", { name: "Retry" });
    expect(retry).toHaveAttribute("data-oi-control", "/messages?chat={chatUuid}#ai-profile");
    await userEvent.click(retry);
    await waitFor(() => expect(ai.calls.filter((c) => c.key === "fanRecord")).toHaveLength(2));

    await userEvent.click(within(thread()).getByRole("button", { name: "AI" }));
    const copilot = within(await screen.findByRole("region", { name: "AI Copilot" }));
    await userEvent.click(copilot.getByRole("button", { name: "Casual" }));
    expect(await copilot.findByRole("alert")).toHaveTextContent("fan not found");
    expect(box().value).toBe("");
  });

  it("a role the relay refuses with 403 gets one plain line instead of errors", async () => {
    stubAi({ fanRecord: { status: 403, detail: "Your role does not allow Messages Basic" }, fanInsights: { status: 403, detail: "x" } });
    await openChat();
    const aside = panel();
    expect(await within(aside).findByText("Your role can't use Fan AI for this creator.")).toHaveAttribute("role", "status");
    expect(within(aside).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(aside).queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();
  });

  it("a read-only Manager role gets the plain line and never asks the relay for the fan record or insights", async () => {
    grants.pages = new Set(["/fanvue-manager/messages"]);
    await openChat();
    expect(within(panel()).getByText("Your role can't use Fan AI for this creator.")).toHaveAttribute("role", "status");
    expect(ai.calls.map((c) => c.key).filter((k) => k === "fanRecord" || k === "fanInsights")).toEqual([]);
  });

  it("phone keeps the AI profile and insights behind a Fan AI toggle that reads only once opened", async () => {
    desktop = false;
    await openChat();
    expect(within(thread()).getByRole("button", { name: "AI" })).toBeInTheDocument();
    expect(screen.queryByRole("complementary", { name: "Fan AI" })).not.toBeInTheDocument();
    expect(ai.calls.filter((c) => c.key !== "appliedSettings")).toEqual([]);
    const toggle = within(thread()).getByRole("button", { name: "Fan AI" });
    expect(toggle).toHaveAttribute("data-oi-control", "/messages?chat={chatUuid}#fan-ai-toggle");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(fanvueControl("/messages?chat={chatUuid}#fan-ai-toggle")).toEqual({ status: "wired" });
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const aside = within(thread()).getByRole("complementary", { name: "Fan AI" });
    expect(await within(aside).findByText(FIXTURE_AI_PROFILE_NOTE)).toBeInTheDocument();
    expect(await within(aside).findByText("Fixture high")).toBeInTheDocument();
    expect(ai.calls.map((c) => c.key).filter((k) => k !== "appliedSettings").sort()).toEqual(["fanInsights", "fanRecord"]);
    await userEvent.click(toggle);
    expect(screen.queryByRole("complementary", { name: "Fan AI" })).not.toBeInTheDocument();
  });

  it("every AI control is a wired Control row backed by the allow-list; the script step is hidden in a build without it", async () => {
    await openChat();
    for (const id of ["copilot", "ai-profile", "fan-insights"] as const) {
      const full = `/messages?chat={chatUuid}#${id}` as const;
      expect(fanvueControl(full), id).toEqual({ status: "wired" });
      expect(document.querySelector(`[data-oi-control="${full}"]`), id).not.toBeNull();
    }
    expect(SCRIPT_SUGGEST_IN_BUILD).toBe(false);
    expect(fanvueControl("/messages?chat={chatUuid}#script-suggest")).toEqual({ status: "hidden", reason: "not in this build" });
    expect(document.querySelector('[data-oi-control="/messages?chat={chatUuid}#script-suggest"]')).toBeNull();
  });
});

describe("the AI allow-list", () => {
  it.each([
    ["POST", COPILOT_URL, true],
    ["GET", `/admin/fans/fv-a/${FAN1}`, true],
    ["GET", `/admin/fans/fv-a/${FAN1}?x=1`, true],
    ["GET", `/admin/fans/fv-a/${FAN1}/insights`, true],
    ["PATCH", `/admin/fans/fv-a/${FAN1}`, false],
    ["GET", COPILOT_URL, false],
    ["GET", `/admin/fans/fv-a/${FAN1}/notes`, false],
    ["GET", "/admin/fans/fv-a/by-ids", false],
    ["GET", "/admin/fans/fv-a/spend-batch", false],
    ["GET", "/admin/fans/fv-a/by-ids/insights", false],
    ["GET", `https://elsewhere.invalid/admin/fans/fv-a/${FAN1}`, false],
    ["POST", `https://elsewhere.invalid${COPILOT_URL}`, false],
    ["GET", `${window.location.origin}/admin/fans/fv-a/${FAN1}`, true],
    ["GET", "/api/of/v2/chats", false],
    ["POST", "/api/of/v2/chats/1/messages", false],
  ])("%s %s → %s", (method, url, ok) => {
    expect(managerAiRoute(method, url) !== null).toBe(ok);
  });

  it("the fixture guard reads a Request's own method: PATCH to the fan record is refused", async () => {
    const guard = aiFixtureFetch();
    const req = new Request(new URL(`/admin/fans/fv-a/${FAN1}`, window.location.origin), { method: "PATCH", body: "{}" });
    await expect(guard.fetch(req)).rejects.toThrow(/outside FanvueReads and the AI allow-list/);
    expect(guard.outside).toEqual([`PATCH ${req.url}`]);
    expect(guard.calls).toEqual([]);
  });

  it("holds only our relay's /admin AI routes, no Platform write", () => {
    for (const [key, routes] of Object.entries(MANAGER_AI_ROUTES)) {
      for (const r of routes) {
        expect(r.path).toMatch(/^\/admin\//);
        expect(key === "vaultItemEdit" ? ["PATCH"] : ["GET", "POST"], key).toContain(r.method);
      }
    }
  });
});
