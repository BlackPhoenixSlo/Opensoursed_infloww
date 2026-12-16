import type { OFChatItem } from "@/lib/relay";

const keyOf = (c: OFChatItem, accountOf: (c: OFChatItem) => string) => `${accountOf(c)}:${c.withUser?.id}`;

export function mergeOwed(
  live: OFChatItem[],
  dbOwed: OFChatItem[],
  owes: (c: OFChatItem) => boolean,
  accountOf: (c: OFChatItem) => string,
): OFChatItem[] {
  const seen = new Set(live.map((c) => keyOf(c, accountOf)));
  return [...live.filter(owes), ...dbOwed.filter((c) => !seen.has(keyOf(c, accountOf)) && owes(c))];
}
