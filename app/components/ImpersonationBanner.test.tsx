import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

vi.mock("@/contexts/UserContext", () => ({
  useUser: () => ({
    user: { username: "model", impersonating: { real_username: "boss" } },
    stopImpersonating: vi.fn(),
  }),
}));

import { ImpersonationBanner } from "@/components/ImpersonationBanner";

const css = readFileSync(join(__dirname, "../app/globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
const darkBlock = css.slice(css.indexOf("@theme {"), css.indexOf("html[data-theme=\"light\"] {"));
const lightBlock = css.slice(css.indexOf("html[data-theme=\"light\"] {"));

function token(block: string, name: string): string | null {
  const m = block.match(new RegExp(`--color-${name}:\\s*(#[0-9a-fA-F]{6})\\s*;`));
  return m ? m[1] : null;
}

function luminance(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

function colourOf(className: string, prefix: "bg" | "text", block: string): string {
  const names = className.split(/\s+/).filter((c) => c.startsWith(`${prefix}-`)).map((c) => c.slice(prefix.length + 1));
  for (const n of names) {
    if (n === "black") return "#000000";
    if (n === "white") return "#ffffff";
    const v = token(block, n) ?? token(darkBlock, n);
    if (v) return v;
  }
  throw new Error(`no ${prefix} colour in "${className}"`);
}

afterEach(cleanup);

describe("ImpersonationBanner", () => {
  it.each([["dark", darkBlock], ["light", lightBlock]])("banner text meets WCAG AA on the warn fill in the %s theme", (_, block) => {
    render(<ImpersonationBanner />);
    const banner = screen.getByText(/Viewing as @model/).closest("div[class*='sticky']") as HTMLElement;
    const fg = colourOf(banner.className, "text", block);
    const bg = colourOf(banner.className, "bg", block);
    expect(contrast(fg, bg)).toBeGreaterThanOrEqual(4.5);
  });
});
