import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { OtherCurrencies } from "./OtherCurrencies";

describe("OtherCurrencies", () => {
  it("shows each non-USD subtotal beside the USD figure, nothing for USD-only", () => {
    const { container, rerender } = render(<OtherCurrencies subs={[{ currency: "USD", cents: 500 }, { currency: "EUR", cents: 261 }]} />);
    expect(container.textContent).toBe("€2.61");
    rerender(<OtherCurrencies subs={[{ currency: "USD", cents: 500 }]} />);
    expect(container.innerHTML).toBe("");
    rerender(<OtherCurrencies subs={undefined} />);
    expect(container.innerHTML).toBe("");
  });
});
