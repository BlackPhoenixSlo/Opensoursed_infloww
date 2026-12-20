"use client";


import type { Dispatch } from "react";

import type { FanList } from "@/components/audience/fanLists";
import type { SmartList } from "@/hooks/useSmartLists";
import { can } from "@/lib/platformTable";

import { reachHint } from "./audienceReach";
import type { MassAction, MassForm } from "./massMessageReducer";
import { SendToCard } from "./SendToCard";
import { massFiltersApply } from "./massSendGate";
import { SendToExclude } from "./SendToExclude";
import { IncludeExtras } from "./SendToInclude";
import { SendToFilter } from "./SendToFilter";

export function AudiencePanel({
  form, dispatch, customLists, listsLoading, smartLists, onlineLabel, labelExtras = false, locked,
}: {
  form: Pick<
    MassForm, "platform" | "allModels" | "includes" | "excludes" | "smartInclude" | "smartExclude"
    | "minTotalSpent" | "minTipped" | "subscribedOverMonths" | "expiredOverDays" | "onlineOnly"
    | "unreadLimit" | "recentChatHours" | "recentChatLimit" | "recentSentOn" | "recentSentDays" | "excludeRepliedHours" | "excludeInboundHours"
    | "excludeViewedMedia" | "excludeUnread" | "excludeCreators"
  >;
  dispatch: Dispatch<MassAction>;
  customLists: FanList[];
  listsLoading: boolean;
  smartLists: SmartList[];
  onlineLabel: string | null;
  labelExtras?: boolean;
  locked?: boolean;
}) {
  const reach = reachHint(form, customLists);
  const filters = massFiltersApply(form);
  return (
    <div className="space-y-2">
      <SendToCard
        disabled={locked}
        customLists={customLists}
        listsLoading={listsLoading}
        includes={form.includes}
        excludes={form.excludes}
        onToggleInclude={(id) => dispatch({ type: "toggleInclude", id })}
        onToggleExclude={(id) => dispatch({ type: "toggleExclude", id })}
        showLists={!form.allModels}
        systemExcludes={can(form.platform, "mass_message")}
        smart={form.allModels ? undefined : {
          lists: smartLists,
          include: form.smartInclude,
          exclude: form.smartExclude,
          onToggleInclude: (id) => dispatch({ type: "toggleSmartInclude", id }),
          onToggleExclude: (id) => dispatch({ type: "toggleSmartExclude", id }),
        }}
        includeExtra={filters ? (
          <>
            <IncludeExtras form={form} dispatch={dispatch} labelExtras={labelExtras} />
            <SendToFilter form={form} dispatch={dispatch} onlineLabel={onlineLabel} labelExtras={labelExtras} />
          </>
        ) : undefined}
        excludeExtra={filters ? <SendToExclude form={form} dispatch={dispatch} labelExtras={labelExtras} /> : undefined}
      />
      {reach && <div className="text-[12px] text-muted">{reach}</div>}
    </div>
  );
}
