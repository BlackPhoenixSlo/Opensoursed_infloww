import type { Box } from "./videoStage";

export const BOX_W = 640, BOX_H = 720, PG_W = 390;

export function lay(el: HTMLElement, pg: HTMLElement): Box {
  let x = 0, y = 0;
  const w = el.offsetWidth, h = el.offsetHeight;
  for (let e: HTMLElement | null = el; e && e !== pg; e = e.offsetParent as HTMLElement | null) { x += e.offsetLeft; y += e.offsetTop; }
  return { x, y, w, h };
}
