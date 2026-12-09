import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { NOTE_MS, NotWiredButton, notWiredText } from "./NotWired";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const notes = () => screen.queryAllByRole("status").map((n) => n.textContent);

describe("NotWired tap notes", () => {
  it("one note on screen: a tap elsewhere closes the last, and it closes itself after NOTE_MS", () => {
    vi.useFakeTimers();
    render(<>
      <NotWiredButton why="pin" label="Pin">P</NotWiredButton>
      <NotWiredButton why="report" label="Report">R</NotWiredButton>
    </>);
    fireEvent.click(screen.getByRole("button", { name: "Pin" }));
    expect(notes()).toEqual([notWiredText("pin")]);
    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    expect(notes()).toEqual([notWiredText("report")]);
    act(() => { vi.advanceTimersByTime(NOTE_MS - 1); });
    expect(notes()).toEqual([notWiredText("report")]);
    act(() => { vi.advanceTimersByTime(1); });
    expect(notes()).toEqual([]);
  });

  it("an unmounted note's owner frees the slot for the next tap", () => {
    const a = render(<NotWiredButton why="pin" label="Pin">P</NotWiredButton>);
    fireEvent.click(screen.getByRole("button", { name: "Pin" }));
    a.unmount();
    render(<NotWiredButton why="report" label="Report">R</NotWiredButton>);
    expect(notes()).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    expect(notes()).toEqual([notWiredText("report")]);
  });

  it("titles with the plain sentence and keeps the code in data-oi-reason", () => {
    render(<NotWiredButton why="priority" platform="fanvue" label="Priority">P</NotWiredButton>);
    const b = screen.getByRole("button", { name: "Priority" });
    expect(b).toHaveAttribute("title", notWiredText("priority", "fanvue"));
    expect(b.getAttribute("title")).not.toMatch(/^not wired/);
    expect(b).toHaveAttribute("data-oi-reason", "not_built:priority");
  });

  it("a note never runs wider than the viewport", () => {
    render(<NotWiredButton why="pin" label="Pin">P</NotWiredButton>);
    fireEvent.click(screen.getByRole("button", { name: "Pin" }));
    expect(screen.getByRole("status").className).toContain("max-w-[calc(100vw-1rem)]");
  });
});
