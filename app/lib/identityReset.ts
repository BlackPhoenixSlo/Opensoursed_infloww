const resets = new Set<() => void>();

export function registerIdentityReset(fn: () => void): void {
  resets.add(fn);
}

export function runIdentityResets(): void {
  for (const fn of resets) fn();
}
