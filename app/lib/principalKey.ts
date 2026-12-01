export const ANON_PRINCIPAL = "anon";

export function keptPrincipalKey(prefix: string) {
  // Never the anon fallback's: any principal on this browser would read it.
  return (key: string) => key.startsWith(prefix) && key.length > prefix.length && key !== prefix + ANON_PRINCIPAL;
}
