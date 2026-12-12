import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import BootSkeleton from "@/components/shell/BootSkeleton";

describe("BootSkeleton on a cold boot (nav data not primed yet)", () => {
  it("loads the nav labels and shows the page's sidebar label as the header", async () => {
    render(<BootSkeleton pathname="/creators" />);
    expect((await screen.findByRole("heading", { level: 1 })).textContent).toBe("Manage creators");
  });
});
