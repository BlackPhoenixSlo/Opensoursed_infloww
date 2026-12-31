import { foldersButtonTitle } from "@/components/vault/VaultExtrasTools";
import { BRAND_NAME } from "@/lib/brand";
import { copyPlatformName, type Platform } from "@/lib/platform";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen } from "@testing-library/react";

import { renderWithProviders } from "@/test-utils";

vi.mock("@/components/AiKeyNotice", () => ({ AiKeyNotice: () => null }));

import VaultExtrasTools from "./VaultExtrasTools";

const sweep = { status: undefined, progress: null, running: false, busy: false, start: async () => null };

function renderTools(
  plan: { undescribed: number; restage: number },
  collect: { isCollecting?: boolean; collectPaused?: boolean; totalSeen?: number | null;
             onCollectAnswer?: (a: "continue" | "stop") => void } = {},
) {
  const onDescribeAll = vi.fn();
  renderWithProviders(
    <VaultExtrasTools
      accountId="1000001" isCollecting={collect.isCollecting ?? false}
      collectPaused={collect.collectPaused} totalSeen={collect.totalSeen ?? null} cachedCount={10}
      onCollect={() => {}} onCollectAnswer={collect.onCollectAnswer} onDescribeAll={onDescribeAll} describeSweep={sweep}
      describeText={{ label: "", title: "" }} describeStopped={null} harvestSweep={sweep}
      plan={plan as never} capped={false} capReason="" needsReview={0} setNeedsReview={() => {}}
      flagsReviewOpen={false} onOpen={() => {}} removeAllowed download={{ label: "Download full vault", reason: "", onStart: () => {} }}
    />,
  );
  return onDescribeAll;
}

const max = () => screen.getByLabelText("Max items to describe") as HTMLInputElement;

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

describe("describe Max", () => {
  it("defaults to 2000: counts show the cap, the title says why, the press carries it", () => {
    const onDescribeAll = renderTools({ undescribed: 20000, restage: 300 });
    expect(max().value).toBe("2000");
    const all = screen.getByRole("button", { name: "Describe all (2000)" });
    expect(all.title).toMatch(/describes the 2000 highest-priority items/);
    const rescan = screen.getByRole("button", { name: "Re-scan old (300)" });
    expect(rescan.title).not.toMatch(/highest-priority/);
    fireEvent.click(all);
    fireEvent.click(rescan);
    expect(onDescribeAll.mock.calls).toEqual([["new", 2000], ["restage", 2000]]);
  });

  it("an edit persists; empty = all once the field is left", () => {
    const onDescribeAll = renderTools({ undescribed: 20000, restage: 300 });
    fireEvent.change(max(), { target: { value: "100" } });
    expect(window.localStorage.getItem("vaultDescribeLimit")).toBe("100");
    expect(screen.getByRole("button", { name: "Re-scan old (100)" })).toBeInTheDocument();
    fireEvent.change(max(), { target: { value: "" } });
    fireEvent.blur(max());
    expect(window.localStorage.getItem("vaultDescribeLimit")).toBe("");
    fireEvent.click(screen.getByRole("button", { name: "Describe all (20000)" }));
    expect(onDescribeAll).toHaveBeenLastCalledWith("new", 0);
  });

  it.each(["", "0"])("Max retyped through %j is not stored as all until the field is left", (all) => {
    window.localStorage.setItem("vaultDescribeLimit", "75");
    renderTools({ undescribed: 20000, restage: 0 });
    fireEvent.change(max(), { target: { value: all } });
    expect(max().value).toBe(all);
    expect(screen.getByRole("button", { name: "Describe all (20000)" })).toBeInTheDocument();
    expect(window.localStorage.getItem("vaultDescribeLimit")).toBe("75");
    cleanup();
    renderTools({ undescribed: 20000, restage: 0 });
    expect(max().value).toBe("75");
    fireEvent.change(max(), { target: { value: all } });
    fireEvent.blur(max());
    expect(window.localStorage.getItem("vaultDescribeLimit")).toBe(all);
    expect(max().value).toBe(all);
  });

  it("reads the stored value on open", () => {
    window.localStorage.setItem("vaultDescribeLimit", "50");
    renderTools({ undescribed: 20000, restage: 0 });
    expect(max().value).toBe("50");
    expect(screen.getByRole("button", { name: "Describe all (50)" })).toBeInTheDocument();
  });

  it("switching windows with Max cleared stores nothing; leaving the field does", () => {
    window.localStorage.setItem("vaultDescribeLimit", "75");
    renderTools({ undescribed: 20000, restage: 0 });
    max().focus();
    fireEvent.change(max(), { target: { value: "" } });
    fireEvent.blur(max());
    expect(document.activeElement).toBe(max());
    expect(window.localStorage.getItem("vaultDescribeLimit")).toBe("75");
    act(() => max().blur());
    expect(window.localStorage.getItem("vaultDescribeLimit")).toBe("");
  });
});

describe("describe Max, one stored copy", () => {
  it("another window's edit shows here, and a reload reads it", () => {
    renderTools({ undescribed: 20000, restage: 0 });
    window.localStorage.setItem("vaultDescribeLimit", "75");
    fireEvent(window, new StorageEvent("storage", { key: "vaultDescribeLimit", storageArea: window.localStorage }));
    expect(max().value).toBe("75");
    cleanup();
    renderTools({ undescribed: 20000, restage: 0 });
    expect(max().value).toBe("75");
  });
});

describe("paused collect", () => {
  const plan = { undescribed: 0, restage: 0 };

  it("asks with the count; Continue / Stop answer", () => {
    const onCollectAnswer = vi.fn();
    renderTools(plan, { isCollecting: true, collectPaused: true, totalSeen: 2030, onCollectAnswer });
    expect(screen.getByTestId("vault-collect-paused")).toHaveTextContent("Collected 2030 · continue collecting?");
    expect(screen.getByText(/collect paused 2030/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop" }));
    expect(onCollectAnswer.mock.calls).toEqual([["continue"], ["stop"]]);
  });

  it("a restricted chatter (no totals) still gets the prompt", () => {
    renderTools(plan, { isCollecting: true, collectPaused: true, totalSeen: null, onCollectAnswer: vi.fn() });
    expect(screen.getByTestId("vault-collect-paused")).toHaveTextContent("Collect paused · continue collecting?");
  });

  it.each([
    ["walking", { isCollecting: true, collectPaused: false, totalSeen: 500 }, /collecting… 500/],
    ["finished", { isCollecting: false, collectPaused: false }, /10 cached/],
  ])("no prompt while %s", (_, c, line) => {
    renderTools(plan, { ...c, onCollectAnswer: vi.fn() });
    expect(screen.queryByTestId("vault-collect-paused")).toBeNull();
    expect(screen.getByText(line)).toBeInTheDocument();
  });
});

describe("Inflowwww folders", () => {
  it("opens the folders editor; off for a restricted chatter", () => {
    const onOpen = vi.fn();
    const props = {
      accountId: "1000001", isCollecting: false, totalSeen: null, cachedCount: 0, onCollect: () => {},
      onDescribeAll: () => {}, describeSweep: sweep, describeText: { label: "", title: "" }, describeStopped: null,
      harvestSweep: sweep, plan: undefined, capped: false, capReason: "", needsReview: 0, setNeedsReview: () => {},
      flagsReviewOpen: false, onOpen, removeAllowed: true, download: { label: "Download full vault", reason: "", onStart: () => {} },
    };
    const { rerender } = renderWithProviders(<VaultExtrasTools {...props} />);
    fireEvent.click(screen.getByRole("button", { name: "Inflowwww folders" }));
    expect(onOpen).toHaveBeenCalledWith("folders");
    rerender(<VaultExtrasTools {...props} foldersAllowed={false} />);
    expect(screen.getByRole("button", { name: "Inflowwww folders" })).toBeDisabled();
  });
});

describe("Extras folders copy names the Creator's platform", () => {
  it.each<[string, (p: string) => string, Platform, string]>([
    ["allowed", (p) => foldersButtonTitle(true, p), "onlyfans", `Open and edit ${BRAND_NAME}'s own folders (AI, Feet pack, yours), on OnlyFans or not. Edits stay in ${BRAND_NAME}.`],
    ["allowed", (p) => foldersButtonTitle(true, p), "privacy", `Open and edit ${BRAND_NAME}'s own folders (AI, Feet pack, yours), on privacy.com.br or not. Edits stay in ${BRAND_NAME}.`],
    ["restricted", (p) => foldersButtonTitle(false, p), "onlyfans", "Your access is limited to assigned OnlyFans folders."],
    ["restricted", (p) => foldersButtonTitle(false, p), "privacy", "Your access is limited to assigned privacy.com.br folders."],
  ])("%s on %s", (_name, text, p, want) => {
    expect(text(copyPlatformName(p))).toBe(want);
  });
});

describe("Vault tools panel", () => {
  const baseProps = {
    accountId: "1000001", isCollecting: false, totalSeen: null, cachedCount: 10, onCollect: () => {},
    onDescribeAll: () => {}, describeSweep: sweep, describeText: { label: "", title: "" }, describeStopped: null,
    harvestSweep: sweep, plan: undefined, capped: false, capReason: "", needsReview: 0, setNeedsReview: () => {},
    flagsReviewOpen: false, onOpen: () => {}, removeAllowed: true,
    download: { label: "Download full vault", reason: "", onStart: () => {} },
  };

  it("renders inline (no dialog, no scroll lock) and keeps the settings behind one More toggle", () => {
    renderWithProviders(
      <VaultExtrasTools {...baseProps} settings={<p data-testid="settings-probe">switches</p>} />,
    );
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.style.overflowY).toBe("");
    expect(screen.getByTestId("vault-tools")).toContainElement(screen.getByRole("button", { name: "Harvest OF" }));
    const more = screen.getByRole("button", { name: "More settings" });
    expect(more).toHaveTextContent("More");
    expect(screen.queryByTestId("settings-probe")).toBeNull();
    fireEvent.click(more);
    expect(more).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("settings-probe")).toBeInTheDocument();
  });

  it("no settings → no More button", () => {
    renderWithProviders(<VaultExtrasTools {...baseProps} />);
    expect(screen.queryByRole("button", { name: "More settings" })).toBeNull();
  });
});
