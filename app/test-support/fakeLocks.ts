export function fakeLocks(others: string[] = []): Set<string> {
  const held = new Set(others);
  Object.defineProperty(navigator, "locks", { configurable: true, value: {
    query: async () => ({ held: [...held].map((name) => ({ name })), pending: [] }),
    request: async (name: string, opts: LockOptions, cb: (lock: { name: string } | null) => Promise<void> | void) => {
      await Promise.resolve();
      if (opts.ifAvailable && held.has(name)) return cb(null);
      while (held.has(name)) {
        opts.signal?.throwIfAborted();
        await new Promise((r) => setTimeout(r, 1));
      }
      opts.signal?.throwIfAborted();
      held.add(name);
      try { await cb({ name }); } finally { held.delete(name); }
    },
  } });
  return held;
}

export function dropFakeLocks(): void {
  Reflect.deleteProperty(navigator, "locks");
}
