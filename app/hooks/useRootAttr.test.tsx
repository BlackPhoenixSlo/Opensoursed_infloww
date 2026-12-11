import { readFileSync } from "node:fs";
import { join } from "node:path";

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, renderHook } from "@testing-library/react";

import { useRootAttr } from "@/hooks/useRootAttr";
import { APP_ROOT } from "@/test-import-graph";

const root = () => document.documentElement;

afterEach(cleanup);

describe("useRootAttr", () => {
  it("sets the attribute on mount and drops it on unmount", () => {
    const h = renderHook(() => useRootAttr("data-root-x"));
    expect(root().getAttribute("data-root-x")).toBe("");
    h.unmount();
    expect(root().hasAttribute("data-root-x")).toBe(false);
  });

  it("follows `active`", () => {
    const h = renderHook(({ on }) => useRootAttr("data-root-x", on), { initialProps: { on: false } });
    expect(root().hasAttribute("data-root-x")).toBe(false);
    h.rerender({ on: true });
    expect(root().hasAttribute("data-root-x")).toBe(true);
    h.rerender({ on: false });
    expect(root().hasAttribute("data-root-x")).toBe(false);
  });

  it("keeps the attribute until the last overlapping holder unmounts", () => {
    const a = renderHook(() => useRootAttr("data-root-x"));
    const b = renderHook(() => useRootAttr("data-root-x"));
    a.unmount();
    expect(root().hasAttribute("data-root-x")).toBe(true);
    b.unmount();
    expect(root().hasAttribute("data-root-x")).toBe(false);
  });

  it("an inactive holder does not drop another's attribute", () => {
    const a = renderHook(() => useRootAttr("data-root-x"));
    const b = renderHook(({ on }) => useRootAttr("data-root-x", on), { initialProps: { on: true } });
    b.rerender({ on: false });
    expect(root().hasAttribute("data-root-x")).toBe(true);
    b.unmount();
    a.unmount();
    expect(root().hasAttribute("data-root-x")).toBe(false);
  });
});

describe("globals.css root rules", () => {
  const css = readFileSync(join(APP_ROOT, "app/globals.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

  it("has no :has() rules", () => {
    expect(css.match(/:has\(/g) ?? []).toEqual([]);
  });

  it("has no optimizeLegibility", () => {
    expect(css).not.toMatch(/optimizeLegibility/);
  });
});
