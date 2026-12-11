export interface PressHold {
  held(): boolean;
  set(held: boolean): void;
  subscribe(onChange: () => void): () => void;
}

export function createPressHold(): PressHold {
  let held = false;
  const subs = new Set<() => void>();
  return {
    held: () => held,
    set(next) {
      if (next === held) return;
      held = next;
      for (const f of [...subs]) f();
    },
    subscribe(onChange) {
      subs.add(onChange);
      return () => { subs.delete(onChange); };
    },
  };
}
