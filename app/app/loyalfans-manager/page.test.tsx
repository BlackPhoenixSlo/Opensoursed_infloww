import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import type { FeatureFlags } from "@/lib/appliedSettings";
import { NO_FLAGS } from "@/lib/featureFlags";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));
vi.mock("@/lib/loyalfans-mirror-pages", () => ({ LOYALFANS_MIRROR_PAGES: { home: "Home", "settings/earnings": "Earnings" } }));
const nav = vi.hoisted(() => ({ search: "", replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.search),
}));
let flags: FeatureFlags | undefined;
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => flags }));
let granted: Set<string> | null = null;
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted }));
vi.mock("@/components/shell/useIsChatterOnly", () => ({ useIsChatterOnly: () => false }));

import Page from "./page";

beforeEach(() => {
  flags = { ...NO_FLAGS, loyalfans_manager: true };
  granted = null;
  nav.search = "";
});
afterEach(() => {
  cleanup();
  nav.replace.mockClear();
});

describe("/loyalfans-manager", () => {
  it("an Owner lands on Home, keeping ?creator=", () => {
    nav.search = "creator=B";
    render(<Page />);
    expect(nav.replace).toHaveBeenCalledWith("/loyalfans-manager/home?creator=B");
  });

  it("a role with only OnlyFans Statements lands on Earnings when Referrals was not built", () => {
    granted = new Set(["/of-manager/statements"]);
    render(<Page />);
    expect(nav.replace).toHaveBeenCalledWith("/loyalfans-manager/settings/earnings");
  });

  it("with the flag off: not available, no landing", () => {
    flags = NO_FLAGS;
    render(<Page />);
    expect(screen.getByText("LoyalFans Manager is not available.")).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("with no entry the role allows: the denied panel", () => {
    granted = new Set(["/messages-pro"]);
    render(<Page />);
    expect(screen.getByText("Your role does not allow this page")).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
  });
});
