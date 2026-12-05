// @vitest-environment-options {"url":"https://example.test/"}
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import { LATEST_DESKTOP_VERSION } from "@/lib/desktopVersion";
import { DesktopUpdateBanner } from "./DesktopUpdateBanner";

const setShell = (version: string, platform = "darwin") => { window.fasttShell = { isDesktop: true, platform, version }; };
const UPDATE = { version: "0.2.10", scripts: { darwin: "/download/Open-Example.command", win32: "/download/Update-Example.ps1" } };

function serve(body: unknown, ok = true) {
  const fetchMock = vi.fn().mockResolvedValue({ ok, json: async () => body });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); delete window.fasttShell; vi.unstubAllGlobals(); });

describe("DesktopUpdateBanner", () => {
  it("reads the host's version.json and gives a Mac the Terminal line to copy", async () => {
    const fetchMock = serve(UPDATE);
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    setShell("0.2.9");
    render(<DesktopUpdateBanner />);
    expect(await screen.findByRole("status")).toHaveTextContent("Desktop update available (v0.2.10)");
    expect(fetchMock).toHaveBeenCalledWith("/download/version.json", { cache: "no-store" });
    fireEvent.click(screen.getByRole("button", { name: "Update to v0.2.10" }));
    const line = `curl -fsSL ${location.origin}/download/Open-Example.command | bash`;
    expect(screen.getByText(line)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("paste it in Terminal");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Copy" })); });
    expect(writeText).toHaveBeenCalledWith(line);
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /download page/ })).toHaveAttribute("href", "/download");
  });

  it("gives Windows the PowerShell line", async () => {
    serve(UPDATE);
    setShell("0.2.6", "win32");
    render(<DesktopUpdateBanner />);
    fireEvent.click(await screen.findByRole("button", { name: "Update to v0.2.10" }));
    expect(screen.getByText(`irm ${location.origin}/download/Update-Example.ps1 | iex`)).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("paste it in PowerShell");
  });

  it("falls back to the Download link when the host has no script for this OS", async () => {
    serve(UPDATE);
    setShell("0.2.6", "linux");
    render(<DesktopUpdateBanner />);
    expect(await screen.findByRole("link", { name: "Download" })).toHaveAttribute("href", "/download");
    expect(screen.queryByRole("button", { name: /Update to/ })).toBeNull();
  });

  it("falls back to the built-in latest version when version.json is missing, and stays closed once closed", async () => {
    serve(null, false);
    setShell("0.1.0");
    render(<DesktopUpdateBanner />);
    expect(await screen.findByRole("status")).toHaveTextContent(`Desktop update available (v${LATEST_DESKTOP_VERSION})`);
    fireEvent.click(screen.getByRole("button", { name: "Close update banner" }));
    expect(screen.queryByRole("status")).toBeNull();
    expect(localStorage.getItem("chatterly:desktop-update-closed")).toBe(LATEST_DESKTOP_VERSION);
    cleanup();
    render(<DesktopUpdateBanner />);
    await act(async () => {});
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("shows again when closed for an earlier version", async () => {
    serve(UPDATE);
    localStorage.setItem("chatterly:desktop-update-closed", "0.2.9");
    setShell("0.2.9");
    render(<DesktopUpdateBanner />);
    expect(await screen.findByRole("status")).toBeInTheDocument();
  });

  it("stays hidden and never fetches on the web or with an unknown shell version; hidden when up to date", async () => {
    const fetchMock = serve(UPDATE);
    render(<DesktopUpdateBanner />);
    cleanup();
    setShell("unknown");
    render(<DesktopUpdateBanner />);
    await act(async () => {});
    expect(fetchMock).not.toHaveBeenCalled();
    cleanup();
    setShell("0.2.10");
    render(<DesktopUpdateBanner />);
    await act(async () => {});
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("status")).toBeNull();
  });
});
