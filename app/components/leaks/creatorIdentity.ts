export const creatorHandle = (identity: { username?: string | null } | null | undefined, name: string): string =>
  identity?.username?.trim().replace(/^@/, "") || name.trim();

export const slug = (name: string) => name.toLowerCase().replace(/[^\p{L}\p{N}._]/gu, "") || "creator";

export const creatorSubreddit = (handle: string, maxLength = handle.length) =>
  `r/${handle.replace(/\./g, "").slice(0, maxLength) || "creator"}_leaks`;
