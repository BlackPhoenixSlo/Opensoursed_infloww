import { useRef } from "react";
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useHeightVar } from "@/hooks/useHeightVar";

afterEach(() => {
  cleanup();
  document.documentElement.style.removeProperty("--test-h");
});

function Probe({ height, active = true, scoped = false }: { height: number; active?: boolean; scoped?: boolean }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  useHeightVar(barRef, "--test-h", scoped ? hostRef : undefined, active);
  return (
    <div ref={hostRef} data-testid="host">
      <div
        ref={(node) => {
          barRef.current = node;
          if (node) {
            vi.spyOn(node, "getBoundingClientRect").mockReturnValue({
              height, width: 100, top: 0, left: 0, bottom: height, right: 100, x: 0, y: 0, toJSON: () => ({}),
            });
          }
        }}
      />
    </div>
  );
}

describe("useHeightVar", () => {
  it("sets the CSS variable on documentElement and clears it on unmount", () => {
    const { unmount } = render(<Probe height={41.2} />);
    expect(document.documentElement.style.getPropertyValue("--test-h")).toBe("42px");
    unmount();
    expect(document.documentElement.style.getPropertyValue("--test-h")).toBe("");
  });

  it("scopes the CSS variable to targetRef when provided", () => {
    const { getByTestId } = render(<Probe height={88} scoped />);
    expect(getByTestId("host").style.getPropertyValue("--test-h")).toBe("88px");
    expect(document.documentElement.style.getPropertyValue("--test-h")).toBe("");
  });

  it("removes the CSS variable when active becomes false", () => {
    const { rerender } = render(<Probe height={50} active />);
    expect(document.documentElement.style.getPropertyValue("--test-h")).toBe("50px");
    rerender(<Probe height={50} active={false} />);
    expect(document.documentElement.style.getPropertyValue("--test-h")).toBe("");
  });
});
