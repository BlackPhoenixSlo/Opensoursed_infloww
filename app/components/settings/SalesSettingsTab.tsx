"use client";


import Link from "next/link";

import { useSettingsBlob } from "@/lib/settingsBlob";
import {
  BlobNotes, Field, FieldInput, RadioGroup, Section, SettingsPanel, Switch,
} from "@/components/settings/SettingsPanel";
import { SaveRow } from "@/components/settings/StickySaveBar";
import SettingsVersions from "@/components/settings/SettingsVersions";
import { InfoTip } from "@/components/ui/InfoTip";

type Attribution = {
  messages: "shift" | "sender" | "converters";
  posts_tips: "shift" | "converters";
  subscriptions_chatter_opt_in: boolean;
  converters_window_seconds: number;
};
type SalesBlob = {
  exclude_welcome: boolean;
  exclude_of_fee: boolean;
  multi_employee_shift: boolean;
  attribution: Attribution;
};

const DEFAULTS: SalesBlob = {
  exclude_welcome: false,
  exclude_of_fee: true,
  multi_employee_shift: false,
  attribution: { messages: "sender", posts_tips: "shift", subscriptions_chatter_opt_in: false, converters_window_seconds: 3600 },
};

const MAX_HOURS = 999;
const MAX_MINUTES = 59;

export function windowAfter(seconds: number, part: "hours" | "minutes", raw: string): number {
  const n = Math.trunc(Number(raw)) || 0;
  let hours = Math.floor(seconds / 3600);
  let minutes = Math.floor((seconds % 3600) / 60);
  if (part === "hours") hours = Math.min(Math.max(n, 0), MAX_HOURS);
  else minutes = Math.min(Math.max(n, 0), MAX_MINUTES);
  if (hours === 0 && minutes === 0) return part === "hours" ? 3600 : 60;
  return hours * 3600 + minutes * 60;
}

const NUMBER = "w-14 px-2 mx-2 [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none "
  + "[&::-webkit-outer-spin-button]:appearance-none";

const TOGGLES = [
  { key: "exclude_welcome", title: "Exclude welcome messages",
    tip: "Sales from automatic welcome messages are not credited to any employee." },
  { key: "exclude_of_fee", title: "Exclude the 20% OnlyFans fee",
    tip: "Employees are credited with what the creator keeps (80%), not the full price the fan paid." },
  { key: "multi_employee_shift", title: "Multiple employees per shift",
    tip: "Lets two or more employees be scheduled on the same creator at the same time. Off: overlapping shifts are refused." },
] as const;

const SHIFT_TIP = "The employee(s) clocked in on that creator when the sale happened get it; two on shift split it evenly. "
  + "Needs Time tracking on; without it Last message sender is used.";
const CONVERTERS_TIP = "The last chatter who messaged that fan within the Last message sender window (below) gets the sale. "
  + "Nobody in that window: the sale stays unassigned.";

const MESSAGES = [
  { value: "sender", label: "Message sender",
    tip: "Whoever sent the paid message (PPV) gets the sale, even if they were not on shift. Default." },
  { value: "shift", label: "Shift schedule", tip: SHIFT_TIP },
  { value: "converters", label: "Last message sender", tip: CONVERTERS_TIP },
] as const;
const POSTS_TIPS = [
  { value: "shift", label: "Shift schedule", tip: SHIFT_TIP },
  { value: "converters", label: "Last message sender", tip: CONVERTERS_TIP },
] as const;

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

const OPTION = "inline-flex items-center gap-2 cursor-pointer";

const GROUP = "flex flex-wrap gap-x-6 gap-y-2";

export default function SalesSettingsTab() {
  const blob = useSettingsBlob<SalesBlob>("sales", DEFAULTS);
  const v = blob.value;
  const attribution = { ...DEFAULTS.attribution, ...v.attribution };
  const attribute = (patch: Partial<Attribution>) => blob.set({ attribution: { ...attribution, ...patch } });
  const windowS = attribution.converters_window_seconds;
  const hours = Math.floor(windowS / 3600);
  const minutes = Math.floor((windowS % 3600) / 60);
  const setWindow = (part: "hours" | "minutes", raw: string) =>
    attribute({ converters_window_seconds: windowAfter(windowS, part, raw) });

  return (
    <SettingsPanel
      title="Sales Settings"
      actions={<SaveRow {...blob.save} gateNote={null} look="settings" onSave={() => blob.commit({ attribution })} />}
    >
      <BlobNotes className="mb-4" note={blob.save.gateNote} q={blob.query} />
      <SettingsVersions show="date" effective={blob.effective} history={blob.history}
        recomputes="sales credited to employees (Employee reports, the Timesheet's Recorded earnings)" />
      <Section>
        <div className="rounded-[var(--if-toggle-radius)] border border-[var(--if-line)] divide-y divide-[var(--if-line)]">
          {TOGGLES.map((t) => (
            <div key={t.key} className="h-12 px-[var(--if-row-px)] flex items-center gap-4">
              <span className="flex-1 min-w-0 flex items-center gap-1.5 text-[length:var(--if-fs)] text-[var(--if-fg)]">
                {t.title}
                <InfoTip text={t.tip} label={`About ${t.title}`} />
              </span>
              <Switch checked={v[t.key]} label={t.title} onChange={(on) => blob.set({ [t.key]: on })} />
            </div>
          ))}
        </div>
      </Section>
      <Section title="Earnings types and attribution rules">
        <div className="text-[length:var(--if-fs)] text-[var(--if-fg)]">
          <Field label="Messages" tip="Paid messages (PPV) and tips sent inside a chat.">
            <RadioGroup
              aria-label="Messages"
              name="sales-messages"
              value={attribution.messages}
              options={MESSAGES}
              onChange={(messages) => attribute({ messages })}
              rowClassName={OPTION}
              className={GROUP}
            />
          </Field>
          <Field label="Posts and Tips" tip="Paid posts and tips on posts or the profile.">
            <RadioGroup
              aria-label="Posts and Tips"
              name="sales-posts-tips"
              value={attribution.posts_tips}
              options={POSTS_TIPS}
              onChange={(posts_tips) => attribute({ posts_tips })}
              rowClassName={OPTION}
              className={GROUP}
            />
          </Field>
          <Field label="Subscriptions, Streams & Referrals"
            tip={"New subs, renewals, stream sales and referrals. Nobody sells these in chat, so by default no chatter "
              + "gets them. Tick Opt in to chatters to credit whoever was on shift."}>
            <div className={GROUP}>
              <span>Shift schedule</span>
              <label className={OPTION}>
                <input
                  type="checkbox"
                  checked={attribution.subscriptions_chatter_opt_in}
                  onChange={(e) => attribute({ subscriptions_chatter_opt_in: e.target.checked })}
                  className="w-4 h-4 accent-[var(--if-accent)] cursor-pointer"
                />
                Opt in to chatters
              </label>
            </div>
          </Field>
          <Field label="Last message sender" tip="The time window both Last message sender options use.">
            <p className="flex flex-wrap items-center">
              Sale is attributed to the last Chatter who messaged the fan within
              <FieldInput type="number" min={0} max={MAX_HOURS} step={1} aria-label="Last message sender window hours"
                value={hours} onChange={(e) => setWindow("hours", e.target.value)} className={NUMBER} />
              hours and
              <FieldInput type="number" min={0} max={MAX_MINUTES} step={1} aria-label="Last message sender window minutes"
                value={minutes} onChange={(e) => setWindow("minutes", e.target.value)} className={NUMBER} />
              minutes of the sale.
            </p>
            <p className="mt-1 text-[length:var(--if-fs-sm)] text-[var(--if-fg-3)]">
              No Chatter within {plural(hours, "hour")} and {plural(minutes, "minute")}: the sale stays unassigned.
            </p>
          </Field>
          <p className="text-[length:var(--if-fs-sm)] text-[var(--if-fg-3)]">
            Shift schedule credits sales only while{" "}
            <Link href="/settings/time-tracking" className="text-[var(--if-accent)] hover:underline underline-offset-2">
              Time tracking
            </Link>{" "}
            is on.
          </p>
        </div>
      </Section>
      <SettingsVersions show="history" effective={blob.effective} history={blob.history}
        recomputes="sales credited to employees (Employee reports, the Timesheet's Recorded earnings)" />
    </SettingsPanel>
  );
}
