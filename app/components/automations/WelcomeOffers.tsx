"use client";

import { useQuery } from "@tanstack/react-query";

import { FormBlock } from "@/components/automations/automationPage";
import { IF_TABLE, IfInput, IfNativeSelect, IfSwitch } from "@/components/ui/infloww";
import { NoneDescribedWarning } from "@/components/vault/DescribeVaultButton";
import { useSellFolders, type SellFolder } from "@/hooks/useSellFolders";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

import { OFFERS_MAX, type GtkfEdit, type OfferDraft, type RuleLimits } from "./getToKnowFansForm";
import { knobFieldId } from "./welcomeTuning";

const HINT = "text-[12px] text-muted";

export function OfferRows({ accountId, offers, allFolders, price, prices, photos, videos, limits, edit, chatterOnly = false }: {
  accountId: string; offers: OfferDraft[]; allFolders: boolean; price: string; prices: string; photos: string; videos: string;
  limits: Pick<RuleLimits, "priceMin" | "priceMax" | "photosMax" | "videosMax" | "bundleMax">;
  edit: (a: GtkfEdit) => void;
  chatterOnly?: boolean;
}) {
  const folders = useSellFolders(accountId);
  const all = [...folders.vault, ...folders.of];
  const used = new Set(offers.flatMap((o) => o.refs));
  const add = (ref: string) => {
    const f = all.find((x) => x.ref === ref);
    if (f) edit({ type: "offer_add", ref, label: f.name || f.ref });
  };
  return (
    <div className="space-y-4">
      <div id={knobFieldId("closing_offers")} className="space-y-2">
        <div className="text-[14px] text-fg">Folders to sell from</div>
        <p className={HINT}>
          At the close Jev reads the chat and picks the folder he is most into, then sends one tease bundle from it
          (topped up from the other folders): sfw and suggestive, solo, that he does not own and was never sent.
          Exclusive nudity lets that folder give explicit items too.
        </p>
        {folders.error && <p className="text-[12px] text-err">Couldn&apos;t read the folders.</p>}
        {offers.length > 0 && (
          <ul aria-label="Closing folders" className="flex flex-wrap gap-1.5">
            {offers.map((o, i) => (
              <li key={`${i}:${o.label}`} data-testid="offer-chip"
                className="flex items-center gap-2 rounded-full bg-accent/10 py-0.5 pl-2.5 pr-1 text-[12px] text-fg">
                <span>{o.label}{o.refs.length > 1 && ` (${o.refs.length} folders)`}</span>
                <label className="flex items-center gap-1 text-fg-dim">
                  <input type="checkbox" checked={o.explicit} aria-label={`${o.label}: exclusive nudity`}
                    onChange={(e) => edit({ type: "offer_explicit", i, v: e.target.checked })} />
                  exclusive nudity
                </label>
                <button type="button" aria-label={`Remove ${o.label}`} className="rounded-full px-1 text-muted hover:text-fg"
                  onClick={() => edit({ type: "offer_del", i })}>×</button>
              </li>
            ))}
          </ul>
        )}
        <IfNativeSelect aria-label="Add a folder" className="w-56" value="" disabled={offers.length >= OFFERS_MAX}
          onChange={(e) => e.target.value && add(e.target.value)}>
          <option value="" disabled>{folders.loading ? "Reading folders…" : "Add a folder"}</option>
          <FolderOptions label="Vault folders" list={folders.vault.filter((f) => !used.has(f.ref))} />
          <FolderOptions label="OF lists" list={folders.of.filter((f) => !used.has(f.ref))} />
        </IfNativeSelect>
      </div>
      <div id={knobFieldId("closing_all_folders")} className="space-y-1">
        <IfSwitch label="All folders" aria-label="All folders" checked={allFolders}
          onChange={(v) => edit({ type: "all_set", v })} />
        <p className={HINT}>
          A short bundle tops up from the whole vault (sfw / suggestive). No folders picked: the 6 folders with the most
          tease items are used.
        </p>
        {(allFolders || offers.length > 0) && (
          <NoneDescribedWarning accountId={accountId} describe={!chatterOnly}
            text="None of the vault items are described yet, so the close has nothing to sell." />
        )}
      </div>
      <details className="space-y-3">
        <summary className="cursor-pointer text-[14px] text-fg">Advanced</summary>
        <div id={knobFieldId("bundle_photos")} className="mt-3 flex flex-wrap items-center gap-2 text-[14px] text-fg">
          <span>Bundle</span>
          <IfInput type="number" aria-label="Bundle photos" className="w-20" min={0} max={limits.photosMax} step={1}
            value={photos} onChange={(e) => edit({ type: "field", k: "photos", v: e.target.value })} />
          <span>photos +</span>
          <IfInput type="number" aria-label="Bundle videos" className="w-20" min={0} max={limits.videosMax} step={1}
            value={videos} onChange={(e) => edit({ type: "field", k: "videos", v: e.target.value })} />
          <span>videos</span>
          <span className={HINT}>
            {`Up to ${limits.bundleMax} in all. Under 10 photos or 2 videos left for him: a small offer. `}
            0 + 0 = no bundle, a small offer of up to 3 items.
          </span>
        </div>
        <label id={knobFieldId("closing_prices")} className="mt-3 flex flex-wrap items-center gap-2 text-[14px] text-fg">
          <span>Bundle price arms $</span>
          <IfInput aria-label="Closing PPV price arms" placeholder="e.g. 95, 145" className="w-40" value={prices}
            onChange={(e) => edit({ type: "field", k: "prices", v: e.target.value })} />
          <span className={HINT}>
            Each fan gets one of these at random to see which sells better (${limits.priceMin} to ${limits.priceMax}).
            Blank = the small-offer price.
          </span>
        </label>
        <label id={knobFieldId("closing_ppv_price_cents")} className="mt-3 flex flex-wrap items-center gap-2 text-[14px] text-fg">
          <span>Small offer price $</span>
          <IfInput type="number" aria-label="Closing PPV price in dollars" className="w-20" min={limits.priceMin}
            max={limits.priceMax} step={1} value={price}
            onChange={(e) => edit({ type: "field", k: "price", v: e.target.value })} />
          <span className={HINT}>${limits.priceMin} to ${limits.priceMax}</span>
        </label>
      </details>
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
