"use client";


import { useReducer } from "react";

import { Plus } from "lucide-react";

import { EditorSlot } from "@/components/ui/ifModal";
import { IF_TABLE, IfButton, IfCard, IfHelp, IfInput, IfLearn, IfNativeSelect, IfSwitch, IfTextArea } from "@/components/ui/infloww";
import {
  useLifecycleMessageBuyers, useLifecycleMessageConfig, useSaveLifecycleMessageConfig,
  type LifecycleKind, type LifecycleMessageConfig,
} from "@/hooks/useLifecycleMessageConfig";
import { useAccountPlatform } from "@/hooks/useCan";
import { useOwnerRefusal } from "@/hooks/useOwnerRefusal";
import { useFreePageRefusal } from "@/hooks/usePaidPage";
import { fmtCents, money } from "@/lib/format";
import type { AccountPlatform, LifecycleTrigger } from "@/lib/platform";
import { cn } from "@/lib/utils";

import {
  FOLLOW_UP_DELAY_MAX as DELAY_MAX, MAX_VARIANTS, TEXT_MAX, badDelay, badMessage, badMonths, buildPayload,
  initLifecycle, lifecycleIssues, lifecycleReducer, lifecycleRefusal, lockedOn, nativeAutomationNotice, orphanMessage,
  type FollowUpDraft, type LifecycleAction, type MessageDraft,
} from "./lifecycleForm";
import { ConfigEditorSave } from "./ConfigEditorSave";
import { FirstMessageField, MessageCollections } from "./MessageCollectionsCard";
import { MEDIA_PRICE_NOTE, collectionName } from "./messageCollections";
import { SmartMessageFields, TriggerMediaPrice } from "./SmartMessageFields";
import { copyPlatformName } from "@/lib/platform";

const MAX_FOLLOW_UPS = 5;
const DISCOUNT_PERCENTS = Array.from({ length: 12 }, (_, i) => (i + 1) * 5);


export const PAID_ONLY_KINDS: ReadonlySet<LifecycleKind> = new Set<LifecycleKind>([
  "expiry_message", "expired_message", "resubscribe_message",
]);

interface Copy {
  title: string;
  blurb: string;
  example: string;
  hours?: { before: string; after: string; min: number; max: number };
}

export const LIFECYCLE_COPY: Record<LifecycleKind, Copy> = {
  expiry_message: {
    title: "Nearing expiry",
    blurb: "Sends this message to a fan whose subscription ends within the hours below and is not set to renew: once ever, or once for every subscription that nears its end.",
    example: "Hey, {name}! I think your subscription is about to end.. And I would hate it if you miss out on our latest content!",
    hours: { before: "Fan’s subscription near expiry within", after: "hour(s)", min: 1, max: 120 },
  },
  expired_message: {
    title: "Expired",
    blurb: "Sends this message to a fan whose subscription ended, the hours below after it ended: once ever, or once every time one ends.",
    example: "I miss you, {name}! Please renew your subscription to rejoin the fun!",
    hours: { before: "Fan’s subscription expired", after: "hour(s) ago", min: 12, max: 120 },
  },
  resubscribe_message: {
    title: "Resubscribe",
    blurb: "Sends this message to a fan who subscribes again after his subscription lapsed: once ever, or on every return.",
    example: "Welcome back, {name}! We're thrilled to have you again!",
  },
  birthday_message: {
    title: "Birthday",
    blurb: "Sends this message to a fan on his birthday (the Birthday in his Fan insights): once ever, or every year.",
    example: "It's your special day, {name}! Have a fantastic birthday!",
  },
};

export const expiredNote = (platform: string) =>
  ` The fan is followed first, unless his profile is paid. ${platform} may still refuse a message to a fan`
  + " whose subscription ended.";

export default function LifecycleMessageEditor({ accountId, kind, onTouched }: {
  accountId: string | null; kind: LifecycleKind;
  onTouched: () => void;
}) {
  const q = useLifecycleMessageConfig(accountId, kind);
  if (!accountId) return <p className="text-[14px] text-fg-dim">Pick a Creator first.</p>;
  if (q.isError) return <p className="text-[14px] text-err">Couldn&apos;t load this Creator&apos;s message.</p>;
  if (!q.data) return <p className="text-[14px] text-fg-dim">Loading…</p>;
  return <Form key={kind} accountId={accountId} kind={kind} initial={q.data.config} platformRefusal={q.data.refusal}
    onTouched={onTouched} />;
}

export function NativeAutomationNotice({ platform, trigger }: { platform: AccountPlatform | null; trigger: LifecycleTrigger }) {
  const notice = nativeAutomationNotice(platform, trigger);
  return notice ? <p role="status" className="rounded-md border border-warn/40 bg-warn/10 px-3 py-2 text-fg">{notice}</p> : null;
}

export function FollowUpsField({ id, steps, onChange }: {
  id: string; steps: FollowUpDraft[]; onChange: (s: FollowUpDraft[]) => void;
}) {
  const set = (i: number, patch: Partial<FollowUpDraft>) =>
    onChange(steps.map((f, j) => (j === i ? { ...f, ...patch } : f)));
  return (
    <div className="space-y-2">
      {steps.map((f, i) => (
        <div key={i} className="space-y-2 rounded-md border border-border p-3">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor={`${id}-${i}-delay`}>Wait</label>
            <IfInput
              id={`${id}-${i}-delay`}
              type="number"
              min={1}
              max={DELAY_MAX}
              value={f.delay}
              onChange={(e) => set(i, { delay: e.target.value })}
              className="w-[90px]"
            />
            <span>minute(s) to send this message</span>
            <IfButton variant="link" className="ml-auto" onClick={() => onChange(steps.filter((_, j) => j !== i))}>
              Remove
            </IfButton>
          </div>
          <IfTextArea
            aria-label={`Follow-up ${i + 1}`}
            value={f.text}
            maxLength={TEXT_MAX}
            rows={2}
            onChange={(e) => set(i, { text: e.target.value })}
          />
          {badDelay(f) && <p className="text-warn">The delay is a whole number of minutes from 1 to {DELAY_MAX}.</p>}
        </div>
      ))}
      {steps.length < MAX_FOLLOW_UPS && (
        <IfButton variant="link" icon={Plus} onClick={() => onChange([...steps, { text: "", delay: "60" }])}>
          Add message
        </IfButton>
      )}
      <IfHelp className="mt-0">
        Each message waits its minutes after the one before; a fan reply stops the rest. Media and price ride the first message only.
      </IfHelp>
    </div>
  );
}

function Form({ accountId, kind, initial, platformRefusal, onTouched }: {
  accountId: string; kind: LifecycleKind; initial: LifecycleMessageConfig; platformRefusal: string | null; onTouched: () => void;
}) {
  const copy = LIFECYCLE_COPY[kind];
  const save = useSaveLifecycleMessageConfig(accountId, kind);
  const freeRefusal = useFreePageRefusal(accountId);
  const ownerRefusal = useOwnerRefusal();
  const platform = useAccountPlatform(accountId);
  const platformName = copyPlatformName(platform);
  const refusal = lifecycleRefusal(copy.title, platformRefusal, PAID_ONLY_KINDS.has(kind) ? freeRefusal : null, platform);
  const publishRefusal = refusal ?? ownerRefusal;
  const [draft, rawDispatch] = useReducer(lifecycleReducer, undefined, () => initLifecycle(initial, copy.example));
  const dispatch = (a: LifecycleAction) => { onTouched(); rawDispatch(a); };
  const { messages, ids, selected, hours, extras } = draft;
  const m = messages[selected];
  const rules = { hours: copy.hours, refusal };
  const { problem, badHours, missingText } = lifecycleIssues({ ...draft, enabled: true }, rules);
  const id = `lm-${kind}`;
  const mid = ids[selected];
  const setMessage = (patch: Partial<MessageDraft>) => dispatch({ type: "patchMessage", id: mid, patch });
  const badAt = messages.findIndex((x, i) => i !== selected && badMessage(x));
  const hoursProblem = copy.hours && `Hours must be a whole number from ${copy.hours.min} to ${copy.hours.max}.`;

  return (
    <div className="space-y-6 text-[14px]">
      <div className="space-y-4">
        <div className="flex items-center justify-between gap-4">
          <h3 className="text-[14px] font-medium text-fg">{copy.title}</h3>
          <IfLearn tip={<>
            {copy.blurb} Fans whose moment came before you turned this on are not chased. Skip-listed, paused and
            blacklisted fans are left out. Use {"{name}"} for the fan&apos;s name. Only the owner can turn it on.
            {kind === "expired_message" && expiredNote(platformName)}
          </>} />
        </div>
        {!platformRefusal && <NativeAutomationNotice platform={platform} trigger={kind} />}
        {publishRefusal && <p className="text-warn">{publishRefusal}</p>}
        {copy.hours && (
          <EditorSlot name="action">
            <div className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
              <label htmlFor={`${id}-hours`}>{copy.hours.before}</label>
              <IfInput
                id={`${id}-hours`}
                type="number"
                min={copy.hours.min}
                max={copy.hours.max}
                value={hours}
                onChange={(e) => dispatch({ type: "setHours", hours: e.target.value })}
                className="w-[90px]"
              />
              <span>{copy.hours.after}</span>
            </div>
            {badHours && <p className="mt-2 text-[14px] text-warn">{hoursProblem}</p>}
          </EditorSlot>
        )}
        <MessageCollections
          count={messages.length}
          selected={selected}
          onSelect={(i) => rawDispatch({ type: "selectMessage", i })}
          onAdd={() => dispatch({ type: "addMessage" })}
          onDelete={(i) => dispatch({ type: "removeMessage", i })}
          shared={<TriggerMediaPrice accountId={accountId} id={id} draft={extras} note={MEDIA_PRICE_NOTE}
            onChange={(patch) => dispatch({ type: "patchExtras", patch })} />}
        >
          <FirstMessageField
            key={mid}
            id={selected ? `${id}-${selected}-text` : `${id}-text`}
            variants={m.variants}
            placeholder={copy.example}
            max={MAX_VARIANTS}
            maxLength={TEXT_MAX}
            onChange={(variants) => setMessage({ variants })}
            scripts={{ accountId, extras, onExtras: (patch) => dispatch({ type: "patchExtras", patch }) }}
          />
          <FollowUpsField id={`${id}-${selected}-fu`} steps={m.followUps}
            onChange={(followUps) => setMessage({ followUps })} />
          {kind === "expiry_message" && (
            <div className="flex flex-wrap items-center gap-2">
              <IfSwitch label="Give a renewal discount of" checked={!!m.discount} disabled={lockedOn(refusal, !!m.discount)}
                onChange={(on) => setMessage({ discount: on ? { percent: 10, months: "1" } : null })} />
              <IfNativeSelect
                aria-label="Discount percent"
                value={m.discount?.percent ?? 10}
                disabled={!m.discount}
                onChange={(e) => m.discount && setMessage({ discount: { ...m.discount, percent: Number(e.target.value) } })}
              >
                {DISCOUNT_PERCENTS.map((p) => <option key={p} value={p}>{p}%</option>)}
              </IfNativeSelect>
              <span>for</span>
              <IfInput
                aria-label="Discount months"
                type="number"
                min={1}
                max={12}
                value={m.discount?.months ?? "1"}
                disabled={!m.discount}
                onChange={(e) => m.discount && setMessage({ discount: { ...m.discount, months: e.target.value } })}
                className="w-[70px]"
              />
              <span>month(s), set just before the message goes out</span>
              {badMonths(m) && <p className="w-full text-warn">The discount runs 1 to 12 months.</p>}
            </div>
          )}
          {orphanMessage(m) && (
            <p className="text-warn">Write a first message: its follow-ups and discount go out with it.</p>
          )}
        </MessageCollections>
        <SmartMessageFields
          accountId={accountId}
          id={id}
          draft={extras}
          onChange={(patch) => dispatch({ type: "patchExtras", patch })}
          frequency
          stop="always"
        />
        {badAt >= 0 && (
          <p className="text-warn">{collectionName(badAt)} needs a fix before you can save.</p>
        )}
        {problem && <p className="text-warn">{problem}</p>}
        {missingText && <p className="text-warn">Write a message to turn this on.</p>}
        <ConfigEditorSave draft={draft} build={(d, opts) => buildPayload(d, rules, opts)} write={save.mutateAsync}
          setEnabled={(on) => rawDispatch({ type: "setEnabled", on })} pending={save.isPending} error={save.error}
          refusal={publishRefusal} />
      </div>
      <Buyers accountId={accountId} kind={kind} />
    </div>
  );
}

function Buyers({ accountId, kind }: { accountId: string; kind: LifecycleKind }) {
  const q = useLifecycleMessageBuyers(accountId, kind);
  const cur = q.data?.currency === undefined ? "USD" : q.data.currency;
  return (
    <EditorSlot name="extras">
      <IfCard title="Buyers" collapsible>
        <div className="mt-4 text-[14px]">
          {q.isError && <p className="text-err">Couldn&apos;t load the buyers.</p>}
          {q.data && (
            <>
              <IfHelp className="mb-3">
                Fans this Trigger messaged who bought within {q.data.window_days} days of it (latest 200).
              </IfHelp>
              {q.data.buyers.length === 0 ? (
                <p className="text-fg-dim">No buyers yet.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className={IF_TABLE.table}>
                    <thead>
                      <tr>
                        {["Fan", "Message", "Spent", "Purchases", "Last purchase"].map((h) => (
                          <th key={h} className={cn(IF_TABLE.th, IF_TABLE.thDivider)}>{h}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {q.data.buyers.map((b) => (
                        <tr key={`${b.fan_id}-${b.sent_at}`} className={IF_TABLE.row}>
                          <td className={IF_TABLE.td}>{b.name || (b.username ? `@${b.username}` : b.fan_id)}</td>
                          <td className={IF_TABLE.td}>{b.message}</td>
                          <td className={IF_TABLE.td}>{money(b.spent_cents, cur, fmtCents)}</td>
                          <td className={IF_TABLE.td}>{b.purchases}</td>
                          <td className={IF_TABLE.td}>{new Date(b.last_purchase_at).toLocaleDateString()}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </>
          )}
        </div>
      </IfCard>
    </EditorSlot>
  );
}
