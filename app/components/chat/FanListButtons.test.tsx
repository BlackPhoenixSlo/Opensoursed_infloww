import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

const { scope, onlineIds, granted, warmCard } = vi.hoisted(() => ({
  warmCard: vi.fn(async () => ({})),
  scope: { current: { kind: "all" } as { kind: "all" } | { kind: "model"; accountId: string } },
  onlineIds: { current: [] as string[] },
  granted: { current: null as Set<string> | null },
}));
vi.mock("@/contexts/ScopeContext", () => ({ useScope: () => ({ scope: scope.current }) }));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => granted.current }));
vi.mock("@/hooks/useCan", () => ({
  useCanOrFallback: () => true,
  useCapability: () => ({ mode: "show" }),
  useAccountPlatform: () => "onlyfans",
}));
vi.mock("@/lib/platform", async (orig) => ({ ...(await orig<typeof import("@/lib/platform")>()), useFallbackPlatform: () => "onlyfans" }));
vi.mock("@/hooks/useOnlineSubscribers", () => ({ useOnlineCapableIds: () => onlineIds.current }));
vi.mock("@/components/NotificationBell", () => ({ NotificationBell: () => null }));
vi.mock("@/components/compose/LazyMassMessageComposer", () => ({
  LazyMassMessageComposer: (p: { preset?: unknown; forcedAccountId?: string; nav?: { types: string[] } }) => (
    <pre data-testid="composer">{JSON.stringify({ preset: p.preset, forcedAccountId: p.forcedAccountId, types: p.nav?.types })}</pre>
  ),
}));
vi.mock("./OnlineFansPanel", () => ({
  OnlineFansPanel: ({ onMessageAll }: { onMessageAll?: () => void }) => <button type="button" onClick={onMessageAll}>Message all</button>,
}));
vi.mock("@/hooks/useAccounts", () => ({
  usePlatformAccounts: () => [{ id: "a1" }, { id: "b2" }, { id: "c3" }],
}));
vi.mock("./MassSendingCards", () => ({
  massSendingListMod: { preload: warmCard },
  MassSendingCards: ({ accountIds }: { accountIds: readonly string[] }) => <p data-testid="cards">{accountIds.join(",")}</p>,
}));

import { FanListButtons } from "./FanListButtons";

afterEach(() => {
  cleanup();
  onlineIds.current = [];
  granted.current = null;
});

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

describe("FanListButtons Online Fans → Message all", () => {
  it("opens the OF mass composer for the Creator with Online fans on and full message-type nav", async () => {
    scope.current = { kind: "model", accountId: "b2" };
    onlineIds.current = ["b2"];
    render(<FanListButtons rowAccountIds={[]} onOpenFan={vi.fn()} onOpenOnlineFan={vi.fn()} />);
    expect(warmCard).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: /Online Fans/ }));
    expect(warmCard).toHaveBeenCalled();
    fireEvent.click(await screen.findByRole("button", { name: "Message all" }));
    const props = JSON.parse((await screen.findByTestId("composer")).textContent ?? "{}");
    expect(props).toEqual({
      preset: { onlineOnly: true },
      forcedAccountId: "b2",
      types: ["priority", "standard", "Nudge", "Delayed welcome", "Purchased", "Nearing expiry", "Expired", "Resubscribe", "Birthday"],
    });
  });

  it("chatter without /growth/smart-messages gets only standard in message-type nav", async () => {
    scope.current = { kind: "model", accountId: "b2" };
    onlineIds.current = ["b2"];
    granted.current = new Set(["/messages-pro"]);
    render(<FanListButtons rowAccountIds={[]} onOpenFan={vi.fn()} onOpenOnlineFan={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: /Online Fans/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Message all" }));
    const props = JSON.parse((await screen.findByTestId("composer")).textContent ?? "{}");
    expect(props).toEqual({
      preset: { onlineOnly: true },
      forcedAccountId: "b2",
      types: ["standard"],
    });
  });
});
