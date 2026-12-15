export type WireEntry = Pick<
  PerformanceResourceTiming,
  "name" | "startTime" | "fetchStart" | "requestStart" | "responseStart" | "responseEnd" | "transferSize"
>;

export type WireTiming = { queueMs: number; ttfbMs: number; dlMs: number; xferBytes: number; overlap: number };

const RING = 300;
const recent: WireEntry[] = [];
let po: PerformanceObserver | null | undefined;

function keep(entries: readonly PerformanceEntry[]): void {
  for (const e of entries) recent.push(e as PerformanceResourceTiming);
  if (recent.length > RING) recent.splice(0, recent.length - RING);
}

// An observer, not getEntriesByType: long chat tabs fill the 250-entry resource buffer and the browser stops adding to it.
export function watchWire(): void {
  if (po !== undefined) return;
  try {
    po = new PerformanceObserver((list) => keep(list.getEntries()));
    po.observe({ type: "resource", buffered: true });
  } catch {
    po = null;
  }
}

const round = (ms: number) => Math.round(ms);

export type WireMatch = string | ((name: string) => boolean);

export function wireTimingOf(entries: readonly WireEntry[], match: WireMatch, since: number): WireTiming | undefined {
  const matches = typeof match === "string" ? (name: string) => name.includes(match) : match;
  let e: WireEntry | undefined;
  for (const x of entries) if (x.startTime >= since && matches(x.name) && (!e || x.startTime >= e.startTime)) e = x;
  if (!e || !(e.fetchStart > 0) || !(e.requestStart > 0) || e.responseStart < e.requestStart || e.responseEnd < e.responseStart) return undefined;
  const self = e;
  const overlap = entries.filter((x) => x !== self && x.startTime < self.responseEnd && x.responseEnd > self.startTime).length;
  return {
    queueMs: Math.max(0, round(e.requestStart - e.fetchStart)), ttfbMs: round(e.responseStart - e.requestStart),
    dlMs: round(e.responseEnd - e.responseStart), xferBytes: typeof e.transferSize === "number" ? e.transferSize : 0, overlap,
  };
}

export function wireTiming(match: WireMatch, since: number): WireTiming | undefined {
  if (po) keep(po.takeRecords());
  return wireTimingOf(recent, match, since);
}

export function wireNow(): number {
  return typeof performance !== "undefined" ? performance.now() : 0;
}
