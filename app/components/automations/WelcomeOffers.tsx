"use client";

import { useQuery } from "@tanstack/react-query";

import { FormBlock } from "@/components/automations/automationPage";
import { IF_TABLE, IfButton, IfInput, IfNativeSelect } from "@/components/ui/infloww";
import { useSellFolders, type SellFolder } from "@/hooks/useSellFolders";
import { relay } from "@/lib/relay";
import { cn } from "@/lib/utils";

import { LABEL_MAX, OFFER_CAPTION_MAX, OFFERS_MAX, type GtkfEdit, type OfferDraft } from "./getToKnowFansForm";
import { knobFieldId } from "./welcomeTuning";

const HINT = "text-[12px] text-muted";

export function OfferRows({ accountId, offers, prices, priceMin, priceMax, edit }: {
  accountId: string; offers: OfferDraft[]; prices: string; priceMin: number; priceMax: number;
  edit: (a: GtkfEdit) => void;
}) {
  const folders = useSellFolders(accountId);
  return (
    <div className="space-y-4">
      <div id={knobFieldId("closing_offers")} className="space-y-2">
        <div className="text-[14px] text-fg">Offers by what he wants</div>
        <p className={HINT}>
          At the close Jev reads the chat and picks the offer he is most into, then sends up to 3 items from its
          folder he does not own and was never sent (no price needed: it goes at the closing price). No clear
          pick or nothing left: the closing PPV above, or with no media there the first offer that has items.
        </p>
        {folders.error && <p className="text-[12px] text-err">Couldn&apos;t read the folders.</p>}
        {offers.map((o, i) => (
          <div key={i} data-testid="offer-row" className="flex flex-wrap items-center gap-2">
            <IfInput aria-label={`Offer ${i + 1} label`} placeholder="What he wants, e.g. feet" className="w-40"
              maxLength={LABEL_MAX} value={o.label}
              onChange={(e) => edit({ type: "offer_set", i, k: "label", v: e.target.value })} />
            <IfNativeSelect aria-label={`Offer ${i + 1} folder`} className="w-48" value={o.ref}
              onChange={(e) => edit({ type: "offer_set", i, k: "ref", v: e.target.value })}>
              <option value="" disabled>{folders.loading ? "Reading folders…" : "Pick a folder"}</option>
              <FolderOptions label="Vault folders" list={folders.vault} />
              <FolderOptions label="OF lists" list={folders.of} />
              {o.ref && ![...folders.vault, ...folders.of].some((f) => f.ref === o.ref) && (
                <option value={o.ref}>{o.ref}</option>
              )}
            </IfNativeSelect>
            <IfInput aria-label={`Offer ${i + 1} caption`} placeholder="Caption (blank = the one above)"
              className="min-w-48 flex-1" maxLength={OFFER_CAPTION_MAX} value={o.caption}
              onChange={(e) => edit({ type: "offer_set", i, k: "caption", v: e.target.value })} />
            <IfButton aria-label={`Remove offer ${i + 1}`} onClick={() => edit({ type: "offer_del", i })}>Remove</IfButton>
          </div>
        ))}
        <IfButton disabled={offers.length >= OFFERS_MAX} onClick={() => edit({ type: "offer_add" })}>
          Add offer
        </IfButton>
      </div>
      <label id={knobFieldId("closing_prices")} className="flex flex-wrap items-center gap-2 text-[14px] text-fg">
        <span>Price arms $</span>
        <IfInput aria-label="Closing PPV price arms" placeholder="e.g. 95, 145" className="w-40" value={prices}
          onChange={(e) => edit({ type: "field", k: "prices", v: e.target.value })} />
        <span className={HINT}>
          Each fan gets one of these at random to see which sells better (${priceMin} to ${priceMax}). Blank = the
          price above.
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
export interface WelcomeResults { sent: number; bought: number; price_arms: ResultRow[]; offers: ResultRow[] }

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
        Every closing PPV sent, by its price and its offer. Bought = he unlocked that message. $ per fan = what it
        made divided by fans sent. Small n means it is too early to call.
      </p>
      {q.isPending ? <p className={HINT}>Loading…</p>
        : q.isError ? <p className="text-[12px] text-err">{(q.error as Error)?.message || "Couldn't load results."}</p>
          : !q.data?.sent ? <p className={HINT}>No closing PPV sent yet.</p>
            : (
              <>
                <ResultTable title="Price" rows={q.data.price_arms} name={(k) => `$${Number(k) / 100}`} />
                <ResultTable title="Offer" rows={q.data.offers} name={(k) => (k == null || k === "" ? "Standard" : String(k))} />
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
