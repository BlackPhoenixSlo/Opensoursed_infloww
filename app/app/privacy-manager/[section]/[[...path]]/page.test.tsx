import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen } from "@testing-library/react";
import type { ReactElement } from "react";

import { renderWithProviders } from "@/test-utils";
import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("NEXT_NOT_FOUND");
  },
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => pathname,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));
let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));
vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));
let granted: Set<string> | null = null;
let pathname = "/privacy-manager/chat/state-thread";
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted }));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, isError: false, data: { accounts: [], watchers: [] } }),
  usePlatformAccounts: () => [],
}));
vi.mock("@/lib/appliedSettings", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/appliedSettings")>()),
  useAppliedSettings: () => ({ isLoading: false }),
}));
vi.mock("@/lib/privacy-mirror-pages", () => ({
  PRIVACY_MIRROR_SECTIONS: {
    home: { index: "", pages: { "": "Home" } },
    chat: { index: "", pages: { "": "Chat", "state-thread": "Chat: Thread" } },
    settings: { index: "", pages: { "": "Settings", refer: "Settings: Refer" } },
  },
}));

import DeniedPageGate from "@/components/shell/DeniedPage";
import { navDataMod } from "@/lib/navDataLazy";
import Page, { generateMetadata } from "./page";

beforeAll(async () => { await navDataMod.preload(); });

const props = (section: string, path?: string[]) => ({ params: Promise.resolve({ section, path }) });
const open = async (section: string, path?: string[]) => renderWithProviders((await Page(props(section, path))) as ReactElement);

beforeEach(() => {
  flags = { ...NO_FLAGS, privacy_manager: true };
  granted = null;
  pathname = "/privacy-manager/chat/state-thread";
});
afterEach(cleanup);

describe("/privacy-manager/[section]/[[...path]]", () => {
  it("a mirror path renders its frame under the nav label, titled '<nav label>: <page title>' with no brand suffix", async () => {
    await open("chat", ["state-thread"]);
    expect(screen.getByRole("heading", { name: "Messages" })).toBeInTheDocument();
    expect(screen.getByTitle("Messages: Chat: Thread")).toHaveAttribute("src", "/privacy-mirror/pages/chat/state-thread.html");
    expect(await generateMetadata(props("home"))).toEqual({ title: { absolute: "Homepage: Home" } });
    expect(await generateMetadata(props("chat", ["state-thread"]))).toEqual({ title: { absolute: "Messages: Chat: Thread" } });
  });

  it("with the flag off it is not available and has no frame", async () => {
    flags = NO_FLAGS;
    const { container } = await open("home");
    expect(screen.getByText("Privacy Manager is not available.")).toBeInTheDocument();
    expect(container.querySelector("iframe")).toBeNull();
  });

  it("a role denied Privacy Messages sees the denied panel on a Messages deep link, no frame", async () => {
    granted = new Set(["/privacy-manager/home", "/of-manager/messages"]);
    const el = (await Page(props("chat", ["state-thread"]))) as ReactElement;
    const { container } = renderWithProviders(<DeniedPageGate>{el}</DeniedPageGate>);
    expect(screen.getByText("Your role does not allow this page")).toBeInTheDocument();
    expect(container.querySelector("iframe")).toBeNull();
  });

  it("a role granted Privacy Messages gets the frame on the same deep link", async () => {
    granted = new Set(["/privacy-manager/chat"]);
    const el = (await Page(props("chat", ["state-thread"]))) as ReactElement;
    renderWithProviders(<DeniedPageGate>{el}</DeniedPageGate>);
    expect(screen.getByTitle("Messages: Chat: Thread")).toBeInTheDocument();
  });

  it.each([
    [["/privacy-manager/settings"], false],
    [["/privacy-manager/settings", "/privacy-manager/myprivacy"], true],
  ])("Settings > Refer shows referral earnings, so it needs Privacy Statements too: %j", async (pages, framed) => {
    granted = new Set(pages);
    pathname = "/privacy-manager/settings/refer";
    const el = (await Page(props("settings", ["refer"]))) as ReactElement;
    const { container } = renderWithProviders(<DeniedPageGate>{el}</DeniedPageGate>);
    expect(screen.queryByText("Your role does not allow this page") === null).toBe(framed);
    expect(container.querySelector("iframe") !== null).toBe(framed);
  });

  it("waits for the flags rather than flash not available: placeholder rows, no frame", async () => {
    flags = undefined;
    const { container } = await open("home");
    expect(container.querySelectorAll("[data-loading]").length).toBeGreaterThan(0);
    expect(container.querySelector("iframe")).toBeNull();
    expect(container.textContent).toBe("");
  });

  it.each([
    ["nope", undefined],
    ["home", ["nope"]],
    ["chat", ["state-thread", "x"]],
    ["__proto__", undefined],
  ])("answers 404 for %s %s", async (section, path) => {
    await expect(Page(props(section, path))).rejects.toThrow("NEXT_NOT_FOUND");
    expect(await generateMetadata(props(section, path))).toEqual({});
  });
});
