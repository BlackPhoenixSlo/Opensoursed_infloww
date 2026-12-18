import type { Dispatch } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { resolveSmartLists } from "@/hooks/useSmartLists";
import { newOpId } from "@/lib/opId";
import { eventBus } from "@/lib/events";
import { pushNotice } from "@/lib/notices";
import { PLATFORM_NAME } from "@/lib/platformTable";
import { relay } from "@/lib/relay";
import { isFutureSchedule, recordSchedule } from "@/lib/scheduleHistory";
import { plainReason } from "@/lib/sendFailure";

import { massFanOutRound } from "./massFanOut";
import {
  buildMassBody, gifOnlyForm, type GifFailure, type MassAction, type MassForm, type MassResolved,
} from "./massMessageReducer";
import { SCHEDULE_PAST } from "./massSendGate";

export type MassSendVars = { targets: string[]; later: boolean; form: MassForm; refusal: string | null };

export const SAVED_NOTICE = "Saved — see Queue > Saved for Later";

const listGap = (platform: string) =>
  `${platform} won't let us read one of the lists you picked, so nothing was sent. Pick other lists and try again.`;

function seedQueue(accountId: string, resp: unknown) {
  const id = (resp as { id?: unknown } | null)?.id;
  if (typeof id !== "number") return;
  // The POST already landed: a throw here would read as a failed send and invite a paid double-send.
  try {
    eventBus.emit("mass_queue_seed", { __account_id: accountId, mass_queue_seed: { id } });
  } catch { }
}

export function useMassSend({
  dispatch, employeeId, onClose, isEligible,
}: {
  dispatch: Dispatch<MassAction>;
  employeeId: number | undefined;
  onClose: () => void;
  isEligible: (id: string, platform: MassForm["platform"]) => boolean;
}) {
  const qc = useQueryClient();

  async function post(
    form: MassForm, forAccountId: string, body: Record<string, unknown>, opId: string, opPart = 0, later = false,
  ) {
    if (!isEligible(forAccountId, form.platform)) throw new Error("Creator is no longer eligible to broadcast");
    const resp = await relay.post(
      "/api/of/v2/messages/queue",
      body,
      { accountId: forAccountId, employeeId, opId, opPart },
    ).catch((e: unknown) => {
      if (!(e instanceof Error)) throw e;
      const platform = PLATFORM_NAME[form.platform];
      e.message = e.message === "platform_lacks:dynamic_lists"
        ? listGap(platform) : plainReason(e.message, undefined, platform) ?? e.message;
      throw e;
    });
    if (later) return resp;
    if (form.schedule) recordSchedule(forAccountId, form.schedule);
    else seedQueue(forAccountId, resp);
    return resp;
  }

  async function resolveSegments({ smartInclude, smartExclude }: MassForm, aid: string): Promise<MassResolved> {
    const [userIds, excludeUserIds] = await Promise.all([
      resolveSmartLists(smartInclude, aid),
      resolveSmartLists(smartExclude, aid),
    ]);
    // A segment matching nobody must stop the send: the body would equal no segment at all and "message my whales" would reach everyone.
    if (smartInclude.size > 0 && userIds.length === 0) {
      throw new Error(
        "The Smart List you picked matches 0 fans right now — nothing was sent. " +
        "Adjust the segment or remove it to message an audience list instead.",
      );
    }
    return { userIds, excludeUserIds };
  }

  return useMutation({
    mutationFn: async ({ targets, later, form, refusal }: MassSendVars): Promise<boolean> => {
      const { allModels, pickedGifs } = form;
      if (refusal) throw new Error(refusal);
      if (!later && form.schedule && !isFutureSchedule(form.schedule)) throw new Error(SCHEDULE_PAST);
      const opId = form.opId ?? newOpId();
      if (opId !== form.opId) dispatch({ type: "opMinted", id: opId });

      if (allModels) {
        const round = await massFanOutRound(form, targets, (id, body) => post(form, id, body, opId), dispatch);
        return round.every((r) => r.ok);
      }

      const aid = targets[0];
      const resolved = await resolveSegments(form, aid);
      await post(form, aid, buildMassBody(form, resolved, { later }), opId, 0, later);
      // The main send landed: a GIF failure must spend the form, not re-arm Broadcast and repeat the paid broadcast.
      const failed: GifFailure[] = [];
      for (const [i, g] of pickedGifs.entries()) {
        if (i === 0) continue;
        try {
          await post(form, aid, buildMassBody(gifOnlyForm(form, g), resolved, { later }), opId, i, later);
        } catch (e) {
          failed.push({ id: g.id, title: g.title, error: (e as Error).message });
        }
      }
      if (failed.length === 0) return true;
      dispatch({ type: "gifSendsFailed", failed });
      return false;
    },
    onSettled: (_data, _error, vars) => {
      const sentFrom = new Set(vars.targets);
      qc.invalidateQueries({
        predicate: (q) => {
          const key = q.queryKey;
          if (!Array.isArray(key) || key.length < 2) return false;
          if (key[0] !== "scheduled" && key[0] !== "mass-messages") return false;
          return sentFrom.has(String(key[1]));
        },
      });
    },
    onSuccess: (mayClose, vars) => {
      if (!mayClose) return;
      if (vars.later) pushNotice({ id: `mass-saved:${Date.now()}`, label: "Saved for Later", text: SAVED_NOTICE });
      onClose();
    },
  });
}
