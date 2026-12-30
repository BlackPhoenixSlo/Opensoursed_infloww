// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render } from "@testing-library/react";

import VaultMediaTable from "./VaultMediaTable";
import FanAvatar from "@/components/messages/FanAvatar";
import { Row as NotifRow } from "@/components/NotificationFeed";
import { FolderCard } from "@/components/vault/VaultAiFoldersModal";
import { renderWithProviders } from "@/test-utils";
import type { VaultMedia } from "@/lib/relay";

vi.mock("@/components/chat/OnlineDot", () => ({
  FanOnlineDot: () => null,
  ONLINE_DOT_TOP_RIGHT: "",
}));

afterEach(() => {
  cleanup();
});

function qsOf(src: string | null | undefined): URLSearchParams {
  expect(src).toBeTruthy();
  const q = src!.indexOf("?");
  expect(q).toBeGreaterThan(-1);
  return new URLSearchParams(src!.slice(q + 1));
}

describe("NMP3 right-sized thumbnails", () => {
  it("VaultMediaTable downsizes 40px cells from w=360 to <=96px cover", () => {
    const media = [{ id: 101, type: "photo" }] as unknown as VaultMedia[];
    const thumbs = {
      tile: () => ({ src: "/admin/vault-ai/thumb?account_id=acc-1&media_id=101&w=360&fit=cover", onError: () => {} }),
      refreshed: () => {},
    };
    const { container } = render(
      <VaultMediaTable
        items={media}
        thumbs={thumbs}
        previewId={null}
        selectMode={false}
        selected={new Map()}
        onClick={() => {}}
        onCheck={() => {}}
      />,
    );
    const q = qsOf(container.querySelector("img")?.getAttribute("src"));
    expect(Number(q.get("w"))).toBeLessThanOrEqual(96);
    expect(q.get("fit")).toBe("cover");
  });

  it("NotificationFeed sizes bell (28px) and page (36px) avatars with cover fit below 120px", () => {
    const n = { id: "1", type: "tip", text: "tipped $5", createdAt: "2026-12-01T00:00:00Z", user: { id: 7, name: "Bob", avatar: "https://public.onlyfans.com/a.jpg" } };
    const bell = render(<NotifRow n={n} accountId="acc-1" accountLabel={null} size="bell" />);
    const bellQ = qsOf(bell.container.querySelector("img")?.getAttribute("src"));
    expect(Number(bellQ.get("w"))).toBeLessThanOrEqual(64);
    expect(bellQ.get("fit")).toBe("cover");
    cleanup();

    const page = render(<NotifRow n={n} accountId="acc-1" accountLabel={null} size="page" />);
    const pageQ = qsOf(page.container.querySelector("img")?.getAttribute("src"));
    expect(Number(pageQ.get("w"))).toBeLessThanOrEqual(96);
    expect(pageQ.get("fit")).toBe("cover");
  });

  it("FanAvatar passes DPR-aware width and cover fit instead of un-sized /img", () => {
    const { container } = render(<FanAvatar url="https://public.onlyfans.com/fan.jpg" accountId="acc-1" alt="Fan" />);
    const q = qsOf(container.querySelector("img")?.getAttribute("src"));
    expect(Number(q.get("w"))).toBeLessThanOrEqual(96);
    expect(q.get("fit")).toBe("cover");
  });

  it("VaultAiFoldersModal sizes 74px mirror thumbs with ?w= and fit=cover", () => {
    const folder = {
      name: "AI-tease", source: "lane", purpose: "tease", size: 1,
      kinds: { photo: 1 }, tiers: { sfw: 1 }, closes_on_own: 0,
      items: [{ media_id: 55, manual_order: 1, clothing_state: "dressed" }],
    };
    const { container } = renderWithProviders(
      <FolderCard accountId="acc-1" folder={folder as never} multi={new Set()} />,
    );
    const q = qsOf(container.querySelector("img")?.getAttribute("src"));
    expect(Number(q.get("w"))).toBeLessThanOrEqual(160);
    expect(q.get("fit")).toBe("cover");
  });
});
