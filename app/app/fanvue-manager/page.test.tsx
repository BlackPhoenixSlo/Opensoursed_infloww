import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import type { FeatureFlags } from "@/lib/appliedSettings";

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
  flags = { fansly_manager: true, fanvue_manager: true, leak_tracker: false, privacy_manager: false };
  granted = null;
  chatterOnly = false;
  nav.search = "";
});
afterEach(() => {
  cleanup();
  nav.replace.mockClear();
});

describe("/fanvue-manager", () => {
  it("lands on Home, keeping ?creator=", () => {
    nav.search = "creator=B";
    render(<Page />);
    expect(nav.replace).toHaveBeenCalledWith("/fanvue-manager/home?creator=B");
  });

  it("with no creator picked lands on the bare entry", () => {
    render(<Page />);
    expect(nav.replace).toHaveBeenCalledWith("/fanvue-manager/home");
  });

  it("a role granting OnlyFans Home lands on Home", () => {
    chatterOnly = true;
    granted = new Set(["/of-manager/home"]);
    render(<Page />);
    expect(nav.replace).toHaveBeenCalledWith("/fanvue-manager/home");
  });

  it("waits for the flags before landing", () => {
    flags = undefined;
    render(<Page />);
    expect(nav.replace).not.toHaveBeenCalled();
    expect(screen.queryByText(/not available|does not allow/)).toBeNull();
  });

  it("with the flag off: not available, no landing", () => {
    flags = { fansly_manager: true, fanvue_manager: false, leak_tracker: false, privacy_manager: false };
    render(<Page />);
    expect(screen.getByText("Fanvue Manager is not available.")).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("with the flag on and no entry the role allows: the denied panel", () => {
    chatterOnly = true;
    granted = new Set(["/messages-pro"]);
    render(<Page />);
    expect(screen.getByText("Your role does not allow this page")).toBeInTheDocument();
    expect(nav.replace).not.toHaveBeenCalled();
  });
});
