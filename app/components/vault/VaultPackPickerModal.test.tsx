import { packCopy } from "@/components/vault/VaultPackPickerModal";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";

const extra = vi.hoisted(() => ({ candidates: [] as Record<string, unknown>[], none: false, only: false }));

vi.mock("@/hooks/useVaultCache", () => ({
  mirrorFullSrc: (a: string, m: number) => `/img/${a}/${m}`,
  savePackTriage: vi.fn(),
  publishFolderToOf: vi.fn(),
  usePackCandidates: () => ({
    isLoading: false,
    error: null,
    data: {
      category: "feet",
      rungs: ["tease", "nude", "nude-body"],
      folders: [
        { rung: "tease", name: "feet-tease", folder_id: 11, count: 2, of_list_id: null },
        { rung: "nude", name: "feet-nude", folder_id: 12, count: 1, of_list_id: null },
        { rung: "nude-body", name: "feet-body", folder_id: null, count: 0, of_list_id: null },
      ],
      candidates: extra.none ? [] : extra.only ? extra.candidates : [
        { media_id: 1, kind: "photo", rung: null, suggested: null, tier: null, score: 0.3, description: "one" },
        { media_id: 2, kind: "photo", rung: null, suggested: "nude-body", tier: 10, score: 0.9, description: "two" },
        { media_id: 3, kind: "photo", rung: null, suggested: "nude", tier: 0, score: 0.8, description: "three" },
        ...extra.candidates,
      ],
      filed: 0,
    },
  }),
}));

import VaultPackPickerModal from "@/components/vault/VaultPackPickerModal";
import { publishFolderToOf, savePackTriage } from "@/hooks/useVaultCache";
import { renderWithProviders } from "@/test-utils";

const save = savePackTriage as unknown as Mock;
const publish = publishFolderToOf as unknown as Mock;

beforeEach(() => {
  vi.stubGlobal("IntersectionObserver", class { observe() {} disconnect() {} });
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks(); extra.candidates = []; extra.none = false; extra.only = false; });

function mount() {
  const onClose = vi.fn();
  renderWithProviders(<VaultPackPickerModal accountId="acc-1" onClose={onClose} />);
  return onClose;
}
const btn = (name: string | RegExp) => screen.getByRole("button", { name });
const ruleOne = () => fireEvent.click(within(screen.getByText("one").parentElement!).getByRole("button", { name: "tease" }));

describe("VaultPackPickerModal with unsaved verdicts", () => {
  it("Done is off and Escape does nothing; the × still closes", () => {
    const onClose = mount();
    expect(btn("Done")).not.toBeDisabled();
    ruleOne();
    expect(btn("Save 1")).not.toBeDisabled();
    expect(btn("Done")).toBeDisabled();
    expect(btn("Done")).toHaveAttribute("title", "Save or discard first");
    fireEvent.click(btn("Done"));
    fireEvent.keyDown(document, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.click(btn("Close"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("a failed Save says so in the status bar and keeps the verdicts to retry", async () => {
    save.mockRejectedValueOnce(new Error("relay down"));
    mount();
    ruleOne();
    fireEvent.click(btn("Save 1"));
    await waitFor(() => expect(screen.getByText("save failed: relay down")).toBeInTheDocument());
    expect(screen.getByText("save failed: relay down")).toHaveClass("text-err");
    expect(save).toHaveBeenCalledWith("acc-1", "feet", [{ media_id: 1, rung: "tease" }]);
    expect(btn("Save 1")).not.toBeDisabled();
  });
});

describe("VaultPackPickerModal Publish to OF", () => {
  it("asks first; Cancel sends nothing, Publish sends one request per stocked rung", async () => {
    publish.mockImplementation(async (_a: string, folderId: number) => ({
      folder_id: folderId, name: `f${folderId}`, of_list_id: 900 + folderId, created: true, pushed: 1, synced: 1,
      stale_on_of: [],
    }));
    mount();
    fireEvent.click(btn("Publish to OF (2)"));
    const ask = await screen.findByRole("dialog", { name: "Create 2 REAL folder(s) in the OnlyFans vault?" });
    expect(ask).toHaveTextContent("feet-tease — 2 items");
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    expect(publish).not.toHaveBeenCalled();

    fireEvent.click(btn("Publish to OF (2)"));
    fireEvent.click(within(await screen.findByRole("dialog", { name: /REAL folder/ })).getByRole("button", { name: "Publish" }));
    await waitFor(() => expect(publish).toHaveBeenCalledTimes(2));
    expect(publish.mock.calls).toEqual([["acc-1", 11], ["acc-1", 12]]);
    await waitFor(() => expect(screen.getByText(/f11 → OF list 911/)).toBeInTheDocument());
  });
});

describe("VaultPackPickerModal per-rung publish", () => {
  it("is off while verdicts are unsaved, with the same reason as the bulk button", () => {
    mount();
    const rung = () => screen.getAllByRole("button", { name: "publish to OF" })[0];
    expect(rung()).not.toBeDisabled();
    ruleOne();
    expect(rung()).toBeDisabled();
    expect(rung()).toHaveAttribute("title", "Save your verdicts first — publish ships the saved shelf");
    fireEvent.click(rung());
    expect(publish).not.toHaveBeenCalled();
  });

  it("says how many clips it left out", async () => {
    publish.mockResolvedValueOnce({
      folder_id: 12, name: "feet-nude", of_list_id: 912, created: true, pushed: 1, synced: 1,
      skipped_unsafe: [], skipped_videos: [7], stale_on_of: [],
    });
    mount();
    fireEvent.click(screen.getAllByRole("button", { name: "publish to OF" })[1]);
    await waitFor(() => expect(screen.getByText(/1 skipped \(videos: a pack is photos only/)).toBeInTheDocument());
    expect(publish).toHaveBeenCalledWith("acc-1", 12);
  });
});

describe("VaultPackPickerModal keys", () => {
  const tile = (id: number) => document.querySelector<HTMLElement>(`[data-pack-tile="${id}"]`)!;

  it("first tile focused; Enter confirms a suggestion, x rejects, 2 files; Save sends only those", async () => {
    save.mockResolvedValue({ category: "feet", saved: 3, rejected: 1, folders: [] });
    mount();
    expect(tile(1)).toHaveAttribute("aria-current", "true");
    expect(tile(2)).toHaveTextContent("nude-body?");
    expect(tile(2)).toHaveTextContent("$10");
    const key = (k: string) => fireEvent.keyDown(document.activeElement ?? document.body, { key: k });
    screen.getByRole("dialog").focus();
    key("j");
    expect(tile(2)).toHaveAttribute("aria-current", "true");
    key("Enter");
    expect(tile(3)).toHaveAttribute("aria-current", "true");
    key("x");
    key("2");
    expect(btn("Save 3")).not.toBeDisabled();
    fireEvent.click(btn("Save 3"));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save).toHaveBeenCalledWith("acc-1", "feet", [
      { media_id: 1, rung: "nude" }, { media_id: 2, rung: "nude-body" }, { media_id: 3, rung: null },
    ]);
  });

  it("a key typed while the Publish confirm is open does nothing to the grid", async () => {
    mount();
    fireEvent.click(btn("Publish to OF (2)"));
    const ask = await screen.findByRole("dialog", { name: /REAL folder/ });
    fireEvent.keyDown(within(ask).getByRole("button", { name: "Cancel" }), { key: "1" });
    expect(screen.getByRole("button", { name: "Saved", hidden: true })).toBeDisabled();
  });
});

describe("VaultPackPickerModal Jev free guard", () => {
  it("a Jev tile whose body is not free-safe has its free rung disabled and a Jev badge; other rungs stay", () => {
    extra.candidates = [{ media_id: 5, kind: "photo", rung: null, suggested: null, tier: null, score: 0.7,
      description: "five", jev: true, free_ok: false }];
    mount();
    const five = document.querySelector<HTMLElement>('[data-pack-tile="5"]')!;
    expect(five).toHaveTextContent("Jev");
    expect(within(five).getByRole("button", { name: "tease" })).toBeDisabled();
    expect(within(five).getByRole("button", { name: "nude" })).not.toBeDisabled();
    const one = document.querySelector<HTMLElement>('[data-pack-tile="1"]')!;
    expect(within(one).getByRole("button", { name: "tease" })).not.toBeDisabled();
  });

  it("a clip filed before photos-only: only its own rung (to unfile it) and reject are pressable", () => {
    extra.candidates = [{ media_id: 9, kind: "video", rung: "nude", suggested: null, tier: 0, score: 0,
      description: "nine", jev: false, free_ok: true }];
    mount();
    fireEvent.click(screen.getByRole("radio", { name: "all" }));
    const nine = document.querySelector<HTMLElement>('[data-pack-tile="9"]')!;
    expect(within(nine).getByRole("button", { name: "tease" })).toBeDisabled();
    expect(within(nine).getByRole("button", { name: "body" })).toBeDisabled();
    expect(within(nine).getByRole("button", { name: "body" })).toHaveAttribute("title", expect.stringMatching(/photos only/));
    expect(within(nine).getByRole("button", { name: "nude" })).not.toBeDisabled();
    expect(within(nine).getByRole("button", { name: "Reject" })).not.toBeDisabled();
  });
});

describe("VaultPackPickerModal empty", () => {
  it("no candidates: says Jev checks new photos automatically", () => {
    extra.none = true;
    mount();
    expect(screen.getByText("No feet photos from Jev yet: it checks new photos automatically.")).toBeInTheDocument();
  });
});

describe("VaultPackPickerModal preselect", () => {
  const tick = (id: number) => document.querySelector<HTMLInputElement>(`[data-pack-tick="${id}"]`);

  it("preselected tiles arrive ticked; untick drops one; File N files the ticked at their suggestion", async () => {
    save.mockResolvedValue({ category: "feet", saved: 2, rejected: 0, folders: [] });
    extra.candidates = [
      { media_id: 6, kind: "photo", rung: null, suggested: "tease", tier: 0, score: 0.7, description: "six",
        jev: true, free_ok: true, preselect: true },
      { media_id: 7, kind: "photo", rung: null, suggested: "nude", tier: 0, score: 0.65, description: "seven",
        jev: true, free_ok: true, preselect: true },
      { media_id: 8, kind: "photo", rung: null, suggested: "nude-body", tier: 10, score: 0.9, description: "eight",
        jev: true, free_ok: true, preselect: true },
    ];
    mount();
    expect(tick(6)).toBeChecked();
    expect(tick(7)).toBeChecked();
    expect(tick(8)).toBeChecked();
    expect(tick(2)).not.toBeChecked();
    expect(tick(1)).toBeNull();
    expect(btn("File 3 preselected")).not.toBeDisabled();
    fireEvent.click(tick(8)!);
    expect(tick(8)).not.toBeChecked();
    fireEvent.click(tick(2)!);
    fireEvent.click(btn("File 3 preselected"));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save).toHaveBeenCalledWith("acc-1", "feet", [
      { media_id: 2, rung: "nude-body" }, { media_id: 6, rung: "tease" }, { media_id: 7, rung: "nude" },
    ]);
  });

  it("possible tiles are labelled and arrive unticked; ticking one files it on its suggestion", async () => {
    save.mockResolvedValue({ category: "feet", saved: 2, rejected: 0, folders: [] });
    extra.candidates = [
      { media_id: 6, kind: "photo", rung: null, suggested: "tease", tier: 0, score: 0.7, description: "six",
        jev: true, free_ok: true, preselect: true, possible: false },
      { media_id: 9, kind: "photo", rung: null, suggested: "nude", tier: 0, score: 0.4, description: "nine",
        jev: true, free_ok: true, preselect: false, possible: true },
    ];
    mount();
    const label = document.querySelector(`[data-pack-possible="9"]`);
    expect(label).toHaveTextContent("possible");
    expect(document.querySelector(`[data-pack-possible="6"]`)).toBeNull();
    expect(tick(9)).not.toBeChecked();
    expect(btn("File 1 preselected")).not.toBeDisabled();
    fireEvent.click(tick(9)!);
    fireEvent.click(btn("File 2 preselected"));
    await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
    expect(save).toHaveBeenCalledWith("acc-1", "feet", [{ media_id: 6, rung: "tease" }, { media_id: 9, rung: "nude" }]);
  });

  it("a possible-only queue says so on undecided, never as preselected", () => {
    extra.only = true;
    extra.candidates = [
      { media_id: 9, kind: "photo", rung: null, suggested: "nude", tier: 0, score: 0.4, description: "nine",
        jev: true, free_ok: true, preselect: false, possible: true },
    ];
    mount();
    expect(screen.getByTestId("pack-fallback-notice")).toHaveTextContent(
      "No unfiled confident feet photos — showing Jev's likelier guesses (score ≥ .3), unticked: check each. " +
        "Rejects are not remembered.",
    );
    expect(tick(9)).not.toBeChecked();
    fireEvent.click(tick(9)!);
    expect(tick(9)!.closest("label")).toHaveAttribute("title", 'Ticked by you: "File preselected" puts it on nude');
    expect(screen.queryByText(/Jev sure/)).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "all" }));
    expect(screen.queryByTestId("pack-fallback-notice")).toBeNull();
  });

  it("a confident one in the queue: no fallback notice", () => {
    extra.candidates = [
      { media_id: 6, kind: "photo", rung: null, suggested: "tease", tier: 0, score: 0.7, description: "six",
        jev: true, free_ok: true, preselect: true, possible: false },
      { media_id: 9, kind: "photo", rung: null, suggested: "nude", tier: 0, score: 0.4, description: "nine",
        jev: true, free_ok: true, preselect: false, possible: true },
    ];
    mount();
    expect(screen.queryByTestId("pack-fallback-notice")).toBeNull();
  });

  it("no preselect in the queue: no File button", () => {
    mount();
    expect(screen.queryByRole("button", { name: /preselected/ })).toBeNull();
  });
});

describe("Pack picker copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["publish title", (p) => packCopy(p).create(2), "onlyfans", "Create 2 real folder(s) in the OnlyFans vault"],
    ["publish title", (p) => packCopy(p).create(2), "privacy", "Create 2 real folder(s) in the privacy.com.br vault"],
    ["footer", (p) => packCopy(p).nothingUntil, "onlyfans", "Nothing is written until Save, and nothing reaches OnlyFans until Publish."],
    ["footer", (p) => packCopy(p).nothingUntil, "privacy", "Nothing is written until Save, and nothing reaches privacy.com.br until Publish."],
    ["confirm", (p) => packCopy(p).ask(2), "onlyfans", "Create 2 REAL folder(s) in the OnlyFans vault?"],
    ["confirm", (p) => packCopy(p).ask(2), "privacy", "Create 2 REAL folder(s) in the privacy.com.br vault?"],
    ["row title", (p) => packCopy(p).one, "onlyfans", "Create this as a REAL folder in the OnlyFans vault"],
    ["row title", (p) => packCopy(p).one, "privacy", "Create this as a REAL folder in the privacy.com.br vault"],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});
