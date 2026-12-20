import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));
const nav = vi.hoisted(() => ({ search: "", replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));
let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));
let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted }));
let chatterOnly = false;
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => chatterOnly }));

import Page from "./page";

beforeEach(() => {
  flags = { ...NO_FLAGS, privacy_manager: true };
  granted = null;
  chatterOnly = false;
  nav.search = "";
});
afterEach(() => {
  cleanup();
  nav.replace.mockClear();
});

describe("/privacy-manager", () => {
  it("an Owner lands on Homepage, keeping ?creator=", () => {
    nav.search = "creator=B";
    render(<Page />);
    expect(nav.replace).toHaveBeenCalledWith("/privacy-manager/home?creator=B");
  });

  it.each([
    ["a chatter granted only Privacy Messages", true, ["/privacy-manager/chat", "/messages-pro"], "/privacy-manager/chat"],
    ["an employee granted Statements and Bank", false, ["/privacy-manager/banco", "/privacy-manager/myprivacy"], "/privacy-manager/myprivacy"],
    ["a role granted only Collections", true, ["/privacy-manager/colecoes"], "/privacy-manager/colecoes"],
    ["a role granted only Notifications", true, ["/privacy-manager/creator-hub"], "/privacy-manager/creator-hub"],
    ["a role granted Settings and Queue", false, ["/privacy-manager/settings", "/privacy-manager/agendado"], "/privacy-manager/agendado"],
  ])("%s lands on the first entry it allows", (_, chatter, pages, to) => {
    chatterOnly = chatter;
    granted = new Set(pages);
    render(<Page />);
    expect(nav.replace).toHaveBeenCalledWith(to);
  });

  it("waits for the flags before landing", () => {
    flags = undefined;
    render(<Page />);
    expect(nav.replace).not.toHaveBeenCalled();
    expect(screen.queryByText(/not available|does not allow/)).toBeNull();
  });

  it("with the flag off: not available, no landing, no frame", () => {
    flags = NO_FLAGS;
    const { container } = render(<Page />);
    expect(screen.getByText("Privacy Manager is not available.")).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
    expect(container.querySelector("iframe")).toBeNull();
  });

  it("with the flag on and no entry the role allows: the denied panel, no frame", () => {
    chatterOnly = true;
    granted = new Set(["/messages-pro"]);
    const { container } = render(<Page />);
    expect(screen.getByText("Your role does not allow this page")).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
    expect(container.querySelector("iframe")).toBeNull();
  });
});
