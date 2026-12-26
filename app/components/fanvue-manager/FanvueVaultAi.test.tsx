import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { controlReason, fanvueControl } from "@/lib/fanvueControls";
import {
  FIXTURE_AI_FOLDER, FIXTURE_VAULT_AI_DESCRIPTION, FIXTURE_VAULT_AI_TAGS, aiFixtureFetch, type AiOverrides,
} from "@/lib/fanvueAiFixtures";
import { managerAiRoute } from "@/lib/fanvueAiRoutes";
import { FanvueReadsProvider, type FanvueReads, type ReadName } from "@/lib/fanvueReads";
import { fixtureFanvueReads } from "@/lib/fanvueFixtures";
import type { AccountMeta } from "@/lib/relayTypes";
import { renderWithProviders } from "@/test-utils";

vi.mock("@/lib/plugins.generated.register", () => ({ PLUGINS: [] }));

const nav = vi.hoisted(() => ({ replace: vi.fn(), push: vi.fn(), back: vi.fn() }));
vi.mock("next/navigation", async () => {
  const { useSyncExternalStore } = await import("react");
  const subscribe = (cb: () => void) => {
    window.addEventListener("popstate", cb);
    return () => window.removeEventListener("popstate", cb);
  };
  return {
    usePathname: () => useSyncExternalStore(subscribe, () => window.location.pathname),
    useRouter: () => nav,
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => window.location.search)),
    notFound: () => {
      throw new Error("NEXT_NOT_FOUND");
    },
  };
});

vi.mock("@/components/shell/useFlags", () => ({ useFlags: () => withFlags({ fansly_manager: true, fanvue_manager: true }) }));

const A: AccountMeta = { id: "fv-a", nickname: "Creator A", platform: "fanvue", has_session: true, is_active: true, proxy_down: false };
vi.mock("@/hooks/useAccounts", () => ({
  useAccounts: () => ({ isSuccess: true, data: { accounts: [A] } }),
  useActiveAccounts: () => [A],
}));
vi.mock("@/components/shell/useGrantedPages", () => ({ useGrantedPages: () => null }));
vi.mock("@/components/ui/AccountAvatarPicture", () => ({ AccountAvatarPicture: () => null }));

import Layout from "@/app/fanvue-manager/layout";
import Page from "@/app/fanvue-manager/[section]/[[...path]]/page";
import { withFlags } from "@/test-support/flags";

const PHOTO = 700000000200001;
const LACKS_HIDE = controlReason(fanvueControl("/vault#hide"))!;
const NOT_WIRED = controlReason(fanvueControl("/vault#ai-folders-apply"))!;

let spied: Record<ReadName, Mock> | null = null;
const factory = (): FanvueReads => {
  if (!spied) {
    spied = Object.fromEntries(Object.entries(fixtureFanvueReads()).map(([k, f]) => [k, vi.fn(f)])) as unknown as Record<ReadName, Mock>;
  }
  return spied as unknown as FanvueReads;
};

let ai: ReturnType<typeof aiFixtureFetch>;
let fetchSpy: Mock;
function stubAi(overrides: AiOverrides = {}) {
  ai = aiFixtureFetch(overrides);
  fetchSpy = vi.fn(ai.fetch);
  vi.stubGlobal("fetch", fetchSpy);
}
beforeEach(() => {
  spied = null;
  vi.stubGlobal("IntersectionObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: true, media: q, addEventListener: () => {}, removeEventListener: () => {},
  }));
  stubAi();
});
afterEach(() => {
  expect(ai.outside).toEqual([]);
  expect(ai.calls.some((c) => /describe|flags|apply|hide|publish/.test(c.url))).toBe(false);
  cleanup();
  vi.unstubAllGlobals();
});

async function openVault() {
  window.history.replaceState(null, "", "/fanvue-manager/vault");
  const page = await Page({ params: Promise.resolve({ section: "vault", path: [] }), searchParams: Promise.resolve({}) });
  renderWithProviders(<FanvueReadsProvider factory={factory}><Layout>{page}</Layout></FanvueReadsProvider>);
  const grid = await screen.findByRole("list", { name: "Vault media" });
  return [...grid.children] as HTMLElement[];
}

const details = () => screen.getByRole("dialog", { name: `Media #${PHOTO}` });
const keys = (key: string) => ai.calls.filter((c) => c.key === key);

describe("our AI in the Vault", () => {
  it("tiles show each item's AI reading from our relay's vault mirror; only read items open the details", async () => {
    const tiles = await openVault();
    const reading = await within(tiles[0]).findByLabelText("AI reading");
    expect(reading).toHaveAttribute("data-oi-control", "/vault#ai-reading");
    expect(within(reading).getByText(FIXTURE_VAULT_AI_DESCRIPTION)).toBeInTheDocument();
    expect(within(within(reading).getByRole("list", { name: "AI tags" })).getAllByRole("listitem").map((l) => l.textContent))
      .toEqual(FIXTURE_VAULT_AI_TAGS);
    expect(within(tiles[3]).getByText("Fixture AI clip description.")).toBeInTheDocument();
    expect(within(tiles[1]).queryByLabelText("AI reading")).toBeNull();
    expect(within(tiles[1]).queryByRole("button")).toBeNull();
    const open = within(tiles[0]).getByRole("button", { name: /^AI details: Photo/ });
    expect(open).toHaveAttribute("data-oi-control", "/vault#ai-details");
    expect(open).toHaveAttribute("aria-haspopup", "dialog");
    expect(keys("vaultItems").map((c) => c.method)).toEqual(["GET"]);
    const url = new URL(keys("vaultItems")[0].url, window.location.origin);
    expect(url.pathname).toBe("/admin/vault-ai/items");
    expect(url.searchParams.get("account_id")).toBe("fv-a");
  });

  it("the details show the AI reading; a tag edit saves on our relay only and the tile follows", async () => {
    const tiles = await openVault();
    await userEvent.click(await within(tiles[0]).findByRole("button", { name: /^AI details: Photo/ }));
    const d = within(details());
    expect(details()).toHaveAttribute("data-oi-control", "/vault#ai-details");
    expect(d.getByDisplayValue(FIXTURE_VAULT_AI_DESCRIPTION)).toBeInTheDocument();
    for (const t of FIXTURE_VAULT_AI_TAGS) expect(d.getByText(t)).toBeInTheDocument();
    expect(d.queryByRole("button", { name: /describe|delete|remove from vault/i })).toBeNull();
    await userEvent.type(d.getByRole("textbox", { name: "Add hashtag" }), "fixture-new{enter}");
    await userEvent.click(d.getByRole("button", { name: "Save & lock" }));
    expect(await d.findByText("Saved — locked 1 field")).toBeInTheDocument();
    expect(keys("vaultItemEdit")).toEqual([{
      key: "vaultItemEdit", method: "PATCH", url: `/admin/vault-ai/items/${PHOTO}`,
      body: { account_id: "fv-a", fields: { tags: [...FIXTURE_VAULT_AI_TAGS, "fixture-new"].join(", ") } },
    }]);
    await userEvent.click(d.getByRole("button", { name: "Close details" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(within(tiles[0]).getByText("+1")).toBeInTheDocument();
    expect(spied!.vaultMedia).toHaveBeenCalledTimes(1);
  });

  it("Remove from vault is greyed as a Fanvue lack and sends nothing", async () => {
    await openVault();
    const hide = screen.getByRole("button", { name: "Remove from vault" });
    expect(hide).toHaveAttribute("data-oi-control", "/vault#hide");
    expect(hide).toHaveAttribute("aria-disabled", "true");
    expect(hide).toHaveAttribute("data-oi-reason", LACKS_HIDE);
    expect(LACKS_HIDE).toBe("platform_lacks:hide_vault_media");
    const before = fetchSpy.mock.calls.length;
    await userEvent.click(hide);
    expect(fetchSpy.mock.calls.length).toBe(before);
  });

  it("the AI folders view reads our relay's folder plan; creating them on Fanvue stays greyed", async () => {
    await openVault();
    const toggle = screen.getByRole("button", { name: "AI folders" });
    expect(toggle).toHaveAttribute("data-oi-control", "/vault#ai-folders");
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(toggle).toHaveAttribute("aria-controls", "fanvue-vault-ai-folders");
    expect(keys("vaultFolderPlan")).toEqual([]);
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    const view = screen.getByRole("region", { name: "AI folders" });
    expect(view).toHaveAttribute("id", "fanvue-vault-ai-folders");
    expect(await within(view).findByText(FIXTURE_AI_FOLDER)).toBeInTheDocument();
    expect(within(view).getByText("1 folders · 2 media")).toBeInTheDocument();
    for (const img of view.querySelectorAll("img")) expect(img.getAttribute("src")).toMatch(/^\/admin\/vault-ai\/thumb\?account_id=fv-a&/);
    const plan = new URL(keys("vaultFolderPlan")[0].url, window.location.origin);
    expect(plan.pathname).toBe("/admin/vault-ai/folder-plan");
    expect(plan.searchParams.get("account_id")).toBe("fv-a");
    const create = within(view).getByRole("button", { name: "Create on Fanvue" });
    expect(create).toHaveAttribute("data-oi-control", "/vault#ai-folders-apply");
    expect(create).toHaveAttribute("aria-disabled", "true");
    expect(create).toHaveAttribute("data-oi-reason", NOT_WIRED);
    const before = fetchSpy.mock.calls.length;
    await userEvent.click(create);
    expect(fetchSpy.mock.calls.length).toBe(before);
    await userEvent.click(toggle);
    expect(screen.queryByRole("region", { name: "AI folders" })).toBeNull();
  });

  it("AI route failures show their reason with Retry; the vault grid still loads", async () => {
    stubAi({ vaultItems: { status: 502, detail: "fixture mirror refusal" }, vaultFolderPlan: { status: 404, detail: "fixture plan refusal" } });
    const tiles = await openVault();
    expect(tiles).toHaveLength(12);
    const alert = await screen.findByText("Couldn't load the AI reading: fixture mirror refusal");
    expect(alert.closest("[data-oi-control]")).toHaveAttribute("data-oi-control", "/vault#ai-reading");
    expect(screen.queryByRole("button", { name: /^AI details/ })).toBeNull();
    await userEvent.click(within(alert.closest("[role=alert]") as HTMLElement).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(keys("vaultItems")).toHaveLength(2));

    await userEvent.click(screen.getByRole("button", { name: "AI folders" }));
    const view = screen.getByRole("region", { name: "AI folders" });
    expect(await within(view).findByText("Couldn't load the AI folders: fixture plan refusal")).toBeInTheDocument();
    await userEvent.click(within(view).getByRole("button", { name: "Retry" }));
    await waitFor(() => expect(keys("vaultFolderPlan")).toHaveLength(2));
  });

  it("readings follow the grid past mirror page 1, and stop paging once the mirror is older than the grid", async () => {
    const LAST = 700000000200012;
    const filler = (createdAt: string) => Array.from({ length: 40 }, (_, i) => ({ id: 700000000290001 + i, type: "photo", createdAt, _ai: { tags: [] } }));
    stubAi({ vaultItems: { respond: (url) => url.searchParams.get("offset") === "0"
      ? { list: filler("2026-11-20T12:00:00Z"), hasMore: true, source: "fixture" }
      : { list: [{ id: LAST, type: "photo", createdAt: "2026-11-03T12:00:00.123Z", _ai: { description: "Fixture deep reading." } }], hasMore: false, source: "fixture" } } });
    const tiles = await openVault();
    expect(await within(tiles[11]).findByText("Fixture deep reading.")).toBeInTheDocument();
    expect(keys("vaultItems").map((c) => new URL(c.url, window.location.origin).searchParams.get("offset"))).toEqual(["0", "40"]);
    cleanup();

    stubAi({ vaultItems: { respond: () => ({ list: filler("2026-10-01T12:00:00Z"), hasMore: true, source: "fixture" }) } });
    await openVault();
    await waitFor(() => expect(keys("vaultItems")).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 50));
    expect(keys("vaultItems")).toHaveLength(1);
      cleanup();

    const grid = Array.from({ length: 12 }, (_, i) => ({ id: 700000000200001 + i, type: "photo", createdAt: "2026-11-20T12:00:00Z" }));
    stubAi({ vaultItems: { respond: () => ({ list: grid, hasMore: true, source: "fixture" }) } });
    await openVault();
    await waitFor(() => expect(keys("vaultItems")).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 50));
    expect(keys("vaultItems")).toHaveLength(1);
  });

  it("inside a folder, readings page until every grid item is seen, past a pinned old item", async () => {
    const LAST = 700000000200012;
    stubAi({ vaultItems: { respond: (url) => {
      if (!url.searchParams.get("of_folder_id")) return { list: [], hasMore: false, source: "fixture" };
      return url.searchParams.get("offset") === "0"
        ? { list: [{ id: 700000000299001, type: "photo", createdAt: "2020-01-01T12:00:00Z" }], hasMore: true, source: "fixture" }
        : { list: [{ id: LAST, type: "photo", createdAt: "2026-11-03T12:00:00.123Z", _ai: { description: "Fixture folder reading." } }], hasMore: false, source: "fixture" };
    } } });
    await openVault();
    await userEvent.click(screen.getByRole("tab", { name: "Behind the scenes" }));
    const tiles = [...(await screen.findByRole("list", { name: "Vault media" })).children] as HTMLElement[];
    expect(await within(tiles[11]).findByText("Fixture folder reading.")).toBeInTheDocument();
    const folderCalls = keys("vaultItems").map((c) => new URL(c.url, window.location.origin).searchParams)
      .filter((p) => p.get("of_folder_id") === "700000000400002");
    expect(folderCalls.map((p) => p.get("offset"))).toEqual(["0", "40"]);
  });

  it("an item still loading from the mirror shows no AI and no details button", async () => {
    stubAi({ vaultItems: "pending" });
    const tiles = await openVault();
    expect(within(tiles[0]).queryByLabelText("AI reading")).toBeNull();
    expect(within(tiles[0]).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("every Vault AI control has a Control row: our-relay AI wired, unbuilt Platform-vault writes greyed park writes", () => {
    for (const id of ["/vault#ai-reading", "/vault#ai-details", "/vault#ai-folders"] as const) {
      expect(fanvueControl(id), id).toEqual({ status: "wired" });
    }
    for (const id of ["/vault#ai-folders-apply", "/vault#delete"] as const) {
      expect(fanvueControl(id), id).toEqual({ status: "greyed", kind: "not_wired", reason: "read-only for now", park: "writes" });
    }
  });
});

describe("the vault AI allow-list", () => {
  it.each([
    ["GET", "/admin/vault-ai/items?account_id=fv-a&type=all", true],
    ["PATCH", `/admin/vault-ai/items/${PHOTO}`, true],
    ["PATCH", "/admin/vault-ai/items/abc", false],
    ["PATCH", `/admin/vault-ai/items/${PHOTO}/x`, false],
    ["GET", `/admin/vault-ai/items/${PHOTO}`, false],
    ["POST", `/admin/vault-ai/items/${PHOTO}/hide`, false],
    ["GET", "/admin/vault-ai/folder-plan?account_id=fv-a&keep=2", true],
    ["POST", "/admin/vault-ai/folder-plan/apply", false],
    ["POST", "/admin/vault-ai/describe", false],
    ["POST", "/admin/vault-ai/flags-all", false],
    ["POST", "/admin/vault-ai/folders/1/publish", false],
    ["GET", "/admin/vault-ai/tag-facets?account_id=fv-a", false],
    ["GET", "https://elsewhere.invalid/admin/vault-ai/items", false],
    ["PATCH", `https://elsewhere.invalid/admin/vault-ai/items/${PHOTO}`, false],
  ])("%s %s → %s", (method, url, ok) => {
    expect(managerAiRoute(method, url) !== null).toBe(ok);
  });
});
