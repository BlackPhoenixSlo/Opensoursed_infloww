export interface PopoverCoords {
  top?: number;
  bottom?: number;
  right?: number;
  left?: number;
  maxHeight: number;
}

export function alignRightFor(
  box: Pick<DOMRect, "left" | "right"> | null | undefined,
  panelW: number,
  vw: number,
): boolean {
  const w = Math.min(panelW, vw - 16);
  return !!box && box.left + w > vw && box.right > vw - box.left;
}

type Box = Pick<DOMRect, "top" | "bottom" | "left" | "right">;

export function outOfView(r: Box, view: Box): boolean {
  return r.bottom <= view.top || r.top >= view.bottom || r.right <= view.left || r.left >= view.right;
}

export function anchorPanel(
  r: Pick<DOMRect, "top" | "bottom" | "left" | "right">,
  panel: { width: number; height: number },
  viewport: { width: number; height: number },
  align: "left" | "right" = "left",
  margin = 8,
): PopoverCoords {
  const spaceAbove = r.top - margin;
  const spaceBelow = viewport.height - r.bottom - margin;
  const openDown = spaceBelow >= panel.height || spaceBelow > spaceAbove;
  const vert: { top?: number; bottom?: number; maxHeight: number } = openDown
    ? { top: r.bottom + margin, maxHeight: Math.min(panel.height, spaceBelow) }
    : { bottom: viewport.height - r.top + margin, maxHeight: Math.min(panel.height, spaceAbove) };
  if (align === "right") {
    const wantRight = viewport.width - r.right;
    const maxRight = viewport.width - panel.width - margin;
    return { ...vert, right: Math.max(margin, Math.min(wantRight, maxRight)) };
  }
  const wantLeft = r.left;
  const maxLeft = viewport.width - panel.width - margin;
  return { ...vert, left: Math.max(margin, Math.min(wantLeft, maxLeft)) };
}
