import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

const { scope } = vi.hoisted(() => ({ scope: { current: { kind: "all" } as { kind: "all" } | { kind: "model"; accountId: string } } }));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: scope.current }) }));
vi.mock("@/hooks/useCan", () => ({ useCanOrFallback: () => true }));
vi.mock("@/hooks/useOnlineSubscribers", () => ({ useOnlineCapableIds: () => [] }));
vi.mock("@/components/NotificationBell", () => ({ NotificationBell: () => null }));
vi.mock("@/components/compose/LazyMassMessageComposer", () => ({ LazyMassMessageComposer: () => null }));
vi.mock("@/hooks/useAccounts", () => ({
  usePlatformAccounts: () => [{ id: "a1" }, { id: "b2" }, { id: "c3" }],
}));
vi.mock("./MassSendingCard", () => ({
  MassSendingCards: ({ accountIds }: { accountIds: readonly string[] }) => <p data-testid="cards">{accountIds.join(",")}</p>,
}));

import { FanListButtons } from "./FanListButtons";

afterEach(cleanup);

describe("FanListButtons mass sending cards scope", () => {
  it("All Models scope covers every scoped creator, not only creators with visible chats", () => {
    scope.current = { kind: "all" };
    render(<FanListButtons rowAccountIds={["a1"]} onOpenFan={vi.fn()} onOpenOnlineFan={vi.fn()} />);
    expect(screen.getByTestId("cards")).toHaveTextContent("a1,b2,c3");
  });

  it("model scope covers that creator only", () => {
    scope.current = { kind: "model", accountId: "b2" };
    render(<FanListButtons rowAccountIds={[]} onOpenFan={vi.fn()} onOpenOnlineFan={vi.fn()} />);
    expect(screen.getByTestId("cards")).toHaveTextContent(/^b2$/);
  });
});
