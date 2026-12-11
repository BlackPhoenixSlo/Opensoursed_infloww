import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";

const { nav } = vi.hoisted(() => ({ nav: { pathname: "/messages-pro" } }));

vi.mock("./AnswerText", () => ({ AnswerText: () => null }));
vi.mock("@/lib/relay", () => ({
  RelayError: class extends Error {},
  relay: {
    post: async () => ({ answer: "ok", error: null }),
    get: async () => ({ count: 0, since_hours: 24, list: [], turns: [] }),
  },
}));
vi.mock("next/navigation", () => ({ usePathname: () => nav.pathname, useRouter: () => ({ push: () => {} }) }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: "1001" }) }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: null }) }));
const OWNED = { data: { accounts: [{ id: "1001", nickname: "Blake1", has_session: true, is_active: true }] }, isSuccess: true, dataUpdatedAt: 1 };
vi.mock("@/hooks/useAccounts", () => ({ useAccounts: () => OWNED }));

import { renderWithProviders } from "@/test-utils";
import { PageCreatorProvider } from "@/contexts/PageCreatorContext";
import { AssistantHost } from "./AssistantHost";
import HelpCenterPage from "./HelpCenterPage";

beforeEach(() => {
  nav.pathname = "/messages-pro";
  window.localStorage.clear();
});
afterEach(cleanup);

describe("AssistantHost", () => {
  it("skips loading assistant runtime on messages-pro routes", async () => {
    renderWithProviders(
      <PageCreatorProvider>
        <AssistantHost><div>inbox</div></AssistantHost>
      </PageCreatorProvider>,
    );
    expect(screen.getByText("inbox")).toBeTruthy();
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("button", { name: "Help assistant" })).toBeNull();
  });

  it("loads assistant runtime and feeds HelpCenterPage through the slot on non-popout routes", async () => {
    nav.pathname = "/help-center";
    renderWithProviders(
      <PageCreatorProvider>
        <AssistantHost><HelpCenterPage /></AssistantHost>
      </PageCreatorProvider>,
    );
    await waitFor(() => expect(screen.getByPlaceholderText("Ask a question…")).toBeTruthy());
  });
});
