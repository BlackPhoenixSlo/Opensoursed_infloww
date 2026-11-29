"use client";

import { useState, type FormEvent } from "react";
import { Info } from "lucide-react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { disclaimerSeen, LeakDisclaimer, markDisclaimerSeen } from "@/components/leaks/LeakDisclaimer";
import { NotAvailable } from "@/components/shell/NotAvailable";
import { PageFrame } from "@/components/shell/PageFrame";
import { useFlags } from "@/components/shell/useFlags";
import { TableSkeleton } from "@/components/ui/Skeleton";
import { EmptyState, IfButton, IfCard, IfInput, IfLabel } from "@/components/ui/infloww";
import { useScope } from "@/contexts/ScopeContext";
import { useActiveAccounts } from "@/hooks/useAccounts";
import { useEmployeeKey } from "@/hooks/useEmployeeKey";
import { relay, RelayError } from "@/lib/relay";

import { leakKeys } from "./leakKeys";
import { LeakCreator } from "./LeakCreator";
import { LeakCard } from "./LeakList";
import { PreviewStrip } from "./LeakPreviewTiles";
import { rosterChips } from "./leakCoverage";
import { leakRead, useLeakPages } from "./leakRead";
import { listCounts, loadedLeaks } from "./leakTable";
import { LeakStrip } from "./LeakStrip";
import {
  pageMeta, rosterBadges, rosterNotes, seededCounts, stripCells, totalCounts, viewerZone, weekSums, type LeakCounts, type LeakPage, type LeakRoster, type WeekSums,
} from "./leakView";
import { removalSummary } from "./removalOffer";

const TITLE = "Leak tracker";

export type LeakSetup = {
  key: "missing" | "set" | "invalid";
  masked: string | null;
  is_owner: boolean;
  can_write: boolean;
  brand: string | null;
  source: "own" | "instance" | null;
  previews: boolean;
};

function ConnectCard({ setup, accountId }: { setup: LeakSetup; accountId: string | null }) {
  const qc = useQueryClient();
  const save = useMutation({
    mutationFn: (key: string) => relay.put<Pick<LeakSetup, "key" | "masked" | "brand" | "source">>("/admin/leaks/key", { key }, { accountId }),
    onSuccess: (res) => {
      qc.setQueriesData<LeakSetup>({ queryKey: leakKeys.setupRoot }, (prev) => (prev ? { ...prev, ...res } : prev));
    },
  });
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const form = e.currentTarget;
    const key = String(new FormData(form).get("key") ?? "").trim();
    if (key) save.mutate(key, { onSuccess: () => form.reset() });
  };
  const form = (
    <form onSubmit={submit} className="mt-4 flex flex-wrap items-end gap-2">
      <div className="min-w-0 flex-1">
        <IfLabel htmlFor="leak-tracker-key">Tracker key</IfLabel>
        <IfInput id="leak-tracker-key" name="key" type="password" autoComplete="off" required placeholder="ltk_…" className="w-full" />
      </div>
      <IfButton type="submit" variant="primary" disabled={save.isPending}>Save</IfButton>
    </form>
  );
  const error = save.error ? <p role="alert" className="mt-2 text-[14px] text-err">{save.error.message}</p> : null;
  return (
    <IfCard aria-label="Connect the removal service" title="Connect the removal service" className="max-w-[560px]">
      {setup.key === "invalid" ? (
        <p role="status" className="mt-1 text-[14px] text-err">Key no longer valid. Paste a new key from the removal service.</p>
      ) : (
        <p className="mt-1 text-[14px] text-muted">The Leak tracker needs the removal service&apos;s key for this agency.</p>
      )}
      {form}
      {error}
    </IfCard>
  );
}

export function AllModels({ accountId, names, onPick, onPreview, previews, counts, week, summary }: {
  accountId: string | null;
  names: Record<string, string>;
  onPick: (accountId: string) => void;
  onPreview: (accountId: string) => void;
  previews: boolean;
  counts: LeakCounts | null;
  week: WeekSums;
  summary: string | null;
}) {
  const all = useLeakPages<LeakPage>(leakKeys.all(accountId), "/admin/leaks/all", accountId);
  const tally = listCounts(counts, loadedLeaks(all.data?.pages), all.hasNextPage, new Date(), viewerZone());
  const cells = stripCells(tally, week, "all");
  return (
    <div className="flex min-w-0 flex-col gap-4">
      {previews ? <PreviewStrip accountId={accountId} names={names} onOpen={onPreview} fallback={cells && <LeakStrip cells={cells} />} />
        : cells && <LeakStrip cells={cells} />}
      <section aria-label="All Models">
        {all.isPending ? <TableSkeleton rows={4} />
          : all.data ? <LeakCard label="All Leaks" title="All Leaks" query={all} counts={tally} creator={{ names, pick: onPick }} />
          : <EmptyState kind="error" className="mt-12" text="Couldn't load the Leaks." onRetry={() => void all.refetch()} />}
      </section>
      {summary && (
        <IfCard aria-label="Removal" title="Removal">
          <p className="mt-2 text-[14px] text-fg-dim">{summary}</p>
        </IfCard>
      )}
    </div>
  );
}

export function LeakTracker() {
  const qc = useQueryClient();
  const flags = useFlags();
  const { accountId } = useScope();
  const on = flags?.leak_tracker === true;
  const setup = useQuery<LeakSetup>({
    queryKey: leakKeys.setup(accountId),
    queryFn: () => relay.get<LeakSetup>("/admin/leaks/setup", { accountId }),
    enabled: on,
  });
  const roster = useQuery<LeakRoster>({
    queryKey: leakKeys.roster(accountId),
    queryFn: () => leakRead<LeakRoster>(qc, "/admin/leaks/roster", accountId),
    enabled: on && setup.data?.key === "set",
  });
  const active = useActiveAccounts();
  const router = useRouter();
  const pathname = usePathname();
  const search = useSearchParams();
  const open = search.get("open");
  const setParams = (patch: Record<string, string | null>) => {
    const params = new URLSearchParams(search.toString());
    for (const [k, v] of Object.entries(patch)) {
      if (v === null) params.delete(k);
      else params.set(k, v);
    }
    const query = params.toString();
    router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
  };
  const choose = (id: string | null) => setParams(id ? { open: id } : { open: null, view: null });
  const who = useEmployeeKey();
  const [about, setAbout] = useState<boolean | null>(null);

  if (!flags || (on && setup.isPending)) return <div className="p-4"><TableSkeleton rows={6} /></div>;
  const data = setup.data;
  if (!on || (setup.error instanceof RelayError && setup.error.status === 404)) return <NotAvailable label={TITLE} />;
  if (!data) {
    return (
      <PageFrame title={TITLE}>
        <EmptyState kind="error" className="mt-24" text={`Couldn't load the ${TITLE}.`} onRetry={() => void setup.refetch()} />
      </PageFrame>
    );
  }
  if (data.key !== "set") {
    return (
      <PageFrame title={TITLE}>
        {data.is_owner ? (
          <ConnectCard setup={data} accountId={accountId} />
        ) : data.key === "invalid" ? (
          <p className="text-[14px] text-muted">Key no longer valid. Ask the agency owner to connect the removal service again.</p>
        ) : (
          <p className="text-[14px] text-muted">The agency owner has not connected the removal service yet.</p>
        )}
      </PageFrame>
    );
  }
  if (!roster.data) {
    return (
      <PageFrame title={TITLE}>
        {roster.isPending ? (
          <TableSkeleton rows={6} />
        ) : (
          <EmptyState kind="error" className="mt-24" text="Couldn't load the Creators." onRetry={() => void roster.refetch()} />
        )}
      </PageFrame>
    );
  }
  const now = new Date();
  const tz = viewerZone();
  const notes = rosterNotes(roster.data, now, tz);
  const down = roster.data.stale ? "The removal service is not reachable. Showing the last good copy."
    : roster.data.rows.some((r) => !r.reachable) ? "The removal service is not reachable." : null;
  const listed = new Set(Object.keys(notes));
  const accounts = active.filter((a) => listed.has(a.id));
  const shown = accounts.find((a) => a.id === open);
  const names = Object.fromEntries(accounts.map((a) => [a.id, a.nickname || a.id]));
  const visible = new Set(accounts.map((a) => a.id));
  const rows = roster.data.rows.filter((r) => visible.has(r.account_id));
  const shownRow = shown && roster.data.rows.find((r) => r.account_id === shown.id);
  const meta = pageMeta(shown ? (shownRow ? [shownRow] : []) : rows, now, tz);
  const summary = removalSummary(rows.map((r) => ({ name: names[r.account_id], service_status: r.service_status })));
  const chips = rosterChips(rows);
  const disclaimer = who !== null && (about ?? !disclaimerSeen(who, data.previews));
  const closeDisclaimer = () => {
    if (who !== null) markDisclaimerSeen(who, data.previews);
    setAbout(false);
  };
  return (
    <PageFrame
      title={TITLE}
      extra={meta && <span data-testid="leak-meta" className="hidden min-w-0 truncate text-[14px] text-fg-dim sm:inline">{meta}</span>}
      actions={
        <IfButton aria-label="About results" title="What these results are" onClick={() => setAbout(true)}>
          <Info className="h-4 w-4" aria-hidden /><span className="max-sm:hidden">About results</span>
        </IfButton>
      }
      creators={{ accounts, notes, chips, value: shown?.id ?? null, onChange: choose, badges: rosterBadges(rows),
        all: { pick: () => choose(null), label: "All Models", variant: "pill" } }}
    >
      {down && <p role="status" className="mb-4 text-[14px] text-muted">{down}</p>}
      {disclaimer && <LeakDisclaimer previews={data.previews} onClose={closeDisclaimer} />}
      <div data-leak-view={shown?.id ?? "all"} className="min-w-0">
        {shown ? (
          <LeakCreator
            key={`${accountId ?? "all"}:${shown.id}`}
            creatorId={shown.id}
            scopeAccountId={accountId}
            name={shown.nickname || shown.id}
            account={shown}
            canWrite={data.can_write}
            previews={data.previews}
            view={search.get("view") === "google" ? "google" : "list"}
            onView={(v) => setParams({ view: v === "google" ? v : null })}
            row={shownRow}
            onDeleted={() => choose(null)}
          />
        ) : (
          <AllModels accountId={accountId} names={names} onPick={choose} onPreview={(id) => setParams({ open: id, view: "google" })}
            previews={data.previews} counts={totalCounts(rows.map(seededCounts))} week={weekSums(rows)} summary={summary} />
        )}
      </div>
    </PageFrame>
  );
}
