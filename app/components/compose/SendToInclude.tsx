"use client";

import type { Dispatch } from "react";

import { ExtraRow, NumInput } from "./NumField";
import { fieldAction, type MassAction, type MassForm } from "./massMessageReducer";
import { addsFans, filterNum } from "./massSendGate";

export const SMART_LIST_ONLY = "Off while a Smart List is included: it sends to that list's fans only";

export function IncludeExtras({ form, dispatch, labelExtras = false }: {
  form: Pick<MassForm, "unreadLimit" | "recentChatHours" | "recentChatLimit" | "smartInclude">;
  dispatch: Dispatch<MassAction>;
  labelExtras?: boolean;
}) {
  const off = !addsFans(form);
  return (
    <div className="space-y-2">
      <ExtraRow extra={labelExtras}>
        Fans with unread messages, up to
        <NumInput label="Fans with unread messages (up to N)" value={form.unreadLimit} disabled={off} digits
          onChange={(v) => dispatch(fieldAction("unreadLimit", v))} />
      </ExtraRow>
      <ExtraRow extra={labelExtras}>
        Chatted with in the last
        <NumInput label="Chatted with in the last N hrs" value={form.recentChatHours} disabled={off}
          onChange={(v) => dispatch(fieldAction("recentChatHours", v))} />
        hrs, cap
        <NumInput label="Cap chatted-with to N fans" value={form.recentChatLimit} digits
          disabled={off || filterNum(form.recentChatHours) === null}
          onChange={(v) => dispatch(fieldAction("recentChatLimit", v))} />
        fans
      </ExtraRow>
      {off && <div className="text-[12px] text-fg-dim">{SMART_LIST_ONLY}</div>}
    </div>
  );
}
