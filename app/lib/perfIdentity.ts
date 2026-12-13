const identity: { user: string | null; chatter: string | null; impersonator: string | null } = {
  user: null,
  chatter: null,
  impersonator: null,
};
const subs = new Set<() => void>();

export function setPerfIdentity(
  kind: "user" | "chatter",
  id: string | null,
  impersonator: string | null = null,
): void {
  const nextImp = kind === "user" ? (id ? impersonator : null) : identity.impersonator;
  if (identity[kind] === id && identity.impersonator === nextImp) return;
  identity[kind] = id;
  identity.impersonator = nextImp;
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

export function ssePrincipal(): string | null {
  if (identity.user) {
    return identity.impersonator ? `u:${identity.user}:imp:${identity.impersonator}` : `u:${identity.user}`;
  }
  return identity.chatter ? `c:${identity.chatter}` : null;
}

export function onPerfIdentity(fn: () => void): () => void {
  subs.add(fn);
  return () => { subs.delete(fn); };
}
