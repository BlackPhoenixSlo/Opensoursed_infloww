"use client";

import type { Dispatch } from "react";

import { CheckRow } from "@/components/audience/fanLists";

import { ExtraRow, NumInput } from "./NumField";
import { fieldAction, type MassAction, type MassForm } from "./massMessageReducer";

const NOT_WIRED = ["Fans who previously viewed attached media", "Fans with unread messages", "Creators"];

export function SendToExclude({ form, dispatch, labelExtras = false }: {
  form: Pick<MassForm, "recentSentOn" | "recentSentDays" | "excludeRepliedHours" | "excludeInboundHours">;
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
      {NOT_WIRED.map((label) => (
        <div key={label} title="not wired" className="opacity-50">
          <CheckRow checked={false} disabled onChange={() => {}} label={label} />
        </div>
      ))}
      <ExtraRow extra={labelExtras}>
        Fans who messaged me in the last
        <NumInput label="Fans who messaged me in the last N hrs" value={form.excludeInboundHours}
          onChange={(v) => dispatch(fieldAction("excludeInboundHours", v))} />
        hrs
      </ExtraRow>
    </div>
  );
}
