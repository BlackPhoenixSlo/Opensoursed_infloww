import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi, type Mock } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const shown = vi.hoisted(() => [] as { text: string; loading: boolean }[]);
vi.mock("@/lib/relay", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/relay")>()),
  relay: { get: vi.fn(), put: vi.fn(async () => ({ ok: true })) },
}));
vi.mock("@/components/automations/RawJsonModal", () => ({
  RawJsonModal: ({ text, onText, status, onSave, onClose }: { text: string; onText: (t: string) => void; status?: ReactNode; onSave: () => void; onClose: () => void }) => {
    shown.push({ text, loading: !!status });
    return (
      <>
        <textarea aria-label="json" value={text} onChange={(e) => onText(e.target.value)} />
        <button onClick={onSave}>Save</button>
        <button onClick={onClose}>Close</button>
        <div data-testid="status">{status}</div>
      </>
    );
  },
}));

import { relay } from "@/lib/relay";
import { EditRawJsonButton } from "./JsonConfigModal";

const KEY = ["raw-json-config", "nudge-config", "a1"];
const box = () => screen.getByLabelText<HTMLTextAreaElement>("json");

function open() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><EditRawJsonButton surface="nudge-config" accountId="a1" /></QueryClientProvider>);
  fireEvent.click(screen.getByRole("button", { name: "Edit raw JSON" }));
  return qc;
}

afterEach(() => {
  cleanup();
  shown.length = 0;
  vi.clearAllMocks();
});

describe("raw config box, one copy of the config (NDC2)", () => {
  it("shows the fetched config in the render it lands in, and follows a newer one until edited", async () => {
    (relay.get as Mock).mockResolvedValue({ config: { v: 1 } });
    const qc = open();
    await waitFor(() => expect(JSON.parse(box().value)).toEqual({ v: 1 }));
    expect(shown.filter((s) => !s.loading && s.text === "")).toEqual([]);
    act(() => { qc.setQueryData(KEY, { config: { v: 2 } }); });
    await waitFor(() => expect(JSON.parse(box().value)).toEqual({ v: 2 }));
  });

  it("a refetch never replaces an edit, emptied box included, and Save sends the edit", async () => {
    (relay.get as Mock).mockResolvedValue({ config: { v: 1 } });
    const qc = open();
    await waitFor(() => expect(JSON.parse(box().value)).toEqual({ v: 1 }));
    fireEvent.change(box(), { target: { value: "" } });
    act(() => { qc.setQueryData(KEY, { config: { v: 2 } }); });
    await waitFor(() => expect(qc.getQueryData(KEY)).toEqual({ config: { v: 2 } }));
    expect(box().value).toBe("");
    fireEvent.change(box(), { target: { value: '{"v":9}' } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(relay.put).toHaveBeenCalledWith("/admin/nudge-config", { account_id: "a1", config: { v: 9 } }, { cellAccountId: "a1" }));
  });

  async function reopenAfterV1(answer: () => Promise<unknown>) {
    (relay.get as Mock).mockResolvedValueOnce({ config: { v: 1 } }).mockImplementationOnce(answer);
    open();
    await waitFor(() => expect(JSON.parse(box().value)).toEqual({ v: 1 }));
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    shown.length = 0;
    fireEvent.click(screen.getByRole("button", { name: "Edit raw JSON" }));
  }

  it("reopened after the server changed: loading until the new config lands, the old one is never shown", async () => {
    let land!: (v: unknown) => void;
    await reopenAfterV1(() => new Promise((r) => { land = r; }));
    expect(screen.getByTestId("status")).toHaveTextContent("Loading current config…");
    await waitFor(() => expect(relay.get).toHaveBeenCalledTimes(2));
    await act(async () => { land({ config: { v: 2 } }); });
    await waitFor(() => expect(JSON.parse(box().value)).toEqual({ v: 2 }));
    expect(screen.getByTestId("status")).toBeEmptyDOMElement();
    expect(shown.filter((s) => (s.loading ? s.text !== "" : JSON.parse(s.text).v !== 2))).toEqual([]);
  });

  it("reopened and the read fails: the error is shown, not the old config as editable", async () => {
    await reopenAfterV1(() => Promise.reject(new Error("down")));
    await waitFor(() => expect(screen.getByTestId("status")).toHaveTextContent("Couldn't load this config."));
    expect(shown.filter((s) => !s.loading)).toEqual([]);
  });
});
