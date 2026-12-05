import { aiFoldersCopy } from "@/components/vault/VaultAiFoldersModal";
import { confirmLabel as aiConfirmLabel } from "@/components/vault/vaultAiFoldersForm";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";

const plan = vi.hoisted(() => ({ flagsReady: true, noFolders: false, retireOnOf: 0, jevOn: true,
  planOpts: [] as unknown[], scripts: [] as unknown[] }));
vi.mock("@/hooks/useVaultCache", () => ({
  mirrorThumbSrc: () => "",
  applyAiFolders: vi.fn(),
  runVaultFlags: vi.fn(),
  useVaultFlagsStatus: () => ({ data: undefined, dataUpdatedAt: 0 }),
  useAiFolderPlan: (_acc: string, opts: unknown) => { plan.planOpts.push(opts); return {
    isLoading: false, isError: false, isFetching: false, refetch: () => {},
    data: {
      account_id: "acc-1", keep: 2, solo: false, shoots_found: 1, solo_coverage: null,
      folders: plan.noFolders ? [] : [{ name: "AI-tease 10", source: "lane", purpose: "tease", size: 0, kinds: {},
        tiers: {}, closes_on_own: 0, items: [], solo: false }, ...plan.scripts],
      summary: { folders: plan.noFolders ? 0 : 1, scripts: 0, lanes: 1, topics: 0, solo_cuts: 0, unique_media: 0,
        memberships: 0 },
      topics: [],
      jev: { items: 10, with_jev: plan.jevOn ? 7 : 0 },
      topic_catalogue: [
        { slug: "spread", name: "spread", description: "legs spread", price: "split", count: 3 },
        { slug: "bikini", name: "bikini", description: "in swimwear", price: "split", count: 2 },
      ],
      flags: { stills: 10, flagged: plan.flagsReady ? 10 : 4, missing: plan.flagsReady ? 0 : 6, ready: plan.flagsReady },
      changes: {
        create: plan.noFolders ? 0 : 1, keep: 0, retire: plan.retireOnOf ? 2 : 0, retire_on_of: plan.retireOnOf,
        retired: plan.retireOnOf ? [{ folder_id: 7, name: "AI-old on OF", of_list_id: 77 },
          { folder_id: 8, name: "AI-old local", of_list_id: null }] : [],
      },
    },
  }; },
}));

import VaultAiFoldersModal from "@/components/vault/VaultAiFoldersModal";
import { applyAiFolders, runVaultFlags } from "@/hooks/useVaultCache";
import { renderWithProviders } from "@/test-utils";

const apply = vi.mocked(applyAiFolders);
const runFlags = vi.mocked(runVaultFlags);
const RESULT = { folders: 1, new: 1, reused: 0, items: 3, of_mirrored: 1, of_failed: 0, created: [] };

afterEach(() => { cleanup(); vi.clearAllMocks(); plan.flagsReady = true; plan.noFolders = false; plan.retireOnOf = 0;
  plan.jevOn = true; plan.planOpts = []; plan.scripts = []; });

describe("VaultAiFoldersModal", () => {
  it("a failed build says why, an option change keeps it; a landed build shows until an option changes", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    apply.mockRejectedValueOnce(new Error("relay down")).mockResolvedValueOnce(RESULT);
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);

    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    expect(await screen.findByText("relay down")).toHaveClass("text-err");
    fireEvent.click(screen.getByRole("switch", { name: "Solo cut of each lane" }));
    expect(screen.getByText("relay down")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    expect(await screen.findByText(/Created 1 new/)).toBeInTheDocument();
    expect(screen.queryByText("relay down")).toBeNull();
    expect(screen.getByRole("button", { name: "Rebuild" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Done" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("switch", { name: "Also create on OnlyFans" }));
    expect(screen.queryByText(/Created 1 new/)).toBeNull();
    expect(screen.getByRole("button", { name: "Create 1 folders" })).toBeInTheDocument();
    expect(apply.mock.calls).toEqual([
      ["acc-1", { keep: 10, solo: false, mirrorToOf: true, topics: [], split: true, expectedRetire: [] }],
      ["acc-1", { keep: 10, solo: true, mirrorToOf: true, topics: [], split: true, expectedRetire: [] }],
    ]);
  });

  it("previews create / keep / retire before Confirm; retiring OF-linked folders shows on the button", async () => {
    plan.retireOnOf = 1;
    apply.mockResolvedValueOnce(RESULT);
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    expect(screen.getByText("Confirm will create 1 · keep 0 · retire 2")).toBeInTheDocument();
    expect(screen.getByText(/Retiring AI-old on OF, AI-old local/)).toBeInTheDocument();
    expect(screen.getByText(/1 of them is linked to an OnlyFans list/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders · retire 1 linked to OnlyFans" }));
    expect(await screen.findByText(/Created 1 new/)).toBeInTheDocument();
    expect(apply.mock.calls[0][1]).toMatchObject({ expectedRetire: [7, 8] });
  });

  it("a folder that went stale after the preview is reported as left in place (W30 F3)", async () => {
    apply.mockResolvedValueOnce({ ...RESULT, skipped_retire: [{ folder_id: 9, name: "AI-x", of_list_id: null }] });
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    expect(await screen.findByText(/1 more folder went\s+out of date after this preview and was left in\s+place/))
      .toHaveClass("text-warn");
  });

  it("a folder adopted by a hand edit mid-build is reported as left as edited (W30 C2)", async () => {
    apply.mockResolvedValueOnce({ ...RESULT, skipped_adopted: [{ folder_id: 9, name: "AI-x", of_list_id: null }] });
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    expect(await screen.findByText(/1 folder was edited by hand during this build and left as edited/))
      .toHaveClass("text-warn");
  });

  it("the OF mirror says it only adds and counts items left on OF lists (W30 F4)", async () => {
    apply.mockResolvedValueOnce({ ...RESULT, of_stale: 2 });
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    expect(await screen.findByText(/adds only: nothing is removed/)).toBeInTheDocument();
    expect(screen.getByText(/2 items stay in an OnlyFans list/)).toHaveClass("text-warn");
  });

  it("a script card shows its health line and marks the borrowed closer; a clean one shows none", () => {
    const item = (media_id: number, extra: object = {}) => ({ media_id, kind: "photo", manual_order: media_id,
      score: null, tier: "suggestive", closes: false, clothing_state: "lingerie_on", ...extra });
    plan.scripts = [
      { name: "AI-black lingerie · bathroom · Nov 3", source: "script", purpose: "one shoot", size: 3,
        kinds: { photo: 2, video: 1 }, tiers: {}, closes_on_own: 1, solo: false, solo_of: null, change: "new",
        room: "bathroom", health: ["borrowed closer", "sfw → suggestive"],
        items: [item(1), item(2), item(3, { kind: "video", closes: true, borrowed: true })] },
      { name: "AI-black lingerie · bedroom · Nov 3", source: "script", purpose: "one shoot", size: 1,
        kinds: { video: 1 }, tiers: {}, closes_on_own: 1, solo: false, solo_of: null, change: "new",
        room: "bedroom", health: [], items: [item(4, { closes: true })] },
    ];
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    const health = screen.getAllByTestId("script-health");
    expect(health).toHaveLength(1);
    expect(health[0]).toHaveTextContent("borrowed closer · sfw → suggestive");
    expect(health[0]).toHaveClass("text-muted");
    expect(screen.getByText("borrowed")).toBeInTheDocument();
    expect(screen.getByText("closes")).toBeInTheDocument();
  });

  it("keep offers 0 (lanes only) to 20 and sends 0 as 0", async () => {
    apply.mockResolvedValueOnce(RESULT);
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    const select = screen.getByLabelText("Keep as scripts");
    expect(select.querySelectorAll("option")).toHaveLength(21);
    fireEvent.change(select, { target: { value: "0" } });
    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith("acc-1", { keep: 0, solo: false, mirrorToOf: true, topics: [], split: true, expectedRetire: [] }));
  });

  it("topic folders: none ticked by default; ticked ones (Select all / None) go in the build", async () => {
    apply.mockResolvedValueOnce(RESULT);
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    expect(screen.getByText("7 of 10 items have Jev data")).toBeInTheDocument();
    const bikini = screen.getByRole("checkbox", { name: /bikini/ });
    expect(bikini).not.toBeChecked();
    fireEvent.click(screen.getByRole("button", { name: "Select all" }));
    expect(screen.getByRole("checkbox", { name: /spread/ })).toBeChecked();
    expect(screen.queryByRole("checkbox", { name: /feet/ })).toBeNull();
    expect(screen.queryByTestId("ai-folders-feet")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "None" }));
    expect(bikini).not.toBeChecked();
    fireEvent.click(bikini);
    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith("acc-1",
      { keep: 10, solo: false, mirrorToOf: true, topics: ["bikini"], split: true, expectedRetire: [] }));
  });

  it("split by price is on by default; switching it off re-plans and builds unsplit", async () => {
    apply.mockResolvedValueOnce(RESULT);
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    const sw = screen.getByRole("switch", { name: "Split topics by price" });
    expect(sw).toBeChecked();
    expect(plan.planOpts.at(-1)).toMatchObject({ split: true });
    fireEvent.click(sw);
    expect(sw).not.toBeChecked();
    expect(plan.planOpts.at(-1)).toMatchObject({ split: false });
    fireEvent.click(screen.getByRole("checkbox", { name: /bikini/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create 1 folders" }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith("acc-1",
      { keep: 10, solo: false, mirrorToOf: true, topics: ["bikini"], split: false, expectedRetire: [] }));
  });

  it("topic folders without Jev data: the hint shows and the boxes are disabled", () => {
    plan.jevOn = false;
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    expect(screen.getByText(/Needs Jev classification/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /bikini/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Select all" })).toBeDisabled();
  });

  it("the flags pass shows its own failure", async () => {
    plan.flagsReady = false;
    runFlags.mockRejectedValueOnce(new Error("flags busy"));
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Check 6 stills" }));
    await waitFor(() => expect(screen.getByText("flags busy")).toHaveClass("text-err"));
    expect(runFlags).toHaveBeenCalledWith("acc-1");
  });

  it("unchecked stills inform but never block Create", async () => {
    plan.flagsReady = false;
    apply.mockResolvedValueOnce(RESULT);
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    expect(screen.getByText("6 of 10 stills not checked yet")).toBeInTheDocument();
    expect(screen.getByText(/left out of the\s+safe-explicit, \$10 and \$50 folders/)).toBeInTheDocument();
    const create = screen.getByRole("button", { name: "Create 1 folders" });
    expect(create).toBeEnabled();
    fireEvent.click(create);
    expect(await screen.findByText(/Created 1 new/)).toBeInTheDocument();
  });

  it("all checked: no flags box; zero folders: Create disabled", () => {
    plan.noFolders = true;
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    expect(screen.queryByText(/not checked yet/)).toBeNull();
    expect(screen.getByRole("button", { name: "Create 0 folders" })).toBeDisabled();
  });

  it("disables the flags pass while its request is pending", async () => {
    plan.flagsReady = false;
    let finish!: () => void;
    runFlags.mockImplementationOnce(() => new Promise((resolve) => {
      finish = () => resolve({ status: "running", candidates: 6, already: false });
    }));
    renderWithProviders(<VaultAiFoldersModal accountId="acc-1" onClose={() => {}} />);
    const button = screen.getByRole("button", { name: "Check 6 stills" });
    fireEvent.click(button);
    await waitFor(() => expect(button).toBeDisabled());
    fireEvent.click(button);
    expect(runFlags).toHaveBeenCalledTimes(1);
    finish();
    await waitFor(() => expect(button).toBeEnabled());
  });
});

describe("AI folders copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["real folders", (p) => aiFoldersCopy(p).realFolders, "onlyfans", "Creates real folders on this OnlyFans account. Nothing is sent."],
    ["real folders", (p) => aiFoldersCopy(p).realFolders, "privacy", "Creates real folders on this privacy.com.br account. Nothing is sent."],
    ["mirror title", (p) => aiFoldersCopy(p).mirrorTitle, "onlyfans", "Also create these as real folders on OnlyFans, so they show in the OF app and the chat picker"],
    ["mirror title", (p) => aiFoldersCopy(p).mirrorTitle, "privacy", "Also create these as real folders on privacy.com.br, so they show in the privacy.com.br app and the chat picker"],
    ["mirror label", (p) => aiFoldersCopy(p).mirrorLabel, "onlyfans", "Also create on OnlyFans"],
    ["mirror label", (p) => aiFoldersCopy(p).mirrorLabel, "privacy", "Also create on privacy.com.br"],
    ["retire one", (p) => aiFoldersCopy(p).retireOnOf(1), "onlyfans", "1 of them is linked to an OnlyFans list. The list stays on OnlyFans; it is just no longer linked here."],
    ["retire one", (p) => aiFoldersCopy(p).retireOnOf(1), "privacy", "1 of them is linked to a privacy.com.br list. The list stays on privacy.com.br; it is just no longer linked here."],
    ["retire many", (p) => aiFoldersCopy(p).retireOnOf(2), "onlyfans", "2 of them are linked to an OnlyFans list. The list stays on OnlyFans; it is just no longer linked here."],
    ["retire many", (p) => aiFoldersCopy(p).retireOnOf(2), "privacy", "2 of them are linked to a privacy.com.br list. The list stays on privacy.com.br; it is just no longer linked here."],
    ["mirrored", (p) => aiFoldersCopy(p).mirrored(3), "onlyfans", "3 mirrored to OnlyFans as real vault folders (adds only: nothing is removed from an OnlyFans list)."],
    ["mirrored", (p) => aiFoldersCopy(p).mirrored(3), "privacy", "3 mirrored to privacy.com.br as real vault folders (adds only: nothing is removed from a privacy.com.br list)."],
    ["stale one", (p) => aiFoldersCopy(p).stale(1), "onlyfans", "1 item stays in an OnlyFans list this build no longer puts it in — remove on OnlyFans if needed."],
    ["stale one", (p) => aiFoldersCopy(p).stale(1), "privacy", "1 item stays in a privacy.com.br list this build no longer puts it in — remove on privacy.com.br if needed."],
    ["stale many", (p) => aiFoldersCopy(p).stale(2), "onlyfans", "2 items stay in an OnlyFans list this build no longer puts them in — remove on OnlyFans if needed."],
    ["stale many", (p) => aiFoldersCopy(p).stale(2), "privacy", "2 items stay in a privacy.com.br list this build no longer puts them in — remove on privacy.com.br if needed."],
    ["failed", (p) => aiFoldersCopy(p).failed(1), "onlyfans", "1 could not be created on OnlyFans — the folder still exists here, press Rebuild to retry."],
    ["failed", (p) => aiFoldersCopy(p).failed(1), "privacy", "1 could not be created on privacy.com.br — the folder still exists here, press Rebuild to retry."],
    ["internal only", (p) => aiFoldersCopy(p).internalOnly, "onlyfans", "Internal folders only — nothing was written to OnlyFans."],
    ["internal only", (p) => aiFoldersCopy(p).internalOnly, "privacy", "Internal folders only — nothing was written to privacy.com.br."],
    ["confirm label", (p) => aiConfirmLabel({ busy: false, built: true, folders: 3, changes: { create: 0, keep: 0, retire: 2, retire_on_of: 2, retired: [] } as never, platform: p }), "onlyfans", "Rebuild · retire 2 linked to OnlyFans"],
    ["confirm label", (p) => aiConfirmLabel({ busy: false, built: true, folders: 3, changes: { create: 0, keep: 0, retire: 2, retire_on_of: 2, retired: [] } as never, platform: p }), "privacy", "Rebuild · retire 2 linked to privacy.com.br"],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
