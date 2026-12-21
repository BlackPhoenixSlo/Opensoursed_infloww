import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen } from "@testing-library/react";

let mockChatter: { chatter_id: string; username: string } | null = null;
let mockUser: { user_id: string; username: string } | null = { user_id: "u1", username: "owner" };
vi.mock("@/contexts/ChatterContext", () => ({ useOptionalChatter: () => ({ chatter: mockChatter }) }));
vi.mock("@/contexts/UserContext", () => ({ useOptionalUser: () => ({ user: mockUser }) }));

import { renderWithProviders } from "@/test-utils";
import AboutTab from "@/components/settings/AboutTab";
import { version } from "@/package.json";

let fetchSpy: ReturnType<typeof vi.fn>;

beforeEach(() => {
  fetchSpy = vi.fn(async () => new Response("{}", { status: 404 }));
  vi.stubGlobal("fetch", fetchSpy);
});
const shell = window as Window & { fasttShell?: { isDesktop: boolean } };
afterEach(() => {
  cleanup();
  mockChatter = null;
  mockUser = { user_id: "u1", username: "owner" };
  vi.unstubAllGlobals();
  delete shell.fasttShell;
});

describe("AboutTab", () => {
  it("is headed \"About\" and makes no request", () => {
    renderWithProviders(<AboutTab />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent(/^About$/);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it("shows \"Version \" plus the app's package.json version", () => {
    renderWithProviders(<AboutTab />);
    expect(screen.getByText(`Version ${version}`, { exact: true })).toBeInTheDocument();
  });

  it("asks for the admin password before loading dashboards from About", async () => {
    fetchSpy.mockImplementation(async (path: string, init?: RequestInit) => {
      if (init?.method === "POST") {
        expect(path).toBe("/auth/system-diagnostics");
        expect(JSON.parse(String(init.body))).toEqual({ password: "example" });
        return Response.json({ ok: true });
      }
      expect(path).toBe("/auth/system-diagnostics?hours=1");
      return Response.json({ parts: [{ cell: "s01", errors: [] }], missing: [] });
    });
    renderWithProviders(<AboutTab />);
    fireEvent.click(screen.getByRole("button", { name: "System diagnostics" }));
    expect(fetchSpy).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Admin password"), { target: { value: "example" } });
    fireEvent.click(screen.getByRole("button", { name: "Unlock" }));
    const errors = await screen.findByRole("button", { name: "Errors" });
    fireEvent.click(errors);
    expect(await screen.findByText("No errors recorded.")).toBeInTheDocument();
  });

  it("hides System diagnostics for chatter-only sessions", () => {
    mockUser = null;
    mockChatter = { chatter_id: "c1", username: "sam" };
    renderWithProviders(<AboutTab />);
    expect(screen.queryByRole("button", { name: "System diagnostics" })).toBeNull();
  });

  it("shows an 88px Inflowwww logo", () => {
    renderWithProviders(<AboutTab />);
    const logo = screen.getByRole("img", { name: "Inflowwww" });
    expect(logo).toHaveClass("w-[88px]", "h-[88px]", "px-2", "text-[14px]");
  });

  it("offers the desktop app in a box whose Download links to /download, as a plain anchor in the same tab", () => {
    renderWithProviders(<AboutTab />);
    expect(screen.getByText("Get the desktop app")).toBeInTheDocument();
    expect(screen.getByText("Inflowwww for Mac, Windows and Linux")).toBeInTheDocument();
    const link = screen.getByRole("link", { name: "Download" });
    expect(link).toHaveAttribute("href", "/download");
    expect(link).not.toHaveAttribute("target");
  });

  it("leaves the desktop app box out inside the desktop app", () => {
    shell.fasttShell = { isDesktop: true };
    renderWithProviders(<AboutTab />);
    expect(screen.queryByText("Get the desktop app")).toBeNull();
    expect(screen.queryByRole("link", { name: "Download" })).toBeNull();
    expect(screen.getByRole("link", { name: "MIT License" })).toBeInTheDocument();
  });

  it("links to the MIT License on the public repo's main branch, in a new tab", () => {
    renderWithProviders(<AboutTab />);
    const link = screen.getByRole("link", { name: "MIT License" });
    expect(link.getAttribute("href")).toMatch(/^https:\/\/github\.com\/[^/]+\/[^/]+\/blob\/main\/LICENSE$/);
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("shows no beta box and no build hash", () => {
    const { container } = renderWithProviders(<AboutTab />);
    expect(container.textContent).not.toMatch(/beta/i);
    expect(container.textContent).not.toMatch(/build|commit|\b[0-9a-f]{7,40}\b/i);
  });
});
