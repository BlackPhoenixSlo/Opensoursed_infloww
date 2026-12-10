const identity: { user: string | null; chatter: string | null } = { user: null, chatter: null };
const subs = new Set<() => void>();

export function setPerfIdentity(kind: "user" | "chatter", id: string | null): void {
  if (identity[kind] === id) return;
  identity[kind] = id;
  for (const s of subs) s();
}

export function perfActor(): string | null {
  if (identity.user) return `user:${identity.user}`;
  return identity.chatter ? `chatter:${identity.chatter}` : null;
}

export function perfPrincipal(): string | null {
  if (identity.user) return `u:${identity.user}`;
  return identity.chatter ? `c:${identity.chatter}` : null;
}

export function onPerfIdentity(fn: () => void): () => void {
  subs.add(fn);
  return () => { subs.delete(fn); };
}
