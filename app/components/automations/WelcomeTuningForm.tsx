"use client";

import { ChevronRight } from "lucide-react";
import { useId, type ReactNode } from "react";
import { flushSync } from "react-dom";

import { FormBlock, ROW, SwitchRow } from "@/components/automations/automationPage";
import { IfButton, IfInput, IfSelect, IfTextArea } from "@/components/ui/infloww";
import { cn } from "@/lib/utils";

import {
  EMPTY_OK_LISTS, isDefault, knobFieldId, wordingEdited, KIND_LABELS, LOCATION_LINES, QUESTION_LABELS,
  SECOND_DISCOUNT_WHEN, type ListKey, type NumKey, type PctKey, type SecondDiscountWhen, type SwitchKey, type TextKey,
  type TuningAction, type TuningDraft, type TuningField, type TuningMeta,
} from "./welcomeTuning";

const NUMBER = "w-24";
const HINT = "text-[12px] text-muted";

export function focusKnob(key: string, openMore: () => void) {
  const el = document.getElementById(knobFieldId(key));
  if (!el) return;
  const fold = el.closest("details");
  if (fold) fold.open = true;
  if (el.closest("[hidden]")) flushSync(openMore);
  el.scrollIntoView?.({ behavior: "smooth", block: "center" });
  const target = el.matches("input, textarea, button") ? el : el.querySelector<HTMLElement>("input, textarea, button");
  target?.focus({ preventScroll: true });
}

interface Props {
  d: TuningDraft;
  defaults: TuningDraft;
  meta: TuningMeta;
  edit: (a: TuningAction) => void;
}

function Reset({ field, label, ...p }: Props & { field: TuningField; label: string }) {
  if (isDefault(p.d, p.defaults, field)) return null;
  return (
    <IfButton variant="link" aria-label={`Reset ${label} to default`}
      onClick={() => p.edit({ type: "reset", field, defaults: p.defaults })}>
      Reset
    </IfButton>
  );
}

function NumField({ k, label, hint, step, row, ...p }: Props & {
  k: NumKey; label: string; hint: ReactNode; step?: number; row?: boolean;
}) {
  const lim = p.meta.limits[k];
  if (!lim) return null;
  const [lo, hi] = lim;
  const input = (
    <IfInput id={knobFieldId(k)} type="number" aria-label={label} className={NUMBER} min={lo} max={hi} step={step ?? 1}
      value={p.d[k]} onChange={(e) => p.edit({ type: "num", k, v: e.target.value })} />
  );
  const range = <>{hint} ({lo} to {hi}, default {p.defaults[k]})</>;
  if (row) {
    return (
      <div className={ROW}>
        <div className="flex min-h-14 items-center justify-between gap-4 py-2">
          <div className="min-w-0">
            <div className="text-[14px] text-fg">{label}</div>
            <div className="mt-0.5 text-[12px] text-muted">{range} <Reset {...p} field={k} label={label} /></div>
          </div>
          {input}
        </div>
      </div>
    );
  }
  return (
    <label className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
      <span>{label}</span>
      {input}
      <span className={HINT}>{range}</span>
      <Reset {...p} field={k} label={label} />
    </label>
  );
}

function WhenField(p: Props) {
  const label = "2nd discount opens when";
  const def = SECOND_DISCOUNT_WHEN.find((o) => o.value === p.defaults.second_discount_when)?.label;
  return (
    <div className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
      <span>{label}</span>
      <IfSelect<SecondDiscountWhen> id={knobFieldId("second_discount_when")} aria-label={label}
        value={p.d.second_discount_when} options={SECOND_DISCOUNT_WHEN} className="w-[220px]"
        onChange={(v) => p.edit({ type: "second_discount_when", v })} />
      <span className={HINT}>after the rated discount PPV, if he hasn&apos;t bought (default {def})</span>
      <Reset {...p} field="second_discount_when" label={label} />
    </div>
  );
}

function KnobSwitch({ field, label, hint, checked, onChange, children, ...p }: Props & {
  field: TuningField; label: string; hint: string; checked: boolean; onChange: (on: boolean) => void; children?: ReactNode;
}) {
  return (
    <div id={knobFieldId(field)}>
      <SwitchRow label={label} checked={checked} onChange={onChange}
        hint={<>{hint} <Reset {...p} field={field} label={label} /></>}>
        {children}
      </SwitchRow>
    </div>
  );
}

export function ImportantSettings({ fromAutomation, ...p }: Props & { fromAutomation: string | null }) {
  const { d, edit } = p;
  return (
    <FormBlock title="Important settings">
      <div className={cn(ROW, "py-3")}>
        <TextField {...p} k="welcome_line" label="Welcome message"
          hint="the first bubble of the Test chat, like the welcome he replies to live" />
        {fromAutomation && (
          <p data-testid="welcome-source" className={cn(HINT, "mt-1")}>
            The Welcome message automation is on with its own message, so the Test chat starts with its first one:
            &quot;{fromAutomation}&quot;
          </p>
        )}
      </div>
      <KnobSwitch {...p} field="rate_pic" label="Rate his pic" hint="offer to rate his dick pic after the closing PPV"
        checked={d.rate_pic} onChange={(on) => edit({ type: "rate_pic", on })}>
        <NumField {...p} k="rate_discount_pct" label="Discount %"
          hint="off the closing PPV price (2nd compounds on the 1st), never under $3" />
        <NumField {...p} k="rate_nopic_asks" label="Asks before discount anyway"
          hint="pic asks with no pic before the discount goes out anyway; 0 = no pic, no discount" />
        <WhenField {...p} />
        <NumField {...p} k="bot_max_fan_messages" label="Bot chat cap"
          hint="his messages in the whole chat before the bot stops chatting after the discounts; 0 = no chat replies after the discounts (asks and PPVs still go out)" />
      </KnobSwitch>
      <NumField {...p} row k="max_turns" label="Max replies" hint="our replies before it ends even if info is missing" />
      <NumField {...p} row k="old_fan_warmup" label="Old fan replies"
        hint="fan already past the cutoff when the chat first reaches him: chat replies before the closing PPV (sooner if he asks for content); 0 = PPV straight away" />
      <NumField {...p} row k="bot_opener_pct" label="Bot opener %"
        hint="share of new fans whose first reply is the bot opener lines; 0 = only when he asks if it's a bot" />
      <KnobSwitch {...p} field="gifs_on" label="GIFs" hint="reaction GIFs when Jev says one fits"
        checked={d.gifs_on} onChange={(on) => edit({ type: "switch", k: "gifs_on", on })} />
      <KnobSwitch {...p} field="emojis_on" label="Remove emojis" hint="on = every emoji is removed from replies"
        checked={!d.emojis_on} onChange={(on) => edit({ type: "switch", k: "emojis_on", on: !on })} />
      <KnobSwitch {...p} field="pace_on" label="Human timing" hint="waits and types like a person before each bubble"
        checked={d.pace_on} onChange={(on) => edit({ type: "pace_on", on })} />
    </FormBlock>
  );
}

export function MoreSettings({ open, setOpen, children }: {
  open: boolean; setOpen: (open: boolean) => void; children: ReactNode;
}) {
  const id = useId();
  return (
    <>
      <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}
        className="inline-flex items-center gap-1 text-[13px] text-accent hover:text-accent-hover">
        <ChevronRight aria-hidden className={cn("h-3.5 w-3.5 transition-transform", open && "rotate-90")} />
        {open ? "Show less" : "Show more settings"}
      </button>
      <div id={id} hidden={!open} className="space-y-8">{children}</div>
    </>
  );
}

export function QuestionsBlock(p: Props) {
  const { d, edit } = p;
  const n = d.questions.length;
  return (
    <FormBlock title="Questions">
      <div id={knobFieldId("questions")} className="space-y-3">
        <p className={HINT}>
          The order is a priority hint, not a script: Jev picks the open question that flows best from what he just
          said, and only that one goes to the AI and is marked as asked. Without Jev the AI gets every open question
          and the highest one is marked as asked.
        </p>
        <ol className="space-y-2">
          {d.questions.map((q, i) => {
            const label = QUESTION_LABELS[q.key] ?? q.key;
            const custom = wordingEdited(q, p.defaults);
            return (
              <li key={q.key} className="rounded-md border border-border p-2">
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex min-w-0 flex-1 items-center gap-2 text-[14px] text-fg">
                    <input type="checkbox" checked={q.on} aria-label={`Ask ${label}`}
                      onChange={(e) => edit({ type: "q_on", key: q.key, on: e.target.checked })} />
                    <span className={q.on ? undefined : "text-muted line-through"}>{i + 1}. {label}</span>
                  </label>
                  <IfButton aria-label={`Move ${label} up`} disabled={i === 0}
                    onClick={() => edit({ type: "q_move", key: q.key, dir: -1 })}>↑</IfButton>
                  <IfButton aria-label={`Move ${label} down`} disabled={i === n - 1}
                    onClick={() => edit({ type: "q_move", key: q.key, dir: 1 })}>↓</IfButton>
                </div>
                <details className="mt-1">
                  <summary className="cursor-pointer text-[12px] text-fg-dim">Wording{custom ? " (edited)" : ""}</summary>
                  <div className="mt-2 space-y-2">
                    {q.wording.map((w, j) => (
                      <div key={j}>
                        {q.key === "location" && <div className={HINT}>{LOCATION_LINES[j]}</div>}
                        <IfTextArea rows={2} aria-label={`${label} wording${q.wording.length > 1 ? ` ${j + 1}` : ""}`}
                          value={w} maxLength={p.meta.limits.text_max}
                          onChange={(e) => edit({ type: "q_wording", key: q.key, i: j, v: e.target.value })} />
                      </div>
                    ))}
                    {custom && (
                      <IfButton variant="link" aria-label={`Reset ${label} wording to default`}
                        onClick={() => edit({ type: "q_reset_wording", key: q.key, defaults: p.defaults })}>
                        Reset wording
                      </IfButton>
                    )}
                  </div>
                </details>
              </li>
            );
          })}
        </ol>
        <Reset {...p} field="questions" label="questions" />
      </div>
    </FormBlock>
  );
}

function LinesBlock({ list, title, hint, item = title, children, ...p }: Props & {
  list: ListKey; title: string; hint: ReactNode; item?: string; children?: ReactNode;
}) {
  const xs = p.d[list];
  const { variants_max: max, text_max: textMax } = p.meta.limits;
  return (
    <FormBlock title={title}>
      {children}
      <div id={knobFieldId(list)} className="space-y-2">
        <p className={HINT}>{hint}</p>
        {xs.map((s, i) => (
          <div key={i} className="flex items-start gap-2">
            <IfTextArea rows={2} aria-label={`${item} ${i + 1}`} value={s} maxLength={textMax}
              onChange={(e) => p.edit({ type: "line", list, i, v: e.target.value })} />
            <IfButton aria-label={`Remove ${item} ${i + 1}`} disabled={xs.length <= (EMPTY_OK_LISTS.includes(list) ? 0 : 1)}
              onClick={() => p.edit({ type: "line_remove", list, i })}>✕</IfButton>
          </div>
        ))}
        <div className="flex flex-wrap items-center gap-3">
          <IfButton disabled={xs.length >= max} onClick={() => p.edit({ type: "line_add", list })}>Add line</IfButton>
          <span className={HINT}>{xs.length}/{max}</span>
          <Reset {...p} field={list} label={title} />
        </div>
      </div>
    </FormBlock>
  );
}

export function StyleBlocks(p: Props) {
  return (
    <>
      <LinesBlock {...p} list="style_variants" title="Style lines"
        hint="One is picked at random for each reply, as the STYLE FOR THIS MESSAGE line." />
      <LinesBlock {...p} list="breather_variants" title="Breather lines"
        hint="Used on turns where the AI asks nothing and just reacts, so it doesn't feel like an interview." />
    </>
  );
}

export function ReplyBlock(p: Props) {
  return (
    <FormBlock title="Reply">
      <NumField {...p} k="reply_temperature" label="Temperature" step={0.05} hint="higher = more varied" />
      <NumField {...p} k="reply_max_chars" label="Max characters" hint="longest reply before it is cut" />
      <NumField {...p} k="history_tail" label="History" hint="recent messages the AI reads; more costs more" />
    </FormBlock>
  );
}

export function PaceBlock(p: Props) {
  const { d, edit } = p;
  const max = p.meta.limits.think_max;
  return (
    <FormBlock title="Reply timing">
      <p className={HINT}>
        The chat is marked seen right away. Before the first bubble it waits as long as reading his message plus
        thinking takes, minus the time the AI already spent, then types each bubble. If he texts again before a
        bubble goes out, it stops and answers everything together.
      </p>
      <NumField {...p} k="read_wpm" label="Read speed" hint="how fast his message is read, words per minute" />
      <div id={knobFieldId("think_s")} className="space-y-1">
        <div className="text-[14px] text-fg">Think time, seconds (Jev rates each message)</div>
        {Object.entries(d.think_s).map(([kind, [lo, hi]]) => {
          const label = KIND_LABELS[kind] ?? kind;
          const def = p.defaults.think_s[kind];
          return (
            <div key={kind} className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
              <span className="w-52">{label}</span>
              <IfInput type="number" aria-label={`${label} think from`} className={NUMBER} min={0} max={max} step={0.1}
                value={lo} onChange={(e) => edit({ type: "think", kind, i: 0, v: e.target.value })} />
              <span>to</span>
              <IfInput type="number" aria-label={`${label} think to`} className={NUMBER} min={0} max={max} step={0.1}
                value={hi} onChange={(e) => edit({ type: "think", kind, i: 1, v: e.target.value })} />
              {def && <span className={HINT}>default {def[0]} to {def[1]}</span>}
            </div>
          );
        })}
        <Reset {...p} field="think_s" label="think time" />
      </div>
    </FormBlock>
  );
}

function PctField({ k, pk, pctLabel, hint, ...p }: Props & { k: SwitchKey; pk: PctKey; pctLabel: string; hint: string }) {
  const { d, edit } = p;
  return (
    <label className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
      <span className={d[k] ? undefined : "text-muted"}>{pctLabel}</span>
      <IfInput id={knobFieldId(pk)} type="number" aria-label={pctLabel} className={NUMBER} min={0} max={100} step={1}
        placeholder="all" disabled={!d[k]} value={d[pk]} onChange={(e) => edit({ type: "pct", k: pk, v: e.target.value })} />
      <span className={HINT}>{hint}</span>
      <Reset {...p} field={pk} label={pctLabel} />
    </label>
  );
}

function TextField({ k, label, hint, ...p }: Props & { k: TextKey; label: string; hint: string }) {
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
        <span>{label}</span>
        <span className={HINT}>{hint}</span>
        <Reset {...p} field={k} label={label} />
      </div>
      <IfTextArea id={knobFieldId(k)} rows={2} aria-label={label} value={p.d[k]} maxLength={p.meta.limits.text_max}
        onChange={(e) => p.edit({ type: "text", k, v: e.target.value })} />
    </div>
  );
}

function LadderField(p: Props) {
  return (
    <label className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
      <span>GIF ladder</span>
      <IfInput id={knobFieldId("gif_ladder")} aria-label="GIF ladder" className="w-40" value={p.d.gif_ladder}
        onChange={(e) => p.edit({ type: "ladder", v: e.target.value })} />
      <span className={HINT}>
        GIF #1 goes out when Jev&apos;s fit reaches the first number, #2 the second, and so on; none after the last.
        One low number like 0.4 = one early GIF. (default {p.defaults.gif_ladder})
      </span>
      <Reset {...p} field="gif_ladder" label="GIF ladder" />
    </label>
  );
}

export function GifEmojiBlock(p: Props) {
  return (
    <FormBlock title="GIFs and emojis">
      <PctField {...p} k="gifs_on" pk="gif_pct" pctLabel="GIF %"
        hint="Jev scores how well a reaction GIF fits each reply; the GIF ladder below decides when one goes out. GIF % = share of those that really send. Empty = all." />
      <LadderField {...p} />
      <NumField {...p} k="gif_only_pct" label="GIF-only %"
        hint="from GIF #2, share of ladder GIFs sent alone instead of after the text; 0 = off" />
      <p className={HINT}>Never on a rating step, the closing PPV, or when he is upset, sad or mid-sext.</p>
      <PctField {...p} k="emojis_on" pk="emoji_pct" pctLabel="Emoji %"
        hint="Share of replies that keep their emojis; the rest have them removed. Empty = all." />
      <p className={HINT}>The creator&apos;s account-wide sticker and strip-emoji settings still win: off there is off here.</p>
    </FormBlock>
  );
}

export function RatePicBlock(p: Props) {
  return (
    <FormBlock title="Rate his pic">
      <p className={HINT}>
        After the closing PPV he stays in this chat. If he buys, it ends. If he doesn&apos;t, it asks for a pic; with no
        pic after the set number of asks (or if he goes quiet) the discount goes out anyway.
        A pic is read by Qwen and checked by Jev: a dick pic gets a flattering rating, then the closing media again at
        a discount. Anything that could be a minor or is unclear gets no reply, the fan is paused and tagged
        &quot;check pic&quot; for a human. Needs the creator&apos;s Qwen (DeepInfra) and Jev keys and a closing PPV;
        without them it stays off.
      </p>
      <NumField {...p} k="rate_after_exchanges" label="Ask after"
        hint="his messages after the PPV without a buy; as many again after the ask with no pic ends it" />
      <TextField {...p} k="rate_ask_line" label="Ask line" hint="sent as written" />
      <SwitchField {...p} k="personal_ask_on" label="Personal ask"
        text="Pic asks set in his job or hobby (coder: in front of his mac with a claude session open)" />
      <p className={HINT}>Nothing matched or a custom ask line → the lines as written.</p>
      <TextField {...p} k="rate_discount_headline" label="Discount headline"
        hint="first line of the discount caption, big blue bold on OnlyFans; {pct} becomes the real % off" />
      <TextField {...p} k="rate_discount_caption" label="Discount caption"
        hint="line under the headline; with {pct} in it the headline is left out" />
      <SwitchField {...p} k="rich_rate_on" label="Rich rating"
        text="OnlyFans only: score big blue bold, % off bold in offer lines" />
      <SwitchField {...p} k="react_first_on" label="React first"
        text="Before an ask, offer or bot line, one short AI line reacts to what he just said" />
      <TextField {...p} k="rate_unclear_line" label="Clearer-pic line" hint="sent once when the pic is too dark or blurry to rate" />
      <TextField {...p} k="rate_reask_line" label="Ask-again line" hint="asks for the pic again when he chats on without one" />
      <TextField {...p} k="rate_nopic_caption" label="No-pic caption"
        hint="caption of the discount sent with no pic; {pct} becomes the real % off" />
      <NumField {...p} k="rate_nopic_wait_min" label="Silent wait (min)"
        hint="if he goes quiet this long it asks again unprompted (at most twice), then sends the discount" />
    </FormBlock>
  );
}

export function EarlyCloseBlock(p: Props) {
  return (
    <FormBlock title="Early close">
      <SwitchField {...p} k="early_close" label="Early close"
        text="Send the closing PPV early when he asks for content near the end" />
      <p className={HINT}>
        When he asks for a pic or says he wants it close to the last message, the bot teases him instead of saying no,
        then sends the closing PPV. Needs a closing PPV; without one it stays off.
      </p>
      <NumField {...p} k="early_close_lead" label="Window opens"
        hint="messages before the cutoff where an ask counts (2 with a cutoff of 10 = from his 8th message)" />
      <NumField {...p} k="early_tease_turns" label="Tease turns"
        hint="teasing replies before the PPV goes out; 0 = send it on the ask" />
    </FormBlock>
  );
}

export function HaggleBlock(p: Props) {
  return (
    <FormBlock title="Haggle">
      <p className={HINT}>
        After the closing PPV, when he asks for a lower price or more content, the bot offers the discount for a pic of
        his dick. Each fan is picked once: some get a playful no first and the offer on his next message, the rest get
        the offer right away.
      </p>
      <NumField {...p} k="haggle_tease_pct" label="Tease first %"
        hint="share of fans who get the playful no before the offer; 0 = always offer right away" />
      <SwitchField {...p} k="haggle_nudge_on" label="Nudges" text="Nudge him when he got the offer but sent no pic" />
      <NumField {...p} k="haggle_max_nudges" label="Max nudges"
        hint="nudges before it gives up and your team takes over" />
    </FormBlock>
  );
}

function SwitchField({ k, label, text, ...p }: Props & { k: SwitchKey; label: string; text: string }) {
  return (
    <label className="flex items-center gap-2 text-[14px] text-fg">
      <input id={knobFieldId(k)} type="checkbox" checked={p.d[k]} aria-label={label}
        onChange={(e) => p.edit({ type: "switch", k, on: e.target.checked })} />
      <span>{text}</span>
      <Reset {...p} field={k} label={label} />
    </label>
  );
}

export function ClosingSellBlock(p: Props) {
  return (
    <FormBlock title="Closing sell">
      <SwitchField {...p} k="sell_on" label="Sell bubbles" text="Send short sell bubbles under the closing PPV" />
      <p className={HINT}>
        Typed one by one under any closing PPV (bundle, offer or standard). They stop the moment he replies, buys, or a
        chatter writes.
      </p>
      <NumField {...p} k="sell_min" label="Bubbles min" hint="fewest bubbles a fan gets, picked per fan" />
      <NumField {...p} k="sell_max" label="Bubbles max" hint="most bubbles a fan gets" />
      <NumField {...p} k="sell_pct" label="Sell bubbles %"
        hint="share of fans who get them, picked per fan; the rest get none, to compare buy rates; 100 = all" />
      <SwitchField {...p} k="personal_caption_on" label="Personal caption"
        text="Closing PPV caption built from what he told us (name, city, job)" />
      <p className={HINT}>Too little known about him → the normal closing caption.</p>
    </FormBlock>
  );
}

export function BotOpenerBlock(p: Props) {
  return (
    <LinesBlock {...p} list="bot_opener_lines" title="Bot opener" item="Bot opener line"
      hint="Sent as written, one bubble each, no rewrite, typos or emoji changes. A photo he sends after them is rated like in Rate his pic (no discount PPV); then the normal chat goes on.">
      <p className={HINT}>
        Also sent, once, to any fan who asks if he's talking to a bot, AI or a real person, whatever the %. Off for everyone when the
        persona says never to admit being AI, or without the creator&apos;s Qwen and Jev keys. The results card
        compares the two openers and counts the fans who asked on their own.
      </p>
    </LinesBlock>
  );
}

export function RatedBotLinesBlock(p: Props) {
  return (
    <LinesBlock {...p} list="bot_rated_lines" title="Rated-fan bot lines" item="Rated-fan bot line"
      hint="Sent as written, once, when a fan who already got a rating asks if he's talking to a bot. The last line asks for one photo with his face and dick together: that photo is re-rated with a line about his face (no second discount). A face-only photo gets one line about his face, then the last line again, once. Anything that might show someone under 18 pauses the fan for a human. Remove every line to turn it off." />
  );
}
