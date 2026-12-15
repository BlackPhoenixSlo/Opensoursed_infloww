"use client";


import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  EllipsisVertical, Link2, Pencil, Plus, Trash2, UserCheck, UserX,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { relay, RelayError, type AccountMeta, type Employee } from "@/lib/relay";
import { Badge, ExtraTag, Input } from "@/components/ui/primitives";
import { AccountAvatarPicture, type AvatarHealth } from "@/components/ui/AccountAvatarPicture";
import { EmptyState, HB_TABLE, HbPager } from "@/components/ui/infloww";
import { OnlyfansLine } from "@/components/shell/inflowwIcons";
import { PlatformLogo } from "@/components/shell/PlatformBadge";
import { fetchAccounts, type AccountsResp } from "@/hooks/useAccounts";
import {
  DEFAULT_PLATFORM, PLATFORM_NAME, accountPlatform, hasSession, isPlatform, platformRow, type AccountPlatform, type Platform,
} from "@/lib/platform";
import { useOutsideClose } from "@/components/ui/Menu";
import { LINKERS, ROW_LINK_TITLE as ROW_LINK, type SectionKey } from "@/components/setup/addCreatorMeta";
import { FANSLY_T } from "@/components/setup/fanslyStrings";
import {
  CreatorToaster, INFLOWWWW_PROXY, deletedCreatorText, leftCreatorText, toast, useProxyList,
} from "@/components/setup/creatorToast";
import {
  ACT, DraftRow, MENU_BOX, MENU_OFF, MENU_ON, MENU_ROW, MENU_RULE, NOT_WIRED, STICKY,
} from "@/components/setup/AccountsTableRowShared";
import { useCreatorProfiles, type CreatorDetails, type CreatorProfile, type DraftCreator } from "@/lib/creatorProfiles";
import CreatorFilterBar, { NO_FILTERS, type CreatorFilters } from "@/components/setup/CreatorFilterBar";
import { usePagedFilters, usePagedRows } from "@/hooks/pagedFilters";
import { keepAccount, keepDraft } from "@/components/setup/creatorRowFilter";
import TagSettings from "@/components/setup/TagSettings";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { cn, describeDeadSession, fmtRelTime } from "@/lib/utils";
import { sessionConnectivity, type Connectivity } from "@/lib/sessionConnectivity";
import { fetchHealthAll, type HealthAllResp } from "@/lib/healthAll";
import { SkeletonRows } from "@/components/ui/Skeleton";
import CellDownNote, { CELL_DOWN } from "@/components/cells/CellDownNote";
import { downKey, refreshCellMap, useDownAccounts } from "@/lib/cellMap";
import { cellMode } from "@/lib/cellFlag";
import { deleteCreator } from "@/components/setup/deleteCreator";
import { Switch } from "@/components/settings/Switch";
import { APPLIED_SETTINGS_KEY } from "@/lib/appliedSettings";
import { enqueueIdleChunks } from "@/lib/idlePreload";
import { useLazyModule } from "@/lib/lazyModule";
import { editModalMod, tableModalsMod } from "@/components/setup/creatorChunks";
import { isChatterOnly } from "@/lib/session";
import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";

type Health = HealthAllResp["accounts"][number];

const PAGE_SIZES = [10, 20, 50] as const;
export const FINISH_SETUP = "Finish setup";

export type RowConnectivity = Connectivity & { connected: boolean; cellDown?: true };
const CELL_DOWN_CONN: RowConnectivity = {
  label: CELL_DOWN, tone: "muted", connected: false, cellDown: true,
  title: "This Creator's Cell is not answering. The app checks again on its own; Retry checks now.",
};
const down = (c: Connectivity): RowConnectivity => ({ ...c, connected: false });

export function connectivity(a: AccountMeta, h: Health | undefined, read: { loaded: boolean; error: Error | null }): RowConnectivity {
  if (a.role === "watcher") {
    if (a.session_dead_at) return down({ label: "Disconnected", tone: "err", dead: true });
    return a.has_session
      ? { label: "Session captured", tone: "muted", title: "watcher account: not probed", connected: true }
      : down({ label: "—", tone: "muted", title: "no captured session" });
  }
  const row = platformRow(accountPlatform(a));
  const rebind = !!row && hasSession(row);
  if ((a as { rosterPending?: true }).rosterPending) return down({ label: "Pending connection", tone: "muted" });
  const settled = sessionConnectivity(a);
  if (settled) return down(settled.dead && rebind ? { ...settled, title: FANSLY_T.rebind } : settled);
  if (read.error) return down({ label: "—", title: read.error.message, tone: "muted" });
  if (!read.loaded) return down({ label: "Pending connection", tone: "muted" });
  if (!h) return down({ label: "—", title: "no health answer for this Creator", tone: "muted" });
  if (h.ok) return { label: "Connected", tone: "ok", title: h.name, connected: true };
  // A timed-out probe is no verdict on the session: the relay stopped waiting but the OF call is still running upstream.
  if (h.timed_out) return down({ label: "Pending connection", title: h.message, tone: "muted" });
  if (h.error === "no_session") return down({ label: "Not connected", tone: "muted" });
  return down({ label: "Disconnected", tone: "err", title: rebind ? FANSLY_T.rebind : h.error || "down" });
}

interface RowCells {
  account: AccountMeta;
  conn: RowConnectivity;
  isDefault: boolean;
  employees: ReactNode;
  name: ReactNode;
  tag: ReactNode;
  translate: ReactNode;
  actions: ReactNode;
}

const COLUMNS: ReadonlyArray<{
  key: string; head: ReactNode; width: number; title?: string; sticky?: boolean; cell: (c: RowCells) => ReactNode;
}> = [
  { key: "creators-manage#29", head: "", width: 56, cell: () => null },
  { key: "creators-manage#30", head: "Creator", width: 180, cell: (c) => c.name },
  {
    key: "creators-manage#32", head: "Nickname", width: 200,
    cell: (c) => (
      <span className="flex min-w-0 items-center gap-2">
        <span className="truncate">{c.account.nickname ?? ""}</span>
        {c.isDefault && <Badge color="muted" title={EXTRA_LABEL}>default</Badge>}
        {!c.account.is_active && <Badge color="muted">Deactivated</Badge>}
      </span>
    ),
  },
  {
    key: "creators-manage#34", width: 160, cell: (c) => c.tag,
    head: (
      <span className="flex items-center justify-between">
        Tag
        <TagSettings />
      </span>
    ),
  },
  {
    key: "creators-manage#36", head: "Account", width: 180,
    cell: (c) => <AccountCell platform={accountPlatform(c.account)} />,
  },
  { key: "creators-manage#37", head: "Creator ID", width: 160, cell: (c) => <CreatorIdCell account={c.account} /> },
  { key: "creators-manage#38", head: "Employees", width: 160, cell: (c) => c.employees },
  { key: "creators-manage#ours-translate", head: "Translation", title: EXTRA_LABEL, width: 120, cell: (c) => c.translate },
  { key: "creators-manage#39", head: "Connectivity status", width: 190, cell: (c) => <ConnectivityCell account={c.account} conn={c.conn} /> },
  { key: "creators-manage#43", head: "Action", width: 104, sticky: true, cell: (c) => c.actions },
];

function AccountCell({ platform }: { platform: AccountPlatform }) {
  return (
    <span className="flex items-center gap-1.5 whitespace-nowrap">
      {platform === DEFAULT_PLATFORM
        ? <OnlyfansLine aria-hidden className="h-3.5 w-3.5 shrink-0" />
        : isPlatform(platform) && <PlatformLogo platform={platform} className="h-3.5 w-3.5" />}
      {PLATFORM_NAME[platform]}
    </span>
  );
}

function CreatorIdCell({ account }: { account: AccountMeta }) {
  return <span className="block truncate tabular-nums">{account.id}</span>;
}

const SCROLL = cn(
  "overflow-x-auto [scrollbar-color:#666_transparent]",
  "[&::-webkit-scrollbar]:h-2 [&::-webkit-scrollbar-thumb]:rounded-full [&::-webkit-scrollbar-thumb]:bg-[#666]",
  "[&::-webkit-scrollbar-track]:bg-transparent",
);

export type AddFrom = { draft: DraftCreator } | { linkAnother: { creator: CreatorDetails; linked: Platform[] } };

type Deleting =
  | { kind: "account"; id: string; creator: string; nickname?: string; watcher?: boolean }
  | { kind: "draft"; id: string; creator: string };

export default function AccountsTable({ onLink, onAdd, children }: {
  onLink?: (at: SectionKey, accountId: string) => void;
  onAdd?: (from: AddFrom) => void;
  children?: ReactNode;
} = {}) {
  const qc = useQueryClient();
  const profiles = useCreatorProfiles();
  const [deleting, setDeleting] = useState<Deleting | null>(null);
  const [toggling, setToggling] = useState<{ id: string; creator: string; active: boolean } | null>(null);
  const [editing, setEditing] = useState<{ account: AccountMeta; conn: string } | { draft: DraftCreator } | null>(null);
  const tableModals = useLazyModule(tableModalsMod, !!deleting || !!toggling);
  const editModals = useLazyModule(editModalMod, !!editing);
  useEffect(() => enqueueIdleChunks([tableModalsMod, editModalMod], 3), []);
  const { page, pageSize, set, setPage, clamp, ...filters } =
    usePagedFilters<CreatorFilters & { pageSize: number }>({ ...NO_FILTERS, pageSize: PAGE_SIZES[0] });

  const accountsQ = useQuery<AccountsResp>({
    queryKey: ["accounts"],
    queryFn: fetchAccounts,
    staleTime: 30_000,
  });

  const healthQ = useQuery<HealthAllResp>({
    queryKey: ["health-all"],
    queryFn: fetchHealthAll,
    staleTime: 60_000,
  });

  const proxiesQ = useProxyList({ displayOnly: true });

  const employeesQ = useQuery<{ employees: Employee[] }>({
    queryKey: ["employees", "active"],
    queryFn: () => relay.get<{ employees: Employee[] }>("/admin/employees?include_disabled=false"),
    staleTime: 10_000,
    retry: (n, err) => n < 2 && !(err instanceof RelayError && err.status < 500),
  });

  const user = useOptionalUser()?.user;
  const canSwitch = !isChatterOnly(user, useOptionalChatter()?.chatter);
  const translateM = useMutation({
    mutationFn: ({ id, translate }: { id: string; translate: boolean }) =>
      relay.patch<unknown>(`/admin/accounts/${encodeURIComponent(id)}`, { translate }),
    onSuccess: (_data, { id, translate }) => {
      qc.setQueryData<AccountsResp>(["accounts"], (old) => old && {
        ...old, accounts: old.accounts.map((a) => (a.id === id ? { ...a, translate } : a)),
      });
      qc.invalidateQueries({ queryKey: ["accounts"] });
      qc.invalidateQueries({ queryKey: APPLIED_SETTINGS_KEY });
    },
    onError: (e: Error) => toast(e.message, "err"),
  });

  const renameM = useMutation({
    mutationFn: ({ id, nickname }: { id: string; nickname: string }) =>
      relay.patch<unknown>(`/admin/accounts/${encodeURIComponent(id)}`, { nickname }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["accounts"] }),
  });

  const activateM = useMutation({
    mutationFn: (account_id: string) =>
      relay.post<unknown>("/admin/accounts/active", { account_id }, { cellAccountId: account_id }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["accounts"] }),
  });

  const activeM = useMutation({
    mutationFn: ({ id, active }: { id: string; active: boolean }) =>
      relay.post<unknown>(`/admin/accounts/${encodeURIComponent(id)}/active`, { active }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["accounts"] }),
  });

  const me = user?.user_id;
  const deleteM = useMutation({
    mutationFn: (id: string) => {
      if (!me) throw new Error("sign in required");
      return deleteCreator(relay, me, id);
    },
    onSuccess: (_data, id) => {
      const accounts = () => qc.invalidateQueries({ queryKey: ["accounts"] });
      if (cellMode()) void refreshCellMap().then(accounts, accounts);
      else void accounts();
      void qc.invalidateQueries({ queryKey: ["left-creators", "sales"] });
      qc.removeQueries({
        predicate: (q) =>
          q.queryKey.some(
            (part) =>
              typeof part === "string" &&
              (part === id || part.split(",").includes(id)),
          ),
      });
    },
  });

  const healthByAid = new Map(
    (healthQ.data?.accounts || []).map((h) => [h.account_id, h]),
  );
  const healthRead = { loaded: !!healthQ.data, error: healthQ.error };
  const downAccounts = useDownAccounts();
  const connOf = (a: AccountMeta, h: Health | undefined, read: typeof healthRead): RowConnectivity =>
    a.role !== "watcher" && downAccounts.has(downKey(a.platform, a.id)) ? CELL_DOWN_CONN : connectivity(a, h, read);
  const proxyByAid = new Map<string, string>();
  for (const p of proxiesQ.data?.proxies || []) {
    for (const id of p.assigned_account_ids || []) proxyByAid.set(id, p.label);
  }
  const proxyError = proxiesQ.error
    ? proxiesQ.error instanceof RelayError && proxiesQ.error.status === 403 ? NOT_WIRED : proxiesQ.error.message
    : null;
  const proxyOf = (id: string): string | null => {
    if (proxyError) return `Custom proxy: ${proxyError}`;
    if (proxiesQ.data?.pool?.account_ids.includes(id)) return INFLOWWWW_PROXY;
    const label = proxyByAid.get(id);
    return label ? `Custom proxy · ${label}` : null;
  };

  const roster = employeesQ.error ? null : (employeesQ.data?.employees ?? []).filter((e) => !!e.chatter_id);
  const employeesOf = (id: string): ReactNode => {
    if (!roster) return <span aria-disabled="true" title={NOT_WIRED} className="opacity-50">—</span>;
    const names = roster.filter((e) => e.account_ids == null || e.account_ids.includes(id)).map((e) => e.display_name);
    return <span title={names.join(", ")} className="line-clamp-2">{names.join(", ")}</span>;
  };
  const connWired = !healthQ.error;
  const rowFilter = { filters, connWired, picked: roster?.find((e) => String(e.id) === filters.employee) };
  const keep = (a: AccountMeta) => keepAccount({
    id: a.id,
    names: [a.nickname, a.name, a.id, profiles.profiles[a.id]?.name],
    platform: a.platform,
    tag: profiles.profiles[a.id]?.tag,
    isActive: a.is_active,
    conn: () => connOf(a, healthByAid.get(a.id), healthRead).label,
  }, rowFilter);
  const accounts = (accountsQ.data?.accounts || []).filter(keep);
  const drafts = accountsQ.data ? [...profiles.drafts].reverse().filter((d) => keepDraft(d.name, rowFilter)) : [];
  const watchers = (accountsQ.data?.watchers ?? []).filter(keep);
  type Item = { kind: "draft"; d: DraftCreator } | { kind: "account"; a: AccountMeta };
  const all: Item[] = [
    ...drafts.map((d) => ({ kind: "draft" as const, d })),
    ...[...accounts, ...watchers].map((a) => ({ kind: "account" as const, a })),
  ];
  const total = all.length;
  const { current, shown } = usePagedRows(all, pageSize, { page, clamp });

  const scroll = shown.length > 0;
  const message = (body: ReactNode) => (
    <tr><td colSpan={COLUMNS.length} className="px-[18px] text-center max-md:text-left text-fg-dim">{body}</td></tr>
  );

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 px-4 pt-4 md:overflow-y-auto">
        <CellDownNote className="mb-4" />
        <CreatorFilterBar
          value={filters} onChange={set} employees={roster} connWired={connWired}
          tags={profiles.wired ? profiles.tags : null}
        />
        <div className={cn("mt-6", SCROLL)}>
          <table className={HB_TABLE.table}>
            <thead>
              <tr>
                {COLUMNS.map((c) => (
                  <th key={c.key} title={c.title} style={scroll ? { width: c.width } : undefined} className={cn(HB_TABLE.th, c.sticky && STICKY)}>
                    {c.head}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {accountsQ.isLoading && <SkeletonRows cols={COLUMNS.length} cellClassName={HB_TABLE.td} />}
              {accountsQ.error && message(<div className="h-12 leading-[48px] text-err" title={EXTRA_LABEL}>{(accountsQ.error as Error).message}</div>)}
              {accountsQ.data && total === 0 && message(<EmptyState size="sm" />)}
              {shown.map((it) => {
                if (it.kind === "draft") {
                  const d = it.d;
                  return (
                    <DraftRow
                      key={d.id} columns={COLUMNS} draft={d}
                      onLink={onAdd && (() => onAdd({ draft: d }))}
                      onEdit={() => setEditing({ draft: d })}
                      onDelete={() => setDeleting({ kind: "draft", id: d.id, creator: d.name })}
                    />
                  );
                }
                const a = it.a;
                const profile = profiles.profiles[a.id];
                const conn = connOf(a, healthByAid.get(a.id), healthRead);
                const creator = profile?.name || a.nickname || a.id;
                return (
                  <Row
                    key={a.id}
                    account={a}
                    profile={profile}
                    avatarHealth={a.role === "watcher" ? undefined : {
                      profile: healthByAid.get(a.id)?.ok ? healthByAid.get(a.id)?.profile : undefined,
                      settled: healthQ.isSuccess || healthQ.isError,
                    }}
                    conn={conn}
                    proxy={proxyOf(a.id)}
                    employees={employeesOf(a.id)}
                    onLink={onLink}
                    onEdit={() => setEditing({ account: a, conn: conn.label })}
                    onLinkAnother={onAdd && (() => onAdd({
                      linkAnother: {
                        creator: { name: profile?.name || a.nickname || "", gender: profile?.gender ?? "", avatar: profile?.avatar },
                        linked: [accountPlatform(a)].filter(isPlatform),
                      },
                    }))}
                    isDefault={accountsQ.data?.active_account_id === a.id}
                    onTranslate={canSwitch && !(translateM.isPending && translateM.variables?.id === a.id)
                      ? (translate) => translateM.mutate({ id: a.id, translate }) : undefined}
                    onRename={(nickname) => renameM.mutate({ id: a.id, nickname })}
                    onActivate={() => activateM.mutate(a.id)}
                    onToggleActive={() => setToggling({ id: a.id, creator, active: !a.is_active })}
                    onDelete={() => setDeleting({
                      kind: "account", id: a.id, creator,
                      nickname: profile?.name && a.nickname && a.nickname !== profile.name ? a.nickname : undefined,
                      watcher: a.role === "watcher",
                    })}
                  />
                );
              })}
            </tbody>
          </table>
        </div>
        {children && <div className="space-y-6 py-6">{children}</div>}
      </div>

      {deleting && tableModals && (
        <tableModals.DeleteCreatorModal
          creator={deleting.creator}
          nickname={deleting.kind === "account" ? deleting.nickname : undefined}
          watcher={deleting.kind === "account" && deleting.watcher}
          pending={deleteM.isPending}
          error={deleteM.error}
          onClose={() => { setDeleting(null); deleteM.reset(); }}
          onDelete={() => {
            const done = (left = false) => {
              toast(left ? leftCreatorText(deleting.creator) : deletedCreatorText(deleting.creator));
              setDeleting(null);
            };
            if (deleting.kind === "draft") {
              profiles.removeDraft(deleting.id).then(() => done(), (e: Error) => toast(e.message, "err"));
              return;
            }
            const id = deleting.id;
            deleteM.mutate(id, {
              onSuccess: ({ outcome }) => {
                if (profiles.profiles[id]) void profiles.removeProfile(id).catch(() => {});
                done(outcome === "left");
              },
            });
          }}
        />
      )}
      {toggling && tableModals && (
        <tableModals.ActiveCreatorModal
          creator={toggling.creator}
          activate={toggling.active}
          pending={activeM.isPending}
          error={activeM.error}
          onClose={() => { setToggling(null); activeM.reset(); }}
          onConfirm={() => activeM.mutate(
            { id: toggling.id, active: toggling.active },
            { onSuccess: () => setToggling(null) },
          )}
        />
      )}
      {editing && editModals && "account" in editing && (
        <editModals.EditAccountModal account={editing.account} conn={editing.conn} onClose={() => setEditing(null)} onLink={onLink} />
      )}
      {editing && editModals && "draft" in editing && (
        <editModals.EditDraftModal draft={editing.draft} onClose={() => setEditing(null)} />
      )}
      <CreatorToaster />

      {total > 0 && (
        <HbPager
          className="mx-4 shrink-0"
          total={total} count={total - watchers.length} page={current} size={pageSize} sizes={[...PAGE_SIZES]}
          noun={watchers.length ? `creators + ${watchers.length} watcher${watchers.length > 1 ? "s" : ""}` : "creators"}
          onPage={setPage} onSize={(pageSize) => set({ pageSize })}
        />
      )}
    </div>
  );
}

const PROXY_DOWN_TITLE = `${EXTRA_LABEL}\nThe proxy this Creator leaves through is unreachable; the relay rechecks it. ` +
  "On the Inflowwww proxy the Creator is moved to a healthy one after two failed rechecks; on a custom proxy, or with " +
  "no healthy Inflowwww proxy left, it stays here until the proxy answers again (Creators › Custom proxy to change it).";

function ConnectivityCell({ account, conn }: { account: AccountMeta; conn: RowConnectivity }) {
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      <span title={conn.title} className={cn(conn.tone === "ok" && "text-ok", conn.tone === "err" && "text-err")}>
        {conn.label}
      </span>
      {conn.dead && (
        <>
          <Badge color="err" title={describeDeadSession(account.session_dead_reason, PLATFORM_NAME[accountPlatform(account)])}>
            automations paused
          </Badge>
          <span className="text-[11px] text-fg-dim whitespace-nowrap">
            unlinked {fmtRelTime(account.session_dead_at)}
          </span>
        </>
      )}
      {account.proxy_down && !conn.cellDown && !(account as { rosterPending?: true }).rosterPending && (
        <Badge color="err" title={PROXY_DOWN_TITLE}>
          {account.proxy_bad_reason === "flapping" ? "proxy refusing" : "proxy unreachable"}
        </Badge>
      )}
    </span>
  );
}

function Row({
  account,
  profile,
  avatarHealth,
  conn,
  proxy,
  employees,
  isDefault,
  onLink: onLinkAt,
  onEdit,
  onLinkAnother,
  onRename,
  onActivate,
  onToggleActive,
  onDelete,
  onTranslate,
}: {
  account: AccountMeta;
  profile?: CreatorProfile;
  avatarHealth?: AvatarHealth;
  conn: RowConnectivity;
  proxy: string | null;
  employees: ReactNode;
  isDefault: boolean;
  onLink?: (at: SectionKey, accountId: string) => void;
  onEdit: () => void;
  onLinkAnother?: () => void;
  onRename: (n: string) => void;
  onActivate: () => void;
  onToggleActive: () => void;
  onDelete: () => void;
  onTranslate?: (on: boolean) => void;
}) {
  const row = platformRow(accountPlatform(account));
  const watcher = account.role === "watcher";
  const onLink = row && onLinkAt
    ? () => onLinkAt(row.relink, account.id)
    : undefined;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(account.nickname || account.id);

  const commitRename = () => {
    setEditing(false);
    const orig = account.nickname || account.id;
    if (draft.trim() && draft.trim() !== orig) {
      onRename(draft.trim());
    }
  };

  const label = account.nickname || account.id;
  const extras = [
    EXTRA_LABEL, account.id, proxy, account.last_used_at && `Last used ${fmtRelTime(account.last_used_at)}`,
  ].filter(Boolean).join("\n");
  const name = (
    <div className="flex items-center gap-3" title={extras}>
      {profile?.avatar
        ? <img src={profile.avatar} alt="" aria-hidden className="h-6 w-6 shrink-0 rounded-full object-cover" />
        : row?.bindsProxy
          ? (
            <span className="h-6 w-6 shrink-0 overflow-hidden rounded-full" aria-hidden>
              <AccountAvatarPicture account={{ ...account, color: account.color || "#888" }} letters={0} initialClassName="" health={avatarHealth} />
            </span>
          )
          : <span className="h-6 w-6 rounded-full shrink-0" style={{ background: account.color || "#888" }} aria-hidden />}
      {editing ? (
        <Input
          aria-label={`Rename ${label}`}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commitRename}
          onKeyDown={(e) => {
            if (e.key === "Enter") commitRename();
            if (e.key === "Escape") { setEditing(false); setDraft(label); }
          }}
          autoFocus
          className="w-44 py-1 text-sm"
        />
      ) : (
        <span className="truncate">{profile?.name || label}</span>
      )}
      {watcher && <Badge color="muted" title="Watcher account: reads what your Creators send; not a Creator">watcher</Badge>}
      {profile?.unfinished && (
        <button type="button" onClick={onEdit} className="shrink-0 whitespace-nowrap rounded bg-accent/15 px-1.5 py-0.5 text-[12px] font-medium text-accent hover:bg-accent/25">
          {FINISH_SETUP}
        </button>
      )}
    </div>
  );
  const tag = profile?.tag ? <Badge color="muted">{profile.tag}</Badge> : null;
  const translate = watcher ? null : (
    <Switch checked={account.translate === true} label={`Translation for ${label}`} onChange={onTranslate} />
  );

  const { connected } = conn;
  const caps: RowCaps = {
    edit: !connected, recovery: !connected && !!row && LINKERS[row.relink].recovery,
    linkAnother: !watcher, toggleActive: !watcher, makeDefault: !isDefault && !watcher,
  };
  const actions = (
    <>
      <div className="flex items-center gap-2">
        {connected ? (
          <button type="button" aria-label="Edit" title="Edit" onClick={onEdit} className={ACT}>
            <Pencil className="h-4 w-4" aria-hidden />
          </button>
        ) : row && (
          <button
            type="button" aria-label={ROW_LINK} title={ROW_LINK}
            onClick={() => onLink?.()}
            className={ACT}
          >
            <Link2 className="h-4 w-4" aria-hidden />
          </button>
        )}
        <RowMenu
          label={label}
          caps={caps}
          site={row?.label}
          onLink={onLink}
          onEdit={onEdit}
          onLinkAnother={onLinkAnother}
          onDelete={onDelete}
          onRename={() => { setDraft(label); setEditing(true); }}
          onActivate={onActivate}
          active={account.is_active}
          onToggleActive={onToggleActive}
        />
      </div>
    </>
  );

  const cells: RowCells = { account, conn, employees, isDefault, name, tag, translate, actions };
  return (
    <tr className={cn(HB_TABLE.row, conn.cellDown && "opacity-60")} data-testid={watcher ? "accounts-watcher-row" : undefined}
      data-cell-down={conn.cellDown ? account.id : undefined}>
      {COLUMNS.map((c) => (
        <td key={c.key} className={cn(HB_TABLE.td, c.sticky && STICKY)}>{c.cell(cells)}</td>
      ))}
    </tr>
  );
}

interface RowCaps { edit: boolean; recovery: boolean; linkAnother: boolean; toggleActive: boolean; makeDefault: boolean }

function RowMenu({
  label, caps, site, onLink, onEdit, onLinkAnother, onDelete, onRename, onActivate, active, onToggleActive,
}: {
  label: string;
  caps: RowCaps;
  site?: string;
  onLink?: () => void;
  onEdit: () => void;
  onLinkAnother?: () => void;
  onDelete: () => void;
  onRename: () => void;
  onActivate: () => void;
  active: boolean;
  onToggleActive: () => void;
}) {
  const { open, setOpen, ref } = useOutsideClose();
  const [pos, setPos] = useState<{ top: number; right: number } | null>(null);

  function toggle(e: React.MouseEvent<HTMLButtonElement>) {
    const r = e.currentTarget.getBoundingClientRect();
    setPos({ top: r.bottom + 4, right: Math.max(8, window.innerWidth - r.right) });
    setOpen((o) => !o);
  }
  const item = (
    text: string, run?: () => void,
    opts: { title?: string; disabled?: boolean; danger?: boolean; icon?: LucideIcon } = {},
  ) => {
    const off = opts.disabled || !run;
    const Icon = opts.icon;
    return (
      <button
        type="button" role="menuitem" disabled={off} title={opts.title ?? (off ? NOT_WIRED : undefined)}
        onClick={() => { setOpen(false); run?.(); }}
        className={cn(
          MENU_ROW, Icon && "flex items-center gap-2",
          off ? MENU_OFF : MENU_ON, opts.danger && !off && "text-err",
        )}
      >
        {Icon && <Icon className="h-4 w-4 shrink-0" aria-hidden />}
        {text}
      </button>
    );
  };

  return (
    <div ref={ref} className="inline-flex">
      <button
        type="button" aria-label={`More actions for ${label}`} aria-haspopup="menu" aria-expanded={open}
        onClick={toggle} className={ACT}
      >
        <EllipsisVertical className="h-4 w-4" aria-hidden />
      </button>
      {open && pos && (
        <div role="menu" aria-label={`Actions for ${label}`} className={MENU_BOX} style={{ top: pos.top, right: pos.right }}>
          {caps.edit && item("Edit", onEdit, { icon: Pencil })}
          {caps.linkAnother && item("Link another account", onLinkAnother, { icon: Plus })}
          {caps.toggleActive && (active
            ? item("Deactivate", onToggleActive, { icon: UserX })
            : item("Activate", onToggleActive, { icon: UserCheck }))}
          {item("Delete", onDelete, { danger: true, icon: Trash2 })}
          {caps.recovery && (
            <div role="group" aria-label="Recovery" className={MENU_RULE}>
              {item(`Log in to account via ${site}`, onLink)}
              {item("Log in to account via Login+")}
            </div>
          )}
          <div role="group" aria-label={EXTRA_LABEL} className={MENU_RULE}>
            <div className="px-3 py-1"><ExtraTag /></div>
            {item("Rename", onRename, { title: EXTRA_LABEL })}
            {caps.makeDefault && item("Make default", onActivate, { title: EXTRA_LABEL })}
          </div>
        </div>
      )}
    </div>
  );
}
