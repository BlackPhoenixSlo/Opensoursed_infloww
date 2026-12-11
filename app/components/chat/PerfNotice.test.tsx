import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { PERF_NOTICE, PerfNotice } from "./PerfNotice";

const cap = vi.hoisted(() => ({ on: true, fns: new Set<() => void>() }));
vi.mock("@/lib/perfLog", () => ({
  perfCaptureOn: () => cap.on,
  perfCaptureSubscribe: (fn: () => void) => { cap.fns.add(fn); return () => cap.fns.delete(fn); },
}));
const setCapture = (on: boolean) => act(() => { cap.on = on; cap.fns.forEach((fn) => fn()); });

const notice = () => screen.queryByText(PERF_NOTICE);

beforeEach(() => {
  window.localStorage.clear();
  cap.on = true;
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
  cap.on = false;
  render(<PerfNotice />);
  expect(notice()).toBeNull();
});

it("server turns capture off after mount → hidden; back on → shown", () => {
  render(<PerfNotice />);
  setCapture(false);
  expect(notice()).toBeNull();
  setCapture(true);
  expect(notice()).toBeTruthy();
});

it("storage throwing: still shown, Got it hides it for the session", () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
  render(<PerfNotice />);
  fireEvent.click(screen.getByRole("button", { name: "Got it" }));
  expect(notice()).toBeNull();
});
