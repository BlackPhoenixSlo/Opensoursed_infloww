import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { JsonBlock, jsonText } from "./JsonBlock";

const VALUE = { read: { fields: { girth: "thick" } }, jev: { probs: { big: 0.7, huge: null } } };

describe("JsonBlock", () => {
  afterEach(() => { Object.defineProperty(navigator, "clipboard", { configurable: true, value: undefined }); });

  it.each([[null], [undefined]])("renders nothing for %s", (value) => {
    const { container } = render(<JsonBlock label="Rating JSON" value={value} />);
    expect(container.innerHTML).toBe("");
  });

  it("is closed by default and shows the pretty JSON once opened", () => {
    render(<JsonBlock label="Rating JSON" value={VALUE} testId="j" />);
    const box = screen.getByTestId("j") as HTMLDetailsElement;
    expect(box.open).toBe(false);
    fireEvent.click(screen.getByText("Rating JSON"));
    expect(box.querySelector("pre")?.textContent).toBe(jsonText(VALUE));
    expect(jsonText(VALUE)).toContain('\n  "jev": {\n    "probs": {\n      "big": 0.7,\n      "huge": null');
  });

  it("copies the whole JSON", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    render(<JsonBlock label="Rating JSON" value={VALUE} />);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy" })); });
    expect(writeText).toHaveBeenCalledWith(jsonText(VALUE));
  });
});
