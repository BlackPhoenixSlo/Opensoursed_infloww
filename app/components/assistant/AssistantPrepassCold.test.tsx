import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { relayPost, relayGet, nav, gate } = vi.hoisted(() => {
  let open!: () => void;
  const opened = new Promise<void>((r) => { open = r; });
  return {
    relayPost: vi.fn(),
    relayGet: vi.fn(async () => ({ count: 0, since_hours: 24, list: [] })),
    nav: { pathname: "/", pushed: [] as string[] },
    gate: { opened, open },
  };
});

vi.mock("./prepass", async (importOriginal) => {
  await gate.opened;
  return importOriginal();
});
vi.mock("@/lib/relay", () => ({
  RelayError: class extends Error {},
  relay: { post: (...a: unknown[]) => relayPost(...a), get: (...a: unknown[]) => relayGet(...(a as [])), put: vi.fn() },
  relayFile: vi.fn(),
}));
vi.mock("next/navigation", () => {
  const router = { push: (href: string) => { nav.pushed.push(href); } };
  return { usePathname: () => nav.pathname, useRouter: () => router };
});
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ accountId: "1001" }) }));
vi.mock("@/contexts/EmployeeContext", () => ({ useEmployee: () => ({ current: { id: 7 } }) }));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({
    data: { accounts: [{ id: "1001", nickname: "Blake1", has_session: true, is_active: true }] }, isSuccess: true, dataUpdatedAt: 1,
  }),
}));
vi.mock("@/contexts/UserContext", () => ({ useOptionalUser: () => ({ user: { username: "vaerunner" } }) }));

import { renderWithProviders } from "@/test-utils";
import { AssistantProvider } from "./AssistantProvider";
import { AssistantWidget } from "./AssistantWidget";
import { PageCreatorProvider } from "@/contexts/PageCreatorContext";

afterEach(cleanup);

describe("AssistantWidget before the command matcher has loaded", () => {
  it("a command sent meanwhile waits for it and navigates; nothing reaches the LLM", async () => {
    renderWithProviders(<PageCreatorProvider><AssistantProvider><AssistantWidget /></AssistantProvider></PageCreatorProvider>);
    await userEvent.click(await screen.findByRole("button", { name: "Help assistant" }));
    await userEvent.type(await screen.findByPlaceholderText("Ask a question…"), "open settings");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    gate.open();
    await waitFor(() => expect(nav.pushed).toEqual(["/settings"]));
    expect(relayPost).not.toHaveBeenCalled();
  });
});
