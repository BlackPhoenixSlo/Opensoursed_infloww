"use client";

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { IfCard } from "@/components/ui/infloww";
import type { ControlId } from "@/lib/fanvueControls";
import { fanvueQuery, toCents, useFanvueReads, type MeResp } from "@/lib/fanvueReads";
import { fmtPrice } from "@/lib/format";
import { proxyImage, thumbWidth } from "@/lib/mediaUrl";
import { useManagerControl } from "@/lib/useManagerControl";

import { ControlButton } from "./ControlButton";
import { FanvueAvatar } from "./FanvueAvatar";
import { useFanvueCreator } from "./fanvueCreator";
import { ReadFrame } from "./ReadFrame";

export const DASH = "–";
export const handle = (me: MeResp) => (me.username ? `@${me.username}` : DASH);
export const price = (me: MeResp) => (me.subscribePrice == null ? DASH : fmtPrice(toCents(me.subscribePrice)));

export function useMe() {
  const { accountId } = useFanvueCreator();
  const reads = useFanvueReads(accountId);
  return { accountId, q: useQuery(fanvueQuery(reads, accountId, "me")) };
}

export type Field = {
  label: string;
  value: (me: MeResp, accountId: string) => ReactNode;
  action?: readonly [id: ControlId, verb: string];
};
type Lacking = readonly [id: ControlId, label: string, kind?: "toggle"];

export function MeFields({ title, failed, fields, lacking = [], save }: {
  title: string;
  failed: string;
  fields: readonly Field[];
  lacking?: readonly Lacking[];
  save?: ControlId;
}) {
  const { accountId, q } = useMe();
  return (
    <div className="p-4 lg:p-6">
      <IfCard title={title} className="max-w-3xl">
        <ReadFrame query={q} failed={failed}>
          {(me) => (
            <dl className="mt-3 divide-y divide-border">
              {fields.map((f) => <Row key={f.label} label={f.label} action={f.action}>{f.value(me, accountId)}</Row>)}
            </dl>
          )}
        </ReadFrame>
        {lacking.length > 0 && (
          <dl className="divide-y divide-border border-t border-border">
            {lacking.map(([id, label, kind]) => <LacksRow key={id} id={id} label={label} kind={kind} />)}
          </dl>
        )}
        {save && (
          <div className="mt-4 flex justify-end">
            <ControlButton id={save} variant="primary">Save</ControlButton>
          </div>
        )}
      </IfCard>
    </div>
  );
}

function Row({ label, action, children }: { label: string; action?: Field["action"]; children: ReactNode }) {
  return (
    <div className="flex items-center gap-4 py-3">
      <dt className="w-28 shrink-0 text-[14px] text-fg-dim lg:w-40">{label}</dt>
      <dd className="flex min-w-0 flex-1 items-center justify-between gap-4">
        <span className="min-w-0 break-words text-[14px] text-fg">{children}</span>
        {action && <ControlButton id={action[0]} aria-label={`${action[1]} ${label.toLowerCase()}`}>{action[1]}</ControlButton>}
      </dd>
    </div>
  );
}

const LACKS_CLASS = "border border-dashed border-border text-fg-dim aria-disabled:cursor-not-allowed";

function LacksRow({ id, label, kind }: { id: ControlId; label: string; kind?: "toggle" }) {
  const c = useManagerControl(id, { field: kind !== "toggle" });
  if (!c) return null;
  return (
    <Row label={label}>
      <span className="relative inline-flex w-full max-w-xs">
        {kind === "toggle" ? (
          <button type="button" role="checkbox" aria-checked="mixed" aria-label={label} className={`h-5 w-9 rounded-full ${LACKS_CLASS}`} {...c.props} />
        ) : (
          <input type="text" aria-label={label} defaultValue="" placeholder="Not available"
            className={`h-8 w-full rounded-md bg-transparent px-2 text-[14px] ${LACKS_CLASS}`} {...c.props} />
        )}
        {c.note}
      </span>
    </Row>
  );
}

export const displayName = (me: MeResp) => me.name || DASH;
export const avatar = (me: MeResp, accountId: string) => (
  <FanvueAvatar src={proxyImage(me.avatar, accountId, null, thumbWidth(48), "cover")} name={me.name ?? me.username ?? ""} className="size-12 text-[14px]" />
);
