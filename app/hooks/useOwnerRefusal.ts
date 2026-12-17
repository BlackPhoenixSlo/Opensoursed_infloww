import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";
import { isChatterOnly } from "@/lib/session";

export const OWNER_ONLY_REFUSAL = "Only the owner can turn it on.";

export const useOwnerRefusal = (): string | null =>
  (isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter) ? OWNER_ONLY_REFUSAL : null);
