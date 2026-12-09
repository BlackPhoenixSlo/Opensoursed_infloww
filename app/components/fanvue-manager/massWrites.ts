import { relay } from "@/lib/relay";

export const unsendMass = (accountId: string, id: string) =>
  relay.delete(`/api/of/v2/messages/queue/${encodeURIComponent(id)}`, { accountId });
