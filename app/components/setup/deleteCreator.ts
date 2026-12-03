import { RelayError, type relay } from "@/lib/relay";

export const HELD_ELSEWHERE = "held_elsewhere";
export const LAST_OWNER = "last_owner";

export type DeleteClient = Pick<typeof relay, "delete">;
export type DeleteOutcome = { outcome: "deleted" | "left" };

function conflict(e: unknown, code: string): boolean {
  return e instanceof RelayError && e.status === 409
    && (e.body as { detail?: { error?: string } } | null)?.detail?.error === code;
}

export async function deleteCreator(client: DeleteClient, me: string, id: string): Promise<DeleteOutcome> {
  const purgePath = `/admin/accounts/${encodeURIComponent(id)}`;
  const grantPath = `/admin/users/${encodeURIComponent(me)}/accounts/${encodeURIComponent(id)}`;

  async function attempt(): Promise<DeleteOutcome> {
    try {
      await client.delete(purgePath);
      return { outcome: "deleted" };
    } catch (e) {
      if (!conflict(e, HELD_ELSEWHERE)) throw e;
    }
    await client.delete(grantPath, undefined, { only_if_shared: true });
    return { outcome: "left" };
  }

  try {
    return await attempt();
  } catch (e) {
    if (!conflict(e, LAST_OWNER)) throw e;
    return attempt();
  }
}
