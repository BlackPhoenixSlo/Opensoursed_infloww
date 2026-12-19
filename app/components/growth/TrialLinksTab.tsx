"use client";


import { useId, useState } from "react";
import { GitMerge, RotateCw, Tag } from "lucide-react";

import { Badge, ExtraTag, Input } from "@/components/ui/primitives";
import { HbButton, HbModal, HB_TABLE } from "@/components/ui/infloww";
import { SectionTitle, StatCard } from "@/components/home/ReportsCharts";
import { SelectInput, errMsg } from "@/components/growth/_bits";
import { CopyButton } from "@/components/ui/CopyButton";
import { useTrialLinks, useCreateTrialLink, useDeleteTrialLink, type TrialLink } from "@/hooks/useGrowth";
import { useGrowthCreator } from "@/hooks/useAccounts";
import { useAccountPlatform } from "@/hooks/useCan";
import { useUser } from "@/contexts/UserContext";
import LinkEditDialog, { LinkBatchEditDialog } from "@/components/growth/LinkEditDialog";
import ShareLinksPanel from "@/components/growth/ShareLinksPanel";
import LinkMetaFields, { FieldLabel, LinkSourceField, META_LOST, useLinkMetaFields } from "@/components/growth/LinkMetaFields";
import LinksListFrame, {
  CreatorFilter, FilterSelect, FrameTabs, GrowthHbFrame, RowActions, Switch, Unreachable, dateOnly, downloadCsv,
  unreachableText, useFrameFilters, useMetaFilter, useSessionGone,
  type FrameCol,
} from "@/components/growth/LinksListFrame";
import { createdDay } from "@/components/growth/frameDates";
import OfferClaimers from "@/components/growth/OfferClaimers";
import { DASH, TRIAL_TIPS, aeps, count, money, profit, roi, share, updatedAgo } from "@/components/growth/linkMetrics";
import { claimsText } from "@/components/growth/offerFormat";
import { fmtPrice } from "@/lib/format";
import { EXPIRATIONS, TRIAL_DEFAULTS, TRIAL_DURATIONS, TRIAL_LIMITS, trialBody, type TrialForm } from "@/lib/ofMirrorOffers";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { ofErrorMessage } from "@/lib/ofMirrorWrites";
import { copyPlatformName } from "@/lib/platform";
import { cn } from "@/lib/utils";

export function trialFigures(l: TrialLink | null, net: boolean): Array<{ title: string; tip?: string; value: string }> {
  const m = l?.metrics;
  const earnings = m ? (net ? m.earnings_net_cents : m.earnings_cents) : null;
  const cost = l?.promo_cost_cents ?? null;
  return [
    { title: "Spend/Claim", tip: TRIAL_TIPS.spendClaim, value: share(m?.fans_who_spent, m?.fans_counted) },
    { title: "Promo cost", tip: TRIAL_TIPS.promoCost, value: cost ? fmtPrice(cost) : DASH },
    { title: "Earnings", tip: TRIAL_TIPS.earnings, value: earnings == null ? DASH : money(earnings) },
    { title: "Fans who spent", value: m?.fans_who_spent == null ? DASH : String(m.fans_who_spent) },
    { title: "Profit", tip: TRIAL_TIPS.profit, value: profit(earnings, cost) },
    { title: "AEPS", tip: TRIAL_TIPS.aeps, value: aeps(earnings, m?.fans_counted) },
    { title: "ROI", tip: TRIAL_TIPS.roi, value: roi(earnings, cost) },
  ];
}

const FIGURE_WIDTH: Record<string, number> = {
  "Spend/Claim": 159, "Promo cost": 139, Earnings: 139, "Fans who spent": 185, Profit: 139, AEPS: 123, ROI: 139,
};

const META_COLS: Array<FrameCol<TrialLink> & { has: (l: TrialLink) => boolean }> = [
  { title: "Source", width: 120, has: (l) => !!l.link_source, cell: (l) => l.link_source || DASH },
  { title: "Tag", width: 180, has: (l) => !!l.tags?.length, cell: (l) => (l.tags?.length ? l.tags.join(", ") : DASH) },
  {
    title: "List", width: 180, has: (l) => !!(l.list_name || l.list_id),
    cell: (l) => l.list_name || (l.list_id ? `List ${l.list_id}` : DASH),
  },
];

export const metricsTitle = (platform: string) =>
  `Earnings and Fans who spent: the claimers ${platform} lists under each link, with their spend in our ledger since they claimed. Read again when over an hour old.`;

export const refreshTitle = (platform: string) => `${EXTRA_LABEL}: read ${platform} again`;

export const deleteBody = (platform: string) =>
  `The link is deleted on ${platform} and can no longer be claimed. This action cannot be undone.`;

const keyOf = (l: TrialLink, i = 0) => (l.id != null ? `m-${l.id}` : `of-${l.of_trial_id ?? i}`);

function trialMeta(l: TrialLink): string {
  const parts = [`${l.subscribe_days}-day trial`];
  if (l.clicks_count != null) parts.push(`${l.clicks_count} click${l.clicks_count === 1 ? "" : "s"}`);
  if (l.expired_at) parts.push(`expire${new Date(l.expired_at) < new Date() ? "d" : "s"} ${new Date(l.expired_at).toLocaleDateString()}`);
  return parts.join(" · ");
}

type TabKey = "list" | "dashboard" | "share";
const TABS: Array<{ key: TabKey; label: string }> = [
  { key: "list", label: "Links list" },
  { key: "dashboard", label: "Dashboard" },
  { key: "share", label: "Share links" },
];

export default function TrialLinksTab({ accountId, onAccountChange, accountsLoading = false }: {
  accountId: string | null;
  accountsLoading?: boolean;
  onAccountChange: (id: string) => void;
}) {
  const linksQ = useTrialLinks(accountId);
  const deleteM = useDeleteTrialLink(accountId);
  const filters = useFrameFilters({});
  const { reportTz } = filters;
  const sessionGone = useSessionGone(accountId);
  const platform = copyPlatformName(useAccountPlatform(accountId));

  const owner = !!useUser().user;
  const [tab, setTab] = useState<TabKey>("list");
  const [creating, setCreating] = useState(false);
  const [details, setDetails] = useState<string | null>(null);
  const [editing, setEditing] = useState<TrialLink | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [batch, setBatch] = useState(false);
  const [net, setNet] = useState(true);
  const [showDeactivated, setShowDeactivated] = useState(false);

  const all = linksQ.data?.links ?? [];
  const links = all.filter((l) => (showDeactivated || l.status !== "finished") && filters.keep(l));
  const ofAvailable = linksQ.data?.of_available ?? false;
  const unreachable = !!linksQ.data && !ofAvailable && !sessionGone;
  const sources = linksQ.data?.sources ?? [];
  const tagOptions = linksQ.data?.tags ?? [];
  const pickedRows = links.filter((l) => l.of_trial_id != null && picked.includes(keyOf(l)));
  const tabs = owner ? TABS : TABS.filter((t) => t.key !== "share");
  const shown = tabs.some((t) => t.key === tab) ? tab : "list";

  const columns: Array<FrameCol<TrialLink>> = [
    { title: "Date created", width: 121, cell: (l) => dateOnly(l.created_at, reportTz) },
    { title: "Claim", width: 100, cell: (l) => claimsText(l.claim_counts, l.subscribe_counts) },
    ...trialFigures(null, net).map((h, i) => ({
      title: h.title, tip: h.tip, width: FIGURE_WIDTH[h.title] ?? 112, cell: (l: TrialLink) => trialFigures(l, net)[i].value,
    })),
    ...META_COLS.filter((c) => all.some(c.has)),
  ];

  function exportCsv() {
    const head = ["Free trial links", "Link", ...columns.map((c) => c.title)];
    downloadCsv("free-trial-links", [head, ...links.map((l) => [
      l.name, l.url ?? "", createdDay(l, reportTz) ?? "", claimsText(l.claim_counts, l.subscribe_counts),
      ...trialFigures(l, net).map((f) => (f.value === DASH ? "" : f.value)),
      ...META_COLS.filter((c) => all.some(c.has)).map((c) => String(c.cell(l)).replace(DASH, "")),
    ])], reportTz);
  }

  return (
    <div>
      <FrameTabs tabs={tabs} value={shown} onChange={setTab} label="Free trial links" idPrefix="ftl" />
      <div role="tabpanel" id={`ftl-panel-${shown}`} aria-labelledby={`ftl-tab-${shown}`}>
        {shown === "share" ? (
          <ShareLinksPanel accountId={accountId} onAccountChange={onAccountChange} kind="trial"
            links={all.filter((l) => l.of_trial_id != null).map((l) => ({ ofId: l.of_trial_id!, name: l.name }))} />
        ) : shown === "dashboard" ? (
          <TrialDashboard
            accountId={accountId}
            onAccountChange={onAccountChange}
            all={all}
            sources={sources}
            tags={tagOptions}
            net={net}
            onNet={setNet}
            showDeactivated={showDeactivated}
            onShowDeactivated={setShowDeactivated}
            loaded={!!linksQ.data}
            unreachable={unreachable}
            platform={platform}
            updatedAt={linksQ.data?.metrics_updated_at ?? null}
          />
        ) : <LinksListFrame<TrialLink>
          variant="FREETRIAL"
          accountId={accountId}
          onAccountChange={onAccountChange}
          filters={filters}
          sources={sources}
          tags={tagOptions}
          switches={(
            <>
              <Switch
                label="Show deactivated links"
                on={showDeactivated}
                onChange={(on) => { setShowDeactivated(on); filters.setPage(1); }}
              />
              <Switch label="Show net earnings" on={net} onChange={setNet} />
            </>
          )}
          onCreate={() => setCreating(true)}
          onExport={exportCsv}
          exportTitle={`${EXTRA_LABEL}: downloads a CSV of the filtered links; Infloww emails its export`}
          update={linksQ.data ? (
            <>
              {unreachable ? (
                <span className="flex flex-wrap items-center gap-2 text-sm text-fg-dim">
                  {linksQ.data.metrics_updated_at && (
                    <span data-metrics-updated>{updatedAgo(linksQ.data.metrics_updated_at)} ·</span>
                  )}
                  <Unreachable text={unreachableText(platform, "showing saved links only.")} />
                </span>
              ) : (
                <span className="flex items-center gap-2 text-sm text-fg-dim">
                  <span data-metrics-updated
                    title={metricsTitle(platform)}>
                    {updatedAgo(linksQ.data.metrics_updated_at)}
                    {linksQ.data.metrics_refreshing && " · refreshing…"}
                  </span>
                  <ExtraTag />
                </span>
              )}
              <button type="button" aria-label="Refresh" title={refreshTitle(platform)}
                onClick={() => void linksQ.refetch()} disabled={linksQ.isFetching}
                className={cn(HB_TABLE.iconButton, "disabled:opacity-50")}>
                <RotateCw size={14} aria-hidden className={linksQ.isFetching ? "animate-spin" : undefined} />
              </button>
            </>
          ) : null}
          loading={linksQ.isLoading || (!accountId && accountsLoading)}
          columns={columns}
          phoneMetrics={["Claim", "Earnings", "Spend/Claim"]}
          rows={links}
          rowKey={(l) => keyOf(l)}
          rowName={(l) => l.name}
          nameCell={(l) => (
            <div className="flex flex-col items-start gap-0.5 w-full">
              <span className="w-full truncate text-sm" title={l.name}>{l.name || "(unnamed)"}</span>
              <span className="flex items-center gap-2 w-full min-w-0">
                {/* A spent link keeps showing in OF's list: say so, or a dead link reads exactly like a live one. */}
                {l.status === "finished" ? <Badge color="muted">spent</Badge>
                  : l.url && <CopyButton text={l.url} label="Copy link" doneLabel="Link copied" holdMs={5000} />}
                <span className="truncate text-[11px] text-fg-dim" title={EXTRA_LABEL}>{trialMeta(l)}</span>
              </span>
            </div>
          )}
          actions={(l) => (
            <RowActions
              name={l.name}
              url={l.status !== "finished" ? l.url : null}
              onDetails={() => setDetails(details === keyOf(l) ? null : keyOf(l))}
              detailsOpen={details === keyOf(l)}
              onEdit={l.of_trial_id != null ? () => setEditing(l) : undefined}
              action={{
                label: "Delete",
                extra: true,
                confirmTitle: `Delete free trial link, ${l.name}?`,
                confirmBody: deleteBody(platform),
                failText: "Unable to delete free trial link. Try again later",
                run: l.id != null ? () => deleteM.mutateAsync(l.id!) : undefined,
              }}
            />
          )}
          expanded={(l) => details === keyOf(l)
            ? <OfferClaimers accountId={accountId} kind="trial" ofId={l.of_trial_id} count={l.claim_counts} />
            : null}
          selection={{
            selected: pickedRows.map((l) => keyOf(l)), onChange: setPicked, canSelect: (l) => l.of_trial_id != null, onBatchEdit: () => setBatch(true),
          }}
        />}
      </div>
      {batch && (
        <LinkBatchEditDialog
          accountId={accountId}
          kind="trial"
          ofIds={pickedRows.map((l) => l.of_trial_id!)}
          sources={sources}
          tags={tagOptions}
          onClose={(saved) => { setBatch(false); if (saved) setPicked([]); }}
        />
      )}
      {creating && (
        <CreateTrialModal accountId={accountId} sources={sources} tags={tagOptions} onClose={() => setCreating(false)} />
      )}
      {editing?.of_trial_id != null && (
        <LinkEditDialog
          accountId={accountId}
          link={{ kind: "trial", ofId: editing.of_trial_id, name: editing.name, promo_cost_cents: editing.promo_cost_cents,
            link_source: editing.link_source, tags: editing.tags, list_id: editing.list_id, list_name: editing.list_name }}
          sources={sources}
          tags={tagOptions}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}

function TrialDashboard({
  accountId, onAccountChange, all, sources, tags, net, onNet, showDeactivated, onShowDeactivated, loaded, unreachable,
  platform, updatedAt,
}: {
  accountId: string | null;
  onAccountChange: (id: string) => void;
  all: TrialLink[];
  sources: string[];
  tags: string[];
  net: boolean;
  onNet: (on: boolean) => void;
  showDeactivated: boolean;
  onShowDeactivated: (on: boolean) => void;
  loaded: boolean;
  unreachable: boolean;
  platform: string;
  updatedAt: string | null;
}) {
  const mf = useMetaFilter();
  const perfId = useId();
  const links = all.filter((l) => (showDeactivated || l.status !== "finished") && mf.keep(l));

  let totalClaims = 0;
  let fansSpent = 0;
  let fansCounted = 0;
  let hasSpendStats = false;
  let totalEarnings: number | null = null;
  let costTotal = 0;
  let costEarnings = 0;
  let hasCostEarnings = false;

  for (const l of links) {
    totalClaims += l.claim_counts ?? 0;
    const m = l.metrics;
    const earn = m ? (net ? m.earnings_net_cents : m.earnings_cents) : null;
    if (m?.fans_who_spent != null && m.fans_counted != null) {
      fansSpent += m.fans_who_spent;
      fansCounted += m.fans_counted;
      hasSpendStats = true;
    }
    if (earn != null) totalEarnings = (totalEarnings ?? 0) + earn;
    if (l.promo_cost_cents && l.promo_cost_cents > 0 && earn != null) {
      costTotal += l.promo_cost_cents;
      costEarnings += earn;
      hasCostEarnings = true;
    }
  }

  const cards = [
    { title: "Total claims", value: loaded ? count(totalClaims) : DASH },
    { title: "Spend/Claim", tip: TRIAL_TIPS.spendClaim, value: loaded && hasSpendStats ? share(fansSpent, fansCounted) : DASH },
    { title: "Total earnings", tip: TRIAL_TIPS.earnings, value: loaded && totalEarnings != null ? money(totalEarnings) : DASH },
    { title: "Average ROI", tip: TRIAL_TIPS.roi, value: loaded && hasCostEarnings ? roi(costEarnings, costTotal) : DASH },
  ];

  return (
    <div className="mb-4 px-4 pt-4">
      <div className="flex flex-wrap items-center gap-x-4">
        <CreatorFilter accountId={accountId} onAccountChange={onAccountChange} />
        <FilterSelect label="Source" icon={GitMerge} options={sources} value={mf.source} onChange={mf.setSource} />
        <FilterSelect label="Tag" icon={Tag} options={tags} value={mf.tag} onChange={mf.setTag} />
        <Switch label="Show deactivated links" on={showDeactivated} onChange={onShowDeactivated} />
        <Switch label="Show net earnings" on={net} onChange={onNet} />
      </div>
      {unreachable && <Unreachable className="mb-4" text={unreachableText(platform, "showing saved links only.")} />}
      <section aria-labelledby={perfId}>
        <SectionTitle id={perfId} label="Performance"
          tip="Claims, spend/claim, earnings and ROI of the filtered free trial links" />
        <ul aria-label="Free trial performance cards" className="flex flex-col gap-4 md:flex-row md:gap-0">
          {cards.map((c) => <StatCard key={c.title} label={c.title} tip={c.tip} value={c.value} />)}
        </ul>
      </section>
      {updatedAt && (
        <p className="mt-4 text-right text-sm text-fg-dim">{updatedAgo(updatedAt)}</p>
      )}
    </div>
  );
}

function CreateTrialModal({ accountId, sources, tags, onClose }: {
  accountId: string | null;
  sources: string[];
  tags: string[];
  onClose: () => void;
}) {
  const createM = useCreateTrialLink(accountId);
  const f = useLinkMetaFields();
  const [form, setForm] = useState<TrialForm>(TRIAL_DEFAULTS);
  const [err, setErr] = useState<string | null>(null);
  const [lost, setLost] = useState(false);
  const set = (patch: Partial<TrialForm>) => setForm((x) => ({ ...x, ...patch }));

  async function save() {
    setErr(null);
    const body = trialBody(form);
    if (!body.name.trim()) { setErr("This is a required field"); return; }
    if (f.costBad) return;
    try {
      const out = await createM.mutateAsync({ ...body, name: body.name.trim(), ...(f.filled() ? f.payload() : {}) });
      if (out?.meta_saved === false) { setLost(true); return; }
      onClose();
    } catch (e) { setErr(ofErrorMessage(e) ?? errMsg(e, "Create failed")); }
  }

  return (
    <HbModal
      title="Create free trial link"
      width={480}
      onClose={onClose}
      footer={lost ? (
        <HbButton onClick={onClose}>Close</HbButton>
      ) : (
        <>
          <HbButton variant="secondary" onClick={onClose}>Cancel</HbButton>
          <HbButton onClick={() => void save()} disabled={createM.isPending || !accountId || f.costBad}>Save</HbButton>
        </>
      )}
    >
      {lost ? (
        <div role="alert" className="text-sm text-fg">{META_LOST}</div>
      ) : (
        <form className="flex flex-col gap-6 text-fg" onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <div className="flex flex-col gap-2">
            <FieldLabel htmlFor="trial-new-name" text="Free trial link name" optional />
            <Input id="trial-new-name" className="h-9" maxLength={100} autoFocus value={form.name}
              onChange={(e) => set({ name: e.target.value })} placeholder="e.g. Twitter 7-day" />
            {err && <div className="text-err text-xs" role="alert">{err}</div>}
          </div>
          <LinkSourceField f={f} id="trial-new" sources={sources} />
          <div className="flex flex-col gap-2">
            <span className="text-base">Offer limit</span>
            <SelectInput ariaLabel="Offer limit" value={form.limit} options={TRIAL_LIMITS} onChange={(limit) => set({ limit })} />
          </div>
          <div className="flex flex-col gap-2">
            <span className="text-base">Offer expiration</span>
            <SelectInput ariaLabel="Offer expiration" value={form.expiration} options={EXPIRATIONS}
              onChange={(expiration) => set({ expiration })} />
          </div>
          <div className="flex flex-col gap-2">
            <span className="text-base">Free trial duration</span>
            <SelectInput ariaLabel="Free trial duration" value={form.duration} options={TRIAL_DURATIONS}
              onChange={(duration) => set({ duration })} />
          </div>
          <LinkMetaFields f={f} id="trial-new" accountId={accountId} sources={sources} tags={tags} noSource />
        </form>
      )}
    </HbModal>
  );
}

export function TrialLinksPage() {
  const { accountId, setAccountId, loading } = useGrowthCreator();
  return (
    <GrowthHbFrame title="Free trial links">
      <TrialLinksTab accountId={accountId} onAccountChange={setAccountId} accountsLoading={loading} />
    </GrowthHbFrame>
  );
}
