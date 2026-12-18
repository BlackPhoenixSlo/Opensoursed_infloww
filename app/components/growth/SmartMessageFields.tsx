"use client";


import { Settings } from "lucide-react";
import { Fragment, useReducer, useState } from "react";

import { VaultPicker } from "@/components/chat/VaultPicker";
import { MediaTray } from "@/components/compose/MediaTray";
import { ppvLabel } from "@/components/compose/MessageCard";
import { IfButton, IfCard, IfHelp, IfInput, IfLabel, IfNativeSelect } from "@/components/ui/infloww";
import { EditorSlot, IfModal } from "@/components/ui/ifModal";
import { IF_DATE_FIELD, IfDateInput } from "@/components/ui/ifDateInput";
import { useReportTimeZone } from "@/lib/appliedSettings";
import { MIN_PRICE, VAULT_PICK_MAX, readPrice } from "@/lib/sendGuards";
import { type VaultMedia } from "@/lib/relay";
import { fromZonedInput, toZonedInput } from "@/lib/shifts";

import {
  UNSEND_MAX_H, autoUnsendReducer, unsendMinutes, whole, type UnsendDraft,
} from "./autoUnsend";
import { scheduleSummary } from "./scheduleSummary";
import { SM_EDITOR as E } from "./smartMessagesControls";

export type Frequency = "once" | "every";

export interface SmartExtras {
  media_ids: number[];
  price_cents: number;
  starts_at: string | null;
  ends_at: string | null;
  unsend_minutes: number;
  frequency?: Frequency;
  delay_range?: [number, number] | null;
}

export function extrasOfPayload(p: Record<string, unknown> | null | undefined): Partial<SmartExtras> {
  const int = (v: unknown) => (typeof v === "number" && Number.isInteger(v) && v > 0 ? v : 0);
  const stamp = (v: unknown) => (typeof v === "string" && !Number.isNaN(Date.parse(v)) ? v : null);
  const ids = Array.isArray(p?.media_ids) ? p.media_ids.filter((x): x is number => int(x) > 0) : [];
  const out: Partial<SmartExtras> = {
    media_ids: ids,
    price_cents: ids.length ? int(p?.price_cents) : 0,
    starts_at: stamp(p?.starts_at),
    ends_at: stamp(p?.ends_at),
    unsend_minutes: int(p?.unsend_minutes),
  };
  const r = p?.delay_range;
  if (p && "delay_range" in p) {
    out.delay_range = Array.isArray(r) && r.length === 2 && r.every((x) => Number.isInteger(x))
      ? clampDelay(r[0], r[1]) : null;
  }
  return out;
}

export type ExtrasDraft = {
  media: VaultMedia[];
  price: string;
  frequency: Frequency;
  startsOn: boolean;
  startsAt: string | null;
  endsOn: boolean;
  endsAt: string | null;
  unsendOn: boolean;
  unsendH: string;
  unsendM: string;
  delayOn: boolean;
  delayA: string;
  delayB: string;
};

const DELAY_MIN = 1;
const DELAY_MAX = 60;
// OnlyFans' PPV ceiling, the Relay's PRICE_MAX_CENTS.
export const MAX_PRICE = 200;
export const MAX_PRICE_NOTE = "Maximum $200 USD";

export function clampDelay(a: number, b: number): [number, number] {
  let lo = Math.max(DELAY_MIN, Math.min(a, DELAY_MAX));
  let hi = Math.max(DELAY_MIN, Math.min(b, DELAY_MAX));
  if (lo > hi) [lo, hi] = [hi, lo];
  if (lo === hi) [lo, hi] = lo === DELAY_MAX ? [59, 60] : [lo, lo + 1];
  return [lo, hi];
}

export function extrasDraft(c: Partial<SmartExtras>, delayDefault: [number, number] = [1, 3]): ExtrasDraft {
  const unsend = c.unsend_minutes ?? 0;
  const delay = c.delay_range ?? null;
  return {
    media: (c.media_ids ?? []).map((id) => ({ id, type: "photo" }) as VaultMedia),
    price: c.price_cents ? String(c.price_cents / 100) : "",
    frequency: c.frequency ?? "once",
    startsOn: !!c.starts_at,
    startsAt: c.starts_at ?? null,
    endsOn: !!c.ends_at,
    endsAt: c.ends_at ?? null,
    unsendOn: unsend > 0,
    unsendH: String(Math.floor(unsend / 60)),
    unsendM: String(unsend % 60),
    delayOn: !!delay,
    delayA: String((delay ?? delayDefault)[0]),
    delayB: String((delay ?? delayDefault)[1]),
  };
}

export function collectExtras(
  d: ExtrasDraft, opts: { delay?: boolean; frequency?: boolean; initial?: ExtrasDraft } = {},
): SmartExtras | string {
  const price = readPrice(d.price);
  if (price === null) return E.priceMin.label;
  if (price > MAX_PRICE) return MAX_PRICE_NOTE;
  if (price > 0 && !d.media.length) return "Add media to set a price";
  if (d.startsOn && !d.startsAt) return `Pick the ${E.effective.label} date`;
  if (d.endsOn && !d.endsAt) return `Pick the ${E.expiry.label} date`;
  const starts_at = d.startsOn ? d.startsAt : null;
  const ends_at = d.endsOn ? d.endsAt : null;
  if (starts_at && ends_at && Date.parse(ends_at) <= Date.parse(starts_at)) {
    return `The ${E.expiry.label} must come after the ${E.effective.label} date`;
  }
  const unsend_minutes = unsendMinutes(d);
  if (typeof unsend_minutes === "string") return unsend_minutes;
  const out: SmartExtras = {
    media_ids: d.media.map((m) => m.id),
    price_cents: Math.round(price * 100),
    starts_at,
    ends_at,
    unsend_minutes,
  };
  if (opts.frequency) out.frequency = d.frequency;
  const i = opts.initial;
  const delayUntouched = !!i && i.delayOn === d.delayOn
    && (!d.delayOn || (i.delayA === d.delayA && i.delayB === d.delayB));
  if (opts.delay && !delayUntouched) {
    if (!d.delayOn) out.delay_range = null;
    else {
      const a = whole(d.delayA);
      const b = whole(d.delayB);
      if (a === null || b === null) return `The delay is whole minutes from ${DELAY_MIN} to ${DELAY_MAX}`;
      out.delay_range = clampDelay(a, b);
    }
  }
  return out;
}

const browserTz = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

export function SmartMessageFields({
  accountId, id, draft, onChange, delay = false, frequency = false, stop,
}: {
  accountId: string;
  id: string;
  draft: ExtrasDraft;
  onChange: (patch: Partial<ExtrasDraft>) => void;
  delay?: boolean;
  frequency?: boolean;
  stop?: Stop;
}) {
  const tz = useReportTimeZone(accountId) ?? browserTz();
  const price = readPrice(draft.price);
  const paid = !!price && price >= MIN_PRICE;

  return (
    <div className="space-y-4 text-[14px] text-fg">
      {delay && <EditorSlot name="action"><ActionRow id={id} draft={draft} onChange={onChange} /></EditorSlot>}
      <EditorSlot name="scheduling">
        <SchedulingFields id={id} draft={draft} onChange={onChange} frequency={frequency} tz={tz} />
      </EditorSlot>

      <EditorSlot name="unsend">
        <AutoUnsendButton draft={draft} onChange={onChange} paid={paid} stop={stop} />
      </EditorSlot>
    </div>
  );
}

type FieldsProps = { id: string; draft: ExtrasDraft; onChange: (patch: Partial<ExtrasDraft>) => void };

export function TriggerMediaPrice({ accountId, id, draft, onChange, note }: FieldsProps & { accountId: string; note?: string }) {
  const [picking, setPicking] = useState(false);
  const titleId = `${id}-media-title`;
  return (
    <section aria-labelledby={titleId} className="space-y-3 text-[14px] text-fg">
      <div>
        <h4 id={titleId} className="font-medium">Media & price</h4>
        {note && <IfHelp className="mt-0">{note}</IfHelp>}
      </div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <IfLabel htmlFor={`${id}-price`} className="mb-0">{E.price.label}</IfLabel>
          <span aria-hidden>$</span>
          <IfInput
            id={`${id}-price`}
            inputMode="decimal"
            placeholder="0.00"
            value={draft.price}
            onChange={(e) => onChange({ price: e.target.value })}
            className="w-[110px]"
          />
        </div>
        <span className="text-fg-dim">{ppvLabel(draft.media, readPrice(draft.price) ?? 0, 0)}</span>
      </div>
      <IfHelp className="mt-0">{E.priceMin.label}</IfHelp>
      <MediaTray
        accountId={accountId}
        attached={draft.media}
        onChange={(media) => onChange({ media: media.slice(0, VAULT_PICK_MAX) })}
        onOpenVaultPicker={() => setPicking(true)}
        selectTile
      />
      {picking && (
        <VaultPicker
          open
          onClose={() => setPicking(false)}
          accountId={accountId}
          initialSelectedIds={draft.media.map((m) => m.id)}
          onConfirm={(picked) => { onChange({ media: picked.slice(0, VAULT_PICK_MAX) }); setPicking(false); }}
        />
      )}
    </section>
  );
}

type Stop = { on: boolean; set: (on: boolean) => void; note: string } | "always";

function AutoUnsendButton({ draft, onChange, paid, stop }: Omit<FieldsProps, "id"> & { paid: boolean; stop?: Stop }) {
  const [open, dispatch] = useReducer(autoUnsendReducer, null);
  const mode = stop === undefined ? "hidden" : stop === "always" ? "always" : "edit";
  const seed = (): UnsendDraft => ({
    unsendOn: draft.unsendOn, unsendH: draft.unsendH, unsendM: draft.unsendM, stop: typeof stop === "object" ? stop.on : true,
  });
  const close = () => dispatch({ type: "close" });
  const problem = open && unsendMinutes(open);
  const save = () => {
    if (!open || typeof problem !== "number") return;
    const { unsendOn, unsendH, unsendM } = open;
    if (unsendOn !== draft.unsendOn || unsendH !== draft.unsendH || unsendM !== draft.unsendM) {
      onChange({ unsendOn, unsendH, unsendM });
    }
    if (typeof stop === "object" && open.stop !== stop.on) stop.set(open.stop);
    close();
  };
  return (
    <>
      <IfButton icon={Settings} onClick={() => dispatch({ type: "open", from: seed() })}>{E.autoUnsend.label}</IfButton>
      {open && (
        <IfModal title="Auto unsend settings" width={560} closable={false} keyboard onClose={close} footer={<>
          <IfButton onClick={close}>Cancel</IfButton>
          <IfButton variant="primary" disabled={typeof problem !== "number"} onClick={save}>Save</IfButton>
        </>}>
          <div className="space-y-3 text-[14px] text-fg">
            <label className="flex items-center gap-2 font-medium">
              <input type="checkbox" checked={open.unsendOn}
                onChange={(e) => dispatch({ type: "patch", patch: { unsendOn: e.target.checked } })} className="accent-accent" />
              {E.unsend.label}
            </label>
            <div className="flex flex-wrap items-center gap-2">
              <span>{E.unsendLead.label}</span>
              <IfInput aria-label="Unsend after (hours)" type="number" min={0} max={UNSEND_MAX_H}
                value={open.unsendH} disabled={!open.unsendOn}
                onChange={(e) => dispatch({ type: "patch", patch: { unsendH: e.target.value } })} className="w-[70px]" />
              <span>{E.unsendHours.label}</span>
              <IfInput aria-label="Unsend after (minutes)" type="number" min={0} max={59} value={open.unsendM}
                disabled={!open.unsendOn || whole(open.unsendH) === UNSEND_MAX_H}
                onChange={(e) => dispatch({ type: "patch", patch: { unsendM: e.target.value } })} className="w-[70px]" />
              <span>{E.unsendMinutes.label}</span>
            </div>
            {typeof problem === "string" && <p className="text-warn">{problem}</p>}
            {open.unsendOn && paid && (
              <IfHelp className="text-warn">A paid message is never unsent: only a free one is.</IfHelp>
            )}
            {mode !== "hidden" && (
              <div>
                <label className="flex items-center gap-2 font-medium">
                  <input type="checkbox" checked={mode === "always" || open.stop} disabled={mode === "always"}
                    onChange={(e) => dispatch({ type: "patch", patch: { stop: e.target.checked } })} className="accent-accent" />
                  Stop message sequence
                </label>
                <IfHelp className="mt-1">
                  {typeof stop === "object" ? stop.note
                    : "Once a fan replies to a message, the remaining message sequence will not be sent: always on for this Trigger"}
                </IfHelp>
              </div>
            )}
          </div>
        </IfModal>
      )}
    </>
  );
}

export function ActionRow({ id, draft, onChange }: FieldsProps) {
  return (
    <div className="space-y-2 text-[14px] text-fg">
      <span className="block font-medium">{E.action.label}</span>
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={`${id}-delay`}>{E.sendToFans.label}</label>
        <IfNativeSelect
          id={`${id}-delay`}
          value={draft.delayOn ? "on" : "off"}
          onChange={(e) => onChange({ delayOn: e.target.value === "on" })}
        >
          <option value="off">{E.delayNone.label}</option>
          <option value="on">{E.delayOn.label}</option>
        </IfNativeSelect>
        {draft.delayOn ? (
          <div className="flex flex-wrap items-center gap-2">
            <span>{E.delayRandom.label}</span>
            <IfInput aria-label="Delay from (minutes)" type="number" min={DELAY_MIN} max={DELAY_MAX} value={draft.delayA}
              onChange={(e) => onChange({ delayA: e.target.value })} className="w-[70px]" />
            <span>{E.delayTilde.label}</span>
            <IfInput aria-label="Delay to (minutes)" type="number" min={DELAY_MIN} max={DELAY_MAX} value={draft.delayB}
              onChange={(e) => onChange({ delayB: e.target.value })} className="w-[70px]" />
            <span>{E.delayMinutes.label}</span>
            <span>{E.delayTail.label}</span>
          </div>
        ) : <span>{E.delayTail.label}</span>}
      </div>
    </div>
  );
}

export function SchedulingFields({ id, draft, onChange, frequency = false, tz }: FieldsProps & {
  frequency?: boolean; tz: string;
}) {
  const summary = scheduleSummary(draft, tz, { frequency }).map((line, i) => (
    <Fragment key={line}>
      {i > 0 && <span className="max-sm:hidden"> · </span>}
      <span className="max-sm:block">{line}</span>
    </Fragment>
  ));
  return (
    <IfCard title={E.scheduling.label} collapsible defaultOpen={false} summary={summary}>
      <div className="mt-4 space-y-3 text-[14px] text-fg">
        {frequency && (
          <div role="radiogroup" aria-label={E.frequency.label} className="space-y-1">
            <span className="block font-medium">{E.frequency.label}</span>
            {(["once", "every"] as const).map((f) => (
              <label key={f} className="flex items-center gap-2">
                <input type="radio" name={`${id}-frequency`} checked={draft.frequency === f}
                  onChange={() => onChange({ frequency: f })} className="accent-accent" />
                {f === "once" ? E.once.label : E.every.label}
              </label>
            ))}
            {draft.frequency === "every" && <IfHelp className="ml-6">{E.everyHint.label}</IfHelp>}
          </div>
        )}
        <DateChoice id={`${id}-starts`} title={E.effective.label} offLabel={E.immediately.label} tz={tz}
          on={draft.startsOn} iso={draft.startsAt}
          onChange={(on, iso) => onChange({ startsOn: on, startsAt: iso })} />
        <DateChoice id={`${id}-ends`} title={E.expiry.label} offLabel={E.never.label} tz={tz}
          on={draft.endsOn} iso={draft.endsAt}
          onChange={(on, iso) => onChange({ endsOn: on, endsAt: iso })} />
        <IfHelp>Times in {tz}.</IfHelp>
      </div>
    </IfCard>
  );
}

function DateChoice({ id, title, offLabel, tz, on, iso, onChange }: {
  id: string; title: string; offLabel: string; tz: string;
  on: boolean; iso: string | null; onChange: (on: boolean, iso: string | null) => void;
}) {
  return (
    <div role="radiogroup" aria-label={title} className="flex flex-wrap items-center gap-3">
      <span className="w-[70px] text-fg-dim">{title}</span>
      <label className="flex items-center gap-1.5">
        <input type="radio" name={id} checked={!on} onChange={() => onChange(false, iso)} className="accent-accent" />
        {offLabel}
      </label>
      <label className="flex items-center gap-1.5">
        <input type="radio" name={id} checked={on} onChange={() => onChange(true, iso)} className="accent-accent" />
        {E.scheduledDate.label}
      </label>
      {on && (
        <IfDateInput
          type="datetime-local"
          aria-label={`${title} date`}
          value={iso ? toZonedInput(iso, tz) : ""}
          onChange={(e) => onChange(true, fromZonedInput(e.target.value, tz))}
          className={IF_DATE_FIELD}
        />
      )}
    </div>
  );
}
