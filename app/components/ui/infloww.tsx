"use client";


import {
  forwardRef, useCallback, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore,
  type ButtonHTMLAttributes, type CSSProperties, type HTMLAttributes, type LabelHTMLAttributes, type TextareaHTMLAttributes, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { usePathname, useRouter } from "next/navigation";
import { ArrowRight, BookOpen, Calendar, ChevronDown, ChevronLeft, SlidersHorizontal } from "lucide-react";

import { AccountAvatarPicture } from "@/components/ui/AccountAvatarPicture";
import { InfoTip } from "@/components/ui/InfoTip";
import { useOutsideClose } from "@/components/ui/Menu";
import { EmptyState, type EmptyKind } from "@/components/ui/EmptyState";
import {
  HB_FILL_3, HB_TEXT, IF_FIELD, IfButton, ifButtonClass, IfInput, IfNativeSelect, IfSegmented, IfSwitch,
  type IconProp, type IfOption, type IfSwitchGrey, type SegmentMeta,
} from "@/components/ui/ifControls";
import { Listbox } from "@/components/ui/ifSelect";
import { POPUP_Z, useHydrated, usePortalOwner } from "@/hooks/usePopupDismiss";
import { anchorPanel } from "@/lib/anchorPanel";
import type { AccountMeta, WatcherAccount } from "@/lib/relay";
import { utcOffsetLabel } from "@/lib/utcOffset";
import { cn } from "@/lib/utils";

export { EmptyState, type EmptyKind };
export {
  IfButton, ifButtonClass, IfInput, IfNativeSelect, IfSegmented, IfSwitch,
  type IfOption, type IfSwitchGrey, type SegmentMeta,
};
export { HbFilter, HbFilterLg, HbSelect, IfSelect } from "@/components/ui/ifSelect";
export { HbPager, IfPager } from "@/components/ui/ifPager";
export { HbModal, IfModal } from "@/components/ui/ifModal";


function UtcLabel({ zone }: { zone: string | null }) {
  return (
    <span className="flex shrink-0 items-center gap-1 text-[14px] text-fg-dim tabular-nums">
      <span suppressHydrationWarning>{utcOffsetLabel(zone)}</span>
      <InfoTip text="Set by your organization" />
    </span>
  );
}

export function InflowwPageHeader({
  title, utc, extra, extraRow, actions, children, weight = "semibold", onBack, backControl, backLabel, className,
}: {
  title: ReactNode;
  utc?: string | null;
  extra?: ReactNode;
  extraRow?: boolean;
  actions?: ReactNode;
  children?: ReactNode;
  weight?: "semibold" | "medium";
  onBack?: () => void;
  backControl?: string;
  backLabel?: string;
  className?: string;
}) {
  const right = actions || children;
  return (
    <header className={cn("flex h-12 shrink-0 items-center justify-between gap-4 border-b border-border bg-bg px-6",
      extraRow && "max-sm:h-auto max-sm:flex-wrap max-sm:gap-y-2 max-sm:py-2", className)}>
      <div className={cn("flex min-w-0 items-center gap-6", extraRow && "max-sm:contents")}>
        <div className="flex min-w-0 items-center gap-3">
          {onBack && (
            <button type="button" aria-label={backLabel ? undefined : "Back"} onClick={onBack} data-oi-control={backControl}
              className={cn(
                "-ml-1 shrink-0 text-fg-dim hover:text-accent",
                backLabel ? "inline-flex items-center gap-1 text-[14px] font-medium" : "grid h-6 w-6 place-items-center",
              )}>
              <ChevronLeft className={backLabel ? "h-4 w-4" : "h-5 w-5"} aria-hidden />
              {backLabel && <span>{backLabel}</span>}
            </button>
          )}
          <h1 className={cn("truncate text-[16px] text-fg", weight === "medium" ? "font-medium" : "font-semibold")}>
            {title}
          </h1>
          {utc !== undefined && <UtcLabel zone={utc} />}
        </div>
        {extraRow && extra ? <div className="max-sm:order-last max-sm:w-full">{extra}</div> : extra}
      </div>
      {right && <div className="flex shrink-0 items-center gap-4">{actions}{children}</div>}
    </header>
  );
}

export function IfBody({ className, ...rest }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("px-6 pt-4 pb-6", className)} {...rest} />;
}


export function IfCard({
  title, info, extra, collapsible, open, defaultOpen = true, onToggle, summary, disabled, className, children, ...rest
}: Omit<HTMLAttributes<HTMLElement>, "title"> & {
  title?: ReactNode;
  disabled?: boolean;
  info?: string;
  extra?: ReactNode;
  collapsible?: boolean;
  open?: boolean;
  defaultOpen?: boolean;
  onToggle?: (open: boolean) => void;
  summary?: ReactNode;
}) {
  const [own, setOwn] = useState(defaultOpen);
  const bodyId = useId();
  const tip = info && <InfoTip text={info} className="ml-[9px] text-fg-dim" />;
  const isOpen = open ?? own;
  const lock = (n: ReactNode) => (disabled === undefined || !n ? n
    : <fieldset disabled={disabled} className="min-w-0 disabled:opacity-60">{n}</fieldset>);
  const toggle = () => {
    if (open === undefined) setOwn(!isOpen);
    onToggle?.(!isOpen);
  };
  return (
    <section className={cn("rounded-[12px] bg-bg-elev-1 px-6 pb-4 pt-5", className)} {...rest}>
      {collapsible ? (
        <div className="flex items-center gap-3">
          <h2 className={cn("flex min-w-0 flex-1 items-center text-[16px] font-medium", HB_TEXT)}>
            <button type="button" aria-expanded={isOpen} aria-controls={bodyId} onClick={toggle}
              className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1 text-left">
              <span className="min-w-0 flex-1 truncate">{title}</span>
              {!isOpen && summary && (
                <span className="text-[14px] font-normal text-fg-dim max-sm:order-last max-sm:w-full">{summary}</span>
              )}
              <ChevronDown aria-hidden className={cn("h-4 w-4 shrink-0 text-fg-dim transition-transform", !isOpen && "-rotate-90")} />
            </button>
            {tip}
          </h2>
          {lock(extra)}
        </div>
      ) : (title || extra) && (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className={cn("flex items-center text-[16px] font-medium", HB_TEXT)}>
            {title}
            {tip}
          </h2>
          {lock(extra)}
        </div>
      )}
      {collapsible ? <div id={bodyId} hidden={!isOpen}>{lock(children)}</div> : lock(children)}
    </section>
  );
}

export type EditorAction = {
  label: string;
  onClick: () => void;
  disabled?: boolean;
  disabledReason?: string;
  pending?: boolean;
  pendingLabel?: string;
  icon?: IconProp["icon"];
};

function EditorButton({ action, variant }: { action: EditorAction; variant: "primary" | "default" }) {
  const off = !!action.disabled || !!action.pending;
  return (
    <IfButton variant={variant} icon={action.icon} onClick={action.onClick} disabled={off}
      title={action.disabled ? action.disabledReason : undefined}>
      {action.pending ? action.pendingLabel ?? action.label : action.label}
    </IfButton>
  );
}

export function IfEditorHeader({ title, onBack, save, publish, status, extra, error }: {
  title: ReactNode;
  onBack: () => void;
  save?: EditorAction;
  publish?: EditorAction;
  status?: ReactNode;
  extra?: ReactNode;
  error?: string | null;
}) {
  return (
    <InflowwPageHeader title={title} onBack={onBack} backLabel="Back" extra={status} extraRow
      actions={(error || extra || save || publish) && (
        <div className="flex flex-wrap items-center gap-3">
          {error && <span role="alert" className="text-[12px] text-err">{error}</span>}
          {extra}
          {save && <EditorButton action={save} variant="default" />}
          {publish && <EditorButton action={publish} variant="primary" />}
        </div>
      )} />
  );
}


export interface SaveVerdict { pending: boolean; saved: boolean; error: string | null; dirty?: boolean }

export const saveVerdict = (
  m: { isPending: boolean; isSuccess: boolean; error: Error | null }, clean = true,
): SaveVerdict => ({ pending: m.isPending, saved: m.isSuccess && clean, error: m.error ? m.error.message || "Save failed" : null });

const FLOAT = "fixed bottom-[calc(env(safe-area-inset-bottom)+1rem)] left-1/2 z-30 flex -translate-x-1/2 items-center gap-3 "
  + "rounded-xl border border-border bg-panel px-4 py-2 shadow-lg";

function useOffscreen(on: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const [away, setAway] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!on || !el || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(([e]) => setAway(!e.isIntersecting));
    io.observe(el);
    return () => { io.disconnect(); setAway(false); };
  }, [on]);
  return [ref, on && away] as const;
}

export function SaveRow({ save, onSave, disabled, warn, label = "Save", form, children }: {
  save: SaveVerdict;
  disabled?: boolean;
  warn?: string | null;
  label?: string;
  children?: ReactNode;
} & ({ onSave: () => void; form?: never } | { form: string; onSave?: never })) {
  const [ref, floating] = useOffscreen(save.dirty !== undefined && (save.dirty || save.pending || !!save.error));
  const button = (
    <IfButton type={form ? "submit" : "button"} form={form} variant="primary" onClick={onSave}
      disabled={save.pending || disabled} className="min-w-[76px]">
      {save.pending ? "Saving…" : label}
    </IfButton>
  );
  const unsavedNote = save.dirty && !save.pending && <span className="text-[12px] text-muted">Unsaved changes</span>;
  const errorNote = save.error && <span className="text-[12px] text-err">{save.error}</span>;
  return (
    <div ref={ref} className="flex items-center gap-3">
      {button}
      {children}
      {warn && <span className="text-[12px] text-warn">{warn}</span>}
      {unsavedNote}
      {save.saved && <span className="text-[12px] text-ok">Saved</span>}
      {errorNote}
      {floating && createPortal(
        <div role="region" aria-label="Unsaved changes" data-save-float="" className={FLOAT}>{button}{unsavedNote}{errorNote}</div>,
        document.body,
      )}
    </div>
  );
}

export const LEARN = "inline-flex items-center gap-1 text-[14px] text-accent hover:text-accent-hover";

export function IfLearn({ href, tip, children = "Learn", className }: (
  | { href: string; tip?: never }
  | { tip: ReactNode; href?: never }
) & {
  children?: ReactNode;
  className?: string;
}) {
  const panelRef = useRef<HTMLSpanElement>(null);
  const { open, setOpen, ref } = useOutsideClose<HTMLSpanElement>({ extraRefs: [panelRef] });
  const hydrated = useHydrated();
  usePortalOwner(panelRef, ref, open);
  const [style, setStyle] = useState<CSSProperties | null>(null);
  const tipId = useId();
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const trigger = ref.current;
      const panel = panelRef.current;
      if (!trigger || !panel) return;
      const vp = { width: window.innerWidth, height: window.innerHeight };
      const maxW = Math.max(0, vp.width - 16);
      const pr = panel.getBoundingClientRect();
      const panelW = Math.min(Math.max(pr.width, panel.offsetWidth, 320), maxW);
      const panelH = Math.min(pr.height || panel.offsetHeight || 160, Math.max(0, vp.height - 16));
      const coords = anchorPanel(trigger.getBoundingClientRect(), { width: panelW, height: panelH }, vp, "right", 8);
      setStyle({
        top: coords.top,
        bottom: coords.bottom,
        left: coords.left,
        right: coords.right,
        maxWidth: "calc(100vw - 16px)",
        maxHeight: Math.max(0, Math.min(vp.height - 16, coords.maxHeight)),
      });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, ref]);
  const body = <><BookOpen className="h-4 w-4" aria-hidden />{children}</>;
  if (href) {
    return <a href={href} target="_blank" rel="noreferrer" className={cn(LEARN, className)}>{body}</a>;
  }
  const panel = open ? (
    <span ref={panelRef} id={tipId} role="note"
      style={style ?? { left: 8, top: 8, visibility: "hidden", maxWidth: "calc(100vw - 16px)" }}
      className={cn("fixed w-[320px] max-w-[calc(100vw-16px)] overflow-y-auto rounded-md border border-border bg-panel p-3 text-[14px] leading-[22px] text-fg shadow-lg", POPUP_Z)}>
      {tip}
    </span>
  ) : null;
  return (
    <span ref={ref} className="relative inline-flex">
      <button type="button" aria-expanded={open} aria-controls={open ? tipId : undefined} onClick={() => setOpen(!open)}
        className={cn(LEARN, className)}>
        {body}
      </button>
      {panel && (hydrated ? createPortal(panel, document.body) : panel)}
    </span>
  );
}

export const HbButton = forwardRef<
  HTMLButtonElement,
  ButtonHTMLAttributes<HTMLButtonElement> & IconProp & { variant?: "primary" | "secondary"; size?: "sm" | "md" | "lg" }
>(({ variant = "primary", size = "md", icon: Icon, className, children, type = "button", ...rest }, ref) => (
  <button
    ref={ref}
    type={type}
    className={cn(
      "inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap font-medium transition-opacity",
      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-cta/50",
      "disabled:cursor-not-allowed disabled:opacity-50",
      size === "sm" && "h-7 rounded-[4px] px-3 text-[14px]",
      size === "md" && "h-9 rounded-[4px] px-4 text-[14px]",
      size === "lg" && "h-9 rounded-lg px-4 text-[16px]",
      variant === "primary" ? "bg-cta text-black hover:opacity-90" : cn(HB_FILL_3, HB_TEXT, "hover:opacity-90"),
      className,
    )}
    {...rest}
  >
    {Icon && <Icon className="h-4 w-4" aria-hidden />}
    {children}
  </button>
));
HbButton.displayName = "HbButton";


export const IfTextArea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  ({ className, ...rest }, ref) => (
    <textarea
      ref={ref}
      className={cn(IF_FIELD, "block w-full resize-y px-[11px] py-1 outline-none placeholder:text-muted focus:border-accent", className)}
      {...rest}
    />
  ),
);
IfTextArea.displayName = "IfTextArea";

export function IfLabel({ required, className, children, ...rest }: LabelHTMLAttributes<HTMLLabelElement> & {
  required?: boolean;
  children: ReactNode;
}) {
  return (
    <label {...rest} className={cn("mb-2 block text-[14px] text-fg", className)}>
      {children}
      {required && <span aria-hidden className="ml-0.5 text-err">*</span>}
    </label>
  );
}

export function IfHelp({ className, children, ...rest }: HTMLAttributes<HTMLDivElement> & { children: ReactNode }) {
  return <div {...rest} className={cn("mt-1 text-[12px] text-muted", className)}>{children}</div>;
}

export function IfRangePicker({ from = "", to = "", onChange, id, disabled, title, className, control }: {
  from?: string;
  to?: string;
  onChange?: (range: { from: string; to: string }) => void;
  id?: string;
  disabled?: boolean;
  title?: string;
  className?: string;
  control?: string;
}) {
  const [focused, setFocused] = useState<"from" | "to" | null>(null);
  const field = (v: string) => cn(
    "h-full w-0 min-w-0 flex-1 bg-transparent text-[14px] outline-none [color-scheme:inherit] placeholder:text-[12px] placeholder:text-muted",
    "[&::-webkit-calendar-picker-indicator]:hidden disabled:cursor-not-allowed",
    v ? "text-fg" : "text-muted",
  );
  const openPicker = (e: ReactMouseEvent<HTMLInputElement>) => {
    try { e.currentTarget.showPicker?.(); } catch { /* not allowed (jsdom, cross-origin frame) */ }
  };
  const end = (which: "from" | "to", v: string) => ({
    type: v || focused === which ? "date" : "text",
    value: v,
    disabled,
    title,
    "data-oi-control": control,
    placeholder: which === "from" ? "Start date" : "End date",
    onFocus: () => setFocused(which),
    onBlur: () => setFocused(null),
    onClick: openPicker,
    className: field(v),
  });
  return (
    <span role="group" className={cn(IF_FIELD, "inline-flex h-8 w-[250px] items-center gap-2 px-[11px] focus-within:border-accent",
      disabled && "opacity-50 hover:border-border", className)}>
      <input id={id} aria-label="Start date" max={to || undefined} {...end("from", from)}
        onChange={(e) => onChange?.({ from: e.target.value, to })} />
      <ArrowRight aria-hidden className="h-3 w-3 shrink-0 text-muted" />
      <input aria-label="End date" min={from || undefined} {...end("to", to)}
        onChange={(e) => onChange?.({ from, to: e.target.value })} />
      <Calendar aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted" />
    </span>
  );
}

export function IfTabs<T extends string>({ tabs, value, onChange, extra, idPrefix, "aria-label": ariaLabel, className, wrap }: {
  tabs: IfOption<T>[];
  value: T;
  onChange: (value: T) => void;
  extra?: ReactNode;
  idPrefix?: string;
  "aria-label"?: string;
  className?: string;
  wrap?: boolean;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  const stop = tabs.some((t) => t.value === value) ? value : tabs[0]?.value;
  useEffect(() => {
    const list = listRef.current;
    const tab = list?.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
    if (!list || !tab) return;
    const reveal = () => {
      const l = list.getBoundingClientRect();
      const t = tab.getBoundingClientRect();
      if (t.left < l.left) list.scrollLeft -= l.left - t.left;
      else if (t.right > l.right) list.scrollLeft += t.right - l.right;
    };
    reveal();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(reveal);
    ro.observe(list);
    for (const el of Array.from(list.children)) ro.observe(el);
    return () => ro.disconnect();
  }, [value]);
  const onKey = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const btns = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]:not(:disabled)') ?? []);
    const at = btns.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    const to = e.key === "ArrowRight" ? (at + 1) % btns.length
      : e.key === "ArrowLeft" ? (at - 1 + btns.length) % btns.length
        : e.key === "Home" ? 0
          : e.key === "End" ? btns.length - 1
            : -1;
    if (to < 0) return;
    e.preventDefault();
    btns[to].focus();
  };
  return (
    <div className={cn("flex h-12 shrink-0 items-center gap-4 border-b border-border px-6", wrap && "max-sm:h-auto", className)}>
      <div ref={listRef} role="tablist" aria-label={ariaLabel} onKeyDown={onKey}
        className={cn("flex h-full min-w-0 gap-8 overflow-x-auto", wrap && "max-sm:flex-wrap max-sm:gap-x-6 max-sm:gap-y-0")}>
        {tabs.map((t) => {
          const on = t.value === value;
          return (
            <button key={t.value} type="button" role="tab" aria-selected={on} tabIndex={t.value === stop ? 0 : -1} disabled={t.disabled}
              id={idPrefix && `${idPrefix}-tab-${t.value}`} aria-controls={idPrefix && `${idPrefix}-panel-${t.value}`}
              aria-disabled={t.disabled || undefined} title={t.title}
              onClick={() => onChange(t.value)}
              className={cn(
                "relative h-full shrink-0 whitespace-nowrap text-[14px] transition-colors", wrap && "max-sm:h-10",
                "disabled:cursor-not-allowed disabled:text-border-light",
                "focus-visible:outline-none focus-visible:text-accent",
                on ? "text-accent after:absolute after:inset-x-0 after:bottom-0 after:h-0.5 after:bg-accent" : "text-fg hover:text-accent",
              )}>
              {t.label}
            </button>
          );
        })}
      </div>
      {extra && <div className="ml-auto flex shrink-0 items-center gap-4">{extra}</div>}
    </div>
  );
}

export function countActiveFilters<F extends object, K extends keyof F>(
  values: F, defaults: Pick<F, K>, filters: ReadonlyArray<K | readonly K[]>,
): number {
  return filters.filter((f) => (Array.isArray(f) ? f : [f]).some((k: K) => values[k] !== defaults[k])).length;
}

export function IfFilterFold({ active, className, children }: { active: number; className?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <>
      <IfButton
        icon={SlidersHorizontal}
        aria-expanded={open}
        aria-controls={id}
        onClick={() => setOpen((o) => !o)}
        className={cn("md:hidden", active > 0 && "border-accent text-accent", className)}
      >
        Filters{active > 0 && ` (${active} active)`}
      </IfButton>
      <div id={id} data-filter-fold className={cn(open ? "contents" : "hidden", "md:contents")}>{children}</div>
    </>
  );
}


const creatorName = (a: AccountMeta | WatcherAccount) => a.nickname || a.name || a.id;

function CreatorAvatar({ account }: { account: AccountMeta }) {
  const online = !!account.has_session && !account.session_dead_at;
  return (
    <span className="relative h-5 w-5 shrink-0">
      <span className="block h-5 w-5 overflow-hidden rounded-full">
        <AccountAvatarPicture account={account} letters={1} initialClassName="text-[10px] font-medium" sizePx={20} />
      </span>
      {online && <span data-online className="absolute -bottom-px -right-px h-1.5 w-1.5 rounded-full bg-ok ring-1 ring-[#1e1e1e] [html[data-theme=light]_&]:ring-bg-elev-1" />}
    </span>
  );
}

const ALL_CREATORS = "";

export function IfCreatorSelect({
  accounts, value, onChange, onAll, allLabel, allTitle, watchers, chips, details, searchable, disabled, className, placeholder = "No creators",
}: {
  accounts: AccountMeta[];
  value: string | null | undefined;
  onChange: (accountId: string) => void;
  onAll?: () => void;
  allLabel?: string;
  allTitle?: string;
  watchers?: WatcherAccount[];
  chips?: Record<string, string>;
  details?: Readonly<Record<string, string>>;
  searchable?: boolean;
  disabled?: boolean;
  className?: string;
  placeholder?: string;
}) {
  const byId = new Map(accounts.map((a) => [a.id, a]));
  const all: IfOption[] = onAll
    ? [{ value: ALL_CREATORS, text: allLabel ?? "All creators", label: allLabel ?? "All creators", title: allTitle }]
    : [];
  const options: IfOption[] = [...all, ...accounts.map((a) => ({
    value: a.id,
    text: creatorName(a),
    label: (
      <>
        <CreatorAvatar account={a} />
        {details?.[a.id] != null ? (
          <span className="flex min-w-0 flex-col leading-tight">
            <span className="truncate">{creatorName(a)}</span>
            <span className="text-[12px] font-normal text-fg-dim">
              {details[a.id]}
            </span>
          </span>
        ) : <span className="truncate">{creatorName(a)}</span>}
        {chips?.[a.id] && (
          <span data-testid="of-creator-chip" className="shrink-0 rounded-full border border-border px-1.5 text-[10px] text-fg-dim">{chips[a.id]}</span>
        )}
      </>
    ),
  })), ...(watchers ?? []).map((w) => ({
    value: `watcher:${w.id}`,
    text: creatorName(w),
    disabled: true,
    title: "Watcher account: not a Creator",
    label: (
      <>
        <span className="truncate">{creatorName(w)}</span>
        <span className="rounded bg-bg-elev-2 px-1 text-[10px] text-fg-dim">watcher</span>
      </>
    ),
  }))];
  return (
    <Listbox
      value={onAll ? value ?? ALL_CREATORS : value}
      options={options}
      onChange={(v) => (onAll && v === ALL_CREATORS ? onAll() : onChange(v))}
      searchable={searchable}
      disabled={disabled}
      ariaLabel="Creator"
      placeholder={placeholder}
      className={cn("w-[176px]", className)}
      triggerClassName="h-8 rounded-md bg-[#1e1e1e] px-2 text-[14px] text-fg [html[data-theme=light]_&]:bg-bg-elev-1"
      menuClassName="border border-border bg-panel"
      renderValue={(o) => {
        if (o?.value === ALL_CREATORS && onAll) return allLabel ?? "All creators";
        const a = o && byId.get(o.value);
        return a ? (
          <span className="flex min-w-0 items-center gap-2">
            <CreatorAvatar account={a} />
            <span className="truncate">{creatorName(a)}</span>
          </span>
        ) : placeholder;
      }}
    />
  );
}

const subscribePopstate = (cb: () => void) => {
  window.addEventListener("popstate", cb);
  return () => window.removeEventListener("popstate", cb);
};
const readCreatorParam = () => new URLSearchParams(window.location.search).get("creator");

/**
 * The page's creator, in `?creator=<account_id>`, so a header picker and the page body share the pick without lifting
 * state. An unknown or missing id falls back to the first account (null while there are none); a pick writes the URL
 * with `router.replace` (no history entry). Reads `window.location` rather than `useSearchParams`, which would make
 * every caller grow a `<Suspense>` boundary (see `useTabParam`); the server render reads no param.
 */
export function useCreatorParam(accounts: AccountMeta[] | undefined): [string | null, (accountId: string) => void] {
  const writeCreator = useSetCreatorParam();
  const fromUrl = useSyncExternalStore(subscribePopstate, readCreatorParam, () => null);
  const [picked, setPicked] = useState<string | null>(null);
  const list = accounts ?? [];
  const want = picked ?? fromUrl;
  const id = want && list.some((a) => a.id === want) ? want : list[0]?.id ?? null;
  const set = useCallback((accountId: string) => {
    setPicked(accountId);
    writeCreator(accountId);
  }, [writeCreator]);
  return [id, set];
}

export function useSetCreatorParam(): (accountId: string) => void {
  const router = useRouter();
  const pathname = usePathname();
  return useCallback((accountId: string) => {
    const params = new URLSearchParams(window.location.search);
    params.set("creator", accountId);
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });
  }, [router, pathname]);
}


export const HB_TABLE = {
  table: "w-full border-collapse text-[14px]",
  th: cn("h-12 whitespace-nowrap bg-panel px-[18px] text-left font-medium", HB_TEXT),
  row: "border-b border-[#2c2c2c] [html[data-theme=light]_&]:border-black/[.09]",
  td: cn("h-12 px-[18px]", HB_TEXT),
  fixedAction: "sticky right-0 bg-panel",
  iconButton: cn("grid h-7 w-7 place-items-center rounded-[4px] hover:opacity-80", HB_FILL_3, HB_TEXT),
} as const;

export const IF_TABLE = {
  table: "w-full border-collapse text-[14px]",
  th: "relative h-[46px] whitespace-nowrap bg-bg-elev-2 px-4 text-left font-medium text-muted [html[data-theme=light]_&]:bg-[#fafbff]",
  thDivider: "before:absolute before:right-0 before:top-1/2 before:h-[22px] before:w-px before:-translate-y-1/2 before:bg-border last:before:hidden",
  row: "border-b border-border",
  td: "p-4 text-fg",
  fixedRight: "sticky right-0 w-[100px] bg-bg shadow-[-6px_0_6px_-4px_rgba(0,0,0,.35)] [html[data-theme=light]_&]:shadow-[-6px_0_6px_-4px_#f5f6fa]",
  fixedRightHead: "sticky right-0 w-[100px] shadow-[-6px_0_6px_-4px_rgba(0,0,0,.35)] [html[data-theme=light]_&]:shadow-[-6px_0_6px_-4px_#f5f6fa]",
  unpinPhone: "max-sm:static max-sm:shadow-none max-sm:[html[data-theme=light]_&]:shadow-none",
} as const;

