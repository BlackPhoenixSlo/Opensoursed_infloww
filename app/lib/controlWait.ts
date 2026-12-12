type Wait = { n: number; renewal: Promise<boolean> };
type Watch = { keys: ReadonlySet<string>; seen: Set<Promise<boolean>> };

const waits = new Map<string, Wait>();
const watches = new Set<Watch>();

export const cellWaitKey = (cell: string) => `cell:${cell}`;
export const accountWaitKey = (account: string) => `account:${account}`;

export function controlWaitStart(keys: readonly string[], renewal: Promise<boolean>): () => void {
  for (const k of keys) waits.set(k, { n: (waits.get(k)?.n ?? 0) + 1, renewal });
  for (const w of watches) if (keys.some((k) => w.keys.has(k))) w.seen.add(renewal);
  return () => {
    for (const k of keys) {
      const w = waits.get(k);
      if (w && w.n > 1) w.n--;
      else waits.delete(k);
    }
  };
}

export type ControlWatch = { waited: () => boolean; renewed: () => Promise<unknown>; end: () => void };

export function controlWatch(keys: readonly string[]): ControlWatch {
  const w: Watch = { keys: new Set(keys), seen: new Set(keys.flatMap((k) => waits.get(k)?.renewal ?? [])) };
  watches.add(w);
  return { waited: () => w.seen.size > 0, renewed: () => Promise.all(w.seen), end: () => { watches.delete(w); } };
}

export const controlWaitsHeld = (): number => waits.size + watches.size;

export function forgetControlWaits(): void {
  waits.clear();
  watches.clear();
}
