const identity: { user: string | null; chatter: string | null } = { user: null, chatter: null };

export function setPerfIdentity(kind: "user" | "chatter", id: string | null): void {
  identity[kind] = id;
}

export function perfActor(): string | null {
  if (identity.user) return `user:${identity.user}`;
  return identity.chatter ? `chatter:${identity.chatter}` : null;
}
