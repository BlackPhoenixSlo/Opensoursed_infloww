"use client";


import { useReducer, useState } from "react";
import { Check, Copy, ExternalLink, Info, Plus, Search, Trash2 } from "lucide-react";

import { Badge, ExtraTag, Input } from "@/components/ui/primitives";
import { EmptyState, HbButton, HbFilterLg, HbModal } from "@/components/ui/infloww";
import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { CopyButton } from "@/components/ui/CopyButton";
import { ifConfirm } from "@/components/ui/ifConfirm";
import { errMsg } from "@/components/growth/_bits";
import { FieldLabel } from "@/components/growth/LinkMetaFields";
import { CreatorFilter, LEAD, STICKY_TD, Switch, TD, TH, dateOnly, useReportTz } from "@/components/growth/LinksListFrame";
import {
  INITIAL_SHARE_MODAL_STATE,
  MAX_SHARE_LINKS,
  buildSharePayload,
  displayedMetricsSummary,
  filterSharesByName,
  linkCountLabel,
  shareModalReducer,
  validateShareModal,
} from "@/components/growth/shareLinkModalState";
import { useActiveAccounts } from "@/hooks/useAccounts";
import {
  useCreateLinkShare, useLinkShares, useOfTrackingEarnings, useRevokeLinkShare, type EditableKind, type LinkShare,
} from "@/hooks/useGrowth";
import { useAccountPlatform } from "@/hooks/useCan";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { copyPlatformName } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";

const NOUN: Record<EditableKind, string> = { trial: "free trial links", campaign: "tracking links" };

const STATUS_META: Record<LinkShare["status"], { label: string; color: "ok" | "warn" | "muted" }> = {
  active: { label: "Active", color: "ok" },
  preparing: { label: "Preparing", color: "warn" },
  expired: { label: "Expired", color: "muted" },
};

const ICON_BTN =
  "inline-flex h-8 w-8 items-center justify-center rounded-lg text-fg-dim transition-colors hover:bg-bg-elev-2 hover:text-fg disabled:cursor-not-allowed disabled:opacity-50";

export const SHARE_SENSITIVE_TIP =
  "Share links contain sensitive data about your organization. Share them only with trusted partners and delete the link when your collaboration ends.";

function shareUrl(path: string): string {
  return typeof window === "undefined" ? path : `${window.location.origin}${path}`;
}

export const shareFiguresNote = (platform: string) =>
  "Once ready, the link can be viewed for the next 7 days. Its figures update each time this page reads the " +
  `links from ${platform}; while ${platform} is not reachable they stay as last read.`;

function CreatorCell({ account, accountId, linkCount }: {
  account: AccountMeta | null;
  accountId: string | null;
  linkCount: number;
}) {
  const label = account?.nickname || account?.id || accountId || "—";
  return (
    <div className="flex min-w-0 items-center gap-2">
      {account ? (
        <span className="h-6 w-6 shrink-0 overflow-hidden rounded-full">
          <AccountAvatarPicture account={account} letters={1} initialClassName="text-[10px] font-medium" sizePx={24} />
        </span>
      ) : (
        <span className="grid h-6 w-6 shrink-0 place-items-center rounded-full bg-bg-elev-2 text-[10px] font-medium text-fg-dim">
          {label.slice(0, 1).toUpperCase()}
        </span>
      )}
      <span className="truncate" title={label}>{label}</span>
      <Badge color="muted" className="shrink-0 tabular-nums">{linkCountLabel(linkCount)}</Badge>
    </div>
  );
}

export default function ShareLinksPanel({ accountId, onAccountChange, kind, links }: {
  accountId: string | null;
  onAccountChange: (id: string) => void;
  kind: EditableKind;
  links: Array<{ ofId: number; name: string }>;
}) {
  const q = useLinkShares(accountId, kind);
  // A tracking link share is filled by the earnings read; opening the tab makes it.
  useOfTrackingEarnings(kind === "campaign" ? accountId : null);
  const revoke = useRevokeLinkShare(accountId, kind);
  const accounts = useActiveAccounts();
  const creator = accounts.find((a) => a.id === accountId) ?? null;
  const { reportTz } = useReportTz();
  const [creating, setCreating] = useState(false);
  const [search, setSearch] = useState("");
  const shares = q.data?.shares ?? [];
  const filtered = filterSharesByName(shares, search);
  const live = shares.filter((s) => s.status !== "expired").length;

  async function onDelete(share: LinkShare) {
    const ok = await ifConfirm(
      `Delete share link, ${share.name}? Anyone holding it can no longer open the report.`,
      { danger: true },
    );
    if (ok) revoke.mutate(share.id);
  }

  return (
    <div className="px-4 pt-4 mb-4 space-y-3">
      <div
        role="note"
        className="flex items-center gap-2 rounded-lg border border-border bg-bg-elev-1 px-3 py-2 text-sm text-fg-dim"
      >
        <Info size={16} aria-hidden className="shrink-0 text-fg" />
        <span>{SHARE_SENSITIVE_TIP}</span>
      </div>
      <div className="flex flex-wrap items-center gap-x-4">
        <CreatorFilter accountId={accountId} onAccountChange={onAccountChange} />
        <span className="relative mb-4 inline-flex w-full max-w-[260px]">
          <Search size={16} aria-hidden className={LEAD} />
          <input
            className={cn(HbFilterLg, "w-full pl-9")}
            aria-label="Search share link name"
            placeholder="Search share link name"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </span>
        <div className="mb-4 ml-auto flex items-center gap-4">
          {q.data && <span className="text-sm text-fg-dim">{live} / {q.data.limit} active</span>}
          <HbButton size="lg" icon={Plus} onClick={() => setCreating(true)} disabled={!accountId || links.length === 0}>
            Create share link
          </HbButton>
        </div>
      </div>
      {q.isError && <div className="text-sm text-err">Unable to load page. Try again later</div>}
      <div className="overflow-x-auto">
        <table aria-label="Share links" className="w-full min-w-[920px] border-collapse table-fixed">
          <thead>
            <tr>
              <th className={cn(TH, "md:sticky md:left-0 md:z-10")} style={{ width: 230 }}>Name</th>
              <th className={TH} style={{ width: 240 }}>Creator</th>
              <th className={TH} style={{ width: 110 }}>Status</th>
              <th className={TH} style={{ width: 268 }}>Displayed metrics</th>
              <th className={TH} style={{ width: 120 }}>Last updated</th>
              <th className={TH} style={{ width: 120 }}>Expires on</th>
              <th className={cn(TH, "md:sticky md:right-0 md:z-10")} style={{ width: 160 }}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {q.isLoading ? (
              <tr><td colSpan={7} className={cn(TD, "text-fg-dim")}>Loading…</td></tr>
            ) : filtered.length === 0 ? (
              <tr><td colSpan={7} className="h-[250px]"><EmptyState text="No data" /></td></tr>
            ) : filtered.map((s) => {
              const status = STATUS_META[s.status];
              return (
                <tr key={s.id}>
                  <td className={cn(TD, STICKY_TD, "md:sticky md:left-0 md:z-[1]")} title={s.name}>{s.name}</td>
                  <td className={TD}>
                    <CreatorCell account={creator} accountId={accountId} linkCount={s.of_ids.length} />
                  </td>
                  <td className={TD}>
                    <Badge color={status.color}>{status.label}</Badge>
                  </td>
                  <td className={TD} title={displayedMetricsSummary(kind, s.include_earnings)}>
                    {displayedMetricsSummary(kind, s.include_earnings)}
                  </td>
                  <td className={TD}>{dateOnly(s.updated_at, reportTz)}</td>
                  <td className={cn(TD, s.status === "expired" && "text-fg-dim")}>
                    {s.status === "expired" ? "Expired" : dateOnly(s.expires_at, reportTz)}
                  </td>
                  <td className={cn(TD, STICKY_TD, "md:sticky md:right-0 md:z-[1] overflow-visible")}>
                    <span className="inline-flex items-center gap-1">
                      {s.status !== "expired" && (
                        <>
                          <a
                            href={s.path}
                            target="_blank"
                            rel="noreferrer"
                            aria-label={`Preview ${s.name}`}
                            title="Preview share report"
                            className={ICON_BTN}
                          >
                            <ExternalLink size={16} aria-hidden />
                          </a>
                          <CopyButton
                            bare
                            text={shareUrl(s.path)}
                            label={`Copy link for ${s.name}`}
                            doneLabel="Link copied"
                            holdMs={5000}
                            title="Copy link"
                            className={ICON_BTN}
                          >
                            {(done) => (done
                              ? <Check size={16} aria-hidden className="text-ok" />
                              : <Copy size={16} aria-hidden />)}
                          </CopyButton>
                        </>
                      )}
                      <button
                        type="button"
                        className={cn(ICON_BTN, "hover:text-err")}
                        aria-label={`Delete ${s.name}`}
                        title="Delete share link"
                        disabled={revoke.isPending}
                        onClick={() => void onDelete(s)}
                      >
                        <Trash2 size={16} aria-hidden />
                      </button>
                    </span>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {creating && (
        <CreateShareModal accountId={accountId} kind={kind} links={links} onClose={() => setCreating(false)} />
      )}
    </div>
  );
}

function CreateShareModal({ accountId, kind, links, onClose }: {
  accountId: string | null;
  kind: EditableKind;
  links: Array<{ ofId: number; name: string }>;
  onClose: () => void;
}) {
  const platform = copyPlatformName(useAccountPlatform(accountId));
  const create = useCreateLinkShare(accountId);
  const [state, dispatch] = useReducer(shareModalReducer, INITIAL_SHARE_MODAL_STATE);
  const shown = filterSharesByName(links, state.search);

  async function save() {
    dispatch({ type: "setError", value: null });
    const problem = validateShareModal(state);
    if (problem) {
      dispatch({ type: "setError", value: problem });
      return;
    }
    try {
      await create.mutateAsync(buildSharePayload(state, kind));
      onClose();
    } catch (e) {
      dispatch({ type: "setError", value: errMsg(e, "Unable to create share link. Try again later") });
    }
  }

  return (
    <HbModal
      title="Create share link"
      width={600}
      onClose={onClose}
      className="text-left whitespace-normal"
      footer={(
        <>
          <HbButton variant="secondary" onClick={onClose}>Cancel</HbButton>
          <HbButton onClick={() => void save()} disabled={create.isPending || !accountId}>Save</HbButton>
        </>
      )}
    >
      <form className="flex flex-col gap-6 text-fg" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div className="flex flex-col gap-2">
          <FieldLabel htmlFor="share-new-name" text="Name" />
          <Input id="share-new-name" className="h-9" maxLength={100} autoFocus value={state.name}
            onChange={(e) => dispatch({ type: "setName", value: e.target.value })} placeholder="e.g. For the Reddit agency" />
        </div>
        <fieldset className="flex flex-col gap-2">
          <legend className="text-base mb-2">Links <span className="text-sm text-fg-dim">{state.picked.length} / {MAX_SHARE_LINKS}</span></legend>
          <span className="relative inline-flex w-full">
            <Search size={16} aria-hidden className={LEAD} />
            <input className={cn(HbFilterLg, "w-full pl-9")} aria-label={`Search ${NOUN[kind]}`}
              placeholder={`Search ${NOUN[kind]}`} value={state.search}
              onChange={(e) => dispatch({ type: "setSearch", value: e.target.value })} />
          </span>
          <div className="max-h-56 overflow-y-auto rounded-lg border border-border p-2 space-y-1">
            {shown.length === 0 ? <div className="text-sm text-fg-dim">No data</div> : shown.map((l) => (
              <label key={l.ofId} className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={state.picked.includes(l.ofId)}
                  disabled={!state.picked.includes(l.ofId) && state.picked.length >= MAX_SHARE_LINKS}
                  onChange={(e) => dispatch({ type: "toggleLink", id: l.ofId, checked: e.target.checked })} />
                <span className="truncate">{l.name || "(unnamed)"}</span>
              </label>
            ))}
          </div>
        </fieldset>
        <div className="flex flex-col gap-1">
          <Switch label="Include earnings" on={state.earnings} onChange={(value) => dispatch({ type: "setEarnings", value })} />
          <div className="-mt-3 text-xs text-fg-dim">
            Adds each link&apos;s net Earnings and Fans who spent. Fans are never shown.
          </div>
        </div>
        <div className="text-xs text-fg-dim">
          {shareFiguresNote(platform)} <span title={EXTRA_LABEL}><ExtraTag /></span>
        </div>
        {state.err && <div className="text-err text-xs" role="alert">{state.err}</div>}
      </form>
    </HbModal>
  );
}
