import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";

vi.mock("@/lib/relay", () => ({ relay: { get: vi.fn(async () => ({})), post: vi.fn(), delete: vi.fn() } }));
vi.mock("@/components/shell/useGrantedPages", () => ({ useActionAllowed: () => true }));
vi.mock("@/contexts/UserContext", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/contexts/UserContext")>();
  const value = { user: { user_id: "u-owner", username: "owner" }, loading: false, logout: vi.fn() };
  return { ...actual, useUser: () => value, useOptionalUser: () => value };
});

import type { OFChatItem } from "@/lib/relay";
import { renderWithProviders } from "@/test-utils";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { ChatActionsMenu, deleteChatAsk } from "./ChatActionsMenu";

const FAN_ID = 200000001;
const CHAT = { withUser: { id: FAN_ID, username: "fixturefanone" } } as unknown as OFChatItem;

afterEach(cleanup);

describe("ChatActionsMenu message statistics follow mass_history on the real roster", () => {
  it.each<[string, boolean]>([["onlyfans", true], ["fansly", true], ["privacy", false]])(
    "a %s Creator shows Mass message statistics: %s",
    (platform, shown) => {
      const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
      client.setQueryData(["accounts", "u-owner"], {
        accounts: [{ id: "c1", platform }], active_account_id: null, watchers: [],
      });
      renderWithProviders(
        <ChatActionsMenu accountId="c1" fanId={FAN_ID} chat={CHAT} onClosed={vi.fn()} muted={false}
                         mutePending={false} onToggleMute={vi.fn(async () => {})} />,
        client,
      );
      expect(screen.queryByRole("link", { name: "Mass message statistics" }) !== null).toBe(shown);
      expect(screen.queryByRole("button", { name: "Online fans message statistics" }) !== null).toBe(shown);
      expect(screen.getAllByRole("separator")).toHaveLength(shown ? 3 : 2);
    },
  );
});

it("shows Hide chats during a cold OnlyFans roster load", () => {
  renderWithProviders(
    <ChatActionsMenu accountId="c1" fanId={FAN_ID} chat={CHAT} onClosed={vi.fn()} muted={false}
                     mutePending={false} onToggleMute={vi.fn(async () => {})} />,
  );
  expect(screen.getByRole("button", { name: /Hide chats/ })).toBeEnabled();
});

describe("Delete conversation confirm names the Creator's platform", () => {
  it.each<[Platform, string]>([
    ["onlyfans", "Delete conversation? This clears the messages on OnlyFans and cannot be undone."],
    ["privacy", "Delete conversation? This clears the messages on privacy.com.br and cannot be undone."],
  ])("%s", (p, want) => {
    expect(deleteChatAsk(copyPlatformName(p))).toBe(want);
  });
});
