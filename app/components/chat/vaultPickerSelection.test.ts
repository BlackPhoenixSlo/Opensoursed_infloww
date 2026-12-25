import { createElement } from "react";
import { cleanup, fireEvent, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { vaultTileThumb } from "@/lib/mediaUrl";
import type { VaultMedia } from "@/lib/relay";

import { gridColumnCount, moveIndex, PhotoHoverPanel, photoPreviewSrc, rangeBetween, tileIndex } from "./vaultPickerSelection";

const items = [{ id: 1 }, { id: 2 }, { id: 3 }, { id: 4 }, { id: 5 }];
const ids = (xs: Array<{ id: number }>) => xs.map((x) => x.id);

describe("rangeBetween", () => {
  it("returns the cards from the anchor to the target in display order, either direction", () => {
    expect(ids(rangeBetween(items, 2, 4))).toEqual([2, 3, 4]);
    expect(ids(rangeBetween(items, 4, 2))).toEqual([2, 3, 4]);
    expect(ids(rangeBetween(items, 3, 3))).toEqual([3]);
  });

  it("is empty when the anchor or the target is not displayed", () => {
    expect(rangeBetween(items, null, 2)).toEqual([]);
    expect(rangeBetween(items, 99, 2)).toEqual([]);
    expect(rangeBetween(items, 2, 99)).toEqual([]);
  });
});

describe("tileIndex", () => {
  it("finds the focused tile by its data-tile-id for numeric and Fansly snowflake string ids", () => {
    expect(tileIndex(items, "3")).toBe(2);
    const fansly = [{ id: "900000000000000501" }, { id: "900000000000000502" }];
    expect(tileIndex(fansly, "900000000000000502")).toBe(1);
    expect(tileIndex(fansly, null)).toBe(-1);
  });
});

describe("moveIndex", () => {
  it("moves by one left/right and by the column count up/down, clamped to the grid", () => {
    expect(moveIndex(1, "ArrowRight", 3, 7)).toBe(2);
    expect(moveIndex(1, "ArrowLeft", 3, 7)).toBe(0);
    expect(moveIndex(0, "ArrowLeft", 3, 7)).toBe(0);
    expect(moveIndex(6, "ArrowRight", 3, 7)).toBe(6);
    expect(moveIndex(1, "ArrowDown", 3, 7)).toBe(4);
    expect(moveIndex(5, "ArrowDown", 3, 7)).toBe(6);
    expect(moveIndex(4, "ArrowUp", 3, 7)).toBe(1);
    expect(moveIndex(1, "ArrowUp", 3, 7)).toBe(0);
  });

  it("starts on the first card when nothing has focus, and returns null for other keys or an empty grid", () => {
    expect(moveIndex(null, "ArrowDown", 3, 7)).toBe(0);
    expect(moveIndex(1, "Tab", 3, 7)).toBeNull();
    expect(moveIndex(null, "ArrowRight", 3, 0)).toBeNull();
  });
});

describe("gridColumnCount", () => {
  afterEach(() => vi.restoreAllMocks());

  it("counts the rendered grid's column tracks", () => {
    const grid = document.createElement("div");
    vi.spyOn(window, "getComputedStyle").mockReturnValue(
      { gridTemplateColumns: "120px 120px 120px 120px" } as CSSStyleDeclaration,
    );
    expect(gridColumnCount(grid)).toBe(4);
  });

  it("falls back to the cards sharing the first card's row, and to 1", () => {
    const grid = document.createElement("div");
    for (const top of [0, 0, 0, 90, 90]) {
      const tile = document.createElement("button");
      Object.defineProperty(tile, "offsetTop", { value: top });
      grid.appendChild(tile);
    }
    expect(gridColumnCount(grid)).toBe(3);
    expect(gridColumnCount(null)).toBe(1);
  });
});

describe("photoPreviewSrc", () => {
  afterEach(() => cleanup());

  it("passes the media id so /img can re-sign an expired preview url", () => {
    const m = { id: 4339735126, type: "photo", files: { preview: { url: "https://cdn2.onlyfans.com/files/a/b/960x1280_x.jpg?Policy=p" } } } as unknown as VaultMedia;
    const src = new URL(photoPreviewSrc(m, "acct"), "http://x");
    expect(src.pathname).toBe("/img");
    expect(src.searchParams.get("media_id")).toBe("4339735126");
  });

  it("passes the media id on thumb-only hover previews and hover error fallback while keeping vaultTileThumb id-free", () => {
    const thumbOnly = { id: 987654, type: "photo", files: { thumb: { url: "https://cdn2.onlyfans.com/files/a/b/thumb.jpg?Policy=p" } } } as unknown as VaultMedia;
    const src = new URL(photoPreviewSrc(thumbOnly, "acct"), "http://x");
    expect(src.pathname).toBe("/img");
    expect(src.searchParams.get("media_id")).toBe("987654");
    expect(new URL(vaultTileThumb(thumbOnly, "acct"), "http://x").searchParams.get("media_id")).toBeNull();

    const both = {
      id: 987655,
      type: "photo",
      files: {
        preview: { url: "https://cdn2.onlyfans.com/files/a/b/preview.jpg?Policy=p" },
        thumb: { url: "https://cdn2.onlyfans.com/files/a/b/thumb.jpg?Policy=p" },
      },
    } as unknown as VaultMedia;
    const { container } = render(createElement(PhotoHoverPanel, { media: both, left: 0, top: 0, accountId: "acct", blurCls: "" }));
    const img = container.querySelector("img")!;
    fireEvent.error(img);
    const fallback = new URL(img.getAttribute("src")!, "http://x");
    expect(fallback.searchParams.get("media_id")).toBe("987655");
    const gridUrl = new URL(vaultTileThumb(both, "acct"), "http://x");
    expect(fallback.searchParams.get("w")).toBe(gridUrl.searchParams.get("w"));
    expect(fallback.searchParams.get("fit")).toBe(gridUrl.searchParams.get("fit"));

    const mirrorOnly = { id: 987656, type: "photo", _thumb: "/admin/vault-ai/thumb?account_id=acct&media_id=987656" } as unknown as VaultMedia;
    expect(photoPreviewSrc(mirrorOnly, "acct")).toBe(vaultTileThumb(mirrorOnly, "acct"));
  });
});
