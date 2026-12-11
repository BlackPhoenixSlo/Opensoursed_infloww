"use client";

import { MP } from "@/lib/messagesPro";
import { extraTitle } from "@/lib/openinflowwwwExtras";
import { type FanRecord } from "@/lib/relay";
import { cn, fmtRelTime } from "@/lib/utils";
import { JsonBlock } from "@/components/ui/JsonBlock";
import { LANGUAGE_OPTIONS } from "./FanDrawerParts";
import { PicRatingGrid } from "./PicRatingGrid";

const LANG_LABEL: Record<string, string> = Object.fromEntries(LANGUAGE_OPTIONS.map((l) => [l.code, l.label]));

function fmtCommStyle(cs: Record<string, unknown> | undefined): string {
  if (!cs) return "";
  return Object.entries(cs).filter(([, v]) => v === true).map(([k]) => k.replace(/_/g, " ")).join(", ");
}

function petLabel(p: unknown): string {
  if (p && typeof p === "object") {
    const o = p as Record<string, unknown>;
    return [o.kind, o.name].filter(Boolean).join(" ") || JSON.stringify(o);
  }
  return String(p);
}

export function ProfileCard({ fan }: { fan: FanRecord }) {
  const p = fan.profile;
  const facts: [string, string | null | undefined][] = [
    ["Age", fan.his_age],
    ["Location", [fan.home_city, fan.home_country].filter(Boolean).join(", ") || null],
    ["Job", fan.occupation],
    ["Employer", fan.employer],
    ["Relationship", fan.relationship_status],
    ["Stage", fan.relationship_stage],
    ["Kids", fan.has_kids == null ? null : fan.has_kids ? "yes" : "no"],
    ["Pets", Array.isArray(fan.pets) && fan.pets.length ? fan.pets.map(petLabel).join(", ") : null],
    ["Style", fmtCommStyle(fan.communication_style) || null],
  ];
  const shown = facts.filter(([, v]) => v);
  const timeline = (fan.recent_events_timeline ?? []).filter((t) => t?.event);
  const richNote = p?.rich_note?.trim();
  const langCode = fan.language ?? "";
  const nothing = !richNote && shown.length === 0 && timeline.length === 0 &&
    !(p?.q?.length) && !(p?.tease?.length) && !fan.pic_rating?.bucket;

  return (
    <div title={extraTitle("Generated profile note")} className="rounded-lg border border-[var(--inf-card-border,var(--color-border))] bg-[var(--inf-card,var(--color-bg-elev-1))]/40 p-3">
      <div className="flex items-center justify-between mb-2">
        <span className={cn(MP.ours.FanDrawer.sectionHeading, "text-fg-dim uppercase")}>AI profile</span>
        <div className="flex items-center gap-2">
          {langCode ? (
            <span className={cn(MP.ours.FanDrawer.langChip, "border-border text-fg-dim")}
              title={fan.language_source === "manual" ? "Manual override" : "Auto-detected"}>
              🌐 {LANG_LABEL[langCode] ?? langCode}
              {fan.language_source === "manual" ? " · pinned" : ""}
            </span>
          ) : null}
          {p?.last_generated_at ? (
            <span className={cn(MP.ours.FanDrawer.profileMeta, "text-fg-dim")}>{fmtRelTime(p.last_generated_at)}</span>
          ) : null}
        </div>
      </div>

      {nothing ? (
        <div className={cn(MP.ours.FanDrawer.profileText, "text-fg-dim")}>No profile yet — gen_info fills this once he chats a little.</div>
      ) : (
        <div className="flex flex-col gap-3">
          {richNote ? (
            <div className={cn(MP.ours.FanDrawer.profileNote, "text-fg whitespace-pre-line")}>{richNote}</div>
          ) : null}

          {shown.length ? (
            <div className="grid grid-cols-2 gap-x-3 gap-y-1">
              {shown.map(([k, v]) => (
                <div key={k} className={MP.ours.FanDrawer.profileText}>
                  <span className="text-fg-dim">{k}: </span><span className="text-fg">{v}</span>
                </div>
              ))}
            </div>
          ) : null}

          {fan.pic_rating?.bucket ? (
            <div>
              <div className={cn(MP.ours.FanDrawer.timelineLabel, "text-fg-dim uppercase")}>Pic rating</div>
              <PicRatingGrid rating={fan.pic_rating} cellClass={MP.ours.FanDrawer.profileText} />
              <JsonBlock label="Rating JSON" value={fan.pic_rating_json} testId="pic-rating-json" className="mt-1" />
            </div>
          ) : null}

          {timeline.length ? (
            <div>
              <div className={cn(MP.ours.FanDrawer.timelineLabel, "text-fg-dim uppercase")}>Timeline</div>
              <ul className="space-y-0.5">
                {timeline.slice(-6).reverse().map((t, i) => (
                  <li key={i} className={cn(MP.ours.FanDrawer.profileText, "text-fg-dim")}>
                    <span className={cn(MP.ours.FanDrawer.profileMeta, "font-mono")}>{t.date}</span> · <span className="text-fg">{t.event}</span>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {p?.q?.length || p?.tease?.length ? (
            <div className={cn(MP.ours.FanDrawer.profileMeta, "text-fg-dim")}>
              {p?.q?.length ? <div>{p.q.length} question{p.q.length > 1 ? "s" : ""} + {p?.tease?.length ?? 0} tease{(p?.tease?.length ?? 0) > 1 ? "s" : ""} ready</div> : null}
            </div>
          ) : null}
        </div>
      )}
    </div>
  );
}
