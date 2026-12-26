import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";

import { FanvueCreatorProvider } from "@/components/fanvue-manager/fanvueCreator";
import { FanvueHome } from "@/components/fanvue-manager/FanvueHome";
import { FanvueManagerPage } from "@/components/fanvue-manager/FanvueManagerPage";
import { avatar as fanvueMeAvatar } from "@/components/fanvue-manager/FanvueMeFields";
import { FanvueProfile } from "@/components/fanvue-manager/FanvueProfile";
import { TopSpendersTable } from "@/components/fanvue-manager/FanvueTopSpendersTable";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import { FanvueReadsProvider } from "@/lib/fanvueReads";
import { thumbWidth } from "@/lib/mediaUrl";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";
import { withFlags } from "@/test-support/flags";

vi.mock("next/navigation", () => ({
  usePathname: () => "/fanvue-manager/home",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("@/components/fanvue-manager/FanvueFullAi", () => ({ FullAiCard: () => null, FanvueAutomations: () => null }));
vi.mock("@/hooks/useIsDesktop", () => ({ useIsDesktop: () => true }));
vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => withFlags({ fansly_manager: true, fanvue_manager: true }) }));
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: [ACCOUNT] } }),
  useActiveAccounts: () => [ACCOUNT],
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));
vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const ACCOUNT: AccountMeta = { id: "fv-a", nickname: "Creator A", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
const CREATOR = { accountId: "fv-a", account: ACCOUNT, allowLegacyChat: false };
const AVATAR_URL = "https://cdn.example/avatar.jpg";
const HEADER_URL = "https://cdn.example/header.jpg";

function readsWithMe() {
  const base = fixtureFanvueReads();
  return { ...base, me: () => Promise.resolve({ name: "Ava", username: "ava", avatar: AVATAR_URL, header: HEADER_URL }) };
}

function imgParams(src: string | null) {
  expect(src).toMatch(/^\/img\?/);
  return new URLSearchParams(src!.split("?")[1]);
}

afterEach(cleanup);

describe("fanvue-manager proxyImage width params", () => {
  it("FanvueMeFields avatar passes thumbWidth(48) with fit=cover", () => {
    const { container } = render(fanvueMeAvatar({ name: "Ava", username: "ava", avatar: AVATAR_URL }, "fv-a"));
    const q = imgParams(container.querySelector("img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(48)));
    expect(q.get("fit")).toBe("cover");
  });

  it("TopSpendersTable avatars pass thumbWidth(32) with fit=cover", () => {
    const { container } = render(
      <FanvueCreatorProvider value={CREATOR}>
        <TopSpendersTable
          sort="total"
          users={[{ id: "u1", name: "Fan One", username: "fan1", avatar: AVATAR_URL, subscribedOnData: { totalSumm: 50 } }]}
        />
      </FanvueCreatorProvider>,
    );
    const q = imgParams(container.querySelector("img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(32)));
    expect(q.get("fit")).toBe("cover");
  });

  it("FanvueManagerPage identity avatar passes thumbWidth(32) with fit=cover", async () => {
    const { container } = renderWithProviders(
      <FanvueReadsProvider factory={readsWithMe}>
        <FanvueManagerPage pageKey="/home" title="Home" />
      </FanvueReadsProvider>,
    );
    await waitFor(() => expect(container.querySelector("[data-testid='fanvue-identity'] img")).not.toBeNull());
    const q = imgParams(container.querySelector("[data-testid='fanvue-identity'] img")!.getAttribute("src"));
    expect(q.get("w")).toBe(String(thumbWidth(32)));
    expect(q.get("fit")).toBe("cover");
  });

  it("FanvueHome profile card avatar passes thumbWidth(48) with fit=cover", async () => {
    const { container } = renderWithProviders(
      <FanvueReadsProvider factory={readsWithMe}>
        <FanvueCreatorProvider value={CREATOR}>
          <FanvueHome />
        </FanvueCreatorProvider>
      </FanvueReadsProvider>,
    );
    const findAvatar = () =>
      [...container.querySelectorAll("img")]
        .map((i) => imgParams(i.getAttribute("src")))
        .find((q) => q.get("u") === AVATAR_URL);
    await waitFor(() => expect(findAvatar()).toBeDefined());
    const q = findAvatar()!;
    expect(q.get("w")).toBe(String(thumbWidth(48)));
    expect(q.get("fit")).toBe("cover");
  });

  it("FanvueProfile passes thumbWidth(780) without cover for header and thumbWidth(64) cover for avatar", async () => {
    const { container } = renderWithProviders(
      <FanvueReadsProvider factory={readsWithMe}>
        <FanvueCreatorProvider value={CREATOR}>
          <FanvueProfile />
        </FanvueCreatorProvider>
      </FanvueReadsProvider>,
    );
    await waitFor(() => expect(container.querySelectorAll("img").length).toBeGreaterThanOrEqual(2));
    const imgs = [...container.querySelectorAll("img")].map((i) => imgParams(i.getAttribute("src")));
    const header = imgs.find((q) => q.get("u") === HEADER_URL);
    const avatar = imgs.find((q) => q.get("u") === AVATAR_URL);
    expect(header?.get("w")).toBe(String(thumbWidth(780)));
    expect(header?.get("fit")).toBeNull();
    expect(avatar?.get("w")).toBe(String(thumbWidth(64)));
    expect(avatar?.get("fit")).toBe("cover");
    expect(screen.getByText("Ava")).toBeTruthy();
  });
});
