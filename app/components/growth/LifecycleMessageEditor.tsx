"use client";


import { useId, useReducer } from "react";

import { VariantsField } from "@/components/compose/VariantsField";
import { IF_TABLE, IfButton, IfHelp, IfInput, IfLearn, IfNativeSelect, IfSwitch, IfTextArea, SaveRow, saveVerdict } from "@/components/ui/infloww";
import { EditorFooter } from "@/components/ui/ifModal";
import {
  useLifecycleMessageBuyers, useLifecycleMessageConfig, useSaveLifecycleMessageConfig,
  type LifecycleKind, type LifecycleMessageConfig,
} from "@/hooks/useLifecycleMessageConfig";
import { useAccountPlatform } from "@/hooks/useCan";
import { useFreePageRefusal } from "@/hooks/usePaidPage";
import { fmtCents, money } from "@/lib/format";
import type { AccountPlatform, LifecycleTrigger } from "@/lib/platform";
import { cn } from "@/lib/utils";

import {
  FOLLOW_UP_DELAY_MAX as DELAY_MAX, MAX_VARIANTS, TEXT_MAX, badDelay, badMonths, buildPayload, initLifecycle, lifecycleIssues, lifecycleReducer, lifecycleRefusal, lockedOn,
  nativeAutomationNotice,
  type FollowUpDraft, type LifecycleAction, type MessageDraft,
} from "./lifecycleForm";
import { SmartMessageFields } from "./SmartMessageFields";
import { copyPlatformName } from "@/lib/platform";

const MAX_MESSAGES = 10;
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
            <label htmlFor={`${id}-${i}-delay`}>Follow-up {i + 1}, if no reply after</label>
            <IfInput
              id={`${id}-${i}-delay`}
              type="number"
              min={1}
              max={DELAY_MAX}
              value={f.delay}
              onChange={(e) => set(i, { delay: e.target.value })}
              className="w-[90px]"
            />
            <span>minute(s)</span>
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
        <IfButton variant="link" onClick={() => onChange([...steps, { text: "", delay: "60" }])}>
          Add follow-up
        </IfButton>
      )}
      <IfHelp className="mt-0">Each follow-up waits its delay after the one before; a reply stops the rest.</IfHelp>
    </div>
  );
}

function Form({ accountId, kind, initial, platformRefusal, onTouched }: {
  accountId: string; kind: LifecycleKind; initial: LifecycleMessageConfig; platformRefusal: string | null; onTouched: () => void;
}) {
  const formId = useId();
  const copy = LIFECYCLE_COPY[kind];
  const save = useSaveLifecycleMessageConfig(accountId, kind);
  const freeRefusal = useFreePageRefusal(accountId);
  const platform = useAccountPlatform(accountId);
  const platformName = copyPlatformName(platform);
  const refusal = lifecycleRefusal(copy.title, platformRefusal, PAID_ONLY_KINDS.has(kind) ? freeRefusal : null, platform);
  const [draft, rawDispatch] = useReducer(lifecycleReducer, undefined, () => initLifecycle(initial, copy.example));
  const dispatch = (a: LifecycleAction) => { onTouched(); rawDispatch(a); };
  const { enabled, messages, hours, extras } = draft;
  const rules = { hours: copy.hours, refusal };
  const { problem, badHours, missingText } = lifecycleIssues(draft, rules);
  const payload = buildPayload(draft, rules);
  const id = `lm-${kind}`;
  const setMessage = (i: number, patch: Partial<MessageDraft>) => dispatch({ type: "patchMessage", i, patch });

  return (
    <div className="space-y-6 text-[14px]">
      <form
        id={formId}
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault();
          if (payload) save.mutate(payload);
        }}
      >
        <div className="flex items-center justify-between gap-4">
          <h3 className="text-[14px] font-medium text-fg">{copy.title}</h3>
          <IfLearn tip={<>
            {copy.blurb} Fans whose moment came before you turned this on are not chased. Skip-listed, paused and
            blacklisted fans are left out. Use {"{name}"} for the fan&apos;s name. Only the owner can turn it on.
            {kind === "expired_message" && expiredNote(platformName)}
          </>} />
        </div>
        {!platformRefusal && <NativeAutomationNotice platform={platform} trigger={kind} />}
        {/* Refused (free page or a Platform that lacks it): it can be switched off, never on. */}
        <IfSwitch label="On" checked={enabled} disabled={lockedOn(refusal, enabled)} onChange={(on) => dispatch({ type: "setEnabled", on })} />
        {refusal && <p className="text-warn">{refusal}</p>}
        {copy.hours && (
          <div className="flex flex-wrap items-center gap-2">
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
        )}
        {messages.map((m, i) => (
          <div key={i} className="space-y-4 rounded-md border border-border p-4">
            <div className="flex items-center justify-between">
              <span className="font-medium">Message {i + 1}</span>
              {messages.length > 1 && (
                <IfButton variant="link" onClick={() => dispatch({ type: "removeMessage", i })}>
                  Remove message
                </IfButton>
              )}
            </div>
            <VariantsField
              id={i ? `${id}-${i}-text` : `${id}-text`}
              label="Message"
              variants={m.variants}
              placeholder={copy.example}
              max={MAX_VARIANTS}
              maxLength={TEXT_MAX}
              onChange={(variants) => setMessage(i, { variants })}
            />
            <FollowUpsField id={`${id}-${i}-fu`} steps={m.followUps} onChange={(followUps) => setMessage(i, { followUps })} />
            {kind === "expiry_message" && (
              <div className="flex flex-wrap items-center gap-2">
                <IfSwitch label="Give a renewal discount of" checked={!!m.discount} disabled={lockedOn(refusal, !!m.discount)}
                  onChange={(on) => setMessage(i, { discount: on ? { percent: 10, months: "1" } : null })} />
                <IfNativeSelect
                  aria-label="Discount percent"
                  value={m.discount?.percent ?? 10}
                  disabled={!m.discount}
                  onChange={(e) => m.discount && setMessage(i, { discount: { ...m.discount, percent: Number(e.target.value) } })}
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
                  onChange={(e) => m.discount && setMessage(i, { discount: { ...m.discount, months: e.target.value } })}
                  className="w-[70px]"
                />
                <span>month(s), set just before the message goes out</span>
                {badMonths(m) && <p className="w-full text-warn">The discount runs 1 to 12 months.</p>}
              </div>
            )}
          </div>
        ))}
        {messages.length < MAX_MESSAGES && (
          <div>
            <IfButton variant="link" onClick={() => dispatch({ type: "addMessage" })}>
              Add message
            </IfButton>
            {messages.length > 1 && <IfHelp className="mt-0">Each fan gets one message at random.</IfHelp>}
          </div>
        )}
        <SmartMessageFields
          accountId={accountId}
          id={id}
          draft={extras}
          onChange={(patch) => dispatch({ type: "patchExtras", patch })}
          frequency
        />
        {problem && <p className="text-warn">{problem}</p>}
        {badHours && copy.hours && (
          <p className="text-warn">Hours must be a whole number from {copy.hours.min} to {copy.hours.max}.</p>
        )}
        {missingText && <p className="text-warn">Write a message to turn this on.</p>}
        <EditorFooter>
          <SaveRow form={formId} disabled={!payload} save={saveVerdict(save)} />
        </EditorFooter>
      </form>
      <Buyers accountId={accountId} kind={kind} />
    </div>
  );
}

function Buyers({ accountId, kind }: { accountId: string; kind: LifecycleKind }) {
  const q = useLifecycleMessageBuyers(accountId, kind);
  const cur = q.data?.currency === undefined ? "USD" : q.data.currency;
  return (
    <section>
      <h4 className="font-medium">Buyers</h4>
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
    </section>
  );
}
