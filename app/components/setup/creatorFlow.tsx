"use client";


import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Camera, Check, Info, Loader2, Plus, X } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";

import { useOutsideClose } from "@/components/ui/Menu";
import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { anchorPanel } from "@/lib/anchorPanel";

import { FIELD, HB_DIM, RADIO, RADIO_GROUP, RADIO_ITEM, STEP_TITLE, T } from "@/components/setup/creatorFlowUi";
import { CreatorToaster, INFLOWWWW_PROXY, NO_PROXY, toast, useProxyList } from "@/components/setup/creatorToast";
import type { ProxyChoice, ProxyList } from "@/components/setup/proxyApi";
import { relay, type Employee } from "@/lib/relay";
import { cellMode } from "@/lib/cellFlag";
import { PROXY_TARGET_REQUIRED, proxyTarget, proxyUseCount, unusedFirst } from "./proxyApi";
import { GENDERS, SETTINGS_NOT_LOADED, avatarDataUrl, type CreatorDetails, type CreatorProfile, type useCreatorProfiles } from "@/lib/creatorProfiles";
import { cn } from "@/lib/utils";
import { BRAND_NAME } from "@/lib/brand";

export {
  FIELD, FlowButton, FlowModal, HB_DIM, LinkedLine, RADIO, RADIO_GROUP, RADIO_ITEM, STEP_TITLE, StepIndicator, T,
} from "@/components/setup/creatorFlowUi";
export { CreatorToaster, INFLOWWWW_PROXY, NO_PROXY, toast, useProxyList } from "@/components/setup/creatorToast";
export { applyProxy, currentProxy, type ProxyChoice, type ProxyList } from "@/components/setup/proxyApi";

const LABEL = "mb-1 block text-sm font-medium";


const NAME_RE = /^[0-9a-zA-Z_\s一-龥]+$/;
export function creatorDetailsError(v: CreatorDetails): string | null {
  if (!v.name.trim()) return T.enterName;
  if (!NAME_RE.test(v.name)) return T.namePattern;
  if (!v.gender) return T.gender;
  return null;
}

export function CreatorsDetailsForm({ value, onChange, showTitle }: {
  value: CreatorDetails;
  onChange: (v: CreatorDetails) => void;
  showTitle?: boolean;
}) {
  const id = useId();
  const file = useRef<HTMLInputElement>(null);
  const [touched, setTouched] = useState(false);
  const set = (p: Partial<CreatorDetails>) => onChange({ ...value, ...p });
  const nameErr = touched ? (!value.name.trim() ? T.enterName : !NAME_RE.test(value.name) ? T.namePattern : null) : null;
  return (
    <div className="space-y-6">
      {showTitle && <p className={cn(STEP_TITLE, "mb-0")}>{T.creatorDetails}</p>}
      <div>
        <span className={LABEL}>{T.displayImage}</span>
        <button
          type="button" aria-label={T.displayImage} onClick={() => file.current?.click()}
          className="relative grid h-16 w-16 place-items-center overflow-hidden rounded-full border border-dashed border-white/[.24] bg-[#161616] hover:border-cta [html[data-theme=light]_&]:bg-black/5"
        >
          {value.avatar
            ? <img src={value.avatar} alt="" className="h-full w-full object-cover" />
            : <Camera className="h-5 w-5 text-fg-dim" aria-hidden />}
        </button>
        <input
          ref={file} type="file" accept="image/*" hidden data-testid="avatar-file"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void avatarDataUrl(f).then((avatar) => set({ avatar })).catch(() => toast("not an image", "err"));
            e.target.value = "";
          }}
        />
      </div>
      <div>
        <label htmlFor={`${id}-name`} className={LABEL}>{T.creatorName}</label>
        <input
          id={`${id}-name`} maxLength={50} value={value.name} className={FIELD}
          onChange={(e) => set({ name: e.target.value })} onBlur={() => setTouched(true)}
          aria-invalid={!!nameErr}
        />
        {nameErr && <p className="mt-1 text-xs text-err">{nameErr}</p>}
      </div>
      <div>
        <label htmlFor={`${id}-gender`} className={LABEL}>{T.gender}</label>
        <select id={`${id}-gender`} value={value.gender ?? ""} onChange={(e) => set({ gender: e.target.value as CreatorDetails["gender"] })} className={FIELD}>
          <option value="" disabled hidden />
          {GENDERS.map((g) => <option key={g} value={g}>{g}</option>)}
        </select>
      </div>
    </div>
  );
}


export interface AccountDetails {
  nickname: string;
  tag: string;
  employeeIds: number[];
  notes: string;
}

export const assignedIds = (roster: Employee[] | null, accountId: string) =>
  (roster ?? []).filter((e) => e.account_ids?.includes(accountId)).map((e) => e.id);

export function EditCreatorForm({ value, onChange, tags, roster }: {
  value: AccountDetails;
  onChange: (v: AccountDetails) => void;
  tags: string[];
  roster: Employee[] | null;
}) {
  const id = useId();
  const set = (p: Partial<AccountDetails>) => onChange({ ...value, ...p });
  return (
    <div className="space-y-6">
      <div>
        <label htmlFor={`${id}-nick`} className={LABEL}>{T.nickname}</label>
        <input
          id={`${id}-nick`} placeholder={T.nickname} maxLength={50} value={value.nickname} className={FIELD}
          onChange={(e) => set({ nickname: e.target.value })}
        />
      </div>
      <div>
        <label htmlFor={`${id}-tag`} className={LABEL}>{T.tagOptional}</label>
        <span className="relative block">
          <input
            id={`${id}-tag`} list={`${id}-tags`} placeholder={T.tag} maxLength={32} value={value.tag} className={FIELD}
            onChange={(e) => set({ tag: e.target.value })}
          />
          {value.tag && (
            <button type="button" aria-label="Clear tag" onClick={() => set({ tag: "" })} className="absolute right-2 top-1/2 -translate-y-1/2 text-fg-dim">
              <X className="h-4 w-4" aria-hidden />
            </button>
          )}
          <datalist id={`${id}-tags`}>{tags.map((t) => <option key={t} value={t} />)}</datalist>
        </span>
      </div>
      <div>
        <span className={LABEL}>{T.assignedEmployees}</span>
        <SelectEmployee value={value.employeeIds} onChange={(employeeIds) => set({ employeeIds })} roster={roster} />
      </div>
      <div>
        <label htmlFor={`${id}-notes`} className={LABEL}>{T.notesOptional}</label>
        <input
          id={`${id}-notes`} placeholder={T.notesPlaceholder} maxLength={64} value={value.notes} className={FIELD}
          onChange={(e) => set({ notes: e.target.value })}
        />
      </div>
    </div>
  );
}

function SelectEmployee({ value, onChange, roster }: {
  value: number[]; onChange: (v: number[]) => void; roster: Employee[] | null;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const { open, setOpen, ref } = useOutsideClose({ extraRefs: [panelRef] });
  const hydrated = useHydrated();
  usePortalOwner(panelRef, ref, open);
  const [style, setStyle] = useState<CSSProperties | null>(null);
  const [q, setQ] = useState("");
  useEffect(() => {
    if (!open) return;
    const onScroll = (ev: Event) => {
      if (ev.target instanceof Node && panelRef.current?.contains(ev.target)) return;
      setOpen(false);
    };
    window.addEventListener("scroll", onScroll, true);
    return () => window.removeEventListener("scroll", onScroll, true);
  }, [open, setOpen]);
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const trigger = ref.current;
      const panel = panelRef.current;
      if (!trigger || !panel) return;
      const r = trigger.getBoundingClientRect();
      const vp = { width: window.innerWidth, height: window.innerHeight };
      const maxW = Math.max(0, vp.width - 16);
      const panelW = Math.min(Math.max(r.width, panel.offsetWidth, 240), maxW);
      const panelH = Math.min(panel.scrollHeight || panel.offsetHeight || 256, 256);
      const coords = anchorPanel(r, { width: panelW, height: panelH }, vp, "left", 8);
      setStyle({
        top: coords.top,
        bottom: coords.bottom,
        left: coords.left,
        right: coords.right,
        width: r.width > 0 ? Math.min(r.width, maxW) : undefined,
        maxWidth: "calc(100vw - 16px)",
        maxHeight: Math.max(0, Math.min(256, vp.height - 16, coords.maxHeight)),
      });
    };
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [open, ref, q, roster?.length]);
  if (!roster) {
    return <div aria-disabled="true" title="Employee list unavailable" className={cn(FIELD, "flex items-center opacity-50")}>{T.selectEmployee}</div>;
  }
  const all = roster.filter((e) => e.account_ids == null);
  const names = [...all, ...roster.filter((e) => value.includes(e.id))].map((e) => e.display_name);
  const shown = roster.filter((e) => e.display_name.toLowerCase().includes(q.trim().toLowerCase()));
  const panel = open ? (
    <div
      ref={panelRef}
      role="listbox"
      aria-label={T.assignedEmployees}
      aria-multiselectable="true"
      style={style ?? { left: 8, top: 8, visibility: "hidden", maxWidth: "calc(100vw - 16px)" }}
      className={cn("fixed max-h-64 overflow-y-auto rounded-lg border border-white/[.09] bg-panel p-1 shadow-lg [html[data-theme=light]_&]:border-black/[.09]", POPUP_Z)}
    >
      <input
        aria-label="Search employees" placeholder={T.selectEmployee} value={q} onChange={(e) => setQ(e.target.value)}
        className="mb-1 h-8 w-full rounded-md border-0 bg-[#161616] px-2 text-sm placeholder:text-[#a6a6a6] focus:outline-none [html[data-theme=light]_&]:bg-black/5"
      />
      {shown.length === 0 && <p className="px-3 py-1.5 text-sm text-fg-dim">No data</p>}
      {shown.map((e) => {
        const fixed = e.account_ids == null;
        const on = fixed || value.includes(e.id);
        return (
          <label key={e.id} title={fixed ? "Can open every Creator (Employees)" : undefined} className={cn("flex items-center gap-2 rounded px-3 py-1.5 text-sm", fixed ? "opacity-60" : "hover:bg-bg-elev-2")}>
            <input
              type="checkbox" role="option" aria-selected={on} checked={on} disabled={fixed} className="accent-cta"
              onChange={() => onChange(on ? value.filter((x) => x !== e.id) : [...value, e.id])}
            />
            {e.display_name}
            {fixed && <span className="ml-auto text-xs text-fg-dim">All creators</span>}
          </label>
        );
      })}
    </div>
  ) : null;
  return (
    <div ref={ref} className="relative">
      <button
        type="button" aria-label="Assigned employees" aria-haspopup="listbox" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className={cn(FIELD, "truncate text-left", !names.length && "text-muted")}
      >
        {names.length ? names.join(", ") : T.selectEmployee}
      </button>
      {panel && (hydrated ? createPortal(panel, document.body) : panel)}
    </div>
  );
}

export function useRoster(): Employee[] | null {
  const q = useQuery<{ employees: Employee[] }>({
    queryKey: ["employees", "active"],
    queryFn: () => relay.get<{ employees: Employee[] }>("/admin/employees?include_disabled=false"),
    staleTime: 10_000,
    retry: false,
  });
  return q.error ? null : (q.data?.employees ?? []).filter((e) => !!e.chatter_id);
}

export function useSaveAccountDetails(profiles: ReturnType<typeof useCreatorProfiles>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async ({ accountId, before, roster, details, creator, draftId }: {
      accountId: string;
      before: string;
      roster: Employee[] | null;
      details: AccountDetails;
      creator?: Partial<CreatorDetails>;
      draftId?: string;
    }) => {
      if (!profiles.wired) throw new Error(SETTINGS_NOT_LOADED);
      const nick = details.nickname.trim();
      if (nick && nick !== before) {
        await relay.patch(`/admin/accounts/${encodeURIComponent(accountId)}`, { nickname: nick });
      }
      for (const e of roster ?? []) {
        if (e.account_ids == null) continue;
        const has = e.account_ids.includes(accountId);
        const want = details.employeeIds.includes(e.id);
        if (has === want) continue;
        const ids = want ? [...e.account_ids, accountId] : e.account_ids.filter((x) => x !== accountId);
        await relay.put(`/admin/employees/${e.id}/access`, { account_ids: ids });
      }
      const profile: CreatorProfile = {
        ...creator, tag: details.tag.trim() || undefined, notes: details.notes.trim() || undefined, unfinished: undefined,
      };
      await profiles.linkAccount(accountId, profile, draftId);
    },
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: ["accounts"] });
      void qc.invalidateQueries({ queryKey: ["employees"] });
    },
  });
}


export function proxyText(choice: ProxyChoice, list?: ProxyList) {
  if (choice.type === "infloww") return INFLOWWWW_PROXY;
  if (choice.type === "none" || !choice.label) return NO_PROXY;
  const p = list?.proxies.find((x) => x.label === choice.label && (!choice.cell || x.cell === choice.cell));
  return p ? `${p.label} ${p.scheme} ${p.host}:${p.port}` : choice.label;
}

export function SelectProxyUI({ value, onChange }: { value: ProxyChoice; onChange: (v: ProxyChoice) => void }) {
  const proxiesQ = useProxyList();
  const poolEmpty = !proxiesQ.data?.pool?.size;
  const pick = async (label: string) => {
    onChange({ type: "custom", label, ok: null });
    try {
      const r = await relay.post<{ ok?: boolean }>(`/admin/proxies/${encodeURIComponent(label)}/test`, undefined,
        proxyTarget());
      onChange({ type: "custom", label, ok: !!r?.ok });
    } catch {
      onChange({ type: "custom", label, ok: false });
    }
  };
  const radio = (type: ProxyChoice["type"], title: string, desc: string, disabled = false) => (
    <label className={RADIO_ITEM}>
      <input
        type="radio" name="proxy-type" checked={value.type === type} disabled={disabled} className={RADIO}
        onChange={() => onChange(type === "custom" ? { type, label: "", ok: null } : { type })}
      />
      <span className="min-w-0">
        <span className="block">{title}</span>
        <span className={cn("mt-1 block text-[14px] leading-[18px]", HB_DIM)}>{desc}</span>
      </span>
    </label>
  );
  return (
    <div className="space-y-4">
      <div>
        <p className={STEP_TITLE}>{T.proxySelection}</p>
        <p className={cn("-mt-2 text-sm", HB_DIM)}>{T.proxyRequired}</p>
      </div>
      <div role="radiogroup" aria-label={T.proxySelection} className={RADIO_GROUP}>
        {radio(
          "infloww", INFLOWWWW_PROXY,
          poolEmpty && !proxiesQ.isLoading
            ? `No ${BRAND_NAME} proxies are set up on this server.`
            : `The least-used of ${BRAND_NAME}'s proxies, picked for this account and kept.`,
          poolEmpty && value.type !== "infloww",
        )}
        {radio("none", NO_PROXY, "The relay connects from its own server IP; no proxy is used.")}
        {radio("custom", T.customProxy, cellMode() ? PROXY_TARGET_REQUIRED : T.useOwnProxy, cellMode())}
      </div>
      {value.type === "custom" && !cellMode() && (
        <div className="space-y-2">
          <ul aria-label="Proxies" className="max-h-48 overflow-y-auto rounded-lg bg-[#161616] py-1 [html[data-theme=light]_&]:bg-black/5">
            {proxiesQ.isLoading && <li className="px-3 py-2 text-sm text-fg-dim">{T.checking}</li>}
            {proxiesQ.data && proxiesQ.data.proxies.length === 0 && <li className="px-3 py-2 text-sm text-fg-dim">No data</li>}
            {unusedFirst(proxiesQ.data?.proxies ?? []).map((p) => (
              <li key={p.label}>
                <button
                  type="button" aria-pressed={value.label === p.label} onClick={() => void pick(p.label)}
                  className={cn("flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-white/[.055]", value.label === p.label && "bg-white/[.09]")}
                >
                  <span>
                    {proxyText({ type: "custom", label: p.label, ok: null }, proxiesQ.data)}
                    {proxyUseCount(p) > 0 && <span className={cn("ml-2 text-xs", HB_DIM)}>used by {proxyUseCount(p)} Creator{proxyUseCount(p) === 1 ? "" : "s"}</span>}
                  </span>
                  {value.label === p.label && (
                    value.ok === null ? <Loader2 className="h-4 w-4 animate-spin text-fg-dim" aria-label={T.checking} />
                      : value.ok ? <Check className="h-4 w-4 text-[#58A744]" aria-label="Proxy works" />
                      : <span className="flex items-center gap-1 text-xs text-[#FF5C9E]"><Info className="h-4 w-4" aria-hidden />{T.proxyError}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
          <a href="/creators/proxy" target="_blank" rel="noreferrer" className="inline-flex h-8 items-center gap-1 rounded-lg bg-[#2c2c2c] px-3 text-sm font-medium hover:bg-[#383838] [html[data-theme=light]_&]:bg-black/[.09]">
            <Plus className="h-4 w-4" aria-hidden />{T.newProxy}
          </a>
        </div>
      )}
    </div>
  );
}

export const proxyChoiceReady = (v: ProxyChoice) => v.type !== "custom" || (!!v.label && v.ok === true);

