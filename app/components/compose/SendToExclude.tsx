"use client";

import type { Dispatch } from "react";

import { CheckRow } from "@/components/audience/fanLists";

import { ExtraRow, NumInput } from "./NumField";
import { fieldAction, type MassAction, type MassForm } from "./massMessageReducer";

export function SendToExclude({ form, dispatch, labelExtras = false }: {
  form: Pick<MassForm, "recentSentOn" | "recentSentDays" | "excludeRepliedHours" | "excludeInboundHours" | "excludeViewedMedia" | "excludeUnread" | "excludeCreators">;
  dispatch: Dispatch<MassAction>;
  labelExtras?: boolean;
}) {
  const off = !form.recentSentOn;
  return (
    <div className="space-y-1 border-b border-border pb-2">
      <CheckRow checked={form.recentSentOn} onChange={() => dispatch(fieldAction("recentSentOn", off))}
        label="Fans who were sent direct messages, automated messages or priority messages recently" />
      <div className="flex flex-wrap items-center gap-2 pl-7 text-[14px] text-fg">
        within the last
        <NumInput label="Recently sent within N days" value={form.recentSentDays} disabled={off} digits
          onChange={(d) => dispatch(fieldAction("recentSentDays", d))} />
        day(s), and
        <NumInput label="Recently sent within N hours" value={form.excludeRepliedHours} disabled={off} digits
          onChange={(h) => dispatch(fieldAction("excludeRepliedHours", h))} />
        hour(s)
      </div>
      <CheckRow checked={form.excludeViewedMedia}
        onChange={() => dispatch(fieldAction("excludeViewedMedia", !form.excludeViewedMedia))}
        label="Fans who previously viewed attached media" />
      <CheckRow checked={form.excludeUnread}
        onChange={() => dispatch(fieldAction("excludeUnread", !form.excludeUnread))}
        label="Fans with unread messages" />
      <CheckRow checked={form.excludeCreators}
        onChange={() => dispatch(fieldAction("excludeCreators", !form.excludeCreators))}
        label="Creators" />
      <ExtraRow extra={labelExtras}>
        Fans who messaged me in the last
        <NumInput label="Fans who messaged me in the last N hrs" value={form.excludeInboundHours}
          onChange={(v) => dispatch(fieldAction("excludeInboundHours", v))} />
        hrs
      </ExtraRow>
    </div>
  );
}
