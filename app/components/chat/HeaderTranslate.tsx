"use client";


import { useCallback, useId, useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Languages } from "lucide-react";

import { useOptionalChatter } from "@/contexts/ChatterContext";
import { useOptionalUser } from "@/contexts/UserContext";

import { SwitchTrack } from "@/components/ui/SwitchTrack";
import { useEffectiveTranslateMode, useHideOriginal, useTranslateTarget } from "@/hooks/useTranslateMode";
import { APPLIED_SETTINGS_KEY, useTranslateOnSend } from "@/lib/appliedSettings";
import { LANGUAGES, languageName, useSendTranslated } from "@/lib/fanLanguage";
import { MP } from "@/lib/messagesPro";
import { relay } from "@/lib/relay";
import { isChatterOnly } from "@/lib/session";
import { cn } from "@/lib/utils";
import { MENU_PANEL } from "./MenuParts";
import { useMenuDismiss } from "./useMenuDismiss";

const G = MP.ours.HeaderTranslate;

export function HeaderTranslate({ accountId, paneAligned = false }: { accountId: string | null; paneAligned?: boolean }) {
  const { on, locked, manual, setStored } = useEffectiveTranslateMode(accountId);
  const [target, setTarget] = useTranslateTarget();
  const [hideOriginal, setHideOriginal] = useHideOriginal();
  const [menu, setMenu] = useState<"settings" | "enable" | null>(null);
  const open = menu === "settings";
  const rootRef = useRef<HTMLDivElement | null>(null);
  useMenuDismiss(rootRef, menu !== null, useCallback(() => setMenu(null), []));
  const canSwitch = !isChatterOnly(useOptionalUser()?.user, useOptionalChatter()?.chatter);
  const offerEnable = locked && manual && accountId !== null;
  const id = useId();
  const hideLabel = `${id}-hide`;

  return (
    <div ref={rootRef} className={cn(G.pill, "flex items-stretch bg-bg-elev-2", !paneAligned && "relative")}>
      <button
        type="button"
        onClick={() => (offerEnable ? setMenu(menu === "enable" ? null : "enable") : setStored(!on))}
        disabled={locked && !offerEnable}
        aria-pressed={on}
        aria-expanded={offerEnable ? menu === "enable" : undefined}
        aria-label="Translate messages"
        title={offerEnable ? "Translation is off for this Creator: click to turn it on"
          : locked ? (manual ? "Auto-translate is off for this Creator" : "Translation is off for this Creator") : on
          ? `Translating fan messages into ${languageName(target)}: click to turn off`
          : `Translate fan messages into ${languageName(target)}`}
        className={cn(
          G.toggle, "grid place-items-center transition-colors hover:bg-bg-elev-1",
          on ? "text-[var(--inf-accent-text,var(--color-accent))]" : "text-fg-dim hover:text-fg",
          "disabled:opacity-50",
        )}
      >
        <Languages aria-hidden className={G.icon} />
      </button>
      <button
        type="button"
        onClick={() => setMenu(open ? null : "settings")}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-label="Translation settings"
        title="Translation settings"
        className={cn(G.chevron, "grid place-items-center border-border text-fg-dim hover:text-fg hover:bg-bg-elev-1")}
      >
        <ChevronDown aria-hidden className={G.chevronIcon} />
      </button>
      {open && (
        <section id={id} aria-label="Translation settings" data-pane-aligned={paneAligned || undefined}
          className={cn(MENU_PANEL, G.pop, "absolute text-fg")}>
          <label htmlFor={`${id}-lang`} className={cn(MP.menu.head, "block text-fg-dim")}>
            Translate messages from fans into
          </label>
          <div className={MP.menu.row}>
            <select
              id={`${id}-lang`}
              value={target}
              onChange={(e) => setTarget(e.target.value)}
              className={cn(G.select, "w-full bg-transparent border-border")}
            >
              {LANGUAGES.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
            </select>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={hideOriginal}
            aria-labelledby={hideLabel}
            onClick={() => setHideOriginal(!hideOriginal)}
            className={cn(MP.menu.row, "flex w-full items-center text-left hover:bg-bg-elev-1")}
          >
            <span id={hideLabel} className="flex-1 min-w-0">
              <span className="block">Hide original text</span>
              <span className={cn(G.hint, "block text-fg-dim")}>Show translated text only</span>
            </span>
            <SwitchTrack on={hideOriginal} />
          </button>
          {accountId && <SendRepliesSwitch accountId={accountId} />}
        </section>
      )}
      {menu === "enable" && accountId && (
        <EnableTranslation accountId={accountId} paneAligned={paneAligned} forever={canSwitch}
          onDone={() => { setStored(true); setMenu(null); }} />
      )}
    </div>
  );
}

function EnableTranslation({ accountId, paneAligned, forever, onDone }: {
  accountId: string; paneAligned: boolean; forever: boolean; onDone: () => void;
}) {
  const qc = useQueryClient();
  const enable = useMutation({
    mutationFn: (days: number | null) => relay.patch<unknown>(`/admin/accounts/${encodeURIComponent(accountId)}`,
      days ? { translate: true, translate_days: days } : { translate: true }),
    onSuccess: async () => {
      await Promise.all([
        qc.invalidateQueries({ queryKey: APPLIED_SETTINGS_KEY }),
        qc.invalidateQueries({ queryKey: ["accounts"] }),
      ]);
      onDone();
    },
  });
  const row = cn(MP.menu.row, "block w-full text-left hover:bg-bg-elev-1 disabled:opacity-50");
  return (
    <section aria-label="Turn on translation" data-pane-aligned={paneAligned || undefined}
      className={cn(MENU_PANEL, G.pop, "absolute text-fg")}>
      <p className={cn(MP.menu.head, "text-fg-dim")}>Translation is off for this Creator. Turn it on?</p>
      <button type="button" className={row} disabled={enable.isPending} onClick={() => enable.mutate(3)}>
        For 3 days
      </button>
      {forever && (
        <button type="button" className={row} disabled={enable.isPending} onClick={() => enable.mutate(null)}>
          Forever
        </button>
      )}
      {enable.isError && <p role="alert" className={cn(MP.menu.row, "text-err")}>{enable.error.message}</p>}
    </section>
  );
}

export function SendRepliesSwitch({ accountId, compact = false }: { accountId: string; compact?: boolean }) {
  const allowed = useTranslateOnSend(accountId);
  const [on, setOn] = useSendTranslated(accountId);
  const labelId = `${useId()}-send`;
  if (!allowed) return null;
  const row = compact ? "flex basis-full items-center gap-2 text-left"
    : cn(MP.menu.row, "flex w-full items-center text-left hover:bg-bg-elev-1");
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-labelledby={labelId}
      onClick={() => setOn(!on)}
      className={row}
    >
      <span id={labelId} className="flex-1 min-w-0">
        {!compact && <span className="block">Auto-translate on send</span>}
        <span className={cn(!compact && G.hint, "block text-fg-dim")}>Send replies in the fan&apos;s language</span>
      </span>
      <SwitchTrack on={on} />
    </button>
  );
}
