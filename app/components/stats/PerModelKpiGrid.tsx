"use client";


import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { PartialCells } from "@/components/ui/PartialCells";
import { Badge, Card } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";
import { fmtAgo, fmtCents, fmtDateShort, fmtInt, fmtPrice, money, parseUtc } from "@/lib/format";
import { AccountAvatarPicture, type AvatarHealth } from "@/components/ui/AccountAvatarPicture";
import { useAccounts } from "@/hooks/useAccounts";
import type { AccountMeta } from "@/lib/relay";
import { accountPlatform } from "@/lib/platform";
import { sessionConnectivity, type Connectivity } from "@/lib/sessionConnectivity";
import { withUncountedIn } from "@/components/home/reportsMath";
import { nothingCounted, UncountedSales } from "@/components/ui/UncountedSales";
import { NSS_KEYS, nssPct, nssTip } from "@/components/home/newSubsSpent";
import {
  fetchPerModelCardsRefresh,
  perModelKey,
  useAccountProfile,
  useOfSubscriberCounts,
  useOfNewFans,
  usePerModel,
  type ModelCardSnapshotData,
  type NewSubsSpent,
  type OfProfile,
  type PerModelRow,
  type PerModelResp,
} from "@/hooks/useStats";

interface Props {
  from: string | null;
  to: string | null;
}

function isPaidPage(m: PerModelRow, profile: import("@/hooks/useStats").OfProfile | null | undefined): boolean {
  if (profile) {
    if (typeof profile.subscribePrice === "number") return profile.subscribePrice > 0;
    if (typeof profile.isFree === "boolean") return !profile.isFree;
  }
  const k = m.revenue_by_kind;
  const p = m.pending_by_kind;
  return (k.subscription + k.rebill + p.subscription + p.rebill) > 0;
}

export function ofReadState(
  account: AccountMeta | undefined, accounts: { isPending: boolean; isError: boolean },
): { live: boolean; conn: Connectivity | null } | null {
  if (accounts.isError) return { live: true, conn: null };
  if (accounts.isPending) return null;
  if (!account) return { live: false, conn: { label: "Not connected", tone: "muted" } };
  const conn = sessionConnectivity(account);
  return { live: conn === null, conn };
}

const RECHECK_MS = [3_000, 10_000, 30_000] as const;
const COUNTS_STALE_MS = 2 * 20 * 60_000;

export function countsAsOf(card: Pick<ModelCardSnapshotData, "active_at" | "new_fans_at">, now = Date.now()): string | null {
  const stamps = [card.active_at, card.new_fans_at].map((s) => parseUtc(s)?.getTime()).filter((t): t is number => t != null);
  if (stamps.length === 0) return null;
  const oldest = Math.min(...stamps);
  return now - oldest > COUNTS_STALE_MS ? fmtAgo(new Date(oldest).toISOString(), now) : null;
}

function PerModelKpiGrid({ from, to }: Props) {
  const qc = useQueryClient();
  const q = usePerModel(from, to, { cards: true });
  const accountsQ = useAccounts();
  const [refreshingManual, setRefreshingManual] = useState(false);
  const recheckIdx = useRef(0);
  const accountById = useMemo(
    () => new Map((accountsQ.data?.accounts ?? []).map((a) => [a.id, a])),
    [accountsQ.data?.accounts],
  );

  const data: PerModelResp | undefined = q.data;
  const models = useMemo(() => withUncountedIn(data?.per_model ?? [], from, to), [data, from, to]);
  const anyRefreshing = models.some((m) => m.card?.refreshing);

  useEffect(() => {
    recheckIdx.current = 0;
  }, [from, to]);

  useEffect(() => {
    if (!anyRefreshing) {
      recheckIdx.current = 0;
      return;
    }
    const delay = RECHECK_MS[recheckIdx.current];
    if (delay === undefined) return;
    const id = window.setTimeout(() => {
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      recheckIdx.current += 1;
      void q.refetch();
    }, delay);
    return () => window.clearTimeout(id);
  }, [anyRefreshing, data, q]);

  const onRefreshCards = useCallback(async () => {
    setRefreshingManual(true);
    recheckIdx.current = 0;
    try {
      const next = await fetchPerModelCardsRefresh(from, to);
      qc.setQueryData(perModelKey(from, to, { cards: true }), next);
    } catch {
      void q.refetch();
    } finally {
      setRefreshingManual(false);
    }
  }, [from, to, qc, q]);

  if (q.isError) {
    return (
      <div className="text-sm text-err">
        {(q.error as Error)?.message || "Failed to load per-model stats"}
      </div>
    );
  }

  const activeUnavail = data?.active_subs_source === "unavailable";

  if (q.isPending) {
    const skeletons = accountsQ.data?.accounts ?? [];
    const count = Math.min(skeletons.length || 3, 6);
    return (
      <section className="space-y-3">
        <header className="flex items-center justify-between">
          <h2 className="text-sm font-medium text-fg">Per-model KPIs</h2>
          <span className="text-xs text-fg-dim">loading…</span>
        </header>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {Array.from({ length: count }).map((_, i) => (
            <SkeletonModelCard
              key={skeletons[i]?.id ?? `skeleton:${i}`}
              account={skeletons[i] ?? null}
            />
          ))}
        </div>
      </section>
    );
  }

  if (models.length === 0) {
    return (
      <div className="space-y-3">
        <PartialCells cells={data?.failedCells} className="text-xs" />
        <Card>
          <div className="text-sm text-fg-dim text-center py-6">
            No model activity in this window.
          </div>
        </Card>
      </div>
    );
  }

  return (
    <section className="space-y-3">
      <header className="flex items-center justify-between">
        <h2 className="text-sm font-medium text-fg">Per-model KPIs</h2>
        <div className="flex items-center gap-2">
          <span className="text-xs text-fg-dim">
            {models.length} model{models.length === 1 ? "" : "s"}
          </span>
          <button
            type="button"
            aria-label="Refresh model cards"
            title="Refresh model cards"
            disabled={refreshingManual || q.isFetching}
            onClick={() => void onRefreshCards()}
            className="inline-flex items-center gap-1 rounded-md border border-border bg-bg-elev-1 px-2 py-1 text-xs text-fg-dim hover:text-fg disabled:opacity-50"
          >
            <RefreshCw size={12} className={cn((refreshingManual || anyRefreshing) && "animate-spin")} aria-hidden />
            Refresh
          </button>
        </div>
      </header>
      <PartialCells cells={data?.failedCells} className="text-xs" />
      <div
        className={cn(
          "grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3 transition-opacity",
          q.isFetching && q.isPlaceholderData && "opacity-60",
        )}
      >
        {models.map((m) => {
          const account = accountById.get(m.account_id);
          return (
            <ModelCard
              key={m.account_id}
              m={m}
              activeUnavail={activeUnavail}
              from={from}
              to={to}
              account={account}
              accountsPending={accountsQ.isPending}
              accountsError={accountsQ.isLoadingError}
            />
          );
        })}
      </div>
      <MetricsLegend />
    </section>
  );
}

export default memo(PerModelKpiGrid);

function MetricsLegend() {
  return (
    <dl className="hidden md:block mt-1 rounded-md border border-border bg-bg-elev-1/40 p-3 text-[11px] leading-relaxed text-fg-dim space-y-1">
      <div className="text-fg-dim font-medium uppercase tracking-wide">How these are calculated</div>
      <div><span className="text-fg font-medium">Fans</span> — OF&apos;s subscriber count (subscribers.active), the same audience a mass message reaches. Read from OF and refreshed every 20 min, not our chat DB; an older read shows its age on the card.</div>
      <div><span className="text-fg font-medium">New fans (30d)</span> — new subscribers in the window from OF Statistics (free-inclusive). <em>Paid pages show <span className="text-fg font-medium">New subs</span> instead</em> = fans whose subscription began in the window (a subscription sale or OF&rsquo;s roster start, free and trial included; renewals not).</div>
      <div><span className="text-fg font-medium">LTV</span> — revenue in the window ÷ new acquisitions in that window (New fans on free pages, New subs on paid pages).</div>
      <div><span className="text-fg font-medium">ARPU</span> — revenue in the window ÷ total fans (average revenue per current fan).</div>
      <div><span className="text-fg font-medium">Messages / PPVs sold</span> — outbound messages sent and PPV unlocks attributed in the window (our DB).</div>
      <div><span className="text-fg font-medium">Revenue chips</span> — total revenue split by source: PPV (DM unlocks), Post (feed-post sales), Tip, Sub, Rebill, Other.</div>
    </dl>
  );
}

function SkeletonModelCard({ account }: { account: AccountMeta | null }) {
  return (
    <Card className="p-4 space-y-3 [content-visibility:auto] [contain-intrinsic-size:auto_240px]">
      <div className="flex items-start gap-3">
        {account ? (
          <ModelAvatar account={account} health={NO_READ} />
        ) : (
          <div aria-hidden className="w-10 h-10 rounded-full bg-bg-elev-1 border border-border shrink-0" />
        )}
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium text-fg truncate">
            {account?.nickname || account?.id || "—"}
          </div>
          <div className="text-[10px] text-muted font-mono truncate">
            {account?.id ?? "—"}
          </div>
        </div>
      </div>
      <div>
        <div className="text-2xl font-semibold tabular-nums text-fg-dim">—</div>
        <div className="text-[11px] text-fg-dim mt-0.5">total revenue · gross</div>
      </div>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 pt-2 border-t border-border text-sm">
        <Kpi label="Fans"          value="—" muted />
        <Kpi label="New fans (30d)" value="—" muted />
        <Kpi label="LTV"           value="—" muted />
        <Kpi label="ARPU"          value="—" muted />
        <Kpi label="Messages"      value="—" muted />
        <Kpi label="PPVs sold"     value="—" muted />
      </dl>
    </Card>
  );
}

type ModelCardProps = {
  m: PerModelRow; activeUnavail: boolean; from: string | null; to: string | null;
  account: AccountMeta | undefined; accountsPending: boolean; accountsError: boolean;
};

const ModelCard = memo(function ModelCard(props: ModelCardProps) {
  if (props.m.card !== undefined) {
    return <SnapshotModelCard {...props} card={props.m.card} />;
  }
  return <LegacyModelCard {...props} />;
});

function SnapshotModelCard({ m, card, activeUnavail, account, accountsPending, accountsError }: ModelCardProps & {
  card: ModelCardSnapshotData;
}) {
  const of = ofReadState(account, { isPending: accountsPending, isError: accountsError });
  const offline = of?.conn ?? null;
  const p = card.profile;
  const paid = offline ? isPaidPage(m, null) : p ? isPaidPage(m, p) : card.refreshing ? null : isPaidPage(m, null);
  return (
    <ModelCardView
      m={m}
      activeUnavail={activeUnavail}
      color={account?.color}
      offline={offline}
      profile={p}
      profileSettled={!card.refreshing || p !== null}
      hasOfId={!!of?.live && p !== null}
      paid={paid}
      totalFans={card.active_fans}
      countsPending={card.refreshing && card.active_fans == null}
      newFans={card.coverage === "unsupported" ? null : card.new_fans}
      newFansPending={card.coverage === "missing" && card.refreshing && card.new_fans == null}
      countsAge={countsAsOf(card)}
    />
  );
}

function LegacyModelCard({ m, activeUnavail, from, to, account, accountsPending, accountsError }: ModelCardProps) {
  const of = ofReadState(account, { isPending: accountsPending, isError: accountsError });
  const ofId = of?.live ? m.account_id : null;
  const offline = of?.conn ?? null;
  const platform = account ? accountPlatform(account) : "unknown";
  const profile = useAccountProfile(ofId);
  const p = profile.data ?? null;
  // Paid/free badge stays indeterminate until the OF profile settles, else the revenue fallback paints a guess that flips.
  const paid = offline ? isPaidPage(m, null) : profile.isPending ? null : isPaidPage(m, p);
  // Live OF fan count is the real total: our DB fans roster only holds fans we've chatted with.
  const counts = useOfSubscriberCounts(ofId);
  const newFansQ = useOfNewFans(ofId, from, to, platform);
  return (
    <ModelCardView
      m={m}
      activeUnavail={activeUnavail}
      color={account?.color}
      offline={offline}
      profile={p}
      profileSettled={!profile.isPending}
      hasOfId={!!ofId}
      paid={paid}
      totalFans={counts.data?.active ?? null}
      countsPending={counts.isPending}
      newFans={newFansQ.data ?? null}
      newFansPending={newFansQ.isPending}
    />
  );
}

function ModelCardView({
  m, activeUnavail, color, offline, profile: p, profileSettled, hasOfId, paid,
  totalFans, countsPending, newFans, newFansPending, countsAge = null,
}: {
  m: PerModelRow;
  activeUnavail: boolean;
  color?: string | null;
  offline: Connectivity | null;
  profile: OfProfile | null;
  profileSettled: boolean;
  hasOfId: boolean;
  paid: boolean | null;
  totalFans: number | null;
  countsPending: boolean;
  newFans: number | null;
  newFansPending: boolean;
  countsAge?: string | null;
}) {
  const kinds = m.revenue_by_kind;
  const pending = m.pending_by_kind;
  const uncounted = [m.uncounted];
  const none = nothingCounted(uncounted, m.total_revenue_cents);
  const ltvDenom = paid === true ? m.new_subs_count : newFans;
  const ltvCents =
    !none && ltvDenom && ltvDenom > 0 ? Math.round(m.total_revenue_cents / ltvDenom) : null;
  const arpuCents =
    !none && totalFans && totalFans > 0 ? Math.round(m.total_revenue_cents / totalFans) : null;
  const headline = p?.name || p?.username || m.display_name || m.account_id;
  const handle = p?.username ? `@${p.username}` : null;

  return (
    <Card className="p-4 space-y-3 [content-visibility:auto] [contain-intrinsic-size:auto_240px]">
      <div className="flex items-start gap-3">
        <ModelAvatar account={{ id: m.account_id, nickname: headline, color }}
          health={hasOfId ? { profile: p, settled: profileSettled } : NO_READ} />
        <div className="min-w-0 flex-1">
          <div className="text-sm font-medium text-fg truncate flex items-center gap-2">
            <span className="truncate">{headline}</span>
            <Badge
              color={paid == null ? "muted" : paid ? "ok" : "muted"}
              title={
                paid == null
                  ? "Loading OF profile to determine paid/free…"
                  : p && typeof p.subscribePrice === "number"
                  ? (paid
                      ? `OF subscription price = ${fmtPrice(Math.round(p.subscribePrice * 100))} (paid page)`
                      : "OF profile reports subscription price = $0 (free page)")
                  : (paid
                      ? "Account has subscription revenue in window (paid)"
                      : "No subscription revenue in window — likely free")
              }
            >
              {paid == null ? "…" : paid ? "paid" : "free"}
            </Badge>
          </div>
          <div className="text-[10px] text-muted tabular-nums truncate">
            {handle ? <>{handle} · </> : null}{m.account_id}
          </div>
        </div>
        {offline && (
          <Badge data-of-offline color={offline.tone}
            title={`No live OnlyFans session${offline.title ? ` (${offline.title})` : ""}: this card shows the ledger's figures and reads nothing from OnlyFans`}>
            {offline.label}
          </Badge>
        )}
        {activeUnavail && (
          <Badge color="warn" title="Backend couldn't read active subscription state — active subs and ARPU are not available">
            subs unavailable
          </Badge>
        )}
      </div>

      <div>
        <div className="text-2xl font-semibold tabular-nums text-fg">
          <UncountedSales entries={uncounted} cents={m.total_revenue_cents}>{money(m.total_revenue_cents, m.currency, fmtCents)}</UncountedSales>
        </div>
        {m.pending_revenue_cents > 0 && (
          <div className="text-xs text-fg-dim mt-0.5 tabular-nums">
            incl. <span className="text-warn">{money(m.pending_revenue_cents, m.currency, fmtCents)} pending</span>
            {m.pending_clears_by && ` · clears by ${fmtDateShort(m.pending_clears_by)}`}
          </div>
        )}
        <div className="text-[11px] text-fg-dim mt-0.5">total revenue · gross</div>
      </div>

      <div className="flex flex-wrap gap-1.5">
        <KindChip label="PPV"    cents={kinds.ppv}          pending={pending.ppv} currency={m.currency} />
        <KindChip label="Post"   cents={kinds.post}         pending={pending.post} currency={m.currency} />
        <KindChip label="Tip"    cents={kinds.tip}          pending={pending.tip} currency={m.currency} />
        <KindChip label="Sub"    cents={kinds.subscription} pending={pending.subscription} currency={m.currency} />
        <KindChip label="Rebill" cents={kinds.rebill}       pending={pending.rebill} currency={m.currency} />
        <KindChip label="Other"  cents={kinds.custom}       pending={pending.custom} currency={m.currency} />
      </div>

      <dl className="grid grid-cols-2 gap-x-4 gap-y-2 pt-2 border-t border-border text-sm">
        <Kpi
          label="Fans"
          value={totalFans == null ? (countsPending && !offline ? "…" : "—") : fmtInt(totalFans)}
          muted={totalFans == null}
          title="Current fans subscribed to this model — OF's own count (subscribers.active), the same audience a mass message reaches. Not our chat DB, which only holds fans we've messaged."
        />
        {paid === true ? (
          <Kpi
            label="New subs"
            value={fmtInt(m.new_subs_count)}
            title="Fans whose subscription began in the window, each once: a subscription sale (renewals not counted) or a start on OF's subscriber roster, so free and trial subscribers the roster lists count too."
          />
        ) : (
          <Kpi
            label="New fans (30d)"
            value={newFans == null ? (newFansPending && !offline ? "…" : "—") : fmtInt(newFans)}
            muted={newFans == null}
            title="New fans in the selected window (default last 30 days) — OF's own Statistics > Subscriptions count (subscriber series, free-inclusive)."
          />
        )}
        <Kpi
          label="LTV"
          value={money(ltvCents, m.currency)}
          muted={ltvCents == null}
          title={
            paid === true
              ? "Revenue in the window ÷ new subs in the window (the 'New subs' number)."
              : "Revenue in the window ÷ new fans in the window (the 'New fans' number)."
          }
        />
        <Kpi
          label="ARPU"
          value={money(arpuCents, m.currency)}
          muted={arpuCents == null}
          title="Revenue in the selected window ÷ total fans (average revenue per current fan)."
        />
        <Kpi label="Messages"    value={fmtInt(m.messages_sent)} />
        <Kpi label="PPVs sold"   value={fmtInt(m.ppv_conversions)} />
      </dl>
      {countsAge && <div data-counts-as-of className="text-[10px] text-fg-dim">OF counts as of {countsAge}</div>}
      {m.new_subs_spent && <NewSubsSpentRow nss={m.new_subs_spent} />}
    </Card>
  );
}

function NewSubsSpentRow({ nss }: { nss: NewSubsSpent }) {
  return (
    <div data-new-subs-spent className="pt-2 border-t border-border">
      <div className="text-[11px] uppercase tracking-wide text-fg-dim">New subs → spent</div>
      <dl className="grid grid-cols-4 gap-2 mt-1">
        {NSS_KEYS.map((k) => {
          const w = nss[k];
          return (
            <div key={k} title={nssTip(nss, k)} className="min-w-0">
              <dt className="text-[10px] text-fg-dim">{k}</dt>
              <dd className={cn("text-xs font-medium tabular-nums truncate", w ? "text-fg" : "text-fg-dim")}>
                {w ? `${w.spent}/${fmtInt(w.of_subs)}` : "…"}
              </dd>
              <dd className="text-[10px] tabular-nums text-fg-dim truncate">{w ? nssPct(w) : "collecting"}</dd>
            </div>
          );
        })}
      </dl>
    </div>
  );
}

const NO_READ: AvatarHealth = { profile: null, settled: false };

function ModelAvatar({ account, health }: { account: Pick<AccountMeta, "id" | "nickname" | "color">; health: AvatarHealth }) {
  return (
    <span data-model-avatar className="w-10 h-10 rounded-full overflow-hidden shrink-0 bg-bg-elev-1">
      <AccountAvatarPicture account={account} letters={1} initialClassName="text-sm font-medium" health={health} />
    </span>
  );
}

function KindChip({ label, cents, pending, currency }: { label: string; cents: number; pending: number; currency: string | null }) {
  if (!cents && !pending) return null;
  const cleared = cents - pending;
  const fmt = (c: number) => money(c, currency, fmtCents);
  return (
    <span
      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] border border-border bg-bg-elev-1 text-fg-dim"
      title={pending > 0 ? `${fmt(cents)} total — ${fmt(cleared)} cleared, ${fmt(pending)} pending` : undefined}
    >
      <span className="text-fg-dim">{label}</span>
      <span className="tabular-nums text-fg">{fmt(cents)}</span>
      {pending > 0 && (
        <span className="tabular-nums text-warn" title={`${fmt(pending)} still pending`}>·{fmt(pending)}p</span>
      )}
    </span>
  );
}

function Kpi({ label, value, muted, title }: { label: string; value: string; muted?: boolean; title?: string }) {
  return (
    <div title={title}>
      <dt className="text-[11px] uppercase tracking-wide text-fg-dim">{label}</dt>
      <dd className={cn("text-sm font-medium tabular-nums mt-0.5", muted ? "text-fg-dim" : "text-fg")}>
        {value}
      </dd>
    </div>
  );
}
