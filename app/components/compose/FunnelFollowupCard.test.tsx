import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, within } from "@testing-library/react";

import { renderWithProviders as render } from "@/test-utils";
import type { FunnelSummary } from "@/hooks/useFunnels";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";

import { FunnelFollowupCard } from "./FunnelFollowupCard";

const FUNNELS: FunnelSummary[] = [
  { id: 1, name: "VIP Upsell", description: "Warm follow-up to PPV", opening_message: "hey", step_count: 3 },
  { id: 2, name: "Quick Check-in", description: null, opening_message: "hi", step_count: 1 },
];

afterEach(cleanup);

describe("FunnelFollowupCard", () => {
  it("shows empty state when no funnels exist and Optional when none selected", () => {
    render(<FunnelFollowupCard funnels={[]} value={null} onChange={vi.fn()} />);
    expect(screen.getByRole("heading", { name: /Funnel follow-up/ })).toBeInTheDocument();
    expect(screen.getByText("Optional")).toBeInTheDocument();
    expect(screen.getByRole("combobox", { name: "Funnel follow-up" })).toHaveTextContent("None (just send the opener)");
    expect(screen.getByText(/No funnels yet/)).toBeInTheDocument();
  });

  it("picks a funnel from the listbox and clears it back to null", () => {
    const onChange = vi.fn();
    const { rerender } = render(<FunnelFollowupCard funnels={FUNNELS} value={null} onChange={onChange} />);

    fireEvent.click(screen.getByRole("combobox", { name: "Funnel follow-up" }));
    const list = screen.getByRole("listbox", { name: "Funnel follow-up" });
    expect(within(list).getByRole("option", { name: /VIP Upsell/ })).toHaveTextContent("3 steps");
    expect(within(list).getByRole("option", { name: /Quick Check-in/ })).toHaveTextContent("1 step");

    fireEvent.click(within(list).getByRole("option", { name: /VIP Upsell/ }));
    expect(onChange).toHaveBeenCalledWith(1);

    rerender(<FunnelFollowupCard funnels={FUNNELS} value={1} onChange={onChange} />);
    expect(screen.getByText("Warm follow-up to PPV")).toBeInTheDocument();
    expect(screen.getByText(/After this opener lands/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Clear funnel" }));
    expect(onChange).toHaveBeenCalledWith(null);
  });

  it.each([false, true])("shows ExtraTag only when labelExtras=%s", (labelExtras) => {
    render(<FunnelFollowupCard funnels={FUNNELS} value={null} onChange={vi.fn()} labelExtras={labelExtras} />);
    expect(screen.queryByTitle(EXTRA_LABEL) !== null).toBe(labelExtras);
  });
});
