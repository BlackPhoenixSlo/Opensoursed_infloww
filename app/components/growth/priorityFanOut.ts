import type { Dispatch } from "react";

import { massExcludeListId } from "@/components/audience/audienceReducer";
import type { FanList } from "@/components/audience/fanLists";
import { fanOutTargets, runFanOut, type FanOutResult } from "@/components/compose/fanOut";
import {
  allModelsConfirm, creatorPayload, recipientEstimate, tookRun, unsureFailure,
  type PriorityMassAction, type PriorityMassState,
} from "./priorityMassForm";

export interface PriorityFanOutDeps {
  runs: (accountId: string) => Promise<{ text: string; created_at: string }[]>;
  lists: (accountId: string) => Promise<FanList[]>;
  post: (accountId: string, body: ReturnType<typeof creatorPayload>) => Promise<unknown>;
  confirm: (message: string) => Promise<boolean>;
  dispatch: Dispatch<PriorityMassAction>;
}

export async function priorityFanOutRound(
  form: PriorityMassState, includedIds: string[], d: PriorityFanOutDeps,
): Promise<FanOutResult[] | null> {
  const targets = fanOutTargets(form.results, includedIds);
  const text = form.text.trim();
  d.dispatch({ type: "progress", done: 0, total: targets.length });
  try {
    const settled = (await Promise.all(targets.map(async (aid): Promise<FanOutResult | null> => {
      const since = form.unsure[aid];
      if (since === undefined) return null;
      try {
        return (await d.runs(aid)).some((r) => tookRun(r, text, since)) ? { accountId: aid, ok: true } : null;
      } catch (e) {
        return { accountId: aid, ok: false, error: (e as Error).message };
      }
    }))).filter((r) => r !== null);
    const toSend = targets.filter((aid) => !settled.some((r) => r.accountId === aid));
    const prep = new Map(await Promise.all(toSend.map(async (aid): Promise<[string, { lists: FanList[]; fans: number } | string]> => {
      const lists = await d.lists(aid).catch(() => null);
      if (!lists) return [aid, "Couldn't load the Creator's lists"];
      const fans = recipientEstimate(form.includes, lists);
      return [aid, fans === null ? "List counts unavailable" : { lists, fans }];
    })));
    const ready = [...prep.values()].filter((p) => typeof p !== "string");
    const fans = ready.reduce((sum, p) => sum + p.fans, 0);
    if (ready.length > 0 && !await d.confirm(allModelsConfirm(ready.length, fans))) return null;
    const sent = await runFanOut(toSend, async (aid) => {
      const p = prep.get(aid);
      if (typeof p !== "object") throw new Error(p ?? "Couldn't load the Creator's lists");
      const at = Date.now();
      try {
        await d.post(aid, creatorPayload(form, aid, massExcludeListId(p.lists)));
      } catch (e) {
        if (unsureFailure(e)) d.dispatch({ type: "unsure", id: aid, at });
        throw e;
      }
    }, (pr) => d.dispatch({ type: "progress", ...pr }));
    const round = [...settled, ...sent];
    d.dispatch({ type: "results", v: round });
    return round;
  } finally {
    d.dispatch({ type: "idle" });
  }
}
