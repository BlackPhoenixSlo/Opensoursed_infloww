"use client";


import { useAccountPlatform, useCapability } from "@/hooks/useCan";
import { createContext, useCallback, useContext, useReducer, useState, type ReactNode } from "react";

import { LazyMassMessageComposer } from "@/components/compose/LazyMassMessageComposer";
import type { MassPreset } from "@/components/compose/massMessageReducer";
import { useGrantedPages } from "@/components/shell/useGrantedPages";
import { IfButton, IfModal } from "@/components/ui/infloww";
import { ExtraTag } from "@/components/ui/primitives";
import { EXTRA_LABEL } from "@/lib/openinflowwwwExtras";
import { scopePresentation, type Presentation } from "@/lib/capabilityPresentation";
import { lazyModule, useLazyModule } from "@/lib/lazyModule";
import { accountPlatform, can, useFallbackPlatform, type AccountPlatform } from "@/lib/platform";
import type { AccountMeta } from "@/lib/relay";
import { cn } from "@/lib/utils";

import type { NewMessageNav } from "./NewMessageHeader";
import {
  initView, isAutomatedType, newMessageView, viewTypes,
  type AutomatedMessageType, type NewMessageType,
} from "./newMessageView";
import { PriorityMassComposer } from "./PriorityMass";
import { SM } from "./smartMessagesControls";

const automatedTabMod = lazyModule(() => import("./AutomatedMessagesTab"));

export default function CreateMessage({
  open, onClose, automatedMessageCards, accountId = null, accounts, scopePlatforms, initialView,
}: {
  open: boolean;
  onClose: () => void;
  accountId?: string | null;
  accounts?: readonly Pick<AccountMeta, "platform" | "live_check">[];
  scopePlatforms?: readonly AccountPlatform[];
  automatedMessageCards?: ReactNode;
  initialView?: { mode: NewMessageType; preset?: MassPreset };
}) {
  const [view, dispatch] = useReducer(
    newMessageView,
    initialView,
    (iv) => (iv ? { type: iv.mode, accountId, preset: iv.preset ?? {} } : initView),
  );
  const grantedPages = useGrantedPages();
  const smartMessagesAllowed = grantedPages === null || grantedPages.has("/growth/smart-messages");
  const fallback = useFallbackPlatform();
  const hasScope = !accountId && (accounts !== undefined || scopePlatforms !== undefined);
  const scopeFallback: readonly [AccountPlatform, ...AccountPlatform[]] =
    scopePlatforms && scopePlatforms.length > 0 ? [scopePlatforms[0], ...scopePlatforms.slice(1)] : [fallback];
  const singleMassP = useCapability(accountId, "mass_message", { fallback: !accountId });
  const massP = hasScope ? scopePresentation(accounts ?? [], scopeFallback, "mass_message") : singleMassP;
  const scopedPlatforms = accounts && accounts.length > 0 ? accounts.map(accountPlatform) : scopeFallback;
  const accountPlat = useAccountPlatform(accountId);
  const platformMass = hasScope
    ? scopedPlatforms.some((p) => can(p, "mass_message"))
    : can(accountPlat ?? fallback, "mass_message");
  const navAccountId = view.accountId ?? accountId;
  const navSingleMassP = useCapability(navAccountId, "mass_message", { fallback: !navAccountId });
  const navMassP = !navAccountId && hasScope ? massP : navSingleMassP;
  const navAccountPlat = useAccountPlatform(navAccountId);
  const navPlatformMass = navAccountId
    ? can(navAccountPlat ?? fallback, "mass_message")
    : platformMass;
  const wantAutomated = !!view.type && isAutomatedType(view.type);
  const automatedMod = useLazyModule(automatedTabMod, wantAutomated);
  const onAccount = useCallback((id: string | null) => dispatch({ type: "account", accountId: id }), []);
  const close = () => {
    dispatch({ type: "close" });
    onClose();
  };
  const nav: NewMessageNav = {
    types: viewTypes(navMassP.mode === "show" && navPlatformMass && smartMessagesAllowed),
    onType: (to, id) => dispatch({ type: "switch", to, accountId: id }),
    onAccount,
    onBack: initialView ? close : () => dispatch({ type: "close" }),
  };
  return (
    <>
      {open && !view.type && (
        <CreateMessagePopUp
          massP={massP}
          platformMass={platformMass}
          smartMessagesAllowed={smartMessagesAllowed}
          automatedMessageCards={automatedMessageCards}
          onClose={onClose}
          onNext={(mode, preset) => dispatch({ type: "next", mode, accountId, preset })}
        />
      )}
      {view.type === "priority" && <PriorityMassComposer open initialAccountId={view.accountId} preset={view.preset} onClose={close} nav={nav} />}
      {view.type === "standard" && (
        <LazyMassMessageComposer
          preset={view.preset} labelExtras forcedAccountId={view.accountId ?? undefined} onClose={close} nav={nav}
        />
      )}
      {view.type && isAutomatedType(view.type) && automatedMod && (
        <automatedMod.AutomatedEditor
          key={view.type}
          trigger={view.type}
          accountId={view.accountId}
          onClose={close}
          nav={nav}
        />
      )}
    </>
  );
}

type CardPick = { key: string; mode: NewMessageType };
const PickContext = createContext<{
  picked: string | null;
  pick: (p: CardPick) => void;
  go: (mode: AutomatedMessageType) => void;
} | null>(null);

export function ScratchLink({ mode, children }: { mode: AutomatedMessageType; children: ReactNode }) {
  const ctx = useContext(PickContext);
  return (
    <button
      type="button"
      disabled={!ctx}
      onClick={() => ctx?.go(mode)}
      className="text-accent hover:underline disabled:opacity-50 disabled:cursor-not-allowed"
    >
      {children}
    </button>
  );
}

export function AutomatedCard({
  title, desc, tag, trigger, refusal,
}: {
  title: string;
  desc: string;
  tag?: string;
  trigger?: AutomatedMessageType;
  refusal?: string | null;
}) {
  const ctx = useContext(PickContext);
  const live = !!trigger && !refusal;
  return (
    <PopUpCard
      title={title}
      desc={desc}
      tag={tag}
      picked={live && ctx?.picked === title}
      onPick={() => {
        if (!live || !trigger) return;
        ctx?.pick({ key: title, mode: trigger });
      }}
      disabled={!live}
      refusal={refusal ?? undefined}
    />
  );
}

function PopUpCard({
  title, desc, tag, picked, onPick, disabled, extra, refusal,
}: {
  title: string;
  desc?: string;
  tag?: string;
  picked: boolean;
  onPick: () => void;
  disabled?: boolean;
  extra?: boolean;
  refusal?: string;
}) {
  return (
    <button
      type="button"
      aria-pressed={picked}
      disabled={disabled}
      title={refusal ?? (extra ? EXTRA_LABEL : undefined)}
      onClick={onPick}
      className={cn(
        "flex flex-col items-start gap-1 rounded-lg border p-3 text-left text-sm transition-colors",
        picked ? "border-accent bg-accent/10" : "border-border hover:border-border-light",
        "disabled:opacity-50 disabled:cursor-not-allowed disabled:hover:border-border",
      )}
    >
      <span className="flex items-center gap-2 font-medium">
        <span>{title}</span>
        {extra && <ExtraTag />}
      </span>
      {desc && <span className="text-xs text-fg-dim">{desc}</span>}
      {tag && <span className="rounded px-1.5 py-0.5 text-[11px] bg-accent/15 text-accent">{tag}</span>}
      {refusal && <span className="text-xs text-warn">{refusal}</span>}
    </button>
  );
}

function PopUpSection({ id, title, children, wide }: { id: string; title: string; children: ReactNode; wide?: boolean }) {
  return (
    <section aria-labelledby={id} className="space-y-3">
      <h3 id={id} className="text-[14px] font-semibold text-fg">{title}</h3>
      <div className={cn("grid grid-cols-1 sm:grid-cols-2 gap-3", wide && "md:grid-cols-4")}>{children}</div>
    </section>
  );
}

function CreateMessagePopUp({
  automatedMessageCards, massP, platformMass, smartMessagesAllowed, onClose, onNext,
}: {
  massP: Presentation;
  platformMass: boolean;
  smartMessagesAllowed: boolean;
  automatedMessageCards?: ReactNode;
  onClose: () => void;
  onNext: (mode: NewMessageType, preset?: MassPreset) => void;
}) {
  const [pick, setPick] = useState<CardPick | null>(null);
  const picked = pick?.key ?? null;
  const pickMode = (mode: NewMessageType) => setPick({ key: mode, mode });
  const massAllowed = massP.mode === "show";
  const massOff = massP.mode === "grey" ? massP.reason : undefined;
  const smartOfAllowed = massAllowed && platformMass && smartMessagesAllowed;
  const next = pick
    ? (isAutomatedType(pick.mode) || pick.mode === "priority"
      ? (smartOfAllowed ? () => onNext(pick.mode) : null)
      : (massAllowed ? () => onNext(pick.mode) : null))
    : null;
  return (
    <IfModal
      width={722}
      title={SM.popUpTitle.label}
      onClose={onClose}
      footer={(
        <>
          <IfButton onClick={onClose}>{SM.popUpCancel.label}</IfButton>
          <IfButton variant="primary" disabled={!next} onClick={next ?? undefined}>{SM.popUpNext.label}</IfButton>
        </>
      )}
    >
      <div className="space-y-6">
        {massAllowed && platformMass && (
          <PopUpSection id="sm-create-quick" title="Quick entries" wide>
            <PopUpCard title="Mass all creators" picked={false} onPick={() => onNext("standard", { allModels: true })} extra />
            {smartMessagesAllowed && (
              <PopUpCard title="Priority all creators" picked={false} onPick={() => onNext("priority", { allModels: true })} extra />
            )}
            <PopUpCard title="Online fans" picked={false} onPick={() => onNext("standard", { onlineOnly: true })} extra />
          </PopUpSection>
        )}
        {(massAllowed || massOff) && (
          <PopUpSection id="sm-create-mass" title={SM.popUpMass.label}>
            {smartOfAllowed && (
              <PopUpCard title={SM.cardPriority.label} desc={SM.cardPriority.desc} picked={picked === "priority"} onPick={() => pickMode("priority")} />
            )}
            <PopUpCard
              title={SM.cardOf.label} desc={SM.cardOf.desc} picked={picked === "standard"}
              onPick={() => pickMode("standard")} disabled={!massAllowed} refusal={massOff}
            />
          </PopUpSection>
        )}
        {smartOfAllowed && automatedMessageCards && (
          <PickContext.Provider value={{ picked, pick: setPick, go: (mode) => onNext(mode) }}>
            <PopUpSection id="sm-create-automated" title={SM.popUpAutomated.label}>
              {automatedMessageCards}
            </PopUpSection>
          </PickContext.Provider>
        )}
      </div>
    </IfModal>
  );
}
