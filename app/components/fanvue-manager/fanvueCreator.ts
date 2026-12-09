import { createContext, useContext } from "react";

import type { AccountMeta } from "@/lib/relayTypes";

export type FanvueCreator = { accountId: string; account: AccountMeta; allowLegacyChat: boolean };

const FanvueCreatorContext = createContext<FanvueCreator | null>(null);

export const FanvueCreatorProvider = FanvueCreatorContext.Provider;

export function useFanvueCreator(): FanvueCreator {
  const c = useContext(FanvueCreatorContext);
  if (!c) throw new Error("useFanvueCreator needs the Fanvue Manager shell with a picked creator");
  return c;
}
