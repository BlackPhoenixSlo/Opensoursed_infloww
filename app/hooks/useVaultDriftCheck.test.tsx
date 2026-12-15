import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { VaultSyncToast } from "@/components/vault/VaultSyncToast";
import { DRIFT_DONE_MS, useVaultDriftCheck } from "@/hooks/useVaultDriftCheck";
import { relay } from "@/lib/relay";

function Harness({
  accountId,
  enabled,
  activeFolderId = null,
}: {
  accountId: string | null;
  enabled: boolean;
  activeFolderId?: number | null;
}) {
  const phase = useVaultDriftCheck({ accountId, enabled, activeFolderId });
  return <VaultSyncToast phase={phase} />;
}

function wrap(qc: QueryClient, ui: React.ReactElement) {
  return <QueryClientProvider client={qc}>{ui}</QueryClientProvider>;
}

describe("useVaultDriftCheck", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("stays silent when check reports no drift", async () => {
    const qc = new QueryClient();
    const post = vi.spyOn(relay, "post").mockResolvedValueOnce({ checked: true, drifted: false });
    render(wrap(qc, <Harness accountId="acc1" enabled activeFolderId={101} />));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][0]).toBe("/admin/vault-ai/check-drift?account_id=acc1&of_folder_id=101");
    expect(screen.queryByTestId("vault-sync-toast")).toBeNull();
  });

  it("shows syncing toast, repairs, invalidates cache, and auto-dismisses", async () => {
    const qc = new QueryClient();
    const invalidate = vi.spyOn(qc, "invalidateQueries");
    let finishRepair!: (v: unknown) => void;
    const post = vi.spyOn(relay, "post")
      .mockResolvedValueOnce({ checked: true, drifted: true, drifted_folders: [101] })
      .mockImplementationOnce(() => new Promise((r) => { finishRepair = r; }));

    render(wrap(qc, <Harness accountId="acc1" enabled activeFolderId={101} />));

    await waitFor(() =>
      expect(screen.getByText("Updating vault cache… getting new content…")).toBeInTheDocument(),
    );
    expect(post.mock.calls[1][0]).toBe("/admin/vault-ai/check-drift?account_id=acc1&of_folder_id=101&repair=1");

    vi.useFakeTimers();
    await act(async () => {
      finishRepair({ repaired: true, new: 3, seen: 50, folders_repaired: [101] });
      await Promise.resolve();
    });

    expect(screen.getByText("Vault cache updated")).toBeInTheDocument();
    expect(invalidate).toHaveBeenCalled();

    await act(async () => {
      vi.advanceTimersByTime(DRIFT_DONE_MS + 50);
    });
    expect(screen.queryByTestId("vault-sync-toast")).toBeNull();
  });

  it("does not announce completed repair when incomplete folders remain", async () => {
    const qc = new QueryClient();
    vi.spyOn(relay, "post")
      .mockResolvedValueOnce({ checked: true, drifted: true, drifted_folders: [101] })
      .mockResolvedValueOnce({ repaired: false, new: 0, seen: 0, folders_repaired: [], incomplete_folders: [101] });
    render(wrap(qc, <Harness accountId="acc1" enabled activeFolderId={101} />));
    await waitFor(() => expect(screen.queryByTestId("vault-sync-toast")).toBeNull());
  });

  it("does not run when disabled", () => {
    const qc = new QueryClient();
    const post = vi.spyOn(relay, "post").mockResolvedValue({ checked: true, drifted: false });
    render(wrap(qc, <Harness accountId="acc1" enabled={false} />));
    expect(post).not.toHaveBeenCalled();
  });
});
