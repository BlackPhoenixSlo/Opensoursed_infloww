"use client";

import { useQuery } from "@tanstack/react-query";

import { FormBlock } from "@/components/automations/automationPage";
import { IF_TABLE, IfButton, IfInput, IfNativeSelect } from "@/components/ui/infloww";
import { useSellFolders, type SellFolder } from "@/hooks/useSellFolders";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

import {
  FOLDERS_MAX, LABEL_MAX, OFFER_CAPTION_MAX, OFFERS_MAX, type GtkfEdit, type OfferDraft, type RuleLimits,
} from "./getToKnowFansForm";
import { knobFieldId } from "./welcomeTuning";

const HINT = "text-[12px] text-muted";

export function OfferRows({ accountId, offers, prices, photos, videos, limits, edit }: {
  accountId: string; offers: OfferDraft[]; prices: string; photos: string; videos: string;
  limits: Pick<RuleLimits, "priceMin" | "priceMax" | "photosMax" | "videosMax" | "bundleMax">;
  edit: (a: GtkfEdit) => void;
}) {
  const folders = useSellFolders(accountId);
  const all = [...folders.vault, ...folders.of];
  const nameOf = (ref: string) => {
    const f = all.find((x) => x.ref === ref);
    return f ? `${f.name || f.ref} (${f.count})` : ref;
  };
  return (
    <div className="space-y-4">
      <div id={knobFieldId("closing_offers")} className="space-y-2">
        <div className="text-[14px] text-fg">Offers by what he wants</div>
        <p className={HINT}>
          At the close Jev reads the chat and picks the offer he is most into, then sends one tease bundle: sfw and
          suggestive photos and videos from its folders (topped up from the other offers&apos; folders), solo, that he
          does not own and was never sent. Too few tease items, or no clear pick: the closing PPV above at its price;
          with no media there, the bundle led by the first offer, else no PPV.
        </p>
        {folders.error && <p className="text-[12px] text-err">Couldn&apos;t read the folders.</p>}
        {offers.map((o, i) => (
          <div key={i} data-testid="offer-row" className="space-y-1.5 rounded-md border border-border p-2">
            <div className="flex flex-wrap items-center gap-2">
              <IfInput aria-label={`Offer ${i + 1} label`} placeholder="What he wants, e.g. feet" className="w-40"
                maxLength={LABEL_MAX} value={o.label}
                onChange={(e) => edit({ type: "offer_set", i, k: "label", v: e.target.value })} />
              <IfNativeSelect aria-label={`Offer ${i + 1} folder`} className="w-48" value=""
                disabled={o.refs.length >= FOLDERS_MAX}
                onChange={(e) => e.target.value && edit({ type: "offer_ref_add", i, ref: e.target.value })}>
                <option value="" disabled>
                  {folders.loading ? "Reading folders…" : o.refs.length ? "Add a folder" : "Pick a folder"}
                </option>
                <FolderOptions label="Vault folders" list={folders.vault.filter((f) => !o.refs.includes(f.ref))} />
                <FolderOptions label="OF lists" list={folders.of.filter((f) => !o.refs.includes(f.ref))} />
              </IfNativeSelect>
              <IfInput aria-label={`Offer ${i + 1} caption`} placeholder="Caption (blank = the one above)"
                className="min-w-48 flex-1" maxLength={OFFER_CAPTION_MAX} value={o.caption}
                onChange={(e) => edit({ type: "offer_set", i, k: "caption", v: e.target.value })} />
              <IfButton aria-label={`Remove offer ${i + 1}`} onClick={() => edit({ type: "offer_del", i })}>Remove</IfButton>
            </div>
            {o.refs.length > 0 && (
              <ul aria-label={`Offer ${i + 1} folders`} className="flex flex-wrap gap-1.5">
                {o.refs.map((ref) => (
                  <li key={ref} className="flex items-center gap-1 rounded-full bg-accent/10 py-0.5 pl-2.5 pr-1 text-[12px] text-fg">
                    {nameOf(ref)}
                    <button type="button" aria-label={`Remove folder ${nameOf(ref)} from offer ${i + 1}`}
                      className="rounded-full px-1 text-muted hover:text-fg"
                      onClick={() => edit({ type: "offer_ref_del", i, ref })}>×</button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        ))}
        <IfButton disabled={offers.length >= OFFERS_MAX} onClick={() => edit({ type: "offer_add" })}>
          Add offer
        </IfButton>
      </div>
      <div id={knobFieldId("bundle_photos")} className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
        <span>Bundle</span>
        <IfInput type="number" aria-label="Bundle photos" className="w-20" min={0} max={limits.photosMax} step={1}
          value={photos} onChange={(e) => edit({ type: "field", k: "photos", v: e.target.value })} />
        <span>photos +</span>
        <IfInput type="number" aria-label="Bundle videos" className="w-20" min={0} max={limits.videosMax} step={1}
          value={videos} onChange={(e) => edit({ type: "field", k: "videos", v: e.target.value })} />
        <span>videos</span>
        <span className={HINT}>
          {`Up to ${limits.bundleMax} in all. Under 10 photos or 2 videos left for him: the closing PPV above. `}
          0 + 0 = no bundle, up to 3 items from the offer&apos;s folders.
        </span>
      </div>
      <label id={knobFieldId("closing_prices")} className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
        <span>Bundle price arms $</span>
        <IfInput aria-label="Closing PPV price arms" placeholder="e.g. 95, 145" className="w-40" value={prices}
          onChange={(e) => edit({ type: "field", k: "prices", v: e.target.value })} />
        <span className={HINT}>
          Each fan gets one of these at random to see which sells better (${limits.priceMin} to ${limits.priceMax}).
          Only a bundle takes these; blank = the price above.
        </span>
      </label>
    </div>
  );
}

function FolderOptions({ label, list }: { label: string; list: SellFolder[] }) {
  if (list.length === 0) return null;
  return (
    <optgroup label={label}>
      {list.map((f) => <option key={f.ref} value={f.ref}>{`${f.name || f.ref} (${f.count})`}</option>)}
    </optgroup>
  );
}

interface ResultRow { key: string | number | null; sent: number; bought: number; buy_rate: number; usd_per_fan: number }
interface OpenerRow { key: string; fans: number; pics: number; bought: number; buy_rate: number; usd_per_fan: number }
export interface WelcomeResults {
  sent: number; bought: number; arms?: ResultRow[]; price_arms: ResultRow[]; offers: ResultRow[]; bundles?: ResultRow[];
  opener_arms?: OpenerRow[];
}

const ARM_NAMES: Record<string, string> = {
  bundle: "Tease bundle", offer: "Offer folder pick", standard: "Standard closing PPV",
};
const OPENER_NAMES: Record<string, string> = {
  bot_rate: "\"im a bot\" + rate", normal: "Normal reply", asked: "\"im a bot\" + rate (he asked)",
};

const pct = (r: number) => `${Math.round(r * 1000) / 10}%`;
const usd = (n: number) => `$${n.toFixed(2)}`;

export function ClosingResults({ accountId }: { accountId: string }) {
  const q = useQuery({
    queryKey: ["welcome-chatter-results", accountId],
    queryFn: () => relay.get<WelcomeResults>(`/admin/welcome-chatter/results?account_id=${encodeURIComponent(accountId)}`,
      { accountId, priority: "background" }),
    staleTime: 60_000,
  });
  return (
    <FormBlock title="Closing PPV results">
      <p className={HINT}>
        Every closing PPV sent, by what was sent, its offer and its bundle; the price table counts bundles only (only
        they take the price arms). Bought = he unlocked that message. $ per fan = what it made divided by fans sent.
        Small n means it is too early to call.
      </p>
      {!!q.data?.opener_arms?.length && <OpenerTable rows={q.data.opener_arms} />}
      {q.isPending ? <p className={HINT}>Loading…</p>
        : q.isError ? <p className="text-[12px] text-err">{(q.error as Error)?.message || "Couldn't load results."}</p>
          : !q.data?.sent ? <p className={HINT}>No closing PPV sent yet.</p>
            : (
              <>
                {!!q.data.arms?.length && (
                  <ResultTable title="Arm" rows={q.data.arms} name={(k) => ARM_NAMES[String(k)] ?? String(k)} />
                )}
                {!!q.data.price_arms.length && (
                  <ResultTable title="Bundle price" rows={q.data.price_arms} name={(k) => `$${Number(k) / 100}`} />
                )}
                <ResultTable title="Offer" rows={q.data.offers} name={(k) => (k == null || k === "" ? "Standard" : String(k))} />
                {!!q.data.bundles?.length && (
                  <ResultTable title="Bundle" rows={q.data.bundles}
                    name={(k) => (k == null || k === "" ? "No bundle" : String(k).replace("+", " pics + ") + " vids")} />
                )}
              </>
            )}
    </FormBlock>
  );
}

function ResultTable({ title, rows, name }: { title: string; rows: ResultRow[]; name: (k: ResultRow["key"]) => string }) {
  return (
    <div className="overflow-x-auto">
      <table aria-label={`Results by ${title.toLowerCase()}`} className={IF_TABLE.table}>
        <thead>
          <tr>
            {[title, "Fans sent (n)", "Bought", "Buy rate", "$ per fan"].map((h) => (
              <th key={h} className={cn(IF_TABLE.th, "h-9")}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={String(r.key)} className={IF_TABLE.row}>
              <td className={cn(IF_TABLE.td, "py-2")}>{name(r.key)}</td>
              <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{r.sent}</td>
              <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{r.bought}</td>
              <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{pct(r.buy_rate)}</td>
              <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{usd(r.usd_per_fan)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function OpenerTable({ rows }: { rows: OpenerRow[] }) {
  return (
    <div className="space-y-1">
      <p className={HINT}>
        First reply, per fan: the bot lines or the normal reply. Pics = fans who sent a photo after either; bought =
        he unlocked the closing PPV; $ per fan = closing + discount PPV money divided by every fan in that arm.
      </p>
      <div className="overflow-x-auto">
        <table aria-label="Results by opener" className={IF_TABLE.table}>
          <thead>
            <tr>
              {["Opener", "Fans (n)", "Pics sent", "Closing bought", "Buy rate", "$ per fan"].map((h) => (
                <th key={h} className={cn(IF_TABLE.th, "h-9")}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key} className={IF_TABLE.row}>
                <td className={cn(IF_TABLE.td, "py-2")}>{OPENER_NAMES[r.key] ?? r.key}</td>
                <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{r.fans}</td>
                <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{r.pics}</td>
                <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{r.bought}</td>
                <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{pct(r.buy_rate)}</td>
                <td className={cn(IF_TABLE.td, "py-2 tabular-nums")}>{usd(r.usd_per_fan)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
