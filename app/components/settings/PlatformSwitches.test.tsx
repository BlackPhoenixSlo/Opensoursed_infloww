import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { renderToString } from "react-dom/server";

import PlatformSwitches from "@/components/settings/PlatformSwitches";
import { readNotifSettings } from "@/lib/notifSettings";
import { readOfDisplaySync } from "@/lib/ofMirrorTheme";

const section = (title: string) => screen.getByRole("heading", { name: title }).closest("section")!;
const sw = (title: string, name: string) => within(section(title)).getByRole("switch", { name });

beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); localStorage.clear(); document.documentElement.removeAttribute("data-theme"); });

describe("PlatformSwitches", () => {
  it("shows every switch on by default, including over settings saved before the platform switches", () => {
    localStorage.setItem("chatterly:notif-settings:v1", JSON.stringify({ enabled: true, osPing: false }));
    render(<PlatformSwitches />);
    expect(sw("Synchronize platform display settings", "OnlyFans").getAttribute("aria-checked")).toBe("true");
    for (const name of ["OnlyFans", "Fansly", "privacy.com.br", "LoyalFans"]) {
      expect(sw("Platform notifications", name).getAttribute("aria-checked")).toBe("true");
    }
    expect(within(section("Synchronize platform display settings")).queryByRole("switch", { name: "Fansly" })).toBeNull();
    expect(readNotifSettings().osPing).toBe(false);
  });

  it("server-renders the defaults whatever is stored, so hydration matches, then shows what is stored", () => {
    document.documentElement.setAttribute("data-theme", "light");
    localStorage.setItem("chatterly:notif-settings:v1", JSON.stringify({ platforms: { onlyfans: false, fansly: false } }));
    const html = renderToString(<PlatformSwitches />);
    expect(html).not.toContain('aria-checked="false"');

    const container = document.body.appendChild(document.createElement("div"));
    container.innerHTML = html;
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      render(<PlatformSwitches />, { container, hydrate: true });
      expect(errors).not.toHaveBeenCalled();
    } finally {
      errors.mockRestore();
    }
    expect(sw("Appearance", "Dark mode").getAttribute("aria-checked")).toBe("false");
    expect(sw("Platform notifications", "Fansly").getAttribute("aria-checked")).toBe("false");
  });

  it("stores each switch at once", () => {
    render(<PlatformSwitches />);
    fireEvent.click(sw("Synchronize platform display settings", "OnlyFans"));
    expect(readOfDisplaySync()).toBe(false);
    expect(sw("Synchronize platform display settings", "OnlyFans").getAttribute("aria-checked")).toBe("false");

    fireEvent.click(sw("Platform notifications", "Fansly"));
    expect(readNotifSettings().platforms).toEqual({ onlyfans: true, fansly: false, fanvue: true, privacy: true, loyalfans: true });
    expect(sw("Platform notifications", "Fansly").getAttribute("aria-checked")).toBe("false");
  });

  it("Appearance → Dark mode flips the app theme at once and stores it", () => {
    render(<PlatformSwitches />);
    expect(sw("Appearance", "Dark mode").getAttribute("aria-checked")).toBe("true");
    fireEvent.click(sw("Appearance", "Dark mode"));
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    expect(localStorage.getItem("chatterly:theme")).toBe("light");
    expect(sw("Appearance", "Dark mode").getAttribute("aria-checked")).toBe("false");
  });
});
