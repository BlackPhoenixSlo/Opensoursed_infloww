const identity: {
  user: string | null;
  chatter: string | null;
  impersonator: string | null;
  userConfirmed: boolean;
  chatterConfirmed: boolean;
} = {
  user: null,
  chatter: null,
  impersonator: null,
  userConfirmed: false,
  chatterConfirmed: false,
};
const subs = new Set<() => void>();

function notifySubs(): void {
  for (const s of subs) s();
}

export function setPerfIdentity(
  kind: "user" | "chatter",
  id: string | null,
  impersonator: string | null = null,
  confirmed = true,
): void {
  const nextImp = kind === "user" ? (id ? impersonator : null) : identity.impersonator;
  const nextUserConf = kind === "user" ? (id ? confirmed : false) : identity.userConfirmed;
  const nextChatterConf = kind === "chatter" ? (id ? confirmed : false) : identity.chatterConfirmed;
  if (
    identity[kind] === id
    && identity.impersonator === nextImp
    && identity.userConfirmed === nextUserConf
    && identity.chatterConfirmed === nextChatterConf
  ) return;
  identity[kind] = id;
  identity.impersonator = nextImp;
  identity.userConfirmed = nextUserConf;
  identity.chatterConfirmed = nextChatterConf;
  notifySubs();
}

export function suspendSseIdentity(): void {
  if (!identity.userConfirmed && !identity.chatterConfirmed) return;
  identity.userConfirmed = false;
  identity.chatterConfirmed = false;
  notifySubs();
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
    if (!identity.userConfirmed) return null;
    return identity.impersonator ? `u:${identity.user}:imp:${identity.impersonator}` : `u:${identity.user}`;
  }
  return identity.chatter && identity.chatterConfirmed ? `c:${identity.chatter}` : null;
}

export function sseImpersonator(): string | null {
  return identity.user && identity.userConfirmed ? identity.impersonator : null;
}

export function confirmedActor(): string | null {
  if (identity.user && identity.userConfirmed) return `user:${identity.user}`;
  if (identity.chatter && identity.chatterConfirmed) return `chatter:${identity.chatter}`;
  return null;
}

export function isSseIdentityUnconfirmed(): boolean {
  return (identity.user !== null && !identity.userConfirmed)
    || (identity.chatter !== null && !identity.chatterConfirmed);
}

export function onPerfIdentity(fn: () => void): () => void {
  subs.add(fn);
  return () => { subs.delete(fn); };
}
