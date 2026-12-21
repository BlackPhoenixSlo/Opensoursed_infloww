import { describe, expect, it } from "vitest";

import { alignRightFor, anchorPanel, outOfView, type PopoverCoords } from "@/lib/anchorPanel";

type Rect = { top: number; bottom: number; left: number; right: number };
const rect = (top: number, left: number, h = 32, w = 32): Rect => ({ top, bottom: top + h, left, right: left + w });
const VP = { width: 1280, height: 800 };
const PANEL = { width: 320, height: 384 };

function legacyTagPicker(r: Rect, vp: { width: number; height: number }) {
  const PANEL_W = 320;
  const PANEL_H_PREF = 384;
  const margin = 8;
  const wantLeft = r.left;
  const maxLeft = vp.width - PANEL_W - margin;
  const left = Math.max(margin, Math.min(wantLeft, maxLeft));
  const spaceAbove = r.top - margin;
  const spaceBelow = vp.height - r.bottom - margin;
  const openDown = spaceBelow >= PANEL_H_PREF || spaceBelow > spaceAbove;
  return openDown
    ? { top: r.bottom + 8, left, maxHeight: Math.min(PANEL_H_PREF, spaceBelow) }
    : { bottom: vp.height - r.top + 8, left, maxHeight: Math.min(PANEL_H_PREF, spaceAbove) };
}

describe("anchorPanel", () => {
  const rows: [string, Rect, { width: number; height: number }, "left" | "right", PopoverCoords][] = [
    ["fits below", rect(100, 200), VP, "left", { top: 140, left: 200, maxHeight: 384 }],
    ["flips up near the bottom", rect(700, 200), VP, "left", { bottom: 108, left: 200, maxHeight: 384 }],
    ["opens down when below has more room, though under pref", rect(300, 200), { width: 1280, height: 640 }, "left",
      { top: 340, left: 200, maxHeight: 300 }],
    ["clamps left at the margin", rect(100, -50), VP, "left", { top: 140, left: 8, maxHeight: 384 }],
    ["clamps the right edge", rect(100, 1250), VP, "left", { top: 140, left: 952, maxHeight: 384 }],
    ["align right", rect(100, 1000, 32, 100), VP, "right", { top: 140, right: 180, maxHeight: 384 }],
    ["align right clamps", rect(100, 0, 32, 40), VP, "right", { top: 140, right: 952, maxHeight: 384 }],
    ["tiny viewport", rect(80, 100), { width: 300, height: 200 }, "left", { top: 120, left: 8, maxHeight: 80 }],
  ];
  it.each(rows)("%s", (_name, r, vp, align, want) => {
    expect(anchorPanel(r, PANEL, vp, align)).toEqual(want);
  });

  it("defaults to left align and an 8px margin", () => {
    expect(anchorPanel(rect(100, 200), PANEL, VP)).toEqual({ top: 140, left: 200, maxHeight: 384 });
  });

  const legacyRows: [Rect, { width: number; height: number }][] = [
    ...rows.map(([, r, vp]) => [r, vp] as [Rect, { width: number; height: number }]),
    [rect(0, 0), VP], [rect(768, 1248), VP], [rect(400, 640), VP], [rect(384, 300), { width: 800, height: 800 }],
    [rect(10, 10), { width: 100, height: 50 }], [rect(392, 0), { width: 1024, height: 816 }],
  ];
  it.each(legacyRows)("left output equals the pickers' old inline math (%j in %j)", (r, vp) => {
    expect(anchorPanel(r, PANEL, vp)).toEqual(legacyTagPicker(r, vp));
  });
});

describe("alignRightFor", () => {
  it.each([
    ["no trigger box", undefined, 400, 1280, false],
    ["fits to the right of the trigger", { left: 100, right: 240 }, 400, 1280, false],
    ["overflows right, trigger near the right edge", { left: 1000, right: 1140 }, 400, 1280, true],
    ["overflows right, but more room right of the trigger than left", { left: 200, right: 250 }, 400, 500, false],
    ["phone: a panel wider than the viewport is clamped to vw-16 and stays left", { left: 10, right: 255 }, 256, 260, false],
  ] as const)("%s", (_name, box, panelW, vw, want) => expect(alignRightFor(box, panelW, vw)).toBe(want));
});

describe("outOfView", () => {
  const view = { top: 100, bottom: 700, left: 200, right: 1000 };
  it.each([
    ["inside", rect(300, 400), false],
    ["straddles the top edge", rect(90, 400), false],
    ["straddles the bottom edge", rect(690, 400), false],
    ["scrolled above", rect(60, 400), true],
    ["touching the top edge from above", rect(68, 400), true],
    ["scrolled below", rect(700, 400), true],
    ["left of the scroller", rect(300, 100), true],
    ["right of the scroller", rect(300, 1000), true],
  ])("%s", (_label, r, want) => expect(outOfView(r, view)).toBe(want));
});
