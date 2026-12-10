import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";

import { perfIngestOff } from "@/lib/perfLog";
import { PERF_NOTICE, PerfNotice } from "./PerfNotice";

vi.mock("@/lib/perfLog", () => ({ perfIngestOff: vi.fn(() => false) }));

const notice = () => screen.queryByText(PERF_NOTICE);

beforeEach(() => {
  window.localStorage.clear();
  vi.mocked(perfIngestOff).mockReturnValue(false);
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it("shows while capture is on and not dismissed", () => {
  render(<PerfNotice />);
  expect(notice()).toBeTruthy();
});

it("Got it hides it and it stays hidden on remount", () => {
  render(<PerfNotice />);
  fireEvent.click(screen.getByRole("button", { name: "Got it" }));
  expect(notice()).toBeNull();
  cleanup();
  render(<PerfNotice />);
  expect(notice()).toBeNull();
});

it("hidden when capture is off", () => {
  vi.mocked(perfIngestOff).mockReturnValue(true);
  render(<PerfNotice />);
  expect(notice()).toBeNull();
});

it("storage throwing: still shown, Got it hides it for the session", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  render(<PerfNotice />);
  fireEvent.click(screen.getByRole("button", { name: "Got it" }));
  expect(notice()).toBeNull();
});
